"""Incremental freeze/sync state management, external-edit guard, and annotations.json persistence."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Sequence

from harness_slide.align import align_decks
from harness_slide.bundle import write_diff_bundle
from harness_slide.extract import extract_deck_snapshot, validate_pptx_file
from harness_slide.lint import filter_new_lint_issues, lint_deck
from harness_slide.models import (
    AnnotationItem,
    AnnotationStatus,
    DeckSnapshot,
    DiffReport,
    ExternalEditReport,
    ExternalSlideEdit,
    IgnoreRegion,
    SlideAlignment,
)
from harness_slide.pixel_diff import classify_shape_changes, compute_pixel_diff
from harness_slide.render import BackendChoice, get_renderer
from harness_slide.render.base import Renderer, cleanup_stale_slide_pngs, slide_png_filename
from harness_slide.render.fonts import audit_deck_fonts

CompareMode = Literal["baseline", "prev", "both"]


@dataclass
class FreezeResult:
    state_dir: Path
    deck_path: Path
    slide_count: int
    backend: str
    baseline_hash: str
    frozen_at: str
    missing_fonts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": "freeze",
            "state_dir": str(self.state_dir),
            "deck_path": str(self.deck_path),
            "slide_count": self.slide_count,
            "backend": self.backend,
            "baseline_hash": self.baseline_hash,
            "frozen_at": self.frozen_at,
            "missing_fonts": list(self.missing_fonts),
        }


@dataclass
class SyncResult:
    state_dir: Path
    report: DiffReport
    artifacts: dict[str, Path]
    rendered_slides: list[int]
    compare_mode: str
    published: bool
    publish_count: int
    warnings: list[str] = field(default_factory=list)
    missing_fonts: list[str] = field(default_factory=list)
    before_deck: DeckSnapshot | None = None
    after_deck: DeckSnapshot | None = None
    ref_renders_dir: Path | None = None
    after_renders_dir: Path | None = None
    prev_renders_dir: Path | None = None
    prev_overlay: dict[int, dict[str, Any]] | None = None


_STATE_LOCKS_GUARD = threading.Lock()
_STATE_LOCKS: dict[str, threading.RLock] = {}


def _get_state_lock(state_dir: str | Path) -> threading.RLock:
    """Return a process-local reentrant lock keyed by normalized state_dir path."""
    key = os.path.normcase(str(Path(state_dir).resolve()))
    with _STATE_LOCKS_GUARD:
        lock = _STATE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _STATE_LOCKS[key] = lock
        return lock


def _replace_with_retry(src_path: Path, dst_path: Path, max_attempts: int = 6) -> None:
    for attempt in range(max_attempts):
        try:
            os.replace(src_path, dst_path)
            return
        except PermissionError:
            if attempt == max_attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))


def default_state_dir(pptx_path: str | Path) -> Path:
    """Derive a deterministic temp state directory for a deck without polluting the workspace."""
    resolved = Path(pptx_path).resolve()
    digest = hashlib.sha256(str(resolved).lower().encode("utf-8")).hexdigest()[:10]
    safe_stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in resolved.stem)[:32] or "deck"
    base = Path(tempfile.gettempdir()) / "harness-slide" / "state" / f"{safe_stem}_{digest}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        _replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_replace_dir(stage_dir: Path, target_dir: Path) -> None:
    """Atomically swap a fully populated sibling stage_dir into target_dir."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if not target_dir.exists():
        _replace_with_retry(stage_dir, target_dir)
        return

    backup_dir = target_dir.parent / f".{target_dir.name}.old.{uuid.uuid4().hex[:8]}"
    _replace_with_retry(target_dir, backup_dir)
    try:
        _replace_with_retry(stage_dir, target_dir)
    except BaseException:
        if not target_dir.exists() and backup_dir.exists():
            try:
                _replace_with_retry(backup_dir, target_dir)
            except OSError:
                pass
        raise
    shutil.rmtree(backup_dir, ignore_errors=True)


def _remove_dir_atomically(target_dir: Path) -> None:
    """Move target_dir aside atomically and delete it so readers never see a half-removed directory."""
    if not target_dir.exists():
        return
    backup_dir = target_dir.parent / f".{target_dir.name}.old.{uuid.uuid4().hex[:8]}"
    try:
        _replace_with_retry(target_dir, backup_dir)
    except OSError:
        shutil.rmtree(target_dir, ignore_errors=True)
        return
    shutil.rmtree(backup_dir, ignore_errors=True)


