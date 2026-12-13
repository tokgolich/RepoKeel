# RepoKeel

> **One repo. One keel. Every agent.**  
> 零配置、跨 AI Agent 的仓库治理与多 Agent 协作龙骨（兼容 **Claude Code / Codex / Gemini CLI / Antigravity / Cursor**）。

[English](./README.en.md) · [Skill 路由规范](./SKILL.md) · [升级清单](./MIGRATIONS.md) · [变更日志](./CHANGELOG.md)

---

## 为什么做 RepoKeel？

当多个 AI 编程 Agent（或单个 Agent 跨多轮会话）共同开发同一个仓库时，最常遇到四个痛点：
- `AGENTS.md`、`CLAUDE.md`、`GEMINI.md` 各自漂移成互相矛盾的副本；
- 所有项目一刀切套重型多 Agent 流程，单人项目甚至因为“必须由另一个 Agent 复查”而死锁；
- 开源仓库被内部 `HANDOFF.md` / `tasks/` / `handoff/` 污染，或者放进 `.gitignore` 后在改名/迁移时因 `git clone` 误删全部本地工作文档；
- 靠大模型手抄模板、连敲多条 Git 命令模拟并发认领，极易产生竞态和污染暂存区。

**RepoKeel** 的核心思路：**把决策权留给 Agent，把确定性执行交给零依赖 Python 脚本**。

---

## 核心特性

- **单源总控（`AGENTS.md` ≤ 200 行）**：自动建立 `CLAUDE.md` / `GEMINI.md` 软链接；在 Windows 或 `core.symlinks=false` 环境下自动降级为 `@AGENTS.md` 实体导入文件，并能拦截失效字面量软链。
- **三档正交治理等级**：
  | 能力项 | `Lite`（单人/单 Agent） | `Standard`（常规工程） | `Parallel`（多 Agent 并行） |
  |---|:---:|:---:|:---:|
  | `AGENTS.md` + 入口软链/降级 | ✓ | ✓ | ✓ |
  | `HANDOFF.md` + 分 Agent 只追加日志 | ✓ | ✓ | ✓ |
  | `docs/` 9 类归档 + A/B/C 文档门禁 | ✓ | ✓ | ✓ |
  | `tasks/` 任务卡与写入边界 | — | 按需 | ✓ |
  | `docs/AGENT-PROTOCOL.md`（≤ 80 行） | — | 按需 | ✓ |
  | `claim.py` 并发认领 + `.worktrees/` 隔离 | — | 按需 | ✓ |
- **开源仓零污染 OSS 模式**：自动识别含 `LICENSE` 等开源仓，将根锚定规则写入 `.git/info/exclude`，**不修改公开 `README.md` 与 `.gitignore`**，跑完 `git status --porcelain` 保持完全干净，并内置本地忽略文件迁移防丢红线。
- **代码特征加权 Profile**：基于真实依赖与目录结构自动匹配 `Profile A`（软件研发）/ `B`（金融风控）/ `C`（自媒体内容）/ `D`（AI 与自动化），避免纯关键词误判。
- **4 个零外部依赖 Python 脚本**：
  - `scripts/detect.py`：严格只读侦察（Git / Monorepo / OSS / Profile / 软链能力）。
  - `scripts/bootstrap.py`：幂等初始化与显式增量升级，带软链越界写入防护与 `--dry-run` 预览。
  - `scripts/claim.py`：并发安全任务认领（`<agent>#<instance>` 身份、跨 worktree 共享锁、独立 `GIT_INDEX_FILE` + 主 index 同步、状态机与角色校验、绝不执行 `git reset --hard`、OSS 自动切本地锁模式）。
  - `scripts/validate.py`：程序化验收（行数、软链/降级、`.gitignore` 源码误伤、OSS 规则与任务卡 `write_scope` 重叠检测）。

---

## 快速开始

### 1. 安装为全局 Agent Skill

只需克隆一次并软链到你的 AI 工具全局技能目录：

```bash
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel

# Claude Code
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel

# Codex
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel

# Antigravity / Gemini
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel
```

### 2. 直接对 AI 说一句话（无需手动敲任何 Python 命令）

在 Claude Code / Codex / Antigravity 里打开任意项目，直接说一句话即可——**底层的 Python 侦察、落地与验收脚本全由 AI Agent 在后台自动执行**：

- **初始化新/老项目**：
  > `/repokeel 帮我初始化这个项目的协作规范`
- **增量升级旧规范**：
  > `/repokeel 帮我把当前项目的协作规范升级到最新版`
- **只读体检诊断**：
  > `/repokeel 只读检查一下这个仓库的规范有没有问题`
- **跨领域动态扩展**：
  > `/repokeel 这个项目要新增 AI Agent 自动化模块，帮我激活 Profile D`

---

## 进阶：直接命令行 / CI 集成（可选）

日常使用**完全无需手动运行**以下脚本（由 Agent 自动调用）。如果你希望在 GitHub Actions 或自定义脚本中直接集成，可手动调用：

```bash
python3 scripts/detect.py /path/to/your-project
python3 scripts/bootstrap.py /path/to/your-project --summary "一句话项目定位" --dry-run
python3 scripts/validate.py /path/to/your-project
python3 scripts/claim.py claim /path/to/your-project tasks/T001-core.md --agent codex --instance 1
```

---

## 运行回归测试

内置 15 场景回归测试集（仅需 Python 3.10+ 标准库）：

```bash
python3 tests/test_skill.py
```

---

## 开源协议

[MIT License](./LICENSE)
