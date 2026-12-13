# Changelog

## v2.2.1 (2026-12-13)
- **Dispatch Security & Real CLI Execution (`scripts/dispatch.py`, `scripts/_common.py`)**:
  - Switched prompt delivery to `stdin` (eliminating Windows `.cmd` truncation/injection risks) and removed hidden `--command-override` flag from the public CLI.
  - Added explicit write flags in `work` mode (`codex --sandbox workspace-write`, `claude --permission-mode acceptEdits`, `gemini --yolo`).
  - Enforced strict task ID validation, repo-boundary checks, `git worktree list` verification, automatic pre-work claiming, and post-work `write_scope` violation detection.
  - Fixed `review` to use `git diff HEAD` + untracked file list + strict `--base` validation, and upgraded read-only verification to SHA256 file tree hashing.
- **Session & Validation Fixes (`scripts/session.py`, `scripts/validate.py`, `scripts/detect.py`)**:
  - Fixed `HANDOFF.md` bold-colon regex and `git status --porcelain` leading-space truncation in `session.py`, plus added symlink-escape & agent-name checks.
  - Fixed `validate.py` false positive on newly created active worktrees and normalized `./` prefixes in `write_scope` overlap checks.
  - Unified UTF-8 stdio handling across all scripts and expanded GitHub Actions CI to Ubuntu / macOS / Windows × Python 3.10 & 3.11 (30 regression scenarios).

## v2.2.0 (2026-12-13)
- **Lightweight Multi-Agent Dispatch (`scripts/dispatch.py` + `agents.json`)**:
  - Native zero-dependency bridge for **Codex CLI**, **Claude Code**, and **Gemini CLI** (user-extensible via `~/.config/repokeel/agents.json`).
  - Supports `scan`, `ask` (read-only consultation with post-check), `work` (task-card brief + automatic `.worktrees/<id>` physical isolation), and `review` (git diff + `templates/REVIEW.md` rubric).
- **One-Sentence Session Continuity (`scripts/session.py`)**:
  - `resume` (strictly read-only briefing of HANDOFF, recent logs, claimed tasks, dirty files & worktrees).
  - `handoff` (append-only session log; preserves Lead-only `HANDOFF.md` write boundary unless `--as-lead`).
- **v2.1 Governance Hardening & Lint**:
  - Removed hardcoded personal directory names from OSS detection; added `public_remote` + `license` signals and `--oss-mode tracked`.
  - Added real temp-dir symlink probe (`probe_symlink` + `REPOKEEL_FORCE_NO_SYMLINK`), fixed `.github/` Copilot false positive, and added `detect.py --guide`.
  - Added `--coord-ref` coordination branch guard and opt-in `--verify-hooks` to `claim.py`.
  - Expanded `validate.py` to 11 checks (including append-only log deletion check, `HANDOFF.md` index ≤ 10, merged worktree leftovers, and `--strict` for CI).
  - Added GitHub Actions 3-OS CI matrix (`ubuntu` / `macos` / `windows`) and expanded regression suite to 28 tests including docs-to-CLI consistency lint.

## v2.0.1 (2026-12-13)
- Open-source release as RepoKeel with Git claim safety, symlink-escape protection, and OSS zero-pollution mode.

## v2.0.0 (2026-12-13)
- Refactored monolithic 59KB blueprint into modular `SKILL.md`, `references/`, `templates/`, `MIGRATIONS.md`, and 4 zero-dependency Python scripts.
