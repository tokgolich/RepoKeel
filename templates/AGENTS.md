# {{PROJECT_NAME}} 总控规范（AGENTS.md）

> 框架版本：{{FRAMEWORK_VERSION}}｜治理等级：{{TIER}}｜已启用扩展包：{{PROFILES}}｜OSS 模式：{{OSS_MODE}}{{PROTOCOL_POINTER}}｜完整扩展规范见全局技能 `RepoKeel`。

## 0. 跨 Agent 接手、交接与防冲突铁律
- **接手顺序**：`AGENTS.md` → {{PROTOCOL_READ_STEP}}`HANDOFF.md` → `tasks/`（如有）→ 子模块文档。
- **单源维护**：`CLAUDE.md` / `GEMINI.md` 始终指向本文件（软链或 `@AGENTS.md`），**只改 `AGENTS.md`**；总控严格控制在 **≤ 200 行**，长细则下沉至 `docs/` 或子模块 `AGENTS.md`。
- **增量编辑**：改 `AGENTS.md` / `HANDOFF.md` 前先读最新内容、局部增量修改，禁整文件覆盖。
- **不可逆与本地忽略文件防丢红线**：删已有资产、大范围重命名或破坏性变更前必须列清单获用户确认；**若本仓含被 `.gitignore` / `.git/info/exclude` 忽略的本地工作文件，严禁 `git clone` + `rm -rf` 迁移目录，必须先 `git status --ignored --short` 盘点，优先原地 `mv` 或完整同步 ignored 文件后再删旧目录**。
{{COLLAB_SUMMARY}}
## 1. 项目定位与技术栈
- **一句话定位**：{{SUMMARY}}
- **技术栈 / 运行环境**：{{TECH_STACK}}

## 2. 目录结构与卫生规范
- `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`：总控规范入口
- `HANDOFF.md` / `handoff/`：项目状态看板与分 Agent 只追加会话日志
- `docs/`：项目文档库（9 大类，前期扁平，超 15~20 篇再拆目录）
{{DOCS_INTERNAL_LINE}}- `tasks/`：任务卡（按治理等级按需启用）
- `tmp/`：临时缓存与中间产物（已忽略，交付后清理；正式交付物放 `outputs/` 或业务目录）
- 业务目录：{{BUSINESS_DIRS}}
- **卫生约定**：不乱建未登记根目录；已有业务目录只登记不擅移。

## 3. 常用命令与高危红线
{{COMMANDS_BLOCK}}
{{PROFILE_REDLINES}}
- **安全与费用**：严禁写入/打印任何密钥、Token、Cookie、密码或真实个人敏感信息；调用付费 API、云算力或外部写操作前默认只读优先，先报估算并获确认。
- **全仓严禁编造**：未实测数据/版本/字段一律标 `[待补充/待验证]`。

## 4. 文档门禁与收尾 DoD
- **三挡门禁**：**A 档**（新模块/大架构/ADR/不可逆或扣费变更）先出方案获确认再动手；**B 档**（调研/评测/复盘/通用排错）可直接跑但必落盘 `docs/`{{DOCS_GATE_HINT}}；**C 档**（只读问答/小修补/用户豁免）直接干活。
- **防膨胀**：先讨论后落盘；一主题一活文档（原地更新）；先查重再更新最后新建；够份量才入库。
- **实证验收 + 收尾 3 项 DoD**（架构/流程/目录/命令改动收尾必查，禁伪同步）：
  1. 核对并同步对应 `docs/` 活文档正文与相对链接；
  2. 同步局部与根目录 `AGENTS.md`（守住 ≤ 200 行）；
  3. 刷新 `HANDOFF.md` 当前阶段、目录状态、待办与日志索引{{DOD_HANDOFF_HINT}}。
