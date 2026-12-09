"""Artifact bundler: machine-readable Markdown/JSON reports, Lossless WebP encoding, and lightweight MCP App payloads."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any, Sequence

from PIL import Image

from harness_slide.models import (
    AnnotationItem,
    DeckSnapshot,
    DiffReport,
    ExternalEditReport,
    LintIssue,
    SlideAlignment,
    SlideSnapshot,
)

MAX_MCP_TOOL_RESULT_BYTES = 950_000  # Keep safely under the 1 MiB trajectory cap


def encode_png_to_webp_data_uri(
    png_path: str | Path,
    *,
    lossless: bool = True,
    max_width: int | None = None,
    max_height: int | None = None,
    quality: int = 82,
) -> tuple[str, dict[str, int]]:
    """Encode a rendered slide PNG into a Lossless or thumbnail WebP data URI."""
    with Image.open(png_path) as img:
        rgb = img.convert("RGB")
        if max_width and max_height and (rgb.width > max_width or rgb.height > max_height):
            rgb.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
        w, h = rgb.size
        buf = io.BytesIO()
        if lossless:
            rgb.save(buf, format="WEBP", lossless=True, method=4)
        else:
            rgb.save(buf, format="WEBP", quality=quality, method=4)
    raw_bytes = buf.getvalue()
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    return f"data:image/webp;base64,{b64}", {
        "width": w,
        "height": h,
        "bytes": len(raw_bytes),
    }


def build_deck_ledger_markdown(deck: DeckSnapshot) -> str:
    """Generate a structured Markdown narrative & reading-order ledger for Agent/human planning."""
    lines: list[str] = [
        f"# Deck Ledger: `{Path(deck.pptx_path).name}`",
        "",
        f"- **Slides**: {deck.slide_count} ({deck.slide_width_in:.2f} × {deck.slide_height_in:.2f} in)",
        f"- **File SHA-256**: `{deck.file_hash[:16]}`",
    ]
    if deck.sections:
        lines.append(f"- **Sections**: {', '.join(deck.sections)}")
    lines.append("")
    lines.append("## Overview Table")
    lines.append("")
    lines.append("| Slide | Section | Title | Chars | Images | Tables | Notes | Source |")
    lines.append("| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :--- |")

    for s in deck.slides:
        hidden_mark = " *(hidden)*" if s.hidden else ""
        src_str = (
            f"`{s.source_mapping.function_name}` L{s.source_mapping.line_start}-{s.source_mapping.line_end}"
            if s.source_mapping
            else "-"
        )
        safe_title = s.title.replace("|", "\\|")
        safe_sec = (s.section or "-").replace("|", "\\|")
        lines.append(
            f"| P{s.index:02d}{hidden_mark} | {safe_sec} | {safe_title} | "
            f"{s.char_count} | {s.image_count} | {len(s.tables)} | {'Yes' if s.notes else '-'} | {src_str} |"
        )

    lines.append("")
    lines.append("## Slide-by-Slide Reading Flow")
    lines.append("")
    for s in deck.slides:
        lines.append(f"### P{s.index:02d} — {s.title}")
        meta_bits = [f"chars={s.char_count}", f"images={s.image_count}"]
        if s.section:
            meta_bits.append(f"section={s.section}")
        if s.hidden:
            meta_bits.append("hidden=true")
        if s.source_mapping:
            meta_bits.append(
                f"source={s.source_mapping.function_name} (L{s.source_mapping.line_start}-{s.source_mapping.line_end})"
            )
        lines.append(f"> {' · '.join(meta_bits)}")
        lines.append("")
        if s.content_blocks:
            for blk in s.content_blocks:
                prefix = f"[{blk.kind}] " if blk.kind in ("table", "chart") else ""
                for para in blk.text.split("\n"):
                    lines.append(f"- {prefix}{para}")
                    prefix = ""
        else:
            lines.append("- *(No extracted text blocks)*")
        if s.notes:
            lines.append("")
            lines.append(f"**Speaker Notes**: {s.notes}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_diff_summary_markdown(report: DiffReport) -> str:
    """Generate a compact Markdown diff summary for terminal / PR / Agent review."""
    s = report.summary
    lines: list[str] = [
        "# Slide Diff Summary",
        "",
        f"- **Before**: `{Path(report.before_path).name}` ({report.before_count} slides)",
        f"- **After**: `{Path(report.after_path).name}` ({report.after_count} slides)",
        f"- **Backend**: `{report.backend_used}`",
        f"- **Changes**: {s['modified']} modified · {s['added']} added · {s['removed']} removed · {s['moved']} moved · {s['unchanged']} unchanged",
    ]
    if report.ignored_regions:
        reg_str = ", ".join(r.label for r in report.ignored_regions)
        lines.append(f"- **Ignored Pixel Regions**: {reg_str}")
    if report.expect_only:
        exp_str = ", ".join(f"P{i:02d}" for i in report.expect_only)
        if report.unexpected_drift_slides:
            drift_str = ", ".join(f"P{i:02d}" for i in report.unexpected_drift_slides)
            lines.append(f"- **Zero-Drift Guard (`--expect-only {exp_str}`)**: FAILED — unexpected drift on {drift_str}")
        else:
            lines.append(f"- **Zero-Drift Guard (`--expect-only {exp_str}`)**: PASSED")
    if report.lint_issues:
        err_n = sum(1 for i in report.lint_issues if i.severity == "error")
        warn_n = sum(1 for i in report.lint_issues if i.severity == "warning")
        lines.append(f"- **New Layout Lint Issues**: {err_n} error(s), {warn_n} warning(s) (see `diff_report.json`)")
    lines.append("")
    lines.append("| Slot | Status | Title | Pixel Diff | Semantic Changes | Char Delta | Text / Notes |")
    lines.append("| :--- | :---: | :--- | :---: | :--- | :---: | :--- |")

    for a in report.alignments:
        if a.before_index and a.after_index:
            slot = f"P{a.before_index:02d} → P{a.after_index:02d}" if a.before_index != a.after_index else f"P{a.after_index:02d}"
        elif a.after_index:
            slot = f"+ P{a.after_index:02d}"
        else:
            slot = f"- P{a.before_index:02d}"
        status_label = f"{a.status} (moved)" if a.moved else a.status
        pct_str = f"{a.pixel_diff.diff_ratio_pct:.2f}%" if a.pixel_diff else "-"
        cats_str = ", ".join(a.change_categories) if a.change_categories else "-"
        delta_str = f"{a.char_delta:+d}" if a.char_delta != 0 else "0"
        flags: list[str] = []
        if a.text_changed:
            flags.append("text")
        if a.notes_changed:
            flags.append("notes")
        safe_title = a.title.replace("|", "\\|")
        lines.append(
            f"| {slot} | `{status_label}` | {safe_title} | {pct_str} | {cats_str} | {delta_str} | {', '.join(flags) or '-'} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_preview_bundle(
    deck: DeckSnapshot,
    out_dir: str | Path,
    write_json: bool = True,
    lint_issues: Sequence[LintIssue] = (),
) -> dict[str, Path]:
    """Write machine-readable preview artifacts (deck_ledger.md, preview_report.json)."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, Path] = {}

    ledger_path = out / "deck_ledger.md"
    ledger_path.write_text(build_deck_ledger_markdown(deck), encoding="utf-8")
    artifacts["ledger_md"] = ledger_path

    if write_json:
        report_path = out / "preview_report.json"
        data = deck.to_dict()
        data["lint_issues"] = [i.to_dict() for i in lint_issues]
        report_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        artifacts["report_json"] = report_path

    return artifacts