def _load_renders_map(renders_dir: Path, total_slides: int) -> dict[int, Path]:
    mapping: dict[int, Path] = {}
    for idx in range(1, total_slides + 1):
        p = renders_dir / slide_png_filename(idx)
        if p.exists():
            mapping[idx] = p
    return mapping


def _copy_png_dir(src_dir: Path, dst_dir: Path, total_slides: int) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(1, total_slides + 1):
        src = src_dir / slide_png_filename(idx)
        if src.exists():
            shutil.copy2(src, dst_dir / src.name)


# ---------------------------------------------------------------------------
# Annotations persistence (annotations.json)
# ---------------------------------------------------------------------------


def annotations_file_path(state_dir: str | Path) -> Path:
    return Path(state_dir).resolve() / "annotations.json"


def _read_annotations_doc(state_dir: str | Path) -> dict[str, Any]:
    p = annotations_file_path(state_dir)
    if not p.exists():
        return {"schema_version": "1.0", "deck_path": "", "annotations": []}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {"schema_version": "1.0", "deck_path": "", "annotations": raw}
        if isinstance(raw, dict):
            raw.setdefault("schema_version", "1.0")
            raw.setdefault("deck_path", "")
            raw.setdefault("annotations", [])
            return raw
    except Exception:
        pass
    return {"schema_version": "1.0", "deck_path": "", "annotations": []}


def _write_annotations_doc(state_dir: str | Path, deck_path: str, items: list[AnnotationItem]) -> None:
    doc = {
        "schema_version": "1.0",
        "deck_path": deck_path,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "annotations": [it.to_dict() for it in items],
    }
    _atomic_write_text(annotations_file_path(state_dir), json.dumps(doc, ensure_ascii=False, indent=2))


def load_annotations(state_dir: str | Path) -> list[AnnotationItem]:
    """Load all persisted review annotations from <state_dir>/annotations.json."""
    sdir = Path(state_dir).resolve()
    with _get_state_lock(sdir):
        doc = _read_annotations_doc(sdir)
        return [AnnotationItem.from_dict(row) for row in doc.get("annotations", [])]


def get_open_annotations(state_dir: str | Path) -> list[AnnotationItem]:
    """Return only unresolved (status == 'open') annotations."""
    return [a for a in load_annotations(state_dir) if a.status == "open"]


def get_addressed_annotations(state_dir: str | Path) -> list[AnnotationItem]:
    """Return annotations addressed by AI and awaiting human verification (status == 'addressed')."""
    return [a for a in load_annotations(state_dir) if a.status == "addressed"]


def save_annotation(
    state_dir: str | Path,
    item: AnnotationItem,
    deck_path: str = "",
) -> AnnotationItem:
    """Create or update an annotation atomically inside <state_dir>/annotations.json."""
    sdir = Path(state_dir).resolve()
    with _get_state_lock(sdir):
        doc = _read_annotations_doc(sdir)
        items = [AnnotationItem.from_dict(row) for row in doc.get("annotations", [])]
        now = datetime.now(timezone.utc).isoformat()

        ann_id = item.id.strip() if item.id else ""
        if not ann_id:
            ann_id = f"ann_{uuid.uuid4().hex[:8]}"

        updated_item: AnnotationItem | None = None
        for idx, existing in enumerate(items):
            if existing.id == ann_id:
                updated_item = AnnotationItem(
                    id=ann_id,
                    slide_index=item.slide_index,
                    slide_id=item.slide_id if item.slide_id is not None else existing.slide_id,
                    status=item.status or existing.status,
                    note=item.note,
                    kind=item.kind,
                    x=item.x,
                    y=item.y,
                    w=item.w,
                    h=item.h,
                    shape_id=item.shape_id,
                    shape_name=item.shape_name,
                    text_preview=item.text_preview,
                    created_at=existing.created_at or now,
                    updated_at=now,
                )
                items[idx] = updated_item
                break

        if updated_item is None:
            updated_item = AnnotationItem(
                id=ann_id,
                slide_index=item.slide_index,
                slide_id=item.slide_id,
                status=item.status or "open",
                note=item.note,
                kind=item.kind,
                x=item.x,
                y=item.y,
                w=item.w,
                h=item.h,
                shape_id=item.shape_id,
                shape_name=item.shape_name,
                text_preview=item.text_preview,
                created_at=item.created_at or now,
                updated_at=now,
            )
            items.append(updated_item)

        _write_annotations_doc(sdir, deck_path or str(doc.get("deck_path", "")), items)
        return updated_item


