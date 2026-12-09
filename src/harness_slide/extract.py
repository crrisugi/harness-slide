"""OOXML structured extraction for .pptx slides with column-aware reading order and AST mapping."""

from __future__ import annotations

import ast
import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.exc import PackageNotFoundError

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


def _extract_font_size_pt(shape: Any) -> float | None:
    """Return representative maximum font size (pt) across non-empty runs/paragraphs."""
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
    return max(sizes) if sizes else None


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
        ) -> None:
            if abs_w <= 0.01 and abs_h <= 0.01:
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
                )
            )

        def _walk_shapes(
            shapes: Any,
            off_x: float = 0.0,
            off_y: float = 0.0,
            scale_x: float = 1.0,
            scale_y: float = 1.0,
            ch_off_x: float = 0.0,
            ch_off_y: float = 0.0,
        ) -> None:
            nonlocal image_count, shape_count, z_counter
            for shp in shapes:
                shape_count += 1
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
                        _walk_shapes(
                            shp.shapes,
                            off_x=sub_off_x,
                            off_y=sub_off_y,
                            scale_x=sub_sx,
                            scale_y=sub_sy,
                            ch_off_x=gchx,
                            ch_off_y=gchy,
                        )
                    else:
                        _walk_shapes(
                            shp.shapes,
                            off_x=abs_l,
                            off_y=abs_t,
                            scale_x=scale_x,
                            scale_y=scale_y,
                            ch_off_x=0.0,
                            ch_off_y=0.0,
                        )
                    continue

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

                if getattr(shp, "has_text_frame", False):
                    txt = _clean_text(shp.text_frame.text)
                    ph_type = _get_placeholder_type(shp)
                    fsize = _extract_font_size_pt(shp)
                    if not txt:
                        shp_kind: ShapeKind = "picture" if _has_embedded_picture(shp) else "shape"
                        _record_shape(
                            shp, shp_kind, cur_z, abs_l, abs_t, abs_w, abs_h,
                            l_norm, t_norm, w_norm, h_norm, preview="", font_pt=fsize,
                        )
                        continue
                    is_ftr = _is_footer_block(txt, t_norm, fsize, ph_type)
                    txt_kind: ShapeKind = "placeholder" if ph_type is not None else "text"
                    _record_shape(
                        shp, txt_kind, cur_z, abs_l, abs_t, abs_w, abs_h,
                        l_norm, t_norm, w_norm, h_norm, preview=txt, font_pt=fsize,
                    )
                    blk = TextBlock(
                        text=txt,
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
