# 框架版本与增量升级清单（MIGRATIONS.md）

本文件为机器可读 + 人工可核对的升级对照表。`detect.py` 读取目标项目 `AGENTS.md` 文首 `框架版本：<ver>` 后，按以下清单执行增量升级（**只追加缺失机制与文件，严禁覆盖项目已有定制**）。

---

## Unreleased（v2.12.2 候选，不改框架版本号 `2026-12-13`：门禁缺陷修复与防绕过加固）

### 修复与加固项
- `dispatch.py work`：派活边界检查同时覆盖新提交（含重命名源/目标双路径）与派活期间的工作区改动，并拦截改写派活前 `HEAD` 历史；收窄默认放行（空 `write_scope` 不再放行业务文件，`tasks/` 仅放行当前任务卡，`handoff/` 仅放行当前 Worker 本人日期日志）；派活前已存在的未动脏文件不再误报越界。
- `dispatch.py review`：在非协调主干分支未传 `--base` 时自动回退到与主干的 `merge-base`，避免已提交改动漏审；代码审查模式下 Diff 与未跟踪文件均为空时直接返回 `empty_diff` 拒绝发审（`--spec` 设计审查不受影响）。
- `claim.py` / `validate.py`：置 `done` 时禁止 `owner` 以 `--role reviewer` 自批（单 Agent / 用户验收请传 `--role lead`），并强制任务卡 `## 验收条件` 复选框全部勾选；`validate.py` 同步拦截手改 `status: done` 却留有未勾选复选框的卡片（历史已完成且验收全勾的卡片不受影响）。
- `spec.py` / `_common.py`：`confirm-design` 同时记录 `基于规格指纹` 与 `设计正文指纹`，确认后再改 `design.md` 正文报 `design_modified`，缺少或损坏设计正文指纹报 `design_fingerprint_missing`。
- `templates/AGENT-PROTOCOL.md`：修正 `claim.py --remote` 行为描述漂移（单次推送、失败保留工作区不 `reset --hard`、提示人工同步）。

### 增量升级检查项
- [ ] **在途任务（非 `done`）补确认**：对每个引用了 `spec:` 的未完成任务，若已确认的 `design.md` 尚无「设计正文指纹」，补跑一次 `spec.py confirm-design` 即可自动写入，否则 `dispatch.py work` 拒绝派活、`validate.py` 报错。`done` 的任务无需处理。
- [ ] **核对历史 `done` 卡验收复选框**：旧版不强制勾选验收复选框，升级后 `validate.py` 会对仍含未勾选 `- [ ]` 的历史 `done` 卡报错；请人工核对确认已完成的历史 `done` 卡并补勾为 `- [x]`。
- [ ] **空 Diff 与不可解析主干基线（`base_unresolvable`）行为变更**：代码审查无任何变动时会直接返回 `empty_diff`（若改动已提交在主干，请显式传 `--base <ref>`）；若仓库使用自定义主干名（非 `main`/`master` 且未设置 `origin/HEAD`）并在其他分支上不带 `--base` 审查，现在会返回 `base_unresolvable` 以防静默漏审，按提示传 `--base <ref>` 或运行 `git remote set-head origin -a` 即可；任务卡 `write_scope` 为空时不再默认放行任意业务文件。

---

## v2.11.1（Skill 补丁，不改框架版本号 `2026-12-13`：修复 Claude 只读模板禁用延迟加载导致的 Token 暴涨）

### 增量升级检查项
- [ ] **已有项目无需迁移**：同步全局 Skill 后直接生效；仅 `claude` 试跑缓存因模板哈希变化自动刷新一次，`consent` 授权不受影响。
- [ ] 如希望 `claude` 只读调用彻底跳过外部 MCP（进一步节省 Token 或用于高敏感仓库），可通过 `agent.py save claude --replace` 在 `readonly_args` 中追加 `--strict-mcp-config`。

---

## v2.11.0（Skill 增量，不改框架版本号 `2026-12-13`：默认模板放开联网与 `work` 模式工具）

### 新增机制
- 内置 `codex` 与 `claude` 模板（`agents.json` 及 `KNOWN_KIND_TEMPLATES`）默认在保持本地只读不写盘的前提下放开联网搜索/读网页，`claude` 的 `work` 模板同步放行 `Bash` 与联网（`gemini` 保持不变，联网能力 `[待验证]`）；未新增 `dispatch.py` 开关。
- `references/agents.md` 更新了 `agy` 1.5.31 实测通过的只读与可写模板（会话级 `--settings` `permissions.deny` 替代 `--mode plan`，并放行 `read_url(*)`）。

