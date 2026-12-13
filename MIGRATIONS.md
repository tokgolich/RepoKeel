# 框架版本与增量升级清单（MIGRATIONS.md）

本文件为机器可读 + 人工可核对的升级对照表。`detect.py` 读取目标项目 `AGENTS.md` 文首 `框架版本：<ver>` 后，按以下清单执行增量升级（**只追加缺失机制与文件，严禁覆盖项目已有定制**）。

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
