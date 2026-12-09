"""Milestone 8 tests: destructive fault drills, atomic state rotation, concurrency locks, and input hard guards."""

from __future__ import annotations

import asyncio
import json
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Sequence

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches, Pt

from harness_slide import mcp_server
from harness_slide.extract import extract_deck_snapshot, validate_pptx_file
from harness_slide.lint import lint_deck
from harness_slide.models import AnnotationItem
from harness_slide.render import powerpoint_com
from harness_slide.render.base import Renderer, RenderResult, cleanup_stale_slide_pngs, slide_png_filename
from harness_slide.state import freeze_deck, load_annotations, resolve_annotations, save_annotation, sync_deck


class _FastMockRenderer(Renderer):
    name = "fast_mock"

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
            img = Image.new("RGB", (width, height), (246, 248, 252))
            draw = ImageDraw.Draw(img)
            hval = abs(hash(combined)) % 180
            draw.rectangle([40, 50, 240 + hval, 180], fill=(37, 99, 235))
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


def _make_deck(
    path: Path,
    *,
    slide_titles: Sequence[str] = ("封面页", "核心架构", "结论总结"),
    font_name: str | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    for title in slide_titles:
        s = prs.slides.add_slide(blank)
        tb = s.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(10.0), Inches(0.9))
        tb.name = "MainTitle"
        run = tb.text_frame.paragraphs[0].add_run()
        run.text = title
        run.font.size = Pt(28)
        if font_name:
            run.font.name = font_name
    prs.save(str(path))
    return path


def _has_stage_or_old_dirs(root: Path) -> list[Path]:
    return [
        p
        for p in root.rglob("*")
        if p.is_dir() and (".stage." in p.name or ".old." in p.name)
    ]


# ---------------------------------------------------------------------------
# Drill 1: Corrupted / truncated / non-.pptx / encrypted files & atomic freeze rollback
# ---------------------------------------------------------------------------