### 增量升级检查项
- [ ] **已有项目无需迁移**：不改动框架版本、骨架文件或忽略规则，同步全局 Skill 后直接生效。
- [ ] **试跑缓存自动刷新**：因 `codex` / `claude` 模板哈希变化，下次调用时会自动重跑一次 `probe` 并缓存；各项目已有 `consent` 授权记录不受影响。
- [ ] **敏感 / 不可信仓库提示**：若需对极高敏感或不可信陌生仓库保持离线审查，可用 `agent.py save --replace` 收紧本机模板（例如去掉 `--search`、`WebFetch` 或将 `read_url(*)` 移回 `deny`）。

---

## v2.10.0（Skill 增量，不改框架版本号 `2026-12-13`：运维与持续改进规范）

### 新增机制
- Profile A 第 13 节「运维与持续改进（按需启用）」：可观测性、复盘、Runbook、技术债、性能，各自写明启用条件。
- 新模板 `templates/POSTMORTEM.md`（无责复盘）、`templates/RUNBOOK.md`（操作手册）、`templates/TECH-DEBT.md`（技术债清单，一个项目一份 `<docs>/tech-debt.md`）。

### 增量升级检查项
- [ ] 无需迁移，也不新增门禁；只有满足启用条件时才按模板建文档，不必为已有项目补建空文档。
- [ ] 已有的复盘或排错文档不用改写，下次更新时可参照模板补齐小节。

---

## v2.9.0（Skill 增量，不改框架版本号 `2026-12-13`：设计与规格一致性检查）

### 新增机制
- `spec.py check "<dir>" <规格目录>`：只读机械检查设计与规格是否一致（AC 覆盖、编号、状态顺序、规格指纹）。
- `spec.py confirm-design "<dir>" <规格目录>`：用户确认设计后运行，把 `design.md` 标为已确认并记录 `spec.md` 的指纹；之后规格正文再改，设计即视为过期。
- `dispatch.py work` 在机械检查不通过时拒绝派活；`validate.py` 对进行中的任务报错、`todo` 告警、`done` 不检查；`dispatch.py review --card` 的审查单附上检查结果。
- `dispatch.py review --spec <规格目录>`：让另一个 Agent 只读核对设计是否违背规格（可选，花一次 Agent 额度）。

### 增量升级检查项
- [ ] **在途任务（非 `done`）补确认**：对每个引用了 `spec:` 的未完成任务，运行 `spec.py check`；报 `design_unconfirmed` / `fingerprint_missing` 时，确认设计无误后运行 `spec.py confirm-design`，否则派活被拒、`validate.py` 报错。`done` 的任务无需处理。
- [ ] 规格状态须为「已确认」或「已实现」、设计须为「已确认」才能派活；还在写的草稿（任务 `todo`）只告警。
- [ ] 设计的测试策略须逐条列出规格的 AC（`AC-1～AC-3` 区间与一行多个都算）；标题为「测试计划」或「测试方案」也认。
- [ ] 新建的 `design.md` 多一行「基于规格指纹」，测试策略表多一行 AC-2，与规格模板的两条 AC 对齐；已有设计无需手动加，`confirm-design` 会自动插入。

---

## v2.8.1（Skill 补丁，不改框架版本号 `2026-12-13`：任务卡引号内的 `#` 不再被截断）

### 增量升级检查项
- [ ] 无需迁移。任务卡里带引号的值（如 `title: "修复 #42"`）现在会完整读出；不带引号的值仍把空格后的 `#` 当作注释。
- [ ] `write_scope` 中只写了注释的列表项（`- # 备注`）现在会被忽略，此前 `dispatch.py` 会把它当成名为 `# 备注` 的边界。
- [ ] Windows 上并发建卡（`task.py new`）或认领（`claim.py`）偶发的 `PermissionError` 已修复，无需操作。

---

## v2.8.0（Skill 增量，不改框架版本号 `2026-12-13`：只读调用隔离与不稳定只读判定）

