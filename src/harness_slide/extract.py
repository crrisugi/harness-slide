"""OOXML structured extraction for .pptx slides with column-aware reading order and AST mapping."""

from __future__ import annotations

import ast
import hashlib
import math
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.exc import PackageNotFoundError
from pptx.shapes.shapetree import BaseShapeFactory

from harness_slide.models import (
    ChartSummary,
    DeckSnapshot,
    ShapeBox,
    ShapeKind,
    SlideSnapshot,
    SourceMapping,
    TableSummary,
    TextBlock,
)

EMU_PER_INCH = 914400.0
P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
DGM_NS = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
DSP_NS = "http://schemas.microsoft.com/office/drawing/2008/diagram"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_SHAPE_LOCAL_TAGS = {"sp", "grpSp", "graphicFrame", "cxnSp", "pic"}

_DECORATION_RE = re.compile(r"^[\s\d\W_→←↑↓↔⇒⇐•·—–\-|/\\+=×✓✗★☆●○■□▲△▼▽◆◇※§#]+$")
_PAGE_NUM_RE = re.compile(
    r"^(?:p\.?\s*)?\d{1,3}(?:\s*/\s*\d{1,3})?$",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*|[\u4e00-\u9fff]")

_FOOTER_PLACEHOLDERS = {
    PP_PLACEHOLDER.SLIDE_NUMBER,
    PP_PLACEHOLDER.FOOTER,
    PP_PLACEHOLDER.DATE,
}
_TITLE_PLACEHOLDERS = {
    PP_PLACEHOLDER.TITLE,
    PP_PLACEHOLDER.CENTER_TITLE,
    PP_PLACEHOLDER.VERTICAL_TITLE,
}


def _emu_to_in(value: int | float | None) -> float:
    if value is None:
        return 0.0
    return float(value) / EMU_PER_INCH


def _clean_text(raw: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    cleaned = "\n".join(line for line in lines if line)
    return cleaned.strip()


def _count_chars_and_words(text: str) -> tuple[int, int]:
    compact = re.sub(r"\s+", "", text)
    words = _WORD_RE.findall(text)
    return len(compact), len(words)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_section_map(prs: Presentation) -> tuple[dict[int, str], list[str]]:
    """Parse PowerPoint 2010+ p14:sectionLst mapping slide_id -> section name."""
    section_map: dict[int, str] = {}
    ordered_sections: list[str] = []
    root = prs.element
    for sec in root.iter(f"{{{P14_NS}}}section"):
        name = (sec.get("name") or "").strip()
        if not name:
            continue
        if name not in ordered_sections:
            ordered_sections.append(name)
        for sld_id_el in sec.iter(f"{{{P14_NS}}}sldId"):
            raw_id = sld_id_el.get("id")
            if raw_id and raw_id.isdigit():
                section_map[int(raw_id)] = name
    return section_map, ordered_sections


def _find_placeholder_source(shape: Any, slide: Any | None) -> Any | None:
    """Find matching placeholder on slide_layout or slide_master for inherited geometry/style."""
    if slide is None or not getattr(shape, "is_placeholder", False):
        return None
    try:
        ph_fmt = shape.placeholder_format
        ph_idx = ph_fmt.idx if ph_fmt is not None else None
        ph_type = ph_fmt.type if ph_fmt is not None else None
    except Exception:
        return None

    layout = getattr(slide, "slide_layout", None)
    containers: list[Any] = []
    if layout is not None:
        containers.append(getattr(layout, "placeholders", ()))
        master = getattr(layout, "slide_master", None)
        if master is not None:
            containers.append(getattr(master, "placeholders", ()))

    for phs in containers:
        if ph_idx is not None:
            for cand in phs:
                try:
                    if cand.placeholder_format.idx == ph_idx:
                        return cand
                except Exception:
                    continue
        if ph_type is not None:
            for cand in phs:
                try:
                    if cand.placeholder_format.type == ph_type:
                        return cand
                except Exception:
                    continue
    return None


def _extract_font_size_pt(shape: Any, slide: Any | None = None) -> float | None:
    """Return representative maximum font size (pt) across runs, paragraphs, or inherited layout/master styles."""
    if not getattr(shape, "has_text_frame", False):
        return None
    sizes: list[float] = []
    tf = shape.text_frame
    for para in tf.paragraphs:
        para_size = para.font.size.pt if para.font and para.font.size else None
        for run in para.runs:
            if not run.text or not run.text.strip():
                continue
            if run.font and run.font.size:
                sizes.append(float(run.font.size.pt))
            elif para_size is not None:
                sizes.append(float(para_size))
        if not para.runs and para.text.strip() and para_size is not None:
            sizes.append(float(para_size))
    if sizes:
        return max(sizes)
    # Inspect raw XML defRPr / rPr sz attributes (in hundredths of a point)
    for tag in (f"{{{A_NS}}}rPr", f"{{{A_NS}}}defRPr"):
        for el in shape._element.iter(tag):
            sz = el.get("sz")
            if sz and sz.isdigit():
                sizes.append(int(sz) / 100.0)
    if sizes:
        return max(sizes)

    # Inherit from layout/master placeholder lstStyle or master txStyles
    ph_src = _find_placeholder_source(shape, slide)
    if ph_src is not None:
        for tag in (f"{{{A_NS}}}defRPr", f"{{{A_NS}}}rPr"):
            for el in ph_src._element.iter(tag):
                sz = el.get("sz")
                if sz and sz.isdigit():
                    sizes.append(int(sz) / 100.0)
        if sizes:
            return max(sizes)

    if slide is not None:
        try:
            master = slide.slide_layout.slide_master
            tx_styles = master._element.find(f"{{{P_NS}}}txStyles")
            if tx_styles is not None:
                ph_type = _get_placeholder_type(shape)
                style_tag = "otherStyle"
                if ph_type in _TITLE_PLACEHOLDERS or ph_type == PP_PLACEHOLDER.SUBTITLE:
                    style_tag = "titleStyle"
                elif ph_type is not None:
                    style_tag = "bodyStyle"
                style_el = tx_styles.find(f"{{{P_NS}}}{style_tag}")
                if style_el is not None:
                    for el in style_el.iter(f"{{{A_NS}}}defRPr"):
                        sz = el.get("sz")
                        if sz and sz.isdigit():
                            return int(sz) / 100.0
        except Exception:
            pass
    return None


def _extract_xml_paragraphs_text(root: Any) -> str:
    """Extract cleaned text from <a:p> paragraphs including DrawingML <a:t> and OMML math <m:t>."""
    if root is None:
        return ""
    paras = list(root.iter(f"{{{A_NS}}}p"))
    if paras:
        lines: list[str] = []
        for p in paras:
            chunks: list[str] = []
            for el in p.iter():
                if el.tag in (f"{{{A_NS}}}t", f"{{{M_NS}}}t") and el.text:
                    chunks.append(el.text)
            line = "".join(chunks).strip()
            if line:
                lines.append(line)
        return _clean_text("\n".join(lines))
    chunks = [el.text for el in root.iter() if el.tag in (f"{{{A_NS}}}t", f"{{{M_NS}}}t") and el.text]
    return _clean_text("".join(chunks))


def _extract_shape_text(shp: Any) -> str:
    """Extract shape text including text_frame content and OMML math (<m:t>) fallback."""
    el = getattr(shp, "_element", None)
    has_math = el is not None and next(el.iter(f"{{{M_NS}}}t"), None) is not None
    tf_text = ""
    if getattr(shp, "has_text_frame", False):
        try:
            tf_text = _clean_text(shp.text_frame.text)
        except Exception:
            tf_text = ""
    if tf_text and not has_math:
        return tf_text
    if el is not None:
        xml_text = _extract_xml_paragraphs_text(el)
        if xml_text:
            return xml_text
    return tf_text


def estimate_text_height_in(text: str, width_in: float, font_size_pt: float) -> float:
    """Conservative visual line-wrap height estimate for mixed CJK/Latin text."""
    usable_w_pt = max(12.0, (width_in - 0.14) * 72.0)
    total_lines = 0
    for para in text.split("\n"):
        if not para.strip():
            total_lines += 1
            continue
        em_units = 0.0
        for ch in para:
            code = ord(ch)
            is_cjk = (
                0x4E00 <= code <= 0x9FFF
                or 0x3400 <= code <= 0x4DBF
                or 0xF900 <= code <= 0xFAFF
                or 0x3000 <= code <= 0x303F
                or 0xFF00 <= code <= 0xFFEF
            )
            em_units += 1.02 if is_cjk else 0.56
        line_px = em_units * font_size_pt
        total_lines += max(1, math.ceil(line_px / usable_w_pt))
    line_height_in = (font_size_pt * 1.22) / 72.0
    return total_lines * line_height_in + 0.08


def _compute_hit_vertical_bounds(
    shp: Any,
    text: str,
    abs_t: float,
    abs_w: float,
    abs_h: float,
    font_pt: float | None,
    slide_h_in: float,
) -> tuple[float | None, float | None]:
    """Compute expanded vertical hit-test bounds when visual text overflows declared OOXML box height."""
    if not text.strip() or abs_w <= 0.1 or slide_h_in <= 0.0:
        return None, None
    est_h = estimate_text_height_in(text, abs_w, font_pt or 14.0)
    if abs_h > 0.02 and est_h <= abs_h * 1.15:
        return None, None

    anchor = "t"
    try:
        el = getattr(shp, "_element", None)
        body_pr = el.find(f".//{{{A_NS}}}bodyPr") if el is not None else None
        if body_pr is not None and body_pr.get("anchor"):
            anchor = str(body_pr.get("anchor"))
    except Exception:
        pass

    hit_h = max(abs_h, min(est_h, slide_h_in))
    if anchor == "b":
        hit_t = max(0.0, abs_t + abs_h - hit_h)
    elif anchor == "ctr":
        hit_t = max(0.0, abs_t + (abs_h - hit_h) / 2.0)
    else:
        hit_t = max(0.0, abs_t)
    hit_h = min(hit_h, max(0.01, slide_h_in - hit_t))
    return hit_t / slide_h_in, hit_h / slide_h_in


def _get_placeholder_type(shape: Any) -> Any | None:
    try:
        if shape.is_placeholder and shape.placeholder_format is not None:
            return shape.placeholder_format.type
    except Exception:
        return None
    return None


def _has_embedded_picture(shape: Any) -> bool:
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        return True
    try:
        for _ in shape._element.iter(f"{{{A_NS}}}blip"):
            return True
    except Exception:
        return False
    return False


def _extract_color_sig(parent: Any) -> str:
    """Extract compact RGB or theme color token from an OOXML fill/line/rPr element."""
    if parent is None:
        return ""
    srgb = parent.find(f"{{{A_NS}}}srgbClr")
    if srgb is not None:
        val = srgb.get("val", "")
        alpha_el = srgb.find(f"{{{A_NS}}}alpha")
        alpha = f"@{alpha_el.get('val')}" if alpha_el is not None and alpha_el.get("val") else ""
        return f"#{val}{alpha}"
    scheme = parent.find(f"{{{A_NS}}}schemeClr")
    if scheme is not None:
        val = scheme.get("val", "")
        return f"${val}"
    return ""


def _extract_shape_style_sig(shape: Any) -> str:
    """Build a compact deterministic style signature for fill, border, and primary run formatting."""
    parts: list[str] = []
    try:
        el = shape._element
        sp_pr = el.find(f"{{{A_NS}}}spPr")
        if sp_pr is None:
            for child in el:
                if child.tag.endswith("}spPr"):
                    sp_pr = child
                    break
        if sp_pr is not None:
            if sp_pr.find(f"{{{A_NS}}}noFill") is not None:
                parts.append("fill:none")
            elif (solid := sp_pr.find(f"{{{A_NS}}}solidFill")) is not None:
                parts.append(f"fill:{_extract_color_sig(solid) or 'solid'}")
            elif sp_pr.find(f"{{{A_NS}}}gradFill") is not None:
                parts.append("fill:grad")
            ln = sp_pr.find(f"{{{A_NS}}}ln")
            if ln is not None:
                lw = ln.get("w", "")
                l_solid = ln.find(f"{{{A_NS}}}solidFill")
                l_col = _extract_color_sig(l_solid) if l_solid is not None else ""
                if lw or l_col:
                    parts.append(f"ln:{lw}/{l_col}")
        if getattr(shape, "has_text_frame", False):
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    if run.text and run.text.strip():
                        rpr = run._r.find(f"{{{A_NS}}}rPr") if hasattr(run, "_r") else None
                        t_col = ""
                        if rpr is not None:
                            t_solid = rpr.find(f"{{{A_NS}}}solidFill")
                            if t_solid is not None:
                                t_col = _extract_color_sig(t_solid)
                        bold = "B" if run.font.bold else ""
                        ital = "I" if run.font.italic else ""
                        fname = run.font.name or ""
                        fsize = f"{run.font.size.pt:.1f}" if run.font.size else ""
                        parts.append(f"txt:{fname}/{fsize}/{bold}{ital}/{t_col}")
                        break
                if any(p.startswith("txt:") for p in parts):
                    break
    except Exception:
        pass
    return "|".join(parts)


@dataclass(frozen=True)
class Transform2D:
    """2D affine transform matrix [a b tx; c d ty; 0 0 1] in slide inch coordinates."""

    a: float = 1.0
    b: float = 0.0
    tx: float = 0.0
    c: float = 0.0
    d: float = 1.0
    ty: float = 0.0

    @classmethod
    def identity(cls) -> Transform2D:
        return cls()

    def compose(self, inner: Transform2D) -> Transform2D:
        return Transform2D(
            a=self.a * inner.a + self.b * inner.c,
            b=self.a * inner.b + self.b * inner.d,
            tx=self.a * inner.tx + self.b * inner.ty + self.tx,
            c=self.c * inner.a + self.d * inner.c,
            d=self.c * inner.b + self.d * inner.d,
            ty=self.c * inner.tx + self.d * inner.ty + self.ty,
        )

    def apply_point(self, x: float, y: float) -> tuple[float, float]:
        return (self.a * x + self.b * y + self.tx, self.c * x + self.d * y + self.ty)

    def rect_aabb(self, x: float, y: float, w: float, h: float) -> tuple[float, float, float, float]:
        corners = (
            self.apply_point(x, y),
            self.apply_point(x + w, y),
            self.apply_point(x, y + h),
            self.apply_point(x + w, y + h),
        )
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        return (min_x, min_y, max(0.0, max_x - min_x), max(0.0, max_y - min_y))


def _read_xfrm_element(xfrm_el: Any) -> tuple[float, float, float, float, float, bool, bool] | None:
    """Parse (x_in, y_in, w_in, h_in, rot_deg, flip_h, flip_v) from an <a:xfrm>/<p:xfrm> element."""
    if xfrm_el is None:
        return None
    off = xfrm_el.find(f"{{{A_NS}}}off")
    ext = xfrm_el.find(f"{{{A_NS}}}ext")
    if off is None or ext is None:
        return None
    raw_rot = xfrm_el.get("rot")
    rot_deg = (int(raw_rot) / 60000.0) if raw_rot and raw_rot.lstrip("-").isdigit() else 0.0
    flip_h = xfrm_el.get("flipH") in ("1", "true")
    flip_v = xfrm_el.get("flipV") in ("1", "true")
    return (
        _emu_to_in(int(off.get("x", 0))),
        _emu_to_in(int(off.get("y", 0))),
        _emu_to_in(int(ext.get("cx", 0))),
        _emu_to_in(int(ext.get("cy", 0))),
        rot_deg,
        flip_h,
        flip_v,
    )


def _local_box_transform(
    x: float,
    y: float,
    w: float,
    h: float,
    rot_deg: float,
    flip_h: bool,
    flip_v: bool,
) -> Transform2D:
    if abs(rot_deg) < 1e-6 and not flip_h and not flip_v:
        return Transform2D.identity()
    cx = x + w / 2.0
    cy = y + h / 2.0
    sx = -1.0 if flip_h else 1.0
    sy = -1.0 if flip_v else 1.0
    rad = math.radians(rot_deg)
    cos_r = math.cos(rad)
    sin_r = math.sin(rad)
    # R * S centered at (cx, cy)
    a = cos_r * sx
    b = -sin_r * sy
    c = sin_r * sx
    d = cos_r * sy
    tx = cx - (a * cx + b * cy)
    ty = cy - (c * cx + d * cy)
    return Transform2D(a=a, b=b, tx=tx, c=c, d=d, ty=ty)


def compose_group_transform(parent_xfrm: Transform2D, group_shape: Any) -> Transform2D:
    """Compose a group's chOff/chExt -> off/ext scaling and group rotation/flip onto parent_xfrm."""
    try:
        grp_sp_pr = group_shape._element.find(f"{{{P_NS}}}grpSpPr")
        xfrm = grp_sp_pr.find(f"{{{A_NS}}}xfrm") if grp_sp_pr is not None else None
        geom = _read_xfrm_element(xfrm)
        if geom is not None and xfrm is not None:
            gx, gy, gex, gey, grot, gfh, gfv = geom
            ch_off = xfrm.find(f"{{{A_NS}}}chOff")
            ch_ext = xfrm.find(f"{{{A_NS}}}chExt")
            if ch_off is not None and ch_ext is not None:
                gchx = _emu_to_in(int(ch_off.get("x", 0)))
                gchy = _emu_to_in(int(ch_off.get("y", 0)))
                gchex = _emu_to_in(int(ch_ext.get("cx", 0)))
                gchey = _emu_to_in(int(ch_ext.get("cy", 0)))
                sx = (gex / gchex) if gchex > 0 else 1.0
                sy = (gey / gchey) if gchey > 0 else 1.0
                scale_t = Transform2D(
                    a=sx,
                    b=0.0,
                    tx=gx - gchx * sx,
                    c=0.0,
                    d=sy,
                    ty=gy - gchy * sy,
                )
                grp_rot_t = _local_box_transform(gx, gy, gex, gey, grot, gfh, gfv)
                return parent_xfrm.compose(grp_rot_t).compose(scale_t)
    except Exception:
        pass
    raw_l = _emu_to_in(getattr(group_shape, "left", 0))
    raw_t = _emu_to_in(getattr(group_shape, "top", 0))
    return parent_xfrm.compose(Transform2D(tx=raw_l, ty=raw_t))


def _find_xfrm_for_shape(shp: Any) -> Any | None:
    el = getattr(shp, "_element", None)
    if el is None:
        return None
    for child in el:
        if child.tag.endswith("}spPr"):
            xf = child.find(f"{{{A_NS}}}xfrm")
            if xf is not None:
                return xf
    xf_direct = el.find(f"{{{P_NS}}}xfrm")
    if xf_direct is not None:
        return xf_direct
    return el.find(f"{{{A_NS}}}xfrm")


def resolve_shape_local_geom(
    shp: Any,
    slide: Any | None = None,
) -> tuple[float, float, float, float, float, bool, bool]:
    """Resolve shape local (x, y, w, h, rot_deg, flip_h, flip_v), falling back to layout/master placeholder."""
    rot_deg = 0.0
    flip_h = False
    flip_v = False
    xf_geom = _read_xfrm_element(_find_xfrm_for_shape(shp))
    if xf_geom is not None:
        x, y, w, h, rot_deg, flip_h, flip_v = xf_geom
    else:
        x = _emu_to_in(getattr(shp, "left", 0))
        y = _emu_to_in(getattr(shp, "top", 0))
        w = _emu_to_in(getattr(shp, "width", 0))
        h = _emu_to_in(getattr(shp, "height", 0))

    if w <= 0.01 and h <= 0.01:
        px = _emu_to_in(getattr(shp, "left", 0))
        py = _emu_to_in(getattr(shp, "top", 0))
        pw = _emu_to_in(getattr(shp, "width", 0))
        ph = _emu_to_in(getattr(shp, "height", 0))
        if pw > 0.01 or ph > 0.01:
            x, y, w, h = px, py, pw, ph
        elif slide is not None and getattr(shp, "is_placeholder", False):
            ph_src = _find_placeholder_source(shp, slide)
            if ph_src is not None:
                ph_xf = _read_xfrm_element(_find_xfrm_for_shape(ph_src))
                if ph_xf is not None:
                    return ph_xf
                return (
                    _emu_to_in(getattr(ph_src, "left", 0)),
                    _emu_to_in(getattr(ph_src, "top", 0)),
                    _emu_to_in(getattr(ph_src, "width", 0)),
                    _emu_to_in(getattr(ph_src, "height", 0)),
                    0.0,
                    False,
                    False,
                )
    return x, y, w, h, rot_deg, flip_h, flip_v


def transform_shape_aabb(
    shp: Any,
    parent_xfrm: Transform2D,
    slide: Any | None = None,
) -> tuple[float, float, float, float]:
    """Compute axis-aligned bounding box in slide inches after rotation, flip, and ancestor group transforms."""
    lx, ly, lw, lh, rot_deg, flip_h, flip_v = resolve_shape_local_geom(shp, slide=slide)
    local_t = _local_box_transform(lx, ly, lw, lh, rot_deg, flip_h, flip_v)
    return parent_xfrm.compose(local_t).rect_aabb(lx, ly, lw, lh)


def iter_container_shapes(shapes_collection: Any) -> list[Any]:
    """Iterate direct child shapes in spTree/grpSp, unwrapping <mc:AlternateContent> Choice/Fallback."""
    existing = list(shapes_collection)
    container = getattr(shapes_collection, "_spTree", None)
    if container is None:
        container = getattr(shapes_collection, "_grpSp", None)
    parent = getattr(shapes_collection, "_parent", None)
    if container is None or parent is None:
        return existing

    by_el = {getattr(s, "_element", None): s for s in existing}
    out: list[Any] = []
    for child in container:
        local = child.tag.rsplit("}", 1)[-1]
        if local in _SHAPE_LOCAL_TAGS:
            shp = by_el.get(child)
            if shp is None:
                try:
                    shp = BaseShapeFactory(child, parent)
                except Exception:
                    shp = None
            if shp is not None:
                out.append(shp)
        elif child.tag == f"{{{MC_NS}}}AlternateContent":
            wrapped_branch: list[Any] = []
            for branch_tag in (f"{{{MC_NS}}}Choice", f"{{{MC_NS}}}Fallback"):
                branch = child.find(branch_tag)
                if branch is None:
                    continue
                candidates: list[Any] = []
                for sub in branch:
                    sub_local = sub.tag.rsplit("}", 1)[-1]
                    if sub_local not in _SHAPE_LOCAL_TAGS:
                        continue
                    try:
                        candidates.append(by_el.get(sub) or BaseShapeFactory(sub, parent))
                    except Exception:
                        continue
                if candidates:
                    wrapped_branch = candidates
                    break
            out.extend(wrapped_branch)
    return out


def _read_group_xfrm(group_shape: Any) -> tuple[float, float, float, float, float, float, float, float] | None:
    """Extract (off_x, off_y, ext_x, ext_y, ch_off_x, ch_off_y, ch_ext_x, ch_ext_y) in inches."""
    try:
        grp_sp_pr = group_shape._element.find(f"{{{P_NS}}}grpSpPr")
        if grp_sp_pr is None:
            return None
        xfrm = grp_sp_pr.find(f"{{{A_NS}}}xfrm")
        if xfrm is None:
            return None
        off = xfrm.find(f"{{{A_NS}}}off")
        ext = xfrm.find(f"{{{A_NS}}}ext")
        ch_off = xfrm.find(f"{{{A_NS}}}chOff")
        ch_ext = xfrm.find(f"{{{A_NS}}}chExt")
        if off is None or ext is None or ch_off is None or ch_ext is None:
            return None
        return (
            _emu_to_in(int(off.get("x", 0))),
            _emu_to_in(int(off.get("y", 0))),
            _emu_to_in(int(ext.get("cx", 0))),
            _emu_to_in(int(ext.get("cy", 0))),
            _emu_to_in(int(ch_off.get("x", 0))),
            _emu_to_in(int(ch_off.get("y", 0))),
            _emu_to_in(int(ch_ext.get("cx", 0))),
            _emu_to_in(int(ch_ext.get("cy", 0))),
        )
    except Exception:
        return None


def _extract_table_cell_boxes(
    shp: Any,
    abs_l: float,
    abs_t: float,
    abs_w: float,
    abs_h: float,
    cur_z: int,
    slide_w_in: float,
    slide_h_in: float,
    max_cells: int = 120,
) -> list[ShapeBox]:
    """Extract cell-level text ShapeBoxes for native tables (handling gridSpan/rowSpan and merged cells)."""
    out: list[ShapeBox] = []
    try:
        tbl_el = shp.table._tbl
    except Exception:
        return out

    tbl_grid = tbl_el.find(f"{{{A_NS}}}tblGrid")
    col_widths_raw: list[float] = []
    if tbl_grid is not None:
        for gc in tbl_grid.findall(f"{{{A_NS}}}gridCol"):
            w_val = gc.get("w")
            col_widths_raw.append(float(int(w_val)) if w_val and w_val.isdigit() else 0.0)

    tr_els = tbl_el.findall(f"{{{A_NS}}}tr")
    if not tr_els:
        return out

    row_heights_raw: list[float] = []
    for tr in tr_els:
        h_val = tr.get("h")
        row_heights_raw.append(float(int(h_val)) if h_val and h_val.isdigit() else 0.0)

    n_cols = len(col_widths_raw) or max((len(tr.findall(f"{{{A_NS}}}tc")) for tr in tr_els), default=0)
    if n_cols <= 0 or abs_w <= 0.01 or abs_h <= 0.01:
        return out
    if len(col_widths_raw) < n_cols:
        col_widths_raw.extend([0.0] * (n_cols - len(col_widths_raw)))

    total_col = sum(w for w in col_widths_raw if w > 0)
    if total_col > 0:
        col_ws = [abs_w * (w / total_col) if w > 0 else (abs_w / n_cols) for w in col_widths_raw]
    else:
        col_ws = [abs_w / n_cols] * n_cols

    n_rows = len(tr_els)
    total_row = sum(h for h in row_heights_raw if h > 0)
    if total_row > 0:
        row_hs = [abs_h * (h / total_row) if h > 0 else (abs_h / n_rows) for h in row_heights_raw]
    else:
        row_hs = [abs_h / n_rows] * n_rows

    col_xs = [abs_l]
    for w in col_ws[:-1]:
        col_xs.append(col_xs[-1] + w)
    row_ys = [abs_t]
    for h in row_hs[:-1]:
        row_ys.append(row_ys[-1] + h)

    tbl_name = getattr(shp, "name", None) or f"table_{cur_z}"
    for r_idx, tr in enumerate(tr_els):
        tc_els = tr.findall(f"{{{A_NS}}}tc")
        for c_idx, tc in enumerate(tc_els):
            if c_idx >= n_cols:
                break
            if tc.get("hMerge") in ("1", "true") or tc.get("vMerge") in ("1", "true"):
                continue
            cell_txt = _extract_xml_paragraphs_text(tc.find(f"{{{A_NS}}}txBody"))
            if not cell_txt:
                continue
            raw_gs = tc.get("gridSpan")
            raw_rs = tc.get("rowSpan")
            gspan = max(1, int(raw_gs)) if raw_gs and raw_gs.isdigit() else 1
            rspan = max(1, int(raw_rs)) if raw_rs and raw_rs.isdigit() else 1
            c_end = min(n_cols, c_idx + gspan)
            r_end = min(n_rows, r_idx + rspan)
            cx = col_xs[c_idx]
            cy = row_ys[r_idx]
            cw = sum(col_ws[c_idx:c_end])
            ch = sum(row_hs[r_idx:r_end])
            if cw <= 0.01 or ch <= 0.01:
                continue
            out.append(
                ShapeBox(
                    shape_id=None,
                    shape_name=f"{tbl_name} [R{r_idx + 1}C{c_idx + 1}]",
                    kind="text",
                    left_in=cx,
                    top_in=cy,
                    width_in=cw,
                    height_in=ch,
                    left_norm=cx / slide_w_in if slide_w_in > 0 else 0.0,
                    top_norm=cy / slide_h_in if slide_h_in > 0 else 0.0,
                    width_norm=cw / slide_w_in if slide_w_in > 0 else 0.0,
                    height_norm=ch / slide_h_in if slide_h_in > 0 else 0.0,
                    z_order=cur_z,
                    text_preview=cell_txt[:80],
                )
            )
            if len(out) >= max_cells:
                return out
    return out


def _extract_smartart_shapes(
    shp: Any,
    slide: Any,
    abs_l: float,
    abs_t: float,
    abs_w: float,
    abs_h: float,
    cur_z: int,
    slide_w_in: float,
    slide_h_in: float,
) -> tuple[list[ShapeBox], str]:
    """Extract SmartArt (dgm:relIds) node geometry from dsp:drawing or fallback text from r:dm data XML."""
    el = getattr(shp, "_element", None)
    if el is None:
        return [], ""
    rel_ids = el.find(f".//{{{DGM_NS}}}relIds")
    if rel_ids is None:
        return [], ""

    slide_part = getattr(slide, "part", None)
    if slide_part is None:
        return [], ""

    dm_rid = rel_ids.get(f"{{{R_NS}}}dm")
    dm_root = None
    drawing_rid: str | None = None
    if dm_rid:
        try:
            dm_part = slide_part.related_part(dm_rid)
            dm_root = ET.fromstring(dm_part.blob)
            ext = dm_root.find(f".//{{{DSP_NS}}}dataModelExt")
            if ext is not None and ext.get("relId"):
                drawing_rid = ext.get("relId")
        except Exception:
            dm_root = None

    drawing_root = None
    if drawing_rid and drawing_rid in slide_part.rels:
        try:
            drawing_root = ET.fromstring(slide_part.related_part(drawing_rid).blob)
        except Exception:
            drawing_root = None
    if drawing_root is None:
        try:
            for rel in slide_part.rels.values():
                if str(getattr(rel, "reltype", "")).endswith("diagramDrawing"):
                    drawing_root = ET.fromstring(rel.target_part.blob)
                    break
        except Exception:
            drawing_root = None

    frame_name = getattr(shp, "name", None) or f"diagram_{cur_z}"
    node_boxes: list[ShapeBox] = []
    node_texts: list[str] = []

    if drawing_root is not None:
        raw_nodes: list[tuple[str, float, float, float, float, str]] = []
        for idx_n, sp in enumerate(drawing_root.findall(f".//{{{DSP_NS}}}sp"), start=1):
            sp_pr = sp.find(f"{{{DSP_NS}}}spPr")
            xfrm = sp_pr.find(f"{{{A_NS}}}xfrm") if sp_pr is not None else None
            geom = _read_xfrm_element(xfrm)
            if geom is None:
                continue
            nx, ny, nw, nh, rot_deg, flip_h, flip_v = geom
            if abs(rot_deg) >= 1e-6 or flip_h or flip_v:
                nx, ny, nw, nh = _local_box_transform(nx, ny, nw, nh, rot_deg, flip_h, flip_v).rect_aabb(
                    nx, ny, nw, nh
                )
            tx_body = sp.find(f"{{{DSP_NS}}}txBody")
            if tx_body is None:
                tx_body = sp.find(f"{{{P_NS}}}txBody")
            txt = _extract_xml_paragraphs_text(tx_body)
            if not txt or nw <= 0.01 or nh <= 0.01:
                continue
            c_nv_pr = sp.find(f".//{{{DSP_NS}}}cNvPr")
            n_name = (c_nv_pr.get("name") if c_nv_pr is not None else None) or f"Node {idx_n}"
            raw_nodes.append((n_name, nx, ny, nw, nh, txt))

        if raw_nodes:
            min_x = min(n[1] for n in raw_nodes)
            min_y = min(n[2] for n in raw_nodes)
            max_x = max(n[1] + n[3] for n in raw_nodes)
            max_y = max(n[2] + n[4] for n in raw_nodes)
            is_frame_local = (
                min_x >= -0.15
                and min_y >= -0.15
                and max_x <= abs_w + 0.25
                and max_y <= abs_h + 0.25
            )
            span_w = max(0.01, max_x - min_x)
            span_h = max(0.01, max_y - min_y)

            for n_name, nx, ny, nw, nh, txt in raw_nodes:
                if is_frame_local:
                    mx = abs_l + nx
                    my = abs_t + ny
                    mw = nw
                    mh = nh
                else:
                    mx = abs_l + ((nx - min_x) / span_w) * abs_w
                    my = abs_t + ((ny - min_y) / span_h) * abs_h
                    mw = (nw / span_w) * abs_w
                    mh = (nh / span_h) * abs_h
                node_texts.append(txt)
                node_boxes.append(
                    ShapeBox(
                        shape_id=None,
                        shape_name=f"{frame_name} · {n_name}",
                        kind="text",
                        left_in=mx,
                        top_in=my,
                        width_in=mw,
                        height_in=mh,
                        left_norm=mx / slide_w_in if slide_w_in > 0 else 0.0,
                        top_norm=my / slide_h_in if slide_h_in > 0 else 0.0,
                        width_norm=mw / slide_w_in if slide_w_in > 0 else 0.0,
                        height_norm=mh / slide_h_in if slide_h_in > 0 else 0.0,
                        z_order=cur_z,
                        text_preview=txt[:80],
                    )
                )

    if node_texts:
        return node_boxes, "\n".join(node_texts)

    if dm_root is not None:
        fallback_txt = _extract_xml_paragraphs_text(dm_root)
        if fallback_txt:
            return [], fallback_txt

    return [], ""


def _extract_table(shape: Any, left_in: float, top_in: float, width_in: float, height_in: float) -> TableSummary | None:
    try:
        table = shape.table
        cells: list[list[str]] = []
        for row in table.rows:
            row_vals = [_clean_text(cell.text) for cell in row.cells]
            cells.append(row_vals)
        return TableSummary(
            rows=len(cells),
            cols=len(cells[0]) if cells else 0,
            cells=cells,
            left_in=left_in,
            top_in=top_in,
            width_in=width_in,
            height_in=height_in,
            shape_name=shape.name or "",
        )
    except Exception:
        return None


def _extract_chart(shape: Any) -> ChartSummary | None:
    try:
        chart = shape.chart
        title = ""
        try:
            if chart.has_title and chart.chart_title and chart.chart_title.has_text_frame:
                title = _clean_text(chart.chart_title.text_frame.text)
        except Exception:
            title = ""
        try:
            chart_type = str(chart.chart_type).split(".")[-1]
        except Exception:
            chart_type = "UNKNOWN"
        series_names: list[str] = []
        categories: list[str] = []
        try:
            for s in chart.series:
                name = _clean_text(str(s.name or ""))
                if name:
                    series_names.append(name)
        except Exception:
            pass
        try:
            if chart.plots:
                cats = chart.plots[0].categories
                if cats is not None:
                    categories = [_clean_text(str(c)) for c in cats if str(c).strip()]
        except Exception:
            pass
        parts: list[str] = []
        if title:
            parts.append(title)
        if series_names:
            parts.append("Series: " + ", ".join(series_names))
        if categories:
            parts.append("Categories: " + ", ".join(categories[:12]))
        summary_text = " | ".join(parts)
        return ChartSummary(
            title=title,
            chart_type=chart_type,
            series_names=series_names,
            categories=categories,
            summary_text=summary_text,
            shape_name=shape.name or "",
        )
    except Exception:
        return None


def _is_footer_block(
    text: str,
    top_norm: float,
    font_size_pt: float | None,
    ph_type: Any | None,
) -> bool:
    if ph_type in _FOOTER_PLACEHOLDERS:
        return True
    if top_norm >= 0.90 and _PAGE_NUM_RE.match(text.strip()):
        return True
    if top_norm >= 0.92 and len(text) <= 45 and (font_size_pt is None or font_size_pt <= 13.5):
        return True
    return False


def _sort_band_column_aware(blocks: list[TextBlock]) -> list[TextBlock]:
    """Sort body blocks respecting multi-column layouts without shredding columns line-by-line."""
    if len(blocks) <= 1:
        return list(blocks)

    # Split into vertical bands using wide spanning blocks (>= 65% slide width) as dividers
    ordered_by_top = sorted(blocks, key=lambda b: (b.top_in, b.left_in))
    bands: list[tuple[bool, list[TextBlock]]] = []  # (is_span, items)
    current_group: list[TextBlock] = []
    for blk in ordered_by_top:
        if blk.width_norm >= 0.65:
            if current_group:
                bands.append((False, current_group))
                current_group = []
            bands.append((True, [blk]))
        else:
            current_group.append(blk)
    if current_group:
        bands.append((False, current_group))

    result: list[TextBlock] = []
    for is_span, group in bands:
        if is_span or len(group) <= 1:
            for b in group:
                b.column_idx = 0
                result.append(b)
            continue

        # Cluster narrower blocks by X-interval projection to detect columns
        by_left = sorted(group, key=lambda b: (b.left_in, b.top_in))
        columns: list[list[TextBlock]] = []
        col_max_right: list[float] = []
        for blk in by_left:
            blk_right = blk.left_in + max(blk.width_in, 0.2)
            if not columns:
                columns.append([blk])
                col_max_right.append(blk_right)
            else:
                # Start a new column when there is a horizontal gap or non-overlap
                if blk.left_in >= col_max_right[-1] - 0.08:
                    columns.append([blk])
                    col_max_right.append(blk_right)
                else:
                    columns[-1].append(blk)
                    col_max_right[-1] = max(col_max_right[-1], blk_right)

        # Confirm real multi-column structure: at least 2 columns with vertical overlap across columns
        is_multi_col = False
        if len(columns) >= 2:
            y_ranges = [
                (min(b.top_in for b in col), max(b.top_in + max(b.height_in, 0.1) for b in col))
                for col in columns
            ]
            for i in range(len(y_ranges) - 1):
                overlap = min(y_ranges[i][1], y_ranges[i + 1][1]) - max(y_ranges[i][0], y_ranges[i + 1][0])
                if overlap > 0.15:
                    is_multi_col = True
                    break

        if is_multi_col:
            for col_idx, col in enumerate(columns):
                col_sorted = sorted(col, key=lambda b: (round(b.top_in * 4.0) / 4.0, b.left_in))
                for b in col_sorted:
                    b.column_idx = col_idx
                    result.append(b)
        else:
            band_sorted = sorted(group, key=lambda b: (round(b.top_in * 4.0) / 4.0, b.left_in))
            for b in band_sorted:
                b.column_idx = 0
                result.append(b)

    return result


def _order_slide_blocks(blocks: list[TextBlock]) -> list[TextBlock]:
    top_span: list[TextBlock] = []
    bottom_span: list[TextBlock] = []
    body: list[TextBlock] = []

    for blk in blocks:
        if blk.is_kicker or blk.is_title or (blk.top_norm < 0.20 and blk.width_norm >= 0.45):
            top_span.append(blk)
        elif blk.top_norm >= 0.80 and blk.width_norm >= 0.60:
            bottom_span.append(blk)
        else:
            body.append(blk)

    top_span.sort(key=lambda b: (round(b.top_in * 4.0) / 4.0, b.left_in))
    bottom_span.sort(key=lambda b: (round(b.top_in * 4.0) / 4.0, b.left_in))
    body_sorted = _sort_band_column_aware(body)
    return top_span + body_sorted + bottom_span


def _detect_title_and_kicker(
    content_blocks: list[TextBlock],
    ph_types_by_obj_id: dict[int, Any],
) -> tuple[str, str]:
    """Dynamically identify slide title and optional kicker with zero hardcoded business rules."""
    if not content_blocks:
        return "", ""

    def _is_valid_title_candidate(b: TextBlock) -> bool:
        if b.kind in ("table", "chart", "note"):
            return False
        t = b.text.strip()
        if not t or _DECORATION_RE.match(t):
            return False
        return True

    # 1. Prefer explicit PowerPoint Title / Center Title placeholder if valid
    title_block: TextBlock | None = None
    for blk in content_blocks:
        if not _is_valid_title_candidate(blk):
            continue
        if ph_types_by_obj_id.get(id(blk)) in _TITLE_PLACEHOLDERS:
            title_block = blk
            break

    # 2. Otherwise select largest-font non-decoration block in top band (top_norm < 0.24)
    if title_block is None:
        top_candidates = [
            b for b in content_blocks if b.top_norm < 0.24 and _is_valid_title_candidate(b)
        ]
        if top_candidates:
            title_block = max(
                top_candidates,
                key=lambda b: (b.font_size_pt or 0.0, -b.top_norm, -b.left_norm),
            )
        else:
            # Cover slide fallback: pick largest-font valid block anywhere in top 60%
            cover_candidates = [
                b for b in content_blocks if b.top_norm < 0.60 and _is_valid_title_candidate(b)
            ]
            if cover_candidates:
                title_block = max(
                    cover_candidates,
                    key=lambda b: (b.font_size_pt or 0.0, -b.top_norm),
                )

    title_text = ""
    kicker_text = ""
    if title_block is not None:
        title_block.is_title = True
        title_text = title_block.text.split("\n")[0].strip()

        # Detect kicker: small concise text above title in top 16%
        title_size = title_block.font_size_pt or 999.0
        kicker_candidates = [
            b
            for b in content_blocks
            if b is not title_block
            and _is_valid_title_candidate(b)
            and b.top_norm < 0.16
            and b.top_in <= title_block.top_in + 0.02
            and len(b.text) <= 60
            and "\n" not in b.text
            and (b.font_size_pt is None or b.font_size_pt < title_size)
        ]
        if kicker_candidates:
            kicker_block = min(kicker_candidates, key=lambda b: (b.top_in, b.left_in))
            kicker_block.is_kicker = True
            kicker_text = kicker_block.text.strip()

    return title_text, kicker_text


def _extract_script_mappings(script_path: Path, slide_count: int) -> list[SourceMapping | None]:
    """Parse a Python build script via AST and map active slide-creating calls in execution order."""
    if not script_path.exists():
        return [None] * slide_count

    try:
        source = script_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(script_path))
    except Exception:
        return [None] * slide_count

    funcs: dict[str, ast.FunctionDef] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            funcs[node.name] = node

    # Determine which functions create a slide (directly calling .add_slide or via a helper)
    direct_slide_creators: set[str] = set()
    calls_by_func: dict[str, list[str]] = {}
    for name, fnode in funcs.items():
        called: list[str] = []
        for sub in ast.walk(fnode):
            if isinstance(sub, ast.Call):
                if isinstance(sub.func, ast.Attribute) and sub.func.attr == "add_slide":
                    direct_slide_creators.add(name)
                elif isinstance(sub.func, ast.Name):
                    called.append(sub.func.id)
        calls_by_func[name] = called

    # Propagate helper slide creators (1-level transitive, excluding entrypoints like main/build)
    entrypoints = {"main", "build", "build_deck", "build_pptx", "generate", "run"}
    slide_builders: set[str] = set(direct_slide_creators)
    changed = True
    while changed:
        changed = False
        for name, called in calls_by_func.items():
            if name in slide_builders or name in entrypoints:
                continue
            if any(c in slide_builders for c in called):
                slide_builders.add(name)
                changed = True

    def _trace_statements(stmts: list[ast.stmt], list_vars: dict[str, list[str]]) -> list[str]:
        seq: list[str] = []
        for stmt in stmts:
            # Track list/tuple assignments of function references: builders = [build_p01, ...]
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, (ast.List, ast.Tuple)):
                fn_names = [
                    elt.id for elt in stmt.value.elts if isinstance(elt, ast.Name) and elt.id in funcs
                ]
                if fn_names:
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name):
                            list_vars[tgt.id] = fn_names
            elif isinstance(stmt, ast.For):
                if isinstance(stmt.iter, ast.Name) and stmt.iter.id in list_vars:
                    for fn_name in list_vars[stmt.iter.id]:
                        if fn_name in slide_builders or fn_name.startswith(("build_", "slide_", "make_")):
                            seq.append(fn_name)
                elif isinstance(stmt.iter, (ast.List, ast.Tuple)):
                    for elt in stmt.iter.elts:
                        if isinstance(elt, ast.Name) and elt.id in funcs:
                            if elt.id in slide_builders or elt.id.startswith(("build_", "slide_", "make_")):
                                seq.append(elt.id)
                else:
                    seq.extend(_trace_statements(stmt.body, dict(list_vars)))
            elif isinstance(stmt, ast.If):
                seq.extend(_trace_statements(stmt.body, dict(list_vars)))
                seq.extend(_trace_statements(stmt.orelse, dict(list_vars)))
            elif isinstance(stmt, ast.With):
                seq.extend(_trace_statements(stmt.body, dict(list_vars)))
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                call = stmt.value
                if isinstance(call.func, ast.Name) and call.func.id in funcs:
                    cname = call.func.id
                    if cname in entrypoints:
                        seq.extend(_trace_statements(funcs[cname].body, dict(list_vars)))
                    elif cname in slide_builders or cname.startswith(("build_", "slide_", "make_")):
                        seq.append(cname)
        return seq

    # Collect module-level lists first
    top_lists: dict[str, list[str]] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, (ast.List, ast.Tuple)):
            fn_names = [
                elt.id for elt in stmt.value.elts if isinstance(elt, ast.Name) and elt.id in funcs
            ]
            if fn_names:
                for tgt in stmt.targets:
                    if isinstance(tgt, ast.Name):
                        top_lists[tgt.id] = fn_names

    # Trace starting from `if __name__ == "__main__":` or main()/build() or module statements
    active_calls: list[str] = []
    for entry_name in ("main", "build", "build_deck", "build_pptx", "generate"):
        if entry_name in funcs:
            active_calls = _trace_statements(funcs[entry_name].body, dict(top_lists))
            if active_calls:
                break
    if not active_calls:
        active_calls = _trace_statements(tree.body, dict(top_lists))

    mappings: list[SourceMapping | None] = [None] * slide_count
    script_str = str(script_path.resolve())
    if active_calls:
        for idx, fn_name in enumerate(active_calls[:slide_count]):
            fnode = funcs[fn_name]
            mappings[idx] = SourceMapping(
                function_name=fn_name,
                line_start=fnode.lineno,
                line_end=getattr(fnode, "end_lineno", fnode.lineno) or fnode.lineno,
                script_path=script_str,
                confidence="call_order",
            )
    return mappings


