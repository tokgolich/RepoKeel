# Changelog

## Unreleased

- **Quality and release practices (P1)**:
  - New `scripts/release.py check <dir> <version>`: read-only release preflight. Validates SemVer, every registered version location, the CHANGELOG heading (`## vX.Y.Z` / `## X.Y.Z` / `## [X.Y.Z]`; `Unreleased` does not count), existing tags and a clean working tree, and reports all problems at once. Version locations come from `release.json` at the repository root, or are detected from `package.json`, and from `pyproject.toml` / `Cargo.toml` on Python 3.11+.
  - New `release` intent and `references/release.md` checklist: SemVer, version files and changelog, tests, preflight after the release commit, user confirmation before merge / tag / push, CI gate, GitHub Release, branch cleanup and rollback (never rewrite pushed history; ship a patch release instead).
  - `templates/REVIEW.md`: seven review dimensions (design, correctness, complexity, tests, naming and comments, docs, security) and a required test-effectiveness verdict: would the new tests fail on the code before the fix?
  - Profile A §12: every change ships with tests, fix tests must fail on the old code, assertions check the concrete reason, flaky tests are fixed or quarantined (never rerun until green), CI must be green to merge or release, plus dependency and secret scanning advice. New Profile A projects get the rule in `AGENTS.md`.
  - `samples/`: golden cases for the dispatch briefs and the intent table (Profile D), compared by the regression suite.
  - Hardening from an independent read-only review: `release.py` runs git with `--no-optional-locks` (a status check can no longer rewrite `.git/index`), always counts untracked files whatever `status.showUntrackedFiles` says, accepts only committed version files and never echoes a non-version capture, keeps `release.json` inside the repository, recognises CHANGELOG headings only on real heading lines outside fenced code, accepts ASCII digits only, parses TOML with `tomllib` (with a safer fallback on Python 3.10), and reports every failure after argument parsing as JSON (argument errors come from argparse). The checklist now requires CI to pass on the release commit (via a PR) before the fast-forward merge and before tagging, and pre-releases use `--prerelease` instead of `--latest`.
  - Second review round: version files are checked to be committed regular files (no symlinks) before anything is read from them; a fence is closed only by a bare fence line (CommonMark), so `~~~md` inside a block no longer exposes example headings; all declared TOML versions (e.g. `[project]` and `[tool.poetry]`) must agree; the Python 3.10 fallback refuses multi-line TOML strings instead of guessing; the check writes no bytecode next to the scripts; the checklist ties the CI result to the release commit (`gh run list --commit`, `git merge-base --is-ancestor`).
  - Third review round: version files are read only when git proves they are committed in `HEAD` as regular files (outside git, when git fails, or when only staged, nothing is read); quoted TOML keys count as versions, non-string or inherited versions are refused, and the Python 3.10 fallback refuses dotted keys; tests expect the 3.10 behaviour when `tomllib` is missing; the checklist merges and tags the CI-verified `$SHA` explicitly.
  - Fourth and fifth review rounds: the check must run on the repository root, and every file it reads (`release.json`, version files and the changelog) passes the same committed-regular-file gate first; a config that fails the gate is an error, never a silent fallback to auto-detection.
  - Sixth review round: all files are read from the blobs of the `HEAD` commit pinned at the start (reported as `commit`), never from the working tree, so edits hidden by `assume-unchanged` / `skip-worktree` cannot change the verdict and special files cannot stall it.
  - Seventh review round: a git failure is never mistaken for a missing `release.json` or version file (no fallback to auto-detection); every git call disables replacement objects (`--no-replace-objects`) and lazy fetching in partial clones (`GIT_NO_LAZY_FETCH`, Git 2.45+); a partial clone (`extensions.partialClone`, `remote.*.promisor` or `remote.*.partialclonefilter`) on older Git, or when git config cannot be read, is refused before any object is read.
  - Ninth review round: a check run from a subdirectory is refused before any other git query, and `checked` lists only the checks that actually ran (empty after an early refusal); tags are listed once with `git for-each-ref` (a name lookup exits 1 both for "absent" and "could not look"), and a failing listing is an error, never taken as "no such tag".
  - Thirteenth review round: this repository's own self-check test takes the expected version from the commit the check reads, so the release flow (bump, run tests, then commit) is not blocked.
  - TOML versions are read only with the standard `tomllib` (Python 3.11+); the hand-written Python 3.10 fallback is removed because a partial parser gave different verdicts on different Python versions. On 3.10, `pyproject.toml` / `Cargo.toml` projects register their version location in `release.json`.
  - Added regression scenarios 59–71 (71 total); each new test fails on the code before the change.