def test_drill_1_corrupted_non_pptx_encrypted_and_atomic_freeze_rollback(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data")
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _FastMockRenderer())
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _FastMockRenderer())

    # 1a. Truncated .pptx raises ValueError cleanly (never raw BadZipFile)
    good = _make_deck(tmp_path / "good.pptx", slide_titles=("Slide 1",))
    truncated = tmp_path / "truncated.pptx"
    raw_bytes = good.read_bytes()
    truncated.write_bytes(raw_bytes[: max(64, len(raw_bytes) // 3)])

    for fn in (validate_pptx_file, extract_deck_snapshot, freeze_deck):
        with pytest.raises(ValueError) as exc_info:
            fn(truncated)
        assert not isinstance(exc_info.value, zipfile.BadZipFile)
        assert "Corrupted" in str(exc_info.value) or "truncated" in str(exc_info.value).lower()

    async def _check_mcp_errors():
        with pytest.raises(ValueError):
            await mcp_server.open_workbench(pptx_path=str(truncated))
        with pytest.raises(ValueError):
            await mcp_server.load_deck(pptx_path=str(truncated))
        with pytest.raises(ValueError):
            await mcp_server.verify_slides(pptx_path=str(truncated))

    asyncio.run(_check_mcp_errors())

    # 1b. Non-.pptx extension
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("not a deck", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported presentation extension"):
        validate_pptx_file(txt_file)

    # 1c. Plain ZIP renamed to .pptx without OOXML presentation structure
    fake_zip = tmp_path / "plain_zip.pptx"
    with zipfile.ZipFile(fake_zip, "w") as zf:
        zf.writestr("hello.txt", "world")
    with pytest.raises(ValueError, match="Invalid .pptx OOXML structure"):
        validate_pptx_file(fake_zip)

    # 1d. Fake OLE2 encrypted container with .pptx extension
    ole_enc = tmp_path / "encrypted.pptx"
    ole_enc.write_bytes(
        b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
        + b"\x00" * 32
        + "EncryptedPackage".encode("utf-16le")
        + b"\x00" * 64
    )
    with pytest.raises(ValueError, match="Encrypted"):
        validate_pptx_file(ole_enc)

    # 1e. Atomic freeze rollback: existing baseline & manifest stay intact on failed re-freeze
    state_dir = tmp_path / "atomic_state"
    fr1 = freeze_deck(good, state_dir=state_dir)
    manifest_before = (state_dir / "manifest.json").read_text(encoding="utf-8")
    baseline_png_before = (state_dir / "baseline" / "renders" / "slide_001.png").read_bytes()

    with pytest.raises(ValueError):
        freeze_deck(truncated, state_dir=state_dir)
    assert (state_dir / "manifest.json").read_text(encoding="utf-8") == manifest_before
    assert (state_dir / "baseline" / "renders" / "slide_001.png").read_bytes() == baseline_png_before
    assert _has_stage_or_old_dirs(state_dir) == []

    # Simulate renderer crash mid-freeze
    class _FailingRenderer(Renderer):
        name = "failing"

        def is_available(self) -> bool:
            return True

        def render_slides(self, pptx_path, out_dir, slides=None, width=640, height=360) -> RenderResult:
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            (Path(out_dir) / "partial.tmp").write_bytes(b"incomplete")
            raise RuntimeError("Simulated mid-render process kill")

    with pytest.raises(RuntimeError, match="Simulated mid-render process kill"):
        freeze_deck(good, state_dir=state_dir, renderer=_FailingRenderer())

    assert (state_dir / "manifest.json").read_text(encoding="utf-8") == manifest_before
    assert (state_dir / "baseline" / "hash_check" if False else state_dir / "baseline" / "renders" / "slide_001.png").read_bytes() == baseline_png_before
    assert fr1.baseline_hash in manifest_before
    assert _has_stage_or_old_dirs(state_dir) == []


# ---------------------------------------------------------------------------
# Drill 2: 0-slide empty .pptx handling
# ---------------------------------------------------------------------------


def test_drill_2_zero_slide_empty_pptx(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data")
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _FastMockRenderer())
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _FastMockRenderer())

    empty_pptx = _make_deck(tmp_path / "empty_zero_slides.pptx", slide_titles=())
    snap = extract_deck_snapshot(empty_pptx)
    assert snap.slide_count == 0
    assert snap.slides == []
    assert lint_deck(empty_pptx, deck=snap) == []

    sdir = tmp_path / "empty_state"
    fr = freeze_deck(empty_pptx, state_dir=sdir)
    assert fr.slide_count == 0

    sr = sync_deck(empty_pptx, state_dir=sdir, publish=True)
    assert sr.report.before_count == 0
    assert sr.report.after_count == 0
    assert sr.rendered_slides == []

    async def _run_mcp():
        opened = (await mcp_server.open_workbench(pptx_path=str(empty_pptx), state_dir=str(sdir))).structuredContent
        assert opened["slides"] == []
        assert opened["summary"]["changed_total"] == 0

        verified = (await mcp_server.verify_slides(pptx_path=str(empty_pptx), state_dir=str(sdir))).structuredContent
        assert verified["converged"] is True
        assert verified["rendered_slides"] == []

    asyncio.run(_run_mcp())


# ---------------------------------------------------------------------------
# Drill 3: Chinese characters + spaces in .pptx and state_dir paths
# ---------------------------------------------------------------------------


def test_drill_3_chinese_and_spaces_path(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data 缓存")
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _FastMockRenderer())
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _FastMockRenderer())

    cjk_dir = tmp_path / "季度 汇报 2026"
    cjk_pptx = _make_deck(cjk_dir / "产品 方案 V1.pptx", slide_titles=("首页 概览", "数据 指标"))
    cjk_state = tmp_path / "状态 目录 空格"

    fr = freeze_deck(cjk_pptx, state_dir=cjk_state)
    assert fr.slide_count == 2

    sr = sync_deck(cjk_pptx, state_dir=cjk_state, publish=False)
    assert sr.report.summary["unchanged"] == 2

    async def _run_mcp():
        opened = (
            await mcp_server.open_workbench(pptx_path=str(cjk_pptx), state_dir=str(cjk_state))
        ).structuredContent
        assert opened["deckName"] == "产品 方案 V1.pptx"
        assert len(opened["slides"]) == 2

        loaded = (await mcp_server.load_deck(pptx_path=f'"{cjk_pptx}"')).structuredContent
        assert loaded["deckPath"] == str(cjk_pptx.resolve())

        saved = (
            await mcp_server.save_annotation(
                deck_key=opened["deckKey"],
                slide_index=1,
                note="中文空格路径下的批注",
                kind="point",
                x=0.4,
                y=0.5,
            )
        ).structuredContent
        assert len(saved["annotations"]) == 1

        verified = (
            await mcp_server.verify_slides(pptx_path=str(cjk_pptx), state_dir=str(cjk_state))
        ).structuredContent
        assert verified["converged"] is True

    asyncio.run(_run_mcp())


# ---------------------------------------------------------------------------
# Drill 4: Consecutive duplicate freeze / sync idempotency & stale artifact cleanup
# ---------------------------------------------------------------------------


def test_drill_4_duplicate_freeze_and_sync_idempotency(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _FastMockRenderer())

    deck = _make_deck(tmp_path / "idem.pptx", slide_titles=("P1", "P2", "P3"))
    sdir = tmp_path / "idem_state"

    # Two consecutive freeze calls, with stale slide_099.png injected between them
    fr1 = freeze_deck(deck, state_dir=sdir)
    stale_png = sdir / "current" / "renders" / "slide_099.png"
    stale_png.write_bytes(b"stale")
    fr2 = freeze_deck(deck, state_dir=sdir)

    assert fr1.baseline_hash == fr2.baseline_hash
    assert not stale_png.exists()
    assert sorted(p.name for p in (sdir / "current" / "renders").glob("*.png")) == [
        "slide_001.png",
        "slide_002.png",
        "slide_003.png",
    ]
    assert _has_stage_or_old_dirs(sdir) == []

    save_annotation(
        sdir,
        AnnotationItem(id="", slide_index=2, note="Keep single annotation"),
        deck_path=str(deck),
    )

    # Two consecutive non-publishing sync calls -> identical summary, lints, and annotations
    s1 = sync_deck(deck, state_dir=sdir, publish=False, enable_lint=True)
    s2 = sync_deck(deck, state_dir=sdir, publish=False, enable_lint=True)
    assert s1.report.summary == s2.report.summary
    assert len(s1.report.lint_issues) == len(s2.report.lint_issues)
    assert len(load_annotations(sdir)) == 1
    assert _has_stage_or_old_dirs(sdir) == []

    # Publish Round 1, modify deck, then publish Round 2 twice consecutively on unchanged deck
    _make_deck(deck, slide_titles=("P1", "P2 Updated", "P3"))
    p1 = sync_deck(deck, state_dir=sdir, publish=True)
    assert p1.publish_count == 1

    _make_deck(deck, slide_titles=("P1", "P2 Updated", "P3 Updated"))
    p2a = sync_deck(deck, state_dir=sdir, publish=True, compare="both")
    prev_hash_before = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))["prev_published_hash"]
    p2b = sync_deck(deck, state_dir=sdir, publish=True, compare="both")
    prev_hash_after = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))["prev_published_hash"]

    assert p2a.publish_count == 2
    assert p2b.publish_count == 3
    assert prev_hash_before == prev_hash_after
    assert _has_stage_or_old_dirs(sdir) == []

    # Shrink deck from 3 slides -> 1 slide: stale PNGs > 1 must be cleaned in current & last_published
    _make_deck(deck, slide_titles=("Only Slide 1",))
    p_shrink = sync_deck(deck, state_dir=sdir, publish=True)
    assert p_shrink.rendered_slides == [1]
    assert sorted(p.name for p in (sdir / "current" / "renders").glob("*.png")) == ["slide_001.png"]
    assert sorted(p.name for p in (sdir / "last_published" / "renders").glob("*.png")) == ["slide_001.png"]
    assert _has_stage_or_old_dirs(sdir) == []


