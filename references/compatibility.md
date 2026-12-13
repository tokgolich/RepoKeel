# 跨工具兼容、软链降级与 Monorepo 根目录判定

## 1. 跨工具入口映射

| 工具 | 原生读取入口 | 初始化处理 |
|---|---|---|
| Codex / 通用 | `AGENTS.md` | 唯一事实来源（主文件） |
| Claude Code | `CLAUDE.md` | 默认软链接 `-> AGENTS.md`；不支持软链时降级为实体文件首行写 `@AGENTS.md` |
| Gemini CLI / Antigravity | `GEMINI.md` | 默认软链接 `-> AGENTS.md`；不支持软链时降级为实体文件首行写 `@AGENTS.md` |
| Cursor（检测到 `.cursor/` 时） | `.cursor/rules/agents.mdc` | 汇报中提示或按需生成指向 `AGENTS.md` 的薄壳规则 |
| GitHub Copilot（检测到 `.github/` 时） | `.github/copilot-instructions.md` | 汇报中提示可按需生成指向 `AGENTS.md` 的薄壳说明 |

- 若目标目录已存在同名**非软链接实体文件**（如已有旧 `CLAUDE.md`），**严禁覆盖或删除**：先将其有效规则合并入 `AGENTS.md` 或保留 `.bak` 备份后再替换。

---

## 2. Windows / 同步盘软链静默失效防护

- Windows 下若 Git `core.symlinks=false`，克隆出来的软链会退化成一个内容为字面量 `AGENTS.md` 的普通文本文件，且 `readlink` 无法在 Windows 上暴露该问题。
- `scripts/detect.py` 会在**系统临时目录**（绝不写入目标仓库）执行真实软链创建与回读探测，并与 `git config --get core.symlinks` 取交集（可通过环境变量 `REPOKEEL_FORCE_NO_SYMLINK=1` 强制走降级模式）；`scripts/bootstrap.py` 直接复用该探测结果：
  - 支持软链 → 创建 `CLAUDE.md -> AGENTS.md` 与 `GEMINI.md -> AGENTS.md`；
  - 不支持软链（或用户指定 `--no-symlinks`）→ 自动生成实体 `CLAUDE.md` 与 `GEMINI.md`，内容统一为：
    ```markdown
    @AGENTS.md
    ```
  - `scripts/validate.py` 同时校验两种模式：若是软链则验目标为 `AGENTS.md`；若是降级实体文件则验首行为 `@AGENTS.md`（杜绝字面量 `AGENTS.md` 失效副本）。

---

## 3. Monorepo 与子目录根目录判定

当执行目录 `cwd` 不等于 `git rev-parse --show-toplevel` 时：

1. **多项目父目录**（如 `workspace/` 下含多个独立 Git 子仓库）：`cwd` 本身不是 Git 仓库，不得把所有子仓库混为一谈，应针对具体子项目目录运行。
2. **Monorepo 子包**（`cwd` 位于一个 Git 仓库的子目录内）：
   - 若仓库根目录尚无 `AGENTS.md`，`detect.py` 会显式标出 `git_root != target_dir`：
     - 全局 `HANDOFF.md`、`.gitignore`、`docs/AGENT-PROTOCOL.md`、`.worktrees/` 应落在 **Git 根目录**；
     - 子包只需放局部 `AGENTS.md`（不重复建一套 `HANDOFF.md` / `.worktrees/`）。
   - 若用户明确只要给子包做局部挂载（`extend` 模式），则只在子包生成局部 `AGENTS.md` 并登记到根目录 `AGENTS.md`。
