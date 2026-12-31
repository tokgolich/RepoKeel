# 多 Agent 协作协议（唯一事实源）

> 本文件是 `Parallel`（及按需启用的 `Standard`）治理等级下的权威协作协议。入仓精简版以 `templates/AGENT-PROTOCOL.md`（≤ 80 行）分发到各项目 `docs/AGENT-PROTOCOL.md`，不再在其他文档重复抄写。

---

## 1. 角色分工（Roles）
- **Lead（负责人）**：用户本人或用户指定的唯一 Agent（委托时在 `HANDOFF.md` 写明委托范围）。独占写权限：`AGENTS.md`、`HANDOFF.md`、`docs/AGENT-PROTOCOL.md`、共享契约（`shared/` 与已锁定 `docs/`）、任务拆分与主干合并。
  - **受托更新（`Lite` / `Standard`，且 Lead 为用户本人）**：Lead 为用户本人时（`bootstrap.py --lead` 为默认的「用户」），按用户指令工作的 Agent 视为受托，可按收尾 DoD 增量刷新 `HANDOFF.md`（当前阶段、目录状态、待办、日志索引、最后更新）与 `AGENTS.md`，并须在自己的 `handoff/` 日志注明「受托更新了哪些段落」；「已敲定的关键决策」仍须用户确认后才能改，`session.py handoff` 用 `--as-lead` 执行。
  - **用户指定某个 Agent 为 Lead 时不适用受托**：只有该 Lead 改写，其他 Agent 在任务卡提议。
  - **`Parallel` 档不适用受托**：Worker 一律不改 `HANDOFF.md` / `AGENTS.md`，只在任务卡留言区提议，由 Lead 汇总刷新。
- **Worker（执行者）**：只做自己认领的任务，只写任务卡 `write_scope` 内路径。
- **Reviewer（复查者）**：
  - `Parallel` 档下 `Reviewer ≠ Worker`（如 Claude 写、Codex 审）；
  - **防死锁回退**：单 Agent 项目、或 `sensitivity: sensitive` 白名单内仅剩 1 个合规 Agent 时，由**用户本人**担任 Reviewer（在任务卡勾选或口头确认后由 Lead 记录），禁止强行卡死在 `review`。

---

## 2. 唯一身份与并发安全认领（Claim & Coordination）

1. **身份格式**：统一采用 `<agent_type>`（如 `claude-code` / `codex` / `gemini` / `cursor` / `antigravity`），并发多实例时追加 `#<instance_id>`（如 `codex#1`、`claude-code#2`），避免同名实例互相覆盖。
2. **唯一权威协调源（消除双源冲突）**：
   - 任务**认领、续租、状态流转、释放**统一通过 `scripts/claim.py` 在协调层（默认 `main` 分支任务卡 + 互斥锁，跨机器则以远端 `origin/main` push 竞争为准）原子执行；
   - 任务分支负责业务代码、进度记录与复查结论；Lead 在 `HANDOFF.md` 反映实时状态，合并时核对无遗漏后取最新状态。
3. **优先用脚本认领，不要手敲多条 Git 命令模拟事务**：
   ```bash
   python3 <skill_dir>/scripts/claim.py claim "<repo>" tasks/T001-xxx.md --agent codex --instance 1
   ```
   脚本自动保证：① 校验当前处于协调分支（默认自动推断 `main`/`master`，可用 `--coord-ref` 显式指定，防止在任务 worktree 里误提交），且目标任务卡无未提交改动；② `owner` 为空或租约已过期（`review`/`blocked`/`done` 冻结或损坏租约均拒绝接管）；③ 基于 `git-common-dir` 的跨 worktree 共享互斥锁（带僵尸锁清理）；④ 独立 `GIT_INDEX_FILE` 仅提交该单张任务卡（默认 `--no-verify` 避免 `lint-staged` 误伤主暂存区，可传 `--verify-hooks` 开启），并立即执行 `git reset -q HEAD -- <卡>` 同步主 index；⑤ 附带 `-c user.name=<agent> -c user.email=<agent>@agents.local`；⑥ OSS 模式下被忽略的任务卡自动走本地共享锁协调；⑦ 传 `--remote origin` 推送失败时**严禁 `reset --hard`**，保留现场并报错；⑧ 置 `done` 时禁止 `owner` 以 `--role reviewer` 自批（单 Agent / 用户验收请传 `--role lead`），并强制任务卡 `## 验收条件` 复选框全部勾选（`validate.py` 同步校验 `done` 卡未勾复选框；本机 CLI 无法加密鉴权调用者身份，此门禁防误操作与偷懒，不防本机蓄意伪造）。
