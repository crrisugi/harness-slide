"""Cross-platform LibreOffice headless renderer (soffice -> PDF -> pypdfium2 on-demand rasterization)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from harness_slide.render.base import (
    Renderer,
    RenderResult,
    cleanup_stale_slide_pngs,
    slide_png_filename,
    staged_temp_pptx,
)


def find_soffice_binary() -> Path | None:
    """Locate LibreOffice `soffice` binary across Linux, macOS, and Windows."""
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return Path(found)

    candidates: list[Path] = []
    if sys.platform == "darwin":
        candidates.extend(
            [
                Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
                Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice",
            ]
        )
    elif sys.platform == "win32":
        candidates.extend(
            [
                Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
                Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
            ]
        )
    else:
        candidates.extend([Path("/usr/bin/soffice"), Path("/usr/local/bin/soffice")])

    for cand in candidates:
        if cand.exists():
            return cand
    return None


def get_soffice_version(soffice_path: Path | None = None) -> str | None:
    binary = soffice_path or find_soffice_binary()
    if not binary:
        return None
    try:
        proc = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out.splitlines()[0].strip() if out else None
    except Exception:
        return None


def _rasterize_pdf_pages(
    pdf_path: Path,
    out_dir: Path,
    slides: Sequence[int] | None,
    width: int,
    height: int,
) -> tuple[int, dict[int, Path], list[int]]:
    """Rasterize requested 1-based pages from a PDF into PNGs using pypdfium2."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        total_pages = len(doc)
        skipped_oob: list[int] = []
        if slides is None:
            targets = list(range(1, total_pages + 1))
        else:
            targets = []
            seen: set[int] = set()
            for raw_idx in slides:
                idx = int(raw_idx)
                if idx in seen:
                    continue
                seen.add(idx)
                if 1 <= idx <= total_pages:
                    targets.append(idx)
                else:
                    skipped_oob.append(idx)
            targets.sort()

        exported: dict[int, Path] = {}
        for idx in targets:
            page = doc[idx - 1]
            try:
                pw, ph = page.get_size()
                scale_x = width / pw if pw > 0 else 2.0
                scale_y = height / ph if ph > 0 else 2.0
                scale = min(scale_x, scale_y)
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
                out_png = out_dir / slide_png_filename(idx)
                pil_img.save(out_png, format="PNG")
                exported[idx] = out_png
            finally:
                page.close()
        return total_pages, exported, skipped_oob
    finally:
        doc.close()


class LibreOfficeRenderer(Renderer):
    """Cross-platform renderer: soffice headless (isolated user profile) -> PDF -> pypdfium2."""

    name = "libreoffice"

    def __init__(self, soffice_path: str | Path | None = None, timeout_sec: int = 120) -> None:
        self._explicit_binary = Path(soffice_path) if soffice_path else None
        self._timeout_sec = timeout_sec

    def _binary(self) -> Path | None:
        if self._explicit_binary:
            return self._explicit_binary if self._explicit_binary.exists() else None
        return find_soffice_binary()

    def is_available(self) -> bool:
        if self._binary() is None:
            return False
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            return False
        return True

    def render_slides(
        self,
        pptx_path: str | Path,
        out_dir: str | Path,
        slides: Sequence[int] | None = None,
        width: int = 1920,
        height: int = 1080,
    ) -> RenderResult:
        binary = self._binary()
        if binary is None:
            raise RuntimeError(
                "LibreOffice 'soffice' executable not found. Install LibreOffice or ensure 'soffice' is on PATH."
            )

        src = Path(pptx_path).resolve()
        if not src.exists():
            raise FileNotFoundError(f"Presentation not found: {src}")
        dest_dir = Path(out_dir).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        with staged_temp_pptx(src) as temp_src, tempfile.TemporaryDirectory(prefix="hs_lo_") as tmp_str:
            tmp_dir = Path(tmp_str)
            profile_dir = tmp_dir / "profile"
            pdf_out_dir = tmp_dir / "pdf"
            profile_dir.mkdir()
            pdf_out_dir.mkdir()

            profile_uri = profile_dir.resolve().as_uri()
            cmd = [
                str(binary),
                f"-env:UserInstallation={profile_uri}",
                "--headless",
                "--norestore",
                "--nodefault",
                "--nofirststartwizard",
                "--convert-to",
                "pdf",
                "--outdir",
                str(pdf_out_dir),
                str(temp_src),
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self._timeout_sec,
                check=False,
            )
            if proc.returncode != 0:
                stderr = (proc.stderr or proc.stdout or "").strip()
                raise RuntimeError(f"LibreOffice PDF conversion failed (exit {proc.returncode}): {stderr}")

            pdf_path = pdf_out_dir / f"{temp_src.stem}.pdf"
            if not pdf_path.exists():
                pdfs = list(pdf_out_dir.glob("*.pdf"))
                if not pdfs:
                    raise RuntimeError("LibreOffice finished without producing a PDF file.")
                pdf_path = pdfs[0]

            total_pages, exported, skipped_oob = _rasterize_pdf_pages(
                pdf_path=pdf_path,
                out_dir=dest_dir,
                slides=slides,
                width=width,
                height=height,
            )

        cleaned_stale = cleanup_stale_slide_pngs(dest_dir, total_pages)
        warnings: list[str] = []
        if skipped_oob:
            warnings.append(
                f"Skipped out-of-bounds slide indices {skipped_oob} (deck has {total_pages} slides)."
            )

        return RenderResult(
            backend=self.name,
            pptx_path=src,
            out_dir=dest_dir,
            total_slides=total_pages,
            exported_paths=exported,
            skipped_out_of_bounds=skipped_oob,
            cleaned_stale_files=cleaned_stale,
            warnings=warnings,
        )