### 新增机制
- `dispatch.py ask` / `review` 在仓库外的一次性副本中运行 Agent；Agent 的改动只落在副本里，照常报告为 `readonly_violation`，副本用后删除。超过 2 万个文件或 512 MB 时返回 `isolation_too_large`，不会退回到在仓库里运行；用户同意后可用 `--max-copy-mb` 放宽。
- 只读模板在试跑或真实调用中写过一次文件，即记为 `readonly_tainted`，不再用于 `ask` / `review`；只有修改只读参数才会重新判定。
- 只读试跑结果新增 `mutations`，列出它改动了哪些文件。

### 增量升级检查项
- [ ] 无需迁移。升级后第一次只读调用会多出建副本的耗时：1.5 万个文件约 4 秒，更大的仓库耗时 [待验证]。
- [ ] 不要让 v2.7.0 与 v2.8.0 交替写同一个 `~/.config/repokeel/state.json`：v2.7.0 不认识 `readonly_tainted`，写入时会把它丢掉。
- [ ] 派活单里的「工作目录」现在是临时副本的路径，审查方回复中引用的也是副本路径。

---

## v2.7.0（Skill 增量，不改框架版本号 `2026-12-13`：Agent 模板、按项目确认与审查方切换）

### 新增机制
- `scripts/agent.py`：本机 Agent 查找、命令模板保存、临时仓库试跑、按项目确认、默认审查方与审查自动切换授权。
- `dispatch.py` 调用任何 Agent 前要求本项目有用户确认记录和通过的试跑结果；审查按审查方能力交付 diff；失败时返回替换候选，只有用户授权过的审查才会自动切换。
- `detect.py --guide` 报告 `local_agents`，`session.py resume` 报告 `agents_changed`；主 Agent 流程见 `references/agents.md`。

### 增量升级检查项
- [ ] 升级后，已有项目第一次派活或审查会返回 `needs_consent`：由主 Agent 问用户一次「是否允许把本项目代码发给该 Agent」，用户同意后运行 `agent.py consent "<dir>" <id>`。这是有意为之。
- [ ] 第一次使用某个 Agent 时会自动试跑一次（一条极短提示），之后按缓存复用。
- [ ] `~/.config/repokeel/agents.json` 中原有的自定义配置继续可用，无需迁移。

---

## v2.6.0（Skill 增量，不改框架版本号 `2026-12-13`：建卡命令、worktree 校验与进度代记）

### 新增机制
- `scripts/task.py new`：自动编号建任务卡，拒绝与未完成卡写入边界重叠、编号重复、依赖或规格缺失的卡。
- `validate.py` 在关联 worktree 中缺治理文件时改为校验主工作区（OSS `exclude` 模式下 worktree 内 `--strict` 不再失败）。
- `dispatch.py work` 把 Worker 回报中的 `【任务卡进度】` 块代记到主工作区任务卡，并在无越界时按 Worker 身份流转到 `review` / `blocked`。

### 增量升级检查项
- [ ] 无需改动已有项目；已有任务卡继续可用，之后建卡改用 `task.py new`。

---

## v2.5.0（Skill 增量，不改框架版本号 `2026-12-13`：审查中既有问题的定级）

### 新增机制
- 审查规范新增「既有问题」条：改动前已存在、本次既没引入也没加重的问题单列为「既有问题（不阻断）」，不作为退回理由；规格明确要求修复的除外。`references/collaboration.md` §6 规定由 Lead 记入 `HANDOFF.md` 待办。

### 增量升级检查项
- [ ] 无需改动已有项目；`REVIEW.md` 与协作规范随 Skill 更新自动生效。

---

## v2.4.1（Skill 增量，不改框架版本号 `2026-12-13`：侦察识别纯标准库 Python 项目）

### 新增机制
- `detect.py` 无依赖清单时也能凭 `.py` 源文件（两级目录、总计 2000 项内）或 `setup.py` / `setup.cfg` / `Pipfile` 识别 Python 并推荐 Profile A；测试命令按 pytest 线索给 `pytest`，否则 `tests/` 下有 `test_*.py` 时给 `python3 -m unittest discover -s tests`，都没有不给。

### 增量升级检查项
- [ ] 无需改动已有项目；升级不会改写 `AGENTS.md`。之前初始化时技术栈为「待选型」或常用命令为「待补充」的纯标准库 Python 项目，可重跑 `detect.py` 参考结果，手动补 `AGENTS.md`。
- [ ] 有依赖清单但无 pytest 线索的项目，新初始化时不再默认写入 `pytest`。

---

