# RepoKeel

> **One repo. One keel. Every agent.**  
> Zero-config repository governance & multi-agent collaboration keel for **Claude Code, Codex, Gemini CLI, Antigravity, and Cursor**.

[中文文档](./README.zh-CN.md) · [Skill Spec](./SKILL.md) · [Migrations](./MIGRATIONS.md) · [Changelog](./CHANGELOG.md)

---

## Why RepoKeel?

When multiple AI coding agents (or even a single agent across sessions) work on the same repository, things drift fast:
- `CLAUDE.md`, `GEMINI.md`, and `AGENTS.md` diverge into conflicting copies.
- Heavyweight multi-agent rules deadlock solo projects (e.g., requiring a second agent to review).
- Putting internal collaboration files into an open-source repo pollutes public Git history—or worse, ignoring them without guardrails leads to accidental data loss during folder renames/clones.
- Relying on LLMs to hand-copy templates or simulate Git transactions causes race conditions and dirty indexes.

**RepoKeel** solves this by separating **LLM decision-making** from **deterministic Python execution** (zero external dependencies, standard library only).

---

## Key Features

- **Single Source of Truth (`AGENTS.md` ≤ 200 lines)**: Auto-wires `CLAUDE.md` and `GEMINI.md` via symlinks, with automatic `@AGENTS.md` fallback on Windows / `core.symlinks=false` environments.
- **3 Orthogonal Governance Tiers**:
  | Capability | `Lite` (Solo) | `Standard` (Team/Relay) | `Parallel` (Multi-Agent) |
  |---|:---:|:---:|:---:|
  | `AGENTS.md` + entry aliases | ✓ | ✓ | ✓ |
  | `HANDOFF.md` + append-only `handoff/` logs | ✓ | ✓ | ✓ |
  | `docs/` archive + A/B/C Doc-First Gate | ✓ | ✓ | ✓ |
  | `tasks/` cards & `write_scope` boundaries | — | On demand | ✓ |
  | `docs/AGENT-PROTOCOL.md` (≤ 80 lines) | — | On demand | ✓ |
  | Atomic `claim.py` + `.worktrees/` isolation | — | On demand | ✓ |
- **Zero-Pollution OSS Mode**: Automatically detects open-source repos (`LICENSE`, etc.) and writes root-anchored local ignores to `.git/info/exclude`—leaving public `README.md`, `.gitignore`, and `git status` 100% clean, backed by a migration anti-loss guardrail.
- **Weighted Industry Profiles**: Automatically matches `Profile A` (Engineering), `B` (FinTech/Quant), `C` (Content/Media), and `D` (AI/Automation) from code & dependency signals rather than naive keywords.
- **4 Deterministic Python Scripts (Zero Dependencies)**:
  - `scripts/detect.py` — Strictly read-only workspace, Git/Monorepo, OSS & Profile detector.
  - `scripts/bootstrap.py` — Idempotent initializer & version-aware upgrader with symlink-escape protection and `--dry-run`.
  - `scripts/claim.py` — Concurrency-safe task claiming (`<agent>#<instance>`, cross-worktree lock in `git-common-dir`, isolated `GIT_INDEX_FILE` + main index sync, state machine checks, never runs `git reset --hard`).
  - `scripts/validate.py` — Programmatic validator for line limits, alias health, `.gitignore` source safety, OSS exclude rules, and `write_scope` overlaps.

---

## Quick Start

### 1. Install as an Agent Skill

Clone RepoKeel once and symlink it into your agent's global skills directory:

```bash
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel

# Claude Code
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel

# Codex
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel

# Antigravity / Gemini
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel
```

### 2. Just Talk to Your Agent (No Manual Commands Needed)

Open any project in Claude Code, Codex, or Antigravity and say one sentence—**your agent automatically runs the underlying Python scripts behind the scenes**:

- **Initialize a new or existing repo**:
  > `/repokeel Initialize repository governance for this project.`
- **Upgrade an older governance setup**:
  > `/repokeel Upgrade the collaboration rules in this repo.`
- **Read-only health check**:
  > `/repokeel Inspect this repository's governance setup (read-only).`
- **Add a new domain profile mid-project**:
  > `/repokeel We are adding a FinTech/quant module—activate Profile B.`

---

## Advanced: Direct CLI / CI Usage (Optional)

Regular users never need to run these manually—the agent calls them automatically. If you want to integrate RepoKeel into CI pipelines or custom scripts:

```bash
python3 scripts/detect.py /path/to/your-project
python3 scripts/bootstrap.py /path/to/your-project --summary "Your project summary" --dry-run
python3 scripts/validate.py /path/to/your-project
python3 scripts/claim.py claim /path/to/your-project tasks/T001-core.md --agent codex --instance 1
```

---

## Testing

Run the 15-scenario regression test suite (Python 3.10+, zero external dependencies):

```bash
python3 tests/test_skill.py
```

---

## Repository Structure

```text
RepoKeel/
├── SKILL.md                  # Lightweight intent router (80 lines)
├── MIGRATIONS.md             # Version upgrade checklist
├── references/               # On-demand specs (core, collaboration, compatibility, profiles A-D)
├── templates/                # Real templates rendered by bootstrap.py
├── scripts/                  # detect.py, bootstrap.py, claim.py, validate.py
└── tests/                    # 15-scenario regression test suite
```

## License

[MIT](./LICENSE)
