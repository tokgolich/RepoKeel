# RepoKeel

> **Seamless handoffs across AI coding agents. Dispatch Codex in an isolated git worktree, review with Claude in a disposable read-only copy, and keep open-source repos 100% spotless.**
>
> *One repo. One keel. Every agent.*

[![CI](https://github.com/tokgolich/RepoKeel/actions/workflows/test.yml/badge.svg)](https://github.com/tokgolich/RepoKeel/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/tokgolich/RepoKeel)](https://github.com/tokgolich/RepoKeel/releases/latest)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)](./scripts/detect.py)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-2ea043)](./scripts/detect.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)

[简体中文](./README.zh-CN.md) · [Docs Site](https://tokgolich.github.io/RepoKeel/) · [Skill Spec](./SKILL.md) · [Changelog](./CHANGELOG.md) · [Migrations](./MIGRATIONS.md)

---

**RepoKeel** is a lightweight, zero-dependency **Agent Skill** (Python 3.10+ standard library only, MIT) for **Claude Code**, **Codex CLI**, **Gemini CLI**, and **Antigravity**. It solves three daily multi-agent problems at the repository layer: **(1) context loss when switching coding agents**, **(2) file conflicts during parallel edits**, and **(3) dirty `git status` when adding local AI notes to public open-source repos**.

![RepoKeel CLI demo: bootstrap OSS governance, keep git status clean, resume context, and validate strictly](./assets/demo.gif)

---

## 10-Second Install

### Option 1: Agent Skills CLI (Recommended — works across agents)

```bash
npx skills add tokgolich/RepoKeel
```

### Option 2: Claude Code Plugin Marketplace (One-step)

```text
/plugin install repokeel --marketplace tokgolich/RepoKeel
```

### Option 3: Tell Your AI Agent Directly

```text
Install this skill for me: https://github.com/tokgolich/RepoKeel
```

### Option 4: Clone & Symlink Once (Share one copy across CLIs)

```bash
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel

# Claude Code
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel

# Codex
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel

# Antigravity / Gemini
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel
```

*(Zero external dependencies — Python 3.10+ standard library only. Tested on Ubuntu, macOS, and Windows; on Windows without `python3`, agents automatically use `py -3`.)*

---

## How It Works

```mermaid
flowchart LR
    U["You (Natural Language)"] --> L["Lead Agent (Claude / Codex / Gemini / Antigravity)"]
    L --> S["RepoKeel Zero-Dep Python Scripts"]
    S --> G["Single-Source AGENTS.md<br/>(CLAUDE.md / GEMINI.md symlinks)"]
    S --> W["Isolated Write<br/>.worktrees/T001 + Atomic Claim"]
    S --> R["Strictly Read-Only Review<br/>Disposable Copy Outside Repo (+ --only)"]
    S --> O["Zero-Pollution OSS Mode<br/>.git/info/exclude + docs/internal/"]
```

---

## How You Use It (Just Talk — Zero Manual Commands)

Open any repository in Claude Code, Codex, Antigravity, or Gemini CLI and speak naturally. **Your agent runs all underlying detection, isolation, claiming, and validation scripts automatically behind the scenes**:

- **"Set up AI collaboration rules for this repo."** — Auto-detects stack & OSS status, wires `AGENTS.md` / `CLAUDE.md` / `GEMINI.md` from one source of truth, zero questionnaires.
- **"Pick up where Claude left off yesterday."** — Read-only briefing of current stage, locked decisions, dirty files, and active tasks in seconds.
- **"Hand T001 to Codex."** — Atomically claims the card, spins up an isolated `.worktrees/T001`, and dispatches Codex with explicit `write_scope` boundaries.
- **"Write this requirement up as a spec and a design first."** — Generates a requirement spec (numbered acceptance criteria) and a technical design from templates; once confirmed, task cards reference the spec, dispatch embeds it, and review checks each criterion.
- **"We had an outage, write the postmortem."** — Profile A carries opt-in operations rules and templates: a blameless postmortem (`templates/POSTMORTEM.md`), a runbook (`templates/RUNBOOK.md`), and a tech-debt register (`templates/TECH-DEBT.md`); projects that need none of them get no extra files.
- **"Have Claude review my current diff."** — Passes your `git diff` and structured severity rubric (`templates/REVIEW.md`) to Claude inside a disposable read-only copy outside your repository.
- **"Ask Claude to inspect just these files in `tmp/`."** — Uses repeatable `dispatch.py ask --only <relative-path>` to send a safe subset copy without copying a multi-GB repository or leaking secrets.
- **"Wrap up for today and write a handoff."** — Appends a structured per-agent session log without overwriting prior history or breaking Lead boundaries.
- **"Check this repository's governance health."** — Programmatically verifies line limits, symlinks, append-only logs, leftover worktrees, and OSS cleanliness.

---

## Why RepoKeel? (Comparison)

| Dimension | Hand-written `AGENTS.md` | IDE-only Rules | Heavy Multi-Agent Frameworks | **RepoKeel** |
|---|---|---|---|---|
| Cross-CLI handoff (`Claude ↔ Codex ↔ Gemini`) | Manual copy-paste | Locked to one IDE | Complex server/DB setup | **One-line `resume` / `handoff` + single-source symlinks** |
| Parallel editing conflict prevention | None | None | Custom daemon/queue | **Atomic `GIT_INDEX_FILE` claims + `.worktrees/` + `write_scope` checks** |
| Strictly read-only cross-agent review | Prompt-only ("please don't edit") | N/A | Varies | **Disposable copy outside repo + post-run hash check + `readonly_tainted` latch** |
| Public open-source repo cleanliness | Pollutes `git status` or `.gitignore` | Pollutes repo | Often adds config dirs | **Root-anchored `.git/info/exclude` + local `docs/internal/` (`git status` stays clean)** |
| Runtime & dependencies | None | IDE runtime | Node/Python/Docker/API keys | **Python 3.10+ stdlib only, zero external deps, uses your existing local CLIs** |

> **When NOT to use RepoKeel:** RepoKeel intentionally stays a **lightweight, single-repository contract, isolation, and gate layer**. If you need a long-running background task queue, multi-repo fleet scheduler, or automated billing/quota manager, pair RepoKeel with an outer orchestration system rather than expecting RepoKeel to become a daemon.

---

## Architecture & Hard Safety Guardrails

- **Native 3-CLI Dispatch + Extensible `agents.json`**: Built-in support for **Codex CLI**, **Claude Code**, and **Gemini CLI** (plus a verified **Antigravity CLI (`agy`)** template in [`references/agents.md`](./references/agents.md)); extend with any custom local CLI via `~/.config/repokeel/agents.json`.
- **Per-Project Consent & Tamper-Evident Read-Only Isolation**: No CLI is probed or invoked on a repository without explicit per-project consent (`agent.py consent`). Read-only `ask` and `review` always run in a disposable copy outside your repo, skip escaping symlinks (`skipped_links`), and permanently mark any template that mutates a file once as `readonly_tainted`.
- **Token-Safe & Scoped Consultations (`ask --only`)**: Built-in `claude` read-only template preserves `ToolSearch` so Claude Code keeps deferred MCP loading instead of dumping every MCP schema into context (with automatic `warnings` in `agent.py save` / `probe` if omitted). For oversized repos (>512 MB) or git-ignored artifacts, `dispatch.py ask --only` copies only the explicitly allowed subset into a plain non-Git directory while rejecting `.git`, symlinks, ignored directories, and common credential/key files (`.env*`, `*.pem`, `*.key`, `id_*`).
- **3 Orthogonal Governance Tiers**: `Lite` (solo relay), `Standard` (regular engineering), and `Parallel` (multi-agent worktrees + `docs/AGENT-PROTOCOL.md` + `claim.py` + `dispatch.py`).
- **4 OSS Modes (`--oss-mode`)**: `exclude` (default for OSS — writes root-anchored rules to `.git/info/exclude` and routes draft specs/research to local `docs/internal/` without touching public `README.md` or `.gitignore`), `tracked`, `gitignore`, and `none`.
- **Weighted Industry Profiles**: Automatically matches `Profile A` (Engineering), `B` (FinTech/Quant), `C` (Content/Media), and `D` (AI/Automation) from code & dependency signals.
- **Git & Cross-Platform Safety**: `claim.py` never runs `git reset --hard`, syncs main index after isolated `GIT_INDEX_FILE` commits, enforces `--coord-ref`, and uses cross-worktree locks; `bootstrap.py` blocks symlink-escape writes; Windows without symlink privilege auto-falls back to `@AGENTS.md`.

---

## Frequently Asked Questions (FAQ)

### How do I share context and hand off tasks between Claude Code and Codex CLI?
Run `session.py handoff` (or simply tell your agent "write a handoff for today") to append a dated entry under `handoff/` and refresh `HANDOFF.md`. When you open the same repository in Codex, Claude Code, Gemini CLI, or Antigravity tomorrow, say "pick up where we left off" — `session.py resume` briefs the new agent read-only on locked decisions, dirty files, and active task cards in seconds.

### How do I run multiple AI coding agents in parallel with git worktrees without conflicts?
Switch to the `Parallel` tier and create scoped task cards (`task.py new ... --scope src/auth/`). Dispatching with `dispatch.py work "<repo>" tasks/T001.md --to codex --worktree` atomically claims the card via an isolated `GIT_INDEX_FILE`, creates `.worktrees/T001/`, and checks post-run diffs against `write_scope`.

### How do I use `AGENTS.md` and `HANDOFF.md` in an open-source repo without polluting `git status`?
RepoKeel auto-detects open-source repositories (via `LICENSE` or public remotes) and defaults to `--oss-mode exclude`. All collaboration files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `HANDOFF.md`, `handoff/`, `tasks/`, `docs/internal/`) are written to `.git/info/exclude` with root anchors, leaving `git status`, `.gitignore`, and `README.md` completely untouched.

### How do I run a strictly read-only code review or consult on a huge repo without burning tokens?
Use `dispatch.py review "<repo>"` for diff reviews or `dispatch.py ask "<repo>" --to claude --only <path>` for targeted files (including explicitly listed files in git-ignored `tmp/`). Both run inside a disposable copy outside your repo, enforce verified read-only templates (preserving `ToolSearch` so Claude Code doesn't eagerly dump all MCP tool schemas), and reject any template that ever mutates a file.

### Does RepoKeel require Node.js, Docker, or extra API keys?
No. All 10 scripts in `scripts/` use **Python 3.10+ standard library only** with zero third-party packages, and invoke the local AI CLIs you already installed and authenticated. (`npx skills add` is only an optional one-line installer.)

---

## Advanced: Direct CLI / CI Usage (Optional)

Regular users never need to run these manually. All 10 zero-dependency scripts can also be called directly in CI or custom workflows:

```bash
python3 scripts/detect.py /path/to/repo --guide
python3 scripts/bootstrap.py /path/to/repo --summary "One-line summary" --dry-run
python3 scripts/validate.py /path/to/repo --strict
python3 scripts/spec.py new /path/to/repo "User login"
python3 scripts/spec.py check /path/to/repo docs/internal/specs/20261215-login
python3 scripts/task.py new /path/to/repo "User login" --scope src/auth/
python3 scripts/release.py check /path/to/repo 2.12.1
python3 scripts/session.py resume /path/to/repo --agent codex
python3 scripts/claim.py claim /path/to/repo tasks/T001-core.md --agent codex --instance 1
python3 scripts/agent.py status /path/to/repo
python3 scripts/dispatch.py review /path/to/repo --to claude
python3 scripts/dispatch.py ask /path/to/repo --to claude --only README.md --prompt "Summarize this file"
```

### Regression Tests

Run all **109 scenarios** offline (tested on Ubuntu, macOS, and Windows via GitHub Actions, including docs-to-CLI consistency lint):

```bash
python3 tests/test_skill.py
```

---

## Contributing, Security & License

- Contributions welcome — see [CONTRIBUTING.md](./CONTRIBUTING.md)
- Security model & private vulnerability reporting — see [SECURITY.md](./SECURITY.md)
- Licensed under the [MIT License](./LICENSE)
