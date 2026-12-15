# Core 通用底座、三档治理等级与开源仓红线

所有项目均必选 Core 通用底座，并按项目规模正交选择一个**治理等级**，按业务领域挂载一个或多个 **Profile**。

---

## 1. 三档治理等级（与行业 Profile 正交）

避免“小脚本背重型官僚流程”或“单 Agent 无法合法 `done` 的死锁”：

| 能力项 | `Lite`（单人/单 Agent 接力） | `Standard`（中小型/按需协作） | `Parallel`（多 Agent 并行） |
|---|:---:|:---:|:---:|
| `AGENTS.md`（≤ 200 行）+ 入口软链/降级 | 必选 | 必选 | 必选 |
| `HANDOFF.md` + `handoff/` | 必选 | 必选 | 必选 |
| `docs/` 归档与 A/B/C 门禁 | 必选 | 必选 | 必选 |
| `tasks/` 任务卡 | — | 按需 | 必选 |
| `docs/AGENT-PROTOCOL.md`（≤ 80 行） | — | 按需 | 必选（入仓） |
| 独立 Reviewer | **用户本人可作 Reviewer** | 高风险/A 档需复查 | 必选（`Reviewer ≠ Worker`） |
| 租约认领与 `.worktrees/` 隔离 | — | 按需 | 必选 |

- **默认选档**：单人脚本/轻量工具/内容库默认 `Lite`；常规工程项目默认 `Standard`；明确多 Agent 并行或已存在 `tasks/` + `.worktrees/` 时选 `Parallel`。
- **随时升档**：运行期需要多 Agent 并行时，直接升档至 `Parallel` 并更新 `AGENTS.md` 文首 `治理等级`。

---

## 2. 开源仓（OSS）模式与本地忽略文件防丢红线

当 `detect.py` 检测到公开开源仓特征（含 `LICENSE` 或公开托管 remote，如 GitHub / GitLab / Gitee / Codeberg / Bitbucket）时：

1. **四种 OSS 模式**：
   - `exclude`（默认推荐）：将根锚定规则写入 **`.git/info/exclude`**（仅本机生效，既不提交也不污染公开 `.gitignore` 和 `README.md`）；
   - `gitignore`：显式写入 `.gitignore` 并注明“仅本地保留”，不改公开 `README.md`；
   - `tracked`：协作文件正常入公开仓共享，写通用 `.gitignore`（不含协作文件忽略），同样**不擅自改动公开 `README.md`**；
   - `none`：非开源私有仓默认模式。
2. **公开文档与内部过程文档分离**（`exclude` / `gitignore` 模式）：
   - `docs/internal/`：调研、预研、研究笔记、方案草稿、技术设计、需求设计、原型等过程文档，随协作文件一起根锚定忽略，**只留本地、绝不入公开仓**；
   - `docs/`（`internal/` 以外）：定稿且愿意公开的文档（架构说明、ADR 定稿、使用指南等），正常提交；
   - 过程文档定稿后，确认可公开再从 `docs/internal/` 移到 `docs/`；`validate.py` 逐个文件检查 `docs/internal/` 是否被忽略，并对其中已被 Git 跟踪的文件报错（忽略规则对已跟踪文件无效，需用户确认后 `git rm --cached` 或移出）；`--upgrade` 沿用 `AGENTS.md` 已记录的 OSS 模式；`tracked` / `none` 模式不建该目录。
3. **不擅自改写公开 `README.md`**：OSS 模式下绝不往面向外部用户的 `README.md` 里塞内部 Agent 交接话术。
4. **本地未入仓文件迁移/改名防丢红线（最高红线）**：
   - 凡包含被 `.gitignore` 或 `.git/info/exclude` 忽略的本地工作文件（如协作文档、过程设计稿、`.env`、本地数据库）的仓库：
   - **严禁使用 `git clone` + `rm -rf <旧目录>` 的方式做目录改名或迁移**（`git clone` 会直接丢失全部未入库/被忽略文件！）；
   - 改名或迁移前**必须先执行 `git status --ignored --short`** 盘点全部被忽略文件；优先使用原地 `mv`（随后修复/重建 `.worktrees/`），或在删除旧目录前将全部所需 ignored 文件完整同步并逐项核对字节数。

---

## 3. 标准目录骨架与卫生约定

