"""Tests for Milestone 5: Pillow C pixel diff, ShapeBox index, semantic diff, zero-lock, 3-lock COM guard, and external-edit guard."""

from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

from harness_slide.cli import main as cli_main
from harness_slide.extract import extract_deck_snapshot
from harness_slide.models import AnnotationItem
from harness_slide.pixel_diff import classify_shape_changes, compute_pixel_diff
from harness_slide.render.base import Renderer, RenderResult, slide_png_filename, staged_temp_pptx
from harness_slide.render.libreoffice import LibreOfficeRenderer
from harness_slide.render.powerpoint_com import _WarmCOMWorker, should_quit_com_app
from harness_slide.state import (
    delete_annotation,
    detect_external_edits,
    freeze_deck,
    get_open_annotations,
    load_annotations,
    resolve_annotations,
    save_annotation,
)


def _make_rich_shape_deck(
    path: Path,
    *,
    rect_pos: tuple[float, float] = (1.0, 2.0),
    rect_size: tuple[float, float] = (3.0, 1.5),
    rect_color: tuple[int, int, int] = (37, 99, 235),
    title_text: str = "Initial Title",
    extra_circle: bool = False,
) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    s = prs.slides.add_slide(blank)

    tb = s.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(10.0), Inches(0.9))
    tb.name = "MainTitle"
    r = tb.text_frame.paragraphs[0].add_run()
    r.text = title_text
    r.font.size = Pt(30)

    box = s.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(rect_pos[0]),
        Inches(rect_pos[1]),
        Inches(rect_size[0]),
        Inches(rect_size[1]),
    )
    box.name = "HeroCard"
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(*rect_color)

    # Embedded image
    img_path = path.parent / "_fixture_img.png"
    if not img_path.exists():
        Image.new("RGB", (120, 80), (20, 140, 90)).save(img_path)
    pic = s.shapes.add_picture(str(img_path), Inches(8.0), Inches(2.0), Inches(3.2), Inches(2.0))
    pic.name = "HeroPhoto"

    if extra_circle:
        c = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(5.0), Inches(4.5), Inches(1.5), Inches(1.5))
        c.name = "AddedBadge"

    prs.save(str(path))
    return path


def test_pillow_c_pixel_diff_1080p_speed_and_exact_bboxes(tmp_path: Path):
    p_a = tmp_path / "1080a.png"
    p_b = tmp_path / "1080b.png"
    img_a = Image.new("RGB", (1920, 1080), (255, 255, 255))
    img_b = Image.new("RGB", (1920, 1080), (255, 255, 255))
    draw_b = ImageDraw.Draw(img_b)
    draw_b.rectangle([200, 180, 520, 340], fill=(37, 99, 235))
    img_a.save(p_a)
    img_b.save(p_b)

    t0 = time.perf_counter()
    res = compute_pixel_diff(p_a, p_b)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert res.is_visually_changed is True
    assert res.changed_pixels == (520 - 200 + 1) * (340 - 180 + 1)
    assert len(res.bboxes) == 1
    # Should run well under 500ms even on slow CI VMs (locally ~13ms after image load)
    assert elapsed_ms < 2000.0


def test_full_shape_index_and_semantic_change_classification(tmp_path: Path):
    p1 = _make_rich_shape_deck(tmp_path / "s1.pptx")
    p2 = _make_rich_shape_deck(
        tmp_path / "s2.pptx",
        rect_pos=(1.6, 2.3),
        rect_size=(3.8, 1.8),
        rect_color=(220, 38, 38),
        title_text="Edited Title",
        extra_circle=True,
    )

    d1 = extract_deck_snapshot(p1)
    d2 = extract_deck_snapshot(p2)

    kinds1 = {s.kind for s in d1.slides[0].shapes}
    assert {"text", "shape", "picture"}.issubset(kinds1)

    changes, cats = classify_shape_changes(d1.slides[0], d2.slides[0])
    assert {"text_edited", "moved", "resized", "style_changed", "added"}.issubset(set(cats))

    by_name = {c.shape_name: c for c in changes}
    assert "text_edited" in by_name["MainTitle"].categories
    assert {"moved", "resized", "style_changed"}.issubset(set(by_name["HeroCard"].categories))
    assert "added" in by_name["AddedBadge"].categories


