---
name: repokeel
description: >-
  Cross-agent collaboration, handoff, isolated git worktree dispatch, independent read-only code review, and zero-pollution OSS repo governance for Claude Code, Codex CLI, Gemini CLI, and Antigravity (single-source AGENTS.md, 3-tier governance, spec-to-design gates, zero dependencies). Use when setting up or upgrading AI repo rules, resuming or writing a handoff, dispatching tasks to Codex/Claude/Gemini, reviewing diffs read-only, or checking repo health. 让多个 AI 编程助手在同一个仓库里接得上彼此的活、隔离 worktree 并行不撞车、只读独立审查且不污染开源仓；适用于「初始化/升级项目规范」「接手/写交接」「派活给 Codex/Claude」「独立审查」「接入新 Agent」「检查仓库规范」或 /repokeel。仅讨论或评审时严格只读零写入。
---

# RepoKeel（v2.12.1）

- **当前框架版本**：`2026-12-13`（版本迁移见 [MIGRATIONS.md](./MIGRATIONS.md)）
- **交互铁律**：所有底层 Python 脚本由你自动在后台运行，**用自然聊天的口吻向用户汇报结果，不要照念命令或堆砌术语**；Windows 若无 `python3`，自动改用 `py -3`。

## 0. 意图路由与安全红线

| 意图 | 典型说法 | 执行脚本（`<skill>` 为本目录） |
|---|---|---|
| `inspect` | 检查、评审、诊断（**严格只读**） | `python3 <skill>/scripts/detect.py "<dir>" --guide` |
| `init` | 初始化项目规范/骨架 | `detect.py --guide` → `bootstrap.py` → `validate.py` |
| `upgrade` | 升级已有协作规范 | 读 `MIGRATIONS.md` → `bootstrap.py --upgrade` → `validate.py` |
| `resume` | 接手上次没做完的活（**只读**） | `python3 <skill>/scripts/session.py resume "<dir>" --agent <me>` |
| `handoff` | 今天先到这，写交接日志 | `python3 <skill>/scripts/session.py handoff "<dir>" --agent <me> --done "..." --next "..."` |
| `agent` | 查看、发现、接入或配置本机 Agent | 读 [references/agents.md](./references/agents.md)，按流程调用 `python3 <skill>/scripts/agent.py <find\|save\|probe\|consent\|prefer\|fallback\|status> ...` |
| `dispatch` | 让本机任意 AI CLI（如 Codex / Claude / Gemini 等）写、审、看（**首次使用须先问用户**） | `python3 <skill>/scripts/dispatch.py <scan\|ask\|work\|review> ...`（流程见 [references/agents.md](./references/agents.md)） |
| `spec` | 写需求规格/技术设计、确认设计、核对设计与规格一致、记录架构决策（A 档需求先走这步） | `python3 <skill>/scripts/spec.py new "<dir>" "<需求标题>"`；用户确认设计后 `spec.py confirm-design "<dir>" <规格目录>`；一致性用 `spec.py check`（机械）或 `dispatch.py review` 的设计审查模式（语义，调 Agent）；决策用 `spec.py adr "<dir>" "<决策标题>"`（流程见 Profile A 第 8 节）；复盘、Runbook、技术债按需用 `templates/POSTMORTEM.md` / `templates/RUNBOOK.md` / `templates/TECH-DEBT.md`（Profile A 第 13 节） |
| `release` | 发版、发 vX.Y.Z、打标签发布（合并 / 打标签 / 推送前须用户确认） | 读 [references/release.md](./references/release.md) 按清单执行；提交后先跑 `python3 <skill>/scripts/release.py check "<dir>" <X.Y.Z>`（只读） |
| `task` | 按技术设计建任务卡（自动编号、查写入边界重叠） | `python3 <skill>/scripts/task.py new "<dir>" "<任务标题>" --scope <路径> --spec <规格目录>` |
| `claim` | 原子认领/流转任务卡 | `python3 <skill>/scripts/claim.py <claim\|renew\|status\|release> "<dir>" <card> --agent <me>` |

- **反过度询问**：进入 `init` 后直接侦察并落地，禁止反问填表；仅当目录完全为空且用户未说明项目定位时，只问一句 *“这个项目准备做什么？”*。
- **开源仓（OSS）门禁**：检测到含 `LICENSE` 或公开托管 remote 时，默认走 `--oss-mode exclude`（协作文件与过程文档目录 `docs/internal/` 写 `.git/info/exclude`，**绝不改公开 `README.md`**；调研/方案/设计/原型等过程文档一律落 `docs/internal/`，定稿可公开的才放 `docs/`）；可选 `--oss-mode tracked`（公开协作规范但不改 README）。
- **设计与规格一致性门禁**：任务卡带 `spec:` 时，规格或设计未确认、设计的测试策略未逐条覆盖规格的 AC、或设计确认后规格正文/设计正文又被改过，`dispatch.py work` 拒绝派活，`validate.py` 对进行中的任务报错（`todo` 告警、`done` 不查）；升级后在途任务须补跑一次 `spec.py confirm-design`（见 `MIGRATIONS.md`）。
- **只读边界**：`inspect` / `resume` / `ask` / `review` 严禁改写目标仓库文件；`ask` / `review` 调用的 Agent 在仓库外的一次性副本中运行，写过一次文件的只读模板不再被信任（见 [references/agents.md](./references/agents.md) 第 3、5 节）。
- **`ask` 子集只读**：`ask` 遇到仓库超限（>512 MB / 2 万文件）或需要让对方查看被 `.gitignore` 忽略的文件（如 `tmp/` 产物）时，优先使用可重复的 `--only <相对路径>`（被忽略文件须逐个列出，见 [references/agents.md](./references/agents.md) 第 5 节）。
- **禁止绕开调度脚本**：上述方式仍无法满足时停下来问用户，**严禁绕开 `dispatch.py` 手拼底层 CLI 命令**。
- **禁止照抄 `agents.json`**：`agents.json` 不是供主 Agent 照抄手拼的命令行（若极少数情况经用户明确同意必须直接调用底层 CLI，绝不能从 `claude --tools` 删掉 `ToolSearch`，也不能用 `agy --mode plan` 当只读护栏）。
- **本机 Agent 发现与确认**：`init` / `upgrade` 结束时结合 `detect.py --guide` 的 `local_agents` 与 `agent.py find`，由主 Agent 自行判断候选并用 `--help`/`--version` 核实后一句话告知用户（零写入、不调模型）；任意 Agent 在本项目首次使用前必须先问用户并获同意后再写确认，详细流程见 [references/agents.md](./references/agents.md)。

