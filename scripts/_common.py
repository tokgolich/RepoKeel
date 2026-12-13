#!/usr/bin/env python3
"""Shared utilities for RepoKeel scripts (zero external dependencies, Python 3.10+)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

AGENT_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}$")
TASK_ID_RE = re.compile(r"^T\d{3,}$")


def ensure_utf8_stdio() -> None:
    """Ensure stdout/stderr use UTF-8 on Windows CP1252 pipes."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def validate_agent_name(name: str) -> str:
    if not name or not AGENT_NAME_RE.match(name):
        raise ValueError(f"Invalid agent name '{name}'; must match {AGENT_NAME_RE.pattern}")
    return name


def validate_task_id(tid: str) -> str:
    if not tid or not TASK_ID_RE.match(tid):
        raise ValueError(f"Invalid task ID '{tid}'; must match {TASK_ID_RE.pattern} (e.g. T001)")
    return tid


def assert_safe_write_path(root: Path, target: Path, allow_git_dir: Path | None = None) -> None:
    """Prevent writing outside root via symlinked files or parent directories."""
    root_res = root.resolve()
    git_res = allow_git_dir.resolve() if allow_git_dir else None

    if target.is_symlink():
        resolved = target.resolve()
        if not resolved.is_relative_to(root_res):
            raise RuntimeError(f"Refusing to write through out-of-repo symlink: {target} -> {resolved}")

    cur = target.parent
    while True:
        if cur.exists():
            cur_res = cur.resolve()
            in_root = cur_res.is_relative_to(root_res)
            in_git = bool(git_res and cur_res.is_relative_to(git_res))
            if not (in_root or in_git):
                raise RuntimeError(
                    f"Refusing to write outside workspace boundary: {target} (parent resolves to {cur_res})"
                )
            break
        if cur == cur.parent:
            break
        cur = cur.parent


def infer_coord_ref(repo: Path) -> str | None:
    r = subprocess.run(
        ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip().split("/", 1)[-1]
    for cand in ("main", "master"):
        chk = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{cand}"],
            cwd=str(repo), capture_output=True,
        )
        if chk.returncode == 0:
            return cand
    return None
