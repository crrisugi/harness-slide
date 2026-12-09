"""Unit tests for Milestone 1 core modules: extract, align, pixel_diff, and bundle."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches, Pt

from harness_slide.align import align_decks
from harness_slide.bundle import (
    MAX_MCP_TOOL_RESULT_BYTES,
    build_mcp_workbench_payload,
    build_slide_shapes_map,
    write_diff_bundle,
    write_preview_bundle,
)
from harness_slide.extract import extract_deck_snapshot
from harness_slide.models import FOOTER_IGNORE_REGION, DiffReport
from harness_slide.pixel_diff import compute_pixel_diff


def _make_sample_deck(path: Path, variant: str = "v1") -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    def _add_box(slide, l, t, w, h, text, size=18):
        tb = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
        p = tb.text_frame.paragraphs[0]
        r = p.add_run()
        r.text = text
        r.font.size = Pt(size)
        return tb

    # Slide 1: Cover / Title + Kicker + Footer page num
    s1 = prs.slides.add_slide(blank)
    _add_box(s1, 0.7, 0.3, 4.0, 0.4, "第一章 · 项目背景", size=12)
    _add_box(s1, 0.7, 0.75, 10.0, 0.9, "Harness Slide 架构总览", size=34)
    _add_box(s1, 0.7, 2.0, 10.0, 1.0, "面向 AI Agent 的保真预览与回归验证工具。", size=18)
    _add_box(s1, 12.2, 7.05, 0.8, 0.35, "01", size=11)

    # Optional inserted slide in v2
    if variant == "v2":
        s_new = prs.slides.add_slide(blank)
        _add_box(s_new, 0.7, 0.3, 4.0, 0.4, "第一章 · 项目背景", size=12)
        _add_box(s_new, 0.7, 0.75, 10.0, 0.9, "新增页：为什么需要视觉回归", size=32)
        _add_box(s_new, 0.7, 2.0, 10.0, 1.2, "插页导致后续页码自动顺延，检验对齐与页脚遮罩。", size=18)
        _add_box(s_new, 12.2, 7.05, 0.8, 0.35, "02", size=11)

    # Slide 2 (v1) / Slide 3 (v2): 2-column layout + native table + notes
    s2 = prs.slides.add_slide(blank)
    _add_box(s2, 0.7, 0.3, 4.0, 0.4, "第二章 · 核心设计", size=12)
    _add_box(s2, 0.7, 0.75, 10.0, 0.8, "双栏对比与分工表", size=30)
    # Left column (x=0.7..5.7)
    _add_box(s2, 0.7, 2.0, 5.0, 0.6, "左栏第一段：渲染保真", size=16)
    _add_box(s2, 0.7, 3.0, 5.0, 0.6, "左栏第二段：原生 COM 引擎", size=16)
    # Right column (x=6.8..11.8)
    _add_box(s2, 6.8, 2.0, 5.0, 0.6, "右栏第一段：机器 JSON 审计", size=16)
    right_p2 = "右栏第二段：已升级支持热力图包围盒" if variant == "v2" else "右栏第二段：结构化文本台账"
    _add_box(s2, 6.8, 3.0, 5.0, 0.6, right_p2, size=16)
    # Native table at bottom
    tbl_shape = s2.shapes.add_table(2, 2, Inches(0.7), Inches(4.5), Inches(11.0), Inches(1.4))
    tbl = tbl_shape.table
    tbl.cell(0, 0).text = "模块"
    tbl.cell(0, 1).text = "职责"
    tbl.cell(1, 0).text = "pixel_diff"
    tbl.cell(1, 1).text = "像素差异与零漂移断言"
    # Speaker notes
    s2.notes_slide.notes_text_frame.text = "这里是第二页的演讲者备注。"
    # Footer page num shifts from 02 -> 03 in v2
    _add_box(s2, 12.2, 7.05, 0.8, 0.35, "03" if variant == "v2" else "02", size=11)

    # Slide 3 (v1) / Slide 4 (v2): Unchanged body except footer page num shift
    s3 = prs.slides.add_slide(blank)
    _add_box(s3, 0.7, 0.3, 4.0, 0.4, "第三章 · 总结", size=12)
    _add_box(s3, 0.7, 0.75, 10.0, 0.8, "总结与下一步计划", size=30)
    _add_box(s3, 0.7, 2.0, 10.0, 1.0, "保持人机关注点分离，先自检后交付。", size=18)
    _add_box(s3, 12.2, 7.05, 0.8, 0.35, "04" if variant == "v2" else "03", size=11)

    prs.save(str(path))
    return path


def test_extract_column_reading_order_footer_strip_table_notes_and_ast(tmp_path: Path):
    pptx_path = _make_sample_deck(tmp_path / "v1.pptx", variant="v1")

    script_path = tmp_path / "build_demo.py"
    script_path.write_text(
        """
