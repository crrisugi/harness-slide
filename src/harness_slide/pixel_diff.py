"""Pillow C-operator visual diffing and OOXML-anchored change semantic classification."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageChops, ImageDraw

from harness_slide.models import (
    ChangeCategory,
    DiffBBox,
    IgnoreRegion,
    PixelDiffResult,
    ShapeBox,
    ShapeChange,
    SlideSnapshot,
)


def parse_ignore_region(spec: str) -> IgnoreRegion:
    """Parse normalized region spec 'x,y,w,h' into IgnoreRegion."""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Invalid --ignore-region '{spec}': expected 'x,y,w,h' (normalized 0..1)")
    x, y, w, h = (float(p) for p in parts)
    return IgnoreRegion(x=x, y=y, w=w, h=h, label=f"region({spec})").clamped()


def _extract_grid_bboxes(
    mask_l: Image.Image,
    grid_cols: int = 48,
    grid_rows: int = 27,
) -> list[DiffBBox]:
    """Detect active grid cells using Pillow C-level crop+getbbox and cluster into DiffBBoxes."""
    w, h = mask_l.size
    if w == 0 or h == 0:
        return []

    overall = mask_l.getbbox()
    if overall is None:
        return []

    ox0, oy0, ox1, oy1 = overall
    cell_w = w / grid_cols
    cell_h = h / grid_rows

    gx_start = max(0, int(ox0 / cell_w))
    gx_end = min(grid_cols, int((ox1 - 1) / cell_w) + 1)
    gy_start = max(0, int(oy0 / cell_h))
    gy_end = min(grid_rows, int((oy1 - 1) / cell_h) + 1)

    x_bounds = [int(gx * cell_w) for gx in range(grid_cols + 1)]
    x_bounds[-1] = w
    y_bounds = [int(gy * cell_h) for gy in range(grid_rows + 1)]
    y_bounds[-1] = h

    grid = [[False] * grid_cols for _ in range(grid_rows)]
    for gy in range(gy_start, gy_end):
        y0 = y_bounds[gy]
        y1 = max(y0 + 1, y_bounds[gy + 1])
        for gx in range(gx_start, gx_end):
            x0 = x_bounds[gx]
            x1 = max(x0 + 1, x_bounds[gx + 1])
            if mask_l.crop((x0, y0, x1, y1)).getbbox() is not None:
                grid[gy][gx] = True

    visited = [[False] * grid_cols for _ in range(grid_rows)]
    raw_boxes: list[tuple[int, int, int, int, int]] = []  # (min_x, min_y, max_x, max_y, cell_count)

    neighbors = [
        (-1, -1), (0, -1), (1, -1),
        (-1, 0),           (1, 0),
        (-1, 1),  (0, 1),  (1, 1),
    ]

    for gy in range(gy_start, gy_end):
        for gx in range(gx_start, gx_end):
            if not grid[gy][gx] or visited[gy][gx]:
                continue
            q: deque[tuple[int, int]] = deque([(gx, gy)])
            visited[gy][gx] = True
            min_x = max_x = gx
            min_y = max_y = gy
            count = 0
            while q:
                cx, cy = q.popleft()
                count += 1
                min_x = min(min_x, cx)
                max_x = max(max_x, cx)
                min_y = min(min_y, cy)
                max_y = max(max_y, cy)
                for dx, dy in neighbors:
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < grid_cols and 0 <= ny < grid_rows and grid[ny][nx] and not visited[ny][nx]:
                        visited[ny][nx] = True
                        q.append((nx, ny))
            raw_boxes.append((min_x, min_y, max_x, max_y, count))

    # Merge overlapping or 1-cell-adjacent boxes for clean output
    merged = True
    while merged and len(raw_boxes) > 1:
        merged = False
        new_boxes: list[tuple[int, int, int, int, int]] = []
        used = [False] * len(raw_boxes)
        for i in range(len(raw_boxes)):
            if used[i]:
                continue
            x0, y0, x1, y1, cnt = raw_boxes[i]
            used[i] = True
            for j in range(i + 1, len(raw_boxes)):
                if used[j]:
                    continue
                bx0, by0, bx1, by1, bcnt = raw_boxes[j]
                if bx0 <= x1 + 1 and bx1 >= x0 - 1 and by0 <= y1 + 1 and by1 >= y0 - 1:
                    x0 = min(x0, bx0)
                    y0 = min(y0, by0)
                    x1 = max(x1, bx1)
                    y1 = max(y1, by1)
                    cnt += bcnt
                    used[j] = True
                    merged = True
            new_boxes.append((x0, y0, x1, y1, cnt))
        raw_boxes = new_boxes

    bboxes: list[DiffBBox] = []
    for x0, y0, x1, y1, _ in raw_boxes:
        nx = x0 / grid_cols
        ny = y0 / grid_rows
        nw = (x1 - x0 + 1) / grid_cols
        nh = (y1 - y0 + 1) / grid_rows
        bboxes.append(
            DiffBBox(
                x=nx,
                y=ny,
                w=min(1.0 - nx, nw),
                h=min(1.0 - ny, nh),
                area_pct=nw * nh * 100.0,
            )
        )

    bboxes.sort(key=lambda b: b.area_pct, reverse=True)
    return bboxes


def compute_pixel_diff(
    before_png: str | Path,
    after_png: str | Path,
    tolerance: int = 4,
    ignore_regions: Sequence[IgnoreRegion] = (),
    visual_change_threshold_pct: float = 0.0005,
    min_changed_pixels: int = 16,
) -> PixelDiffResult:
    """Compute anti-aliasing-tolerant pixel diff and normalized bounding boxes using Pillow C ops."""
    with Image.open(before_png) as img_a, Image.open(after_png) as img_b:
        rgb_a = img_a.convert("RGB")
        rgb_b = img_b.convert("RGB")

        size_mismatch = rgb_a.size != rgb_b.size
        if size_mismatch:
            rgb_a = rgb_a.resize(rgb_b.size, Image.Resampling.LANCZOS)

        w, h = rgb_b.size
        diff_rgb = ImageChops.difference(rgb_a, rgb_b)
        r_band, g_band, b_band = diff_rgb.split()
        max_diff = ImageChops.lighter(ImageChops.lighter(r_band, g_band), b_band)

        # Threshold above anti-aliasing tolerance
        mask = max_diff.point(lambda p: 255 if p > tolerance else 0, mode="L")

        # Apply ignore-region masks
        clamped_regions = [r.clamped() for r in ignore_regions]
        if clamped_regions:
            active_mask = Image.new("L", (w, h), 255)
            draw_m = ImageDraw.Draw(mask)
            draw_a = ImageDraw.Draw(active_mask)
            for reg in clamped_regions:
                x0 = int(reg.x * w)
                y0 = int(reg.y * h)
                x1 = int((reg.x + reg.w) * w)
                y1 = int((reg.y + reg.h) * h)
                if x1 > x0 and y1 > y0:
                    draw_m.rectangle([x0, y0, x1 - 1, y1 - 1], fill=0)
                    draw_a.rectangle([x0, y0, x1 - 1, y1 - 1], fill=0)
            active_pixels = active_mask.histogram()[255]
            total_pixels = active_pixels if active_pixels > 0 else (w * h)
        else:
            total_pixels = w * h

        changed_pixels = mask.histogram()[255]
        diff_ratio_pct = (changed_pixels / total_pixels * 100.0) if total_pixels > 0 else 0.0
        is_changed = changed_pixels >= min_changed_pixels and diff_ratio_pct >= visual_change_threshold_pct

        bboxes = _extract_grid_bboxes(mask) if changed_pixels > 0 else []

        return PixelDiffResult(
            diff_ratio_pct=diff_ratio_pct,
            changed_pixels=changed_pixels,
            total_pixels=total_pixels,
            tolerance=tolerance,
            ignored_regions=clamped_regions,
            bboxes=bboxes,
            is_visually_changed=is_changed,
            size_mismatch=size_mismatch,
        )


def _norm_overlap_ratio(
    ax: float, ay: float, aw: float, ah: float,
    bx: float, by: float, bw: float, bh: float,
) -> float:
    x0 = max(ax, bx)
    y0 = max(ay, by)
    x1 = min(ax + aw, bx + bw)
    y1 = min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    denom = min(max(aw * ah, 1e-9), max(bw * bh, 1e-9))
    return inter / denom


def _full_text_by_shape_id(slide: SlideSnapshot | None) -> dict[int, str]:
    if slide is None:
        return {}
    mapping: dict[int, str] = {}
    for blk in slide.content_blocks:
        if blk.shape_id is not None:
            mapping[blk.shape_id] = blk.text
    for blk in slide.footer_blocks:
        if blk.shape_id is not None and blk.shape_id not in mapping:
            mapping[blk.shape_id] = blk.text
    return mapping


def _shape_bbox(shp: ShapeBox) -> tuple[float, float, float, float]:
    return (shp.left_norm, shp.top_norm, shp.width_norm, shp.height_norm)


def classify_shape_changes(
    before_slide: SlideSnapshot | None,
    after_slide: SlideSnapshot | None,
    diff_bboxes: Sequence[DiffBBox] = (),
    pos_tol: float = 0.004,
    size_tol: float = 0.004,
) -> tuple[list[ShapeChange], list[ChangeCategory]]:
    """Classify structural and visual changes per shape across two aligned slides."""
    changes: list[ShapeChange] = []
    cats_seen: set[ChangeCategory] = set()

    if before_slide is None and after_slide is None:
        return [], []

    if before_slide is None and after_slide is not None:
        a_texts = _full_text_by_shape_id(after_slide)
        for shp in after_slide.shapes:
            txt = a_texts.get(shp.shape_id, shp.text_preview) if shp.shape_id is not None else shp.text_preview
            changes.append(
                ShapeChange(
                    shape_id=shp.shape_id,
                    shape_name=shp.shape_name,
                    kind=shp.kind,
                    categories=["added"],
                    after_bbox_norm=_shape_bbox(shp),
                    after_text=txt[:200],
                )
            )
        if after_slide.shapes:
            cats_seen.add("added")
        return changes, sorted(cats_seen)

    if before_slide is not None and after_slide is None:
        b_texts = _full_text_by_shape_id(before_slide)
        for shp in before_slide.shapes:
            txt = b_texts.get(shp.shape_id, shp.text_preview) if shp.shape_id is not None else shp.text_preview
            changes.append(
                ShapeChange(
                    shape_id=shp.shape_id,
                    shape_name=shp.shape_name,
                    kind=shp.kind,
                    categories=["removed"],
                    before_bbox_norm=_shape_bbox(shp),
                    before_text=txt[:200],
                )
            )
        if before_slide.shapes:
            cats_seen.add("removed")
        return changes, sorted(cats_seen)

    assert before_slide is not None and after_slide is not None
    b_shapes = list(before_slide.shapes)
    a_shapes = list(after_slide.shapes)
    b_texts = _full_text_by_shape_id(before_slide)
    a_texts = _full_text_by_shape_id(after_slide)

    def _get_text(shp: ShapeBox, text_map: dict[int, str]) -> str:
        if shp.shape_id is not None and shp.shape_id in text_map:
            return text_map[shp.shape_id]
        return shp.text_preview

    used_b: set[int] = set()
    used_a: set[int] = set()
    matched_pairs: list[tuple[ShapeBox, ShapeBox]] = []

    # 1. Primary pairing: unique shape_id with compatible kind
    b_by_id: dict[int, list[int]] = {}
    for bi, bs in enumerate(b_shapes):
        if bs.shape_id is not None:
            b_by_id.setdefault(bs.shape_id, []).append(bi)
    a_by_id: dict[int, list[int]] = {}
    for ai, as_ in enumerate(a_shapes):
        if as_.shape_id is not None:
            a_by_id.setdefault(as_.shape_id, []).append(ai)

    for sid, a_idxs in a_by_id.items():
        b_idxs = b_by_id.get(sid)
        if not b_idxs or len(a_idxs) != 1 or len(b_idxs) != 1:
            continue
        bi, ai = b_idxs[0], a_idxs[0]
        bs, as_ = b_shapes[bi], a_shapes[ai]
        if bs.kind == as_.kind or ({bs.kind, as_.kind} <= {"text", "placeholder"}):
            used_b.add(bi)
            used_a.add(ai)
            matched_pairs.append((bs, as_))

    # 2. Fallback pairing for regenerated/re-IDed shapes: unique (kind, text)
    b_by_text: dict[tuple[str, str], list[int]] = {}
    for bi, bs in enumerate(b_shapes):
        if bi in used_b:
            continue
        txt = _get_text(bs, b_texts).strip()
        if txt:
            b_by_text.setdefault((bs.kind, txt), []).append(bi)
    a_by_text: dict[tuple[str, str], list[int]] = {}
    for ai, as_ in enumerate(a_shapes):
        if ai in used_a:
            continue
        txt = _get_text(as_, a_texts).strip()
        if txt:
            a_by_text.setdefault((as_.kind, txt), []).append(ai)

    for key, a_idxs in a_by_text.items():
        b_idxs = b_by_text.get(key)
        if b_idxs and len(a_idxs) == 1 and len(b_idxs) == 1:
            bi, ai = b_idxs[0], a_idxs[0]
            used_b.add(bi)
            used_a.add(ai)
            matched_pairs.append((b_shapes[bi], a_shapes[ai]))

    # 3. Fallback pairing by unique (kind, shape_name)
    b_by_name: dict[tuple[str, str], list[int]] = {}
    for bi, bs in enumerate(b_shapes):
        if bi not in used_b and bs.shape_name:
            b_by_name.setdefault((bs.kind, bs.shape_name), []).append(bi)
    a_by_name: dict[tuple[str, str], list[int]] = {}
    for ai, as_ in enumerate(a_shapes):
        if ai not in used_a and as_.shape_name:
            a_by_name.setdefault((as_.kind, as_.shape_name), []).append(ai)

    for key, a_idxs in a_by_name.items():
        b_idxs = b_by_name.get(key)
        if b_idxs and len(a_idxs) == 1 and len(b_idxs) == 1:
            bi, ai = b_idxs[0], a_idxs[0]
            used_b.add(bi)
            used_a.add(ai)
            matched_pairs.append((b_shapes[bi], a_shapes[ai]))

    # Classify matched pairs
    for bs, as_ in matched_pairs:
        dx = as_.left_norm - bs.left_norm
        dy = as_.top_norm - bs.top_norm
        dw = as_.width_norm - bs.width_norm
        dh = as_.height_norm - bs.height_norm

        b_txt = _get_text(bs, b_texts)
        a_txt = _get_text(as_, a_texts)

        item_cats: list[ChangeCategory] = []
        if abs(dx) > pos_tol or abs(dy) > pos_tol:
            item_cats.append("moved")
        if abs(dw) > size_tol or abs(dh) > size_tol:
            item_cats.append("resized")
        if b_txt != a_txt:
            item_cats.append("text_edited")

        style_diff = bs.fill_sig != as_.fill_sig
        if style_diff:
            item_cats.append("style_changed")
        elif not item_cats and diff_bboxes:
            # Visual pixels inside this shape changed with identical geometry/text
            for db in diff_bboxes:
                if _norm_overlap_ratio(
                    as_.left_norm, as_.top_norm, as_.width_norm, as_.height_norm,
                    db.x, db.y, db.w, db.h,
                ) >= 0.15:
                    item_cats.append("style_changed")
                    break

        if item_cats:
            cats_seen.update(item_cats)
            changes.append(
                ShapeChange(
                    shape_id=as_.shape_id,
                    shape_name=as_.shape_name or bs.shape_name,
                    kind=as_.kind,
                    categories=item_cats,
                    before_bbox_norm=_shape_bbox(bs),
                    after_bbox_norm=_shape_bbox(as_),
                    before_text=b_txt[:200],
                    after_text=a_txt[:200],
                    dx_norm=dx,
                    dy_norm=dy,
                    dw_norm=dw,
                    dh_norm=dh,
                )
            )

    # Unmatched removed / added shapes
    for bi, bs in enumerate(b_shapes):
        if bi in used_b:
            continue
        b_txt = _get_text(bs, b_texts)
        cats_seen.add("removed")
        changes.append(
            ShapeChange(
                shape_id=bs.shape_id,
                shape_name=bs.shape_name,
                kind=bs.kind,
                categories=["removed"],
                before_bbox_norm=_shape_bbox(bs),
                before_text=b_txt[:200],
            )
        )

    for ai, as_ in enumerate(a_shapes):
        if ai in used_a:
            continue
        a_txt = _get_text(as_, a_texts)
        cats_seen.add("added")
        changes.append(
            ShapeChange(
                shape_id=as_.shape_id,
                shape_name=as_.shape_name,
                kind=as_.kind,
                categories=["added"],
                after_bbox_norm=_shape_bbox(as_),
                after_text=a_txt[:200],
            )
        )

    return changes, sorted(cats_seen)
