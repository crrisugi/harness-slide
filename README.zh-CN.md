<div align="center">
  <img src="assets/logo.svg" alt="harness-slide logo" width="60" height="60" />
  <h1>harness-slide</h1>
  <p><strong>专为 AI Agent Harness 打造的 `.pptx` 视觉审片、零漂移回归与 OOXML 锚定反馈层。</strong></p>
  <p>真机 Office / LibreOffice 保真出图、像素级防误伤校验、确定性排版体检，以及驻留 IDE 侧边栏的原生 MCP App 工作台。</p>

  <p>
    <a href="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml"><img src="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+" /></a>
  </p>

  <p><a href="README.md">English</a> · <strong>简体中文</strong></p>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/hero_workbench_dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/hero_workbench_light.png" />
    <img src="assets/hero_workbench_light.png" alt="harness-slide 在 AI Agent Harness 中运行效果：左侧 Agent 对话与右侧侧边栏审片工作台实时联动" width="100%" />
  </picture>
</p>

---

## 解决什么问题？

代码和 Markdown 天生就有 Diff 与单元测试，而 `.pptx` 是打包的 OOXML 二进制容器——AI 改几行生成脚本，就可能悄悄把文本框撑破、让未改动页面串行，甚至把你在 PowerPoint 里刚手动微调好的版面直接覆盖洗白。

`harness-slide` 嵌入到图形界面 AI Agent Harness（Antigravity、Cursor、VS Code、Claude Desktop、Claude Code、Codex）中，把**后台机器自检**与**人类侧边栏审片**拆成两条互不打扰的闭环：

- **后台静默自检闭环（Agent 视角）**
  动手改稿前，先通过 `check_pre_edit_status` 检查未处理批注并拦截磁盘上的外部手改；多轮迭代微调期间，调用 `verify_slides` 在后台完成 `Pillow` C 算子像素 Diff、分栏阅读流文本/表格/备注比对与静态排版体检，收敛前绝不频繁刷屏打断审片；收敛后由模型调用纯后台工具 `publish_slides` 推送快照更新。
- **严格停在侧边栏，绝不弹对话中央（人类视角）**
  `open_workbench` 设为仅侧边栏入口可见（`visibility: ["app"]`，同时声明 Antigravity `aux_pane` 与 OpenAI/Codex `thread`），从协议层保证 AI 调工具**绝不在对话中央生成内联大卡片**。在侧边栏点开一次 **Slide Review** 后，工作台通过瞬时唤醒长轮询（`wait_for_deck_update`）实时同步最新一轮，支持按需拉取**无损 WebP**、**并排 | 闪切 | 卷帘(⇄/⇅) | WebGL2 差异热力图** 四模式、点击展开静态排版告警明细，以及 OOXML 元素智能吸附批注回流——而**最终 `resolved` 销账权始终只属于人类审阅者**。

工具与 PPT 生成方式彻底解耦：无论是人工 PowerPoint / WPS 手搓、`python-pptx`、`pptxgenjs` 还是任意生成 Skill，都可直接接入。所有导图均先毫秒拷贝至独立临时副本确保原文件 0 锁死，Windows 自动调用原生 PowerPoint/WPS COM 热机，macOS / Linux 调用隔离配置的无状态 LibreOffice + `pypdfium2`。

---

## 快速安装

### 1. 通过标准 MCP 接入（Cursor、Claude Desktop、VS Code、Antigravity 等通用宿主）

在任意支持 MCP / `SEP-1865` MCP Apps 的客户端配置中添加 `harness-slide-mcp`：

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

> 如需基于本地克隆仓库运行，可将 `"command"` 改为 `"uv"`，参数改为 `["run", "--directory", "/path/to/harness-slide", "harness-slide-mcp"]`。

### 2. 安装 Agent Skill 与独立 CLI（Claude Code、Codex、Cursor、CI 等）

```bash
# 安装 Agent 标准审片工作流
npx skills add crrisugi/harness-slide

# 全局安装 CLI 与 MCP Server
uv tool install git+https://github.com/crrisugi/harness-slide.git
```

<details>
<summary>可选：Antigravity 插件集成（同时加载 MCP Server 与 Skill）</summary>

根目录的 `plugin.json` 与 `mcp_config.json` 支持 Antigravity 自动发现。最简单的方式是直接克隆到 `~/.gemini/config/plugins/harness-slide`（macOS / Linux 也可直接软链）：