4. **租约与状态流转**：
   - `todo → claimed → in-progress → review → done`，异常走 `blocked`；
   - `lease_until` 统一用 ISO 8601 带时区（如 `2026-12-14T21:00+08:00`），默认 +24h；长任务每次会话结束续租；`review` / `blocked` 期间冻结；放弃任务须清空 `owner` 并写明已完成与未完成部分。
5. **Lead 建卡校验**：用 `scripts/task.py new` 建卡，脚本自动分配编号并拒绝与未完成卡 `write_scope` 重叠、编号重复、依赖或规格缺失的卡；验收条件中涉及的每个交付路径必须落在 `write_scope` 内（任务卡自身与个人日志默认可写，无需列入）；「不修改已有文件」一律写作「不修改 `write_scope` 以外的已有文件」。

---

## 3. 写入边界与契约先行
- **契约先行**：拆并行任务前，Lead 先把共享接口签名、数据结构、目录约定写入 `docs/` 或 `shared/` 并标「已锁定」；Worker 只能提议，不得擅改。
- **严守 `write_scope`**：改任何文件前核对路径；他人 scope 只读；确需跨界时在对方任务卡留言区写诉求，将自己任务置 `blocked` 并通知 Lead。

---

## 4. 分 Agent 只追加日志（Append-only Logs）
- 每位 Agent 写自己的 `handoff/YYYY-MM-DD-<agent>.md`，**只追加、不整文件重写、不改他人文件**。
- 在任务 worktree 工作时日志随任务分支合并；无任务分支时写在 `main`。同天两处都有日志合并冲突时按时间顺序拼接，不删任何一段。
- `HANDOFF.md` 只保留最近 10 条日志索引；超 14 天由 Lead 归档至 `handoff/archive/`。

---

## 5. 物理隔离、环境受限与合并清理
- **Git 项目**：一任务一分支 `agent/<agent>/<任务号>` + `git worktree`，默认放项目内 `.worktrees/<任务号>/`（`.gitignore` 必须含 `.worktrees/`）；仅同步盘或全量扫描工具例外才放 `../<项目名>-wt/<任务号>/` 并说明。
- **worktree 边界**：Worker 只在自己 worktree 工作；主工作区 Agent（含 Lead）不读写 `.worktrees/`；Lead 派发子代理时**必须给工作目录绝对路径并要求先 `cd`**。
- **Worker 进度代记**：worktree 里写不到主工作区任务卡，`dispatch.py work` 在 Worker 返回后把回报末尾最后一个完整的 `【任务卡进度】…【/任务卡进度】` 块（≤ 40 行、每行 ≤ 300 字，末行 `状态：review|blocked|in-progress`）转义后追加到卡片「进度记录」末尾，注明「dispatch 代记」；边界检查同时覆盖派活期间的新提交（含重命名源/目标双路径与复用 worktree/旧任务分支的分支累计提交）与工作区新变动，若改写派活前提交历史或存在越界改动（空 `write_scope` 不再放行业务文件，`tasks/` 仅放行当前任务卡，`handoff/` 仅放行当前 Worker 本人日期日志），均返回失败且不自动流转至 `review` / `blocked`。并发协作派活必须使用 `--worktree` 物理隔离；主工作区派活不防并发协调提交干扰，且主工作区再次派活时上次遗留的未提交越界文件会被视为既有脏文件（改用 `--worktree` 可彻底避免）。
- **worktree 内校验**：`validate.py` 在关联 worktree 中找不到治理文件时（OSS `exclude` 模式），自动改为校验主工作区并输出 `governance_root`。
- **交付物位置**：需交付/复查/合并的产物放 `outputs/<任务号>/` 或业务目录，严禁只放 `tmp/`。
- **不能写 `.git` 的 Agent**：在共享主工作区保持只读、不留未提交改动；结论交 Lead 记录；只在分配给自己的 worktree 改文件并由 Lead 代提交。
- **环境受限不绕过**：标准 `git commit` 等被沙箱拦截时，**严禁使用 `git commit-tree` 等底层绕过**；保留改动、任务置 `blocked`，由 Lead 以其身份代提交（**必须同时指定** `-c user.name=<agent> -c user.email=<agent>@agents.local`，尾注 `Agent: <agent>`，并在任务卡注明「由 Lead 代提交」）。
- **Lead 代提交与合并自检**：代提交前查 `git diff --numstat`，只追加文件（日志、留言区）有删除行就不提交；合并出现冲突立即停止，冲突解决前严禁 `git add -A`；Lead 逐个串行合并，合并前同步主干并跑受影响测试；合并后**立即** `git worktree remove .worktrees/<任务号>` 并 `git branch -d`，收尾以 `git worktree list` 只剩主工作区为准。
- **非 Git 项目**：只在任务产出目录工作，验收后由 Lead 移入正式目录。

