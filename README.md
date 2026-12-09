<div align="center">
  <img src="assets/logo.svg" alt="harness-slide logo" width="64" height="64" />
  <h1>harness-slide</h1>
  <p><strong>Stop letting AI agents edit PowerPoint decks blind.</strong></p>
  <p>True Office/LibreOffice rendering, pixel-level zero-drift guards, deterministic layout linting, and a native MCP App side-pane workbench for visual slide review.</p>

  <p>
    <a href="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml"><img src="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+" /></a>
  </p>

  <p><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>
</div>

---

Code and Markdown already give AI agents reliable diffs and tests. `.pptx` files don't: they are compressed OOXML archives where small script edits can silently overflow text boxes, shift untouched slides, or wipe out manual PowerPoint tweaks.

`harness-slide` plugs in alongside **any slide workflow**—whether your deck comes from PowerPoint/WPS, `python-pptx`, `pptxgenjs`, or an AI generation skill—and splits visual verification cleanly between machine checks and human review:

| Surface | Best For | What You Get | How to Use |
| :--- | :--- | :--- | :--- |
| **MCP App Plugin** | GUI Agent Hosts (Antigravity, Cursor, VS Code, Claude Desktop) | Side-pane visual workbench (`aux_pane`) with live diffs & pinned annotations | Link repo into plugin dir or point MCP config to `harness-slide-mcp` |
| **Agent Skill** | Multi-round `.pptx` creation & revision | Disciplined workflow: baseline freeze, silent self-check, external-edit guard | `npx skills add crrisugi/harness-slide` |
| **Standalone CLI & CI** | Local verification, scripts & GitHub Actions | Reading-order extraction, layout lint, semantic diff & zero-drift exit codes | `uv tool install git+https://github.com/crrisugi/harness-slide.git` |

---

## At a Glance: Silent Machine Checks Meet Side-Pane Visual Review

1. **True Office & LibreOffice fidelity without locking your file**: Every export copies your `.pptx` to an isolated temp file first so PowerPoint, WPS, or your editor never hits a file lock. Missing fonts are flagged upfront by `doctor` so hidden line-wrap drift doesn't sneak in.
2. **Agents self-check silently before bothering you**: During multi-step edits, the agent verifies layout lint and pixel diffs in the background without spamming your screen. If you tweaked a slide manually in PowerPoint between rounds, `check_pre_edit_status` stops and reports your edits instead of overwriting them.
3. **Review inside your IDE with 4 visual modes & smart-snap annotations**: Open the `aux_pane` workbench to inspect lossless WebP slides across **Stack**, **Flash**, **Curtain (⇄/⇅)**, and a client-side **WebGL2 Diff Heatmap**. Click directly on OOXML shapes to pin review notes and send them back to the agent in one click—while **only you** can mark an item `resolved`.
4. **Completely decoupled from slide generation**: Keep your existing scripts, templates, or presentation tools. `harness-slide` never injects runtime hooks, native `.pptx` comments, or WYSIWYG writeback.

![harness-slide Workbench Showcase](assets/workbench_showcase.svg)

---

## 30-Second Quick Start

### Option 1: Install as an MCP App Plugin (Recommended for GUI Hosts)

Clone the repository and link it into your host's plugin directory (for example, Antigravity / Gemini):

```bash
git clone https://github.com/crrisugi/harness-slide.git
```

- **macOS / Linux**:
  ```bash
  ln -s "$(pwd)/harness-slide" ~/.gemini/config/plugins/harness-slide
  ```
- **Windows (PowerShell)**:
  ```powershell
  New-Item -ItemType Junction -Path "$HOME\.gemini\config\plugins\harness-slide" -Target "$PWD\harness-slide"
  ```

For other MCP Apps hosts (Cursor, Claude Desktop, VS Code), configure `harness-slide-mcp` in your MCP settings:

```json
{
  "mcpServers": {
    "harness-slide": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/harness-slide", "harness-slide-mcp"]
    }
  }
}
```

Once connected, open a conversation in your workspace and ask naturally:

```text
Preview ./q3_deck.pptx in the Slide Review side pane and flag any layout lint issues.
Freeze a baseline for ./q3_deck.pptx, update slide 4's numbers, and verify zero drift on all other slides.
Check for open review annotations or manual PowerPoint edits before regenerating ./q3_deck.pptx.
```

### Option 2: Install the Agent Skill or CLI

```bash
# Install the Agent review workflow skill (Antigravity, Claude Code, Codex, etc.)
npx skills add crrisugi/harness-slide

# Install the CLI + MCP binary globally via uv
uv tool install git+https://github.com/crrisugi/harness-slide.git
```

### Option 3: Try the Built-In Demo Pair Locally

```bash
git clone https://github.com/crrisugi/harness-slide.git
cd harness-slide
uv sync --extra dev

# Generate sanitized before/after decks (inserted slide, two-column rewrite, table, notes, footer shift)
uv run python examples/generate_demo_pair.py ./scratch_demo

# Extract reading-order ledger + run deterministic static layout lint (no Office required)
uv run harness-slide preview ./scratch_demo/v1.pptx -o ./scratch_demo/preview --lint --json

# Run visual + semantic diff with footer masking & zero-drift assertion
uv run harness-slide diff ./scratch_demo/v1.pptx ./scratch_demo/v2.pptx \
  -o ./scratch_demo/diff --expect-only 2,3 --ignore-footer --lint --json
```

