<div align="center">
  <img src="assets/logo.svg" alt="harness-slide logo" width="64" height="64" />
  <h1>harness-slide</h1>
  <p><strong>别再让 AI 盲改 PPT 了。</strong></p>
  <p>原生 Office / LibreOffice 保真出图、像素级零漂移守护、静态排版体检，以及驻留 IDE 侧边栏的 MCP App 可视化审片工作台。</p>

  <p>
    <a href="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml"><img src="https://github.com/crrisugi/harness-slide/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+" /></a>
  </p>

  <p><a href="README.md">English</a> · <strong>简体中文</strong></p>
</div>

---

代码和 Markdown 天生有清晰的 Diff 与单元测试，但 `.pptx` 不是——它是打包的 OOXML 二进制文件，脚本哪怕只微调几行，都可能悄悄把文本框撑破、让未改动页面顺带串行，甚至把你在 PowerPoint 里刚手动修好的页面覆盖洗白。

`harness-slide` 可以接入**任何 PPT 工作流**——无论你的文稿来自 PowerPoint / WPS 手工编辑、`python-pptx`、`pptxgenjs` 还是各种生成类 Skill——并把**机器静默自检**与**人类视觉审片**彻底分开：

| 使用形态 | 适用场景 | 你能获得什么 | 上手方式 |
| :--- | :--- | :--- | :--- |
| **MCP App 插件** | GUI Agent 宿主（Antigravity、Cursor、VS Code、Claude Desktop） | 侧边栏审片看板（`aux_pane`）：四模式对比、热力图与指哪打哪批注 | 软链至插件目录，或配置 `harness-slide-mcp` |
| **Agent Skill** | 多轮改稿与版本对照工作流 | 规范化协同：冻结基线、静默自检、手改防覆盖拦截 | `npx skills add crrisugi/harness-slide` |
| **独立 CLI 与 CI** | 本地自动化校验、脚本与 GitHub Actions | 阅读流台账提取、静态排版审计、语义 Diff 与零漂移退出码 | `uv tool install git+https://github.com/crrisugi/harness-slide.git` |

---

## 一屏速览：底层静默算清，侧边栏直观拍板

1. **真机 Office / LibreOffice 保真渲染，绝不锁死原文件**：每次导图前都会先将 `.pptx` 毫秒级拷贝至独立临时副本，你在 PowerPoint / WPS 里开着文件也能照常验证；同时可通过 `doctor` 提前扫描缺失字体，防患行距折行漂移。
2. **AI 先在后台默默自检，没把握前不打扰你**：中间改稿循环只在后台跑像素级 Diff 与静态排版体检，绝不频刷你的审片画面；如果你在轮次之间亲手进 PowerPoint 调过版式，动前检查会立刻停下来汇报手改清单，防止旧脚本覆盖你的心血。
3. **留在 IDE 里四模式审片，智能吸附批注一键回流**：侧边栏工作台支持无损 WebP 清晰看小字与公式，提供 **并排 | 闪切 | 卷帘(⇄/⇅) | WebGL2 差异热力图** 四种直观模式；鼠标悬停直接吸附 OOXML 真实元素写批注并一键回传给 AI——而**最终 `resolved` 销账权永远属于你**。
4. **与生成方式完全解耦**：保留你顺手的生成脚本、企业模板或手工工作流。`harness-slide` 不注入运行时钩子，不碰原生 `.pptx` 批注，也不做危险的网页反向改写。

![harness-slide 工作台效果概览](assets/workbench_showcase.svg)

---

## 30 秒快速上手

### 方式一：作为 MCP App 插件接入（推荐用于图形界面宿主）

先克隆本仓库，再软链到宿主的插件目录（以 Antigravity / Gemini 为例）：

```bash
git clone https://github.com/crrisugi/harness-slide.git
```

- **macOS / Linux**：
  ```bash
  ln -s "$(pwd)/harness-slide" ~/.gemini/config/plugins/harness-slide
  ```
- **Windows (PowerShell)**：
  ```powershell
  New-Item -ItemType Junction -Path "$HOME\.gemini\config\plugins\harness-slide" -Target "$PWD\harness-slide"
  ```

在其他支持 MCP Apps 的宿主（Cursor、Claude Desktop、VS Code 等）中，可直接配置启动 `harness-slide-mcp`：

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

接入后，直接在对话中用自然语言下达指令即可：

```text
在侧边栏打开 ./q3_deck.pptx 的审片工作台，并标出所有排版隐患。
先给 ./q3_deck.pptx 冻结初版基线，只更新第 4 页数据，并校验其余页面零漂移。
重新运行构建脚本前，先检查是否有未处理的审片批注或外部手改。
```

### 方式二：单独安装 Agent Skill 或 CLI

```bash
# 安装 Agent 审片标准工作流（适配 Antigravity、Claude Code、Codex 等）
npx skills add crrisugi/harness-slide

# 或通过 uv 全局安装 CLI 与 MCP Server
uv tool install git+https://github.com/crrisugi/harness-slide.git
```

### 方式三：30 秒本地跑通自带双版本 Demo

```bash
git clone https://github.com/crrisugi/harness-slide.git
cd harness-slide
uv sync --extra dev

# 生成脱敏双版本演示文稿（含插页、双栏改写、表格、备注与页码顺延）
uv run python examples/generate_demo_pair.py ./scratch_demo

# 提取自然阅读流台账 + 确定性静态排版体检（无需安装 Office）
uv run harness-slide preview ./scratch_demo/v1.pptx -o ./scratch_demo/preview --lint --json

# 执行跨版本视觉与语义对比（自动屏蔽页脚页码变化，校验非目标页零漂移）
uv run harness-slide diff ./scratch_demo/v1.pptx ./scratch_demo/v2.pptx \
  -o ./scratch_demo/diff --expect-only 2,3 --ignore-footer --lint --json
```