## v2.2.5 (2026-12-14)
- **Spec-driven development workflow (P0 engineering practices)**:
  - New `scripts/spec.py`: `new` creates `<docs>/specs/YYYYMMDD-<slug>/{spec.md, design.md}`, `adr` creates the next numbered `ADR-NNNN`; `<docs>` is `docs/internal/` in OSS exclude/gitignore mode. Never overwrites, stays inside the repo.
  - New templates `SPEC.md` (scope + non-goals, numbered Given/When/Then acceptance criteria), `DESIGN.md` (alternatives, contracts, edge cases, AC-mapped test strategy, rollback, task split), `ADR.md` (immutable once accepted), `PR.md`; task cards gain a `spec:` field.
  - `dispatch.py work` embeds the spec and design in the brief (specs under ignored `docs/internal/` are absent from fresh worktrees) and refuses to dispatch, before claiming or creating a worktree, while `[待填写` markers remain; `dispatch.py review --card` asks the reviewer to rule on every acceptance criterion.
  - `validate.py` check 12 (spec gate): referenced spec folders must exist inside the repo with `spec.md` + `design.md`; unfilled markers or over-long files are an error once a task leaves `todo`.
  - Profile A gains §8–11: spec-driven flow (mandatory for A-gate work in Standard/Parallel), follow existing conventions, Conventional Commits + PR template, development Definition of Done.
  - Hardening from an independent read-only review: spec files must resolve inside the repo (symlink escape refused, nothing sent to other agents); specs are embedded whole and rejected above 50,000 characters instead of being truncated; process docs never fall back to public `docs/` when the OSS mode is ambiguous or unrecorded; `review --card` fails on a missing card and, from a task worktree, reads the card and spec from the main checkout; `spec.py` creates files exclusively and numbers ADRs under a cross-process lock; template guidance no longer trips the gate.
  - Delegated `HANDOFF.md` updates apply only when the Lead is the user (`--lead` default); a named agent Lead keeps Lead-only wording.
  - Second review round: local-only specs/ADRs are written only after `git check-ignore` confirms every real target path is ignored (dotfile-only or negation rules no longer leak them); a failed `spec.py new` rolls back only its own files; ADR numbers are claimed by atomic per-number marker directories (no time-based lock stealing) and grow past 9999; task-card fields are parsed by one shared parser and duplicated fields are rejected; a stale card copy in a task worktree must agree with the main checkout.
  - Third review round: the ADR number actually claimed is re-checked against ignore rules; local-only docs refuse paths already tracked by git and fail closed when git cannot answer; `spec.py new` stages files in a private folder and publishes it with one rename (failures only remove its own staging folder); duplicated front-matter keys are refused by `claim.py`, `dispatch.py` and `validate.py` alike, and `key:  # comment` reads as empty; `review --card` treats the main checkout as authoritative (absolute paths normalised) and refuses diverging card or spec copies.
  - Fourth review round: front-matter keys must be plain ASCII (a no-break space before `:` or a leading tab is refused, so no parser reads a hidden second copy of a field); the tracked-path check is case-insensitive on case-insensitive repos; `spec.py new` staging copies are checked like the final files; `review --card` normalises card paths by the owning registered worktree and never falls back to a worktree copy of a spec missing from the main checkout.
  - Fifth review round: `claim.py`, `dispatch.py` and `validate.py` share one front-matter extractor (`split_card`): the front matter ends only at an exact `---` line, and `----`-style lines or exotic line breaks (e.g. U+2028) are refused instead of being read differently by each parser; `review --card` matches the owning worktree by filesystem identity, so differently-cased paths on case-insensitive filesystems are still compared with the main checkout.
  - Added regression scenarios 44–58 (58 total); each new test fails on the code it guards against.
