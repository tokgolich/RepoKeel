#!/usr/bin/env python3
"""Programmatic workspace governance validator (v2.0.1).

Checks:
1. AGENTS.md exists, <= 200 lines, has framework version header
2. Parallel tier requires docs/AGENT-PROTOCOL.md (<= 80 lines) and tasks/
3. CLAUDE.md and GEMINI.md are valid symlinks -> AGENTS.md OR valid '@AGENTS.md' fallback files
4. Required governance files/dirs exist (HANDOFF.md, docs/, handoff/, tmp/)
5. .gitignore does not accidentally ignore source files (using os.walk + --no-index)
6. tasks/*.md write_scope entries (block or inline list, LF or CRLF) do not overlap
7. OSS exclude mode verifies AGENTS.md and HANDOFF.md are ignored by git
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

SKIP_WALK_DIRS = {"node_modules", "target", ".git", ".worktrees", "dist", "build", "__pycache__", ".venv", "venv"}


def check_alias(root: Path, name: str) -> tuple[bool, str]:
    p = root / name
    if p.is_symlink():
        target = os.readlink(p)
        if target == "AGENTS.md":
            return True, f"symlink -> {target}"
        return False, f"symlink points to '{target}' instead of 'AGENTS.md'"
    if p.is_file():
        first = p.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
        if first and first[0].strip() == "@AGENTS.md":
            return True, "fallback @AGENTS.md"
        if first and first[0].strip() == "AGENTS.md":
            return False, "broken Windows symlink literal 'AGENTS.md' (must be '@AGENTS.md')"
        return False, "regular file does not point to AGENTS.md"
    return False, "missing"


def parse_write_scopes(task_file: Path) -> tuple[str, str, list[str]]:
    txt = task_file.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---", txt, re.S)
    if not m:
        return task_file.stem, "unknown", []
    fm = m.group(1)
    tid = re.search(r"^id:\s*(\S+)", fm, re.M)
    status = re.search(r"^status:\s*(\S+)", fm, re.M)
    scopes: list[str] = []
    in_scope = False
    for line in fm.splitlines():
        m_inline = re.match(r"^write_scope\s*:\s*\[(.*?)\]", line)
        if m_inline:
            for item in m_inline.group(1).split(","):
                s = item.strip().strip("'\"").rstrip("/")
                if s:
                    scopes.append(s)
            in_scope = False
            continue
        if re.match(r"^write_scope\s*:", line):
            in_scope = True
            continue
        if in_scope:
            m_item = re.match(r"^\s+-\s+(.+)", line)
            if m_item:
                s = re.sub(r"\s+#.*$", "", m_item.group(1)).strip().strip("'\"").rstrip("/")
                if s:
                    scopes.append(s)
            elif line.strip() and not line.startswith(" "):
                in_scope = False
    return (tid.group(1) if tid else task_file.stem), (status.group(1) if status else "todo"), scopes


def scopes_overlap(a: str, b: str) -> bool:
    if a == b:
        return True
    return a.startswith(b + "/") or b.startswith(a + "/")


def collect_sample_sources(root: Path, limit: int = 12) -> list[str]:
    found: list[str] = []
    for sdir in ("src", "packages", "crates", "app", "cli"):
        sp = root / sdir
        if not sp.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(sp):
            dirnames[:] = [d for d in dirnames if d not in SKIP_WALK_DIRS]
            for fn in filenames:
                if Path(fn).suffix in (".py", ".ts", ".tsx", ".js", ".rs", ".go"):
                    rel = str((Path(dirpath) / fn).relative_to(root))
                    found.append(rel)
                    if len(found) >= limit:
                        return found
    return found


def validate_workspace(root: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, object] = {}

    tier = None
    oss_mode = None

    # 1. AGENTS.md
    agents = root / "AGENTS.md"
    if not agents.is_file():
        errors.append("Missing AGENTS.md")
    else:
        lines = agents.read_text(encoding="utf-8", errors="ignore").splitlines()
        checks["agents_lines"] = len(lines)
        if len(lines) > 200:
            errors.append(f"AGENTS.md exceeds 200 lines ({len(lines)})")
        head = "\n".join(lines[:10])
        if "框架版本" not in head:
            warnings.append("AGENTS.md missing '框架版本：' header in first 10 lines")
        m_tier = re.search(r"治理等级[：:]\s*(Lite|Standard|Parallel)", head, re.I)
        if m_tier:
            tier = m_tier.group(1).lower()
            checks["tier"] = tier
        m_oss = re.search(r"OSS\s*模式[：:]\s*(none|exclude|gitignore)", head, re.I)
        if m_oss:
            oss_mode = m_oss.group(1).lower()
            checks["oss_mode"] = oss_mode

    # 2. docs/AGENT-PROTOCOL.md
    proto = root / "docs" / "AGENT-PROTOCOL.md"
    if proto.is_file():
        plines = proto.read_text(encoding="utf-8", errors="ignore").splitlines()
        checks["protocol_lines"] = len(plines)
        if len(plines) > 80:
            errors.append(f"docs/AGENT-PROTOCOL.md exceeds 80 lines ({len(plines)})")
    elif tier == "parallel":
        errors.append("Parallel tier requires docs/AGENT-PROTOCOL.md")

    if tier == "parallel" and not (root / "tasks").is_dir():
        errors.append("Parallel tier requires tasks/ directory")

    # 3. Entry aliases
    for alias in ("CLAUDE.md", "GEMINI.md"):
        ok, detail = check_alias(root, alias)
        checks[alias] = detail
        if not ok:
            errors.append(f"{alias}: {detail}")

    # 4. Core skeleton presence
    for req in ("HANDOFF.md", "docs", "handoff", "tmp"):
        if not (root / req).exists():
            errors.append(f"Missing required path: {req}")

    # 5. Git ignore source file safety & OSS exclude verification
    is_git = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=str(root), capture_output=True, text=True
    ).returncode == 0
    checks["is_git"] = is_git
    if is_git:
        sample_sources = collect_sample_sources(root)
        if sample_sources:
            r = subprocess.run(
                ["git", "check-ignore", "--no-index", *sample_sources],
                cwd=str(root), capture_output=True, text=True
            )
            ignored_src = [l.strip() for l in r.stdout.splitlines() if l.strip()]
            if ignored_src:
                errors.append(f"Git ignore rules accidentally match source files: {ignored_src}")
            checks["checked_source_files"] = len(sample_sources)

        if oss_mode in ("exclude", "gitignore"):
            for f in ("AGENTS.md", "HANDOFF.md"):
                r_ign = subprocess.run(
                    ["git", "check-ignore", "-q", "--no-index", f],
                    cwd=str(root), capture_output=True, text=True
                )
                if r_ign.returncode != 0:
                    errors.append(f"OSS mode '{oss_mode}' expects '{f}' to be git-ignored")

    # 6. Task card write_scope overlap check
    tasks_dir = root / "tasks"
    overlaps: list[str] = []
    if tasks_dir.is_dir():
        active_tasks = []
        for tf in sorted(tasks_dir.glob("T*.md")):
            tid, st, scopes = parse_write_scopes(tf)
            if st != "done":
                active_tasks.append((tid, scopes))
        for i in range(len(active_tasks)):
            for j in range(i + 1, len(active_tasks)):
                t1, s1 = active_tasks[i]
                t2, s2 = active_tasks[j]
                for a in s1:
                    for b in s2:
                        if scopes_overlap(a, b):
                            overlaps.append(f"{t1}({a}) <-> {t2}({b})")
    if overlaps:
        errors.append(f"Overlapping task write_scope: {overlaps}")
    checks["task_scope_overlaps"] = overlaps

    return {
        "ok": len(errors) == 0,
        "target_dir": str(root),
        "checks": checks,
        "warnings": warnings,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate workspace governance skeleton.")
    parser.add_argument("target_dir", nargs="?", default=".", help="Target project directory")
    args = parser.parse_args()

    res = validate_workspace(Path(args.target_dir).resolve())
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
