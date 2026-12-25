# RepoKeel

> **让不同的 AI 编程助手接得上彼此的活；一句话叫 Codex 在隔离 worktree 里写、Claude 在一次性只读副本里审，还不会把开源仓弄脏。**
>
> *One repo. One keel. Every agent.*

[![CI](https://github.com/tokgolich/RepoKeel/actions/workflows/test.yml/badge.svg)](https://github.com/tokgolich/RepoKeel/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/tokgolich/RepoKeel)](https://github.com/tokgolich/RepoKeel/releases/latest)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)](./scripts/detect.py)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-2ea043)](./scripts/detect.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)

[English](./README.md) · [在线文档](https://tokgolich.github.io/RepoKeel/zh/) · [Skill 路由规范](./SKILL.md) · [变更日志](./CHANGELOG.md) · [升级清单](./MIGRATIONS.md)

---

**RepoKeel** 是一个零依赖、轻量级的 **Agent Skill**（纯 Python 3.10+ 标准库，MIT 协议），原生面向 **Claude Code**、**Codex CLI**、**Gemini CLI** 与 **Antigravity**。它专注在**仓库层**解决多 AI 编程的 3 个日常痛点：**① 换助手接手就失忆、② 多 Agent 并行改同一文件撞车、③ 给开源仓写内部协作笔记弄脏 `git status`**。

![RepoKeel 终端演示：开源仓零污染初始化、保持 git status 干净、跨 Agent 只读接手与严格规范校验](./assets/demo.gif)

---

## 10 秒安装

### 方式一：Agent Skills 标准命令（推荐，跨工具通用）

```bash
npx skills add tokgolich/RepoKeel
```

### 方式二：Claude Code 插件市场一步安装

```text
/plugin install repokeel --marketplace tokgolich/RepoKeel
```

### 方式三：直接发一句话给你的 AI 助手

```text
帮我安装这个 skill：https://github.com/tokgolich/RepoKeel
```

### 方式四：手动克隆并软链（多工具共享同一份）

```bash
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel

# Claude Code
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel

# Codex
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel

# Antigravity / Gemini
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel
```

*(零第三方依赖，只需本机 Python 3.10+；跨 Ubuntu / macOS / Windows 实测通过，Windows 若无 `python3`，助手会自动改用 `py -3`。)*

---

## 工作原理一览

```mermaid
flowchart LR
    U["你（直接说人话）"] --> L["主 Agent（Claude / Codex / Gemini / Antigravity）"]
    L --> S["RepoKeel 零依赖 Python 脚本"]
    S --> G["单源 AGENTS.md<br/>（CLAUDE.md / GEMINI.md 软链）"]
    S --> W["物理隔离写入<br/>.worktrees/T001 + 原子认领"]
    S --> R["严格只读审查<br/>仓库外一次性副本（支持 --only）"]
    S --> O["开源仓零污染<br/>.git/info/exclude + docs/internal/"]
```

---

## 平时怎么用？（直接说人话，无需手动敲命令）

装好之后，在 Claude Code、Codex、Antigravity 或 Gemini CLI 里像平时聊天一样开口就行——**底层所有侦察、隔离、认领与校验脚本都由 AI 在后台自动跑完**：

- **“帮这个项目搭一套 AI 协作规范”** — 自动识别技术栈和开源状态，统一好 `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`，不反问填表。
- **“接手昨天 Claude 没做完的活”** — 只读汇总当前阶段、已敲定的决策、未提交改动和活跃任务，3 秒无缝接着干。
- **“把 T001 交给 Codex 去写”** — 自动原子认领、自动开独立 `.worktrees/T001` 物理隔离工作区、带上写入边界把 Codex 叫过来干活，不碰你的主目录。
- **“先把这个需求写成规格和设计”** — 按模板生成需求规格（验收标准逐条编号）和技术设计，确认后拆任务卡；派给 Codex 时自动带上规格，审查时逐条核对验收标准。
- **“出了线上事故，写个复盘”** — Profile A 带按需启用的运维规范和模板：无责复盘 `templates/POSTMORTEM.md`、故障操作手册 `templates/RUNBOOK.md`、技术债清单 `templates/TECH-DEBT.md`；不需要的项目不多一个文件。
- **“让 Claude 审一下刚才的改动”** — 自动带上 `git diff` 和分级审查清单（`templates/REVIEW.md`）在仓库外的一次性只读副本里拉起 Claude 做复查，绝不改你任何代码。
- **“让 Claude 只看 `tmp/` 里这几个文件给意见”** — 通过可重复的 `dispatch.py ask --only <相对路径>` 只复制指定文件到无 `.git` 的安全子集副本，不拷贝几 GB 整仓也不泄露敏感文件。
- **“今天先到这里，帮我写好交接”** — 自动按 Agent 追加结构化交接日志，明天换谁来都不失忆。
- **“检查一下这个仓库的规范有没有问题”** — 程序化核验行数、软链、日志只追加、未清理 worktree 和开源仓零污染状态。

---

## 为什么选 RepoKeel？（同类方案对比）

| 维度 | 纯手写 `AGENTS.md` | 单 IDE 规则文件 | 重型多 Agent 编排框架 | **RepoKeel** |
|---|---|---|---|---|
| 跨工具接力（`Claude ↔ Codex ↔ Gemini`） | 手动复制粘贴 | 绑定单一 IDE | 需搭服务端/数据库 | **一句话 `resume` / `handoff` + 单源软链** |
| 多 Agent 并行防撞车 | 无 | 无 | 需常驻调度进程 | **独立 `GIT_INDEX_FILE` 原子认领 + `.worktrees/` + 写入边界校验** |
| 跨 Agent 严格只读审查 | 靠提示词“求别改文件” | 不支持 | 视实现而定 | **仓库外一次性副本 + 哈希核验 + `readonly_tainted` 写过即熔断** |
| 开源仓零污染 | 弄脏 `git status` 或 `.gitignore` | 弄脏仓库 | 常新增配置目录 | **根锚定 `.git/info/exclude` + 本地 `docs/internal/`，公开仓零脏文件** |
| 运行依赖与成本 | 无 | 绑定 IDE | Node/Python/Docker/额外 Key | **纯 Python 3.10+ 标准库，零外部依赖，直接复用本机已登录 CLI** |

> **什么时候不该用 RepoKeel？** RepoKeel 刻意守住**单仓库、轻量级契约/隔离/门禁底座**的定位。如果你需要常驻后台任务队列、跨多仓自动调度引擎或统一额度管理平台，建议把 RepoKeel 作为仓库侧底座配合外层编排系统使用，而不是指望它变成重型守护进程。

---

## 技术机制与硬安全底线

- **原生直连三大主力 + 零代码扩展**：内置 `agents.json` 原生支持 **Codex CLI**、**Claude Code**、**Gemini CLI**（另在 [references/agents.md](./references/agents.md) 提供经实测验证的 **Antigravity CLI（`agy`）** 模板）；想接入其他本地 CLI，只需在 `~/.config/repokeel/agents.json` 加一条配置。
- **逐项目用户授权 + 防篡改只读隔离**：任意 CLI 首次用于某仓库前必须经用户显式授权（`agent.py consent`）。`ask` / `review` 始终在仓库外一次性副本运行，自动跳过指向仓外的逃逸软链（`skipped_links`），且只读模板只要写过一次文件就会被永久标为 `readonly_tainted` 拒绝复用。
- **防 Token 异常暴涨与子集只读（`ask --only`）**：内置 `claude` 只读模板保留 `ToolSearch`，维持 MCP 按需延迟加载、避免全量灌入全部 MCP Schema（`agent.py save` / `probe` 若检测到漏配会自动输出 `warnings` 告警）。面对超大仓（>512 MB）或被 `.gitignore` 忽略的产物，可用 `dispatch.py ask --only` 复制到无 `.git` 的普通目录副本，并自动拦截软链、`.git`、被忽略目录和常见凭据/私钥名（`.env*`、`*.pem`、`*.key`、`id_*`）。
- **三档正交治理**：`Lite`（单人接力）/ `Standard`（常规工程）/ `Parallel`（多 Agent 并行，启用 `docs/AGENT-PROTOCOL.md`、`claim.py`、`.worktrees/`、`dispatch.py`）。
- **四种开源仓模式（`--oss-mode`）**：`exclude`（开源仓默认，写入 `.git/info/exclude` 且过程文档落本地 `docs/internal/`，不改公开 `README.md` 与 `.gitignore`）、`tracked`、`gitignore`、`none`。
- **行业红线按需加载**：基于真实代码与依赖特征加权匹配 `Profile A`（软件研发）/ `B`（金融防浮点与实盘隔离）/ `C`（自媒体版权与视觉质检）/ `D`（AI 成本防暴走与 Golden Cases 评测）。
- **Git 与跨平台安全**：`claim.py` 绝不执行 `git reset --hard`、独立 `GIT_INDEX_FILE` 提交后同步主 index、跨 worktree 共享锁、协调分支校验（`--coord-ref`）；`bootstrap.py` 带软链越界写入防护；Windows 无软链权限自动降级为 `@AGENTS.md`。

---

## 常见问题（FAQ）

### 昨天用 Claude Code 写到一半，今天换 Codex 怎么无缝接手？
收尾时让助手跑一次 `session.py handoff`（或直接说“写交接”），它会按 Agent 只追加写入 `handoff/` 并刷新 `HANDOFF.md`。第二天换 Codex、Claude Code、Gemini CLI 或 Antigravity 打开同一仓库，直接说“接手昨天没干完的活”，`session.py resume` 会秒级汇总已锁决策、未提交改动与活跃任务卡。

### 多个 AI 编程助手怎么用 git worktree 并行写代码不撞车？
切到 `Parallel` 档并用 `task.py new ... --scope src/auth/` 建任务卡，再通过 `dispatch.py work "<repo>" tasks/T001.md --to codex --worktree` 派活：脚本会通过独立 `GIT_INDEX_FILE` 原子认领、自动开 `.worktrees/T001/` 隔离目录，并在执行后核验所有改动是否越出 `write_scope`。

### 在开源项目里怎么用 `AGENTS.md` / `HANDOFF.md` 而不污染 `git status`？
RepoKeel 会通过 `LICENSE` 或公开 remote 自动识别开源仓并默认采用 `--oss-mode exclude`，把 `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`、`HANDOFF.md`、`handoff/`、`tasks/`、`docs/internal/` 全部根锚定写入 `.git/info/exclude`，既不改 `.gitignore`，也不碰公开 `README.md`。

### 怎么让 Claude 做严格只读代码审查，或者在超大仓库里避免暴耗 Token？
常规 diff 审查用 `dispatch.py review "<repo>"`，超大仓或需看被忽略的 `tmp/` 产物用 `dispatch.py ask "<repo>" --to claude --only <相对路径>`。两者均在仓库外一次性副本运行，内置模板保留 `ToolSearch` 维持 MCP 延迟加载，不触发全量 MCP Schema 注入，也不存在改写主仓风险。

### 运行 RepoKeel 需要安装 Node.js、Docker 或额外配置 API Key 吗？
不需要。`scripts/` 下 10 个核心脚本全部采用 **Python 3.10+ 纯标准库**，零第三方依赖，直接调用你本机已装好并登录的 AI CLI（`npx skills add` 仅作为可选的一键安装方式）。

---

## 进阶：底层脚本与 CI 集成（可选）

普通用户无需手动执行。以下 10 个零依赖脚本可供 CI 或自定义流程直接调用：

```bash
python3 scripts/detect.py /path/to/repo --guide
python3 scripts/bootstrap.py /path/to/repo --summary "一句话定位" --dry-run
python3 scripts/validate.py /path/to/repo --strict
python3 scripts/spec.py new /path/to/repo "用户登录"
python3 scripts/spec.py check /path/to/repo docs/internal/specs/20261215-login
python3 scripts/task.py new /path/to/repo "用户登录" --scope src/auth/
python3 scripts/release.py check /path/to/repo 2.12.0
python3 scripts/session.py resume /path/to/repo --agent codex
python3 scripts/claim.py claim /path/to/repo tasks/T001-core.md --agent codex --instance 1
python3 scripts/agent.py status /path/to/repo
python3 scripts/dispatch.py review /path/to/repo --to claude
python3 scripts/dispatch.py ask /path/to/repo --to claude --only README.md --prompt "总结该文件"
```

### 运行回归测试

内置 **109 场景** 离线回归测试（含三平台 GitHub Actions CI 与文档-参数一致性 lint）：

```bash
python3 tests/test_skill.py
```

---

## 参与贡献、安全与开源协议

- 欢迎贡献代码或已验证的 CLI 模板 — 见 [CONTRIBUTING.md](./CONTRIBUTING.md)
- 安全边界与私密漏洞反馈 — 见 [SECURITY.md](./SECURITY.md)
- 基于 [MIT License](./LICENSE) 开源
