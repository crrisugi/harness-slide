<div align="center">
  <img src="assets/logo.svg" alt="harness-slide logo" width="60" height="60" />
  <h1>harness-slide</h1>
  <p><strong>Visual review, zero-drift verification, and OOXML-anchored feedback for AI-edited PowerPoint decks.</strong></p>
  <p>True Office/LibreOffice rendering, pixel-level regression guards, static layout linting, and a native MCP App side-pane workbench built for AI Agent Harnesses.</p>

  <p>
    <a href="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml"><img src="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+" /></a>
  </p>

  <p><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/hero_workbench_dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/hero_workbench_light.png" />
    <img src="assets/hero_workbench_light.png" alt="harness-slide running inside an AI Agent Harness with Agent Chat on the left and the Slide Review side pane on the right" width="100%" />
  </picture>
</p>

---

## Why This Exists

Code and Markdown already give AI agents diffs and unit tests. `.pptx` files don't: they are compressed OOXML archives where a tiny script change can silently overflow a text box, shift untouched slides, or wipe out manual tweaks you made in PowerPoint.

`harness-slide` brings that missing verification loop into AI Agent Harnesses (Antigravity, Cursor, VS Code, Claude Desktop, Claude Code, Codex) by keeping **silent machine checks** and **human visual review** cleanly separated:

- **Silent Agent Loop (Background Verification)**
  Before editing, `check_pre_edit_status` checks for open review notes and detects manual PowerPoint edits on disk so scripts never overwrite your work. While iterating, `verify_slides` runs Pillow C-accelerated pixel diffs, reading-order text/table/notes diffs, and deterministic static layout lints in the background—without flickering or spamming your screen. Once converged, `publish_slides` promotes the snapshot silently on the server.
- **Side-Pane-Only Workbench (Never Chat-Inline)**
  `open_workbench` is registered strictly as a side-pane UI entrypoint (`visibility: ["app"]`, declaring Antigravity `aux_pane` and OpenAI/Codex `thread`) so AI tool calls **never** spawn intrusive inline cards in the chat center. Open **Slide Review** once in your side pane, and it stays synced in real time via instant long-polling (`wait_for_deck_update`) with on-demand **Lossless WebP** frames, 4 live comparison modes (**Stack**, **Flash**, **Curtain ⇄/⇅**, and client-side **WebGL2 Diff Heatmap**), clickable layout lint details, and OOXML smart-snap annotations—while **only the human reviewer** can mark an item `resolved`.

Completely decoupled from how slides are made: whether a deck comes from PowerPoint/WPS, `python-pptx`, `pptxgenjs`, or an AI generation skill, `harness-slide` acts purely as the truth-verification layer—zero runtime hooks, no native `.pptx` comment clutter, and zero-lock temp-copy exports via real PowerPoint/WPS COM (Windows) or isolated headless LibreOffice + `pypdfium2` (macOS/Linux).

---

## Setup

### 1. Connect via Standard MCP (Cursor, Claude Desktop, VS Code, Antigravity, etc.)

Add `harness-slide-mcp` to any host that supports MCP / `SEP-1865` MCP Apps:

```json
{
  "mcpServers": {
    "harness-slide": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/crrisugi/harness-slide.git",
        "harness-slide-mcp"
      ]
    }
  }
}
```

> Prefer running from a local clone? Point `"command"` to `"uv"` with `["run", "--directory", "/path/to/harness-slide", "harness-slide-mcp"]`.

### 2. Install the Agent Skill & CLI (Claude Code, Codex, Cursor, CI, etc.)

```bash
# Install the review workflow skill
npx skills add crrisugi/harness-slide

# Install CLI + MCP server globally via uv
uv tool install git+https://github.com/crrisugi/harness-slide.git
```

<details>
<summary>Optional: Antigravity plugin setup (loads MCP Server + Skill together)</summary>

Antigravity auto-discovers the root `plugin.json` and `mcp_config.json`. Either clone directly into `~/.gemini/config/plugins/harness-slide` (or symlink on macOS / Linux):