---

## Environment Requirements by Capability

Static linting and OOXML structure extraction run everywhere with Python alone. Full pixel rendering uses your system's real slide engine—there is no lossy browser/HTML fallback, and `doctor` tells you clearly what is ready:

| Capability | Requirement | Notes |
| :--- | :--- | :--- |
| **Static Layout Lint, Extraction & Text Diff** | **Python >= 3.10** (via `uv`) | Pure OOXML inspection—runs in milliseconds with no Office install needed |
| **Windows High-Fidelity Rendering** | **Microsoft PowerPoint** or **WPS Presentation** | Lazy single-threaded STA COM worker, temp-copy zero-lock, 10 min idle sleep, 4-lock safe quit |
| **macOS / Linux Rendering** | **LibreOffice (`soffice`)** | Stateless per-call isolated profile (`--headless --convert-to pdf`) + bundled `pypdfium2` |

Check your local rendering backends and audit missing fonts in any `.pptx`:

```bash
harness-slide doctor path/to/deck.pptx
```

---

## Why `harness-slide`?

| Capability | `harness-slide` | Browser JS Viewers (`pptxjs`, `pptxdiff`) | Single-Deck Skills (`anthropics/skills`, `PPTAgent`) | PDF Visual Differs (`diff-pdf`, `ooxml-cli`) |
| :--- | :---: | :---: | :---: | :---: |
| **True Office / LibreOffice fidelity** (temp-copy zero-lock + font audit) | ✅ | ❌ Browser DOM approx. | LibreOffice only | LibreOffice / PDF only |
| **Cross-version slide alignment + semantic tags** (`moved`, `resized`, `text_edited`, `style_changed`) | ✅ | Text/XML only | ❌ | ❌ 1:1 page index only |
| **Pixel zero-drift guard + external-edit protection** (`--expect-only`, `--ignore-footer`) | ✅ | ❌ | ❌ | Global threshold only |
| **Native MCP App `aux_pane`** (Lossless WebP, WebGL2 heatmap, OOXML smart-snap) | ✅ | JS viewer only | ❌ Raw JPGs | ❌ |
| **Deterministic static layout lint** (out-of-bounds, overlap, Z-order occlusion, overflow) | ✅ | ❌ | Partial | ❌ |

---

## Iterative CLI & CI Gate Workflow

Use `freeze` + `sync` in build scripts or CI pipelines to enforce zero drift on untouched slides while guarding against accidental overwrites:

```bash
# 1. Freeze Round-0 baseline (writes to system temp dir by default — zero workspace clutter)
harness-slide freeze deck.pptx --state-dir /tmp/hs_state

# 2. Before overwriting, check for external manual edits (returns exit code 2 if modified on disk)
harness-slide sync deck.pptx --state-dir /tmp/hs_state --check-external-edits --json

# 3. Verify only target slides changed and no new layout lint errors were introduced
harness-slide sync deck.pptx --state-dir /tmp/hs_state \
  --slides 7,8 --expect-only 7,8 --lint --json
```

---

## Reference & Architecture

<details>
<summary>Expand: Full CLI & MCP App tool reference, repo layout, and dev tests</summary>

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
| `open_workbench` | Model + `aux_pane` | Open workbench (`publish=False` auto-freezes baseline), compare two decks (`before_pptx_path`), or publish converged updates (`publish=True`) in-place |
| `verify_slides` | Model only | Silent background pixel/text diff, unexpected drift check & layout lint without touching the side pane |
| `check_pre_edit_status` | Model only | Silent pre-edit check for `open` / `addressed` annotations and external disk edits |
| `resolve_review_annotations` | Model only | Mark AI-handled annotations as `addressed` (or reopen to `open`); human owns final `resolved` sign-off |
| `list_available_decks` / `load_deck` | App only (`visibility: ["app"]`) | Workspace & recent `.pptx` single-file switcher inside the side pane |
| `get_slide_image` / `get_slide_shapes` | App only (`visibility: ["app"]`) | On-demand Lossless/thumb WebP fetch and per-slide OOXML shape geometry (zero model context cost) |
| `save_annotation` / `delete_annotation` / `resolve_annotations` | App only (`visibility: ["app"]`) | Atomic 3-state (`open` / `addressed` / `resolved`) persistence in `<state_dir>/annotations.json` |

### Repository Layout & Local Verification

```text
harness-slide/
├── plugin.json / mcp_config.json    # Antigravity / MCP Apps plugin manifests
├── skills/harness-slide/SKILL.md    # End-user Agent review SOP
├── src/harness_slide/               # Core Python package (CLI, MCP server, OOXML extract, align, lint, pixel_diff, render)
├── ui/                              # TypeScript + WebGL2 frontend compiled into templates/mcp_workbench.html
├── examples/generate_demo_pair.py   # Sanitized 2-version demo generator
├── docs/01_架构与MVP设计蓝图.md       # Architecture & contract specification (Chinese)
└── tests/                           # Pytest suite (M1–M8) + programmatic OOXML fixtures
```

Run tests or rebuild the single-file UI workbench locally:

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
