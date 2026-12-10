"""MCP App (SEP-1865) server for harness-slide aux_pane visual review & annotation loop."""

from __future__ import annotations

import argparse
import asyncio
import functools
import hashlib
import json
import os
import tempfile
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Sequence
from urllib.parse import urlparse
from urllib.request import url2pathname

import anyio
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import CallToolResult, TextContent

from harness_slide.align import align_decks
from harness_slide.bundle import (
    build_mcp_workbench_payload,
    build_slide_shapes_map,
    encode_png_to_webp_data_uri,
)
from harness_slide.extract import extract_deck_snapshot, validate_pptx_file
from harness_slide.lint import filter_new_lint_issues, lint_deck
from harness_slide.models import (
    FOOTER_IGNORE_REGION,
    AnnotationItem,
    AnnotationStatus,
    DeckSnapshot,
    DiffReport,
)
from harness_slide.pixel_diff import classify_shape_changes, compute_pixel_diff
from harness_slide.render import BackendChoice, get_renderer
from harness_slide.render.base import Renderer, slide_png_filename
from harness_slide.render.fonts import audit_deck_fonts
from harness_slide.state import (
    CompareMode,
    _atomic_write_text,
    default_state_dir,
    delete_annotation,
    detect_external_edits,
    freeze_deck,
    get_addressed_annotations,
    get_open_annotations,
    load_annotations,
    resolve_annotations as state_resolve_annotations,
    save_annotation as state_save_annotation,
    sync_deck,
)

APP_URI = "ui://harness-slide/workbench.html"

PANE_META: dict[str, Any] = {
    "ui": {
        "resourceUri": APP_URI,
        "visibility": ["app"],
    },
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Slide Review"},
        ]
    },
    "openai/ui": {
        "entrypoints": [
            {"type": "thread"},
        ]
    },
}

APP_ONLY_META: dict[str, Any] = {
    "ui": {"visibility": ["app"]},
}

MODEL_ONLY_META: dict[str, Any] = {
    "ui": {"visibility": ["model"]},
}

_IMAGE_CACHE_MAX = 64
_SHAPES_CACHE_MAX = 16
_TEMPLATES_DIR = Path(__file__).parent / "templates"