def delete_annotation(state_dir: str | Path, annotation_id: str) -> bool:
    """Delete an annotation by id from <state_dir>/annotations.json."""
    sdir = Path(state_dir).resolve()
    with _get_state_lock(sdir):
        doc = _read_annotations_doc(sdir)
        items = [AnnotationItem.from_dict(row) for row in doc.get("annotations", [])]
        kept = [it for it in items if it.id != annotation_id]
        if len(kept) == len(items):
            return False
        _write_annotations_doc(sdir, str(doc.get("deck_path", "")), kept)
        return True


def resolve_annotations(
    state_dir: str | Path,
    annotation_ids: Sequence[str] | None = None,
    status: AnnotationStatus = "resolved",
) -> list[AnnotationItem]:
    """Update annotation lifecycle statuses in <state_dir>/annotations.json."""
    if status not in ("open", "addressed", "resolved"):
        raise ValueError(f"Invalid annotation status: {status!r}")

    sdir = Path(state_dir).resolve()
    with _get_state_lock(sdir):
        doc = _read_annotations_doc(sdir)
        items = [AnnotationItem.from_dict(row) for row in doc.get("annotations", [])]
        target_set = set(annotation_ids) if annotation_ids is not None else None
        now = datetime.now(timezone.utc).isoformat()

        changed = False
        for it in items:
            if target_set is None:
                if status == "addressed":
                    should_update = it.status == "open"
                elif status == "resolved":
                    should_update = it.status in ("open", "addressed")
                else:
                    should_update = it.status != "open"
            else:
                should_update = (it.id in target_set) and (it.status != status)

            if should_update:
                it.status = status
                it.updated_at = now
                changed = True

        if changed:
            _write_annotations_doc(sdir, str(doc.get("deck_path", "")), items)
        return items


def _reconcile_annotations_after_alignment(
    state_dir: Path,
    after_deck: DeckSnapshot,
    sync_alignments: Sequence[SlideAlignment],
    deck_path: str = "",
) -> bool:
    """Reconcile stored annotation slide_index (and slide_id) after slide insertions/deletions/reorders."""
    sdir = Path(state_dir).resolve()
    with _get_state_lock(sdir):
        ann_path = annotations_file_path(sdir)
        if not ann_path.exists():
            return False
        doc = _read_annotations_doc(sdir)
        raw_items = doc.get("annotations", [])
        if not raw_items:
            return False
        items = [AnnotationItem.from_dict(row) for row in raw_items]

        by_before_slide_id: dict[int, tuple[int, int | None]] = {}
        by_before_index: dict[int, tuple[int, int | None]] = {}
        for al in sync_alignments:
            if al.after_index is None:
                continue
            if al.before_slide_id is not None:
                by_before_slide_id[al.before_slide_id] = (al.after_index, al.after_slide_id)
            if al.before_index is not None:
                by_before_index[al.before_index] = (al.after_index, al.after_slide_id)

        after_by_slide_id: dict[int, int] = {s.slide_id: s.index for s in after_deck.slides}
        now = datetime.now(timezone.utc).isoformat()
        changed = False

        for ann in items:
            if ann.slide_id is not None:
                if ann.slide_id in by_before_slide_id:
                    new_idx, new_sid = by_before_slide_id[ann.slide_id]
                    if ann.slide_index != new_idx or (new_sid is not None and ann.slide_id != new_sid):
                        ann.slide_index = new_idx
                        if new_sid is not None:
                            ann.slide_id = new_sid
                        ann.updated_at = now
                        changed = True
                elif ann.slide_id in after_by_slide_id:
                    new_idx = after_by_slide_id[ann.slide_id]
                    if ann.slide_index != new_idx:
                        ann.slide_index = new_idx
                        ann.updated_at = now
                        changed = True
            else:
                if ann.slide_index in by_before_index:
                    new_idx, _ = by_before_index[ann.slide_index]
                    if ann.slide_index != new_idx:
                        ann.slide_index = new_idx
                        ann.updated_at = now
                        changed = True

        if changed:
            _write_annotations_doc(sdir, str(doc.get("deck_path", "")) or deck_path, items)
        return changed


# ---------------------------------------------------------------------------
# Baseline freeze, incremental sync & external-edit guard
# ---------------------------------------------------------------------------