def test_staged_temp_pptx_zero_lock_for_libreoffice(tmp_path: Path, monkeypatch):
    src = _make_rich_shape_deck(tmp_path / "live.pptx")
    with staged_temp_pptx(src) as temp_copy:
        assert temp_copy != src
        assert temp_copy.exists()
        assert temp_copy.read_bytes() == src.read_bytes()

    opened_paths: list[Path] = []
    fake_soffice = tmp_path / "soffice.exe"
    fake_soffice.write_text("", encoding="utf-8")

    import subprocess

    real_run = subprocess.run

    def _fake_run(cmd, **kwargs):
        if not isinstance(cmd, (list, tuple)) or not cmd or str(cmd[0]) != str(fake_soffice):
            return real_run(cmd, **kwargs)
        passed_input = Path(cmd[-1])
        opened_paths.append(passed_input)
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        img = Image.new("RGB", (320, 180), (240, 240, 240))
        img.save(outdir / f"{passed_input.stem}.pdf")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("harness_slide.render.libreoffice.subprocess.run", _fake_run)
    lo = LibreOfficeRenderer(soffice_path=fake_soffice)
    lo.render_slides(src, tmp_path / "out", slides=[1])
    assert len(opened_paths) == 1
    assert opened_paths[0] != src


def test_three_safety_locks_and_warm_sta_worker(tmp_path: Path, monkeypatch):
    class _Col:
        def __init__(self, count: int, fail: bool = False) -> None:
            self._count = count
            self._fail = fail

        @property
        def Count(self) -> int:
            if self._fail:
                raise RuntimeError("COM busy")
            return self._count

    class _FakeApp:
        def __init__(self, pres_count: int = 0, pv_count: int | None = 0, pid: int = 1234, visible: int = 0) -> None:
            self.Presentations = _Col(pres_count)
            if pv_count is not None:
                self.ProtectedViewWindows = _Col(pv_count)
            self._pid = pid
            self.Visible = visible
            self.quit_calls = 0

        def Quit(self) -> None:
            self.quit_calls += 1

    # 1. Not launched by us -> refuse
    app = _FakeApp(0, 0, 1234)
    ok, reason = should_quit_com_app(app, False, 1234, get_app_pid=lambda a: a._pid)
    assert not ok and reason == "not_launched_by_us"

    # 2. PID mismatch -> refuse
    ok, reason = should_quit_com_app(app, True, 9999, get_app_pid=lambda a: a._pid)
    assert not ok and "pid_mismatch" in reason

    # 3. User has an open presentation -> refuse
    app_busy = _FakeApp(1, 0, 1234)
    ok, reason = should_quit_com_app(app_busy, True, 1234, get_app_pid=lambda a: a._pid)
    assert not ok and "presentations_open" in reason

    # 4. Protected view window open -> refuse
    app_pv = _FakeApp(0, 1, 1234)
    ok, reason = should_quit_com_app(app_pv, True, 1234, get_app_pid=lambda a: a._pid)
    assert not ok and "protected_view_open" in reason

    # 5. WPS without ProtectedViewWindows + empty presentations + matching PID -> allow
    app_wps = _FakeApp(0, None, 1234)
    ok, reason = should_quit_com_app(app_wps, True, 1234, get_app_pid=lambda a: a._pid)
    assert ok and reason == "ok"

    # 5b. Visible desktop window -> refuse even if Presentations.Count == 0
    app_vis = _FakeApp(0, 0, 1234, visible=-1)
    ok, reason = should_quit_com_app(app_vis, True, 1234, get_app_pid=lambda a: a._pid)
    assert not ok and reason == "window_visible"

    # 6. Test _WarmCOMWorker reuse, idle auto-sleep, and timeout circuit breaker with mocked pythoncom
    fake_pythoncom = types.SimpleNamespace(
        COINIT_APARTMENTTHREADED=2,
        CoInitializeEx=lambda mode: None,
        CoUninitialize=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "pythoncom", fake_pythoncom)

    created_apps: list[_FakeApp] = []

    def _acq(prog_id: str, proc_name: str):
        a = _FakeApp(0, 0, 5678)
        created_apps.append(a)
        return a, True, 5678

    def _exp(app, backend_name, pptx_path, out_dir, slides, width, height):
        out_p = Path(out_dir) / slide_png_filename(1)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(b"png")
        return RenderResult(backend=backend_name, pptx_path=Path(pptx_path), out_dir=Path(out_dir), total_slides=1, exported_paths={1: out_p})

    worker = _WarmCOMWorker(
        backend_name="powerpoint_com",
        prog_id="PowerPoint.Application",
        proc_name="POWERPNT.EXE",
        idle_timeout_sec=0.2,
        job_timeout_sec=0.35,
        acquire_fn=_acq,
        export_fn=_exp,
        get_app_pid_fn=lambda a: a._pid,
    )
    # Two rapid jobs reuse the same COM instance
    worker.submit([(tmp_path / "a.pptx", tmp_path / "r1", [1])])
    worker.submit([(tmp_path / "a.pptx", tmp_path / "r2", [1])])
    assert len(created_apps) == 1

    # Wait past idle_timeout_sec -> auto-sleep quits safely
    time.sleep(0.4)
    assert created_apps[0].quit_calls == 1
    assert worker.sleep_count >= 1
    assert not worker.is_alive()

    # Hung job triggers timeout circuit breaker & marks worker poisoned
    def _hung_exp(**kwargs):
        time.sleep(0.8)
        raise AssertionError("unreachable")

    hung_worker = _WarmCOMWorker(
        backend_name="powerpoint_com",
        prog_id="PowerPoint.Application",
        proc_name="POWERPNT.EXE",
        idle_timeout_sec=1.0,
        job_timeout_sec=0.15,
        acquire_fn=_acq,
        export_fn=_hung_exp,
        get_app_pid_fn=lambda a: a._pid,
    )
    try:
        hung_worker.submit([(tmp_path / "a.pptx", tmp_path / "r3", [1])])
        assert False, "Expected TimeoutError"
    except TimeoutError:
        assert hung_worker._poisoned is True