## v2.4.0（Skill 增量，不改框架版本号 `2026-12-13`：防护边界与审查收口）

### 新增机制
- 需求规格模板新增「防护边界」一节（承诺 / 防 / 不防 / 超出边界时），涉及安全、只读、隔离或一致性承诺的需求必须写清，不涉及写「不涉及」。
- 审查规范明确通过条件（只有高风险阻断）、边界外问题单列为已知限制、复审只核验上轮退回项与修复引入的回归；`references/collaboration.md` §6 新增「审查收口」：连续 3 轮退回即停下交用户决定。

### 增量升级检查项
- [ ] 无需改动已有规格、任务卡或 `AGENTS.md`；新建规格自动带「防护边界」一节，`REVIEW.md` 与协作规范随 Skill 更新自动生效。
- [ ] 进行中的、涉及安全 / 只读 / 隔离 / 一致性承诺的需求：建议在其 `spec.md` 补「防护边界」一节（不补不影响门禁）。

---

## v2.3.0（Skill 增量，不改框架版本号 `2026-12-13`：质量与发布规范）

### 新增机制
- 发版前置检查 `scripts/release.py check <dir> <version>`（只读）与发版清单 `references/release.md`，新增 `release` 意图；版本号位置登记在仓库根 `release.json`，缺省自动识别 `package.json`，以及 Python 3.11+ 下的 `pyproject.toml` / `Cargo.toml`。
- `templates/REVIEW.md` 增加审查维度与「测试有效性」结论；Profile A 新增第 12 节「测试要求与合并门禁」。

### 增量升级检查项
- [ ] Profile A 项目：在 `AGENTS.md` 的 Profile A 红线行补「新逻辑须带测试且修复类测试先在旧代码上失败，CI 全绿才能合并或发版」（升级不会改写已有正文）。
- [ ] 需要发版的项目：版本号不在 `package.json` 时（`pyproject.toml` / `Cargo.toml` 仅在 Python 3.11+ 下自动识别），在仓库根新建 `release.json` 登记版本号位置（格式见 `scripts/release.py` 文件头），并在 `AGENTS.md` 目录结构中登记；发版前跑 `release.py check` 确认通过。
- [ ] 无需改动已有任务卡、模板或忽略规则；`REVIEW.md` 随 Skill 更新自动生效。

---

## v2.2.5（Skill 增量，不改框架版本号 `2026-12-13`：HANDOFF 受托更新规则 + 规格驱动开发流程）

### 新增机制
- 软件研发项目（Profile A）新增规格驱动开发流程：`spec.py new` 生成需求规格与技术设计，`spec.py adr` 记录架构决策；任务卡新增 `spec:` 字段，派活自动嵌入规格，审查逐条核对验收标准，`validate.py` 检查规格门禁。
- 消除「收尾 DoD 要求刷新 `HANDOFF.md`」与「`HANDOFF.md` 仅 Lead 改写」的冲突：`Lite` / `Standard` 且 **Lead 为用户本人**时，按用户指令收尾的 Agent 视为受托可增量刷新，并在 `handoff/` 日志注明；用户指定某个 Agent 为 Lead 或 `Parallel` 档保持仅 Lead（见 `references/collaboration.md` §1）。

### 增量升级检查项
- [ ] `Lite` / `Standard` 且 Lead 为用户本人的项目：手动把 `HANDOFF.md` 文首「**本文件仅 Lead 改写**…」一句替换为受托规则，并在 `AGENTS.md` 收尾 DoD 第 3 项后补「（按用户指令收尾的 Agent 视为受托可直接刷新，须在 `handoff/` 日志注明）」（升级不会改写已有正文）。
- [ ] `Parallel` 项目、或用户指定某个 Agent 为 Lead 的项目：保留「仅 Lead 改写」，无需改动。
- [ ] Profile A 项目：在 `AGENTS.md` 的 Profile A 红线行补「A 档需求先 `spec.py new` 写需求规格与技术设计并获确认再拆任务卡编码；提交遵循 Conventional Commits，先读懂并遵循仓库既有约定」（升级不会改写已有正文）。已有任务卡可按需补 `spec:` 字段，不补不影响。

---

## v2.2.2（Skill 增量，不改框架版本号 `2026-12-13`：开源仓本地过程文档目录 `docs/internal/`）

