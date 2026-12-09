"""Windows PowerPoint / WPS COM renderer with temp-copy zero-lock, warm STA worker, and 3-lock safe quit."""

from __future__ import annotations

import atexit
import csv
import ctypes
import gc
import io
import os
import queue
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Callable, Sequence

from harness_slide.render.base import (
    Renderer,
    RenderResult,
    cleanup_stale_slide_pngs,
    slide_png_filename,
    staged_temp_pptx,
)

# Ordered preference: Microsoft PowerPoint first, then WPS Presentation
_COM_CANDIDATES: list[tuple[str, str, str]] = [
    ("powerpoint_com", "PowerPoint.Application", "POWERPNT.EXE"),
    ("wps_com", "kwpp.Application", "wpp.exe"),
]

DEFAULT_IDLE_TIMEOUT_SEC = 600.0
DEFAULT_JOB_TIMEOUT_SEC = 90.0


def _list_process_pids(image_name: str) -> set[int]:
    if sys.platform != "win32":
        return set()
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
        pids: set[int] = set()
        target_name = image_name.strip().lower()
        for row in csv.reader(io.StringIO(proc.stdout or "")):
            if len(row) < 2:
                continue
            proc_name = row[0].strip().lower()
            pid_str = row[1].strip()
            if proc_name == target_name and pid_str.isdigit():
                pids.add(int(pid_str))
        return pids
    except Exception:
        return set()


def _is_process_running(image_name: str) -> bool:
    return bool(_list_process_pids(image_name))