# ---------------------------------------------------------------------------
# Drill 5: Concurrent save_annotation & resolve_annotations without lost updates
# ---------------------------------------------------------------------------


def test_drill_5_concurrent_save_annotation_and_mcp_gather(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data")
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _FastMockRenderer())
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _FastMockRenderer())

    sdir = tmp_path / "concurrent_state"
    sdir.mkdir(parents=True, exist_ok=True)
    total_threads = 24

    def _worker(idx: int) -> str:
        saved = save_annotation(
            sdir,
            AnnotationItem(
                id=f"ann_t_{idx:02d}",
                slide_index=(idx % 3) + 1,
                note=f"Concurrent note {idx}",
                kind="point",
                x=0.1 + (idx % 5) * 0.1,
                y=0.2,
            ),
            deck_path=str(tmp_path / "deck.pptx"),
        )
        return saved.id

    with ThreadPoolExecutor(max_workers=12) as pool:
        returned_ids = list(pool.map(_worker, range(total_threads)))

    assert len(returned_ids) == total_threads
    loaded = load_annotations(sdir)
    assert len(loaded) == total_threads
    assert {a.id for a in loaded} == {f"ann_t_{i:02d}" for i in range(total_threads)}

    # Also test concurrent resolve_annotations + save_annotation via MCP server tools
    deck = _make_deck(tmp_path / "mcp_conc.pptx", slide_titles=("Slide 1",))
    mcp_state = tmp_path / "mcp_conc_state"

    async def _run_mcp_concurrency():
        opened = (
            await mcp_server.open_workbench(pptx_path=str(deck), state_dir=str(mcp_state))
        ).structuredContent
        deck_key = opened["deckKey"]

        results = await asyncio.gather(
            *[
                mcp_server.save_annotation(
                    deck_key=deck_key,
                    slide_index=1,
                    note=f"MCP concurrent note {i}",
                    kind="point",
                    x=0.2,
                    y=0.3,
                )
                for i in range(12)
            ]
        )
        created_ids = [r.structuredContent["annotation"]["id"] for r in results]
        final_anns = load_annotations(mcp_state)
        assert len(final_anns) == 12
        assert {a.id for a in final_anns} == set(created_ids)

        resolved = resolve_annotations(mcp_state, annotation_ids=created_ids[:6], status="addressed")
        assert sum(1 for a in resolved if a.status == "addressed") == 6
        assert sum(1 for a in resolved if a.status == "open") == 6

    asyncio.run(_run_mcp_concurrency())


