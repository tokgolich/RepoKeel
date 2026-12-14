# 发版检查清单（release）

> 用户说「发版」「发 vX.Y.Z」「打标签发布」时按本清单执行。**合并、打标签、推送、建 Release 都是不可逆或对外的写操作，执行前必须向用户确认**；用户已明确说「通过就发」等授权时视为已确认，但仍须在汇报中列出执行了什么。

## 0. 前提
- 所有待发改动已合入发版分支，测试与审查已完成（审查退回项已关闭）。
- 版本号位置已登记：仓库根 `release.json`（`version_files` 每项含 `path` 与带 `(?P<version>...)` 的 `pattern`），或项目有 `package.json` / `pyproject.toml` / `Cargo.toml` 可自动识别（TOML 需 Python 3.11+ 的标准库 `tomllib`；Python 3.10 下请用 `release.json` 登记）。

## 1. 定版本号（SemVer）
- 不兼容的改动 → 主版本（X）；向后兼容的新功能 → 次版本（Y）；只修 Bug → 修订号（Z）。
- 预发布用 `X.Y.Z-rc.N`；标签统一写成 `vX.Y.Z`。

## 2. 改版本号与变更记录
- 改 `release.json` 登记（或自动识别）的**所有**版本号位置。
- `CHANGELOG.md` 的 `## Unreleased` 改为 `## vX.Y.Z (YYYY-MM-DD)`；有升级说明（如 `MIGRATIONS.md`）的同步改标题。

## 3. 跑测试与校验
- 全量测试通过；用 RepoKeel 的项目再跑 `validate.py <dir> --strict`。

## 4. 提交并做前置检查（本地）
- 提交：`chore: release vX.Y.Z`（Conventional Commits）。
- 运行 `python3 <skill>/scripts/release.py check "<dir>" X.Y.Z`，必须 `ok: true`。它只读，在仓库根运行，检查版本号一致、CHANGELOG 有对应小节、标签不存在、工作区干净；所有文件都从当前 `HEAD` 提交读取（输出的 `commit` 即被检查的提交，应与后续 `$SHA` 一致），所以必须先提交再检查，也能顺带确认发版提交没有漏文件。读取时禁用 Git 替换对象与 partial clone 的按需下载（不联网、不写对象库；partial clone 需 Git 2.45+，否则拒绝检查）。

## 5. 先让 CI 验证发版提交（合并前）
- **CI 全绿才能合并或发版**：先把发版分支推送到远端（向用户确认后），并向主分支开 PR（`gh pr create --base <主分支>`），等 CI 在**这个发版提交**上全部通过。
- **核对 CI 验证的就是发版提交**（记下 `SHA=$(git rev-parse HEAD)`）：
  - `gh run list --commit $SHA` 中每个工作流都是 `success`，且结果对应的就是这个 SHA；
  - PR 工作流默认检出的是 GitHub 生成的合并提交。只有在 `git merge-base --is-ancestor origin/<主分支> $SHA` 成立（主分支是发版提交的祖先，可快进）时，合并提交的内容才与发版提交完全相同，PR 的 CI 结果才可作数；不成立就先 rebase 到最新主分支，回到第 3 步；
  - 要让结果直接对应发版提交，可在工作流的 checkout 步骤加 `ref: ${{ github.event.pull_request.head.sha || github.sha }}`（改 CI 配置前须向用户说明并获确认）。
- CI 红了：修复后回到第 3 步；**不合并、不打标签**。
- 项目没有可在合并前触发的 CI 时，向用户说明，经用户明确同意后才可在合并后补验，且第 7 步打标签前必须等主分支 CI 全绿。

## 6. 合并到主分支（先向用户确认）
- 只用快进合并到已验证的提交：`git merge --ff-only $SHA`；合并后核对 `git rev-parse <主分支>` 等于 `$SHA`，保证主分支提交与 CI 验证过的提交是同一个 SHA。不能快进说明主分支已有新提交，回到第 3 步重新验证。
- 推送主分支：`git push origin <主分支>`。**严禁 `--force`。**

## 7. 打标签并推送（先向用户确认）
- 确认主分支 CI 在同一 SHA 上全绿后，**对 `$SHA` 显式**打附注标签：`git tag -a vX.Y.Z $SHA -m "<项目> vX.Y.Z"`；推送前核对 `git rev-parse vX.Y.Z^{commit}` 等于 `$SHA`，再 `git push origin vX.Y.Z`。
- 建 Release，说明取自 CHANGELOG 对应小节：
  - 正式版：`gh release create vX.Y.Z --verify-tag --latest --title "<项目> vX.Y.Z" --notes-file <小节内容>`；
  - 预发布（`X.Y.Z-rc.N` 等带 `-` 的版本）：用 `--prerelease`，**不加 `--latest`**。
- 用户同意后删除已合并的本地分支（`git branch -d`）；远端分支、PR 关闭须单独确认。
- 刷新 `HANDOFF.md` 当前阶段，交接日志记录版本、提交、标签与 CI 结果。

## 8. 回滚
- **还没推送**：删本地标签（`git tag -d vX.Y.Z`），修正后从第 2 步重来。
- **已经推送**：不改写历史、不删除或移动远端标签；修复后发修订版 `vX.Y.(Z+1)`。问题严重时把对应 Release 标为 pre-release，并在说明中写明问题与替代版本。
