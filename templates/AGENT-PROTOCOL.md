# 多 Agent 协作协议（AGENT-PROTOCOL.md）

> 框架版本：{{FRAMEWORK_VERSION}}｜治理等级：{{TIER}}｜来源：全局技能 `RepoKeel`。本文件随仓库分发，未安装该技能的 Agent 以本文件为准。

## 1. 角色与防死锁回退
- **Lead**：{{LEAD}}。独占改写 `AGENTS.md`、`HANDOFF.md`、本文件、共享契约；负责拆任务、分配、合并。
- **Worker**：只做自己认领的任务，只写任务卡 `write_scope` 内路径。
- **Reviewer**：`Parallel` 档下 `Reviewer ≠ Worker`；单 Agent 或敏感白名单仅剩 1 个合规 Agent 时，由**用户本人**担任 Reviewer，禁止死锁。

## 2. 唯一身份与并发安全认领
1. 身份格式：`<agent>`（`claude-code` / `codex` / `gemini` / `cursor` / `antigravity`），并发多实例追加 `#<id>`（如 `codex#1`）。
2. 认领只在协调层（主干 `main`）原子执行：优先运行 `claim.py`（互斥锁 + 独立 `GIT_INDEX_FILE` 仅提交该单张卡 + `-c user.name=<agent> -c user.email=<agent>@agents.local`；传 `--remote` 时执行单次推送，失败保留工作区不执行 `reset --hard` 并返回错误码 2 提示人工同步）。
3. 仅 `owner` 为空或 `lease_until` 过期才可认领（`review`/`blocked` 期间租约冻结不算过期）；租约用 ISO 8601 带时区（默认 +24h）。
4. 建卡时所有验收路径须落在 `write_scope` 内（任务卡与个人日志默认可写）。

## 3. 写入边界与契约先行
- 拆并行任务前先在 `docs/` 或 `shared/` 锁定共享契约；Worker 只能提议，不得擅改。
- 他人 `write_scope` 只读；确需跨界在对方任务卡留言区写诉求，自己置 `blocked` 等 Lead 处理。

## 4. 日志与交接
- 会话日志写 `handoff/YYYY-MM-DD-<agent>.md`，**只追加、不整文件重写、不改他人日志**。
- 每次会话结束更新任务卡进度并续租；放弃任务须清空 `owner` 并写明进度。
- 中断接续先列 `write_scope` 现存文件与 `git status`，前任未入库产物默认不覆盖不删除。
- 交 `review` 时**不勾** `acceptance` 复选框（只由 Reviewer 勾），进入 `review` 后不再续租。

## 5. 隔离、环境受限与合并清理
- Git 项目一任务一分支 `agent/<agent>/<任务号>` + `git worktree`，默认放项目内 `.worktrees/<任务号>/`；Worker 只在自己 worktree 工作，主工作区 Agent 不读写 `.worktrees/`；Lead 派单须给绝对路径并要求先 `cd`。
- 正式交付物放 `outputs/<任务号>/` 或业务目录，严禁只放 `tmp/`。
- 不能写 `.git` 的 Agent 在主工作区只读不留脏改动；标准操作被沙箱拦截时**严禁 `git commit-tree` 绕过**，保留改动置 `blocked`，由 Lead 以其身份代提交（**必须同时指定** `-c user.name=<agent> -c user.email=<agent>@agents.local`，尾注 `Agent: <agent>`，并在任务卡注明）。
- Lead 代提交前查 `git diff --numstat`（只追加文件有删除行即停）；合并遇冲突立即停止，未解决前禁 `git add -A`；串行合并后**立即** `git worktree remove` 并 `git branch -d`。
- 非 Git 项目只在任务产出目录工作，验收后由 Lead 移入正式目录。

## 6. 决策保护、阻塞与复查
- `HANDOFF.md` 已敲定决策不可直接推翻，须先写 ADR 经用户确认后由 Lead 更新。
- 连续失败 3 次、需求矛盾、越权或命中 A 档立即置 `blocked` 上报（Reviewer 退回不计入）。
- Reviewer 在同一 worktree 复查，只改复选框、复查结论、留言区与自己日志，不改交付物；再次复查追加结论不覆盖旧结论。
- `sensitivity: sensitive` 任务，Worker 与 Reviewer 均须在允许名单内，否则不得认领或打开原件。
- **完成定义（DoD）**：`acceptance` 全勾 + Reviewer 签字 + 活文档 3 项 DoD 核对完毕，才可置 `done`。
