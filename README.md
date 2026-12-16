# RepoKeel

> **让不同的 AI 编程助手，接得上彼此的活；一句话叫 Codex 隔离写、Claude 独立审，还不会把开源仓弄脏。**  
> *One repo. One keel. Every agent.*

[English](./README.en.md) · [Skill 路由规范](./SKILL.md) · [升级清单](./MIGRATIONS.md) · [变更日志](./CHANGELOG.md)

---

## 平时怎么用？（直接说人话，无需手动敲命令）

装好之后，在 Claude Code、Codex、Antigravity 或 Gemini CLI 里直接像平时聊天一样开口就行——**底层所有侦察、隔离、认领与校验脚本都由 AI 在后台自动跑完**：

- **“帮这个项目搭一套 AI 协作规范”** — 自动识别技术栈和开源状态，统一好 `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`，不反问填表。
- **“接手昨天 Claude 没做完的活”** — 只读汇总当前阶段、已敲定的决策、未提交改动和活跃任务，3 秒无缝接着干。
- **“把 T001 交给 Codex 去写”** — 自动原子认领、自动开独立 `.worktrees/T001` 物理隔离工作区、带上写入边界把 Codex 叫过来干活，不碰你的主目录。
- **“先把这个需求写成规格和设计”** — 按模板生成需求规格（验收标准逐条编号）和技术设计，确认后拆任务卡；派给 Codex 时自动带上规格，审查时逐条核对验收标准。
- **“出了线上事故，写个复盘”** — Profile A 带按需启用的运维规范和模板：无责复盘 `templates/POSTMORTEM.md`、故障操作手册 `templates/RUNBOOK.md`、技术债清单 `templates/TECH-DEBT.md`；不需要的项目不多一个文件。
- **“让 Claude 审一下刚才的改动”** — 自动带上 `git diff` 和分级审查清单拉起 Claude 做只读复查，标明实查还是推测，不改你任何代码。
- **“今天先到这里，帮我写好交接”** — 自动按 Agent 追加结构化交接日志，明天换谁来都不失忆。
- **“检查一下这个仓库的规范有没有问题”** — 程序化核验行数、软链、日志只追加、未清理 worktree 和开源仓零污染状态。

---

## 10 秒安装

### 方式一：直接发一句话给你的 AI 助手（推荐）

```text
帮我安装这个 skill：https://github.com/tokgolich/RepoKeel
```

### 方式二：手动克隆并软链（多工具共享同一份）

```bash
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel

# Claude Code
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel

# Codex
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel

# Antigravity / Gemini
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel
```

*(零第三方依赖，只需本机 Python 3.10+；Windows 若无 `python3`，助手会自动改用 `py -3`。)*

---

## 为什么值得用？

| 常见痛点 | 没有 RepoKeel 时 | 装上 RepoKeel 后 |
|---|---|---|
| 换工具接手 | 昨天 Claude 写到一半，今天换 Codex 全失忆，甚至推翻已定方案 | 一句话 `resume`，立刻掌握阶段、已锁决策、未提交改动与任务进度 |
| 多 AI 并行写代码 | 两个 Agent 改到同一个文件、抢任务互相覆盖、污染暂存区 | 自动开独立 `.worktrees/` 物理隔离 + 独立 index 原子认领 + 写入边界校验 |
| 给开源仓写内部笔记 | 内部 `HANDOFF.md` / `tasks/` 弄脏公开仓库，或写进 `.gitignore` 后改目录时误删 | 自动识别开源仓，根锚定写入 `.git/info/exclude`，`git status` 100% 干净 + 迁移防丢红线 |
| 单人项目流程太重 | 强迫单人项目走重型多 Agent 审批，卡死在 `review` | 自动按需分三档（单人接力 / 常规工程 / 多 Agent 并行），单人可由用户本人复查解锁 |

---

## 技术机制与边界

- **原生直连三大主力 + 零代码扩展**：内置 `agents.json` 原生支持 **Codex CLI**、**Claude Code**、**Gemini CLI**（想接入其他本地 CLI，只需在 `~/.config/repokeel/agents.json` 加一条配置）。
- **三档正交治理**：
  - **单人接力（`Lite`）**：`AGENTS.md` 单源软链 + `HANDOFF.md` + `handoff/` 只追加日志，用户本人可作 Reviewer；
  - **常规工程（`Standard`）**：按需建 `tasks/` 任务卡与高风险复查；
  - **多 Agent 并行（`Parallel`）**：启用入仓精简协议 `docs/AGENT-PROTOCOL.md`（≤ 80 行）+ `claim.py` 并发认领 + `.worktrees/` 隔离 + `dispatch.py` 派活/审查。
- **四种开源仓模式（`--oss-mode`）**：
  - `exclude`（开源仓默认）：协作文件写入 `.git/info/exclude`，不改公开 `.gitignore` 和 `README.md`，公开仓零污染；调研、预研、方案草稿、技术/需求设计、原型等过程文档放 `docs/internal/`（同样只留本地），定稿且可公开的再移到 `docs/` 提交；
  - `tracked`：希望公开协作规范共享给社区，但不改写现有 `README.md`；
  - `gitignore`：显式写入 `.gitignore`；
  - `none`：私有仓默认模式。
- **行业红线按需加载**：基于真实代码与依赖特征加权匹配 `Profile A`（软件研发）/ `B`（金融防浮点与实盘隔离）/ `C`（自媒体版权与视觉质检）/ `D`（AI 成本防暴走与 Golden Cases 评测）。
- **硬安全底线**：`claim.py` 绝不执行 `git reset --hard`、独立 `GIT_INDEX_FILE` 提交后同步主 index、跨 worktree 共享锁、协调分支校验（`--coord-ref`）；`bootstrap.py` 带软链越界写入防护；Windows 无软链权限自动降级为 `@AGENTS.md`。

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
python3 scripts/release.py check /path/to/repo 2.3.0
python3 scripts/session.py resume /path/to/repo --agent codex
python3 scripts/claim.py claim /path/to/repo tasks/T001-core.md --agent codex --instance 1
python3 scripts/agent.py status /path/to/repo
python3 scripts/dispatch.py review /path/to/repo --to claude
```

### 运行回归测试

内置 **101 场景** 回归测试（含三平台 GitHub Actions CI 与文档-参数一致性 lint）：

```bash
python3 tests/test_skill.py
```

---

## 开源协议

[MIT License](./LICENSE)
