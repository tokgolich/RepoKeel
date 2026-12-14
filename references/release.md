# 发版检查清单（release）

> 用户说「发版」「发 vX.Y.Z」「打标签发布」时按本清单执行。**合并、打标签、推送、建 Release 都是不可逆或对外的写操作，执行前必须向用户确认**；用户已明确说「通过就发」等授权时视为已确认，但仍须在汇报中列出执行了什么。

## 0. 前提
- 所有待发改动已合入发版分支，测试与审查已完成（审查退回项已关闭）。
- 版本号位置已登记：仓库根 `release.json`（`version_files` 每项含 `path` 与带 `(?P<version>...)` 的 `pattern`），或项目有 `pyproject.toml` / `package.json` / `Cargo.toml` 可自动识别。

## 1. 定版本号（SemVer）
- 不兼容的改动 → 主版本（X）；向后兼容的新功能 → 次版本（Y）；只修 Bug → 修订号（Z）。
- 预发布用 `X.Y.Z-rc.N`；标签统一写成 `vX.Y.Z`。

## 2. 改版本号与变更记录
- 改 `release.json` 登记（或自动识别）的**所有**版本号位置。
- `CHANGELOG.md` 的 `## Unreleased` 改为 `## vX.Y.Z (YYYY-MM-DD)`；有升级说明（如 `MIGRATIONS.md`）的同步改标题。

## 3. 跑测试与校验
- 全量测试通过；用 RepoKeel 的项目再跑 `validate.py <dir> --strict`。

## 4. 提交并做前置检查
- 提交：`chore: release vX.Y.Z`（Conventional Commits）。
- 运行 `python3 <skill>/scripts/release.py check "<dir>" X.Y.Z`，必须 `ok: true`。它只读，检查版本号一致、CHANGELOG 有对应小节、标签不存在、工作区干净；先提交再检查，能顺带确认发版提交没有漏文件。

## 5. 合并、打标签、推送（先向用户确认）
- 合并到主分支，优先快进（`git merge --ff-only`）；不能快进时说明原因再决定。
- 打附注标签：`git tag -a vX.Y.Z -m "<项目> vX.Y.Z"`。
- 推送主分支与标签：`git push origin <主分支> vX.Y.Z`。**严禁 `--force`。**

## 6. 等 CI 全绿
- 所有平台 / 版本的 CI 任务通过才算发版成功；看日志确认测试数量与跳过项符合预期。
- CI 红了：先修复（走第 8 步的修订版流程），**不建 Release**。

## 7. 建 Release 与清理（用户同意后）
- 建 Release，说明取自 CHANGELOG 对应小节：`gh release create vX.Y.Z --verify-tag --latest --title "<项目> vX.Y.Z" --notes-file <小节内容>`。
- 删除已合并的本地分支（`git branch -d`）；远端分支删除须单独确认。
- 刷新 `HANDOFF.md` 当前阶段，交接日志记录版本、提交、标签与 CI 结果。

## 8. 回滚
- **还没推送**：删本地标签（`git tag -d vX.Y.Z`），修正后从第 2 步重来。
- **已经推送**：不改写历史、不删除或移动远端标签；修复后发修订版 `vX.Y.(Z+1)`。问题严重时把对应 Release 标为 pre-release，并在说明中写明问题与替代版本。
