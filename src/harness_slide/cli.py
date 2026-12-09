"""CLI entrypoint for harness-slide (doctor / lint / preview / diff / freeze / sync / mcp)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from harness_slide import __version__
from harness_slide.align import align_decks
from harness_slide.bundle import write_diff_bundle, write_preview_bundle
from harness_slide.extract import extract_deck_snapshot
from harness_slide.lint import filter_new_lint_issues, lint_deck
from harness_slide.models import FOOTER_IGNORE_REGION, DiffReport, IgnoreRegion
from harness_slide.pixel_diff import classify_shape_changes, compute_pixel_diff, parse_ignore_region
from harness_slide.render import get_renderer
from harness_slide.render.fonts import audit_deck_fonts
from harness_slide.render.libreoffice import LibreOfficeRenderer, find_soffice_binary, get_soffice_version
from harness_slide.render.powerpoint_com import PowerPointCOMRenderer
from harness_slide.state import (
    default_state_dir,
    detect_external_edits,
    freeze_deck,
    get_open_annotations,
    sync_deck,
)


def _parse_slide_list(raw: str | None) -> list[int]:
    if not raw:
        return []
    result: list[int] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            lo_s, hi_s = token.split("-", 1)
            lo, hi = int(lo_s.strip()), int(hi_s.strip())
            result.extend(range(min(lo, hi), max(lo, hi) + 1))
        else:
            result.append(int(token))
    return sorted(set(result))


def _collect_ignore_regions(args: argparse.Namespace) -> list[IgnoreRegion]:
    regions: list[IgnoreRegion] = []
    if getattr(args, "ignore_footer", False):
        regions.append(FOOTER_IGNORE_REGION)
    for reg_spec in getattr(args, "ignore_region", None) or []:
        regions.append(parse_ignore_region(reg_spec))
    return regions


def _default_out_dir(prefix: str) -> Path:
    base = Path(tempfile.gettempdir()) / "harness-slide"
    base.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = base / f"{prefix}_{ts}"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _cmd_doctor(args: argparse.Namespace) -> int:
    com = PowerPointCOMRenderer()
    com_avail = com.is_available()
    com_name = com.detected_backend_name() if com_avail else None

    soffice_bin = find_soffice_binary()
    soffice_ver = get_soffice_version(soffice_bin) if soffice_bin else None
    lo = LibreOfficeRenderer(soffice_bin)
    lo_avail = lo.is_available()

    try:
        import pypdfium2

        pdfium_ver = getattr(pypdfium2, "__version__", "installed")
    except ImportError:
        pdfium_ver = None

    recommended = "com" if com_avail else ("libreoffice" if lo_avail else "none")
    font_audit = None
    if args.deck:
        deck_path = Path(args.deck).resolve()
        if not deck_path.exists():
            print(f"[harness-slide] File not found: {deck_path}", file=sys.stderr)
            return 1
        font_audit = audit_deck_fonts(deck_path)

    install_hint = (
        None
        if recommended != "none"
        else (
            "No supported rendering backend installed (no approximate draft fallback). "
            "On Windows, install Microsoft PowerPoint (or WPS Presentation) + pywin32; "
            "on macOS/Linux, install LibreOffice (soffice) + pypdfium2."
        )
    )

    payload = {
        "command": "doctor",
        "version": __version__,
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "recommended_backend": recommended,
        "install_hint": install_hint,
        "backends": {
            "com": {"available": com_avail, "detected": com_name},
            "libreoffice": {
                "available": lo_avail,
                "binary": str(soffice_bin) if soffice_bin else None,
                "version": soffice_ver,
                "pypdfium2": pdfium_ver,
            },
        },
        "font_audit": font_audit.to_dict() if font_audit else None,
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[harness-slide] Doctor v{__version__} ({sys.platform}, Python {payload['python']})")
        print(f"  - Recommended backend: {recommended}")
        print(f"  - Windows COM (PowerPoint/WPS): {'OK (' + str(com_name) + ')' if com_avail else 'unavailable'}")
        lo_desc = f"OK ({soffice_ver or soffice_bin})" if lo_avail else "unavailable"
        print(f"  - LibreOffice + pypdfium2: {lo_desc}")
        if install_hint:
            print(f"  [error] {install_hint}", file=sys.stderr)
        if font_audit:
            print(
                f"  - Font audit ({Path(font_audit.pptx_path).name}): "
                f"{len(font_audit.installed_fonts_matched)}/{len(font_audit.referenced_fonts)} matched, "
                f"{len(font_audit.missing_fonts)} missing"
            )
            if font_audit.missing_fonts:
                print(f"    [warn] Missing fonts (risk of line-wrap drift): {', '.join(font_audit.missing_fonts)}")
    return 0 if recommended != "none" else 2


def _cmd_preview(args: argparse.Namespace) -> int:
    pptx_path = Path(args.deck).resolve()
    if not pptx_path.exists():
        print(f"[harness-slide] File not found: {pptx_path}", file=sys.stderr)
        return 1

    out_dir = Path(args.out_dir).resolve() if args.out_dir else _default_out_dir("preview")
    out_dir.mkdir(parents=True, exist_ok=True)

    deck = extract_deck_snapshot(pptx_path, script_path=args.script)
    lint_issues = lint_deck(pptx_path, deck=deck) if args.lint else []

    backend_used = "none"
    rendered_slides: list[int] = []
    if args.render:
        renderer = get_renderer(args.backend)
        png_dir = out_dir / "_render"
        res = renderer.render_slides(pptx_path, png_dir)
        rendered_slides = sorted(res.exported_paths.keys())
        backend_used = res.backend

    artifacts = write_preview_bundle(
        deck=deck,
        out_dir=out_dir,
        write_json=True,
        lint_issues=lint_issues,
    )

    if args.json:
        print(
            json.dumps(
                {
                    "command": "preview",
                    "pptx": str(pptx_path),
                    "slide_count": deck.slide_count,
                    "backend": backend_used,
                    "rendered_slides": rendered_slides,
                    "lint_count": len(lint_issues),
                    "lint_issues": [i.to_dict() for i in lint_issues],
                    "artifacts": {k: str(v) for k, v in artifacts.items()},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        lint_note = f", {len(lint_issues)} lint issue(s)" if args.lint else ""
        print(f"[harness-slide] Previewed {deck.slide_count} slides ({backend_used}{lint_note})")
        for key, path in artifacts.items():
            print(f"  - {key}: {path}")
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    deck_path = Path(args.deck).resolve()
    if not deck_path.exists():
        print(f"[harness-slide] File not found: {deck_path}", file=sys.stderr)
        return 1

    cur_deck = extract_deck_snapshot(deck_path)
    cur_issues = lint_deck(deck_path, deck=cur_deck)

    mode = "full"
    if args.baseline:
        base_path = Path(args.baseline).resolve()
        if not base_path.exists():
            print(f"[harness-slide] Baseline not found: {base_path}", file=sys.stderr)
            return 1
        base_deck = extract_deck_snapshot(base_path)
        base_issues = lint_deck(base_path, deck=base_deck)
        alignments = align_decks(base_deck, cur_deck)
        issues = filter_new_lint_issues(base_issues, cur_issues, alignments=alignments)
        mode = "incremental"
    else:
        issues = cur_issues

    err_count = sum(1 for i in issues if i.severity == "error")
    warn_count = sum(1 for i in issues if i.severity == "warning")

    exit_code = 0
    if args.fail_on == "error" and err_count > 0:
        exit_code = 2
    elif args.fail_on == "warning" and (err_count > 0 or warn_count > 0):
        exit_code = 2

    if args.json:
        print(
            json.dumps(
                {
                    "command": "lint",
                    "mode": mode,
                    "pptx": str(deck_path),
                    "slide_count": cur_deck.slide_count,
                    "error_count": err_count,
                    "warning_count": warn_count,
                    "exit_code": exit_code,
                    "issues": [i.to_dict() for i in issues],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            f"[harness-slide] Lint ({mode}, {cur_deck.slide_count} slides): "
            f"{err_count} error(s), {warn_count} warning(s)"
        )
        for iss in issues:
            print(f"  - P{iss.slide_index:02d} [{iss.severity.upper()}] {iss.rule}: {iss.message}")
    return exit_code


def _cmd_diff(args: argparse.Namespace) -> int:
    before_path = Path(args.before).resolve()
    after_path = Path(args.after).resolve()
    for p in (before_path, after_path):
        if not p.exists():
            print(f"[harness-slide] File not found: {p}", file=sys.stderr)
            return 1

    expect_only = _parse_slide_list(args.expect_only)
    ignore_regions = _collect_ignore_regions(args)

    out_dir = Path(args.out_dir).resolve() if args.out_dir else _default_out_dir("diff")
    out_dir.mkdir(parents=True, exist_ok=True)

    before_deck = extract_deck_snapshot(before_path)
    after_deck = extract_deck_snapshot(after_path, script_path=args.script)
    alignments = align_decks(before_deck, after_deck)

    # Reuse a single COM instance across before & after decks to halve diff latency
    renderer = get_renderer(args.backend)
    before_render, after_render = renderer.render_batch(
        [
            (before_path, out_dir / "_render_before", None),
            (after_path, out_dir / "_render_after", None),
        ]
    )

    for a in alignments:
        if a.before_index is not None and a.after_index is not None:
            b_png = before_render.exported_paths.get(a.before_index)
            a_png = after_render.exported_paths.get(a.after_index)
            if b_png and a_png and b_png.exists() and a_png.exists():
                px = compute_pixel_diff(
                    b_png,
                    a_png,
                    tolerance=args.tolerance,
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

    # Evaluate --expect-only zero-drift guard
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

    lint_issues = []
    if args.lint:
        base_issues = lint_deck(before_path, deck=before_deck)
        cur_issues = lint_deck(after_path, deck=after_deck)
        lint_issues = filter_new_lint_issues(base_issues, cur_issues, alignments=alignments)

    report = DiffReport(
        before_path=str(before_path),
        after_path=str(after_path),
        before_count=before_deck.slide_count,
        after_count=after_deck.slide_count,
        backend_used=after_render.backend,
        ignored_regions=ignore_regions,
        expect_only=expect_only,
        unexpected_drift_slides=unexpected_drift,
        exit_code=exit_code,
        alignments=alignments,
        lint_issues=lint_issues,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )

    artifacts = write_diff_bundle(
        report=report,
        out_dir=out_dir,
    )

    if args.json:
        out_payload = report.to_dict()
        out_payload["artifacts"] = {k: str(v) for k, v in artifacts.items()}
        print(json.dumps(out_payload, ensure_ascii=False, indent=2))
    else:
        s = report.summary
        print(
            f"[harness-slide] Diff complete ({report.backend_used}): "
            f"{s['modified']} modified, {s['added']} added, {s['removed']} removed, "
            f"{s['moved']} moved, {s['unchanged']} unchanged"
        )
        if args.lint:
            print(f"  - new lint issues: {len(lint_issues)}")
        for key, path in artifacts.items():
            print(f"  - {key}: {path}")
        if unexpected_drift:
            drift_str = ", ".join(f"P{i:02d}" for i in unexpected_drift)
            print(
                f"[harness-slide] ZERO-DRIFT VIOLATION (--expect-only {args.expect_only}): "
                f"unexpected changes detected on {drift_str}",
                file=sys.stderr,
            )

    return exit_code


def _cmd_freeze(args: argparse.Namespace) -> int:
    res = freeze_deck(
        pptx_path=args.deck,
        state_dir=args.state_dir,
        backend=args.backend,
        script_path=args.script,
    )
    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"[harness-slide] Frozen baseline ({res.slide_count} slides, {res.backend})")
        print(f"  - state_dir: {res.state_dir}")
        print(f"  - hash: {res.baseline_hash[:16]}")
        if res.missing_fonts:
            print(
                f"  [warn] Missing host font(s) (risk of line-wrap drift): {', '.join(res.missing_fonts)}",
                file=sys.stderr,
            )
    return 0


def _cmd_sync(args: argparse.Namespace) -> int:
    if args.check_external_edits:
        sdir = Path(args.state_dir).resolve() if args.state_dir else default_state_dir(args.deck)
        ext = detect_external_edits(
            args.deck,
            state_dir=sdir,
            expected_slide_count=args.expected_slide_count,
        )
        open_anns = get_open_annotations(sdir)
        payload = {
            "command": "sync",
            "mode": "check_external_edits",
            "state_dir": str(sdir),
            "external_edits": ext.to_dict(),
            "open_annotations_count": len(open_anns),
            "open_annotations": [a.to_dict() for a in open_anns],
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            if ext.detected:
                print(
                    f"[harness-slide] EXTERNAL EDIT / STATE DRIFT DETECTED ({ext.reason}, "
                    f"slides {ext.expected_slide_count} -> {ext.actual_slide_count})",
                    file=sys.stderr,
                )
                for es in ext.edited_slides:
                    idx_label = f"P{es.after_index:02d}" if es.after_index else f"DEL P{es.before_index:02d}"
                    cats = ", ".join(es.change_categories) or es.status
                    print(f"  - {idx_label} ({es.title}): {cats}", file=sys.stderr)
            else:
                print(f"[harness-slide] Disk state matches {ext.reference_label} ({ext.actual_slide_count} slides).")
            if open_anns:
                print(f"  - Open review annotations: {len(open_anns)}")
        return 2 if ext.detected else 0

    slides = _parse_slide_list(args.slides) or None
    expect_only = _parse_slide_list(args.expect_only)
    ignore_regions = _collect_ignore_regions(args)

    res = sync_deck(
        pptx_path=args.deck,
        state_dir=args.state_dir,
        out_dir=args.out_dir,
        slides=slides,
        expect_only=expect_only,
        verify_all=args.verify_all,
        ignore_regions=ignore_regions,
        tolerance=args.tolerance,
        compare=args.compare,
        publish=args.publish,
        enable_lint=args.lint,
        script_path=args.script,
        backend=args.backend,
    )

    if args.json:
        payload = res.report.to_dict()
        payload["state_dir"] = str(res.state_dir)
        payload["rendered_slides"] = res.rendered_slides
        payload["compare_mode"] = res.compare_mode
        payload["published"] = res.published
        payload["publish_count"] = res.publish_count
        payload["warnings"] = res.warnings
        payload["artifacts"] = {k: str(v) for k, v in res.artifacts.items()}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        s = res.report.summary
        pub_tag = f" [PUBLISHED #{res.publish_count}]" if res.published else ""
        print(
            f"[harness-slide] Sync ({res.compare_mode}, rendered {len(res.rendered_slides)} slide(s)){pub_tag}: "
            f"{s['modified']} modified, {s['added']} added, {s['removed']} removed, "
            f"{s['moved']} moved, {s['unchanged']} unchanged"
        )
        for w in res.warnings:
            print(f"  [warn] {w}", file=sys.stderr)
        if args.lint:
            print(f"  - new lint issues: {len(res.report.lint_issues)}")
        for key, path in res.artifacts.items():
            print(f"  - {key}: {path}")
        if res.report.unexpected_drift_slides:
            drift_str = ", ".join(f"P{i:02d}" for i in res.report.unexpected_drift_slides)
            print(
                f"[harness-slide] ZERO-DRIFT VIOLATION (--expect-only {args.expect_only}): "
                f"unexpected changes detected on {drift_str}",
                file=sys.stderr,
            )
    return res.report.exit_code


def _cmd_mcp(args: argparse.Namespace) -> int:
    from harness_slide.mcp_server import main as mcp_main

    mcp_argv: list[str] = []
    if args.data_dir:
        mcp_argv.extend(["--data-dir", args.data_dir])
    mcp_main(mcp_argv)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness-slide",
        description="Fidelity .pptx preview, cross-version visual/text diff, static layout linting, and zero-drift review toolkit.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # doctor
    p_doc = sub.add_parser("doctor", help="Inspect available rendering backends and audit .pptx font availability.")
    p_doc.add_argument("deck", nargs="?", default=None, help="Optional .pptx file to audit referenced fonts against host.")
    p_doc.add_argument("--json", action="store_true", help="Print structured JSON diagnostics to stdout.")
    p_doc.set_defaults(func=_cmd_doctor)

    # preview
    p_prev = sub.add_parser("preview", help="Extract reading-order deck_ledger.md and structured preview_report.json.")
    p_prev.add_argument("deck", help="Path to the .pptx file.")
    p_prev.add_argument("-o", "--out-dir", dest="out_dir", default=None, help="Output directory.")
    p_prev.add_argument("--script", default=None, help="Optional Python build script for AST line mapping.")
    p_prev.add_argument("--backend", choices=["auto", "com", "libreoffice"], default="auto")
    p_prev.add_argument("--render", action="store_true", help="Also render slide PNGs into <out_dir>/_render.")
    p_prev.add_argument("--lint", action="store_true", help="Run deterministic static layout audit.")
    p_prev.add_argument("--json", action="store_true", help="Print structured JSON summary to stdout.")
    p_prev.set_defaults(func=_cmd_preview)

    # lint
    p_lint = sub.add_parser("lint", help="Run fast deterministic static layout & typography checks without rendering.")
    p_lint.add_argument("deck", help="Path to the .pptx file.")
    p_lint.add_argument("--baseline", default=None, help="Optional baseline .pptx to report only new/worsened issues.")
    p_lint.add_argument("--fail-on", choices=["none", "error", "warning"], default="none", help="Exit 2 on matching severity.")
    p_lint.add_argument("--json", action="store_true", help="Print structured JSON output to stdout.")
    p_lint.set_defaults(func=_cmd_lint)

    # diff
    p_diff = sub.add_parser("diff", help="Compare any two .pptx versions (visual + reading-order text + semantic diff).")
    p_diff.add_argument("before", help="Baseline .pptx file.")
    p_diff.add_argument("after", help="Updated .pptx file.")
    p_diff.add_argument("-o", "--out-dir", dest="out_dir", default=None, help="Output directory.")
    p_diff.add_argument("--script", default=None, help="Optional Python build script for AST line mapping.")
    p_diff.add_argument("--backend", choices=["auto", "com", "libreoffice"], default="auto")
    p_diff.add_argument(
        "--expect-only",
        dest="expect_only",
        default=None,
        help="Comma-separated 1-based slide indices expected to change (e.g. '7,8' or '3-5'). Exits 2 on unexpected drift.",
    )
    p_diff.add_argument(
        "--ignore-footer",
        action="store_true",
        help="Mask bottom footer/page-number strip (y >= 0.92) during pixel diff to avoid false drift after slide inserts.",
    )
    p_diff.add_argument(
        "--ignore-region",
        action="append",
        default=[],
        help="Normalized pixel ignore region 'x,y,w,h' (0..1). Repeatable.",
    )
    p_diff.add_argument("--tolerance", type=int, default=4, help="Anti-aliasing RGB channel diff tolerance (default: 4).")
    p_diff.add_argument("--lint", action="store_true", help="Include newly introduced static layout lint issues.")
    p_diff.add_argument("--json", action="store_true", help="Print structured JSON report to stdout.")
    p_diff.set_defaults(func=_cmd_diff)

    # freeze
    p_freeze = sub.add_parser("freeze", help="Freeze current .pptx as baseline snapshot + render cache for incremental sync.")
    p_freeze.add_argument("deck", help="Path to the .pptx file.")
    p_freeze.add_argument("--state-dir", dest="state_dir", default=None, help="State directory (defaults to system temp).")
    p_freeze.add_argument("--backend", choices=["auto", "com", "libreoffice"], default="auto")
    p_freeze.add_argument("--script", default=None, help="Optional Python build script for AST line mapping.")
    p_freeze.add_argument("--json", action="store_true", help="Print structured JSON summary to stdout.")
    p_freeze.set_defaults(func=_cmd_freeze)

    # sync
    p_sync = sub.add_parser("sync", help="Incrementally re-render & diff updated .pptx against frozen baseline or last publish.")
    p_sync.add_argument("deck", help="Path to the updated .pptx file.")
    p_sync.add_argument("--state-dir", dest="state_dir", default=None, help="State directory used by freeze.")
    p_sync.add_argument("-o", "--out-dir", dest="out_dir", default=None, help="Output directory for JSON/Markdown reports.")
    p_sync.add_argument("--slides", default=None, help="Comma-separated 1-based slides to incrementally re-render (e.g. '7,8').")
    p_sync.add_argument("--expect-only", dest="expect_only", default=None, help="Zero-drift guard slide list; exits 2 on unexpected drift.")
    p_sync.add_argument("--verify-all", action="store_true", help="Force full-deck re-render for complete pixel zero-drift check.")
    p_sync.add_argument("--ignore-footer", action="store_true", help="Mask bottom footer strip (y >= 0.92) during pixel diff.")
    p_sync.add_argument("--ignore-region", action="append", default=[], help="Normalized pixel ignore region 'x,y,w,h'.")
    p_sync.add_argument("--tolerance", type=int, default=4, help="Anti-aliasing RGB channel diff tolerance (default: 4).")
    p_sync.add_argument("--compare", choices=["baseline", "prev", "both"], default="baseline", help="Comparison baseline mode.")
    p_sync.add_argument("--publish", action="store_true", help="Advance last-published baseline pointer after edits converge.")
    p_sync.add_argument(
        "--check-external-edits",
        dest="check_external_edits",
        action="store_true",
        help="Check whether disk .pptx was modified externally since last snapshot (exits 2 if changed).",
    )
    p_sync.add_argument(
        "--expected-slide-count",
        dest="expected_slide_count",
        type=int,
        default=None,
        help="Optional expected slide count for --check-external-edits.",
    )
    p_sync.add_argument("--lint", action="store_true", help="Include newly introduced static layout lint issues.")
    p_sync.add_argument("--script", default=None, help="Optional Python build script for AST line mapping.")
    p_sync.add_argument("--backend", choices=["auto", "com", "libreoffice"], default="auto")
    p_sync.add_argument("--json", action="store_true", help="Print structured JSON report to stdout.")
    p_sync.set_defaults(func=_cmd_sync)

    # mcp
    p_mcp = sub.add_parser("mcp", help="Run the harness-slide MCP App server over stdio.")
    p_mcp.add_argument("--data-dir", dest="data_dir", default=None, help="Persistent plugin data directory.")
    p_mcp.set_defaults(func=_cmd_mcp)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"[harness-slide] Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
