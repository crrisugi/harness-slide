"""Tests for Milestone 3: LibreOffice renderer, font audit, doctor CLI, and complex OOXML fixtures."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image

from harness_slide.align import align_decks
from harness_slide.cli import main as cli_main
from harness_slide.extract import extract_deck_snapshot
from harness_slide.render.fonts import audit_deck_fonts, extract_pptx_fonts
from harness_slide.render.libreoffice import LibreOfficeRenderer
from tests.fixtures.complex_decks import build_complex_deck_pair


def test_complex_ooxml_groups_charts_hidden_and_move_delete_alignment(tmp_path: Path):
    v1_path, v2_path = build_complex_deck_pair(tmp_path)
    d1 = extract_deck_snapshot(v1_path)
    d2 = extract_deck_snapshot(v2_path)

    assert d1.slide_count == 5
    assert d2.slide_count == 4

    # 1. Grouped shapes + 3-column reading order check on v1 Slide 2
    s2_texts = [b.text for b in d1.slides[1].content_blocks]
    assert s2_texts.index("第一栏顶部组合文本") < s2_texts.index("第一栏底部组合文本")
    assert s2_texts.index("第一栏底部组合文本") < s2_texts.index("第二栏顶部文本")
    assert s2_texts.index("第二栏底部文本") < s2_texts.index("第三栏顶部文本")

    # 2. Native chart extraction & speaker notes check on v1 Slide 3
    s3 = d1.slides[2]
    assert len(s3.charts) == 1
    assert s3.charts[0].title == "Incremental Render Speed"
    assert "Latency (s)" in s3.charts[0].series_names
    assert "Q1" in s3.charts[0].categories
    assert "COM 单页增量导出" in s3.notes

    # 3. Hidden slide flag preserved
    assert d1.slides[4].hidden is True
    assert d2.slides[1].hidden is True

    # 4. Alignment detects moved slide (v1 P05 -> v2 P02), modified (v1 P02 -> v2 P03), and removed (v1 P04)
    alignments = align_decks(d1, d2)
    moved_items = [a for a in alignments if a.moved]
    removed_items = [a for a in alignments if a.status == "removed"]
    assert len(moved_items) == 1
    assert moved_items[0].before_index == 5 and moved_items[0].after_index == 2
    assert len(removed_items) == 1
    assert removed_items[0].before_index == 4


def test_font_audit_detects_missing_custom_font(tmp_path: Path):
    v1_path, _ = build_complex_deck_pair(tmp_path)
    refs = extract_pptx_fonts(v1_path)
    assert "NonExistentCorpFontXYZ" in refs
    assert "Arial" in refs

    audit = audit_deck_fonts(v1_path, host_fonts={"arial", "microsoft yahei"})
    assert "Arial" in audit.installed_fonts_matched
    assert "NonExistentCorpFontXYZ" in audit.missing_fonts


def test_libreoffice_renderer_pipeline_with_real_pypdfium2(tmp_path: Path, monkeypatch):
    """Verify LibreOfficeRenderer runs isolated profile, invokes pypdfium2 on-demand, and cleans stale PNGs."""
    fake_pptx = tmp_path / "demo.pptx"
    fake_pptx.write_bytes(b"placeholder")
    fake_soffice = tmp_path / "soffice.exe"
    fake_soffice.write_text("", encoding="utf-8")

    real_run = subprocess.run
    soffice_called = False

    # Create a real 3-page PDF using Pillow to feed pypdfium2
    def _fake_run(cmd, **kwargs):
        nonlocal soffice_called
        if not isinstance(cmd, (list, tuple)) or not cmd or str(cmd[0]) != str(fake_soffice):
            return real_run(cmd, **kwargs)
        soffice_called = True
        assert any(arg.startswith("-env:UserInstallation=") for arg in cmd)
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        pages = [
            Image.new("RGB", (320, 180), (240, 240, 240)),
            Image.new("RGB", (320, 180), (200, 220, 250)),
            Image.new("RGB", (320, 180), (210, 245, 220)),
        ]
        pages[0].save(outdir / "demo.pdf", save_all=True, append_images=pages[1:])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("harness_slide.render.libreoffice.subprocess.run", _fake_run)

    out_dir = tmp_path / "renders"
    out_dir.mkdir()
    # Plant a stale slide_004.png to verify shrinkage cleanup
    stale = out_dir / "slide_004.png"
    stale.write_bytes(b"stale")

    renderer = LibreOfficeRenderer(soffice_path=fake_soffice)
    assert renderer.is_available() is True

    # Request ONLY slide 2 + an out-of-bounds slide 9
    res = renderer.render_slides(fake_pptx, out_dir, slides=[2, 9], width=640, height=360)
    assert soffice_called is True
    assert res.total_slides == 3
    assert list(res.exported_paths.keys()) == [2]
    assert res.exported_paths[2].exists()
    assert res.skipped_out_of_bounds == [9]
    assert not stale.exists()  # stale file cleaned!


def test_doctor_cli_json_output(tmp_path: Path, capsys):
    v1_path, _ = build_complex_deck_pair(tmp_path)
    code = cli_main(["doctor", str(v1_path), "--json"])
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["command"] == "doctor"
    assert "backends" in data
    assert data["font_audit"] is not None
    assert "NonExistentCorpFontXYZ" in data["font_audit"]["missing_fonts"]
    assert code in (0, 2)
