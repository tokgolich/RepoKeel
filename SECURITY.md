# Security Policy

## Security Model & Hard Boundaries

RepoKeel runs local AI coding CLIs against repositories and enforces the following design-level guardrails:

- **Per-project user consent**: No external AI CLI is probed or invoked against a repository until the user explicitly authorizes that agent for the project (`agent.py consent`).
- **Disposable read-only copies**: `dispatch.py ask` and `dispatch.py review` always execute inside a disposable copy created outside the user's repository (never in-place), hash the copy before and after execution, and permanently taint (`readonly_tainted`) any read-only template that mutates a file once.
- **Symlink & path escape protection**: Full-repo read-only copies skip absolute, relative, and chained symlinks resolving outside the copy/repository; `ask --only` rejects symlinks, path traversal (`..`), `.git`, ignored directories, and common credential/key filenames (`.env*`, `*.pem`, `*.key`, `id_*`).
- **No destructive Git operations**: `claim.py` never runs `git reset --hard`, uses an isolated `GIT_INDEX_FILE` for atomic card claims, and guards cross-worktree mutations with a lock.
- **Zero network / zero telemetry**: RepoKeel scripts use the Python standard library only and make no network calls of their own (network access happens only when the user invokes a local AI CLI whose template allows it).

## Reporting a Vulnerability

If you discover a security issue — such as a symlink escape, consent bypass, read-only isolation bypass, command injection, or accidental credential exposure — **please do not open a public issue**.

Instead, report it privately via **GitHub Security Advisories**:

- https://github.com/tokgolich/RepoKeel/security/advisories/new

Please include:
- A minimal reproduction script or steps (offline if possible)
- Affected script/version, OS, and Python version
- Expected vs. actual behavior

We aim to acknowledge reports promptly and release a fix as soon as verified.
