# Changelog

## v2.12.2 (2026-12-31)

- **Fixed: close `write_scope` commit/history bypasses and tighten default allowlists in `dispatch.py work`** (PR #25). Snapshots `HEAD` and pre-existing dirty file signatures after auto-claim/worktree setup and before running the Worker; post-run checks inspect both new commits (including rename/copy source and destination paths via `git diff --name-status -z -M`) and newly modified working-tree paths while ignoring untouched pre-existing dirty files. Rejects rewritten commit history (`history_rewritten: true`, `ok: false`) when pre-run `HEAD` is no longer an ancestor of post-run `HEAD`. Tightened `path_in_scopes`: empty `write_scope` no longer allows arbitrary repo files, `tasks/` allows only the dispatched card itself, and `handoff/` allows only the current Worker's dated log (with canonical alias matching such as `claude`/`claude-code`, `agy`/`antigravity`).
- **Fixed: branch `merge-base` fallback, `base_unresolvable`, and `empty_diff` guards in `dispatch.py review`**. When reviewing code on a non-coordination branch without `--base`, resolves `merge-base` across the local coordination branch, `origin/<coord>`, and `origin/HEAD` so committed branch changes are not silently missed; if no base can be resolved on a multi-branch/remote repo, refuses with `failure.reason == "base_unresolvable"` (pass `--base <ref>` or run `git remote set-head origin -a`) instead of silently falling back to `HEAD`. Refuses code reviews (`--spec` unaffected) when both diff and untracked files are empty (`failure.reason == "empty_diff"`, zero disposable copy or external agent calls, including `--dry-run`).
- **Fixed: block reviewer self-approval and unchecked acceptance boxes on `done` transitions (`claim.py`, `validate.py`)**. `claim.py status --to done` rejects `owner` calling with `--role reviewer` (including `#instance` and canonical aliases; `--role lead` remains the explicit single-agent/user acceptance path), requires all acceptance checkboxes under `## 验收条件` (ignoring fenced code blocks) to be checked and non-empty, and auto-populates empty `reviewer` frontmatter. `validate.py` flags `status: done` cards with unchecked acceptance boxes while remaining backward-compatible with historical completed cards.
- **Fixed: detect post-confirmation tampering of `design.md` (`spec.py`, `_common.py`)**. `spec.py confirm-design` now records both spec fingerprint and design body fingerprint (`设计正文指纹`); editing the design body after confirmation raises `design_modified` (and missing/malformed design fingerprint raises `design_fingerprint_missing` for active tasks; finished `done` tasks are not re-checked).
- **Fixed: documentation drift in `templates/AGENT-PROTOCOL.md`**. Replaced the inaccurate remote "rebase/push" wording with the actual `claim.py --remote` behavior (single push, preserves working tree without `reset --hard`, exits with code 2 for manual sync). Synced `templates/DESIGN.md`, `SKILL.md`, `references/profiles/A-engineering.md`, `references/collaboration.md`, and `MIGRATIONS.md`.
- **Tests**: added regression scenarios `test_110`–`test_114` (all verified red before the fix, green after).

## v2.12.1 (2026-12-25)

- **Fixed: clean up child process trees and disposable read-only copies on timeout and `SIGTERM`** (PR #23). Added shared process-group execution (`run_process_group`, `terminate_process_group`) and main-thread `SIGTERM` handling (`install_termination_handlers`) in `scripts/_common.py`, wired into `scripts/dispatch.py` and `scripts/agent.py`. Child CLIs now run in their own process group/session (POSIX `start_new_session=True`; Windows `CREATE_NEW_PROCESS_GROUP` with `taskkill /F /T` fallback) so cancelling or timing out a call terminates descendant processes and guarantees `finally` cleanup of `repokeel-ro-*`, `repokeel-review-*.md`, `repokeel-probe-*`, and probe locks.
- **Fixed: serialize concurrent capability probes per agent** (PR #23). Added an exclusive per-`agent_id` lock (`probe-<id>.lock`) with double-checked cache lookup in `scripts/agent.py:probe_agent` (retaining lock-free fast-path cache hits) so parallel calls after a CLI binary update execute a single probe and immediately reuse its persisted result instead of running duplicate probes.
- **Docs, Discoverability & Packaging** (PR #21, PR #22):
  - Switched primary `README.md` to English alongside `README.zh-CN.md`, added terminal demo (`assets/demo.gif`) and Social Preview (`assets/social-preview.png`), upgraded `SKILL.md` frontmatter description to bilingual English + Chinese, and added `.claude-plugin/marketplace.json` for `/plugin install` plus `CONTRIBUTING.md`, `SECURITY.md`, `.github/ISSUE_TEMPLATE/`, and `.gitattributes` (keeping GitHub repository language detection 100% Python).
  - Added a zero-dependency GitHub Pages static site builder (`.github/scripts/build_site.py` + `.github/workflows/pages.yml`) generating bilingual docs (`/` and `/zh/`), `llms.txt`, `llms-full.txt`, `sitemap.xml`, `robots.txt`, and JSON-LD (`SoftwareApplication` + `FAQPage`) with search-console verification support.
- **Tests**: added offline regression scenarios `test_107`–`test_109` (total 109 scenarios) covering static site / SEO / marketplace artifacts, timeout and `SIGTERM` process-tree & temp-dir cleanup, and concurrent probe deduplication.

## v2.12.0 (2026-12-18)

- **Added: repeatable `--only <relative-path>` for `dispatch.py ask`** (not supported on `review` or `work`; PR #19). Copies only the requested paths into a plain read-only directory without `.git` or `alternates`, preserves per-project consent on `<repo>`, and reports `isolation.subset` and `isolation.selected_files`. Supports explicitly listed git-ignored files while rejecting ignored or empty directories, symlinks/junctions, invalid paths, `.git`, and common credential/key filenames (`.env` / `.env.*` except `.example`, `.sample`, `.template`; `*.pem`; `*.key`; `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `id_dsa*` except `*.pub`). Updated the `ask` `isolation_too_large` guidance to mention `--only`.
- **Fixed: symlink escape in full-repository `create_readonly_copy`**. Skips absolute, relative, and chained symlinks resolving outside the copy or repository into `skipped_links`, while preserving valid in-repo relative symlinks (e.g. `CLAUDE.md -> AGENTS.md`).
- **Added: `ToolSearch` invariant warning in `agent.py save` and `probe`**. Emits `warnings` (omitted when empty) when a Claude template's `readonly_args` sets `--tools` (other than `default`) without `ToolSearch` or `--strict-mcp-config`.
- **Docs (`SKILL.md`, `references/agents.md`)**: added guardrails against bypassing `dispatch.py` or hand-rolling CLI flags, tightened local template customization wording (`agent.py save --replace` by user request only), and noted that `ask --only` isolates repository files and Git history only (not global Claude config, memory, hooks, or MCP).
- **Tests**: added 5 offline regression tests (`test_102`–`test_106`, total 106 scenarios) and updated `README.md` / `README.en.md`.

## v2.11.1 (2026-12-17)

- **Fixed: included `ToolSearch` in the built-in `claude` read-only template** (`agents.json` and `KNOWN_KIND_TEMPLATES`: `--tools Read,Grep,Glob,WebSearch,WebFetch,ToolSearch --allowedTools ...`). Previously, omitting `ToolSearch` from `--tools` disabled Claude Code's deferred tool loading and eagerly injected every configured MCP server's full JSON schema into every read-only call (on a machine with 316 MCP tools, first-turn cache creation spiked from ~30k to ~245k tokens). Keeping `ToolSearch` preserves normal on-demand MCP loading and cuts cold read-only context size by ~88% while keeping `Write`, `Edit`, and `Bash` unavailable. Users who want to skip external MCP servers entirely for read-only calls can override with `--strict-mcp-config` via `agent.py save --replace` (documented in `references/agents.md`).

## v2.11.0 (2026-12-17)

- **Changed: enabled web access and work-mode tools in default templates** (no new `dispatch.py` flags; local read-only file protection stays intact):
  - `codex` (`agents.json` and `KNOWN_KIND_TEMPLATES`): added `--search` to both `readonly_args` and `write_args` while keeping `--sandbox read-only` / `workspace-write`.
  - `claude` (`agents.json` and `KNOWN_KIND_TEMPLATES`): updated `readonly_args` to `--tools Read,Grep,Glob,WebSearch,WebFetch --allowedTools Read,Grep,Glob,WebSearch,WebFetch`, and `write_args` to `--permission-mode acceptEdits --allowedTools Bash,WebSearch,WebFetch`.
  - `gemini`: unchanged (web access `[待验证]`).
  - Existing `codex` / `claude` probe caches refresh automatically due to template hash changes; users inspecting sensitive or untrusted repositories can tighten local overrides via `agent.py save --replace`.
- **Docs: verified Antigravity CLI (`agy` 1.5.31) template** in `references/agents.md` using session-only `--settings` `permissions.deny` (`write_file(*)`, `command(*)`, `mcp(*)`, `execute_url(*)`) instead of `--mode plan`, allowing `read_file(*)` and `read_url(*)` in read-only mode (and `read_url(*)` in write mode). Verified across repeated probes, adversarial write/subagent/workflow checks, live web search, and an end-to-end `dispatch.py review` run on macOS.
- **Maintenance**: deduplicated `assert_safe_write_path` (`scripts/bootstrap.py`) and `infer_coord_ref` (`scripts/claim.py`) to reuse `scripts/_common.py`; listed all 10 CLI scripts (adding `task.py` and `agent.py`) in `README.md` and `README.en.md`; escaped the raw `U+FEFF` BOM literal as `"\ufeff"` in `tests/test_skill.py` (`test_40`) to avoid hidden-character scanner warnings.

## v2.10.0 (2026-12-15)

- **Added: opt-in operations practices for Profile A** (the P2 items of the 2026-12-14 coverage review). Profile A gains section 13, five items that each state when they apply, and projects that meet none of the conditions skip them:
  - **Observability** for services and long-running processes: structured logs without secrets or personal data, key metrics, a health check, no internal details in external errors.
  - **Postmortems** after incidents, data loss, security events or user-facing rollbacks, written blameless with `templates/POSTMORTEM.md`; action items carry an owner (a role) and a due date.
  - **Runbooks** once a failure has been handled twice or a manual operation exists, with `templates/RUNBOOK.md`; a runbook not exercised for six months is treated as possibly stale.
  - **Tech debt** kept in one living document, `<docs>/tech-debt.md`, from `templates/TECH-DEBT.md` (`TD-NNN` entries); A-tier changes check related entries.
  - **Performance**: measure before optimising, and set budgets for critical paths in the design.
- `references/core.md` points its postmortem and runbook document categories to the new templates.
- Templates name roles, never people or contact details. No script changes: `validate.py` does not check these documents, and `bootstrap.py` creates none of them.
- Added regression scenarios 100 and 101.

## v2.9.0 (2026-12-15)

- **Added: design/spec consistency checks**, so a design that drifts from its spec is caught before work is dispatched (found in the v2.4.1 trial, where the conflict only surfaced after the worker started).
  - **`spec.py check <repo> <spec_ref>`** (read-only) reports: an AC of `spec.md` missing from the design's test strategy (`ac_not_covered`), a design reference to an AC the spec does not define (`ac_unknown`), duplicate or missing AC definitions, a reversed or over-wide AC range such as `AC-1～AC-500` (`ac_range_invalid`, never narrowed silently), a design confirmed while the spec is a draft (`status_order`), an unconfirmed spec or design, and a design that is confirmed without a spec fingerprint (`fingerprint_missing`) or whose spec changed afterwards (`design_stale`). Exit code 1 when anything is reported.
  - **`spec.py confirm-design <repo> <spec_ref> [--by <who>]`**, run after the user confirms the design, marks `design.md` confirmed and records a fingerprint of `spec.md`. The fingerprint ignores the status and confirmer lines of the header (above the first `## ` heading), line endings and trailing whitespace, so marking the spec implemented does not make the design stale, while the same kind of line in the body still counts. It refuses, writing nothing, while the spec is unconfirmed, either file still has fill-in markers, the AC check fails, the design is reached through a symlink (`design_symlink`) or changes while being confirmed (`design_changed`); only those header lines of `design.md` change, and its line endings and file mode are kept (the temporary file is owner-only while it is written). Headings count the Markdown way, so `## ` indented by up to three spaces also ends a section or the header.
  - **Gates**: `dispatch.py work` refuses a card whose spec fails the check and lists every issue; `validate.py` reports it as an error once the task has started, a warning while `todo`, and skips `done` tasks; `dispatch.py review --card` still runs, adds the check result and asks the reviewer to list design-vs-spec drift separately from code-vs-design drift.
  - **`dispatch.py review --spec <spec_ref>`** sends `spec.md` and `design.md` (no diff) to a read-only reviewer with the new `templates/DESIGN-REVIEW.md` rubric: per-AC consistent / conflicting / not covered, non-goals overstepped, guard rails broken, and a pass / return verdict. It uses the same reviewer choice, read-only copy and delivery as code reviews; results carry `mode: "design"` and `diff_delivery: "none"`. It cannot be combined with `--card` or `--base`, and an empty `--spec` is refused instead of falling back to a code review.
- `dispatch.py work` names fill-in markers and every consistency issue in one refusal. A review brief too long for the command line now goes through the external file whenever the reviewer can read one, also for reviewers that run commands (an embedded spec alone can exceed the limit).
- `templates/DESIGN.md` gains the fingerprint line and an AC-2 row, so the two templates agree.
- Added the `samples/design-review-v241/` Golden Case and regression scenarios 92–99.

## v2.8.1 (2026-12-15)

- **Fixed: a `#` in a quoted task-card value no longer cuts it off.** `title: "Fix #42 login timeout"` was read as `Fix`, so `session.py resume` and the work brief showed a truncated title. Front-matter values are now read the YAML way:
  - a quoted value ends at its closing quote, so a `#` inside it is text; only spaces and a `# comment` may follow the closing quote;
  - double-quoted escapes (as `task.py` writes them) are decoded, and `''` inside single quotes is one quote;
  - unquoted values still drop a ` # comment`.
- `session.py` and the `write_scope` readers in `dispatch.py` and `validate.py` had their own copies of the old rule; they now share `clean_scalar`. A comment-only `write_scope` item (`- # note`) is now ignored in `dispatch.py`; before, it was read as a scope named `# note`.
- **Fixed (since v2.6.0): Windows lock-directory races in `task.py new` and `claim.py`.** Windows reports creating a lock directory that another process is still deleting as access denied, so concurrent card creation or claiming could fail with `PermissionError` (seen once in CI). As with the `state.json` lock in v2.8.0, that now counts as a busy lock and is retried until the usual timeout, and the timeout message names the last error; on other systems `PermissionError` still fails immediately.
- Added regression scenarios 90 and 91.

## v2.8.0 (2026-12-15)

- **Read-only agents run in a disposable copy**:
  - **The copy**: `dispatch.py ask` and `review` no longer run the agent in the user's repository. They copy the working tree into a separate temporary repository outside it and run the agent there. The copy includes staged, unstaged and untracked changes, but no ignored files and no submodule contents. It shares only the object store, through alternates, and the brief's working directory points at it.
  - **After the call**: the files, staged entries and HEAD of the copy are compared, any change is reported as `readonly_violation` with `mutated_files`, and the copy is deleted. A result field `isolation` describes the copy.
  - **Size limit**: working trees above 20,000 files or 512 MB are refused with `isolation_too_large` (raise the limit with `--max-copy-mb`), and a copy that cannot be built returns `isolation_failed`. Neither falls back to running in the repository.
- **A read-only template that wrote once stays untrusted**: a write seen in a probe or in a real read-only call is recorded as `readonly_tainted` in `state.json`, separately from the probe cache. Later clean probes, and CLI upgrades, do not clear it; only changing the read-only args (`save --replace` with new `--readonly-args` or `--model-args`) does. Tainted templates are refused for `ask` / `review` with the source, time and changes in `failure.detail`, are left out of read-only alternatives, and are shown by `agent.py status`.
- Removed the unused internal helper `invoke_agent` from `dispatch.py`.
- Fixed (since v2.7.0): on Windows, concurrent writes to `state.json` could crash with `PermissionError` when one process created the lock file while another was still deleting it; that now counts as a busy lock and is retried until the usual timeout.
- Upgrading: read-only briefs now name the temporary copy as the working directory. A v2.7.0 installation that writes the same `state.json` drops the `readonly_tainted` records, because it does not know the field.
- Added regression scenarios 88 and 89 (89 total). Implemented by Claude and accepted by the user.
- `agent.py probe` records what a read-only probe changed in its temporary repository (`mutations`: path and `added` / `modified` / `removed` / `added_dir` / `removed_dir`, or `HEAD` `moved` for a new commit; at most 20, with `mutations_truncated`). The record is cached with the probe, and when `dispatch.py` refuses a reviewer for `readonly_unverified`, `failure.detail` names those changes and the result carries the probe summary.

## v2.7.0 (2026-12-15)

- **Any local AI CLI can be dispatched, with no adapter code**:
  - New `scripts/agent.py`. `find` locates commands by name and lists common user install directories by `stat` only, never running them. `save` stores a command template that the lead agent writes after reading a CLI's `--help`. `probe` verifies a template in a throwaway Git repository and caches the result by binary path, size, modification time and template hash. `consent`, `prefer`, `fallback` and `status` manage per-project records.
  - Templates are data: `readonly_args`, `write_args` and `model_args`, with `{prompt}` (standalone, embedded as in `-p={prompt}`, or omitted for stdin), `{model_args}` and `{model}`. They are executed as argument lists, never through a shell. The built-in codex / claude / gemini entries in `agents.json` are now templates and expand to exactly the same command lines as before; old user entries with `kind` or `args` keep working.
  - `probe` checks that the CLI replies with a random token on its first line, that the read-only template changes nothing (it is asked to create a file), and whether the CLI can read files, run commands (`git hash-object` on an uncommitted file, which cannot be read from `.git`) and read files outside its working directory.
- **`dispatch.py` checks before it sends anything**: the command must be installed, the agent must have the user's consent for this project, and a valid probe must show the template is read-only (`ask` / `review`) or can write (`work`); a missing probe runs automatically. Refusals leave no side effects: no claim and no worktree.
- **Reviews get the diff the reviewer can use**: reviewers that can run commands get the diff as before; others get the full diff inline. When it exceeds the command-line limit (30,000 characters on Windows, 100,000 bytes elsewhere), the brief goes to a 0600 temporary file outside the repository, removed afterwards. When the reviewer cannot read that file either, the review is refused. Reviewers that can neither run commands nor read files also get untracked new files inline.
- **Failures come with alternatives, and only authorized reviews switch**: failures return `failure` and ranked `alternatives` (consented and from a different vendor than the implementer first). `review --to` is optional and defaults to the project's remembered reviewer. A review switches reviewers only along the order the user authorized for the project, and reports `reviewer_switched`; it never switches after a reviewer changed files. `work` and `ask` never switch.
- **Discovery**: `detect.py --guide` lists configured agents found on this machine (`local_agents`), and `session.py resume` reports agents and commands installed or removed since the last run, once each (`agents_changed`); directories over the 500-entry listing cap are left out of the comparison and listed in `unscanned_dirs`.
- New `references/agents.md` for the lead agent: discovery, asking before first use in a project, writing and probing templates, reviewer choice and fallback authorization. SKILL.md routes the new `agent` intent there and no longer claims built-in support for specific tools.
- Consent, preferences and probe results live in the user's config directory (`REPOKEEL_CONFIG_DIR`, `$XDG_CONFIG_HOME/repokeel` or `~/.config/repokeel`), never in the project.
- Known limitations: writes inside `.git` that leave `HEAD` unchanged are not detected as read-only violations; probes run without `--model` and the cache does not distinguish models; an upgrade that keeps a binary's size and modification time does not invalidate the cache; an agent with an unfamiliar name installed in an unscanned directory is found only when named.
- Tested with Antigravity (`agy`): its `--mode auto --sandbox` template works for `work`, but no read-only template passed the probe; `--mode plan` either produces no output in headless runs or, with permissions granted, writes files. `dispatch.py` therefore refuses it as a reviewer, as designed.
- Implemented through task cards T005–T007 by Antigravity (`agy`, Gemini 4 Neon) and reviewed by Claude; added regression scenarios 77 and 79–87 (87 total).

## v2.6.0 (2026-12-14)

- **`task.py new` creates task cards**: assigns the next free `T` number (or takes `--id`), fills `templates/TASK.md` with `--scope`, `--spec`, `--depends`, `--reviewer` and `--slug`, and refuses cards whose `write_scope` overlaps an unfinished card (case-insensitively on case-insensitive file systems), duplicate numbers, missing dependencies or a missing spec directory. Creation is serialised by a lock file under `tasks/` that names its holder, and the card is created exclusively. `--dry-run` only previews. The `workspace` field is the placeholder `agent/<agent>/<ID>`.
- **`validate.py` works inside a linked worktree**: when the target has no `AGENTS.md` (OSS `exclude` mode keeps governance files local to the main checkout), it validates the main checkout instead and reports `governance_root` with a note. Known limitations: a subdirectory of a linked worktree also switches; in `tracked` mode an `AGENTS.md` deleted inside a worktree falls back to the main checkout.
- **`dispatch.py work` writes the worker's progress back to the task card**:
  - The brief asks the worker to end its report with a `【任务卡进度】…【/任务卡进度】` block: at most 40 lines of 300 characters, last line `状态：review|blocked|in-progress`.
  - Only the last complete block counts. Lines are stripped of control and format characters and escaped so they cannot start headings, fences, lists or HTML; recorded paths escape invisible characters reversibly.
  - The entry, marked "dispatch 代记", is appended at the end of the card's progress section, skipping fenced code at top level and inside lists, block quotes and indented continuations, under the claim coordination lock, preserving line endings.
  - The card moves to `review` / `blocked` as the worker through `claim.py status` only when the run returned 0, nothing was changed outside `write_scope` (rename and copy sources included) and the change check itself succeeded. The result reports `card_update`.
  - Known limitation: deeper Markdown container nesting (for example a list inside a block quote) can still mislead the section search.
- **Failed agent runs keep the end of stderr**: `dispatch.py` keeps the first 200 and last 800 characters instead of the first 1,000, so the real error is no longer cut off behind a CLI's startup banner.
- Implemented through task cards T002–T004 created with `task.py new` and dispatched with `dispatch.py work`; T004's last round was finished by the Lead after the worker became unavailable and reviewed by a different model family. Added regression scenarios 74–76 and a check that `main_worktree_root` keeps paths verbatim (77 total); new golden case for the progress block in the work brief.

## v2.5.0 (2026-12-14)

- **Pre-existing issues no longer block a review**:
  - `templates/REVIEW.md` gains a "既有问题" (pre-existing issues) rule: judged against the diff base, an issue that existed before the change and that the change neither introduced nor made worse (wider impact or easier to trigger) is listed separately as "既有问题（不阻断）" with its usual high / medium / low grade, for the user to schedule, and is never a reason to send the change back. Issues the change introduces or worsens are graded as usual; so are pre-existing issues the linked spec explicitly asks this requirement to fix. The verdict rule states that out-of-boundary and pre-existing issues do not count towards blocking.
  - `dispatch.py review` names the diff base in the brief, with its resolved commit SHA (`HEAD` by default, or `--base`), and reports `diff_base` / `diff_base_sha` in `--dry-run` output, so reviewers judge pre-existing issues against the right code.
  - `references/collaboration.md` §6: the Lead records pre-existing issues listed by a review in the `HANDOFF.md` to-do list for the user to schedule, instead of reworking them within the current requirement.
  - Found in the first end-to-end workflow trial (v2.4.1), where a pre-existing detector behaviour was graded high and had to be resolved by narrowing the spec boundary.
  - New golden case for the review brief; regression scenario 72 extended.

## v2.4.1 (2026-12-14)

- **`detect.py` recognises Python projects without a dependency manifest**:
  - `setup.py`, `setup.cfg` and `Pipfile` now count as Python manifests and signal Profile A; `setup.py` is matched by name only, never read.
  - Standard-library projects are detected from `.py` files found by one bounded breadth-first scan: at most two directory levels and 2,000 entries in total, never following symbolic links, skipping `venv`, `node_modules`, `site-packages`, `__pycache__` and hidden directories, and skipping unreadable subdirectories. Profile A then cites `python_sources`.
  - Test command: `pytest` when there is a pytest clue (`pytest.ini`, `conftest.py`, a `[pytest]` section in `tox.ini`, or `pytest` in a manifest), otherwise `python3 -m unittest discover -s tests` when `tests/` directly holds `test_*.py`, otherwise none. Projects with a manifest but no pytest clue no longer get `pytest` by default. Manifests are read line by line, at most 256 KiB each; Profile B / D dependency matching still uses the first 8,192 characters.
  - Known limitations: Python code only three or more levels deep, or beyond the scan budget, is not detected; the rest of the detector still lists the root directory without a cap, follows links for `src`-style directories and `AGENTS.md`, and fails when the root itself is unreadable.
  - Implemented by Codex through `dispatch.py work` on task card T001 and accepted after two `dispatch.py review --card` rounds. Added regression scenario 73 (73 total).

## v2.4.0 (2026-12-14)

- **Guard boundaries and review convergence**:
  - `templates/SPEC.md` gains a "防护边界" (guard boundary) section between the acceptance criteria and the constraints: what is promised, which scenarios are defended, which are explicitly not (known limitations), and what happens beyond the boundary. Requirements without security, read-only, isolation or consistency promises write "不涉及" (not applicable). Unfilled, it carries `[待填写` markers, so the existing spec gate blocks dispatch until it is written; specs created earlier are not affected.
  - `templates/REVIEW.md`: only high-severity issues send a change back; without them the verdict is `通过（可合并）` and medium / low issues are suggestions that the implementer fixes now or registers as known limitations. Breaking a scenario the spec promises to defend is high. Issues under "不防" or beyond what is promised are listed as "边界外（登记为已知限制）" and never block; a boundary drawn wrong is raised once as a spec issue for the user to decide. A re-review only checks the previously returned items and regressions from the fix; new medium / low findings in code reviewed last round and unchanged since do not block.
  - `dispatch.py review --card` asks the reviewer to judge blocking issues against the spec's guard boundary.
  - `references/collaboration.md` §6: after three consecutive rejected rounds of independent review on the same requirement, the Lead stops automatic rework and asks the user to narrow the scope, register the remaining issues as known limitations (in the spec's "不防" list, and in the CHANGELOG when users can see them), or keep fixing.
  - Profile A §8: requirement specs with security / read-only / isolation / consistency promises must fill in the guard boundary.
  - New golden case for the review brief; added regression scenario 72 (72 total).

## v2.3.0 (2026-12-14)

- **Quality and release practices (P1)**:
  - New `scripts/release.py check <dir> <version>`: read-only release preflight, run on the repository root after the release commit. It validates SemVer (ASCII digits only), every registered version location (all declarations must agree), a CHANGELOG heading (`## vX.Y.Z` / `## X.Y.Z` / `## [X.Y.Z]` on a real heading line outside fenced code; `Unreleased` does not count), that neither `vX.Y.Z` nor `X.Y.Z` is already a tag, and a clean working tree (untracked files always count), and reports every problem at once as JSON, including the checked `commit` and the checks that actually ran (`checked`).
  - Version locations come from `release.json` at the repository root, or are detected from `package.json`, and from `pyproject.toml` / `Cargo.toml` on Python 3.11+ (standard `tomllib` only; on 3.10 register them in `release.json`).
  - Strictly read-only and tamper-resistant: `release.json`, version files and the changelog are read from the blobs of the `HEAD` commit pinned at the start, never from the working tree, and only when git proves they are committed regular files; local edits hidden by `assume-unchanged` / `skip-worktree`, ignored files, symlinks and special files cannot change or stall the verdict. Git failures are reported, never taken as "absent". Every git call disables optional index refreshes, replacement objects and lazy fetching; a partial clone on Git older than 2.45 is refused before any object is read. Non-version captures are never echoed.
  - New `release` intent and `references/release.md` checklist: SemVer, version files and changelog, tests, preflight after the release commit, CI green on the release commit via a PR (tied to the SHA with `gh run list --commit` and `git merge-base --is-ancestor`), fast-forward merge and an annotated tag on that same `$SHA`, user confirmation before merge / tag / push, GitHub Release (`--prerelease` for pre-releases, never `--latest`), branch cleanup and rollback (never rewrite pushed history; ship a patch release instead).
  - `templates/REVIEW.md`: seven review dimensions (design, correctness, complexity, tests, naming and comments, docs, security) and a required test-effectiveness verdict: would the new tests fail on the code before the fix?
  - Profile A §12: every change ships with tests, fix tests must fail on the old code, assertions check the concrete reason, flaky tests are fixed or quarantined (never rerun until green), CI must be green to merge or release, plus dependency and secret scanning advice. New Profile A projects get the rule in `AGENTS.md`.
  - `samples/`: golden cases for the dispatch briefs and the intent table (Profile D), compared by the regression suite.
  - Reviewed by Codex over sixteen read-only rounds; every finding was fixed with a regression test verified to fail on the code before the fix.
  - Added regression scenarios 59–71 (71 total).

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
