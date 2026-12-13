# Changelog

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