- **Resolve the HANDOFF.md write-permission conflict**: the closing DoD asked agents to refresh `HANDOFF.md` while the file said "Lead only". `collaboration.md` §1 now defines delegated updates: in `Lite` / `Standard` (user is Lead) an agent closing out on the user's instruction may incrementally refresh `HANDOFF.md` / `AGENTS.md` and must note it in its `handoff/` log; locked decisions still need user confirmation. `Parallel` stays Lead-only. Generated `HANDOFF.md` / `AGENTS.md` render the rule per tier. Added regression scenario 43 (43 total).

## v2.2.4 (2026-12-14)
- **Ignore files always use LF (`scripts/bootstrap.py`)**: `.gitignore` and `.git/info/exclude` are appended with `newline="\n"`, so Windows no longer writes CRLF; existing user lines (including CRLF ones) are kept byte-for-byte. Added regression scenario 42 (42 total).

## v2.2.3 (2026-12-14)
- **Windows CRLF false positive in `tracked` mode (`scripts/bootstrap.py`)**: stale-rule detection now probes a file inside `handoff/` / `tasks/` instead of the directory path with a trailing slash, which made `git check-ignore -v` report blank CRLF `.gitignore` lines as matching rules on Windows. Added regression scenario 41 (41 total).

## v2.2.2 (2026-12-14)
- **OSS local-only process docs (`docs/internal/`)**:
  - `exclude` / `gitignore` modes now ignore `/docs/internal/` and `bootstrap.py` creates it, so research, design drafts, PRDs and prototypes stay local while finalized public docs under `docs/` remain committable.
  - Rendered `AGENTS.md` documents the split; `validate.py` warns when the rule is missing and errors when `docs/internal/` exists but is not ignored; `bootstrap.py --upgrade` appends the rule to existing repos.
  - `validate.py` also fails when files under `docs/internal/` are already tracked/staged (ignore rules never apply to the index) and checks every real file, so `*` + `!` negation rules cannot leak drafts; non-ASCII paths handled via `-z` / `core.quotePath=false`.
  - `bootstrap.py` reports already-tracked internal docs as `warnings` and never auto-untracks or deletes them.
  - `--upgrade` now keeps the OSS mode recorded in `AGENTS.md` (`gitignore` / `tracked` are no longer silently switched to `exclude`); `detect.py` exposes `existing_oss_mode`.
  - The B-gate line in generated `AGENTS.md` points OSS process drafts to `docs/internal/` (private repos unchanged).
  - Tracked-file lookup is shared in `_common.git_tracked_under`: uses `:(icase)` on case-insensitive repos (`Docs/Internal/` is caught) and treats an unreadable index as a validation error instead of "nothing tracked".
  - An explicit `--upgrade --oss-mode <mode>` is written back to the `AGENTS.md` header (and a missing `OSS 模式` field is filled in), so the next default upgrade and `validate.py` use the new mode.
  - `AGENTS.md` metadata parsing is shared in `_common.parse_agents_header`: `detect.py`, `bootstrap.py` and `validate.py` read (and upgrades rewrite) only a line-anchored `> 框架版本：` metadata line within the first 10 physical lines (UTF-8 BOM tolerated; no character truncation; fields are `｜`-separated segments that must start with their key, so list items and inline-code examples are ignored; several metadata lines or a duplicated field are rejected by `validate.py` and by every `bootstrap.py` path before any write), so body examples like `OSS 模式：none` are never parsed or modified; `validate.py` warns when the header lacks the OSS field.
  - Switching to `--oss-mode tracked` reports stale ignore rules that still hide collaboration files (with file:line, skipping `!` re-include rules) instead of silently claiming success; ignore files are never auto-edited.
  - Added 10 regression scenarios (40 total).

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