```bash
git clone https://github.com/crrisugi/harness-slide.git ~/.gemini/config/plugins/harness-slide
```

Or keep your clone anywhere else (recommended on Windows, as Antigravity ignores Windows directory junctions) and register it in `~/.gemini/config/plugins.json`:

```json
{
  "entries": [
    {
      "path": "/path/to/parent/of/harness-slide",
      "include_only": ["harness-slide"]
    }
  ]
}
```

</details>

### 3. Open the Side Pane & Trigger the Skill

- **Open the side pane once per session** (stays live across subsequent agent rounds):
  - **Antigravity**: click `+` in the right side pane → **Slide Review** (`aux_pane`)
  - **Codex Desktop**: right panel `New tab → More tools` → **Slide Review** (`thread`)
- **Skill invocation prefixes by host**: use `/harness-slide` in **Antigravity / Claude Code / Gemini**, and `$harness-slide` in **Codex CLI / Desktop**.

### 4. Check Rendering Backend, Fonts & Sandbox Permissions

Static layout linting and OOXML text extraction need only Python (`>= 3.10`); pixel rendering uses PowerPoint/WPS on Windows or LibreOffice (`soffice`) on macOS/Linux (with explicit errors if neither is installed—never lossy browser approximations). Check your host and deck font risk anytime:

```bash
harness-slide doctor path/to/deck.pptx
```

> **Sandboxed hosts (e.g., Codex default sandbox)**: invoking native Windows PowerPoint COM or running local async loopback tests requires granting host execution permission outside the restricted sandbox.

---

## Quick Examples

### Inside Your Agent Harness

```text
Open ./q3_deck.pptx in the Slide Review side pane and check for layout lint issues.
Freeze a baseline for ./q3_deck.pptx, fix slide 3 spacing, and verify 0% drift on all other slides.
Check for open review annotations or manual PowerPoint edits before regenerating ./q3_deck.pptx.
```

### Local Demo & Iterative Zero-Drift CLI

```bash
# Try the built-in sanitized 2-version demo pair (inserted slide, table rewrite, footer shift)
uv run python examples/generate_demo_pair.py ./scratch_demo
uv run harness-slide diff ./scratch_demo/v1.pptx ./scratch_demo/v2.pptx \
  -o ./scratch_demo/diff --expect-only 2,3 --ignore-footer --lint --json

# Or run the incremental freeze -> external-edit guard -> zero-drift CI loop
harness-slide freeze deck.pptx --state-dir /tmp/hs_state
harness-slide sync deck.pptx --state-dir /tmp/hs_state --check-external-edits --json
harness-slide sync deck.pptx --state-dir /tmp/hs_state --slides 7,8 --expect-only 7,8 --lint --json
```

---

## How It Compares

| Capability | `harness-slide` | Browser JS Viewers (`pptxjs`, `pptxdiff`) | Single-Deck Skills (`anthropics/skills`, `PPTAgent`) | PDF Visual Differs (`diff-pdf`, `ooxml-cli`) |
| :--- | :---: | :---: | :---: | :---: |
| **True Office / LibreOffice fidelity** (temp-copy zero-lock + font audit) | ✅ | ❌ Browser DOM approx. | LibreOffice only | LibreOffice / PDF only |
| **Cross-version slide alignment + semantic tags** (`moved`, `resized`, `text_edited`, `style_changed`) | ✅ | Text/XML only | ❌ | ❌ 1:1 page index only |
| **Pixel zero-drift guard + external-edit protection** (`--expect-only`, `--ignore-footer`) | ✅ | ❌ | ❌ | Global threshold only |
| **Side-Pane MCP App (`aux_pane` + `thread`)** (Lossless WebP, WebGL2 heatmap, OOXML smart-snap) | ✅ | JS viewer only | ❌ Raw JPGs | ❌ |
| **Deterministic static layout lint** (out-of-bounds, overlap, Z-order occlusion, overflow) | ✅ | ❌ | Partial | ❌ |

---

## Reference & Architecture

<details>
<summary>Expand: CLI subcommands, MCP tool contracts, repo structure, and tests</summary>