def _prog_id_registered(prog_id: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{prog_id}\\CLSID"):
            return True
    except OSError:
        return False


def _get_com_app_pid(app: Any) -> int | None:
    """Resolve OS process ID for a PowerPoint/WPS COM Application via HWND (or active window HWND)."""
    if app is None or sys.platform != "win32":
        return None
    for candidate_fn in (
        lambda: getattr(app, "HWND", None),
        lambda: app.Windows.Item(1).HWND if int(app.Windows.Count) > 0 else None,
    ):
        try:
            raw_hwnd = candidate_fn()
            if callable(raw_hwnd):
                raw_hwnd = raw_hwnd()
            hwnd = int(raw_hwnd) if raw_hwnd is not None else 0
            if hwnd > 0:
                pid = ctypes.c_ulong(0)
                ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value > 0:
                    return int(pid.value)
        except Exception:
            continue
    return None


def should_quit_com_app(
    app: Any,
    launched_by_us: bool,
    launched_pid: int | None,
    get_app_pid: Callable[[Any], int | None] | None = None,
    proc_name: str | None = None,
) -> tuple[bool, str]:
    """Enforce 3 safety locks before calling app.Quit() so user-opened PowerPoint/WPS windows are never closed."""
    if app is None:
        return False, "app_none"

    # Lock 1: Only quit if we spawned the instance AND (when PID known) PID matches
    if not launched_by_us:
        return False, "not_launched_by_us"
    if launched_pid is not None:
        pid_fn = get_app_pid or _get_com_app_pid
        current_pid = pid_fn(app)
        if current_pid is not None:
            if current_pid != launched_pid:
                return False, f"pid_mismatch({current_pid}!={launched_pid})"
        elif get_app_pid is None and proc_name:
            # Headless PowerPoint COM with 0 windows has no HWND; confirm our spawned PID is still alive
            if launched_pid not in _list_process_pids(proc_name):
                return False, "pid_not_alive"
        else:
            return False, "pid_unverified"

    # Lock 2: Fail-closed check that zero regular presentations remain open
    try:
        pres_count = int(app.Presentations.Count)
    except Exception:
        return False, "presentations_count_error"
    if pres_count != 0:
        return False, f"presentations_open({pres_count})"

    # Lock 3: Fail-closed check that zero Protected View windows remain open (when supported by host)
    # Note: win32com dynamic dispatch returns a callable stub on unknown attrs; invoke/check Count carefully.
    try:
        pv_windows = getattr(app, "ProtectedViewWindows")
        pv_count = int(pv_windows.Count)
    except AttributeError:
        pv_count = 0
    except Exception as exc:
        # PowerPoint dynamic COM raises com_error (-2147352573) if member absent, or returns real collection
        msg = str(exc)
        if "-2147352573" in msg or "DISP_E_MEMBERNOTFOUND" in msg:
            pv_count = 0
        else:
            return False, "protected_view_error"

    if pv_count != 0:
        return False, f"protected_view_open({pv_count})"

    # Lock 4: Never quit if the PowerPoint/WPS main application frame became visible on the user's desktop
    try:
        vis_raw = getattr(app, "Visible", 0)
        if callable(vis_raw):
            vis_raw = vis_raw()
        if int(vis_raw) != 0:
            return False, "window_visible"
    except AttributeError:
        pass
    except Exception as exc:
        msg = str(exc)
        if "-2147352573" not in msg and "DISP_E_MEMBERNOTFOUND" not in msg:
            return False, "visible_check_error"

    return True, "ok"


def _export_single_pres(
    app: Any,
    backend_name: str,
    pptx_path: str | Path,
    out_dir: str | Path,
    slides: Sequence[int] | None,
    width: int,
    height: int,
) -> RenderResult:
    src = Path(pptx_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Presentation not found: {src}")
    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    pres: Any = None
    warnings: list[str] = []
    # Always copy to an isolated temp file before opening so the source .pptx is never OS-locked
    with staged_temp_pptx(src) as temp_src:
        try:
            # ReadOnly=-1 (msoTrue), Untitled=0 (msoFalse), WithWindow=0 (msoFalse)
            pres = app.Presentations.Open(str(temp_src), -1, 0, 0)
            total_slides = int(pres.Slides.Count)

            skipped_oob: list[int] = []
            if slides is None:
                target_indices = list(range(1, total_slides + 1))
            else:
                target_indices = []
                seen: set[int] = set()
                for raw_idx in slides:
                    idx = int(raw_idx)
                    if idx in seen:
                        continue
                    seen.add(idx)
                    if 1 <= idx <= total_slides:
                        target_indices.append(idx)
                    else:
                        skipped_oob.append(idx)
                target_indices.sort()
                if skipped_oob:
                    warnings.append(
                        f"Skipped out-of-bounds slide indices {skipped_oob} (deck has {total_slides} slides)."
                    )

            cleaned_stale = cleanup_stale_slide_pngs(dest_dir, total_slides)

            exported_paths: dict[int, Path] = {}
            for idx in target_indices:
                out_png = dest_dir / slide_png_filename(idx)
                slide_obj = pres.Slides.Item(idx)
                slide_obj.Export(str(out_png), "PNG", int(width), int(height))
                if not out_png.exists() or out_png.stat().st_size == 0:
                    raise RuntimeError(f"COM export produced empty or missing image for slide {idx}: {out_png}")
                exported_paths[idx] = out_png

            return RenderResult(
                backend=backend_name,
                pptx_path=src,
                out_dir=dest_dir,
                total_slides=total_slides,
                exported_paths=exported_paths,
                skipped_out_of_bounds=skipped_oob,
                cleaned_stale_files=cleaned_stale,
                warnings=warnings,
            )
        finally:
            if pres is not None:
                try:
                    pres.Close()
                except Exception:
                    pass
                pres = None


def _acquire_com_app(prog_id: str, proc_name: str) -> tuple[Any, bool, int | None]:
    import win32com.client

    before_pids = _list_process_pids(proc_name)
    app: Any = None
    launched_by_us = False
    launched_pid: int | None = None

    if before_pids:
        try:
            app = win32com.client.GetActiveObject(prog_id)
            launched_by_us = False
        except Exception:
            app = win32com.client.DispatchEx(prog_id)
            launched_by_us = True
    else:
        app = win32com.client.DispatchEx(prog_id)
        launched_by_us = True

    if launched_by_us:
        try:
            # ppAlertsNone = 1
            app.DisplayAlerts = 1
        except Exception:
            pass
        launched_pid = _get_com_app_pid(app)
        if launched_pid is None:
            after_pids = _list_process_pids(proc_name)
            new_pids = after_pids - before_pids
            if len(new_pids) == 1:
                launched_pid = next(iter(new_pids))

    return app, launched_by_us, launched_pid


def _release_com_app(
    app: Any,
    launched_by_us: bool,
    launched_pid: int | None,
    get_app_pid: Callable[[Any], int | None] | None = None,
    proc_name: str | None = None,
) -> tuple[bool, str]:
    quit_allowed, reason = should_quit_com_app(
        app=app,
        launched_by_us=launched_by_us,
        launched_pid=launched_pid,
        get_app_pid=get_app_pid,
        proc_name=proc_name,
    )
    if quit_allowed and app is not None:
        try:
            app.Quit()
        except Exception:
            pass
    return quit_allowed, reason


class _WarmCOMWorker:
    """Dedicated lazy-started STA thread keeping a PowerPoint/WPS COM shell warm with idle sleep & timeout breaker."""

    def __init__(
        self,
        backend_name: str,
        prog_id: str,
        proc_name: str,
        idle_timeout_sec: float = DEFAULT_IDLE_TIMEOUT_SEC,
        job_timeout_sec: float = DEFAULT_JOB_TIMEOUT_SEC,
        acquire_fn: Callable[[str, str], tuple[Any, bool, int | None]] | None = None,
        export_fn: Callable[..., RenderResult] | None = None,
        get_app_pid_fn: Callable[[Any], int | None] | None = None,
    ) -> None:
        self.backend_name = backend_name
        self.prog_id = prog_id
        self.proc_name = proc_name
        self.idle_timeout_sec = max(0.05, float(idle_timeout_sec))
        self.job_timeout_sec = max(0.1, float(job_timeout_sec))
        self._acquire_fn = acquire_fn or _acquire_com_app
        self._export_fn = export_fn or _export_single_pres
        self._get_app_pid_fn = get_app_pid_fn

        self._lock = threading.Lock()
        self._queue: queue.Queue[
            tuple[Sequence[tuple[str | Path, str | Path, Sequence[int] | None]], int, int, Future[list[RenderResult]]] | None
        ] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._poisoned = False

        # Observable runtime diagnostics (used by tests & live verification)
        self.active_app: Any = None
        self.launched_by_us: bool = False
        self.launched_pid: int | None = None
        self.last_quit_result: tuple[bool, str] | None = None
        self.last_used_at: float = 0.0
        self.sleep_count: int = 0

    def is_alive(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive() and not self._poisoned

    def _ensure_thread_locked(self) -> None:
        if self._poisoned or self._thread is None or not self._thread.is_alive():
            self._queue = queue.Queue()
            self._poisoned = False
            self._thread = threading.Thread(
                target=self._sta_loop,
                name=f"hs-com-sta-{self.backend_name}",
                daemon=True,
            )
            self._thread.start()

    def _sta_loop(self) -> None:
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        app: Any = None
        launched_by_us = False
        launched_pid: int | None = None
        try:
            while True:
                try:
                    item = self._queue.get(timeout=self.idle_timeout_sec)
                except queue.Empty:
                    # Idle timeout -> safely quit only if all 3 locks pass, then go dormant
                    if app is not None:
                        self.last_quit_result = _release_com_app(
                            app,
                            launched_by_us,
                            launched_pid,
                            get_app_pid=self._get_app_pid_fn,
                            proc_name=self.proc_name,
                        )
                        app = None
                        self.active_app = None
                        self.launched_by_us = False
                        self.launched_pid = None
                        launched_by_us = False
                        launched_pid = None
                        self.sleep_count += 1
                        gc.collect()
                    # Exit STA thread when idle; next submit() will lazily respawn it
                    with self._lock:
                        if self._queue.empty():
                            self._thread = None
                            break
                    continue

                if item is None:
                    break

                jobs, width, height, fut = item
                if fut.set_running_or_notify_cancel():
                    try:
                        if app is None:
                            app, launched_by_us, launched_pid = self._acquire_fn(self.prog_id, self.proc_name)
                            self.active_app = app
                            self.launched_by_us = launched_by_us
                            self.launched_pid = launched_pid
                        else:
                            # Verify warm COM proxy is still responsive before reusing
                            try:
                                _ = app.Presentations.Count
                            except Exception:
                                app, launched_by_us, launched_pid = self._acquire_fn(self.prog_id, self.proc_name)
                                self.active_app = app
                                self.launched_by_us = launched_by_us
                                self.launched_pid = launched_pid

                        results: list[RenderResult] = []
                        for pptx_path, out_dir, slides in jobs:
                            results.append(
                                self._export_fn(
                                    app=app,
                                    backend_name=self.backend_name,
                                    pptx_path=pptx_path,
                                    out_dir=out_dir,
                                    slides=slides,
                                    width=width,
                                    height=height,
                                )
                            )
                        self.last_used_at = time.monotonic()
                        fut.set_result(results)
                    except BaseException as exc:
                        fut.set_exception(exc)
        finally:
            if app is not None:
                self.last_quit_result = _release_com_app(
                    app,
                    launched_by_us,
                    launched_pid,
                    get_app_pid=self._get_app_pid_fn,
                    proc_name=self.proc_name,
                )
                app = None
                self.active_app = None
                self.launched_by_us = False
                self.launched_pid = None
            gc.collect()
            pythoncom.CoUninitialize()

    def submit(
        self,
        jobs: Sequence[tuple[str | Path, str | Path, Sequence[int] | None]],
        width: int = 1920,
        height: int = 1080,
    ) -> list[RenderResult]:
        fut: Future[list[RenderResult]] = Future()
        with self._lock:
            self._ensure_thread_locked()
            self._queue.put((jobs, width, height, fut))
        try:
            return fut.result(timeout=self.job_timeout_sec)
        except (TimeoutError, FuturesTimeoutError) as exc:
            # Circuit breaker: abandon hung STA thread so the next render spins up a fresh worker
            with self._lock:
                self._poisoned = True
                self._thread = None
                self.active_app = None
            raise TimeoutError(
                f"COM render job exceeded {self.job_timeout_sec:.1f}s timeout; STA worker recycled."
            ) from exc

    def shutdown(self, join_timeout: float = 5.0) -> None:
        with self._lock:
            t = self._thread
            if t is None or not t.is_alive():
                self._thread = None
                return
            self._queue.put(None)
        t.join(timeout=join_timeout)
        with self._lock:
            if self._thread is t:
                self._thread = None


_WARM_WORKERS_LOCK = threading.Lock()
_WARM_WORKERS: dict[tuple[str, str, str], _WarmCOMWorker] = {}


def _get_warm_worker(
    backend_name: str,
    prog_id: str,
    proc_name: str,
    idle_timeout_sec: float,
    job_timeout_sec: float,
) -> _WarmCOMWorker:
    key = (backend_name, prog_id, proc_name)
    with _WARM_WORKERS_LOCK:
        worker = _WARM_WORKERS.get(key)
        if worker is None or worker._poisoned:
            worker = _WarmCOMWorker(
                backend_name=backend_name,
                prog_id=prog_id,
                proc_name=proc_name,
                idle_timeout_sec=idle_timeout_sec,
                job_timeout_sec=job_timeout_sec,
            )
            _WARM_WORKERS[key] = worker
        else:
            worker.idle_timeout_sec = max(0.05, float(idle_timeout_sec))
            worker.job_timeout_sec = max(0.1, float(job_timeout_sec))
        return worker


def shutdown_warm_com_workers() -> None:
    """Safely drain and quit any warm COM STA workers owned by this process."""
    with _WARM_WORKERS_LOCK:
        workers = list(_WARM_WORKERS.values())
        _WARM_WORKERS.clear()
    for w in workers:
        w.shutdown()


atexit.register(shutdown_warm_com_workers)


class PowerPointCOMRenderer(Renderer):
    """Windows-native PowerPoint/WPS COM renderer supporting warm STA keep-alive and temp-copy zero-lock."""

    name = "com"

    def __init__(
        self,
        preferred_prog_id: str | None = None,
        keep_alive: bool = False,
        idle_timeout_sec: float | None = None,
        job_timeout_sec: float | None = None,
    ) -> None:
        self._preferred_prog_id = preferred_prog_id
        self._keep_alive = keep_alive
        env_idle = os.environ.get("HARNESS_SLIDE_COM_IDLE_TIMEOUT_SEC")
        self._idle_timeout_sec = (
            float(idle_timeout_sec)
            if idle_timeout_sec is not None
            else (float(env_idle) if env_idle else DEFAULT_IDLE_TIMEOUT_SEC)
        )
        env_job = os.environ.get("HARNESS_SLIDE_COM_JOB_TIMEOUT_SEC")
        self._job_timeout_sec = (
            float(job_timeout_sec)
            if job_timeout_sec is not None
            else (float(env_job) if env_job else DEFAULT_JOB_TIMEOUT_SEC)
        )

    def _detect_candidate(self) -> tuple[str, str, str] | None:
        if sys.platform != "win32":
            return None
        if self._preferred_prog_id:
            for backend_name, prog_id, proc_name in _COM_CANDIDATES:
                if prog_id.lower() == self._preferred_prog_id.lower() and _prog_id_registered(prog_id):
                    return backend_name, prog_id, proc_name
            return None
        for candidate in _COM_CANDIDATES:
            if _prog_id_registered(candidate[1]):
                return candidate
        return None

    def is_available(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import pythoncom  # noqa: F401
            import win32com.client  # noqa: F401
        except ImportError:
            return False
        return self._detect_candidate() is not None

    def detected_backend_name(self) -> str | None:
        cand = self._detect_candidate()
        return cand[0] if cand else None

    def get_warm_worker(self) -> _WarmCOMWorker | None:
        if not self._keep_alive:
            return None
        cand = self._detect_candidate()
        if cand is None:
            return None
        return _get_warm_worker(*cand, idle_timeout_sec=self._idle_timeout_sec, job_timeout_sec=self._job_timeout_sec)

    def render_batch(
        self,
        jobs: Sequence[tuple[str | Path, str | Path, Sequence[int] | None]],
        width: int = 1920,
        height: int = 1080,
    ) -> list[RenderResult]:
        """Render one or more presentations via dedicated STA worker (warm or single-shot)."""
        if not jobs:
            return []
        if sys.platform != "win32":
            raise RuntimeError("PowerPointCOMRenderer is only available on Windows.")

        candidate = self._detect_candidate()
        if candidate is None:
            raise RuntimeError(
                "Neither Microsoft PowerPoint (PowerPoint.Application) nor WPS (kwpp.Application) COM is registered."
            )
        backend_name, prog_id, proc_name = candidate

        if self._keep_alive:
            worker = _get_warm_worker(
                backend_name=backend_name,
                prog_id=prog_id,
                proc_name=proc_name,
                idle_timeout_sec=self._idle_timeout_sec,
                job_timeout_sec=self._job_timeout_sec,
            )
            return worker.submit(jobs, width=width, height=height)

        # Single-use STA thread with timeout circuit breaker & 3-lock teardown
        single_worker = _WarmCOMWorker(
            backend_name=backend_name,
            prog_id=prog_id,
            proc_name=proc_name,
            idle_timeout_sec=self._idle_timeout_sec,
            job_timeout_sec=self._job_timeout_sec,
        )
        try:
            return single_worker.submit(jobs, width=width, height=height)
        finally:
            single_worker.shutdown()

    def render_slides(
        self,
        pptx_path: str | Path,
        out_dir: str | Path,
        slides: Sequence[int] | None = None,
        width: int = 1920,
        height: int = 1080,
    ) -> RenderResult:
        return self.render_batch([(pptx_path, out_dir, slides)], width=width, height=height)[0]