class _ServerRuntime:
    """Thread-safe runtime holding plugin data dir, deck registry, WebP/shapes LRU caches, and warm renderer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data_dir = self._resolve_initial_data_dir()
        self._image_cache: OrderedDict[tuple[str, int, int, str], tuple[str, dict[str, int]]] = OrderedDict()
        self._shapes_cache: OrderedDict[str, dict[str, list[dict[str, Any]]]] = OrderedDict()
        self._waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._last_pane_seen: float = 0.0

    @staticmethod
    def _resolve_initial_data_dir() -> Path:
        env_dir = os.environ.get("HARNESS_SLIDE_DATA_DIR")
        if env_dir:
            p = Path(env_dir).resolve()
        else:
            p = Path(tempfile.gettempdir()) / "harness-slide" / "mcp-data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    def set_data_dir(self, path: str | Path) -> None:
        p = Path(path).resolve()
        p.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._data_dir = p
            self._last_pane_seen = 0.0

    @property
    def registry_path(self) -> Path:
        return self._data_dir / "registry.json"

    def _read_registry_unlocked(self) -> dict[str, Any]:
        rp = self.registry_path
        if not rp.exists():
            return {"latest_deck_key": None, "revision": 0, "decks": {}}
        try:
            data = json.loads(rp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("latest_deck_key", None)
                data.setdefault("revision", 0)
                data.setdefault("decks", {})
                return data
        except Exception:
            pass
        return {"latest_deck_key": None, "revision": 0, "decks": {}}

    def _write_registry_unlocked(self, reg: dict[str, Any]) -> None:
        _atomic_write_text(self.registry_path, json.dumps(reg, ensure_ascii=False, indent=2))

    def _notify_waiters_unlocked(self) -> None:
        for loop, ev in list(self._waiters):
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    def get_revision(self) -> int:
        with self._lock:
            reg = self._read_registry_unlocked()
            return int(reg.get("revision") or 0)

    def bump_revision(self) -> int:
        with self._lock:
            reg = self._read_registry_unlocked()
            rev = int(reg.get("revision") or 0) + 1
            reg["revision"] = rev
            self._write_registry_unlocked(reg)
            self._notify_waiters_unlocked()
            return rev

    def add_waiter(self, waiter: tuple[asyncio.AbstractEventLoop, asyncio.Event]) -> None:
        with self._lock:
            self._waiters.add(waiter)

    def remove_waiter(self, waiter: tuple[asyncio.AbstractEventLoop, asyncio.Event]) -> None:
        with self._lock:
            self._waiters.discard(waiter)

    def mark_pane_active(self) -> None:
        with self._lock:
            self._last_pane_seen = time.monotonic()

    def is_pane_connected(self, ttl_sec: float = 30.0) -> bool:
        with self._lock:
            if self._waiters:
                return True
            if self._last_pane_seen > 0.0 and (time.monotonic() - self._last_pane_seen) <= ttl_sec:
                return True
            return False

    def register_deck(
        self,
        deck_key: str,
        entry: dict[str, Any],
        payload: dict[str, Any],
        shapes_map: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        with self._lock:
            reg = self._read_registry_unlocked()
            rev = int(reg.get("revision") or 0) + 1
            reg["revision"] = rev
            payload["revision"] = rev
            payload_path = self._data_dir / f"payload_{deck_key}.json"
            _atomic_write_text(payload_path, json.dumps(payload, ensure_ascii=False))
            entry = dict(entry)
            entry["last_payload_path"] = str(payload_path)
            if shapes_map is not None:
                shapes_path = self._data_dir / f"shapes_{deck_key}.json"
                _atomic_write_text(shapes_path, json.dumps(shapes_map, ensure_ascii=False))
                entry["last_shapes_path"] = str(shapes_path)
                self._shapes_cache[deck_key] = shapes_map
                self._shapes_cache.move_to_end(deck_key)
                while len(self._shapes_cache) > _SHAPES_CACHE_MAX:
                    self._shapes_cache.popitem(last=False)
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            reg["decks"][deck_key] = entry
            reg["latest_deck_key"] = deck_key
            self._write_registry_unlocked(reg)
            self._notify_waiters_unlocked()

    def get_slide_shapes(self, deck_key: str, slide_id: str) -> list[dict[str, Any]]:
        key, entry = self.get_deck_entry(deck_key)
        if not key or not entry:
            raise ValueError(f"Unknown deck_key: {deck_key}")
        with self._lock:
            cached = self._shapes_cache.get(deck_key)
            if cached is not None:
                self._shapes_cache.move_to_end(deck_key)
                return list(cached.get(slide_id, []))

        shapes_path_raw = entry.get("last_shapes_path")
        if shapes_path_raw:
            sp = Path(str(shapes_path_raw))
            if sp.exists():
                try:
                    loaded = json.loads(sp.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        with self._lock:
                            self._shapes_cache[deck_key] = loaded
                            self._shapes_cache.move_to_end(deck_key)
                            while len(self._shapes_cache) > _SHAPES_CACHE_MAX:
                                self._shapes_cache.popitem(last=False)
                        return list(loaded.get(slide_id, []))
                except Exception:
                    pass
        return []

    def get_deck_entry(self, deck_key: str | None = None) -> tuple[str | None, dict[str, Any] | None]:
        with self._lock:
            reg = self._read_registry_unlocked()
            key = deck_key or reg.get("latest_deck_key")
            if not key:
                return None, None
            entry = reg.get("decks", {}).get(key)
            return key, dict(entry) if entry else None

    def list_recent_decks(self, limit: int = 15) -> list[dict[str, str]]:
        with self._lock:
            reg = self._read_registry_unlocked()
            entries = list(reg.get("decks", {}).values())
        by_norm_path: dict[str, dict[str, str]] = {}
        for entry in entries:
            dp_raw = str(entry.get("deck_path") or "").strip()
            if not dp_raw:
                continue
            p = Path(dp_raw)
            if not p.exists() or not p.is_file():
                continue
            resolved = p.resolve()
            norm_key = os.path.normcase(str(resolved))
            updated = str(entry.get("updated_at") or "")
            prev = by_norm_path.get(norm_key)
            if prev is None or updated >= prev["updatedAt"]:
                by_norm_path[norm_key] = {
                    "deckName": resolved.name,
                    "deckPath": str(resolved),
                    "updatedAt": updated,
                }
        ranked = sorted(by_norm_path.values(), key=lambda x: x["updatedAt"], reverse=True)
        return ranked[:limit]

    def get_cached_webp(
        self,
        png_path: Path,
        quality_tier: Literal["lossless", "medium", "thumb"],
    ) -> tuple[str, dict[str, int]]:
        st = png_path.stat()
        cache_key = (str(png_path.resolve()), st.st_mtime_ns, st.st_size, quality_tier)
        with self._lock:
            cached = self._image_cache.get(cache_key)
            if cached is not None:
                self._image_cache.move_to_end(cache_key)
                return cached

        if quality_tier == "lossless":
            uri, meta = encode_png_to_webp_data_uri(png_path, lossless=True)
        elif quality_tier == "medium":
            uri, meta = encode_png_to_webp_data_uri(
                png_path,
                lossless=False,
                max_width=1024,
                max_height=576,
                quality=84,
            )
        else:
            uri, meta = encode_png_to_webp_data_uri(
                png_path,
                lossless=False,
                max_width=640,
                max_height=360,
                quality=76,
            )

        with self._lock:
            self._image_cache[cache_key] = (uri, meta)
            self._image_cache.move_to_end(cache_key)
            while len(self._image_cache) > _IMAGE_CACHE_MAX:
                self._image_cache.popitem(last=False)
        return uri, meta

    @staticmethod
    def get_warm_renderer(backend: BackendChoice = "auto") -> Renderer:
        return get_renderer(backend, keep_alive=True)


_RUNTIME = _ServerRuntime()

mcp = FastMCP("harness-slide")


def _clean_pptx_path(pptx_path: str | None) -> str | None:
    if not pptx_path:
        return None
    cleaned = pptx_path.strip().strip('"').strip("'").strip()
    return cleaned or None


def _detect_host_open_hint(ctx: Context | None) -> tuple[str | None, str | None]:
    """Identify supported hosts (Antigravity / Codex only) from MCP clientInfo."""
    if ctx is None:
        return None, None
    try:
        session = getattr(ctx, "session", None)
        params = getattr(session, "client_params", None)
        client_info = getattr(params, "clientInfo", None)
        raw_name = str(getattr(client_info, "name", "") or "").lower()
    except Exception:
        return None, None

    if "antigravity" in raw_name:
        return "antigravity", "Open Slide Review from the Antigravity side pane (Plugins -> Slide Review)."
    if "codex" in raw_name:
        return "codex", "Open Slide Review from the Codex right panel (+ New tab -> More tools -> Slide Review)."
    return None, None


def _derive_deck_key(pptx_path: Path, state_dir: Path, before_path: Path | None = None) -> str:
    raw = f"{pptx_path.resolve()}|{state_dir.resolve()}|{before_path.resolve() if before_path else ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _load_pngs_from_dir(renders_dir: Path | None, count: int) -> dict[int, Path]:
    if renders_dir is None or not renders_dir.exists():
        return {}
    out: dict[int, Path] = {}
    for idx in range(1, max(count, 0) + 1):
        p = renders_dir / slide_png_filename(idx)
        if p.exists():
            out[idx] = p
    return out


def _empty_workbench_result() -> CallToolResult:
    payload = {
        "schemaVersion": "2.0",
        "revision": _RUNTIME.get_revision(),
        "mode": "empty",
        "deckKey": "",
        "stateDir": "",
        "deckName": "No deck loaded",
        "deckPath": "",
        "aspectRatio": 1.7778,
        "hasPrevBaseline": False,
        "publishCount": 0,
        "summary": {
            "unchanged": 0,
            "modified": 0,
            "added": 0,
            "removed": 0,
            "moved": 0,
            "changed_total": 0,
        },
        "lintIssues": [],
        "annotations": [],
        "externalEdits": None,
        "missingFonts": [],
        "slides": [],
    }
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=(
                    "Slide Review pane opened with no active deck. "
                    "Pass `pptx_path` to `publish_slides` (or select a deck in the side pane) to load a presentation."
                ),
            )
        ],
        structuredContent=payload,
    )


def _format_workbench_summary(payload: dict[str, Any]) -> str:
    s = payload.get("summary", {})
    anns = payload.get("annotations", [])
    open_anns = sum(1 for a in anns if a.get("status") == "open")
    addressed_anns = sum(1 for a in anns if a.get("status") == "addressed")
    lints = payload.get("lintIssues", [])
    deck_name = payload.get("deckName", "deck.pptx")
    mode = payload.get("mode", "preview")
    slides = payload.get("slides", [])
    bits = [
        f"Opened Slide Review ({mode}) for `{deck_name}` ({len(slides)} slot(s)).",
        (
            f"Summary: {s.get('modified', 0)} modified, {s.get('added', 0)} added, "
            f"{s.get('removed', 0)} removed, {s.get('moved', 0)} moved, {s.get('unchanged', 0)} unchanged."
        ),
        f"Lint issues: {len(lints)}. Annotations: {open_anns} open, {addressed_anns} addressed (pending user accept).",
    ]
    ext = payload.get("externalEdits")
    if ext and ext.get("detected"):
        bits.append(f"WARNING: External disk edit detected ({ext.get('reason')}).")
    missing_fonts = payload.get("missingFonts") or []
    if missing_fonts:
        shown = ", ".join(str(f) for f in missing_fonts[:5])
        suffix = f" (+{len(missing_fonts) - 5} more)" if len(missing_fonts) > 5 else ""
        bits.append(
            f"WARNING: Missing host font(s) [{shown}{suffix}] — risk of line-wrap/layout drift during rendering."
        )
    if slides:
        ledger_bits = [f"{sl.get('id', '?')} \"{str(sl.get('title') or '').strip()[:36]}\"" for sl in slides[:40]]
        bits.append("Slides: " + " | ".join(ledger_bits) + (" ..." if len(slides) > 40 else ""))
    return " ".join(bits)


@mcp.resource(
    APP_URI,
    name="Harness Slide Workbench",
    description="Self-contained MCP App interactive slide review & OOXML snap annotation workbench.",
    mime_type="text/html;profile=mcp-app",
    meta={
        "ui": {"prefersBorder": False, "preferredDisplayMode": "fullscreen"},
        "openai/ui": {
            "availableDisplayModes": ["inline", "fullscreen"],
            "preferredDisplayMode": "fullscreen",
        },
    },
)
def workbench_html() -> str:
    override = os.environ.get("HARNESS_SLIDE_APP_HTML")
    if override:
        override_path = Path(override)
        if override_path.exists():
            return override_path.read_text(encoding="utf-8")
    tpl_path = _TEMPLATES_DIR / "mcp_workbench.html"
    if not tpl_path.exists():
        raise FileNotFoundError(
            f"MCP App template missing: {tpl_path}. Build ui/ with 'npm run build' first."
        )
    return tpl_path.read_text(encoding="utf-8")


def _open_workbench_sync(
    pptx_path: str | None = None,
    before_pptx_path: str | None = None,
    publish: bool = False,
    slides: Sequence[int] | None = None,
    state_dir: str | None = None,
    script_path: str | None = None,
    compare: CompareMode = "both",
    ignore_footer: bool = False,
    enable_lint: bool = True,
    backend: BackendChoice = "auto",
) -> CallToolResult:
    cleaned_path = _clean_pptx_path(pptx_path)

    # Handle entrypoint {} launch: restore latest existing deck from registry if available
    if not cleaned_path:
        key, entry = _RUNTIME.get_deck_entry(None)
        if not key or not entry:
            return _empty_workbench_result()
        p_path = Path(entry.get("last_payload_path", ""))
        deck_on_disk = Path(entry.get("deck_path", ""))
        if p_path.exists() and deck_on_disk.exists():
            payload = json.loads(p_path.read_text(encoding="utf-8"))
            sdir = Path(entry["state_dir"])
            payload["annotations"] = [a.to_dict() for a in load_annotations(sdir)]
            manifest_file = sdir / "manifest.json"
            if manifest_file.exists():
                payload["externalEdits"] = detect_external_edits(deck_on_disk, state_dir=sdir).to_dict()
                if "missingFonts" not in payload:
                    try:
                        m_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                        payload["missingFonts"] = list(m_data.get("missing_fonts") or [])
                    except Exception:
                        payload["missingFonts"] = []
            payload.setdefault("missingFonts", [])
            payload["revision"] = _RUNTIME.get_revision()
            return CallToolResult(
                content=[TextContent(type="text", text=_format_workbench_summary(payload))],
                structuredContent=payload,
            )
        return _empty_workbench_result()

    if publish and not before_pptx_path:
        return _publish_review_sync(
            pptx_path=cleaned_path,
            state_dir=state_dir,
            slides=slides,
            compare=compare,
            ignore_footer=ignore_footer,
            enable_lint=enable_lint,
            script_path=script_path,
            backend=backend,
        )

    src = validate_pptx_file(cleaned_path)

    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    sdir.mkdir(parents=True, exist_ok=True)
    ignore_regions = [FOOTER_IGNORE_REGION] if ignore_footer else []
    renderer = _RUNTIME.get_warm_renderer(backend)

    # Mode 1: Explicit 2-version comparison
    if before_pptx_path:
        before_cleaned = _clean_pptx_path(before_pptx_path) or before_pptx_path
        before_src = validate_pptx_file(before_cleaned)
        before_deck = extract_deck_snapshot(before_src)
        after_deck = extract_deck_snapshot(src, script_path=script_path)
        try:
            missing_fonts = list(audit_deck_fonts(src).missing_fonts)
        except Exception:
            missing_fonts = []
        alignments = align_decks(before_deck, after_deck)

        b_dir = sdir / "diff_before_renders"
        a_dir = sdir / "diff_after_renders"
        b_res, a_res = renderer.render_batch([(before_src, b_dir, None), (src, a_dir, None)])
        for a in alignments:
            if a.before_index is not None and a.after_index is not None:
                bp = b_res.exported_paths.get(a.before_index)
                ap = a_res.exported_paths.get(a.after_index)
                if bp and ap and bp.exists() and ap.exists():
                    px = compute_pixel_diff(bp, ap, ignore_regions=ignore_regions)
                    a.pixel_diff = px
                    if px.is_visually_changed and a.status == "unchanged":
                        a.status = "modified"
            diff_bboxes = a.pixel_diff.bboxes if a.pixel_diff else ()
            sc, cats = classify_shape_changes(a.before_slide, a.after_slide, diff_bboxes=diff_bboxes)
            a.shape_changes = sc
            a.change_categories = cats

        lint_issues = []
        if enable_lint:
            lint_issues = filter_new_lint_issues(
                lint_deck(before_src, deck=before_deck),
                lint_deck(src, deck=after_deck),
                alignments=alignments,
            )

        report = DiffReport(
            before_path=str(before_src),
            after_path=str(src),
            before_count=before_deck.slide_count,
            after_count=after_deck.slide_count,
            backend_used=a_res.backend,
            ignored_regions=ignore_regions,
            alignments=alignments,
            lint_issues=lint_issues,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )
        deck_key = _derive_deck_key(src, sdir, before_src)
        annotations = load_annotations(sdir)
        payload = build_mcp_workbench_payload(
            deck_key=deck_key,
            state_dir=sdir,
            deck_path=src,
            mode="diff",
            report=report,
            before_pngs=b_res.exported_paths,
            after_pngs=a_res.exported_paths,
            annotations=annotations,
            missing_fonts=missing_fonts,
        )
        _RUNTIME.register_deck(
            deck_key,
            {
                "state_dir": str(sdir),
                "deck_path": str(src),
                "mode": "diff",
                "before_renders_dir": str(b_dir),
                "after_renders_dir": str(a_dir),
                "prev_renders_dir": None,
            },
            payload,
            shapes_map=build_slide_shapes_map(mode="diff", report=report),
        )
        return CallToolResult(
            content=[TextContent(type="text", text=_format_workbench_summary(payload))],
            structuredContent=payload,
        )

    # Mode 2: Frozen baseline exists -> non-publishing sync view
    manifest_path = sdir / "manifest.json"
    if manifest_path.exists():
        ext_report = detect_external_edits(src, state_dir=sdir)
        res = sync_deck(
            pptx_path=src,
            state_dir=sdir,
            ignore_regions=ignore_regions,
            compare=compare,
            publish=False,
            enable_lint=enable_lint,
            script_path=script_path,
            backend=backend,
            renderer=renderer,
        )
        deck_key = _derive_deck_key(src, sdir)
        before_pngs = _load_pngs_from_dir(res.ref_renders_dir, res.report.before_count)
        after_pngs = _load_pngs_from_dir(res.after_renders_dir, res.report.after_count)
        annotations = load_annotations(sdir)
        payload = build_mcp_workbench_payload(
            deck_key=deck_key,
            state_dir=sdir,
            deck_path=src,
            mode="diff",
            report=res.report,
            before_pngs=before_pngs,
            after_pngs=after_pngs,
            prev_overlay=res.prev_overlay,
            annotations=annotations,
            external_edits=ext_report,
            missing_fonts=res.missing_fonts,
            publish_count=res.publish_count,
        )
        _RUNTIME.register_deck(
            deck_key,
            {
                "state_dir": str(sdir),
                "deck_path": str(src),
                "mode": "diff",
                "before_renders_dir": str(res.ref_renders_dir) if res.ref_renders_dir else None,
                "after_renders_dir": str(res.after_renders_dir) if res.after_renders_dir else None,
                "prev_renders_dir": str(res.prev_renders_dir) if res.prev_renders_dir else None,
            },
            payload,
            shapes_map=build_slide_shapes_map(mode="diff", report=res.report),
        )
        return CallToolResult(
            content=[TextContent(type="text", text=_format_workbench_summary(payload))],
            structuredContent=payload,
        )

    # Mode 3: Single-deck initial preview -> auto-freeze untouched Round-0 baseline in a single render pass
    freeze_res = freeze_deck(
        src,
        state_dir=sdir,
        backend=backend,
        script_path=script_path,
        renderer=renderer,
    )
    snap_path = sdir / "baseline" / "snapshot.json"
    deck = DeckSnapshot.from_dict(json.loads(snap_path.read_text(encoding="utf-8")))
    b_dir = sdir / "baseline" / "renders"
    exported_paths = _load_pngs_from_dir(b_dir, freeze_res.slide_count)
    lint_issues = lint_deck(src, deck=deck) if enable_lint else []
    deck_key = _derive_deck_key(src, sdir)
    annotations = load_annotations(sdir)
    payload = build_mcp_workbench_payload(
        deck_key=deck_key,
        state_dir=sdir,
        deck_path=src,
        mode="preview",
        deck=deck,
        before_pngs=exported_paths,
        after_pngs=exported_paths,
        lint_issues=lint_issues,
        annotations=annotations,
        missing_fonts=freeze_res.missing_fonts,
    )
    _RUNTIME.register_deck(
        deck_key,
        {
            "state_dir": str(sdir),
            "deck_path": str(src),
            "mode": "preview",
            "before_renders_dir": str(b_dir),
            "after_renders_dir": str(b_dir),
            "prev_renders_dir": None,
        },
        payload,
        shapes_map=build_slide_shapes_map(mode="preview", deck=deck),
    )
    return CallToolResult(
        content=[TextContent(type="text", text=_format_workbench_summary(payload))],
        structuredContent=payload,
    )


@mcp.tool(
    name="open_workbench",
    title="Slide Review",
    description=(
        "Side-pane UI entrypoint (visibility=['app']) for Slide Review: "
        "opening with empty args `{}` restores the latest published deck or opens the deck picker. "
        "Agents should call `publish_slides` instead so updates never render inline in chat."
    ),
    meta=PANE_META,
)
async def open_workbench(
    pptx_path: str | None = None,
    before_pptx_path: str | None = None,
    publish: bool = False,
    slides: list[int] | None = None,
    state_dir: str | None = None,
    script_path: str | None = None,
    compare: CompareMode = "both",
    ignore_footer: bool = False,
    enable_lint: bool = True,
    backend: BackendChoice = "auto",
) -> CallToolResult:
    _RUNTIME.mark_pane_active()
    return await anyio.to_thread.run_sync(
        functools.partial(
            _open_workbench_sync,
            pptx_path=pptx_path,
            before_pptx_path=before_pptx_path,
            publish=publish,
            slides=slides,
            state_dir=state_dir,
            script_path=script_path,
            compare=compare,
            ignore_footer=ignore_footer,
            enable_lint=enable_lint,
            backend=backend,
        )
    )


@mcp.tool(
    name="publish_slides",
    title="Publish Slides to Review",
    description=(
        "Model-only tool (zero chat-inline UI): freeze the Round-0 baseline (publish=False), "
        "run 2-version comparison (before_pptx_path), or publish converged updates (publish=True) "
        "and notify any open Slide Review side pane immediately via instant sync."
    ),
    meta=MODEL_ONLY_META,
)
async def publish_slides(
    pptx_path: str,
    before_pptx_path: str | None = None,
    publish: bool = False,
    slides: list[int] | None = None,
    state_dir: str | None = None,
    script_path: str | None = None,
    compare: CompareMode = "both",
    ignore_footer: bool = False,
    enable_lint: bool = True,
    backend: BackendChoice = "auto",
    ctx: Context | None = None,
) -> CallToolResult:
    res = await anyio.to_thread.run_sync(
        functools.partial(
            _open_workbench_sync,
            pptx_path=pptx_path,
            before_pptx_path=before_pptx_path,
            publish=publish,
            slides=slides,
            state_dir=state_dir,
            script_path=script_path,
            compare=compare,
            ignore_footer=ignore_footer,
            enable_lint=enable_lint,
            backend=backend,
        )
    )
    pane_connected = _RUNTIME.is_pane_connected()
    if isinstance(res.structuredContent, dict):
        res.structuredContent["paneConnected"] = pane_connected
    if not pane_connected:
        _, open_hint = _detect_host_open_hint(ctx)
        if open_hint:
            if isinstance(res.structuredContent, dict):
                res.structuredContent["openHint"] = open_hint
            if res.content and isinstance(res.content[0], TextContent):
                res.content[0].text = f"{res.content[0].text} Side pane not open yet — {open_hint}"
    return res


@mcp.tool(
    name="wait_for_deck_update",
    title="Wait For Deck Update",
    description="App-only instant long-polling tool: wakes immediately when publish_slides updates the deck revision.",
    meta=APP_ONLY_META,
)
async def wait_for_deck_update(
    since_revision: int = 0,
    timeout_sec: float = 20.0,
) -> CallToolResult:
    _RUNTIME.mark_pane_active()
    timeout = max(0.05, min(float(timeout_sec), 25.0))
    cur_rev = _RUNTIME.get_revision()
    if cur_rev > since_revision:
        latest = await anyio.to_thread.run_sync(_open_workbench_sync)
        payload = dict(latest.structuredContent or {})
        payload.setdefault("revision", cur_rev)
        return CallToolResult(
            content=[TextContent(type="text", text=f"Updated to revision {cur_rev}.")],
            structuredContent={"changed": True, "revision": cur_rev, "payload": payload},
        )

    loop = asyncio.get_running_loop()
    ev = asyncio.Event()
    waiter = (loop, ev)
    _RUNTIME.add_waiter(waiter)
    deadline = time.monotonic() + timeout
    try:
        while True:
            ev.clear()
            cur_rev = _RUNTIME.get_revision()
            if cur_rev > since_revision:
                break
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            try:
                await asyncio.wait_for(ev.wait(), timeout=min(0.25, rem))
            except (asyncio.TimeoutError, TimeoutError):
                pass
    finally:
        _RUNTIME.remove_waiter(waiter)

    cur_rev = _RUNTIME.get_revision()
    if cur_rev > since_revision:
        latest = await anyio.to_thread.run_sync(_open_workbench_sync)
        payload = dict(latest.structuredContent or {})
        payload.setdefault("revision", cur_rev)
        return CallToolResult(
            content=[TextContent(type="text", text=f"Updated to revision {cur_rev}.")],
            structuredContent={"changed": True, "revision": cur_rev, "payload": payload},
        )
    return CallToolResult(
        content=[TextContent(type="text", text=f"No change (revision {cur_rev}).")],
        structuredContent={"changed": False, "revision": cur_rev},
    )


def _publish_review_sync(
    pptx_path: str | None = None,
    state_dir: str | None = None,
    slides: Sequence[int] | None = None,
    compare: CompareMode = "both",
    ignore_footer: bool = False,
    enable_lint: bool = True,
    script_path: str | None = None,
    backend: BackendChoice = "auto",
) -> CallToolResult:
    cleaned = _clean_pptx_path(pptx_path)
    if not cleaned:
        return _open_workbench_sync()

    src = validate_pptx_file(cleaned)

    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    renderer = _RUNTIME.get_warm_renderer(backend)
    ignore_regions = [FOOTER_IGNORE_REGION] if ignore_footer else []

    if not (sdir / "manifest.json").exists():
        freeze_deck(src, state_dir=sdir, backend=backend, script_path=script_path, renderer=renderer)

    res = sync_deck(
        pptx_path=src,
        state_dir=sdir,
        slides=slides,
        ignore_regions=ignore_regions,
        compare=compare,
        publish=True,
        enable_lint=enable_lint,
        script_path=script_path,
        backend=backend,
        renderer=renderer,
    )
    deck_key = _derive_deck_key(src, sdir)
    before_pngs = _load_pngs_from_dir(res.ref_renders_dir, res.report.before_count)
    after_pngs = _load_pngs_from_dir(res.after_renders_dir, res.report.after_count)
    annotations = load_annotations(sdir)
    payload = build_mcp_workbench_payload(
        deck_key=deck_key,
        state_dir=sdir,
        deck_path=src,
        mode="diff",
        report=res.report,
        before_pngs=before_pngs,
        after_pngs=after_pngs,
        prev_overlay=res.prev_overlay,
        annotations=annotations,
        missing_fonts=res.missing_fonts,
        publish_count=res.publish_count,
    )
    _RUNTIME.register_deck(
        deck_key,
        {
            "state_dir": str(sdir),
            "deck_path": str(src),
            "mode": "diff",
            "before_renders_dir": str(res.ref_renders_dir) if res.ref_renders_dir else None,
            "after_renders_dir": str(res.after_renders_dir) if res.after_renders_dir else None,
            "prev_renders_dir": str(res.prev_renders_dir) if res.prev_renders_dir else None,
        },
        payload,
        shapes_map=build_slide_shapes_map(mode="diff", report=res.report),
    )
    return CallToolResult(
        content=[TextContent(type="text", text=_format_workbench_summary(payload))],
        structuredContent=payload,
    )


# NOTE: publish_review is intentionally NOT registered as an @mcp.tool so Slide Review has strictly ONE aux_pane entrypoint.
async def publish_review(
    pptx_path: str | None = None,
    state_dir: str | None = None,
    slides: Sequence[int] | None = None,
    compare: CompareMode = "both",
    ignore_footer: bool = False,
    enable_lint: bool = True,
    script_path: str | None = None,
    backend: BackendChoice = "auto",
) -> CallToolResult:
    return await publish_slides(
        pptx_path=pptx_path or "",
        publish=True,
        slides=list(slides) if slides is not None else None,
        state_dir=state_dir,
        compare=compare,
        ignore_footer=ignore_footer,
        enable_lint=enable_lint,
        script_path=script_path,
        backend=backend,
    )


def _verify_slides_sync(
    pptx_path: str,
    state_dir: str | None = None,
    slides: Sequence[int] | None = None,
    expect_only: Sequence[int] | None = None,
    verify_all: bool = False,
    ignore_footer: bool = False,
    enable_lint: bool = True,
    script_path: str | None = None,
    backend: BackendChoice = "auto",
) -> CallToolResult:
    cleaned = _clean_pptx_path(pptx_path) or pptx_path
    src = validate_pptx_file(cleaned)

    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    renderer = _RUNTIME.get_warm_renderer(backend)
    if not (sdir / "manifest.json").exists():
        freeze_deck(src, state_dir=sdir, backend=backend, script_path=script_path, renderer=renderer)

    ignore_regions = [FOOTER_IGNORE_REGION] if ignore_footer else []
    res = sync_deck(
        pptx_path=src,
        state_dir=sdir,
        slides=None if verify_all else slides,
        expect_only=expect_only if expect_only is not None else (),
        verify_all=verify_all,
        ignore_regions=ignore_regions,
        compare="baseline",
        publish=False,
        enable_lint=enable_lint,
        script_path=script_path,
        backend=backend,
        renderer=renderer,
    )
    rep = res.report
    error_lints = [i for i in rep.lint_issues if i.severity == "error"]
    converged = len(rep.unexpected_drift_slides) == 0 and len(error_lints) == 0

    changed_slides = []
    for a in rep.alignments:
        if a.is_changed:
            changed_slides.append(
                {
                    "status": a.status,
                    "moved": a.moved,
                    "before_index": a.before_index,
                    "after_index": a.after_index,
                    "title": a.title,
                    "diff_ratio_pct": round(a.pixel_diff.diff_ratio_pct, 4) if a.pixel_diff else None,
                    "diff_bboxes": [b.to_dict() for b in a.pixel_diff.bboxes] if a.pixel_diff else [],
                    "change_categories": list(a.change_categories),
                    "shape_changes": [sc.to_dict() for sc in a.shape_changes],
                    "text_diffs": [td.to_dict() for td in a.text_diffs],
                }
            )

    payload = {
        "converged": converged,
        "pptx_path": str(src),
        "state_dir": str(sdir),
        "backend_used": rep.backend_used,
        "rendered_slides": res.rendered_slides,
        "summary": rep.summary,
        "unexpected_drift_slides": list(rep.unexpected_drift_slides),
        "lint_issues": [i.to_dict() for i in rep.lint_issues],
        "changed_slides": changed_slides,
    }
    text = (
        f"Silent verification for `{src.name}`: converged={converged}, "
        f"changed={rep.summary.get('changed_total', 0)}, "
        f"unexpected_drift={rep.unexpected_drift_slides}, "
        f"lint_issues={len(rep.lint_issues)} ({len(error_lints)} error)."
    )
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent=payload,
    )


@mcp.tool(
    name="verify_slides",
    title="Verify Slides Silently",
    description=(
        "Model-only silent verification against frozen baseline (pixel diff, unexpected_drift_slides, "
        "reading-order text diffs, and advisory geometric layout lint for agent self-check) without refreshing or opening the side pane."
    ),
    meta=MODEL_ONLY_META,
)
async def verify_slides(
    pptx_path: str,
    state_dir: str | None = None,
    slides: list[int] | None = None,
    expect_only: list[int] | None = None,
    verify_all: bool = False,
    ignore_footer: bool = False,
    enable_lint: bool = True,
    script_path: str | None = None,
    backend: BackendChoice = "auto",
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _verify_slides_sync,
            pptx_path=pptx_path,
            state_dir=state_dir,
            slides=slides,
            expect_only=expect_only,
            verify_all=verify_all,
            ignore_footer=ignore_footer,
            enable_lint=enable_lint,
            script_path=script_path,
            backend=backend,
        )
    )


def _check_pre_edit_status_sync(
    pptx_path: str,
    state_dir: str | None = None,
    expected_slide_count: int | None = None,
) -> CallToolResult:
    src = validate_pptx_file(_clean_pptx_path(pptx_path) or pptx_path)
    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    ext = detect_external_edits(src, state_dir=sdir, expected_slide_count=expected_slide_count)
    open_anns = get_open_annotations(sdir)
    addressed_anns = get_addressed_annotations(sdir)
    result = {
        "pptx_path": str(src),
        "state_dir": str(sdir),
        "external_edits": ext.to_dict(),
        "open_annotations_count": len(open_anns),
        "open_annotations": [a.to_dict() for a in open_anns],
        "addressed_annotations_count": len(addressed_anns),
        "addressed_annotations": [a.to_dict() for a in addressed_anns],
    }
    summary = (
        f"Pre-edit check: external_edits={ext.detected} ({ext.reason}), "
        f"open_annotations={len(open_anns)}, addressed_pending_verify={len(addressed_anns)}."
    )
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structuredContent=result,
    )


@mcp.tool(
    name="check_pre_edit_status",
    title="Check Pre-Edit Status",
    description=(
        "Silently inspect <state_dir>/annotations.json for open review annotations and check whether "
        "the .pptx on disk was modified externally since the last snapshot, without touching the UI."
    ),
    meta=MODEL_ONLY_META,
)
async def check_pre_edit_status(
    pptx_path: str,
    state_dir: str | None = None,
    expected_slide_count: int | None = None,
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _check_pre_edit_status_sync,
            pptx_path=pptx_path,
            state_dir=state_dir,
            expected_slide_count=expected_slide_count,
        )
    )


def _resolve_review_annotations_sync(
    pptx_path: str | None = None,
    state_dir: str | None = None,
    annotation_ids: list[str] | None = None,
    status: Literal["addressed", "open"] = "addressed",
) -> CallToolResult:
    if status not in ("addressed", "open"):
        raise ValueError(
            "AI agents cannot mark annotations 'resolved'; set status='addressed' so the human reviewer can accept or reopen."
        )

    if state_dir:
        sdir = Path(state_dir).resolve()
    elif pptx_path:
        sdir = default_state_dir(_clean_pptx_path(pptx_path) or pptx_path)
    else:
        _, entry = _RUNTIME.get_deck_entry(None)
        if not entry:
            raise ValueError("Provide pptx_path or state_dir when no active deck is registered.")
        sdir = Path(entry["state_dir"])

    before_statuses = [(a.id, a.status) for a in load_annotations(sdir)]
    items = state_resolve_annotations(sdir, annotation_ids=annotation_ids, status=status)
    after_statuses = [(a.id, a.status) for a in items]
    if before_statuses != after_statuses:
        _RUNTIME.bump_revision()
    open_cnt = sum(1 for it in items if it.status == "open")
    addressed_cnt = sum(1 for it in items if it.status == "addressed")
    payload = {
        "state_dir": str(sdir),
        "open_count": open_cnt,
        "addressed_count": addressed_cnt,
        "annotations": [it.to_dict() for it in items],
    }
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=(
                    f"Updated annotations to '{status}' "
                    f"(remaining open: {open_cnt}, awaiting human acceptance: {addressed_cnt})."
                ),
            )
        ],
        structuredContent=payload,
    )


@mcp.tool(
    name="resolve_review_annotations",
    title="Mark Review Annotations Addressed",
    description=(
        "Model-only tool: mark specified (or all open) review annotations in annotations.json as "
        "'addressed' (pending human visual acceptance) or reopen to 'open'. Final 'resolved' sign-off belongs to the human in UI."
    ),
    meta=MODEL_ONLY_META,
)
async def resolve_review_annotations(
    pptx_path: str | None = None,
    state_dir: str | None = None,
    annotation_ids: list[str] | None = None,
    status: Literal["addressed", "open"] = "addressed",
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _resolve_review_annotations_sync,
            pptx_path=pptx_path,
            state_dir=state_dir,
            annotation_ids=annotation_ids,
            status=status,
        )
    )


def _get_slide_image_sync(
    deck_key: str,
    slide_index: int,
    version: Literal["before", "after", "prev"] = "after",
    quality_tier: Literal["lossless", "medium", "thumb"] = "lossless",
) -> CallToolResult:
    key, entry = _RUNTIME.get_deck_entry(deck_key)
    if not key or not entry:
        raise ValueError(f"Unknown deck_key: {deck_key}")

    dir_key = {
        "before": "before_renders_dir",
        "after": "after_renders_dir",
        "prev": "prev_renders_dir",
    }[version]
    renders_dir_str = entry.get(dir_key)
    if not renders_dir_str:
        raise FileNotFoundError(f"No '{version}' render directory available for deck_key '{deck_key}'.")

    png_path = Path(renders_dir_str) / slide_png_filename(int(slide_index))
    if not png_path.exists():
        raise FileNotFoundError(f"Rendered slide image not found: {png_path}")

    data_uri, meta = _RUNTIME.get_cached_webp(png_path, quality_tier=quality_tier)
    payload = {
        "deckKey": deck_key,
        "slideIndex": int(slide_index),
        "version": version,
        "qualityTier": quality_tier,
        "width": meta["width"],
        "height": meta["height"],
        "bytes": meta["bytes"],
        "dataUri": data_uri,
    }
    return CallToolResult(
        content=[TextContent(type="text", text=f"Rendered {version} P{int(slide_index):02d} ({quality_tier}).")],
        structuredContent=payload,
    )


@mcp.tool(
    name="get_slide_image",
    title="Get Slide Image",
    description="App-only tool: fetch a single slide Lossless WebP (detail), Medium WebP (1-col grid), or compact WebP (thumb) on demand.",
    meta=APP_ONLY_META,
)
async def get_slide_image(
    deck_key: str,
    slide_index: int,
    version: Literal["before", "after", "prev"] = "after",
    quality_tier: Literal["lossless", "medium", "thumb"] = "lossless",
) -> CallToolResult:
    _RUNTIME.mark_pane_active()
    return await anyio.to_thread.run_sync(
        functools.partial(
            _get_slide_image_sync,
            deck_key=deck_key,
            slide_index=slide_index,
            version=version,
            quality_tier=quality_tier,
        )
    )


def _get_slide_shapes_sync(
    deck_key: str,
    slide_id: str,
) -> CallToolResult:
    shapes = _RUNTIME.get_slide_shapes(deck_key, slide_id)
    payload = {
        "deckKey": deck_key,
        "slideId": slide_id,
        "shapes": shapes,
    }
    return CallToolResult(
        content=[TextContent(type="text", text=f"Loaded {len(shapes)} shape(s) for {slide_id}.")],
        structuredContent=payload,
    )


@mcp.tool(
    name="get_slide_shapes",
    title="Get Slide Shapes",
    description="App-only tool: fetch compact OOXML shape hit-test geometry for a single slide on demand.",
    meta=APP_ONLY_META,
)
async def get_slide_shapes(
    deck_key: str,
    slide_id: str,
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _get_slide_shapes_sync,
            deck_key=deck_key,
            slide_id=slide_id,
        )
    )


def _save_annotation_sync(
    deck_key: str,
    slide_index: int,
    note: str,
    kind: Literal["point", "box"] = "point",
    x: float = 0.0,
    y: float = 0.0,
    w: float = 0.0,
    h: float = 0.0,
    shape_id: int | None = None,
    shape_name: str = "",
    text_preview: str = "",
    slide_id: int | None = None,
    annotation_id: str | None = None,
    status: AnnotationStatus = "open",
) -> CallToolResult:
    key, entry = _RUNTIME.get_deck_entry(deck_key)
    if not key or not entry:
        raise ValueError(f"Unknown deck_key: {deck_key}")
    sdir = Path(entry["state_dir"])
    saved = state_save_annotation(
        sdir,
        AnnotationItem(
            id=annotation_id or "",
            slide_index=int(slide_index),
            slide_id=int(slide_id) if slide_id is not None else None,
            status=status,
            note=note,
            kind=kind,
            x=float(x),
            y=float(y),
            w=float(w),
            h=float(h),
            shape_id=int(shape_id) if shape_id is not None else None,
            shape_name=shape_name,
            text_preview=text_preview,
        ),
        deck_path=str(entry.get("deck_path", "")),
    )
    all_anns = [a.to_dict() for a in load_annotations(sdir)]
    return CallToolResult(
        content=[TextContent(type="text", text=f"Saved annotation {saved.id} on P{saved.slide_index:02d}.")],
        structuredContent={"annotation": saved.to_dict(), "annotations": all_anns},
    )


@mcp.tool(
    name="save_annotation",
    title="Save Annotation",
    description="App-only tool: atomically create or update a review annotation in <state_dir>/annotations.json.",
    meta=APP_ONLY_META,
)
async def save_annotation(
    deck_key: str,
    slide_index: int,
    note: str,
    kind: Literal["point", "box"] = "point",
    x: float = 0.0,
    y: float = 0.0,
    w: float = 0.0,
    h: float = 0.0,
    shape_id: int | None = None,
    shape_name: str = "",
    text_preview: str = "",
    slide_id: int | None = None,
    annotation_id: str | None = None,
    status: AnnotationStatus = "open",
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _save_annotation_sync,
            deck_key=deck_key,
            slide_index=slide_index,
            note=note,
            kind=kind,
            x=x,
            y=y,
            w=w,
            h=h,
            shape_id=shape_id,
            shape_name=shape_name,
            text_preview=text_preview,
            slide_id=slide_id,
            annotation_id=annotation_id,
            status=status,
        )
    )


def _delete_annotation_sync(
    deck_key: str,
    annotation_id: str,
) -> CallToolResult:
    key, entry = _RUNTIME.get_deck_entry(deck_key)
    if not key or not entry:
        raise ValueError(f"Unknown deck_key: {deck_key}")
    sdir = Path(entry["state_dir"])
    deleted = delete_annotation(sdir, annotation_id)
    all_anns = [a.to_dict() for a in load_annotations(sdir)]
    return CallToolResult(
        content=[TextContent(type="text", text=f"Deleted={deleted} ({annotation_id}).")],
        structuredContent={"deleted": deleted, "annotations": all_anns},
    )


@mcp.tool(
    name="delete_annotation",
    title="Delete Annotation",
    description="App-only tool: delete a review annotation from <state_dir>/annotations.json.",
    meta=APP_ONLY_META,
)
async def delete_annotation_tool(
    deck_key: str,
    annotation_id: str,
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _delete_annotation_sync,
            deck_key=deck_key,
            annotation_id=annotation_id,
        )
    )


def _resolve_annotations_sync(
    deck_key: str,
    annotation_ids: list[str] | None = None,
    status: AnnotationStatus = "resolved",
) -> CallToolResult:
    key, entry = _RUNTIME.get_deck_entry(deck_key)
    if not key or not entry:
        raise ValueError(f"Unknown deck_key: {deck_key}")
    sdir = Path(entry["state_dir"])
    before_statuses = [(a.id, a.status) for a in load_annotations(sdir)]
    items = state_resolve_annotations(sdir, annotation_ids=annotation_ids, status=status)
    after_statuses = [(a.id, a.status) for a in items]
    if before_statuses != after_statuses:
        _RUNTIME.bump_revision()
    return CallToolResult(
        content=[TextContent(type="text", text=f"Updated annotations status to '{status}'.")],
        structuredContent={"annotations": [a.to_dict() for a in items]},
    )


@mcp.tool(
    name="resolve_annotations",
    title="Resolve Annotations",
    description="App-only tool: mark annotations in <state_dir>/annotations.json as resolved or open.",
    meta=APP_ONLY_META,
)
async def resolve_annotations_tool(
    deck_key: str,
    annotation_ids: list[str] | None = None,
    status: AnnotationStatus = "resolved",
) -> CallToolResult:
    return await anyio.to_thread.run_sync(
        functools.partial(
            _resolve_annotations_sync,
            deck_key=deck_key,
            annotation_ids=annotation_ids,
            status=status,
        )
    )


_SCAN_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache"}


def _uri_to_local_path(uri: str) -> Path | None:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    local = url2pathname(parsed.path)
    if parsed.netloc and parsed.netloc not in ("", "localhost"):
        local = f"\\\\{parsed.netloc}{local}"
    p = Path(local)
    return p.resolve() if p.exists() else None


def _scan_pptx_dirs_sync(roots: Sequence[Path], max_depth: int = 3, limit: int = 40) -> list[dict[str, str]]:
    found: dict[str, tuple[float, dict[str, str]]] = {}
    for root in roots:
        if not root.exists() or not root.is_dir():
            continue
        root_resolved = root.resolve()
        for current, dirnames, filenames in os.walk(root_resolved):
            cur_path = Path(current)
            rel_parts = cur_path.relative_to(root_resolved).parts if cur_path != root_resolved else ()
            if len(rel_parts) >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d
                    for d in dirnames
                    if not d.startswith(".") and d not in _SCAN_SKIP_DIRS
                ]
            for fn in filenames:
                if fn.startswith("~$") or not fn.lower().endswith(".pptx"):
                    continue
                fp = (cur_path / fn).resolve()
                norm_key = os.path.normcase(str(fp))
                if norm_key in found:
                    continue
                try:
                    st = fp.stat()
                except OSError:
                    continue
                found[norm_key] = (
                    st.st_mtime,
                    {
                        "deckName": fp.name,
                        "deckPath": str(fp),
                        "updatedAt": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    },
                )
    ordered = sorted(found.values(), key=lambda pair: pair[0], reverse=True)
    return [item for _, item in ordered[:limit]]


@mcp.tool(
    name="list_available_decks",
    title="List Available Decks",
    description="App-only tool: list recent and workspace .pptx files for the single-file switcher in Slide Review.",
    meta=APP_ONLY_META,
)
async def list_available_decks(
    directory: str | None = None,
    ctx: Context | None = None,
) -> CallToolResult:
    _RUNTIME.mark_pane_active()
    recent = _RUNTIME.list_recent_decks()
    scan_roots: list[Path] = []
    cleaned_dir = _clean_pptx_path(directory)
    if cleaned_dir:
        dp = Path(cleaned_dir)
        if dp.is_dir():
            scan_roots.append(dp.resolve())
    elif ctx is not None:
        try:
            with anyio.fail_after(1.5):
                roots_res = await ctx.session.list_roots()
            for r in getattr(roots_res, "roots", []):
                lp = _uri_to_local_path(str(r.uri))
                if lp and lp.is_dir():
                    scan_roots.append(lp)
        except Exception:
            pass

    if not scan_roots and recent:
        parent = Path(recent[0]["deckPath"]).parent
        if parent.is_dir():
            scan_roots.append(parent)

    workspace_decks = await anyio.to_thread.run_sync(functools.partial(_scan_pptx_dirs_sync, scan_roots))
    payload = {
        "recentDecks": recent,
        "workspaceDecks": workspace_decks,
        "scannedRoots": [str(r) for r in scan_roots],
    }
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=f"Found {len(workspace_decks)} workspace deck(s) and {len(recent)} recent deck(s).",
            )
        ],
        structuredContent=payload,
    )


@mcp.tool(
    name="load_deck",
    title="Load Single Deck",
    description="App-only tool: load a single .pptx file selected by the user inside the Slide Review switcher.",
    meta=APP_ONLY_META,
)
async def load_deck(pptx_path: str) -> CallToolResult:
    _RUNTIME.mark_pane_active()
    return await anyio.to_thread.run_sync(
        functools.partial(_open_workbench_sync, pptx_path=pptx_path, publish=False)
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="harness-slide-mcp", description="harness-slide MCP App server")
    parser.add_argument("--data-dir", dest="data_dir", default=None, help="Persistent plugin data directory")
    args = parser.parse_args(argv)
    if args.data_dir:
        _RUNTIME.set_data_dir(args.data_dir)
    from harness_slide.render.powerpoint_com import shutdown_warm_com_workers

    try:
        mcp.run(transport="stdio")
    finally:
        shutdown_warm_com_workers()


if __name__ == "__main__":
    main()