def freeze_deck(
    pptx_path: str | Path,
    state_dir: str | Path | None = None,
    backend: BackendChoice = "auto",
    script_path: str | Path | None = None,
    renderer: Renderer | None = None,
) -> FreezeResult:
    """Freeze the current .pptx as baseline snapshot + full rendered PNG cache."""
    src = validate_pptx_file(pptx_path)

    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    sdir.mkdir(parents=True, exist_ok=True)
    current_root = sdir / "current"
    current_root.mkdir(parents=True, exist_ok=True)

    baseline_dir = sdir / "baseline"
    current_renders = current_root / "renders"
    last_synced_dir = sdir / "last_synced"
    prev_dir = sdir / "prev_published"
    last_pub_dir = sdir / "last_published"

    baseline_stage = Path(tempfile.mkdtemp(prefix=".baseline.stage.", dir=str(sdir)))
    last_synced_stage = Path(tempfile.mkdtemp(prefix=".last_synced.stage.", dir=str(sdir)))
    current_renders_stage = Path(tempfile.mkdtemp(prefix=".renders.stage.", dir=str(current_root)))

    try:
        stage_renders = baseline_stage / "renders"
        stage_renders.mkdir(parents=True, exist_ok=True)
        stage_pptx = baseline_stage / "deck.pptx"
        shutil.copy2(src, stage_pptx)

        deck = extract_deck_snapshot(stage_pptx, script_path=script_path)
        deck.pptx_path = str(baseline_dir / "deck.pptx")

        try:
            missing_fonts = list(audit_deck_fonts(stage_pptx).missing_fonts)
        except Exception:
            missing_fonts = []

        snap_json = json.dumps(deck.to_dict(), ensure_ascii=False, indent=2)
        _atomic_write_text(baseline_stage / "snapshot.json", snap_json)
        _atomic_write_text(last_synced_stage / "snapshot.json", snap_json)

        active_renderer = renderer or get_renderer(backend)
        render_res = active_renderer.render_slides(stage_pptx, stage_renders)

        # Seed current/renders so incremental sync --slides immediately has untouched pages cached
        _copy_png_dir(stage_renders, current_renders_stage, deck.slide_count)

        frozen_at = datetime.now(timezone.utc).isoformat()
        manifest = {
            "schema_version": "1.1",
            "deck_path": str(src),
            "frozen_at": frozen_at,
            "baseline_hash": deck.file_hash,
            "baseline_slide_count": deck.slide_count,
            "backend": render_res.backend,
            "missing_fonts": missing_fonts,
            "missing_fonts_hash": deck.file_hash,
            "publish_count": 0,
            "has_last_published": False,
            "has_prev_published": False,
            "last_published_at": None,
            "last_published_hash": None,
            "last_published_slide_count": None,
            "last_synced_at": frozen_at,
            "last_synced_hash": deck.file_hash,
            "last_synced_slide_count": deck.slide_count,
        }

        with _get_state_lock(sdir):
            _atomic_replace_dir(baseline_stage, baseline_dir)
            _atomic_replace_dir(last_synced_stage, last_synced_dir)
            _atomic_replace_dir(current_renders_stage, current_renders)
            _remove_dir_atomically(prev_dir)
            _remove_dir_atomically(last_pub_dir)
            _atomic_write_text(sdir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    except BaseException:
        for stage in (baseline_stage, last_synced_stage, current_renders_stage):
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
        raise

    return FreezeResult(
        state_dir=sdir,
        deck_path=src,
        slide_count=deck.slide_count,
        backend=render_res.backend,
        baseline_hash=deck.file_hash,
        frozen_at=frozen_at,
        missing_fonts=missing_fonts,
    )


def compute_prev_overlay_meta(
    prev_deck: DeckSnapshot,
    after_deck: DeckSnapshot,
    prev_pngs: dict[int, Path],
    after_pngs: dict[int, Path],
    tolerance: int,
    ignore_regions: Sequence[IgnoreRegion],
) -> dict[int, dict[str, Any]]:
    """Compute per-after-slide comparison metadata against last_published for dual-baseline UI."""
    prev_aligns = align_decks(prev_deck, after_deck)
    meta_by_after: dict[int, dict[str, Any]] = {}
    for a in prev_aligns:
        if a.after_index is None:
            continue
        p_png = prev_pngs.get(a.before_index) if a.before_index is not None else None
        a_png = after_pngs.get(a.after_index)
        diff_pct: float | None = None
        diff_bboxes: list[dict[str, Any]] = []
        vis_changed = False
        if p_png and a_png and p_png.exists() and a_png.exists():
            px = compute_pixel_diff(
                p_png,
                a_png,
                tolerance=tolerance,
                ignore_regions=ignore_regions,
            )
            diff_pct = px.diff_ratio_pct
            diff_bboxes = [b.to_dict() for b in px.bboxes]
            vis_changed = px.is_visually_changed
        shape_changes, change_cats = classify_shape_changes(
            a.before_slide,
            a.after_slide,
            diff_bboxes=px.bboxes if (p_png and a_png and p_png.exists() and a_png.exists()) else (),
        )
        changed = a.is_changed or vis_changed
        meta_by_after[a.after_index] = {
            "prev_png": p_png,
            "prev_index": a.before_index,
            "prev_changed": changed,
            "prev_diff_ratio_pct": round(diff_pct, 4) if diff_pct is not None else None,
            "prev_diff_bboxes": diff_bboxes,
            "prev_change_categories": change_cats,
            "prev_shape_changes": [sc.to_dict() for sc in shape_changes],
        }
    return meta_by_after


def detect_external_edits(
    pptx_path: str | Path,
    state_dir: str | Path | None = None,
    expected_slide_count: int | None = None,
) -> ExternalEditReport:
    """Detect whether the .pptx on disk diverged from the latest saved state snapshot (e.g. edited in PowerPoint/WPS or rolled back)."""
    src = validate_pptx_file(pptx_path)

    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    manifest_path = sdir / "manifest.json"

    with _get_state_lock(sdir):
        if not manifest_path.exists():
            cur_deck = extract_deck_snapshot(src)
            return ExternalEditReport(
                detected=False,
                reason="no_baseline",
                expected_hash="",
                actual_hash=cur_deck.file_hash,
                expected_slide_count=cur_deck.slide_count,
                actual_slide_count=cur_deck.slide_count,
                reference_label="none",
            )

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        # Pick most recent saved snapshot reference: last_synced -> last_published -> prev_published -> baseline
        ref_label = "baseline"
        ref_snap_path = sdir / "baseline" / "snapshot.json"
        expected_hash = str(manifest.get("baseline_hash") or "")
        ref_slide_count = int(manifest.get("baseline_slide_count") or 0)

        last_synced_snap = sdir / "last_synced" / "snapshot.json"
        last_pub_snap = sdir / "last_published" / "snapshot.json"
        prev_snap = sdir / "prev_published" / "snapshot.json"
        if last_synced_snap.exists() and manifest.get("last_synced_hash"):
            ref_label = "last_synced"
            ref_snap_path = last_synced_snap
            expected_hash = str(manifest["last_synced_hash"])
            ref_slide_count = int(manifest.get("last_synced_slide_count") or ref_slide_count)
        elif last_pub_snap.exists() and manifest.get("last_published_hash"):
            ref_label = "last_published"
            ref_snap_path = last_pub_snap
            expected_hash = str(manifest["last_published_hash"])
            ref_slide_count = int(manifest.get("last_published_slide_count") or ref_slide_count)
        elif prev_snap.exists() and manifest.get("prev_published_hash"):
            ref_label = "prev_published"
            ref_snap_path = prev_snap
            expected_hash = str(manifest["prev_published_hash"])
            ref_slide_count = int(manifest.get("prev_published_slide_count") or ref_slide_count)

        ref_snap_data: dict[str, Any] | None = None
        if ref_snap_path.exists():
            ref_snap_data = json.loads(ref_snap_path.read_text(encoding="utf-8"))

    cur_deck = extract_deck_snapshot(src)
    target_count = expected_slide_count if expected_slide_count is not None else ref_slide_count

    hash_changed = bool(expected_hash) and cur_deck.file_hash != expected_hash
    count_mismatch = expected_slide_count is not None and cur_deck.slide_count != expected_slide_count

    if not hash_changed and not count_mismatch:
        return ExternalEditReport(
            detected=False,
            reason="clean",
            expected_hash=expected_hash,
            actual_hash=cur_deck.file_hash,
            expected_slide_count=target_count,
            actual_slide_count=cur_deck.slide_count,
            reference_label=ref_label,
        )

    edited_slides: list[ExternalSlideEdit] = []
    if ref_snap_data is not None:
        prev_deck = DeckSnapshot.from_dict(ref_snap_data)
        aligns = align_decks(prev_deck, cur_deck)
        for a in aligns:
            shape_changes, cats = classify_shape_changes(a.before_slide, a.after_slide)
            if a.is_changed or shape_changes or cats:
                edited_slides.append(
                    ExternalSlideEdit(
                        status=a.status,
                        before_index=a.before_index,
                        after_index=a.after_index,
                        title=a.title,
                        moved=a.moved,
                        text_changed=a.text_changed,
                        notes_changed=a.notes_changed,
                        change_categories=cats,
                        shape_changes=shape_changes,
                    )
                )

    reason = (
        "slide_count_mismatch"
        if count_mismatch and not hash_changed
        else ("external_edit_and_slide_count_mismatch" if count_mismatch else "external_edit_detected")
    )
    return ExternalEditReport(
        detected=True,
        reason=reason,
        expected_hash=expected_hash,
        actual_hash=cur_deck.file_hash,
        expected_slide_count=target_count,
        actual_slide_count=cur_deck.slide_count,
        reference_label=ref_label,
        edited_slides=edited_slides,
    )


def sync_deck(
    pptx_path: str | Path,
    state_dir: str | Path | None = None,
    out_dir: str | Path | None = None,
    slides: Sequence[int] | None = None,
    expect_only: Sequence[int] = (),
    verify_all: bool = False,
    ignore_regions: Sequence[IgnoreRegion] = (),
    tolerance: int = 4,
    compare: CompareMode = "baseline",
    publish: bool = False,
    enable_lint: bool = False,
    script_path: str | Path | None = None,
    backend: BackendChoice = "auto",
    renderer: Renderer | None = None,
) -> SyncResult:
    """Incrementally re-render and diff current .pptx against frozen baseline and/or last published round."""
    src = validate_pptx_file(pptx_path)

    sdir = Path(state_dir).resolve() if state_dir else default_state_dir(src)
    manifest_path = sdir / "manifest.json"
    with _get_state_lock(sdir):
        if not manifest_path.exists():
            raise RuntimeError(
                f"No frozen baseline found in '{sdir}'. Run 'harness-slide freeze \"{src}\"' first."
            )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    after_deck = extract_deck_snapshot(src, script_path=script_path)

    if "missing_fonts" in manifest and manifest.get("missing_fonts_hash") == after_deck.file_hash:
        missing_fonts = [str(f) for f in (manifest.get("missing_fonts") or [])]
    else:
        try:
            missing_fonts = list(audit_deck_fonts(src).missing_fonts)
        except Exception:
            missing_fonts = []
        manifest["missing_fonts"] = missing_fonts
        manifest["missing_fonts_hash"] = after_deck.file_hash

    warnings: list[str] = []

    baseline_pptx = sdir / "baseline" / "deck.pptx"
    baseline_renders = sdir / "baseline" / "renders"
    last_pub_dir = sdir / "last_published"
    prev_dir = sdir / "prev_published"
    current_renders = sdir / "current" / "renders"
    current_renders.mkdir(parents=True, exist_ok=True)

    has_last_pub = (last_pub_dir / "deck.pptx").exists()
    has_prev_dir = (prev_dir / "deck.pptx").exists()
    last_pub_hash = str(manifest.get("last_published_hash") or "")

    # Active previous-round directory before promotion:
    # - If deck changed since last_published, compare against last_published
    # - Otherwise (reload or duplicate publish on unchanged deck), keep comparing against prev_published
    active_prev_dir: Path | None = None
    if has_last_pub and after_deck.file_hash != last_pub_hash:
        active_prev_dir = last_pub_dir
    elif has_prev_dir:
        active_prev_dir = prev_dir

    has_prev = active_prev_dir is not None
    effective_compare: CompareMode = compare
    if compare == "prev" and not has_prev:
        warnings.append("No previous published round exists yet; falling back to frozen baseline.")
        effective_compare = "baseline"

    # Choose primary comparison reference deck
    if effective_compare == "prev" and active_prev_dir is not None:
        ref_pptx = active_prev_dir / "deck.pptx"
        ref_renders_dir = active_prev_dir / "renders"
    else:
        ref_pptx = baseline_pptx
        ref_renders_dir = baseline_renders

    ref_deck = extract_deck_snapshot(ref_pptx)
    alignments = align_decks(ref_deck, after_deck)

    last_synced_snap_path = sdir / "last_synced" / "snapshot.json"
    prev_synced_deck: DeckSnapshot | None = None
    if last_synced_snap_path.exists():
        try:
            prev_synced_deck = DeckSnapshot.from_dict(
                json.loads(last_synced_snap_path.read_text(encoding="utf-8"))
            )
        except Exception:
            prev_synced_deck = None

    sync_alignments = (
        alignments
        if prev_synced_deck is None or prev_synced_deck.file_hash == ref_deck.file_hash
        else align_decks(prev_synced_deck, after_deck)
    )
    _reconcile_annotations_after_alignment(
        sdir,
        after_deck=after_deck,
        sync_alignments=sync_alignments,
        deck_path=str(src),
    )

    last_synced_slide_count = manifest.get("last_synced_slide_count")
    count_changed = last_synced_slide_count is None or after_deck.slide_count != int(last_synced_slide_count)
    shifted_or_moved = any(
        a.moved or (a.before_index is not None and a.after_index is not None and a.before_index != a.after_index)
        for a in alignments
    ) or any(
        a.moved or (a.before_index is not None and a.after_index is not None and a.before_index != a.after_index)
        for a in sync_alignments
    )

    # Determine which slides must be rendered now
    cleanup_stale_slide_pngs(current_renders, after_deck.slide_count)
    if verify_all or not slides:
        render_targets: list[int] | None = None  # Full deck export
    elif count_changed or shifted_or_moved:
        render_targets = None
        warnings.append(
            "Slide count changed or slide order shifted; automatically upgraded incremental sync "
            "to full deck re-render to avoid stale cached PNG diffs."
        )
    else:
        requested = {int(i) for i in slides if 1 <= int(i) <= after_deck.slide_count}
        # Ensure any missing cached slide PNGs (e.g. newly added slides) are also rendered
        for idx in range(1, after_deck.slide_count + 1):
            if not (current_renders / slide_png_filename(idx)).exists():
                requested.add(idx)
        render_targets = sorted(requested)

    active_renderer = renderer or get_renderer(backend)
    render_res = active_renderer.render_slides(src, current_renders, slides=render_targets)
    warnings.extend(render_res.warnings)

    ref_pngs = _load_renders_map(ref_renders_dir, ref_deck.slide_count)
    after_pngs = _load_renders_map(current_renders, after_deck.slide_count)

    for a in alignments:
        if a.before_index is not None and a.after_index is not None:
            b_png = ref_pngs.get(a.before_index)
            a_png = after_pngs.get(a.after_index)
            if b_png and a_png and b_png.exists() and a_png.exists():
                px = compute_pixel_diff(
                    b_png,
                    a_png,
                    tolerance=tolerance,
                    ignore_regions=ignore_regions,
                )
                a.pixel_diff = px
                if px.is_visually_changed and a.status == "unchanged":
                    a.status = "modified"
        diff_bboxes = a.pixel_diff.bboxes if a.pixel_diff else ()
        shape_changes, change_cats = classify_shape_changes(
            a.before_slide,
            a.after_slide,
            diff_bboxes=diff_bboxes,
        )
        a.shape_changes = shape_changes
        a.change_categories = change_cats

    # Optional dual-baseline overlay metadata (--compare both)
    prev_overlay: dict[int, dict[str, Any]] | None = None
    if effective_compare == "both" and active_prev_dir is not None:
        prev_deck = extract_deck_snapshot(active_prev_dir / "deck.pptx")
        prev_pngs_map = _load_renders_map(active_prev_dir / "renders", prev_deck.slide_count)
        prev_overlay = compute_prev_overlay_meta(
            prev_deck=prev_deck,
            after_deck=after_deck,
            prev_pngs=prev_pngs_map,
            after_pngs=after_pngs,
            tolerance=tolerance,
            ignore_regions=ignore_regions,
        )

    # Zero-drift assertion (--expect-only)
    unexpected_drift: list[int] = []
    exit_code = 0
    if expect_only:
        allowed = set(expect_only)
        for a in alignments:
            if not a.is_changed:
                continue
            target_idx = a.after_index if a.after_index is not None else a.before_index
            if target_idx is not None and target_idx not in allowed:
                unexpected_drift.append(target_idx)
        unexpected_drift = sorted(set(unexpected_drift))
        if unexpected_drift:
            exit_code = 2

    # Optional incremental static layout lint
    lint_issues = []
    if enable_lint:
        base_issues = lint_deck(ref_pptx, deck=ref_deck)
        cur_issues = lint_deck(src, deck=after_deck)
        lint_issues = filter_new_lint_issues(base_issues, cur_issues, alignments=alignments)

    report = DiffReport(
        before_path=str(ref_pptx),
        after_path=str(src),
        before_count=ref_deck.slide_count,
        after_count=after_deck.slide_count,
        backend_used=render_res.backend,
        ignored_regions=list(ignore_regions),
        expect_only=list(expect_only),
        unexpected_drift_slides=unexpected_drift,
        exit_code=exit_code,
        alignments=alignments,
        lint_issues=lint_issues,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )

    output_root = Path(out_dir).resolve() if out_dir else (sdir / "out")
    artifacts = write_diff_bundle(
        report=report,
        out_dir=output_root,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    last_synced_dir = sdir / "last_synced"
    after_snap_json = json.dumps(after_deck.to_dict(), ensure_ascii=False, indent=2)

    last_synced_stage = Path(tempfile.mkdtemp(prefix=".last_synced.stage.", dir=str(sdir)))
    prev_stage: Path | None = None
    last_pub_stage: Path | None = None

    publish_count = int(manifest.get("publish_count", 0))
    returned_prev_renders_dir: Path | None = (
        (active_prev_dir / "renders") if active_prev_dir is not None else None
    )

    try:
        _atomic_write_text(last_synced_stage / "snapshot.json", after_snap_json)
        manifest["last_synced_at"] = now_iso
        manifest["last_synced_hash"] = after_deck.file_hash
        manifest["last_synced_slide_count"] = after_deck.slide_count

        last_pub_slide_count = int(manifest.get("last_published_slide_count") or after_deck.slide_count)
        should_rotate_prev = bool(publish and has_last_pub and after_deck.file_hash != last_pub_hash)

        if publish:
            if should_rotate_prev:
                prev_stage = Path(tempfile.mkdtemp(prefix=".prev_published.stage.", dir=str(sdir)))
                shutil.copy2(last_pub_dir / "deck.pptx", prev_stage / "deck.pptx")
                last_pub_snap_file = last_pub_dir / "snapshot.json"
                if last_pub_snap_file.exists():
                    _atomic_write_text(
                        prev_stage / "snapshot.json",
                        last_pub_snap_file.read_text(encoding="utf-8"),
                    )
                _copy_png_dir(last_pub_dir / "renders", prev_stage / "renders", last_pub_slide_count)

            last_pub_stage = Path(tempfile.mkdtemp(prefix=".last_published.stage.", dir=str(sdir)))
            shutil.copy2(src, last_pub_stage / "deck.pptx")
            _atomic_write_text(last_pub_stage / "snapshot.json", after_snap_json)
            _copy_png_dir(current_renders, last_pub_stage / "renders", after_deck.slide_count)

        with _get_state_lock(sdir):
            _atomic_replace_dir(last_synced_stage, last_synced_dir)
            if publish:
                if prev_stage is not None:
                    _atomic_replace_dir(prev_stage, prev_dir)
                    manifest["has_prev_published"] = True
                    manifest["prev_published_hash"] = last_pub_hash
                    manifest["prev_published_slide_count"] = last_pub_slide_count
                    returned_prev_renders_dir = prev_dir / "renders"
                else:
                    returned_prev_renders_dir = (
                        (prev_dir / "renders") if (prev_dir / "deck.pptx").exists() else None
                    )

                if last_pub_stage is not None:
                    _atomic_replace_dir(last_pub_stage, last_pub_dir)
                    publish_count += 1
                    manifest["publish_count"] = publish_count
                    manifest["has_last_published"] = True
                    manifest["last_published_at"] = now_iso
                    manifest["last_published_hash"] = after_deck.file_hash
                    manifest["last_published_slide_count"] = after_deck.slide_count

            _atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
    except BaseException:
        for stage in (last_synced_stage, prev_stage, last_pub_stage):
            if stage is not None and stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
        raise

    return SyncResult(
        state_dir=sdir,
        report=report,
        artifacts=artifacts,
        rendered_slides=sorted(render_res.exported_paths.keys()),
        compare_mode=effective_compare,
        published=publish,
        publish_count=publish_count,
        warnings=warnings,
        missing_fonts=missing_fonts,
        before_deck=ref_deck,
        after_deck=after_deck,
        ref_renders_dir=ref_renders_dir,
        after_renders_dir=current_renders,
        prev_renders_dir=returned_prev_renders_dir,
        prev_overlay=prev_overlay,
    )