---

## 6. 复查、返工、中断接续与敏感任务
- **复查流程**：Worker 交 `review` 时**不勾** `acceptance` 复选框；Reviewer 在同一 worktree 核验（可直接运行 `scripts/dispatch.py review` 按 `templates/REVIEW.md` 分级模板自动带 diff 独立只读审查），只改复选框、复查结论、留言区与自己日志，**不改交付物**。通过保持 `review` 交 Lead 合并；不通过改回 `in-progress` 逐条写理由。再次复查追加结论不覆盖旧结论。
- **派活与审查的 Agent 确认与切换**：任何 Agent 在本项目首次使用（`ask` / `work` / `review`）前，必须先经用户明确同意并按项目记录确认（保存在用户本机配置目录，不进项目仓库）；审查方未指定时按「与实现方不同厂商、已在本项目确认」推荐并记住；审查失败默认只返回原因与候选列表，仅在用户明确授权后才按顺序自动切换（可随时撤销）；`work` 失败绝不自动换人，每次都由用户确认。完整流程见 [agents.md](./agents.md)。
- **返工与阻塞**：同一问题连续失败 3 次、需求矛盾、越权或命中 A 档立即置 `blocked` 上报；Reviewer 退回不计入连续失败 3 次。
- **审查收口**：同一需求的独立审查连续 3 轮判「退回修改」时，Lead 停止自动返工，向用户上报剩余问题并给出选项（缩小范围 / 把剩余问题登记为已知限制 / 继续修），由用户决定；登记的已知限制写入规格「防护边界」的「不防」，用户可见的同时写入 CHANGELOG。审查单列的「既有问题（不阻断）」由 Lead 记入 `HANDOFF.md` 待办，由用户排期，不在本需求内返工。
- **中断接续**：先列 `write_scope` 现存文件与 `git status`（含未入库文件）、读前任日志；前任未入库产物默认不覆盖不删除；接管过期任务沿用前任分支，半成品保留原文续写并注明来源，前任已提交不合规内容不自行改写而是提醒 Reviewer。
- **敏感任务（`sensitivity: sensitive`）**：Worker 与 Reviewer 都须在 `HANDOFF.md` 允许处理敏感数据的名单内；不在名单内不得认领或打开原件，只可复查非敏感产物并注明「未核验原件」。
- **决策保护**：`HANDOFF.md` 已敲定决策不可直接推翻，须先写 ADR 经用户确认后由 Lead 更新。
- **完成定义（DoD）**：`acceptance` 全勾 + Reviewer（或防死锁回退下的用户本人）签字 + Core 3 项活文档 DoD 核对完毕，才可置 `done`。
