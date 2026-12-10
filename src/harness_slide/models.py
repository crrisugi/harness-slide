"""Core typed data models for harness-slide."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

BlockKind = Literal["text", "table", "chart", "placeholder", "note"]
ShapeKind = Literal["text", "placeholder", "table", "chart", "picture", "shape"]
AlignStatus = Literal["unchanged", "modified", "added", "removed"]
DiffOpKind = Literal["equal", "modified", "added", "removed"]
LintSeverity = Literal["error", "warning", "info"]
ChangeCategory = Literal["moved", "resized", "text_edited", "style_changed", "added", "removed"]
AnnotationStatus = Literal["open", "addressed", "resolved"]


@dataclass
class IgnoreRegion:
    """Normalized rectangular region [0..1] ignored during pixel diff."""

    x: float
    y: float
    w: float
    h: float
    label: str = "custom"

    def clamped(self) -> IgnoreRegion:
        x = max(0.0, min(1.0, self.x))
        y = max(0.0, min(1.0, self.y))
        w = max(0.0, min(1.0 - x, self.w))
        h = max(0.0, min(1.0 - y, self.h))
        return IgnoreRegion(x=x, y=y, w=w, h=h, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "w": round(self.w, 4),
            "h": round(self.h, 4),
            "label": self.label,
        }


FOOTER_IGNORE_REGION = IgnoreRegion(x=0.0, y=0.92, w=1.0, h=0.08, label="footer")


@dataclass
class TextBlock:
    """A single extracted text-bearing block on a slide."""

    text: str
    left_in: float
    top_in: float
    width_in: float
    height_in: float
    left_norm: float
    top_norm: float
    width_norm: float
    height_norm: float
    font_size_pt: float | None = None
    kind: BlockKind = "text"
    shape_name: str = ""
    shape_id: int | None = None
    z_order: int = 0
    column_idx: int = 0
    is_footer: bool = False
    is_kicker: bool = False
    is_title: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "left_in": round(self.left_in, 3),
            "top_in": round(self.top_in, 3),
            "width_in": round(self.width_in, 3),
            "height_in": round(self.height_in, 3),
            "left_norm": round(self.left_norm, 4),
            "top_norm": round(self.top_norm, 4),
            "width_norm": round(self.width_norm, 4),
            "height_norm": round(self.height_norm, 4),
            "font_size_pt": round(self.font_size_pt, 1) if self.font_size_pt is not None else None,
            "kind": self.kind,
            "shape_name": self.shape_name,
            "shape_id": self.shape_id,
            "z_order": self.z_order,
            "column_idx": self.column_idx,
            "is_footer": self.is_footer,
            "is_kicker": self.is_kicker,
            "is_title": self.is_title,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TextBlock:
        return cls(
            text=str(data.get("text", "")),
            left_in=float(data.get("left_in", 0.0)),
            top_in=float(data.get("top_in", 0.0)),
            width_in=float(data.get("width_in", 0.0)),
            height_in=float(data.get("height_in", 0.0)),
            left_norm=float(data.get("left_norm", 0.0)),
            top_norm=float(data.get("top_norm", 0.0)),
            width_norm=float(data.get("width_norm", 0.0)),
            height_norm=float(data.get("height_norm", 0.0)),
            font_size_pt=float(data["font_size_pt"]) if data.get("font_size_pt") is not None else None,
            kind=data.get("kind", "text"),
            shape_name=str(data.get("shape_name", "")),
            shape_id=int(data["shape_id"]) if data.get("shape_id") is not None else None,
            z_order=int(data.get("z_order", 0)),
            column_idx=int(data.get("column_idx", 0)),
            is_footer=bool(data.get("is_footer", False)),
            is_kicker=bool(data.get("is_kicker", False)),
            is_title=bool(data.get("is_title", False)),
        )


@dataclass
class TableSummary:
    """Extracted native PowerPoint table."""

    rows: int
    cols: int
    cells: list[list[str]]
    left_in: float
    top_in: float
    width_in: float
    height_in: float
    shape_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "cols": self.cols,
            "cells": self.cells,
            "left_in": round(self.left_in, 3),
            "top_in": round(self.top_in, 3),
            "width_in": round(self.width_in, 3),
            "height_in": round(self.height_in, 3),
            "shape_name": self.shape_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TableSummary:
        return cls(
            rows=int(data.get("rows", 0)),
            cols=int(data.get("cols", 0)),
            cells=[[str(c) for c in row] for row in data.get("cells", [])],
            left_in=float(data.get("left_in", 0.0)),
            top_in=float(data.get("top_in", 0.0)),
            width_in=float(data.get("width_in", 0.0)),
            height_in=float(data.get("height_in", 0.0)),
            shape_name=str(data.get("shape_name", "")),
        )


@dataclass
class ChartSummary:
    """Extracted native PowerPoint chart summary."""

    title: str
    chart_type: str
    series_names: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    summary_text: str = ""
    shape_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChartSummary:
        return cls(
            title=str(data.get("title", "")),
            chart_type=str(data.get("chart_type", "")),
            series_names=[str(s) for s in data.get("series_names", [])],
            categories=[str(c) for c in data.get("categories", [])],
            summary_text=str(data.get("summary_text", "")),
            shape_name=str(data.get("shape_name", "")),
        )


@dataclass
class SourceMapping:
    """Optional mapping from a slide to its builder function in a Python script."""

    function_name: str
    line_start: int
    line_end: int
    script_path: str
    confidence: Literal["call_order", "name_fallback"] = "call_order"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceMapping:
        return cls(
            function_name=str(data.get("function_name", "")),
            line_start=int(data.get("line_start", 0)),
            line_end=int(data.get("line_end", 0)),
            script_path=str(data.get("script_path", "")),
            confidence=data.get("confidence", "call_order"),
        )


@dataclass
class ShapeBox:
    """Full-type OOXML shape geometry and style index (for snap-to-shape annotations & semantic diff)."""

    shape_id: int | None
    shape_name: str
    kind: ShapeKind
    left_in: float
    top_in: float
    width_in: float
    height_in: float
    left_norm: float
    top_norm: float
    width_norm: float
    height_norm: float
    z_order: int = 0
    text_preview: str = ""
    font_size_pt: float | None = None
    fill_sig: str = ""
    hit_top_norm: float | None = None
    hit_height_norm: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "shape_id": self.shape_id,
            "shape_name": self.shape_name,
            "kind": self.kind,
            "left_in": round(self.left_in, 3),
            "top_in": round(self.top_in, 3),
            "width_in": round(self.width_in, 3),
            "height_in": round(self.height_in, 3),
            "left_norm": round(self.left_norm, 4),
            "top_norm": round(self.top_norm, 4),
            "width_norm": round(self.width_norm, 4),
            "height_norm": round(self.height_norm, 4),
            "z_order": self.z_order,
            "text_preview": self.text_preview,
            "font_size_pt": round(self.font_size_pt, 1) if self.font_size_pt is not None else None,
            "fill_sig": self.fill_sig,
        }
        if self.hit_top_norm is not None:
            data["hit_top_norm"] = round(self.hit_top_norm, 4)
        if self.hit_height_norm is not None:
            data["hit_height_norm"] = round(self.hit_height_norm, 4)
        return data

    def to_hit_dict(self) -> dict[str, Any]:
        """Compact hit-testing payload (< 1 KB per slide) for MCP App SVG snap overlay."""
        y_val = self.hit_top_norm if self.hit_top_norm is not None else self.top_norm
        h_val = self.hit_height_norm if self.hit_height_norm is not None else self.height_norm
        return {
            "id": self.shape_id,
            "name": self.shape_name,
            "kind": self.kind,
            "z": self.z_order,
            "x": round(self.left_norm, 4),
            "y": round(y_val, 4),
            "w": round(self.width_norm, 4),
            "h": round(h_val, 4),
            "text": self.text_preview[:60],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ShapeBox:
        return cls(
            shape_id=int(data["shape_id"]) if data.get("shape_id") is not None else None,
            shape_name=str(data.get("shape_name", "")),
            kind=data.get("kind", "shape"),
            left_in=float(data.get("left_in", 0.0)),
            top_in=float(data.get("top_in", 0.0)),
            width_in=float(data.get("width_in", 0.0)),
            height_in=float(data.get("height_in", 0.0)),
            left_norm=float(data.get("left_norm", 0.0)),
            top_norm=float(data.get("top_norm", 0.0)),
            width_norm=float(data.get("width_norm", 0.0)),
            height_norm=float(data.get("height_norm", 0.0)),
            z_order=int(data.get("z_order", 0)),
            text_preview=str(data.get("text_preview", "")),
            font_size_pt=float(data["font_size_pt"]) if data.get("font_size_pt") is not None else None,
            fill_sig=str(data.get("fill_sig", "")),
            hit_top_norm=float(data["hit_top_norm"]) if data.get("hit_top_norm") is not None else None,
            hit_height_norm=float(data["hit_height_norm"]) if data.get("hit_height_norm") is not None else None,
        )


@dataclass
class ShapeChange:
    """OOXML-anchored semantic change classification for a shape across versions."""

    shape_id: int | None
    shape_name: str
    kind: str
    categories: list[ChangeCategory] = field(default_factory=list)
    before_bbox_norm: tuple[float, float, float, float] | None = None
    after_bbox_norm: tuple[float, float, float, float] | None = None
    before_text: str = ""
    after_text: str = ""
    dx_norm: float = 0.0
    dy_norm: float = 0.0
    dw_norm: float = 0.0
    dh_norm: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "shape_id": self.shape_id,
            "shape_name": self.shape_name,
            "kind": self.kind,
            "categories": list(self.categories),
            "before_bbox_norm": [round(v, 4) for v in self.before_bbox_norm] if self.before_bbox_norm else None,
            "after_bbox_norm": [round(v, 4) for v in self.after_bbox_norm] if self.after_bbox_norm else None,
            "before_text": self.before_text,
            "after_text": self.after_text,
            "dx_norm": round(self.dx_norm, 4),
            "dy_norm": round(self.dy_norm, 4),
            "dw_norm": round(self.dw_norm, 4),
            "dh_norm": round(self.dh_norm, 4),
        }


@dataclass
class AnnotationItem:
    """Persistent human review annotation bound to slide coords and optional OOXML shape."""

    id: str
    slide_index: int
    slide_id: int | None = None
    status: AnnotationStatus = "open"
    note: str = ""
    kind: Literal["point", "box"] = "point"
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    shape_id: int | None = None
    shape_name: str = ""
    text_preview: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slide_index": self.slide_index,
            "slide_id": self.slide_id,
            "status": self.status,
            "note": self.note,
            "kind": self.kind,
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "w": round(self.w, 4),
            "h": round(self.h, 4),
            "shape_id": self.shape_id,
            "shape_name": self.shape_name,
            "text_preview": self.text_preview,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AnnotationItem:
        raw_status = data.get("status", "open")
        status: AnnotationStatus = (
            raw_status if raw_status in ("open", "addressed", "resolved") else "open"
        )
        return cls(
            id=str(data.get("id", "")),
            slide_index=int(data.get("slide_index", 1)),
            slide_id=int(data["slide_id"]) if data.get("slide_id") is not None else None,
            status=status,
            note=str(data.get("note", "")),
            kind=data.get("kind", "point"),
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            w=float(data.get("w", 0.0)),
            h=float(data.get("h", 0.0)),
            shape_id=int(data["shape_id"]) if data.get("shape_id") is not None else None,
            shape_name=str(data.get("shape_name", "")),
            text_preview=str(data.get("text_preview", "")),
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )


@dataclass
class ExternalSlideEdit:
    """Single slide structural/shape diff detected on disk vs saved state snapshot."""

    status: AlignStatus
    before_index: int | None
    after_index: int | None
    title: str
    moved: bool = False
    text_changed: bool = False
    notes_changed: bool = False
    change_categories: list[ChangeCategory] = field(default_factory=list)
    shape_changes: list[ShapeChange] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "before_index": self.before_index,
            "after_index": self.after_index,
            "title": self.title,
            "moved": self.moved,
            "text_changed": self.text_changed,
            "notes_changed": self.notes_changed,
            "change_categories": list(self.change_categories),
            "shape_changes": [sc.to_dict() for sc in self.shape_changes],
        }


@dataclass
class ExternalEditReport:
    """Pre-edit guard result indicating whether disk .pptx diverged externally."""

    detected: bool
    reason: str
    expected_hash: str
    actual_hash: str
    expected_slide_count: int
    actual_slide_count: int
    reference_label: str = "last_synced"
    edited_slides: list[ExternalSlideEdit] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected": self.detected,
            "reason": self.reason,
            "expected_hash": self.expected_hash,
            "actual_hash": self.actual_hash,
            "expected_slide_count": self.expected_slide_count,
            "actual_slide_count": self.actual_slide_count,
            "reference_label": self.reference_label,
            "edited_slides": [s.to_dict() for s in self.edited_slides],
        }


@dataclass
class LintIssue:
    """Deterministic static layout lint finding (for Agent/CI consumption)."""

    rule: str
    severity: LintSeverity
    slide_index: int
    message: str
    shape_name: str = ""
    bbox_norm: tuple[float, float, float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "slide_index": self.slide_index,
            "message": self.message,
            "shape_name": self.shape_name,
            "bbox_norm": [round(v, 4) for v in self.bbox_norm] if self.bbox_norm else None,
        }


@dataclass
class SlideSnapshot:
    """Structured snapshot of a single slide."""

    index: int  # 1-based slide index
    slide_id: int
    hidden: bool = False
    section: str = ""
    kicker: str = ""
    title: str = ""
    footer_blocks: list[TextBlock] = field(default_factory=list)
    content_blocks: list[TextBlock] = field(default_factory=list)
    tables: list[TableSummary] = field(default_factory=list)
    charts: list[ChartSummary] = field(default_factory=list)
    notes: str = ""
    full_text: str = ""
    char_count: int = 0
    word_count: int = 0
    image_count: int = 0
    shape_count: int = 0
    content_hash: str = ""
    width_in: float = 13.333
    height_in: float = 7.5
    source_mapping: SourceMapping | None = None
    shapes: list[ShapeBox] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "slide_id": self.slide_id,
            "hidden": self.hidden,
            "section": self.section,
            "kicker": self.kicker,
            "title": self.title,
            "footer_blocks": [b.to_dict() for b in self.footer_blocks],
            "content_blocks": [b.to_dict() for b in self.content_blocks],
            "tables": [t.to_dict() for t in self.tables],
            "charts": [c.to_dict() for c in self.charts],
            "notes": self.notes,
            "full_text": self.full_text,
            "char_count": self.char_count,
            "word_count": self.word_count,
            "image_count": self.image_count,
            "shape_count": self.shape_count,
            "content_hash": self.content_hash,
            "width_in": round(self.width_in, 3),
            "height_in": round(self.height_in, 3),
            "source_mapping": self.source_mapping.to_dict() if self.source_mapping else None,
            "shapes": [s.to_dict() for s in self.shapes],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SlideSnapshot:
        sm_raw = data.get("source_mapping")
        return cls(
            index=int(data.get("index", 1)),
            slide_id=int(data.get("slide_id", 0)),
            hidden=bool(data.get("hidden", False)),
            section=str(data.get("section", "")),
            kicker=str(data.get("kicker", "")),
            title=str(data.get("title", "")),
            footer_blocks=[TextBlock.from_dict(b) for b in data.get("footer_blocks", [])],
            content_blocks=[TextBlock.from_dict(b) for b in data.get("content_blocks", [])],
            tables=[TableSummary.from_dict(t) for t in data.get("tables", [])],
            charts=[ChartSummary.from_dict(c) for c in data.get("charts", [])],
            notes=str(data.get("notes", "")),
            full_text=str(data.get("full_text", "")),
            char_count=int(data.get("char_count", 0)),
            word_count=int(data.get("word_count", 0)),
            image_count=int(data.get("image_count", 0)),
            shape_count=int(data.get("shape_count", 0)),
            content_hash=str(data.get("content_hash", "")),
            width_in=float(data.get("width_in", 13.333)),
            height_in=float(data.get("height_in", 7.5)),
            source_mapping=SourceMapping.from_dict(sm_raw) if sm_raw else None,
            shapes=[ShapeBox.from_dict(s) for s in data.get("shapes", [])],
        )


@dataclass
class DeckSnapshot:
    """Structured snapshot of an entire .pptx deck."""

    pptx_path: str
    file_hash: str
    slide_width_in: float
    slide_height_in: float
    slide_count: int
    sections: list[str] = field(default_factory=list)
    slides: list[SlideSnapshot] = field(default_factory=list)
    extracted_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "pptx_path": self.pptx_path,
            "file_hash": self.file_hash,
            "slide_width_in": round(self.slide_width_in, 3),
            "slide_height_in": round(self.slide_height_in, 3),
            "slide_count": self.slide_count,
            "sections": self.sections,
            "slides": [s.to_dict() for s in self.slides],
            "extracted_at": self.extracted_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeckSnapshot:
        return cls(
            pptx_path=str(data.get("pptx_path", "")),
            file_hash=str(data.get("file_hash", "")),
            slide_width_in=float(data.get("slide_width_in", 13.333)),
            slide_height_in=float(data.get("slide_height_in", 7.5)),
            slide_count=int(data.get("slide_count", 0)),
            sections=[str(s) for s in data.get("sections", [])],
            slides=[SlideSnapshot.from_dict(s) for s in data.get("slides", [])],
            extracted_at=str(data.get("extracted_at", "")),
        )


@dataclass
class DiffBBox:
    """Normalized bounding box [0..1] of a visually changed cluster."""

    x: float
    y: float
    w: float
    h: float
    area_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "w": round(self.w, 4),
            "h": round(self.h, 4),
            "area_pct": round(self.area_pct, 3),
        }


@dataclass
class PixelDiffResult:
    """Pixel-level visual diff statistics and bounding boxes."""

    diff_ratio_pct: float
    changed_pixels: int
    total_pixels: int
    tolerance: int = 4
    ignored_regions: list[IgnoreRegion] = field(default_factory=list)
    bboxes: list[DiffBBox] = field(default_factory=list)
    is_visually_changed: bool = False
    size_mismatch: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "diff_ratio_pct": round(self.diff_ratio_pct, 4),
            "changed_pixels": self.changed_pixels,
            "total_pixels": self.total_pixels,
            "tolerance": self.tolerance,
            "ignored_regions": [r.to_dict() for r in self.ignored_regions],
            "bboxes": [b.to_dict() for b in self.bboxes],
            "is_visually_changed": self.is_visually_changed,
            "size_mismatch": self.size_mismatch,
        }


@dataclass
class TextDiffItem:
    """Structured reading-order text block diff entry (machine-readable)."""

    status: DiffOpKind
    kind: BlockKind = "text"
    before_text: str = ""
    after_text: str = ""
    inline_ops: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "kind": self.kind,
            "before_text": self.before_text,
            "after_text": self.after_text,
            "inline_ops": self.inline_ops,
        }


@dataclass
class SlideAlignment:
    """Cross-version alignment and diff result for a single slide pair/slot."""

    status: AlignStatus
    moved: bool = False
    before_index: int | None = None
    after_index: int | None = None
    before_slide_id: int | None = None
    after_slide_id: int | None = None
    similarity: float = 0.0
    title: str = ""
    section: str = ""
    kicker: str = ""
    pixel_diff: PixelDiffResult | None = None
    text_diffs: list[TextDiffItem] = field(default_factory=list)
    text_changed: bool = False
    notes_changed: bool = False
    char_delta: int = 0
    before_slide: SlideSnapshot | None = None
    after_slide: SlideSnapshot | None = None
    shape_changes: list[ShapeChange] = field(default_factory=list)
    change_categories: list[ChangeCategory] = field(default_factory=list)

    @property
    def is_changed(self) -> bool:
        if self.status in ("added", "removed"):
            return True
        if self.moved or self.text_changed or self.notes_changed:
            return True
        if self.pixel_diff is not None and self.pixel_diff.is_visually_changed:
            return True
        return self.status == "modified"

    def to_dict(self, include_snapshots: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "changed": self.is_changed,
            "moved": self.moved,
            "before_index": self.before_index,
            "after_index": self.after_index,
            "before_slide_id": self.before_slide_id,
            "after_slide_id": self.after_slide_id,
            "similarity": round(self.similarity, 4),
            "title": self.title,
            "section": self.section,
            "kicker": self.kicker,
            "text_changed": self.text_changed,
            "notes_changed": self.notes_changed,
            "char_delta": self.char_delta,
            "change_categories": list(self.change_categories),
            "shape_changes": [sc.to_dict() for sc in self.shape_changes],
            "pixel_diff": self.pixel_diff.to_dict() if self.pixel_diff else None,
            "text_diffs": [td.to_dict() for td in self.text_diffs],
            "source_mapping": (
                self.after_slide.source_mapping.to_dict()
                if self.after_slide and self.after_slide.source_mapping
                else None
            ),
        }
        if include_snapshots:
            data["before_slide"] = self.before_slide.to_dict() if self.before_slide else None
            data["after_slide"] = self.after_slide.to_dict() if self.after_slide else None
        return data


@dataclass
class DiffReport:
    """Complete machine-readable cross-version diff report."""

    before_path: str
    after_path: str
    before_count: int
    after_count: int
    backend_used: str
    ignored_regions: list[IgnoreRegion] = field(default_factory=list)
    expect_only: list[int] = field(default_factory=list)
    unexpected_drift_slides: list[int] = field(default_factory=list)
    exit_code: int = 0
    alignments: list[SlideAlignment] = field(default_factory=list)
    lint_issues: list[LintIssue] = field(default_factory=list)
    generated_at: str = ""

    @property
    def summary(self) -> dict[str, int]:
        counts = {
            "unchanged": 0,
            "modified": 0,
            "added": 0,
            "removed": 0,
            "moved": 0,
            "changed_total": 0,
        }
        for a in self.alignments:
            counts[a.status] += 1
            if a.moved:
                counts["moved"] += 1
            if a.is_changed:
                counts["changed_total"] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "before_path": self.before_path,
            "after_path": self.after_path,
            "before_count": self.before_count,
            "after_count": self.after_count,
            "backend_used": self.backend_used,
            "ignored_regions": [r.to_dict() for r in self.ignored_regions],
            "expect_only": self.expect_only,
            "unexpected_drift_slides": self.unexpected_drift_slides,
            "exit_code": self.exit_code,
            "summary": self.summary,
            "alignments": [a.to_dict(include_snapshots=False) for a in self.alignments],
            "lint_issues": [i.to_dict() for i in self.lint_issues],
            "generated_at": self.generated_at,
        }
