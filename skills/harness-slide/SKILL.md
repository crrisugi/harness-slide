---
name: harness-slide
description: High-fidelity .pptx visual preview, cross-version pixel/text diff, static layout linting, and native MCP App side-pane review workflow. Use when creating, editing, verifying, or comparing PowerPoint (.pptx) decks or build scripts. Do not use for plain text extraction or general Q&A that requires no visual inspection or file changes. 常见触发：PPT 预览、审片、排版核对、版本对比。
license: MIT
---

# harness-slide Visual Review & Zero-Drift Workflow

Operate `harness-slide` as a generation-agnostic verification layer for `.pptx` decks. The agent owns content logic and objective layout constraints (zero out-of-bounds, zero unintended overlap/occlusion, zero pixel drift on untouched slides); visual aesthetics and final annotation closure (`resolved`) belong strictly to the human reviewer. Keep all state and render caches in temp or plugin data directories—never write them into the user's workspace.

## Workflow

1. **Open & Freeze Baseline**: When working on an existing `.pptx` not yet published to the side pane, call `publish_slides(pptx_path=...)` first to auto-freeze the Round-0 baseline, sync it to any open **Slide Review** side pane, and read the deck ledger. When creating a new `.pptx` from scratch, generate and silently lint the initial draft before calling `publish_slides(..., publish=True)` for the first time.
2. **Pre-Edit Dual Check & Alignment**: Before editing a `.pptx` or re-running a build script, call `check_pre_edit_status`. If `external_edits.detected` is true, stop immediately and report the affected slides and shapes instead of overwriting manual edits. If unmentioned `open` annotations exist or the request involves broad structural changes, align briefly with the user against the side-pane view; if the user submitted annotations or gave explicit instructions, execute directly without asking for confirmation. Never insert meta-commentary (e.g., "See Slide X") into slide copy.
3. **Silent Self-Check Convergence**: During intermediate edits and fixes, run `verify_slides` (or `harness-slide sync --json` in CLI-only hosts) silently—never refresh the side pane until converged. Fix any `unexpected_drift_slides` and inspect `lint_issues` as advisory geometric signals for the agent: resolve true hard defects (`error` such as occluded text or severe out-of-bounds) and evaluate heuristic `warning` hints in context rather than blindly overriding intentional visual design (`verify_all=True` after master/shared-style edits; `ignore_footer=True` when slide insertions/deletions shift page numbers).
4. **Mark Addressed & Single In-Place Publish**: Once converged, mark handled annotations via `resolve_review_annotations(..., status="addressed")` (never `"resolved"`), call `publish_slides(..., publish=True)` once so any open **Slide Review** side pane updates in real time, and reply with a 2–3 line summary of changed slides and items awaiting human verification (if `publish_slides` returns an `openHint`, include that one-line hint; otherwise omit it).

## Stop Boundaries

- **No Render Backend**: If the host lacks an available rendering backend (PowerPoint COM or LibreOffice+PDFium), stop immediately and report the missing backend—never silently degrade.
- **Non-Convergence Cap**: If the same slide fails to converge or keeps drifting across 2 consecutive `verify_slides` rounds, stop blind edits and report the root cause.
