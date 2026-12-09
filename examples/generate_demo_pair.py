"""Reproducible sanitized demo generator for harness-slide (creates v1.pptx and v2.pptx).

Usage:
    uv run python examples/generate_demo_pair.py ./demo_out
    uv run harness-slide diff ./demo_out/v1.pptx ./demo_out/v2.pptx -o ./demo_out/report --ignore-footer
"""

from __future__ import annotations

import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt


def _add_box(slide, l: float, t: float, w: float, h: float, text: str, size: int = 18, bold: bool = False, color=(23, 25, 31)):
    tb = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    run = p.add_run()
    run.text = text
    run.font.name = "Arial"
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*color)
    return tb


def build_demo_deck(out_path: Path, version: str) -> None:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    # Slide 1: Unchanged cover
    s1 = prs.slides.add_slide(blank)
    _add_box(s1, 0.8, 0.4, 4.5, 0.4, "SECTION 01 · INTRO", size=12, color=(37, 99, 235))
    _add_box(s1, 0.8, 0.9, 11.0, 1.0, "harness-slide Demo Presentation", size=34, bold=True)
    _add_box(s1, 0.8, 2.2, 10.5, 1.0, "High-fidelity preview, cross-version alignment, and pixel-level zero-drift regression testing.", size=20)
    _add_box(s1, 12.2, 7.05, 0.8, 0.35, "01", size=11, color=(110, 118, 130))

    # Slide 2 (only in v2): Inserted slide shifting all downstream page numbers +1
    if version == "v2":
        s_ins = prs.slides.add_slide(blank)
        _add_box(s_ins, 0.8, 0.4, 4.5, 0.4, "SECTION 01 · INTRO", size=12, color=(37, 99, 235))
        _add_box(s_ins, 0.8, 0.9, 11.0, 1.0, "New Slide: Why Visual Regression Matters", size=30, bold=True, color=(22, 163, 74))
        _add_box(s_ins, 0.8, 2.2, 10.5, 1.2, "Inserting a slide shifts downstream page numbers; DP alignment + --ignore-footer prevent false drift alerts.", size=19)
        _add_box(s_ins, 12.2, 7.05, 0.8, 0.35, "02", size=11, color=(110, 118, 130))

    # Slide 2 (v1) -> Slide 3 (v2): Modified 2-column content + table + notes
    s2 = prs.slides.add_slide(blank)
    _add_box(s2, 0.8, 0.4, 4.5, 0.4, "SECTION 02 · ARCHITECTURE", size=12, color=(37, 99, 235))
    _add_box(s2, 0.8, 0.9, 11.0, 0.9, "Two-Column Architecture & Module Split", size=30, bold=True)
    _add_box(s2, 0.8, 2.0, 5.2, 1.0, "Left Column: Native PowerPoint COM on Windows with cross-platform LibreOffice + pypdfium2 fallback.", size=17)
    right_copy = (
        "Right Column (Updated): Machine-readable diff_report.json with normalized diffBboxes + minimal human HTML."
        if version == "v2"
        else "Right Column (Baseline): Initial text extraction and basic image comparison."
    )
    _add_box(s2, 6.8, 2.0, 5.5, 1.0, right_copy, size=17, color=(217, 119, 6) if version == "v2" else (23, 25, 31))
    tbl = s2.shapes.add_table(2, 2, Inches(0.8), Inches(4.2), Inches(11.4), Inches(1.4)).table
    tbl.cell(0, 0).text = "Component"
    tbl.cell(0, 1).text = "Responsibility"
    tbl.cell(1, 0).text = "pixel_diff.py"
    tbl.cell(1, 1).text = "Anti-aliasing tolerant pixel diff, ignore masks, and diffBboxes"
    s2.notes_slide.notes_text_frame.text = "Speaker note: highlight separation between machine JSON and minimal human HTML."
    _add_box(s2, 12.2, 7.05, 0.8, 0.35, "03" if version == "v2" else "02", size=11, color=(110, 118, 130))

    # Slide 3 (v1) -> Slide 4 (v2): Unchanged body, only footer shifts 03 -> 04
    s3 = prs.slides.add_slide(blank)
    _add_box(s3, 0.8, 0.4, 4.5, 0.4, "SECTION 03 · SUMMARY", size=12, color=(37, 99, 235))
    _add_box(s3, 0.8, 0.9, 11.0, 0.9, "Summary & Next Steps", size=30, bold=True)
    _add_box(s3, 0.8, 2.2, 10.5, 1.0, "Run internal self-checks with --view none --json, then --publish once edits converge.", size=19)
    _add_box(s3, 12.2, 7.05, 0.8, 0.35, "04" if version == "v2" else "03", size=11, color=(110, 118, 130))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("demo_out")
    build_demo_deck(target / "v1.pptx", "v1")
    build_demo_deck(target / "v2.pptx", "v2")
    print(f"Generated {target / 'v1.pptx'} and {target / 'v2.pptx'}")


if __name__ == "__main__":
    main()