class _DummyRenderer(Renderer):
    name = "dummy"

    def is_available(self) -> bool:
        return True

    def render_slides(self, pptx_path, out_dir, slides=None, width=640, height=360) -> RenderResult:
        prs = Presentation(str(pptx_path))
        dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)
        exported = {}
        for idx in range(1, len(prs.slides) + 1):
            p = dest / slide_png_filename(idx)
            Image.new("RGB", (width, height), (245, 245, 245)).save(p)
            exported[idx] = p
        return RenderResult(backend="dummy", pptx_path=Path(pptx_path), out_dir=dest, total_slides=len(prs.slides), exported_paths=exported)


def test_external_edit_detection_and_annotations_crud(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr("harness_slide.state.get_renderer", lambda backend="auto": _DummyRenderer())

    deck = _make_rich_shape_deck(tmp_path / "deck.pptx")
    sdir = tmp_path / "state"
    freeze_deck(deck, state_dir=sdir)

    # Clean initially
    clean_rep = detect_external_edits(deck, state_dir=sdir)
    assert clean_rep.detected is False
    assert cli_main(["sync", str(deck), "--state-dir", str(sdir), "--check-external-edits", "--json"]) == 0
    _ = capsys.readouterr()

    # Simulate user editing deck directly in PowerPoint/WPS
    _make_rich_shape_deck(
        deck,
        rect_pos=(2.0, 2.5),
        title_text="Human Edited Title",
    )
    dirty_rep = detect_external_edits(deck, state_dir=sdir)
    assert dirty_rep.detected is True
    assert len(dirty_rep.edited_slides) == 1
    assert "text_edited" in dirty_rep.edited_slides[0].change_categories
    assert "moved" in dirty_rep.edited_slides[0].change_categories

    exit_code = cli_main(["sync", str(deck), "--state-dir", str(sdir), "--check-external-edits", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert out["external_edits"]["detected"] is True

    # Annotations CRUD + atomic persistence
    a1 = save_annotation(
        sdir,
        AnnotationItem(
            id="",
            slide_index=1,
            note="把卡片右移一点",
            kind="box",
            x=0.1,
            y=0.2,
            w=0.3,
            h=0.2,
            shape_id=3,
            shape_name="HeroCard",
        ),
        deck_path=str(deck),
    )
    assert a1.id.startswith("ann_")
    assert len(get_open_annotations(sdir)) == 1

    resolve_annotations(sdir, [a1.id], status="resolved")
    assert len(get_open_annotations(sdir)) == 0
    assert load_annotations(sdir)[0].status == "resolved"

    assert delete_annotation(sdir, a1.id) is True
    assert len(load_annotations(sdir)) == 0