- `AGENTS.md`：总控规范与交接起点（唯一事实来源，严格 **≤ 200 行**）。
- `CLAUDE.md` / `GEMINI.md`：指向 `AGENTS.md` 的软链接（不支持软链环境见 `compatibility.md`）。
- `HANDOFF.md`：状态看板（当前阶段、已敲定决策、目录状态、任务总览、最近 10 条日志索引）。
- `handoff/`（含 `archive/`）：分 Agent 只追加会话日志 `handoff/YYYY-MM-DD-<agent>.md`；超 14 天归档至 `archive/`。
- `tasks/`（Standard 按需 / Parallel 必选）：一任务一卡 `tasks/T<三位序号>-<简称>.md`。
- `docs/`：项目文档库（9 大类：调研、设计 RFC、方案、复盘分析（模板 `templates/POSTMORTEM.md`）、评测实验、排错 Runbook（模板 `templates/RUNBOOK.md`）、合规风控、路线图需求池、ADR 决策记录）；前期保持扁平，超 15~20 篇再拆子目录；优先 `YYYYMMDD-主题简称.md`。开源仓（`exclude` / `gitignore` 模式）的过程文档放本地专用的 `docs/internal/`，见第 2 节。
- `outputs/`（按需）：需交付/复查/合并的正式产物（不得只放在 `tmp/`）。
- `samples/`、`shared/`（按需）：参考样本/回归用例与跨模块共享资产。
- `tmp/`、`.worktrees/`：临时产物与并行 worktree（被忽略，用完即清）。
- **空目录卫生**：仅当目录初始化结束时仍为空才放 `.gitkeep`（`tmp/` 除外）；已写入真实文件的目录不放 `.gitkeep`；对已有业务目录只登记、不移动、不删除。

---

## 4. 文档先行门禁（A/B/C 三挡）与防膨胀 4 条

1. **挡位 A（先出方案、获用户确认再动手）**：新项目/新模块/重大架构改版、核心链路重构、ADR/路线图/风控方案、任何不可逆变更/外部扣费/生产或实盘影响。软件研发项目（Profile A）的「方案」即需求规格 + 技术设计，按 `profiles/A-engineering.md` 第 8 节用 `spec.py` 建档。
2. **挡位 B（可直接执行，但必须落盘 `docs/` 才算完成）**：正式调研、基准评测/对照实验、复盘 Post-mortem（按 `templates/POSTMORTEM.md`）、耗时解决的通用排错。开源仓（`exclude` / `gitignore` 模式）的过程稿按第 2 节分流落 `docs/internal/`，定稿可公开的才放 `docs/`。
3. **挡位 C（豁免，直接干活）**：只读问答、小修补、用户明确口头豁免。
4. **判档与覆盖权**：AI 自动判档并一句话亮明；灰色地带先问一句；用户一句话随时升降档。
5. **防膨胀 4 条**：先讨论后落盘；一主题一活文档（原地更新，禁 `v2`/`讨论2` 碎片）；先查重再更新最后新建；够份量才入库。

---

## 5. 交付前实证验收、收尾 3 项 DoD 与通用红线

- **实证验收**：严禁只看退出码 `0` 盲目报喜（代码实跑测试/构建、数据核对口径、视觉看图/抽帧、目录改动验相对链接）。
- **收尾 3 项 DoD 防漂移门禁**（每次架构/流程/目录/命令变更收尾必查，禁伪同步）：
  1. **活文档正文核对**：同步 `docs/` 中流程图、目录树、配置示例与已推翻段落；
  2. **规范入口核对**：同步局部与根目录 `AGENTS.md`（守住 ≤ 200 行）；
  3. **交接看板核对**：刷新 `HANDOFF.md` 当前阶段、目录状态、待办与日志索引（由 Lead 执行；`Lite` / `Standard` 且 Lead 为用户本人时，按用户指令收尾的 Agent 视为受托可直接刷新并在日志注明；Lead 为某个 Agent 或 `Parallel` 档时，其他 Agent 只在任务卡提议，见 `collaboration.md` §1）。
- **全仓严禁编造**：未实测数据/版本/字段一律标 `[待补充/待验证]`。
- **费用与外部写操作红线**：调用付费 API、云算力、配额消耗或外部写操作（发帖、改生产库、部署、真实交易）前默认只读优先，先报估算与影响范围获确认。
- **安全与隐私红线**：严禁写入或打印 API Key、Token、Cookie、密码、私钥或真实个人敏感信息；业务敏感数据仅允许出现在数据产物本身，日志/文档/commit 一律脱敏。

---

## 6. 运行期动态激活新 Profile

项目演进命中尚未启用的 Profile 时：
1. 第一句亮明将激活的新 Profile（命中 A 档则随方案确认后落盘）；
2. **局部优先挂载**：新能力归属独立子目录时，在子目录建局部 `AGENTS.md` 承接细则，根目录仅更新一行「已启用扩展包」与目录树（守住 ≤ 200 行）；
3. 改根目录 `AGENTS.md` / `HANDOFF.md` 属 Lead 权限；非 Lead 只在任务卡提议；
4. 中途执行 `git init` 时，同步更新 `AGENTS.md`、`docs/AGENT-PROTOCOL.md` 与任务卡 `workspace` 字段。
