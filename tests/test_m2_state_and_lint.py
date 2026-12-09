"""Unit tests for Milestone 2: static layout lint and freeze/sync dual-baseline state."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

from harness_slide.lint import filter_new_lint_issues, lint_deck
from harness_slide.render.base import Renderer, RenderResult, cleanup_stale_slide_pngs, slide_png_filename
from harness_slide.state import freeze_deck, sync_deck


class _MockRenderer(Renderer):
    """Fast deterministic mock renderer that draws slide text hash as color blocks."""

    name = "mock"

    def __init__(self) -> None:
        self.calls: list[list[int] | None] = []

    def is_available(self) -> bool:
        return True

    def render_slides(
        self,
        pptx_path: str | Path,
        out_dir: str | Path,
        slides: Sequence[int] | None = None,
        width: int = 640,
        height: int = 360,
    ) -> RenderResult:
        self.calls.append(list(slides) if slides is not None else None)
        prs = Presentation(str(pptx_path))
        total = len(prs.slides)
        dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)
        cleaned = cleanup_stale_slide_pngs(dest, total)
        targets = list(range(1, total + 1)) if slides is None else [i for i in slides if 1 <= i <= total]

        exported: dict[int, Path] = {}
        for idx in targets:
            slide = prs.slides[idx - 1]
            combined = "|".join(
                shp.text_frame.text.strip()
                for shp in slide.shapes
                if getattr(shp, "has_text_frame", False)
            )
            img = Image.new("RGB", (width, height), (245, 246, 250))
            draw = ImageDraw.Draw(img)
            # Draw deterministic band reflecting slide content
            hval = abs(hash(combined)) % 200
            draw.rectangle([40, 60, 260 + (hval % 200), 180], fill=(30 + (hval % 150), 90, 200))
            out_png = dest / slide_png_filename(idx)
            img.save(out_png)
            exported[idx] = out_png

        return RenderResult(
            backend=self.name,
            pptx_path=Path(pptx_path),
            out_dir=dest,
            total_slides=total,
            exported_paths=exported,
            cleaned_stale_files=cleaned,
        )


def _make_lint_deck(path: Path, add_new_bugs: bool = False) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    s1 = prs.slides.add_slide(blank)
    # Pre-existing tiny font warning
    tb_small = s1.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(5.0), Inches(0.5))
    r = tb_small.text_frame.paragraphs[0].add_run()
    r.text = "历史遗留小字号文案"
    r.font.size = Pt(8)

    if add_new_bugs:
        # 1. Out of bounds shape
        tb_oob = s1.shapes.add_textbox(Inches(11.5), Inches(1.5), Inches(2.6), Inches(0.8))
        r2 = tb_oob.text_frame.paragraphs[0].add_run()
        r2.text = "超出画布右边界"
        r2.font.size = Pt(16)

        # 2. Text overflow risk
        tb_ovf = s1.shapes.add_textbox(Inches(0.8), Inches(2.2), Inches(2.0), Inches(0.35))
        r3 = tb_ovf.text_frame.paragraphs[0].add_run()
        r3.text = "这是一段明显会超出极窄极矮文本框高度的长中文描述文本用于验证溢出估算规则"
        r3.font.size = Pt(18)

        # 3. Text occluded by higher z-order opaque shape
        tb_hidden = s1.shapes.add_textbox(Inches(4.0), Inches(3.5), Inches(3.0), Inches(1.0))
        r4 = tb_hidden.text_frame.paragraphs[0].add_run()
        r4.text = "被上方色块遮挡的底层文字"
        r4.font.size = Pt(16)

        cover = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(3.8), Inches(3.4), Inches(3.4), Inches(1.2))
        cover.fill.solid()
        cover.fill.fore_color.rgb = RGBColor(30, 40, 60)

    prs.save(str(path))
    return path


def test_lint_rules_and_incremental_baseline_filter(tmp_path: Path):
    base_pptx = _make_lint_deck(tmp_path / "base.pptx", add_new_bugs=False)
    cur_pptx = _make_lint_deck(tmp_path / "cur.pptx", add_new_bugs=True)

    base_issues = lint_deck(base_pptx)
    assert any(i.rule == "FONT_TOO_SMALL" for i in base_issues)

    cur_issues = lint_deck(cur_pptx)
    cur_rules = {i.rule for i in cur_issues}
    assert "FONT_TOO_SMALL" in cur_rules
    assert "SHAPE_OUT_OF_BOUNDS" in cur_rules
    assert "TEXT_OVERFLOW_RISK" in cur_rules
    assert "TEXT_OCCLUDED" in cur_rules

    # Incremental filter should drop the pre-existing FONT_TOO_SMALL and report only new issues
    new_only = filter_new_lint_issues(base_issues, cur_issues)
    new_rules = {i.rule for i in new_only}
    assert "FONT_TOO_SMALL" not in new_rules
    assert "SHAPE_OUT_OF_BOUNDS" in new_rules
    assert "TEXT_OCCLUDED" in new_rules

    # High text density (>350 chars) should emit informational 'info', never 'warning'/'error'
    dense_pptx = tmp_path / "dense.pptx"
    prs_dense = Presentation()
    s_dense = prs_dense.slides.add_slide(prs_dense.slide_layouts[6])
    tb_dense = s_dense.shapes.add_textbox(Inches(0.6), Inches(0.6), Inches(11.0), Inches(5.0))
    r_dense = tb_dense.text_frame.paragraphs[0].add_run()
    r_dense.text = "A" * 420
    r_dense.font.size = Pt(14)
    prs_dense.save(str(dense_pptx))
    dense_issues = [i for i in lint_deck(dense_pptx) if i.rule == "HIGH_TEXT_DENSITY"]
    assert len(dense_issues) == 1
    assert dense_issues[0].severity == "info"


def _build_3slide_deck(path: Path, s1_txt: str, s2_txt: str, s3_txt: str) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    for title, body in [("封面", s1_txt), ("架构", s2_txt), ("结论", s3_txt)]:
        s = prs.slides.add_slide(blank)
        tbox = s.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(9.0), Inches(0.8))
        r1 = tbox.text_frame.paragraphs[0].add_run()
        r1.text = title
        r1.font.size = Pt(28)
        bbox = s.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(9.0), Inches(1.2))
        r2 = bbox.text_frame.paragraphs[0].add_run()
        r2.text = body
        r2.font.size = Pt(18)
    prs.save(str(path))
    return path


def test_freeze_and_sync_incremental_dual_baseline(tmp_path: Path, monkeypatch):
    mock_renderer = _MockRenderer()
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": mock_renderer)

    deck_path = tmp_path / "deck.pptx"
    state_dir = tmp_path / "state"
    _build_3slide_deck(deck_path, "初版封面", "初版架构", "初版结论")

    # 1. Freeze baseline
    fr = freeze_deck(deck_path, state_dir=state_dir)
    assert fr.slide_count == 3
    assert mock_renderer.calls[-1] is None  # full render on freeze

    # 2. Round 1 edit: modify ONLY Slide 2 -> internal sync (no publish)
    _build_3slide_deck(deck_path, "初版封面", "第一轮修改后的架构说明", "初版结论")
    r1_internal = sync_deck(
        deck_path,
        state_dir=state_dir,
        slides=[2],
        expect_only=[2],
        publish=False,
    )
    assert r1_internal.report.exit_code == 0
    assert r1_internal.rendered_slides == [2]  # incremental: ONLY slide 2 rendered!
    assert "html" not in r1_internal.artifacts

    # 3. Publish Round 1 -> promotes Round 1 to prev_published
    r1_pub = sync_deck(
        deck_path,
        state_dir=state_dir,
        slides=[2],
        publish=True,
        out_dir=tmp_path / "out_r1",
    )
    assert r1_pub.published is True
    assert r1_pub.publish_count == 1
    assert r1_pub.artifacts["report_json"].name == "diff_report.json"

    # 4. Round 2 edit: modify ONLY Slide 3 (Slide 2 stays as Round 1)
    _build_3slide_deck(deck_path, "初版封面", "第一轮修改后的架构说明", "第二轮更新后的结论页")

    # 4a. Compare against prev (--compare prev): ONLY Slide 3 changed since Round 1!
    r2_prev = sync_deck(
        deck_path,
        state_dir=state_dir,
        slides=[3],
        expect_only=[3],
        compare="prev",
        publish=False,
    )
    assert r2_prev.report.exit_code == 0
    changed_vs_prev = [a.after_index for a in r2_prev.report.alignments if a.is_changed]
    assert changed_vs_prev == [3]

    # 4b. Compare against BOTH (--compare both --publish): computes dual-baseline overlay!
    r2_both = sync_deck(
        deck_path,
        state_dir=state_dir,
        slides=[3],
        compare="both",
        publish=True,
        out_dir=tmp_path / "out_r2",
    )
    assert r2_both.publish_count == 2
    assert r2_both.prev_overlay is not None
    assert r2_both.prev_overlay[3]["prev_changed"] is True
    assert r2_both.prev_overlay[2]["prev_changed"] is False

    # Verify manifest reflects publish_count == 2
    manifest = json.loads((state_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["publish_count"] == 2
    assert manifest["has_prev_published"] is True


def _insert_slide_at_pos2(path: Path, title: str, body: str) -> None:
    prs = Presentation(str(path))
    blank = prs.slide_layouts[6]
    s = prs.slides.add_slide(blank)
    tbox = s.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(9.0), Inches(0.8))
    r1 = tbox.text_frame.paragraphs[0].add_run()
    r1.text = title
    r1.font.size = Pt(28)
    bbox = s.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(9.0), Inches(1.2))
    r2 = bbox.text_frame.paragraphs[0].add_run()
    r2.text = body
    r2.font.size = Pt(18)
    sld_id_lst = prs.slides._sldIdLst
    sld_id_lst.insert(1, sld_id_lst[-1])
    prs.save(str(path))


def _swap_slides_2_and_3(path: Path) -> None:
    prs = Presentation(str(path))
    sld_id_lst = prs.slides._sldIdLst
    sld_id_lst.insert(1, sld_id_lst[2])
    prs.save(str(path))


def test_sync_slides_upgrades_to_full_render_on_insert_and_reorder(tmp_path: Path, monkeypatch):
    mock_renderer = _MockRenderer()
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": mock_renderer)

    # Case 1: Slide insertion shifts subsequent slide indices -> must upgrade slides=[2] to full render
    deck_path = tmp_path / "insert_deck.pptx"
    state_dir = tmp_path / "state_insert"
    _build_3slide_deck(deck_path, "初版封面", "初版架构", "初版结论")
    freeze_deck(deck_path, state_dir=state_dir)

    _insert_slide_at_pos2(deck_path, "新增过渡页", "这是插入在第2页的全新过渡说明")
    res_insert = sync_deck(
        deck_path,
        state_dir=state_dir,
        slides=[2],
        publish=False,
    )
    assert res_insert.rendered_slides == [1, 2, 3, 4]
    assert mock_renderer.calls[-1] is None
    assert len(res_insert.warnings) >= 1

    by_after = {a.after_index: a for a in res_insert.report.alignments if a.after_index is not None}
    assert by_after[2].status == "added"
    for shifted_idx in (3, 4):
        al = by_after[shifted_idx]
        assert al.status == "unchanged"
        assert al.pixel_diff is not None
        assert al.pixel_diff.is_visually_changed is False
        assert al.pixel_diff.diff_ratio_pct == 0.0

    # Case 2: Reorder (same total slide count = 3, swap Slide 2 & 3) -> must also upgrade slides=[2] to full render
    reorder_deck = tmp_path / "reorder_deck.pptx"
    reorder_state = tmp_path / "state_reorder"
    _build_3slide_deck(reorder_deck, "初版封面", "初版架构", "初版结论")
    freeze_deck(reorder_deck, state_dir=reorder_state)

    _swap_slides_2_and_3(reorder_deck)
    res_reorder = sync_deck(
        reorder_deck,
        state_dir=reorder_state,
        slides=[2],
        publish=False,
    )
    assert res_reorder.rendered_slides == [1, 2, 3]
    assert mock_renderer.calls[-1] is None
    assert len(res_reorder.warnings) >= 1

    for al in res_reorder.report.alignments:
        if al.before_index is not None and al.after_index is not None:
            assert al.pixel_diff is not None
            assert al.pixel_diff.is_visually_changed is False
            assert al.pixel_diff.diff_ratio_pct == 0.0
