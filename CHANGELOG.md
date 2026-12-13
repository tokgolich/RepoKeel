# Changelog

## v2.0.1 (2026-12-13)
- **Open-Source Release as RepoKeel**: Rebranded from internal `agent-workspace-init` skill into standalone open-source repository.
- **Git & Claim Safety (`scripts/claim.py`)**:
  - Removed destructive `git reset --hard` on push failure; working tree is always preserved.
  - Added main index sync (`git reset -q HEAD -- <card>`) after isolated `GIT_INDEX_FILE` commits.
  - Moved lock to `git-common-dir` for cross-worktree mutual exclusion with stale-lock recovery.
  - Added explicit state machine transitions, role checks, fail-closed lease parsing, and automatic local-lock mode for OSS-ignored cards.
- **OSS Zero-Pollution & Security (`scripts/bootstrap.py`, `scripts/detect.py`)**:
  - Root-anchored `.git/info/exclude` rules keep public `git status` completely clean in OSS `exclude` mode.
  - Added symlink-escape write protection and unique `.bak` backup naming.
  - Removed false-positive profile signals (`scripts` dir, `playwright` dep), sanitized remote URL credentials, and prevented version downgrades.
- **Validation & Tests (`scripts/validate.py`, `tests/test_skill.py`)**:
  - Expanded regression suite to 15 scenarios covering push failures, index sync, symlink escapes, OSS cleanliness, and state machine permissions.

## v2.0.0 (2026-12-13)
- Refactored monolithic 59KB blueprint into lightweight 80-line `SKILL.md` router, modular `references/`, real `templates/`, `MIGRATIONS.md`, and 4 zero-dependency Python scripts.
- Introduced orthogonal governance tiers (`Lite` / `Standard` / `Parallel`) and OSS mode with local-ignore anti-loss guardrails.