```bash
git clone https://github.com/crrisugi/harness-slide.git ~/.gemini/config/plugins/harness-slide
```

若希望克隆在桌面或自定义工作目录（推荐在 Windows 下使用，因 Antigravity 会跳过 Windows Junction 联接），只需在 `~/.gemini/config/plugins.json` 中显式登记其上级目录即可：

```json
{
  "entries": [
    {
      "path": "D:/projects",
      "include_only": ["harness-slide"]
    }
  ]
}
```

</details>

### 3. 打开侧边栏与触发 Skill

- **每个会话在侧边栏点开一次即可保持实时同步**：
  - **Antigravity**：点击右侧栏 **`+`** → **Slide Review**（`aux_pane`）
  - **Codex Desktop**：右侧栏 **`New tab → More tools`** → **Slide Review**（`thread`）
- **各宿主的 Skill 触发前缀差异**：**Antigravity / Claude Code / Gemini** 中使用 `/harness-slide`，**Codex CLI / Desktop** 中使用 `$harness-slide`。

### 4. 环境、缺失字体与沙箱权限说明

静态排版审计与 OOXML 文本提取仅需 Python（`>= 3.10`）；高精度像素出图在 Windows 依赖 PowerPoint / WPS，在 macOS / Linux 依赖 LibreOffice（`soffice`），缺少后端时会明确报错提示而绝不使用失真草稿替代。随时运行以下命令体检环境与指定文稿的缺失字体：

```bash
harness-slide doctor path/to/deck.pptx
```

> **沙箱宿主提示（如 Codex 默认沙箱）**：在启用严格沙箱的宿主下，调起 Windows 本机 PowerPoint COM 渲染或运行本地异步回环测试需要先放行本机执行权限。

---

## 常用示例

### 在 Agent Harness 中直接对话调用

```text
在侧边栏打开 ./q3_deck.pptx 的审片工作台，并标出所有排版隐患。
先给 ./q3_deck.pptx 冻结初版基线，调整第 3 页间距，并验证其余页面 0% 漂移。
重新运行构建脚本前，先检查是否有未处理批注或外部 PowerPoint 手改记录。
```

### 本地演示与命令行零漂移守护

```bash
# 跑通自带脱敏双版本 Demo（含插页、表格改写与页脚页码顺延屏蔽）
uv run python examples/generate_demo_pair.py ./scratch_demo
uv run harness-slide diff ./scratch_demo/v1.pptx ./scratch_demo/v2.pptx \
  -o ./scratch_demo/diff --expect-only 2,3 --ignore-footer --lint --json

# 在脚本或 CI 中执行 freeze -> 外部手改检测 -> 非目标页零漂移断言
harness-slide freeze deck.pptx --state-dir /tmp/hs_state
harness-slide sync deck.pptx --state-dir /tmp/hs_state --check-external-edits --json
harness-slide sync deck.pptx --state-dir /tmp/hs_state --slides 7,8 --expect-only 7,8 --lint --json
```

---

## 方案对比

| 核心能力 | `harness-slide` | 纯前端 JS 查看器 (`pptxjs`, `pptxdiff`) | 单文件 Agent 技能 (`anthropics/skills`, `PPTAgent`) | PDF 视觉对比工具 (`diff-pdf`, `ooxml-cli`) |
| :--- | :---: | :---: | :---: | :---: |
| **真机 Office / LibreOffice 保真渲染**（临时副本零锁 + 字体审计） | ✅ | ❌ 浏览器 DOM 近似重绘 | 仅 LibreOffice | 仅 LibreOffice / PDF |
| **跨版本页级对齐 + 变更语义标签**（`moved`, `resized`, `text_edited`, `style_changed`） | ✅ | 仅文本 / XML | ❌ | ❌ 仅按页码 1:1 对应 |
| **像素零漂移断言 + 外部手改防护**（`--expect-only`, `--ignore-footer`） | ✅ | ❌ | ❌ | 仅全局阈值 |
| **侧边栏 MCP App（`aux_pane` + `thread`）**（无损 WebP、WebGL2 热力图、OOXML 吸附批注） | ✅ | 仅 JS 渲染查看 | ❌ 仅散装 JPG | ❌ |
| **确定性静态排版 Lint**（出界、重叠、Z-order 遮挡、文本溢出） | ✅ | ❌ | 部分支持 | ❌ |

---

## 命令手册与项目结构

<details>
<summary>展开查看：完整 CLI / MCP 工具契约、仓库目录与开发测试</summary>