---

## 按能力分层的环境要求

静态排版体检与 OOXML 文本提取仅依赖 Python，无需任何办公软件；高精度出图则直接调用宿主机真机引擎（不提供失真的浏览器近似草稿），并通过 `doctor` 明确提示环境就绪情况：

| 能力模块 | 环境要求 | 说明 |
| :--- | :--- | :--- |
| **静态排版审计、文本提取与结构 Diff** | **Python >= 3.10**（推荐 `uv`） | 纯 OOXML 解析，毫秒级完成，零外部软件依赖 |
| **Windows 高保真渲染** | **Microsoft PowerPoint** 或 **WPS 演示** | 懒启动专属 STA COM 热机、临时副本零锁、空闲 10 分钟休眠与四道防误关锁 |
| **macOS / Linux 渲染** | **LibreOffice (`soffice`)** | 按次独立临时配置目录无状态导出 PDF + 内置 `pypdfium2` 按需栅格化 |

一键检测本机可用渲染后端及指定 `.pptx` 的缺失字体风险：

```bash
harness-slide doctor path/to/deck.pptx
```

---

## 为什么选择 `harness-slide`？

| 核心能力 | `harness-slide` | 纯前端 JS 查看器 (`pptxjs`, `pptxdiff`) | 单文件 Agent 技能 (`anthropics/skills`, `PPTAgent`) | PDF 视觉对比工具 (`diff-pdf`, `ooxml-cli`) |
| :--- | :---: | :---: | :---: | :---: |
| **真机 Office / LibreOffice 保真渲染**（临时副本零锁 + 字体体检） | ✅ | ❌ 浏览器 DOM 近似重绘 | 仅 LibreOffice | 仅 LibreOffice / PDF |
| **跨版本页级对齐 + 变更语义标签**（`moved`, `resized`, `text_edited`, `style_changed`） | ✅ | 仅文本 / XML | ❌ | ❌ 仅按页码 1:1 对应 |
| **像素零漂移断言 + 外部手改防护**（`--expect-only`, `--ignore-footer`） | ✅ | ❌ | ❌ | 仅全局阈值 |
| **原生 MCP App `aux_pane` 审片**（无损 WebP、WebGL2 热力图、OOXML 吸附批注） | ✅ | 仅 JS 渲染查看 | ❌ 仅散装 JPG | ❌ |
| **确定性静态排版 Lint**（出界、重叠、Z-order 遮挡、文本溢出） | ✅ | ❌ | 部分支持 | ❌ |

---

## 进阶用法：多轮 CLI 增量守护与 CI 门禁

在构建脚本或自动化流水线中组合 `freeze` 与 `sync`，可确保高频迭代既不误伤非目标页，也不会冲掉人工微调：

```bash
# 1. 冻结初版基线（默认存放在系统临时目录，零污染业务仓库）
harness-slide freeze deck.pptx --state-dir /tmp/hs_state

# 2. 动前检查是否有人在外部软件里手动修改过原文件（检测到手改返回 exit code 2）
harness-slide sync deck.pptx --state-dir /tmp/hs_state --check-external-edits --json

# 3. 仅校验目标页变更及是否引入新的排版问题
harness-slide sync deck.pptx --state-dir /tmp/hs_state \
  --slides 7,8 --expect-only 7,8 --lint --json
```

---

## 命令手册与项目结构

<details>
<summary>展开查看：完整 CLI / MCP 工具表、仓库目录与开发校验命令</summary>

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
| `open_workbench` | 模型 + `aux_pane` | 打开工作台（`publish=False` 自动冻结基线）、双版本对比（`before_pptx_path`）或收敛后原地热更新（`publish=True`） |
| `verify_slides` | 仅模型 (`model`) | 后台静默执行像素/文本比对、零漂移校验与静态排版 Lint，不触碰侧边栏 |
| `check_pre_edit_status` | 仅模型 (`model`) | 改稿前静默检查未处理（`open` / `addressed`）批注及磁盘外部手改 |
| `resolve_review_annotations` | 仅模型 (`model`) | 将 AI 已处理批注标为 `addressed`（或重开为 `open`）；最终 `resolved` 销账权仅归人类审阅者 |
| `list_available_decks` / `load_deck` | 仅前端 (`app`) | 侧边栏内扫描工作区与最近打开 `.pptx` 的单文件切换器 |
| `get_slide_image` / `get_slide_shapes` | 仅前端 (`app`) | 按需拉取无损/缩略 WebP 图像与单页 OOXML 形状几何索引（零占用模型上下文） |
| `save_annotation` / `delete_annotation` / `resolve_annotations` | 仅前端 (`app`) | 原子读写 `<state_dir>/annotations.json` 三态批注（`open` / `addressed` / `resolved`） |

### 仓库结构与本地验证

```text
harness-slide/
├── plugin.json / mcp_config.json    # Antigravity / MCP Apps 插件清单
├── skills/harness-slide/SKILL.md    # 面向终端用户的 Agent 审片 SOP
├── src/harness_slide/               # Python 核心包（CLI、MCP 服务、OOXML 解析、对齐、Lint、像素对比与渲染）
├── ui/                              # TypeScript + WebGL2 前端源码（编译为单文件 templates/mcp_workbench.html）
├── examples/generate_demo_pair.py   # 脱敏双版本演示生成器
├── docs/01_架构与MVP设计蓝图.md       # 架构与接口契约设计蓝图
└── tests/                           # pytest 自动化回归套件（M1–M8）与程序化 OOXML 夹具
```

运行测试与重建单文件前端视图：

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