_OLE2_MAGIC = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
_ENCRYPTED_MARKERS = (
    b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00e\x00d\x00P\x00a\x00c\x00k\x00a\x00g\x00e",
    b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00i\x00o\x00n\x00I\x00n\x00f\x00o",
)


def validate_pptx_file(pptx_path: str | Path) -> Path:
    """Validate that pptx_path exists, is a .pptx file, and has readable OOXML ZIP structure."""
    path = Path(pptx_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Presentation not found: {path}")
    if not path.is_file():
        raise ValueError(f"Expected a .pptx file, got directory or non-file path: {path}")
    if path.suffix.lower() != ".pptx":
        raise ValueError(
            f"Unsupported presentation extension '{path.suffix or '(none)'}': expected a '.pptx' file ({path})."
        )
    if path.stat().st_size == 0:
        raise ValueError(f"Corrupted .pptx file (empty 0-byte file): {path}")

    with path.open("rb") as f:
        header = f.read(65536)
    if header.startswith(_OLE2_MAGIC):
        if any(marker in header for marker in _ENCRYPTED_MARKERS):
            raise ValueError(
                f"Encrypted or password-protected .pptx file is not supported: {path}. "
                "Remove password protection in PowerPoint/WPS and retry."
            )
        raise ValueError(
            f"Unsupported binary Office container (legacy .ppt or encrypted file) with .pptx extension: {path}. "
            "Save as an unencrypted .pptx (OOXML) file and retry."
        )

    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            lower_map = {n.lower(): n for n in names}
            ct_name = lower_map.get("[content_types].xml")
            pres_name = lower_map.get("ppt/presentation.xml")
            if pres_name is None:
                for lname, orig in lower_map.items():
                    if lname.endswith("/presentation.xml"):
                        pres_name = orig
                        break
            if ct_name is None or pres_name is None:
                raise ValueError(
                    f"Invalid .pptx OOXML structure (missing '[Content_Types].xml' or 'ppt/presentation.xml'): {path}"
                )
            try:
                ET.fromstring(zf.read(ct_name))
                ET.fromstring(zf.read(pres_name))
            except RuntimeError as exc:
                if "encrypt" in str(exc).lower():
                    raise ValueError(f"Encrypted .pptx archive is not supported: {path}") from None
                raise ValueError(
                    f"Corrupted or truncated .pptx file (failed to read OOXML package contents): {path}"
                ) from None
            except (zipfile.BadZipFile, KeyError, zlib.error, EOFError, ET.ParseError, OSError):
                raise ValueError(
                    f"Corrupted or truncated .pptx file (failed to read OOXML package contents): {path}"
                ) from None
    except (zipfile.BadZipFile, OSError, EOFError, zlib.error):
        raise ValueError(f"Corrupted or truncated .pptx file (invalid ZIP archive): {path}") from None

    return path


def extract_deck_snapshot(
    pptx_path: str | Path,
    script_path: str | Path | None = None,
) -> DeckSnapshot:
    """Extract a complete structured DeckSnapshot from a .pptx file."""
    path = validate_pptx_file(pptx_path)
    try:
        prs = Presentation(str(path))
    except (zipfile.BadZipFile, PackageNotFoundError, KeyError, ET.ParseError, OSError) as exc:
        raise ValueError(f"Corrupted or unreadable .pptx presentation '{path}': {exc}") from None
    slide_w_in = _emu_to_in(prs.slide_width)
    slide_h_in = _emu_to_in(prs.slide_height)
    section_map, native_sections = _extract_section_map(prs)

    slides_out: list[SlideSnapshot] = []
    dynamic_sections: list[str] = list(native_sections)

    for idx, slide in enumerate(prs.slides, start=1):
        slide_id = int(slide.slide_id)
        hidden = slide._element.get("show") == "0"

        raw_blocks: list[TextBlock] = []
        all_shapes: list[ShapeBox] = []
        ph_types: dict[int, Any] = {}
        tables: list[TableSummary] = []
        charts: list[ChartSummary] = []
        image_count = 0
        shape_count = 0
        z_counter = 0

        def _record_shape(
            shp_obj: Any,
            kind: ShapeKind,
            cur_z: int,
            abs_l: float,
            abs_t: float,
            abs_w: float,
            abs_h: float,
            l_norm: float,
            t_norm: float,
            w_norm: float,
            h_norm: float,
            preview: str = "",
            font_pt: float | None = None,
            hit_top_norm: float | None = None,
            hit_height_norm: float | None = None,
        ) -> None:
            if abs_w <= 0.01 and abs_h <= 0.01 and hit_height_norm is None:
                return
            raw_sid = getattr(shp_obj, "shape_id", None)
            all_shapes.append(
                ShapeBox(
                    shape_id=int(raw_sid) if raw_sid is not None else None,
                    shape_name=getattr(shp_obj, "name", None) or f"{kind}_{cur_z}",
                    kind=kind,
                    left_in=abs_l,
                    top_in=abs_t,
                    width_in=abs_w,
                    height_in=abs_h,
                    left_norm=l_norm,
                    top_norm=t_norm,
                    width_norm=w_norm,
                    height_norm=h_norm,
                    z_order=cur_z,
                    text_preview=preview[:80],
                    font_size_pt=font_pt,
                    fill_sig=_extract_shape_style_sig(shp_obj),
                    hit_top_norm=hit_top_norm,
                    hit_height_norm=hit_height_norm,
                )
            )

        def _walk_shapes(
            shapes: Any,
            parent_xfrm: Transform2D | None = None,
        ) -> None:
            nonlocal image_count, shape_count, z_counter
            xfrm = parent_xfrm or Transform2D.identity()
            for shp in iter_container_shapes(shapes):
                shape_count += 1
                z_counter += 1
                cur_z = z_counter

                if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
                    sub_xfrm = compose_group_transform(xfrm, shp)
                    _walk_shapes(shp.shapes, parent_xfrm=sub_xfrm)
                    continue

                abs_l, abs_t, abs_w, abs_h = transform_shape_aabb(shp, xfrm, slide=slide)

                if _has_embedded_picture(shp):
                    image_count += 1

                l_norm = abs_l / slide_w_in if slide_w_in > 0 else 0.0
                t_norm = abs_t / slide_h_in if slide_h_in > 0 else 0.0
                w_norm = abs_w / slide_w_in if slide_w_in > 0 else 0.0
                h_norm = abs_h / slide_h_in if slide_h_in > 0 else 0.0

                if getattr(shp, "has_table", False):
                    tbl = _extract_table(shp, abs_l, abs_t, abs_w, abs_h)
                    if tbl is not None:
                        tables.append(tbl)
                        row_lines = [" | ".join(c for c in r if c) for r in tbl.cells]
                        tbl_text = "\n".join(line for line in row_lines if line)
                        _record_shape(
                            shp, "table", cur_z, abs_l, abs_t, abs_w, abs_h,
                            l_norm, t_norm, w_norm, h_norm, preview=tbl_text,
                        )
                        all_shapes.extend(
                            _extract_table_cell_boxes(
                                shp, abs_l, abs_t, abs_w, abs_h, cur_z, slide_w_in, slide_h_in
                            )
                        )
                        if tbl_text:
                            raw_blocks.append(
                                TextBlock(
                                    text=tbl_text,
                                    left_in=abs_l,
                                    top_in=abs_t,
                                    width_in=abs_w,
                                    height_in=abs_h,
                                    left_norm=l_norm,
                                    top_norm=t_norm,
                                    width_norm=w_norm,
                                    height_norm=h_norm,
                                    font_size_pt=None,
                                    kind="table",
                                    shape_name=shp.name or "",
                                    shape_id=getattr(shp, "shape_id", None),
                                    z_order=cur_z,
                                )
                            )
                    continue

                if getattr(shp, "has_chart", False):
                    ch = _extract_chart(shp)
                    if ch is not None:
                        charts.append(ch)
                        _record_shape(
                            shp, "chart", cur_z, abs_l, abs_t, abs_w, abs_h,
                            l_norm, t_norm, w_norm, h_norm, preview=ch.summary_text or ch.title,
                        )
                        if ch.summary_text:
                            raw_blocks.append(
                                TextBlock(
                                    text=ch.summary_text,
                                    left_in=abs_l,
                                    top_in=abs_t,
                                    width_in=abs_w,
                                    height_in=abs_h,
                                    left_norm=l_norm,
                                    top_norm=t_norm,
                                    width_norm=w_norm,
                                    height_norm=h_norm,
                                    font_size_pt=None,
                                    kind="chart",
                                    shape_name=shp.name or "",
                                    shape_id=getattr(shp, "shape_id", None),
                                    z_order=cur_z,
                                )
                            )
                    continue

                smartart_boxes, smartart_text = _extract_smartart_shapes(
                    shp, slide, abs_l, abs_t, abs_w, abs_h, cur_z, slide_w_in, slide_h_in
                )
                if smartart_boxes or smartart_text:
                    if smartart_boxes:
                        _record_shape(
                            shp, "shape", cur_z, abs_l, abs_t, abs_w, abs_h,
                            l_norm, t_norm, w_norm, h_norm, preview="",
                        )
                        all_shapes.extend(smartart_boxes)
                    else:
                        _record_shape(
                            shp, "text", cur_z, abs_l, abs_t, abs_w, abs_h,
                            l_norm, t_norm, w_norm, h_norm, preview=smartart_text,
                        )
                    if smartart_text:
                        raw_blocks.append(
                            TextBlock(
                                text=smartart_text,
                                left_in=abs_l,
                                top_in=abs_t,
                                width_in=abs_w,
                                height_in=abs_h,
                                left_norm=l_norm,
                                top_norm=t_norm,
                                width_norm=w_norm,
                                height_norm=h_norm,
                                font_size_pt=None,
                                kind="text",
                                shape_name=shp.name or "",
                                shape_id=getattr(shp, "shape_id", None),
                                z_order=cur_z,
                            )
                        )
                    continue

                shp_text = _extract_shape_text(shp)
                if getattr(shp, "has_text_frame", False) or shp_text:
                    ph_type = _get_placeholder_type(shp)
                    fsize = _extract_font_size_pt(shp, slide=slide)
                    if not shp_text:
                        shp_kind: ShapeKind = "picture" if _has_embedded_picture(shp) else "shape"
                        _record_shape(
                            shp, shp_kind, cur_z, abs_l, abs_t, abs_w, abs_h,
                            l_norm, t_norm, w_norm, h_norm, preview="", font_pt=fsize,
                        )
                        continue
                    hit_t_norm, hit_h_norm = _compute_hit_vertical_bounds(
                        shp, shp_text, abs_t, abs_w, abs_h, fsize, slide_h_in
                    )
                    is_ftr = _is_footer_block(shp_text, t_norm, fsize, ph_type)
                    txt_kind: ShapeKind = "placeholder" if ph_type is not None else "text"
                    _record_shape(
                        shp, txt_kind, cur_z, abs_l, abs_t, abs_w, abs_h,
                        l_norm, t_norm, w_norm, h_norm,
                        preview=shp_text,
                        font_pt=fsize,
                        hit_top_norm=hit_t_norm,
                        hit_height_norm=hit_h_norm,
                    )
                    blk = TextBlock(
                        text=shp_text,
                        left_in=abs_l,
                        top_in=abs_t,
                        width_in=abs_w,
                        height_in=abs_h,
                        left_norm=l_norm,
                        top_norm=t_norm,
                        width_norm=w_norm,
                        height_norm=h_norm,
                        font_size_pt=fsize,
                        kind="placeholder" if ph_type is not None else "text",
                        shape_name=shp.name or "",
                        shape_id=getattr(shp, "shape_id", None),
                        z_order=cur_z,
                        is_footer=is_ftr,
                    )
                    raw_blocks.append(blk)
                    if ph_type is not None:
                        ph_types[id(blk)] = ph_type
                    continue

                # Non-text leaf shapes: pure pictures, auto-shapes, connectors, etc.
                leaf_kind: ShapeKind = "picture" if _has_embedded_picture(shp) else "shape"
                _record_shape(
                    shp, leaf_kind, cur_z, abs_l, abs_t, abs_w, abs_h,
                    l_norm, t_norm, w_norm, h_norm,
                )

        _walk_shapes(slide.shapes)

        # Include non-placeholder static text shapes inherited from layout / master for UI hit-testing only
        bg_z = -1000

        def _walk_static_bg_shapes(shapes: Any, prefix: str, parent_xfrm: Transform2D | None = None) -> None:
            nonlocal bg_z
            xfrm = parent_xfrm or Transform2D.identity()
            for sh in iter_container_shapes(shapes):
                if getattr(sh, "is_placeholder", False):
                    continue
                if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                    _walk_static_bg_shapes(sh.shapes, prefix, compose_group_transform(xfrm, sh))
                    continue
                bg_txt = _extract_shape_text(sh)
                if not bg_txt:
                    continue
                abs_l, abs_t, abs_w, abs_h = transform_shape_aabb(sh, xfrm)
                if abs_w <= 0.01:
                    continue
                fsize = _extract_font_size_pt(sh)
                hit_t_norm, hit_h_norm = _compute_hit_vertical_bounds(
                    sh, bg_txt, abs_t, abs_w, abs_h, fsize, slide_h_in
                )
                if abs_h <= 0.01 and hit_h_norm is None:
                    continue
                bg_z += 1
                all_shapes.append(
                    ShapeBox(
                        shape_id=None,
                        shape_name=f"[{prefix}] {getattr(sh, 'name', None) or f'bg_{bg_z}'}",
                        kind="text",
                        left_in=abs_l,
                        top_in=abs_t,
                        width_in=abs_w,
                        height_in=abs_h,
                        left_norm=abs_l / slide_w_in if slide_w_in > 0 else 0.0,
                        top_norm=abs_t / slide_h_in if slide_h_in > 0 else 0.0,
                        width_norm=abs_w / slide_w_in if slide_w_in > 0 else 0.0,
                        height_norm=abs_h / slide_h_in if slide_h_in > 0 else 0.0,
                        z_order=bg_z,
                        text_preview=bg_txt[:80],
                        font_size_pt=fsize,
                        hit_top_norm=hit_t_norm,
                        hit_height_norm=hit_h_norm,
                    )
                )

        if slide._element.get("showMasterSp") != "0":
            try:
                layout = slide.slide_layout
                _walk_static_bg_shapes(layout.shapes, "Layout")
                if layout._element.get("showMasterSp") != "0":
                    _walk_static_bg_shapes(layout.slide_master.shapes, "Master")
            except Exception:
                pass

        # Strictly separate footer blocks from content blocks
        footer_blocks = [b for b in raw_blocks if b.is_footer]
        content_blocks = [b for b in raw_blocks if not b.is_footer]

        title_text, kicker_text = _detect_title_and_kicker(content_blocks, ph_types)
        ordered_content = _order_slide_blocks(content_blocks)

        notes_text = ""
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                notes_text = _clean_text(slide.notes_slide.notes_text_frame.text)
        except Exception:
            notes_text = ""

        # Strictly exclude footer blocks from full_text, char_count, word_count
        full_text = "\n\n".join(b.text for b in ordered_content if b.text)
        char_count, word_count = _count_chars_and_words(full_text)

        section_name = section_map.get(slide_id, "") or kicker_text
        if section_name and section_name not in dynamic_sections:
            dynamic_sections.append(section_name)

        # Stable slide content hash (captures text, notes, table cells, image count, hidden status)
        hash_payload = "\x1f".join(
            [
                str(hidden),
                full_text,
                notes_text,
                str(image_count),
                str(len(tables)),
                str(len(charts)),
            ]
        )
        content_hash = hashlib.sha256(hash_payload.encode("utf-8")).hexdigest()[:16]

        slides_out.append(
            SlideSnapshot(
                index=idx,
                slide_id=slide_id,
                hidden=hidden,
                section=section_name,
                kicker=kicker_text,
                title=title_text or f"Slide {idx}",
                footer_blocks=footer_blocks,
                content_blocks=ordered_content,
                tables=tables,
                charts=charts,
                notes=notes_text,
                full_text=full_text,
                char_count=char_count,
                word_count=word_count,
                image_count=image_count,
                shape_count=shape_count,
                content_hash=content_hash,
                width_in=slide_w_in,
                height_in=slide_h_in,
                shapes=all_shapes,
            )
        )

    if script_path is not None:
        mappings = _extract_script_mappings(Path(script_path), len(slides_out))
        for slide_snap, mapping in zip(slides_out, mappings):
            slide_snap.source_mapping = mapping

    return DeckSnapshot(
        pptx_path=str(path),
        file_hash=_sha256_file(path),
        slide_width_in=slide_w_in,
        slide_height_in=slide_h_in,
        slide_count=len(slides_out),
        sections=dynamic_sections,
        slides=slides_out,
        extracted_at=datetime.now(timezone.utc).isoformat(),
    )
