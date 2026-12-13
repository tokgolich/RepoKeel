---
name: repokeel
description: >-
  零配置初始化、增量升级或跨领域扩展项目的跨 Agent 协作与文档治理骨架（v2.0：三档治理 Lite/Standard/Parallel + 开源仓 OSS 模式 + 行业 Profile A/B/C/D + Python 确定性脚本）。自动只读侦察仓库现状，按代码特征加权匹配 Profile，通过脚本落地 AGENTS.md（≤ 200 行）、软链/降级入口、HANDOFF.md、按需协作协议与任务卡，并执行程序化验收。Use when 用户明确要求「初始化项目规范」「搭建项目协作骨架」「套用跨 Agent 工作区框架」「给这个项目补齐 AGENTS.md 和 HANDOFF.md」「升级协作规范」「动态激活新 Profile」或显式调用 /repokeel。仅讨论、评审或日常开发时不自动写入。
---

# RepoKeel（跨 Agent 仓库治理与协作龙骨 · v2.0.1）

- **当前框架版本**：`2026-12-13`（写入目标项目 `AGENTS.md` 文首，版本变更见 [MIGRATIONS.md](./MIGRATIONS.md)）
- **单一事实源**：所有规则按需从 `references/` 读取，模板从 `templates/` 渲染，确定性动作由 `scripts/` 执行，**禁止手抄大段模板或重复维护规则**。

---

## 0. 意图路由与写入边界（最高指令）

收到请求后先判断意图模式，**绝不把“阅读/评审/讨论”当成写入授权**：

| 模式 | 典型触发意图 | 允许动作 |
|---|---|---|
| `inspect` | 检查、评审、诊断本 Skill 或项目现状 | **严格只读**，零写入 |
| `init` | 明确要求初始化项目规范/骨架 | 运行 `detect.py` → `bootstrap.py` → `validate.py` |
| `upgrade` | 明确要求升级已有协作规范 | 读 `MIGRATIONS.md` → `detect.py` → `bootstrap.py --upgrade` → `validate.py` |
| `extend` | 已初始化项目新增跨领域模块/Profile | 按 [references/core.md](./references/core.md) 局部优先挂载（Lead 权限） |
| `collaborate` | 拆任务、认领、并行派单、复查合并 | 不执行初始化；直接按项目 `docs/AGENT-PROTOCOL.md` 或 [references/collaboration.md](./references/collaboration.md) 与 `scripts/claim.py` 操作 |

- **反过度询问**：确认进入 `init` 后，**禁止反问一堆填表问题**；先跑 `detect.py` 只读侦察并自主决策。唯一允许提问的场景：目录完全为空 **且** 用户没说项目做什么 → 只问一句 *“这个项目准备做什么？”*。
- **开源仓（OSS）门禁**：`detect.py` 识别到公开开源仓（如含 `LICENSE`、公开托管 remote、`projects-oss/`）时，默认启用 **OSS 模式**（协作文件写入 `.git/info/exclude` 或 `.gitignore`，**不改动公开 `README.md`**），并在汇报中亮明本地未入仓文件清单与迁移防丢红线。

---

## 1. 按需加载地图（不要整包通读）

- **通用底座 / 三档治理 / OSS 防丢红线**：[references/core.md](./references/core.md)
- **多 Agent 协作唯一事实源（Parallel 档或日常协作时读）**：[references/collaboration.md](./references/collaboration.md)
- **跨工具兼容 / Windows 软链降级 / Monorepo 根目录判定**：[references/compatibility.md](./references/compatibility.md)
- **行业 Profile（仅按 `detect.py` 命中的读取）**：
  - [A-engineering.md](./references/profiles/A-engineering.md)（软件研发）
  - [B-finance.md](./references/profiles/B-finance.md)（金融/量化风控，叠加在 A 之上）
  - [C-content.md](./references/profiles/C-content.md)（自媒体/内容生产）
  - [D-ai-automation.md](./references/profiles/D-ai-automation.md)（AI 与自动化）
- **增量升级清单**：[MIGRATIONS.md](./MIGRATIONS.md)

---

## 2. 三步确定性落地流程（`init` / `upgrade`）

### Step 1：只读侦察（必须先跑）
```bash
python3 <skill_dir>/scripts/detect.py "<target_dir>"
```
根据返回的 JSON 确认：项目根目录（含 Monorepo 判定）、Git 状态、是否 OSS、已有框架版本、代码特征加权推荐的 `profiles`、推荐治理等级（`lite` / `standard` / `parallel`）及软链支持情况。

### Step 2：脚本落地 + 精准填充业务语义
```bash
# 先预览（可选 --dry-run），再执行落地
python3 <skill_dir>/scripts/bootstrap.py "<target_dir>" \
  --name "<项目名>" \
  --summary "<一句话定位>" \
  --tier <lite|standard|parallel> \
  --profiles <A,D> \
  --oss-mode <none|exclude|gitignore> \
  [--upgrade] [--tasks "T001:首批待办"]
```
- **不硬凑任务卡**：仅当用户给出具体待办或仓库已有明确下一步时传 `--tasks`；否则 `tasks/` 留空或放 `.gitkeep`。
- 脚本落地后，按需微调 `AGENTS.md` 中的真实命令清单与业务红线（严格守住 **≤ 200 行**）。

### Step 3：程序化实证验收
```bash
python3 <skill_dir>/scripts/validate.py "<target_dir>"
```
确认全部通过：`AGENTS.md ≤ 200` 行、`docs/AGENT-PROTOCOL.md ≤ 80` 行（如有）、入口软链或 `@AGENTS.md` 降级有效、`.gitignore` 无源码误伤、任务卡 `write_scope` 无重叠、OSS 模式 ignored 清单合规。

---

## 3. 极简汇报（不刷屏）

仅输出 3 项：
1. **侦察与配置结果**：定位、技术栈、治理等级（`Lite / Standard / Parallel`）、挂载 Profile、OSS 模式与关键红线（若是升级则列升级项；非 Git 则提醒是否 `git init`）。
2. **创建/更新文件清单**（附可点击 `file://` 链接）。
3. **收尾一句**：*“骨架已就绪（当前治理等级：`<tier>`，Lead：`<lead>`）。如需调整红线、等级、目录或技术栈，直接说一句我立刻改。”*