# ---------------------------------------------------------------------------
# Feature verifications: missing font audit linkage, Mode 2 external_edits, Windows CSV PID parsing
# ---------------------------------------------------------------------------


def test_missing_font_linkage_mode2_external_edits_and_csv_pids(tmp_path: Path, monkeypatch):
    mcp_server._RUNTIME.set_data_dir(tmp_path / "mcp_data")
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _FastMockRenderer())
    monkeypatch.setattr(mcp_server._RUNTIME, "get_warm_renderer", lambda backend="auto": _FastMockRenderer())

    # 1. Missing font audit linkage across freeze_deck, open_workbench, summary text, and compiled HTML
    custom_font = "NonExistentHarnessTestFontXYZ"
    deck = _make_deck(tmp_path / "font_deck.pptx", slide_titles=("Font Check",), font_name=custom_font)
    sdir = tmp_path / "font_state"

    fr = freeze_deck(deck, state_dir=sdir)
    assert custom_font in fr.missing_fonts
    manifest = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))
    assert custom_font in manifest["missing_fonts"]

    # 2. Mode 2 open_workbench triggers external_edits when disk .pptx was modified externally
    _make_deck(deck, slide_titles=("Externally Modified In PowerPoint",), font_name=custom_font)

    async def _run_mode2():
        res = await mcp_server.open_workbench(pptx_path=str(deck), state_dir=str(sdir))
        sc = res.structuredContent
        summary_text = res.content[0].text
        assert sc["mode"] == "diff"
        assert sc["externalEdits"] is not None
        assert sc["externalEdits"]["detected"] is True
        assert "WARNING: External disk edit detected" in summary_text
        assert custom_font in sc["missingFonts"]
        assert "WARNING: Missing host font(s)" in summary_text

        html = (await mcp_server.mcp.read_resource(mcp_server.APP_URI))[0].content
        assert "font-warn" in html
        assert "missingFonts" in html

    asyncio.run(_run_mode2())

    # 2b. Replacing missing font on disk refreshes missing_fonts on next sync_deck()
    _make_deck(deck, slide_titles=("Font Fixed Slide",), font_name="Arial")
    refreshed = sync_deck(deck, state_dir=sdir, publish=False)
    assert custom_font not in refreshed.missing_fonts
    updated_manifest = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))
    assert custom_font not in updated_manifest["missing_fonts"]
    assert updated_manifest["missing_fonts_hash"] == refreshed.after_deck.file_hash

    # 3. _list_process_pids parses English CSV (with quoted comma memory), English INFO:, and Chinese 信息:
    monkeypatch.setattr(powerpoint_com.sys, "platform", "win32")
    sample_stdout = "\n".join(
        [
            'INFO: No tasks are running which match the specified criteria.',
            '信息: 没有运行的任务匹配指定标准。',
            '"POWERPNT.EXE","43210","Console","1","12,340 K"',
            '"POWERPNT.EXE","9876","Services","0","128,456 K"',
            '"OTHER.EXE","1111","Console","1","1,024 K"',
        ]
    )
    monkeypatch.setattr(
        powerpoint_com.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=sample_stdout, stderr=""),
    )
    pids = powerpoint_com._list_process_pids("POWERPNT.EXE")
    assert pids == {43210, 9876}
