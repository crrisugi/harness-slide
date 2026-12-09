# harness-slide

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)

> **Language**: English | [简体中文](README.zh-CN.md)

**Fidelity `.pptx` preview, cross-version visual & reading-order text diff, static layout linting, external-edit guard, and native MCP App (`aux_pane`) review toolkit (`MCP App Plugin + CLI + Skill`) for AI Agent Harnesses** (Antigravity, Cursor, VS Code, Claude Desktop, Claude Code, Codex).

`harness-slide` is intentionally **decoupled from slide generation**. Whether a presentation was edited manually in PowerPoint/WPS or built by `python-pptx`, `pptxgenjs`, Anthropic's `pptx` skill, or any generator, `harness-slide` acts as the independent verification and visual review layer:

- **For Agents & CI (Silent Machine Signals)**: Structured `diff_report.json` with Pillow C-accelerated `diffBboxes`, OOXML-anchored semantic `change_categories` (`moved`, `resized`, `text_edited`, `style_changed`, `added`, `removed`), reading-order block/table/notes diffs, deterministic static layout lints, AST build-script mapping, pre-edit external-edit guards, and zero-drift exit codes (`exit code 2`).
- **For Humans (Native MCP App `aux_pane`)**: Distraction-free, zero-CDN `SEP-1865` side-pane workbench (`ui://harness-slide/workbench.html`) with on-demand **Lossless WebP** streaming, client-side **WebGL2 / Canvas2D real-time diff heatmaps**, 4 explicit comparison modes (`Stack | Flash | Curtain (⇄/⇅) | Diff Heatmap`), per-slide layout lint badges, **OOXML shape smart-snap + drag/resize annotations** persisted to `annotations.json` (with 3-state `open` / `addressed` / `resolved` review and optional rejection reasons), `updateModelContext` context pills, and one-click `sendMessage` feedback submission.

---

## Why `harness-slide`?

| Capability | `harness-slide` | Pure-JS IDE Viewers (`pptxjs`, `pptxdiff`) | Single-Deck Agent Skills (`anthropics/skills`, `PPTAgent`) | PDF Visual Differs (`diff-pdf`, `ooxml-cli`) |
| :--- | :---: | :---: | :---: | :---: |
| **True Office/LibreOffice rendering** (Win Warm STA COM + temp-copy zero-lock + LibreOffice fallback) | ✅ | ❌ Browser DOM approx. | LibreOffice only | LibreOffice / PDF only |
| **Cross-version slide alignment + semantic diff** (DP + move + `moved`/`resized`/`text_edited`/`style_changed`) | ✅ | Text/XML only | ❌ | ❌ 1:1 page index only |
| **Pixel zero-drift guard + external-edit protection** (`--expect-only`, `--ignore-footer`, `--check-external-edits`) | ✅ | ❌ | ❌ | Global threshold only |
| **Native MCP App `aux_pane` review** (Lossless WebP, WebGL2 heatmap, OOXML smart-snap annotations, `sendMessage`) | ✅ | JS-rendered only | ❌ Raw JPGs | ❌ |
| **Deterministic static layout lint** (out-of-bounds, overlap, Z-order occlusion, overflow) | ✅ | ❌ | Partial | ❌ |

---

## Installation & Plugin Setup

### Option A: Use as an Antigravity / MCP App Plugin
This repository includes root [`plugin.json`](plugin.json), [`mcp_config.json`](mcp_config.json), and [`skills/harness-slide/SKILL.md`](skills/harness-slide/SKILL.md). Link or copy this repo into `~/.gemini/config/plugins/harness-slide` (or point your MCP client to `uv run --directory <repo> harness-slide-mcp --data-dir <dir>`).

### Option B: CLI / Local Development
```bash
# Install CLI + MCP entrypoint globally via uv
uv tool install .

# Or develop locally (also installs dev dependencies)
uv sync --extra dev
uv run harness-slide --help
```

To rebuild the self-contained MCP App view (`ui/` → `src/harness_slide/templates/mcp_workbench.html`):
```bash
cd ui && npm install && npm run build
```

### Rendering Backends
- **Windows (Recommended)**: Automatically uses native Microsoft PowerPoint COM (`PowerPoint.Application`) or WPS Presentation (`kwpp.Application`) via a lazy dedicated STA worker with **temp-copy zero file locking**, **idle auto-sleep (10 min default)**, **4-lock safe quit** (PID + `Presentations.Count == 0` + `ProtectedViewWindows.Count == 0` + `Visible == 0`), and a **timeout circuit breaker**.
- **macOS / Linux (Cross-platform fallback)**: Automatically uses stateless per-invocation headless LibreOffice (`soffice` with isolated temp user profile and temp `.pptx` copy) + `pypdfium2` on-demand rasterization.
- *Note*: If neither Office/WPS nor LibreOffice is installed, `doctor` / renderers fail explicitly with setup instructions (no approximate draft renderer fallback).

Verify your environment and check for missing fonts in any `.pptx`:
```bash
harness-slide doctor path/to/deck.pptx
```

---

## Quick Start

Generate the built-in sanitized 2-version demo and inspect it via CLI:

```bash
uv run python examples/generate_demo_pair.py ./scratch_demo

# 1. Single-deck structure ledger + static layout lint
uv run harness-slide preview ./scratch_demo/v1.pptx -o ./scratch_demo/preview --lint --json

# 2. Arbitrary 2-version visual + semantic diff with footer mask & zero-drift assertion
uv run harness-slide diff ./scratch_demo/v1.pptx ./scratch_demo/v2.pptx \
  -o ./scratch_demo/diff --expect-only 2,3 --ignore-footer --lint --json
```

---

## Iterative Dual-Baseline Workflow (`freeze` + `sync` + MCP App)

```bash
# Step 1: Freeze initial baseline before editing (defaults to system temp dir, keeping workspace clean)
harness-slide freeze deck.pptx --state-dir /tmp/hs_state

# Step 2a: Silently check open annotations & external disk edits before editing (exit code 2 on external edits)
harness-slide sync deck.pptx --state-dir /tmp/hs_state --check-external-edits --json

# Step 2b: Silent Agent self-check loop (machine JSON only, never spams the side pane)
harness-slide sync deck.pptx --state-dir /tmp/hs_state \
  --slides 7,8 --expect-only 7,8 --lint --json

# Step 3: After convergence, call MCP tool `open_workbench(pptx_path=..., publish=True)` (or advance prev_published via CLI)
# The sole `aux_pane` updates in-place with `vs Baseline` / `vs Prev Round` switching & 3-state annotation acceptance
```

---

## CLI & MCP Tool Reference

### CLI (Agent Silent Self-Check & CI)

| Command | Purpose | Key Flags |
| :--- | :--- | :--- |
| `harness-slide doctor [deck.pptx]` | Probe COM / LibreOffice backends and audit missing host fonts | `--json` |
| `harness-slide preview <deck.pptx>` | Extract reading-order `deck_ledger.md` and `preview_report.json` | `-o`, `--script`, `--backend`, `--render`, `--lint`, `--json` |
| `harness-slide diff <before> <after>` | Align & diff two `.pptx` files (Pillow C `crop+getbbox` + OOXML semantic diff) | `--expect-only`, `--ignore-footer`, `--ignore-region x,y,w,h`, `--lint`, `--json` |
| `harness-slide lint <deck.pptx>` | Millisecond deterministic layout audit (no renderer required) | `--baseline <before.pptx>`, `--fail-on error\|warning`, `--json` |
| `harness-slide freeze <deck.pptx>` | Freeze baseline `.pptx` + render cache into temp/scratch state | `--state-dir`, `--backend`, `--script`, `--json` |
| `harness-slide sync <deck.pptx>` | Incremental self-check, external-edit guard, or advance `prev_published` | `--slides 7,8`, `--expect-only`, `--verify-all`, `--ignore-footer`, `--compare`, `--publish`, `--check-external-edits`, `--lint`, `--json` |
| `harness-slide mcp` | Launch the `SEP-1865` MCP App server over stdio | `--data-dir` |

### MCP App Tools (`harness-slide-mcp`)

| Tool | Visibility | Role |
| :--- | :--- | :--- |
| `open_workbench` | Model + sole `aux_pane` | Open (`publish=False`, auto-freezes Round-0 baseline), 2-version diff (`before_pptx_path`), or publish converged updates (`publish=True`) in-place |
| `verify_slides` | Model only | Silent background pixel/text diff, unexpected drift check & layout lint without touching the side pane |
| `check_pre_edit_status` | Model only | Silent pre-edit check for `open` / `addressed` annotations and external disk edits |
| `resolve_review_annotations` | Model only | Mark AI-handled annotations as `addressed` (or reopen to `open`); human owns final `resolved` sign-off |
| `list_available_decks` / `load_deck` | App only (`visibility: ["app"]`) | Single-file workspace/recent `.pptx` switcher inside the side pane |
| `get_slide_image` / `get_slide_shapes` | App only (`visibility: ["app"]`) | On-demand Lossless/thumb WebP fetch and per-slide OOXML shape hit-test geometry (zero model context cost) |
| `save_annotation` / `delete_annotation` / `resolve_annotations` | App only (`visibility: ["app"]`) | Atomic 3-state (`open` / `addressed` / `resolved`) persistence in `<state_dir>/annotations.json` |

---

## Agent Skill & Documentation

- **Agent SOP (End-User Workflow)**: [`skills/harness-slide/SKILL.md`](skills/harness-slide/SKILL.md) — enforces workspace cleanliness, silent self-check isolation, pre-edit open-annotation confirmation, and external-edit interception (compatible with `aglink` and `npx skills add`).
- **Developer Agent Boundaries**: [`AGENTS.md`](AGENTS.md) — repository boundaries, architecture invariants, and verification commands.
- **Architecture & MVP Blueprint**: [`docs/01_架构与MVP设计蓝图.md`](docs/01_架构与MVP设计蓝图.md)
- **Archived Historical References**: [`docs/archive/02_历史原型使用复盘与问题排查.md`](docs/archive/02_历史原型使用复盘与问题排查.md), [`docs/archive/03_前沿技术调研与候选演进路线.md`](docs/archive/03_前沿技术调研与候选演进路线.md)

## Running Tests

```bash
uv run pytest -v
```

## License

[MIT](LICENSE)