### CLI Subcommands (`harness-slide`)

| Command | Purpose | Key Flags |
| :--- | :--- | :--- |
| `harness-slide doctor [deck.pptx]` | Probe COM / LibreOffice backends and audit missing host fonts | `--json` |
| `harness-slide preview <deck.pptx>` | Extract reading-order `deck_ledger.md` and `preview_report.json` | `-o`, `--script`, `--backend`, `--render`, `--lint`, `--json` |
| `harness-slide lint <deck.pptx>` | Fast deterministic static layout audit (no renderer required) | `--baseline <before.pptx>`, `--fail-on error\|warning`, `--json` |
| `harness-slide diff <before> <after>` | Align & diff two `.pptx` files (Pillow C `crop+getbbox` + OOXML semantic diff) | `--expect-only`, `--ignore-footer`, `--ignore-region x,y,w,h`, `--lint`, `--json` |
| `harness-slide freeze <deck.pptx>` | Freeze baseline `.pptx` + render cache into temp/state dir | `--state-dir`, `--backend`, `--script`, `--json` |
| `harness-slide sync <deck.pptx>` | Incremental self-check, external-edit guard, or advance `prev_published` | `--slides 7,8`, `--expect-only`, `--verify-all`, `--ignore-footer`, `--compare`, `--publish`, `--check-external-edits`, `--lint`, `--json` |
| `harness-slide mcp` | Launch the `SEP-1865` MCP App server over stdio | `--data-dir` |

### MCP App Tools (`harness-slide-mcp`)

| Tool | Visibility | Role |
| :--- | :--- | :--- |
| `publish_slides` | Model only (`visibility: ["model"]`) | Zero chat-inline UI: freeze Round-0 baseline (`publish=False`), 2-version diff (`before_pptx_path`), or publish converged updates (`publish=True`) to any open side pane |
| `verify_slides` | Model only | Silent background pixel/text diff, unexpected drift check & layout lint without touching the side pane |
| `check_pre_edit_status` | Model only | Silent pre-edit check for `open` / `addressed` annotations and external disk edits |
| `resolve_review_annotations` | Model only | Mark AI-handled annotations as `addressed` (or reopen to `open`); human owns final `resolved` sign-off |
| `open_workbench` | App only (`visibility: ["app"]`) | Side-pane UI entrypoint (Antigravity `aux_pane` + OpenAI/Codex `thread`) restoring the latest published deck or deck picker |
| `wait_for_deck_update` | App only (`visibility: ["app"]`) | Instant long-polling sync waking on `publish_slides` or annotation status updates |
| `list_available_decks` / `load_deck` | App only (`visibility: ["app"]`) | Workspace & recent `.pptx` single-file switcher inside the side pane |
| `get_slide_image` / `get_slide_shapes` | App only (`visibility: ["app"]`) | On-demand Lossless/thumb WebP fetch and per-slide OOXML shape geometry (zero model context cost) |
| `save_annotation` / `delete_annotation` / `resolve_annotations` | App only (`visibility: ["app"]`) | Atomic 3-state (`open` / `addressed` / `resolved`) persistence in `<state_dir>/annotations.json` |

### Repository Layout & Local Development

```text
harness-slide/
├── plugin.json / mcp_config.json    # Antigravity / MCP Apps plugin manifests
├── skills/harness-slide/SKILL.md    # End-user Agent review SOP
├── src/harness_slide/               # Core Python package (CLI, MCP server, OOXML extract, align, lint, pixel_diff, render)
├── ui/                              # TypeScript + WebGL2 frontend compiled into templates/mcp_workbench.html
├── examples/generate_demo_pair.py   # Sanitized 2-version demo generator
└── tests/                           # Pytest suite (M1–M8) + programmatic OOXML fixtures
```

```bash
# Run Python test suite
uv run pytest -v

# Typecheck and rebuild src/harness_slide/templates/mcp_workbench.html
cd ui && npm install && npm run typecheck && npm run build
```

For developer agent boundaries and invariants, see [`AGENTS.md`](AGENTS.md).

</details>

## License

Released under the [MIT License](LICENSE).