def build_dead_unused(prs):
    prs.slides.add_slide(prs.slide_layouts[6])

def build_cover(prs):
    prs.slides.add_slide(prs.slide_layouts[6])

def build_two_col(prs):
    prs.slides.add_slide(prs.slide_layouts[6])

def build_summary(prs):
    prs.slides.add_slide(prs.slide_layouts[6])

def main():
    prs = None
    build_cover(prs)
    build_two_col(prs)
    build_summary(prs)
""",
        encoding="utf-8",
    )

    deck = extract_deck_snapshot(pptx_path, script_path=script_path)
    assert deck.slide_count == 3

    # Verify footer page numbers are strictly stripped from content_blocks and full_text
    s1 = deck.slides[0]
    assert len(s1.footer_blocks) == 1
    assert s1.footer_blocks[0].text == "01"
    assert "01" not in s1.full_text
    assert s1.title == "Harness Slide 架构总览"
    assert s1.kicker == "第一章 · 项目背景"

    # Verify 2-column reading order: Left col1 -> Left col2 -> Right col1 -> Right col2
    s2 = deck.slides[1]
    texts = [b.text for b in s2.content_blocks]
    idx_l1 = texts.index("左栏第一段：渲染保真")
    idx_l2 = texts.index("左栏第二段：原生 COM 引擎")
    idx_r1 = texts.index("右栏第一段：机器 JSON 审计")
    idx_r2 = texts.index("右栏第二段：结构化文本台账")
    assert idx_l1 < idx_l2 < idx_r1 < idx_r2

    # Verify table & speaker notes extracted
    assert len(s2.tables) == 1
    assert s2.tables[0].cells[1][0] == "pixel_diff"
    assert s2.notes == "这里是第二页的演讲者备注。"

    # Verify AST call-order mapping skips build_dead_unused
    assert [s.source_mapping.function_name for s in deck.slides] == [
        "build_cover",
        "build_two_col",
        "build_summary",
    ]


def test_align_handles_inserted_slide_without_shifting_subsequent_slides(tmp_path: Path):
    v1 = extract_deck_snapshot(_make_sample_deck(tmp_path / "v1.pptx", "v1"))
    v2 = extract_deck_snapshot(_make_sample_deck(tmp_path / "v2.pptx", "v2"))

    alignments = align_decks(v1, v2)
    assert len(alignments) == 4
    assert [(a.before_index, a.after_index, a.status) for a in alignments] == [
        (1, 1, "unchanged"),
        (None, 2, "added"),
        (2, 3, "modified"),
        (3, 4, "unchanged"),
    ]


def test_pixel_diff_ignore_footer_and_bboxes(tmp_path: Path):
    img_a = Image.new("RGB", (640, 360), (255, 255, 255))
    img_b = Image.new("RGB", (640, 360), (255, 255, 255))

    # Draw a footer page-number change at bottom-right (y > 92%)
    draw_a = ImageDraw.Draw(img_a)
    draw_b = ImageDraw.Draw(img_b)
    draw_a.rectangle([580, 336, 625, 355], fill=(20, 20, 20))
    draw_b.rectangle([580, 336, 625, 355], fill=(220, 30, 30))

    p_a = tmp_path / "a.png"
    p_b = tmp_path / "b.png"
    img_a.save(p_a)
    img_b.save(p_b)

    # Without ignore-footer -> drift detected
    res_raw = compute_pixel_diff(p_a, p_b)
    assert res_raw.is_visually_changed is True
    assert len(res_raw.bboxes) == 1

    # With FOOTER_IGNORE_REGION -> zero drift!
    res_masked = compute_pixel_diff(p_a, p_b, ignore_regions=[FOOTER_IGNORE_REGION])
    assert res_masked.is_visually_changed is False
    assert res_masked.changed_pixels == 0

    # Add a real body change and verify Pillow C bbox generation (no backend heatmapBytes)
    draw_b.rectangle([80, 90, 240, 170], fill=(37, 99, 235))
    img_b.save(p_b)
    res_body = compute_pixel_diff(p_a, p_b, ignore_regions=[FOOTER_IGNORE_REGION])
    assert res_body.is_visually_changed is True
    assert not hasattr(res_body, "heatmap_bytes")
    assert len(res_body.bboxes) == 1
    assert 0.10 <= res_body.bboxes[0].x <= 0.16


def test_bundle_machine_reports_and_lightweight_mcp_payload(tmp_path: Path):
    import json

    v1 = extract_deck_snapshot(_make_sample_deck(tmp_path / "v1.pptx", "v1"))
    v2 = extract_deck_snapshot(_make_sample_deck(tmp_path / "v2.pptx", "v2"))
    alignments = align_decks(v1, v2)

    # Create synthetic rendered PNGs
    b_pngs: dict[int, Path] = {}
    a_pngs: dict[int, Path] = {}
    for idx in range(1, 4):
        p = tmp_path / f"b_{idx}.png"
        Image.new("RGB", (1440, 810), (240, 240, 245)).save(p)
        b_pngs[idx] = p
    for idx in range(1, 5):
        p = tmp_path / f"a_{idx}.png"
        Image.new("RGB", (1440, 810), (240, 240, 245) if idx != 3 else (220, 230, 250)).save(p)
        a_pngs[idx] = p

    for a in alignments:
        if a.before_index == 2 and a.after_index == 3:
            a.pixel_diff = compute_pixel_diff(b_pngs[2], a_pngs[3])

    report = DiffReport(
        before_path=v1.pptx_path,
        after_path=v2.pptx_path,
        before_count=v1.slide_count,
        after_count=v2.slide_count,
        backend_used="mock",
        alignments=alignments,
    )

    art = write_diff_bundle(report, tmp_path / "out_default")
    assert "html" not in art
    assert art["summary_md"].exists()
    assert art["report_json"].exists()

    payload = build_mcp_workbench_payload(
        deck_key="demo1234",
        state_dir=tmp_path / "state",
        deck_path=v2.pptx_path,
        mode="diff",
        report=report,
        before_pngs=b_pngs,
        after_pngs=a_pngs,
    )
    raw = json.dumps(payload, ensure_ascii=False)
    assert len(raw.encode("utf-8")) < MAX_MCP_TOOL_RESULT_BYTES
    assert "data:image/" not in raw
    slide_item = payload["slides"][2]
    for removed_key in (
        "shapes",
        "shapeChanges",
        "textDiffs",
        "diffBboxes",
        "kicker",
        "charDelta",
        "sourceMapping",
        "hasBeforeImg",
        "hasAfterImg",
        "hasPrevImg",
        "prevDiffBboxes",
    ):
        assert removed_key not in slide_item
    shapes_map = build_slide_shapes_map(mode="diff", report=report)
    assert shapes_map[slide_item["id"]]

    # Preview bundle writes only machine-readable ledger + JSON
    art_prev = write_preview_bundle(v1, tmp_path / "out_prev")
    assert art_prev["ledger_md"].exists()
    assert art_prev["report_json"].exists()
    assert "html" not in art_prev
