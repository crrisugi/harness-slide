"""Abstract base classes and data structures for slide rendering backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
import shutil
import tempfile
from typing import Iterator, Sequence


@dataclass
class RenderResult:
    """Result of rendering slides from a .pptx file into PNG images."""

    backend: str
    pptx_path: Path
    out_dir: Path
    total_slides: int
    exported_paths: dict[int, Path] = field(default_factory=dict)  # 1-based slide index -> PNG path
    skipped_out_of_bounds: list[int] = field(default_factory=list)
    cleaned_stale_files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def slide_png_filename(slide_index: int) -> str:
    return f"slide_{slide_index:03d}.png"


def cleanup_stale_slide_pngs(out_dir: Path, total_slides: int) -> list[Path]:
    """Remove leftover slide_XXX.png files with index > total_slides after deck shrinkage."""
    removed: list[Path] = []
    if not out_dir.exists():
        return removed
    for png in out_dir.glob("slide_*.png"):
        stem = png.stem
        suffix = stem[len("slide_"):]
        if suffix.isdigit() and int(suffix) > total_slides:
            try:
                png.unlink()
                removed.append(png)
            except OSError:
                pass
    return removed


@contextmanager
def staged_temp_pptx(pptx_path: str | Path) -> Iterator[Path]:
    """Copy target .pptx to an isolated temp path before opening so the source file is never OS-locked."""
    src = Path(pptx_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Presentation not found: {src}")
    with tempfile.TemporaryDirectory(prefix="hs_copy_") as tmp_dir:
        temp_copy = Path(tmp_dir) / src.name
        shutil.copy2(src, temp_copy)
        yield temp_copy


class Renderer(ABC):
    """Abstract base class for .pptx -> PNG renderers."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this renderer can execute on the current machine."""

    @abstractmethod
    def render_slides(
        self,
        pptx_path: str | Path,
        out_dir: str | Path,
        slides: Sequence[int] | None = None,
        width: int = 1920,
        height: int = 1080,
    ) -> RenderResult:
        """Render all or selected 1-based slides to PNG files inside out_dir."""

    def render_batch(
        self,
        jobs: Sequence[tuple[str | Path, str | Path, Sequence[int] | None]],
        width: int = 1920,
        height: int = 1080,
    ) -> list[RenderResult]:
        """Render multiple presentations sequentially (subclasses may reuse a single engine process)."""
        return [
            self.render_slides(pptx_path, out_dir, slides=slides, width=width, height=height)
            for pptx_path, out_dir, slides in jobs
        ]