def write_diff_bundle(
    report: DiffReport,
    out_dir: str | Path,
) -> dict[str, Path]:
    """Write machine-readable diff artifacts (diff_summary.md, diff_report.json)."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, Path] = {}

    summary_path = out / "diff_summary.md"
    summary_path.write_text(build_diff_summary_markdown(report), encoding="utf-8")
    artifacts["summary_md"] = summary_path

    json_path = out / "diff_report.json"
    json_path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    artifacts["report_json"] = json_path

    return artifacts


def _compact_shapes_for_slide(slide: SlideSnapshot | None, max_shapes: int = 80) -> list[dict[str, Any]]:
    if slide is None or not slide.shapes:
        return []
    # Sort descending by z_order for direct front-to-back SVG hit-testing
    ordered = sorted(slide.shapes, key=lambda s: (-s.z_order, s.width_norm * s.height_norm))
    return [s.to_hit_dict() for s in ordered[:max_shapes]]


def build_mcp_workbench_payload(
    *,
    deck_key: str,
    state_dir: str | Path | None,
    deck_path: str | Path,
    mode: str,
    deck: DeckSnapshot | None = None,
    report: DiffReport | None = None,
    before_pngs: dict[int, Path] | None = None,
    after_pngs: dict[int, Path] | None = None,
    prev_overlay: dict[int, dict[str, Any]] | None = None,
    lint_issues: Sequence[LintIssue] = (),
    annotations: Sequence[AnnotationItem] = (),
    external_edits: ExternalEditReport | None = None,
    missing_fonts: Sequence[str] = (),
    publish_count: int = 0,
) -> dict[str, Any]:
    """Assemble a < 1 MiB image-free metadata payload for the MCP App aux_pane workbench."""
    resolved_deck = Path(deck_path)
    before_pngs = before_pngs or {}
    after_pngs = after_pngs or {}

    aspect_ratio = 16.0 / 9.0
    if deck and deck.slide_height_in > 0:
        aspect_ratio = deck.slide_width_in / deck.slide_height_in
    elif report and report.alignments:
        for a in report.alignments:
            ref_s = a.after_slide or a.before_slide
            if ref_s and ref_s.height_in > 0:
                aspect_ratio = ref_s.width_in / ref_s.height_in
                break

    slides_payload: list[dict[str, Any]] = []
    if mode == "preview" and deck is not None:
        for s in deck.slides:
            png = after_pngs.get(s.index)
            has_img = bool(png and png.exists())
            slides_payload.append(
                {
                    "id": f"P{s.index:02d}",
                    "status": "unchanged",
                    "changed": False,
                    "moved": False,
                    "beforeIndex": s.index,
                    "afterIndex": s.index,
                    "slideId": s.slide_id,
                    "hidden": s.hidden,
                    "title": s.title,
                    "section": s.section,
                    "kicker": s.kicker,
                    "charDelta": 0,
                    "diffRatioPct": 0.0,
                    "diffBboxes": [],
                    "changeCategories": [],
                    "shapeChanges": [],
                    "shapes": _compact_shapes_for_slide(s),
                    "sourceMapping": s.source_mapping.to_dict() if s.source_mapping else None,
                    "hasBeforeImg": has_img,
                    "hasAfterImg": has_img,
                    "hasPrevImg": False,
                    "textDiffs": [],
                }
            )
        summary = {
            "unchanged": deck.slide_count,
            "modified": 0,
            "added": 0,
            "removed": 0,
            "moved": 0,
            "changed_total": 0,
        }
    elif report is not None:
        for idx, a in enumerate(report.alignments, start=1):
            b_png = before_pngs.get(a.before_index) if a.before_index else None
            a_png = after_pngs.get(a.after_index) if a.after_index else None
            ov = prev_overlay.get(a.after_index) if (prev_overlay and a.after_index) else None
            p_png = ov.get("prev_png") if ov else None

            slot_id = (
                f"P{a.after_index:02d}"
                if a.after_index is not None
                else (f"DEL{a.before_index:02d}" if a.before_index is not None else f"S{idx:02d}")
            )
            primary_slide = a.after_slide or a.before_slide
            slides_payload.append(
                {
                    "id": slot_id,
                    "status": a.status,
                    "changed": a.is_changed,
                    "moved": a.moved,
                    "beforeIndex": a.before_index,
                    "afterIndex": a.after_index,
                    "slideId": a.after_slide_id if a.after_slide_id is not None else a.before_slide_id,
                    "hidden": bool(primary_slide.hidden) if primary_slide else False,
                    "title": a.title,
                    "section": a.section,
                    "kicker": a.kicker,
                    "charDelta": a.char_delta,
                    "diffRatioPct": round(a.pixel_diff.diff_ratio_pct, 4) if a.pixel_diff else None,
                    "diffBboxes": [b.to_dict() for b in a.pixel_diff.bboxes] if a.pixel_diff else [],
                    "changeCategories": list(a.change_categories),
                    "shapeChanges": [sc.to_dict() for sc in a.shape_changes[:20]],
                    "shapes": _compact_shapes_for_slide(primary_slide),
                    "sourceMapping": (
                        a.after_slide.source_mapping.to_dict()
                        if a.after_slide and a.after_slide.source_mapping
                        else None
                    ),
                    "hasBeforeImg": bool(b_png and b_png.exists()),
                    "hasAfterImg": bool(a_png and a_png.exists()),
                    "hasPrevImg": bool(p_png and Path(p_png).exists()),
                    "prevIndex": ov.get("prev_index") if ov else None,
                    "prevChanged": bool(ov.get("prev_changed", False)) if ov else False,
                    "prevDiffRatioPct": ov.get("prev_diff_ratio_pct") if ov else None,
                    "prevDiffBboxes": ov.get("prev_diff_bboxes", []) if ov else [],
                    "prevChangeCategories": ov.get("prev_change_categories", []) if ov else [],
                    "textDiffs": [td.to_dict() for td in a.text_diffs[:16] if td.status != "equal"],
                }
            )
        summary = report.summary
    else:
        summary = {
            "unchanged": 0,
            "modified": 0,
            "added": 0,
            "removed": 0,
            "moved": 0,
            "changed_total": 0,
        }

    lint_list = [i.to_dict() for i in (report.lint_issues if report else lint_issues)]
    payload: dict[str, Any] = {
        "schemaVersion": "2.0",
        "mode": mode,
        "deckKey": deck_key,
        "stateDir": str(state_dir) if state_dir else "",
        "deckName": resolved_deck.name,
        "deckPath": str(resolved_deck),
        "aspectRatio": round(aspect_ratio, 4),
        "hasPrevBaseline": bool(prev_overlay),
        "publishCount": publish_count,
        "summary": summary,
        "lintIssues": lint_list[:100],
        "annotations": [a.to_dict() for a in annotations],
        "externalEdits": external_edits.to_dict() if external_edits else None,
        "missingFonts": list(missing_fonts),
        "slides": slides_payload,
    }

    # Enforce strict < 1 MiB trajectory storage cap by trimming optional verbose diffs if ever needed
    encoded_len = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    if encoded_len > MAX_MCP_TOOL_RESULT_BYTES:
        for s_item in payload["slides"]:
            s_item["shapeChanges"] = s_item["shapeChanges"][:5]
            s_item["textDiffs"] = s_item["textDiffs"][:5]
            s_item["shapes"] = s_item["shapes"][:40]

    return payload
