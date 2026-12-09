# AGENTS.md

Speak the user's language.

## 目录边界 (Repository Boundaries)

- `src/harness_slide/`: Core Python package (`cli.py`, `mcp_server.py`, `extract.py`, `align.py`, `lint.py`, `pixel_diff.py`, `state.py`, `bundle.py`, `render/`).
- `ui/src/`: MCP App frontend source (`main.ts`, `annotations.ts`, `heatmap.ts`, `styles.css`, `index.html`, `types.ts`), compiled into `src/harness_slide/templates/mcp_workbench.html`.
- `skills/harness-slide/SKILL.md`: End-user Agent SOP for `.pptx` review workflows. Keep development rules in `AGENTS.md` strictly separate from `SKILL.md`.
- `tests/`: Automated pytest suite (`test_m1_*` through `test_m8_*`) and `fixtures/`.

## 核心架构不变量 (Architecture Invariants)

1. **Single Side-Pane Entrypoint (Never Chat-Inline)**: Register strictly ONE UI entrypoint (`open_workbench`, `visibility: ["app"]`, declaring Antigravity `aux_pane` + OpenAI `thread`) so no model call ever renders an inline card in chat. Models publish via `publish_slides` (`visibility: ["model"]`, no `resourceUri`) and open side panes receive instant updates via `wait_for_deck_update` (`visibility: ["app"]`). Never register `publish_review` or a second UI entrypoint.
2. **Zero Heavy Payloads in Model Tool Results**: Keep `open_workbench` / `publish_slides` `< 1 MiB` (`MAX_MCP_TOOL_RESULT_BYTES = 950_000`) with zero Base64 images and zero per-slide `shapes[]`. Images (`get_slide_image`), OOXML hit-test shapes (`get_slide_shapes`), and `wait_for_deck_update` must stay `app-only` (`visibility: ["app"]`).
3. **Human Owns Final Sign-off**: AI tools (`resolve_review_annotations`) may only set annotation `status` to `"addressed"` or `"open"` — NEVER `"resolved"`. Only human UI actions (`resolve_annotations`) may mark `"resolved"`.
4. **UI Rebuild & Zero-CDN Discipline**: Any edit under `ui/src/` MUST rebuild `src/harness_slide/templates/mcp_workbench.html` (`cd ui && npm run typecheck && npm run build`). External CDN `<script>`/`<link>` tags are forbidden.
5. **Zero-Lock Renderers & Explicit Failure**: `render/powerpoint_com.py` and `render/libreoffice.py` must always copy `.pptx` to an isolated temp file before opening and fail explicitly when no backend is available (never add approximate draft fallbacks).
6. **Workspace Cleanliness**: Never write runtime state, renders, or `annotations.json` into user workspaces; store them in temp dirs or `${PLUGIN_DATA}`.
7. **Generation Decoupling**: Never add WYSIWYG `.pptx` writeback, Python runtime `.sourcemap.json` hooks, or native `.pptx` comment channels.

## 验证命令 (Verification Commands)

```powershell
# Python full test suite (run after any backend, MCP, or UI template change)
uv run pytest -v

# Frontend typecheck + single-file template rebuild (run after any ui/src/ edit)
cd ui; npm run typecheck; npm run build

# Local rendering backend & font diagnostic
uv run harness-slide doctor
```
