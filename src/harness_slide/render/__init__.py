"""Renderer auto-detection and backend dispatch."""

from __future__ import annotations

from typing import Literal

from harness_slide.render.base import Renderer
from harness_slide.render.libreoffice import LibreOfficeRenderer
from harness_slide.render.powerpoint_com import PowerPointCOMRenderer

BackendChoice = Literal["auto", "com", "libreoffice"]


def get_renderer(
    backend: BackendChoice = "auto",
    *,
    keep_alive: bool = False,
    idle_timeout_sec: float | None = None,
    job_timeout_sec: float | None = None,
) -> Renderer:
    """Resolve and return the requested or best available slide renderer."""
    if backend == "com":
        renderer = PowerPointCOMRenderer(
            keep_alive=keep_alive,
            idle_timeout_sec=idle_timeout_sec,
            job_timeout_sec=job_timeout_sec,
        )
        if not renderer.is_available():
            raise RuntimeError(
                "Requested backend 'com' is not available on this machine "
                "(requires Windows + pywin32 + Microsoft PowerPoint or WPS)."
            )
        return renderer

    if backend == "libreoffice":
        lo = LibreOfficeRenderer()
        if not lo.is_available():
            raise RuntimeError(
                "Requested backend 'libreoffice' is not available "
                "(requires LibreOffice 'soffice' and Python package 'pypdfium2')."
            )
        return lo

    # Auto mode: Windows COM first for highest Office fidelity, then LibreOffice fallback
    com_renderer = PowerPointCOMRenderer(
        keep_alive=keep_alive,
        idle_timeout_sec=idle_timeout_sec,
        job_timeout_sec=job_timeout_sec,
    )
    if com_renderer.is_available():
        return com_renderer

    lo_renderer = LibreOfficeRenderer()
    if lo_renderer.is_available():
        return lo_renderer

    raise RuntimeError(
        "No supported slide rendering backend is available (no approximate draft renderer fallback). "
        "On Windows, install Microsoft PowerPoint (or WPS) + pywin32; "
        "on macOS/Linux, install LibreOffice (soffice) + pypdfium2."
    )
