"""Programmatic complex OOXML fixture builders for regression testing."""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches, Pt


def build_complex_deck_pair(tmp_dir: Path) -> tuple[Path, Path]:
    """Build v1 and v2 decks exercising groups, tables, charts, hidden slides, notes, moves, deletes, inserts, and custom fonts."""
    v1_path = tmp_dir / "complex_v1.pptx"
    v2_path = tmp_dir / "complex_v2.pptx"

    def _add_tb(slide, l, t, w, h, text, size=18, font="Arial"):
        tb = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
        r = tb.text_frame.paragraphs[0].add_run()
        r.text = text
        r.font.size = Pt(size)
        r.font.name = font
        return tb

    def _build_slide_cover(prs: Presentation, page_num: str) -> None:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        _add_tb(s, 0.7, 0.3, 4.0, 0.4, "SEC 01 · INTRO", size=12, font="Arial")
        _add_tb(s, 0.7, 0.8, 10.0, 0.9, "Complex OOXML Regression Deck", size=34, font="NonExistentCorpFontXYZ")
        _add_tb(s, 0.7, 2.0, 10.0, 0.8, "Exercises groups, charts, tables, notes, hidden slides, and reordering.", size=18)
        _add_tb(s, 12.2, 7.05, 0.8, 0.35, page_num, size=11)

    def _build_slide_grouped_3col(prs: Presentation, page_num: str, modified: bool = False) -> None:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        _add_tb(s, 0.7, 0.3, 4.0, 0.4, "SEC 02 · LAYOUT", size=12)
        _add_tb(s, 0.7, 0.8, 10.0, 0.8, "三栏与组合形状测试页", size=30)

        # Group shape in column 1 (x=0.7..4.0)
        grp = s.shapes.add_group_shape()
        g_t1 = grp.shapes.add_textbox(Inches(0.7), Inches(2.0), Inches(3.2), Inches(0.6))
        g_t1.text_frame.paragraphs[0].add_run().text = "第一栏顶部组合文本"
        g_t2 = grp.shapes.add_textbox(Inches(0.7), Inches(3.0), Inches(3.2), Inches(0.6))
        g_t2.text_frame.paragraphs[0].add_run().text = "第一栏底部组合文本"

        # Column 2 (x=4.6..7.9)
        _add_tb(s, 4.6, 2.0, 3.2, 0.6, "第二栏顶部文本", size=16)
        _add_tb(s, 4.6, 3.0, 3.2, 0.6, "第二栏底部文本（已修改）" if modified else "第二栏底部文本", size=16)

        # Column 3 (x=8.5..11.8)
        _add_tb(s, 8.5, 2.0, 3.2, 0.6, "第三栏顶部文本", size=16)
        _add_tb(s, 8.5, 3.0, 3.2, 0.6, "第三栏底部文本", size=16)

        _add_tb(s, 12.2, 7.05, 0.8, 0.35, page_num, size=11)

    def _build_slide_chart_and_notes(prs: Presentation, page_num: str) -> None:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        _add_tb(s, 0.7, 0.3, 4.0, 0.4, "SEC 03 · DATA", size=12)
        _add_tb(s, 0.7, 0.8, 10.0, 0.8, "原生图表与演讲者备注页", size=30)
        cdata = CategoryChartData()
        cdata.categories = ["Q1", "Q2", "Q3"]
        cdata.add_series("Latency (s)", (4.2, 2.1, 1.3))
        chart_shape = s.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.8), Inches(2.0), Inches(6.0), Inches(3.8), cdata
        )
        chart_shape.chart.has_title = True
        chart_shape.chart.chart_title.text_frame.text = "Incremental Render Speed"
        s.notes_slide.notes_text_frame.text = "备注：强调 COM 单页增量导出的速度优势。"
        _add_tb(s, 12.2, 7.05, 0.8, 0.35, page_num, size=11)

    def _build_slide_to_delete(prs: Presentation, page_num: str) -> None:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        _add_tb(s, 0.7, 0.8, 10.0, 0.8, "即将被删除的旧附录页", size=30)
        _add_tb(s, 0.7, 2.0, 10.0, 0.8, "该页仅存在于 v1，在 v2 中彻底移除。", size=18)
        _add_tb(s, 12.2, 7.05, 0.8, 0.35, page_num, size=11)

    def _build_slide_hidden(prs: Presentation, page_num: str) -> None:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s._element.set("show", "0")
        _add_tb(s, 0.7, 0.8, 10.0, 0.8, "隐藏备选页（Backup）", size=28)
        _add_tb(s, 0.7, 2.0, 10.0, 0.8, "供答辩问答环节备用。", size=18)
        _add_tb(s, 12.2, 7.05, 0.8, 0.35, page_num, size=11)

    # Build v1: [Cover, Grouped3Col, ChartNotes, ToDelete, HiddenBackup]
    p1 = Presentation()
    p1.slide_width = Inches(13.333)
    p1.slide_height = Inches(7.5)
    _build_slide_cover(p1, "01")
    _build_slide_grouped_3col(p1, "02", modified=False)
    _build_slide_chart_and_notes(p1, "03")
    _build_slide_to_delete(p1, "04")
    _build_slide_hidden(p1, "05")
    p1.save(str(v1_path))

    # Build v2: [Cover, HiddenBackup (MOVED up!), Grouped3Col (MODIFIED), ChartNotes] (ToDelete REMOVED)
    p2 = Presentation()
    p2.slide_width = Inches(13.333)
    p2.slide_height = Inches(7.5)
    _build_slide_cover(p2, "01")
    _build_slide_hidden(p2, "02")
    _build_slide_grouped_3col(p2, "03", modified=True)
    _build_slide_chart_and_notes(p2, "04")
    p2.save(str(v2_path))

    return v1_path, v2_path
