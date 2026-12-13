# 项目状态与交接看板（HANDOFF.md）

> 先读 `AGENTS.md`{{HANDOFF_PROTO_HINT}}再读本文件。**本文件仅 Lead 改写**；其他 Agent 的日志写在 `handoff/`，诉求写在任务卡。

- **最后更新**：{{DATE}}（{{AGENT}}）
- **当前 Lead**：{{LEAD}}
- **治理等级**：{{TIER}}
- **当前阶段**：已完成工作区治理骨架初始化（v{{FRAMEWORK_VERSION}}），待推进首批任务。

## 1. 已敲定的关键决策（受保护：推翻须先写 ADR 并经用户确认）
1. **项目定位与范围**：{{SUMMARY}}
2. **技术栈 / 核心选型**：{{TECH_STACK}}
3. **启用扩展包与 OSS 模式**：{{PROFILES}}（OSS 模式：{{OSS_MODE}}）
4. **已锁定的共享契约**：暂无

## 2. 当前目录状态
- `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`：总控规范入口
- `docs/`：项目文档库
- `tasks/` / `handoff/`：任务卡与分 Agent 只追加交接日志
- 业务目录：{{BUSINESS_DIRS}}

## 3. 任务总览（详情见 `tasks/`）
| 任务 | 状态 | 认领人 | 写入边界 |
|---|---|---|---|
{{TASK_ROWS}}

## 4. 最近交接记录索引（只留最近 10 条，更早的见 `handoff/archive/`）
- {{DATE}}｜{{AGENT}}｜初始化 v{{FRAMEWORK_VERSION}} 工作区治理骨架（{{TIER}}）→ `handoff/{{DATE}}-{{AGENT}}.md`
