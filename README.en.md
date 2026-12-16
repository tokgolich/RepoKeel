# RepoKeel

> **Seamless handoffs across AI coding agents. Dispatch Codex in an isolated worktree, review with Claude, and keep your open-source repo spotless.**  
> *One repo. One keel. Every agent.*

[中文文档](./README.md) · [Skill Spec](./SKILL.md) · [Migrations](./MIGRATIONS.md) · [Changelog](./CHANGELOG.md)

---

## How You Use It (Just Talk — Zero Manual Commands)

Open any project in Claude Code, Codex, Antigravity, or Gemini CLI and speak naturally. **Your agent automatically runs all underlying detection, isolation, claiming, and validation scripts behind the scenes**:

- **"Set up AI collaboration rules for this repo."** — Auto-detects stack & OSS status, wires `AGENTS.md` / `CLAUDE.md` / `GEMINI.md` from one source of truth, zero questionnaires.
- **"Pick up where Claude left off yesterday."** — Read-only briefing of current stage, locked decisions, dirty files, and active tasks in seconds.
- **"Hand T001 to Codex."** — Atomically claims the card, spins up an isolated `.worktrees/T001`, and dispatches Codex with explicit `write_scope` boundaries.
- **"Write this requirement up as a spec and a design first."** — Generates a requirement spec (numbered acceptance criteria) and a technical design from templates; once confirmed, task cards reference the spec, dispatch embeds it, and review checks each criterion.
- **"We had an outage, write the postmortem."** — Profile A carries opt-in operations rules and templates: a blameless postmortem (`templates/POSTMORTEM.md`), a runbook (`templates/RUNBOOK.md`) and a tech-debt register (`templates/TECH-DEBT.md`); projects that need none of them get no extra files.
- **"Have Claude review my current diff."** — Passes your `git diff` and structured severity rubric (`templates/REVIEW.md`) to Claude in read-only mode.
- **"Wrap up for today and write a handoff."** — Appends a structured session log without overwriting prior history or breaking Lead boundaries.
- **"Check this repository's governance health."** — Programmatically verifies line limits, symlinks, append-only logs, leftover worktrees, and OSS cleanliness.

---

## 10-Second Install

### Option 1: Tell Your AI Agent (Recommended)

```text
Install this skill for me: https://github.com/tokgolich/RepoKeel
```

### Option 2: Clone & Symlink Once

```bash
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel

# Claude Code
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel

# Codex
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel

# Antigravity / Gemini
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel
```

*(Zero external dependencies, Python 3.10+ standard library only. On Windows without `python3`, agents automatically use `py -3`.)*

---

## Architecture & Guardrails

- **Native 3-CLI Dispatch + Extensible `agents.json`**: Built-in support for **Codex CLI**, **Claude Code**, and **Gemini CLI**; extend with any custom local CLI via `~/.config/repokeel/agents.json`.
- **3 Orthogonal Tiers**: `Lite` (solo relay), `Standard` (regular engineering), and `Parallel` (multi-agent worktrees + `docs/AGENT-PROTOCOL.md` + `claim.py` + `dispatch.py`).
- **4 OSS Modes (`--oss-mode`)**: `exclude` (default for OSS — writes root-anchored rules to `.git/info/exclude`, keeping public `git status` and `README.md` 100% clean; process docs such as research, design drafts, PRDs and prototypes go to local-only `docs/internal/`, and only finalized public docs are committed under `docs/`), `tracked` (share rules publicly without touching `README.md`), `gitignore`, and `none`.
- **Weighted Industry Profiles**: Automatically matches `Profile A` (Engineering), `B` (FinTech/Quant), `C` (Content/Media), and `D` (AI/Automation) from code & dependency signals.
- **Git & File Safety**: `claim.py` never runs `git reset --hard`, syncs main index after isolated `GIT_INDEX_FILE` commits, enforces `--coord-ref`, and uses cross-worktree locks; `bootstrap.py` blocks symlink-escape writes; Windows auto-falls back to `@AGENTS.md`.

---

## Advanced: Direct CLI / CI Usage (Optional)

```bash
python3 scripts/detect.py /path/to/repo --guide
python3 scripts/bootstrap.py /path/to/repo --summary "One-line summary" --dry-run
python3 scripts/validate.py /path/to/repo --strict
python3 scripts/spec.py new /path/to/repo "User login"
python3 scripts/spec.py check /path/to/repo docs/internal/specs/20261215-login
python3 scripts/task.py new /path/to/repo "User login" --scope src/auth/
python3 scripts/release.py check /path/to/repo 2.3.0
python3 scripts/session.py resume /path/to/repo --agent codex
python3 scripts/claim.py claim /path/to/repo tasks/T001-core.md --agent codex --instance 1
python3 scripts/agent.py status /path/to/repo
python3 scripts/dispatch.py review /path/to/repo --to claude
```

### Regression Tests

Run all **101 scenarios** (tested on Ubuntu, macOS, and Windows via GitHub Actions, including docs-to-CLI consistency lint):

```bash
python3 tests/test_skill.py
```

## License

[MIT](./LICENSE)