### CLI 子命令（`harness-slide`）

| 命令 | 用途 | 关键参数 |
| :--- | :--- | :--- |
| `harness-slide doctor [deck.pptx]` | 探测 COM / LibreOffice 后端并审计本机缺失字体 | `--json` |
| `harness-slide preview <deck.pptx>` | 抽取自然阅读流 `deck_ledger.md` 与 `preview_report.json` | `-o`, `--script`, `--backend`, `--render`, `--lint`, `--json` |
| `harness-slide lint <deck.pptx>` | 毫秒级确定性静态排版审计（无需启动渲染器） | `--baseline <before.pptx>`, `--fail-on error\|warning`, `--json` |
| `harness-slide diff <before> <after>` | 对齐并对比两份 `.pptx`（Pillow C `crop+getbbox` + OOXML 语义 Diff） | `--expect-only`, `--ignore-footer`, `--ignore-region x,y,w,h`, `--lint`, `--json` |
| `harness-slide freeze <deck.pptx>` | 冻结初版 `.pptx` 基线与渲染缓存至临时状态目录 | `--state-dir`, `--backend`, `--script`, `--json` |
| `harness-slide sync <deck.pptx>` | 增量自检、外部手改防护或推进 `prev_published` 快照指针 | `--slides 7,8`, `--expect-only`, `--verify-all`, `--ignore-footer`, `--compare`, `--publish`, `--check-external-edits`, `--lint`, `--json` |
| `harness-slide mcp` | 通过 stdio 启动 `SEP-1865` MCP App 服务端 | `--data-dir` |

### MCP App 工具（`harness-slide-mcp`）

| 工具名 | 可见性 | 职责说明 |
| :--- | :--- | :--- |
| `publish_slides` | 仅模型 (`model`) | 零对话内联 UI：冻结初版基线（`publish=False`）、双版本对比（`before_pptx_path`）或收敛后推送更新（`publish=True`）同步至侧边栏 |
| `verify_slides` | 仅模型 (`model`) | 后台静默执行像素/文本比对、零漂移校验与静态排版 Lint，不触碰侧边栏 |
| `check_pre_edit_status` | 仅模型 (`model`) | 改稿前静默检查未处理（`open` / `addressed`）批注及磁盘外部手改 |
| `resolve_review_annotations` | 仅模型 (`model`) | 将 AI 已处理批注标为 `addressed`（或重开为 `open`）；最终 `resolved` 销账权仅归人类审阅者 |
| `open_workbench` | 仅前端 (`app`) | 侧边栏唯一 UI 入口（Antigravity `aux_pane` + OpenAI/Codex `thread`），自动恢复最近发布文稿或打开选择器 |
| `wait_for_deck_update` | 仅前端 (`app`) | 瞬时唤醒长轮询接口：监听 `publish_slides` 或批注状态变更后秒级热更新 |
| `list_available_decks` / `load_deck` | 仅前端 (`app`) | 侧边栏内扫描工作区与最近打开 `.pptx` 的单文件切换器 |
| `get_slide_image` / `get_slide_shapes` | 仅前端 (`app`) | 按需拉取无损/缩略 WebP 图像与单页 OOXML 形状几何索引（零占用模型上下文） |
| `save_annotation` / `delete_annotation` / `resolve_annotations` | 仅前端 (`app`) | 原子读写 `<state_dir>/annotations.json` 三态批注（`open` / `addressed` / `resolved`） |

### 仓库结构与本地开发

```text
harness-slide/
├── plugin.json / mcp_config.json    # Antigravity / MCP Apps 插件清单
├── skills/harness-slide/SKILL.md    # 面向终端用户的 Agent 审片 SOP
├── src/harness_slide/               # Python 核心包（CLI、MCP 服务、OOXML 解析、对齐、Lint、像素对比与渲染）
├── ui/                              # TypeScript + WebGL2 前端源码（编译为单文件 templates/mcp_workbench.html）
├── examples/generate_demo_pair.py   # 脱敏双版本演示生成器
└── tests/                           # pytest 自动化回归套件（M1–M8）与程序化 OOXML 夹具
```

```bash
# 运行 Python 全量测试
uv run pytest -v

# 类型检查并重新构建 src/harness_slide/templates/mcp_workbench.html
cd ui && npm install && npm run typecheck && npm run build
```

开发规范与架构不变量请参阅 [`AGENTS.md`](AGENTS.md)。

</details>

## 开源许可

本项目采用 [MIT License](LICENSE) 开源。