### 新增机制
- 开源仓 `exclude` / `gitignore` 模式新增本地专用过程文档目录 `docs/internal/`（调研、预研、方案草稿、技术/需求设计、原型），根锚定写入忽略规则；`docs/` 其余位置只放定稿可公开文档。

### 增量升级检查项
- [ ] 运行 `bootstrap.py <dir> --upgrade`（自动沿用 `AGENTS.md` 已记录的 OSS 模式；如需切换，显式加 `--oss-mode <mode>`，新模式会回写到文首）。从 `exclude` / `gitignore` 切到 `tracked` 时，按升级输出的 `warnings` 手动删除遗留的协作文件忽略规则，确认 `.git/info/exclude`（`gitignore` 模式为 `.gitignore`）已追加 `/docs/internal/`。
- [ ] 若升级输出 `warnings` 提示 `docs/internal/` 下已有被跟踪文件：经用户确认后 `git rm --cached` 或移出该目录（脚本不会自动处理）。
- [ ] 在本地 `AGENTS.md` 目录结构中补一行 `docs/internal/` 说明，并在 B 档门禁注明过程稿放 `docs/internal/`（升级不会改写已有 `AGENTS.md` 正文）。
- [ ] 把已在 `docs/` 中、尚未提交且不打算公开的过程文档 `mv` 到 `docs/internal/`；提交前用 `git status --ignored --short` 核对。
- [ ] 运行 `scripts/validate.py` 验收通过（无 `docs/internal/` 相关警告）。

---

## `2026-12-13`（v2.2.0：三档治理 + OSS 模式 + 轻量派活/接手引擎 + 防丢红线）

> 注：Skill 升级至 v2.2.0 时，目标项目框架版本保持 `2026-12-13` 不变，已初始化项目无需迁移；若开源仓希望公开协作规范但不改动 README，可使用 `--upgrade --oss-mode tracked` 切换。

**前置版本**：`2026-12-07` 或无版本号旧版

### 新增机制
1. **三档治理等级（与 Profile 正交）**：在 `AGENTS.md` 文首增加 `治理等级：Lite | Standard | Parallel`。
   - 旧版已含 `tasks/` 与 `docs/AGENT-PROTOCOL.md` 的项目升级时默认保留为 `Parallel`（或由用户指定降级为 `Standard` / `Lite`）。
2. **开源仓（OSS）模式与本地忽略文件防丢红线**：
   - 公开开源仓可将内部协作文件写入 `.git/info/exclude`（推荐）或 `.gitignore`，并在 `AGENTS.md` 写入迁移防丢红线（严禁 `git clone` + `rm -rf` 迁移含 ignored 工作文件的仓库）。
3. **修正原版三处漂移与死锁**：
   - 统一 `docs/AGENT-PROTOCOL.md` 行数上限为 `≤ 80 行`；
   - 统一代提交命令同时指定 `-c user.name=<agent> -c user.email=<agent>@agents.local`；
   - 增加单 Agent / 唯一合规人选场景的 `done` 解除死锁规则（由用户本人担任 Reviewer）；
   - 补齐 `GEMINI.md` 无软链降级方案（实体文件首行写 `@AGENTS.md`）。

### 增量升级检查项
- [ ] 更新 `AGENTS.md` 文首版本号为 `2026-12-13`，补充 `治理等级` 字段（若更新后接近 200 行，将长细则下沉至 `docs/ENGINEERING-STANDARDS.md`）。
- [ ] 如为公开开源仓且协作文件被忽略，补写「本地未入仓文件迁移防丢红线」。
- [ ] 如已存在 `docs/AGENT-PROTOCOL.md`，校对 `user.email` 要求与单 Agent 复查回退条款。
- [ ] 运行 `scripts/validate.py` 验收通过。

---

## `2026-12-07`（v1.5：多 Agent 协作协议与入仓精简协议）

**前置版本**：`2026-11-29` 或更早

### 新增机制
- 新增 `docs/AGENT-PROTOCOL.md`（入仓精简协作协议）、`tasks/` 任务卡目录、`handoff/` 分 Agent 只追加日志目录；
- `HANDOFF.md` 明确 Lead 独占写权限与任务总览表；
- `.gitignore` 去除会误伤源码的 `*token*` / `*secret*` / `*cookie*` 宽通配，追加 `.worktrees/`。

---

## `2026-11-29`（v1.1：活文档防漂移 DoD）

- 将「边做边记 + 收尾 3 项 DoD 活文档防漂移门禁」升格为 Core 通用红线。
