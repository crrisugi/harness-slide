# harness-slide

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)

> **语言**：[English](README.md) | 简体中文

面向支持图形界面的 AI Agent Harness（Antigravity、Cursor、VS Code、Claude Desktop、Claude Code、Codex 等）的 **`.pptx` 保真预览、任意双版本图文对比、静态排版体检、外部手改防护与原生 MCP App（`aux_pane`）侧边栏审片工具包（`MCP App Plugin + CLI + Skill`）**。

`harness-slide` 刻意**与任何 PPT 生成方式解耦**——无论演示文稿来自人工在 PowerPoint/WPS 中手改、`python-pptx`、`pptxgenjs`、Anthropic `pptx` skill 还是各类 AI 演示工具，都可直接接入作为独立的真值验证与人机审片层：

- **面向 Agent / CI（静默机器审计信号）**：输出结构化 `diff_report.json`（基于 `Pillow` C 算子 `crop + getbbox` 的毫秒级 `diffBboxes`、结合 OOXML `shape_id` 的 `moved` / `resized` / `text_edited` / `style_changed` / `added` / `removed` 变更语义分类、分栏感知自然阅读流文本/表格/备注 Diff、确定性静态排版 Lint、可选 AST 构建脚本映射、动前外部手改检测）与非目标页零漂移退出码（`exit code 2`）。
- **面向人类审片（纯 MCP App `aux_pane` 侧边栏）**：无外链、零 CDN 的 `SEP-1865` 单文件交互看板（`ui://harness-slide/workbench.html`），按需拉取 **Lossless WebP**（小字/公式 100% 锐利）、前端 **WebGL2 / Canvas2D 实时差异热力图**（含容差/强度滑块）、固定明牌四模式（**`并排 | 闪切 | 卷帘(⇄/⇅) | 差异高亮`**）、**OOXML 真实元素悬停智能吸附 + 自由框选拖拽缩放批注**（实时落盘 `annotations.json`），支持 `updateModelContext` 挂批注胶囊与 **`🚀 提交批注修改`** 一键 `sendMessage` 唤醒 AI 改稿。

---

## 安装与插件集成

### 方式一：作为 Antigravity / MCP App 插件启用
仓库根目录已提供 [`plugin.json`](plugin.json)、[`mcp_config.json`](mcp_config.json) 与 [`skills/harness-slide/SKILL.md`](skills/harness-slide/SKILL.md)。将本仓库软链或放入 `~/.gemini/config/plugins/harness-slide` 即可自动发现；或在其他支持 MCP Apps 的宿主中配置启动 `uv run --directory <repo> harness-slide-mcp --data-dir <dir>`。

### 方式二：CLI / 本地开发
```bash
# 全局安装 CLI 与 MCP Server 入口
uv tool install .

# 或本地开发模式
uv sync --extra dev
uv run harness-slide --help
```

如需重新编译内联 `@modelcontextprotocol/ext-apps` 的前端单文件资源（`ui/` → `src/harness_slide/templates/mcp_workbench.html`）：
```bash
cd ui && npm install && npm run build
```

### 渲染后端与热机防锁机制
- **Windows（默认优先）**：自动探测本机 Microsoft PowerPoint COM（`PowerPoint.Application`）或 WPS 演示（`kwpp.Application`）。每次打开前**先秒拷独立临时副本**确保业务原文件 0 秒被锁；长驻服务下启用**专属 STA 单线程懒启动热机保活 + 空闲 10 分钟自动休眠 + 三道防误关锁（自启 PID / `Presentations.Count == 0` / `ProtectedViewWindows.Count == 0`）+ 超时熔断**。
- **macOS / Linux（跨平台兜底）**：保持**无状态按次调用** `soffice --headless --convert-to pdf`（独立临时配置目录 + 临时 `.pptx` 副本）+ `pypdfium2` 按需栅格化。
- *说明*：若宿主机既未安装 Office/WPS 也未安装 LibreOffice，工具会明确报错并给出安装指引，不提供失真近似草稿回退。

一键检测本机后端与指定 `.pptx` 的缺失字体风险：
```bash
harness-slide doctor path/to/deck.pptx
```

---

## 快速上手

仓库自带脱敏双版本演示脚本（含插页、双栏改写、表格、备注与页码顺延）：

```bash
uv run python examples/generate_demo_pair.py ./scratch_demo

# 1. 单文件全景结构台账 + 静态排版体检
uv run harness-slide preview ./scratch_demo/v1.pptx -o ./scratch_demo/preview --lint --json

# 2. 任意双版本图文对比 + 屏蔽页脚页码顺延 + 非目标页零漂移断言
uv run harness-slide diff ./scratch_demo/v1.pptx ./scratch_demo/v2.pptx \
  -o ./scratch_demo/diff --expect-only 2,3 --ignore-footer --lint --json
```

---

## 高频原地迭代与双基线工作流（`freeze` + `sync` + MCP App）

```bash
# Step 1: 动稿前冻结初版基线（默认写入系统临时目录，零污染业务仓库）
harness-slide freeze deck.pptx --state-dir /tmp/hs_state

# Step 2a: 动前静默检查未处理批注与磁盘外部手改（检测到手改返回 exit code 2）
harness-slide sync deck.pptx --state-dir /tmp/hs_state --check-external-edits --json

# Step 2b: Agent 内部自检微调循环（纯机器 JSON 自修，绝不频刷侧边栏）
harness-slide sync deck.pptx --state-dir /tmp/hs_state \
  --slides 7,8 --expect-only 7,8 --lint --json

# Step 3: 整轮收敛后调用 MCP 工具 `open_workbench(pptx_path=..., publish=True)`（或在 CLI 推进 prev_published 指针）
# 唯一 `aux_pane` 侧边栏原地热更新并支持一键切换 `vs 初版` / `vs 上一轮` 与批注三态验收（待修改 / 待验收 / 已解决）
```

---

## Agent Skill 与设计文档

- Agent 标准作业规约：[`skills/harness-slide/SKILL.md`](skills/harness-slide/SKILL.md)（固化临时目录洁净、静默自检隔离、动前未处理批注“顺嘴确认”与外部手改防覆盖拦截）
- 架构与设计蓝图：[docs/01_架构与MVP设计蓝图.md](docs/01_架构与MVP设计蓝图.md)
- 历史原型实战复盘：[docs/02_历史原型使用复盘与问题排查.md](docs/02_历史原型使用复盘与问题排查.md)
- 前沿技术调研参考：[docs/03_前沿技术调研与候选演进路线.md](docs/03_前沿技术调研与候选演进路线.md)

## 运行测试

```bash
uv run pytest -v
```

## 开源协议

[MIT](LICENSE)
