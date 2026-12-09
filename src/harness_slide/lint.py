"""Deterministic static OOXML layout and typography auditor (for Agent/CI consumption)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from harness_slide.extract import _emu_to_in, _read_group_xfrm, extract_deck_snapshot
from harness_slide.models import DeckSnapshot, LintIssue, SlideAlignment

_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"


@dataclass
class _OpaqueBox:
    shape_name: str
    left_in: float
    top_in: float
    width_in: float
    height_in: float
    z_order: int
    is_picture: bool


def _is_opaque_fill(shape: Any) -> bool:
    """Return True if shape is a picture or has an explicit non-transparent solid fill."""
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        return True
    try:
        sp_pr = shape._element.find(f"{{{_A_NS}}}spPr")
        if sp_pr is None:
            # PresentationML shapes use p:spPr
            for child in shape._element:
                if child.tag.endswith("}spPr"):
                    sp_pr = child
                    break
        if sp_pr is None:
            return False
        solid = sp_pr.find(f"{{{_A_NS}}}solidFill")
        if solid is None:
            return False
        # Check alpha transparency (<a:alpha val="..."/> where 100000 = 100% opaque)
        for alpha in solid.iter(f"{{{_A_NS}}}alpha"):
            val = alpha.get("val")
            if val and val.isdigit() and int(val) < 60000:
                return False
        return True
    except Exception:
        return False


def _collect_opaque_boxes(pptx_path: Path) -> dict[int, list[_OpaqueBox]]:
    """Collect z-ordered opaque shapes per 1-based slide index for occlusion detection."""
    prs = Presentation(str(pptx_path))
    by_slide: dict[int, list[_OpaqueBox]] = {}
    for idx, slide in enumerate(prs.slides, start=1):
        boxes: list[_OpaqueBox] = []
        z_counter = 0

        def _walk(
            shapes: Any,
            off_x: float = 0.0,
            off_y: float = 0.0,
            scale_x: float = 1.0,
            scale_y: float = 1.0,
            ch_off_x: float = 0.0,
            ch_off_y: float = 0.0,
        ) -> None:
            nonlocal z_counter
            for shp in shapes:
                z_counter += 1
                cur_z = z_counter
                raw_l = _emu_to_in(getattr(shp, "left", 0))
                raw_t = _emu_to_in(getattr(shp, "top", 0))
                raw_w = _emu_to_in(getattr(shp, "width", 0))
                raw_h = _emu_to_in(getattr(shp, "height", 0))
                abs_l = off_x + (raw_l - ch_off_x) * scale_x
                abs_t = off_y + (raw_t - ch_off_y) * scale_y
                abs_w = raw_w * scale_x
                abs_h = raw_h * scale_y

                if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
                    g_xfrm = _read_group_xfrm(shp)
                    if g_xfrm is not None:
                        gx, gy, gex, gey, gchx, gchy, gchex, gchey = g_xfrm
                        sub_off_x = off_x + (gx - ch_off_x) * scale_x
                        sub_off_y = off_y + (gy - ch_off_y) * scale_y
                        sub_sx = scale_x * (gex / gchex) if gchex > 0 else scale_x
                        sub_sy = scale_y * (gey / gchey) if gchey > 0 else scale_y
                        _walk(shp.shapes, sub_off_x, sub_off_y, sub_sx, sub_sy, gchx, gchy)
                    else:
                        _walk(shp.shapes, abs_l, abs_t, scale_x, scale_y, 0.0, 0.0)
                    continue

                if abs_w > 0.05 and abs_h > 0.05 and _is_opaque_fill(shp):
                    boxes.append(
                        _OpaqueBox(
                            shape_name=shp.name or f"shape_{cur_z}",
                            left_in=abs_l,
                            top_in=abs_t,
                            width_in=abs_w,
                            height_in=abs_h,
                            z_order=cur_z,
                            is_picture=(shp.shape_type == MSO_SHAPE_TYPE.PICTURE),
                        )
                    )

        _walk(slide.shapes)
        by_slide[idx] = boxes
    return by_slide


def _rect_intersection_area(
    a_l: float, a_t: float, a_w: float, a_h: float,
    b_l: float, b_t: float, b_w: float, b_h: float,
) -> float:
    x0 = max(a_l, b_l)
    y0 = max(a_t, b_t)
    x1 = min(a_l + a_w, b_l + b_w)
    y1 = min(a_t + a_h, b_t + b_h)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def _estimate_text_height_in(text: str, width_in: float, font_size_pt: float) -> float:
    """Conservative visual line-wrap height estimate for mixed CJK/Latin text."""
    usable_w_pt = max(12.0, (width_in - 0.14) * 72.0)
    total_lines = 0
    for para in text.split("\n"):
        if not para.strip():
            total_lines += 1
            continue
        # Approximate visual em-width: CJK ~ 1.02 em, Latin/digits ~ 0.56 em
        em_units = 0.0
        for ch in para:
            em_units += 1.02 if _CJK_CHAR_RE.match(ch) else 0.56
        line_px = em_units * font_size_pt
        total_lines += max(1, math.ceil(line_px / usable_w_pt))
    line_height_in = (font_size_pt * 1.22) / 72.0
    return total_lines * line_height_in + 0.08


def lint_deck(
    pptx_path: str | Path,
    deck: DeckSnapshot | None = None,
    min_font_pt: float = 10.0,
    max_chars_per_slide: int = 350,
    bounds_tolerance_in: float = 0.05,
) -> list[LintIssue]:
    """Run deterministic static layout and typography checks across all slides."""
    path = Path(pptx_path).resolve()
    snap = deck if deck is not None else extract_deck_snapshot(path)
    opaque_by_slide = _collect_opaque_boxes(path)

    issues: list[LintIssue] = []

    for slide in snap.slides:
        sw = slide.width_in
        sh = slide.height_in
        blocks = slide.content_blocks

        # 1. Slide-level density check
        if slide.char_count > max_chars_per_slide:
            issues.append(
                LintIssue(
                    rule="HIGH_TEXT_DENSITY",
                    severity="warning",
                    slide_index=slide.index,
                    message=f"Slide has {slide.char_count} characters (threshold: {max_chars_per_slide}).",
                )
            )

        # 2. Per-block geometry & typography checks
        for blk in blocks:
            bbox = (blk.left_norm, blk.top_norm, blk.width_norm, blk.height_norm)

            # Out of bounds
            if blk.width_in > 0 and blk.height_in > 0:
                over_left = max(0.0, -blk.left_in)
                over_top = max(0.0, -blk.top_in)
                over_right = max(0.0, (blk.left_in + blk.width_in) - sw)
                over_bottom = max(0.0, (blk.top_in + blk.height_in) - sh)
                max_over = max(over_left, over_top, over_right, over_bottom)
                if max_over > bounds_tolerance_in:
                    sev = "error" if max_over >= 0.25 else "warning"
                    issues.append(
                        LintIssue(
                            rule="SHAPE_OUT_OF_BOUNDS",
                            severity=sev,
                            slide_index=slide.index,
                            shape_name=blk.shape_name,
                            bbox_norm=bbox,
                            message=f"Shape '{blk.shape_name}' extends {max_over:.2f} in outside slide bounds.",
                        )
                    )

            # Tiny font size
            if (
                blk.kind in ("text", "placeholder")
                and not blk.is_footer
                and blk.font_size_pt is not None
                and blk.font_size_pt < min_font_pt
            ):
                issues.append(
                    LintIssue(
                        rule="FONT_TOO_SMALL",
                        severity="warning",
                        slide_index=slide.index,
                        shape_name=blk.shape_name,
                        bbox_norm=bbox,
                        message=f"Font size {blk.font_size_pt:.1f}pt in '{blk.shape_name}' is below {min_font_pt:.1f}pt.",
                    )
                )

            # Text overflow risk (only when font size and box dimensions are known)
            if (
                blk.kind in ("text", "placeholder")
                and blk.font_size_pt is not None
                and blk.width_in >= 0.4
                and blk.height_in >= 0.2
                and len(blk.text) >= 12
            ):
                est_h = _estimate_text_height_in(blk.text, blk.width_in, blk.font_size_pt)
                if est_h > blk.height_in * 1.28 and (est_h - blk.height_in) >= 0.18:
                    issues.append(
                        LintIssue(
                            rule="TEXT_OVERFLOW_RISK",
                            severity="warning",
                            slide_index=slide.index,
                            shape_name=blk.shape_name,
                            bbox_norm=bbox,
                            message=(
                                f"Text in '{blk.shape_name}' (~{est_h:.2f} in tall) may overflow "
                                f"box height ({blk.height_in:.2f} in)."
                            ),
                        )
                    )

        # 3. Text-on-text overlap
        text_blocks = [
            b for b in blocks if b.width_in > 0.1 and b.height_in > 0.1 and b.kind in ("text", "placeholder", "table")
        ]
        for i in range(len(text_blocks)):
            a = text_blocks[i]
            area_a = a.width_in * a.height_in
            for j in range(i + 1, len(text_blocks)):
                b = text_blocks[j]
                area_b = b.width_in * b.height_in
                inter = _rect_intersection_area(
                    a.left_in, a.top_in, a.width_in, a.height_in,
                    b.left_in, b.top_in, b.width_in, b.height_in,
                )
                min_area = min(area_a, area_b)
                if min_area > 0 and (inter / min_area) >= 0.22:
                    issues.append(
                        LintIssue(
                            rule="SHAPE_TEXT_OVERLAP",
                            severity="warning",
                            slide_index=slide.index,
                            shape_name=f"{a.shape_name} <-> {b.shape_name}",
                            bbox_norm=(
                                min(a.left_norm, b.left_norm),
                                min(a.top_norm, b.top_norm),
                                max(a.left_norm + a.width_norm, b.left_norm + b.width_norm) - min(a.left_norm, b.left_norm),
                                max(a.top_norm + a.height_norm, b.top_norm + b.height_norm) - min(a.top_norm, b.top_norm),
                            ),
                            message=(
                                f"Shapes '{a.shape_name}' and '{b.shape_name}' overlap by "
                                f"{(inter / min_area) * 100:.0f}% of smaller area."
                            ),
                        )
                    )

        # 4. Z-order occlusion: opaque picture/solid shape placed ABOVE a text block
        opaque_boxes = opaque_by_slide.get(slide.index, [])
        for blk in text_blocks:
            area_t = blk.width_in * blk.height_in
            if area_t <= 0:
                continue
            for ob in opaque_boxes:
                if ob.z_order <= blk.z_order:
                    continue
                if ob.shape_name == blk.shape_name:
                    continue
                inter = _rect_intersection_area(
                    blk.left_in, blk.top_in, blk.width_in, blk.height_in,
                    ob.left_in, ob.top_in, ob.width_in, ob.height_in,
                )
                cover_ratio = inter / area_t
                if cover_ratio >= 0.35:
                    issues.append(
                        LintIssue(
                            rule="TEXT_OCCLUDED",
                            severity="error",
                            slide_index=slide.index,
                            shape_name=blk.shape_name,
                            bbox_norm=(blk.left_norm, blk.top_norm, blk.width_norm, blk.height_norm),
                            message=(
                                f"Text in '{blk.shape_name}' is {cover_ratio * 100:.0f}% covered by "
                                f"higher z-order {'image' if ob.is_picture else 'opaque shape'} '{ob.shape_name}'."
                            ),
                        )
                    )
                    break

    return issues


def filter_new_lint_issues(
    baseline_issues: Sequence[LintIssue],
    current_issues: Sequence[LintIssue],
    alignments: Sequence[SlideAlignment] | None = None,
) -> list[LintIssue]:
    """Return only newly introduced or worsened lint issues relative to baseline."""
    # Map after_index -> before_index using alignments if provided
    after_to_before: dict[int, int | None] = {}
    if alignments is not None:
        for a in alignments:
            if a.after_index is not None:
                after_to_before[a.after_index] = a.before_index
    else:
        for iss in current_issues:
            after_to_before[iss.slide_index] = iss.slide_index

    severity_rank = {"info": 0, "warning": 1, "error": 2}
    baseline_sigs: dict[tuple[int, str, str], int] = {}
    for iss in baseline_issues:
        key = (iss.slide_index, iss.rule, iss.shape_name)
        rank = severity_rank.get(iss.severity, 0)
        baseline_sigs[key] = max(baseline_sigs.get(key, -1), rank)

    new_or_worsened: list[LintIssue] = []
    for iss in current_issues:
        b_idx = after_to_before.get(iss.slide_index)
        if b_idx is None:
            # Added slide: all issues are new
            new_or_worsened.append(iss)
            continue
        key = (b_idx, iss.rule, iss.shape_name)
        prev_rank = baseline_sigs.get(key, -1)
        cur_rank = severity_rank.get(iss.severity, 0)
        if cur_rank > prev_rank:
            new_or_worsened.append(iss)

    return new_or_worsened
