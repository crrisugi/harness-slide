"""Cross-platform font extraction from .pptx and host font availability auditing."""

from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness_slide.extract import validate_pptx_file

_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_FONT_TAGS = {
    f"{{{_A_NS}}}latin",
    f"{{{_A_NS}}}ea",
    f"{{{_A_NS}}}cs",
}

# Common cross-platform alias mapping (lowercase normalized)
_FONT_ALIASES: dict[str, set[str]] = {
    "microsoft yahei": {"microsoft yahei", "微软雅黑", "msyh"},
    "微软雅黑": {"microsoft yahei", "微软雅黑", "msyh"},
    "simhei": {"simhei", "黑体"},
    "simsun": {"simsun", "宋体"},
    "dengxian": {"dengxian", "等线"},
    "pingfang sc": {"pingfang sc", "pingfang", "苹方"},
    "arial": {"arial", "liberation sans"},
    "times new roman": {"times new roman", "liberation serif"},
    "calibri": {"calibri", "carlito"},
    "cambria": {"cambria", "caladea"},
    "consolas": {"consolas", "inconsolata", "dejavu sans mono"},
}


@dataclass
class FontAuditResult:
    """Result of comparing fonts referenced in a .pptx against host-installed fonts."""

    pptx_path: str
    platform: str
    referenced_fonts: list[str] = field(default_factory=list)
    installed_fonts_matched: list[str] = field(default_factory=list)
    missing_fonts: list[str] = field(default_factory=list)
    host_font_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "pptx_path": self.pptx_path,
            "platform": self.platform,
            "referenced_fonts": self.referenced_fonts,
            "installed_fonts_matched": self.installed_fonts_matched,
            "missing_fonts": self.missing_fonts,
            "host_font_count": self.host_font_count,
        }


def _normalize_font_name(name: str) -> str:
    cleaned = re.sub(r"\s*\((?:TrueType|OpenType|All res)\)\s*$", "", name, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+(?:Regular|Bold|Italic|Light|Medium|Semibold|SemiBold|Heavy|Black|UI)$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[-_]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def extract_pptx_fonts(pptx_path: str | Path) -> list[str]:
    """Scan slide, layout, master, and theme XML inside a .pptx for referenced font families."""
    path = validate_pptx_file(pptx_path)
    fonts: set[str] = set()
    with zipfile.ZipFile(path, "r") as zf:
        for member in zf.namelist():
            if not member.endswith(".xml"):
                continue
            if not (
                member.startswith("ppt/slides/")
                or member.startswith("ppt/theme/")
                or member.startswith("ppt/slideLayouts/")
                or member.startswith("ppt/slideMasters/")
            ):
                continue
            try:
                root = ET.fromstring(zf.read(member))
            except Exception:
                continue
            for el in root.iter():
                if el.tag in _FONT_TAGS:
                    tf = (el.get("typeface") or "").strip()
                    if not tf or tf.startswith("+"):
                        # Skip theme placeholders like +mj-lt, +mn-ea
                        continue
                    fonts.add(tf)
    return sorted(fonts)


def discover_host_fonts() -> set[str]:
    """Discover normalized font family names installed on Windows, macOS, or Linux."""
    found: set[str] = set()

    if sys.platform == "win32":
        try:
            import winreg

            reg_locations = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
            ]
            for hive, subkey in reg_locations:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        idx = 0
                        while True:
                            try:
                                val_name, val_data, _ = winreg.EnumValue(key, idx)
                                idx += 1
                                for part in val_name.split("&"):
                                    norm = _normalize_font_name(part)
                                    if norm:
                                        found.add(norm)
                                if isinstance(val_data, str):
                                    stem = Path(val_data).stem.lower()
                                    if stem:
                                        found.add(stem)
                            except OSError:
                                break
                except OSError:
                    continue
        except ImportError:
            pass

        font_dirs = [
            Path(r"C:\Windows\Fonts"),
            Path.home() / "AppData/Local/Microsoft/Windows/Fonts",
        ]
        for fdir in font_dirs:
            if fdir.exists():
                for f in fdir.iterdir():
                    if f.suffix.lower() in (".ttf", ".otf", ".ttc"):
                        found.add(_normalize_font_name(f.stem))
        return found

    # macOS & Linux: try fontconfig `fc-list` first
    try:
        proc = subprocess.run(
            ["fc-list", ":", "family"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            for line in proc.stdout.splitlines():
                for part in line.split(","):
                    norm = _normalize_font_name(part)
                    if norm:
                        found.add(norm)
    except Exception:
        pass

    # Fallback filesystem scan (macOS / Linux)
    scan_dirs: list[Path] = []
    if sys.platform == "darwin":
        scan_dirs = [
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
            Path.home() / "Library/Fonts",
        ]
    else:
        scan_dirs = [
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local/share/fonts",
            Path.home() / ".fonts",
        ]

    for sdir in scan_dirs:
        if not sdir.exists():
            continue
        for f in sdir.rglob("*"):
            if f.suffix.lower() in (".ttf", ".otf", ".ttc"):
                found.add(_normalize_font_name(f.stem))
    return found


def audit_deck_fonts(pptx_path: str | Path, host_fonts: set[str] | None = None) -> FontAuditResult:
    """Compare all fonts referenced in a .pptx against installed host fonts."""
    path = Path(pptx_path).resolve()
    referenced = extract_pptx_fonts(path)
    installed = host_fonts if host_fonts is not None else discover_host_fonts()

    matched: list[str] = []
    missing: list[str] = []
    for font in referenced:
        norm = _normalize_font_name(font)
        candidates = _FONT_ALIASES.get(norm, {norm})
        is_present = any(
            cand in installed or any(cand in hf for hf in installed)
            for cand in candidates
            if cand
        )
        if is_present:
            matched.append(font)
        else:
            missing.append(font)

    return FontAuditResult(
        pptx_path=str(path),
        platform=sys.platform,
        referenced_fonts=referenced,
        installed_fonts_matched=matched,
        missing_fonts=missing,
        host_font_count=len(installed),
    )