## 1. 常用脚本调用速查

```bash
# 初始化 / 升级（支持 --dry-run，--oss-mode none|exclude|gitignore|tracked，--tier lite|standard|parallel）
python3 <skill>/scripts/bootstrap.py "<dir>" --name "<名>" --summary "<定位>" --tier <lite|standard|parallel> --profiles <A,D> --oss-mode <none|exclude|gitignore|tracked> [--upgrade]

# 规格驱动开发：需求规格 + 技术设计 → 任务卡（frontmatter 写 spec: <规格目录>）→ 派活/审查自动带上规格
python3 <skill>/scripts/spec.py new "<dir>" "<需求标题>" [--slug <ascii>]
python3 <skill>/scripts/spec.py check "<dir>" <规格目录>              # 只读：AC 覆盖、状态顺序、规格指纹
python3 <skill>/scripts/spec.py confirm-design "<dir>" <规格目录> [--by <确认人>] [--dry-run]   # 用户确认设计后：标为已确认并记录规格指纹
python3 <skill>/scripts/spec.py adr "<dir>" "<决策标题>"

# 建任务卡（自动分配 T 号；与未完成卡的 write_scope 重叠、编号重复、依赖或规格缺失时拒绝；--dry-run 只预览）
python3 <skill>/scripts/task.py new "<dir>" "<任务标题>" --scope <路径> [--scope ...] [--spec <规格目录>] [--depends T001 ...] [--reviewer <agent>] [--id T005] [--slug <ascii>] [--dry-run]

# 发版前置检查（只读：版本号位置见仓库根 release.json，缺省自动识别 package.json，以及 Python 3.11+ 下的 pyproject.toml / Cargo.toml）
python3 <skill>/scripts/release.py check "<dir>" <X.Y.Z>

# 验收（可选 --strict 供 CI 使用）
python3 <skill>/scripts/validate.py "<dir>" [--strict]

# 本机 Agent 发现、模板保存、试跑与按项目确认 / 审查方记忆 / 切换授权（详细流程见 references/agents.md）
python3 <skill>/scripts/agent.py find --name codex --name claude --name gemini --list-dirs
python3 <skill>/scripts/agent.py save <id> --readonly-args "<只读参数>" --write-args "<可写参数>" --model-args "<模型参数>" --vendor <厂商> --find <命令名> [--replace]
python3 <skill>/scripts/agent.py probe <id> [--write] [--force]
python3 <skill>/scripts/agent.py consent "<dir>" <id> [--revoke]
python3 <skill>/scripts/agent.py prefer "<dir>" --reviewer <id>
python3 <skill>/scripts/agent.py fallback "<dir>" --order <a,b> [--revoke]
python3 <skill>/scripts/agent.py status "<dir>"

# 一句话派活 / 独立只读审查 / 咨询其他模型（支持本机任意可非交互运行的 AI CLI，内置 codex / claude / gemini 模板；首次使用须先问用户确认）
python3 <skill>/scripts/dispatch.py scan
python3 <skill>/scripts/dispatch.py work "<dir>" tasks/T001-xxx.md --to codex --worktree
python3 <skill>/scripts/dispatch.py review "<dir>" [--to claude] [--card tasks/T001-xxx.md] [--implementer <id>]
python3 <skill>/scripts/dispatch.py review "<dir>" --spec <规格目录> [--to codex]   # 设计审查：只读核对 design.md 是否忠实于 spec.md（不带 Diff）
python3 <skill>/scripts/dispatch.py ask "<dir>" --to gemini --prompt "<问题>"
python3 <skill>/scripts/dispatch.py ask "<dir>" --to claude --only <相对路径> --prompt "<问题>"
```

## 2. 按需深入阅读（不要整包通读）

- 通用底座 / 三档治理 / OSS 防丢红线：[references/core.md](./references/core.md)
- 多 Agent 协作与审查协议：[references/collaboration.md](./references/collaboration.md)
- 本机 Agent 发现、接入与切换流程：[references/agents.md](./references/agents.md)
- 跨工具软链降级与 Monorepo 判定：[references/compatibility.md](./references/compatibility.md)
- 行业 Profile（仅按 `detect.py` 命中读取）：[A-engineering](./references/profiles/A-engineering.md) · [B-finance](./references/profiles/B-finance.md) · [C-content](./references/profiles/C-content.md) · [D-ai-automation](./references/profiles/D-ai-automation.md)
