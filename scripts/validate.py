#!/usr/bin/env python3
"""Programmatic workspace governance validator for RepoKeel (v2.2.0).

12 checks:
1.  AGENTS.md exists, <= 200 lines, has framework version header
2.  Parallel tier requires docs/AGENT-PROTOCOL.md (<= 80 lines) and tasks/
3.  CLAUDE.md and GEMINI.md are valid symlinks -> AGENTS.md OR valid '@AGENTS.md' fallback files
4.  Required governance files/dirs exist (HANDOFF.md, docs/, handoff/, tmp/)
5.  .gitignore does not accidentally ignore source files (os.walk + --no-index)
6.  tasks/*.md write_scope entries (block or inline list, LF/CRLF) do not overlap
7.  OSS exclude/gitignore mode verifies AGENTS.md, HANDOFF.md and docs/internal/ are git-ignored
8.  OSS tracked mode verifies AGENTS.md is NOT git-ignored
9.  Append-only log check: handoff/ has no deleted lines (git diff --numstat -M)
10. HANDOFF.md recent index entries <= 10 (warning by default; error under --strict)
11. No leftover merged worktrees under .worktrees/ (warning by default; error under --strict)
12. Spec gate: task cards with `spec:` point to an in-repo folder holding spec.md + design.md;
    unfilled '[待填写' markers or over-long files are an error once the task leaves 'todo' (warning while todo);
    so is a failed spec/design consistency check (spec.py check), except for 'done' tasks, which are not re-checked
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from _common import (  # noqa: E402
    SPEC_DRAFT_OK_STATUSES,
    CardFieldError,
    check_acceptance_boxes,
    check_spec_consistency,
    clean_scalar,
    ensure_utf8_stdio,
    git_tracked_under,
    format_issues,
    infer_coord_ref,
    load_spec_bundle,
    main_worktree_root,
    parse_agents_header,
    parse_card_field,
    split_card,
)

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
    try:
        parts = split_card(task_file.read_text(encoding="utf-8", errors="ignore"), task_file.name)
    except CardFieldError:
        return task_file.stem, "invalid", []  # reported as an error by the spec gate (check 12)
    if parts is None:
        return task_file.stem, "unknown", []
    fm = parts[0]
    tid = re.search(r"^id[ \t]*:[ \t]*(.*)$", fm, re.M)
    status = re.search(r"^status[ \t]*:[ \t]*(.*)$", fm, re.M)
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
                s = clean_scalar(m_item.group(1)).rstrip("/")
                if s:
                    scopes.append(s)
            elif line.strip() and not line.startswith(" "):
                in_scope = False
    tid_v = clean_scalar(tid.group(1)) if tid else ""
    st_v = clean_scalar(status.group(1)) if status else ""
    return (tid_v or task_file.stem), (st_v or "todo"), scopes


def scopes_overlap(a: str, b: str) -> bool:
    na = a.replace("\\", "/").lstrip("./").rstrip("/")
    nb = b.replace("\\", "/").lstrip("./").rstrip("/")
    if na == nb:
        return True
    return na.startswith(nb + "/") or nb.startswith(na + "/")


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


def count_handoff_index_entries(handoff_path: Path) -> int:
    if not handoff_path.is_file():
        return 0
    lines = handoff_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    in_section = False
    count = 0
    for line in lines:
        if re.match(r"^##\s+.*最近交接记录索引", line):
            in_section = True
            continue
        if in_section:
            if line.startswith("## "):
                break
            if re.match(r"^\s*[-*]\s+\S", line):
                count += 1
    return count


def check_append_only_logs(root: Path, since_ref: str = "") -> list[str]:
    has_head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=str(root), capture_output=True).returncode == 0
    if not has_head:
        return []
    violations: list[str] = []
    cmds = [["git", "diff", "--numstat", "-M", "HEAD", "--", "handoff/"]]
    if since_ref:
        cmds.append(["git", "diff", "--numstat", "-M", f"{since_ref}...HEAD", "--", "handoff/"])
    for cmd in cmds:
        r = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True)
        if r.returncode != 0:
            continue
        for line in r.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[1].isdigit() and int(parts[1]) > 0:
                violations.append(f"{parts[2]} (-{parts[1]} lines)")
    return list(dict.fromkeys(violations))


def check_merged_worktrees(root: Path, done_task_ids: set[str]) -> list[str]:
    r = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return []
    coord = infer_coord_ref(root)
    if not coord:
        return []
    r_csha = subprocess.run(["git", "rev-parse", coord], cwd=str(root), capture_output=True, text=True)
    coord_sha = r_csha.stdout.strip() if r_csha.returncode == 0 else ""

    leftovers: list[str] = []
    cur_wt = None
    cur_branch = None
    for line in r.stdout.splitlines() + [""]:
        if line.startswith("worktree "):
            cur_wt = line[len("worktree "):].strip()
            cur_branch = None
        elif line.startswith("branch refs/heads/"):
            cur_branch = line[len("branch refs/heads/"):].strip()
        elif line == "":
            if cur_wt and cur_branch and "/.worktrees/" in cur_wt.replace("\\", "/"):
                if cur_branch != coord:
                    wt_tid = Path(cur_wt).name
                    r_bsha = subprocess.run(["git", "rev-parse", cur_branch], cwd=str(root), capture_output=True, text=True)
                    branch_sha = r_bsha.stdout.strip() if r_bsha.returncode == 0 else ""
                    anc = subprocess.run(
                        ["git", "merge-base", "--is-ancestor", cur_branch, coord],
                        cwd=str(root), capture_output=True
                    )
                    # Only flag as leftover if task is marked done OR branch is strictly behind coord (merged into a newer main)
                    if anc.returncode == 0 and (wt_tid in done_task_ids or (branch_sha and coord_sha and branch_sha != coord_sha)):
                        leftovers.append(f"{cur_wt} ({cur_branch})")
            cur_wt = None
            cur_branch = None
    return leftovers


def governance_root(target: Path) -> Path:
    """Use the main checkout only when a linked worktree lacks local governance."""
    if (target / "AGENTS.md").exists():
        return target
    r = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
        cwd=target, capture_output=True,
    )
    dirs = r.stdout.splitlines()
    if r.returncode != 0 or len(dirs) != 2 or dirs[0] == dirs[1]:
        return target
    main_root = main_worktree_root(target)
    if main_root is not None and (main_root / "AGENTS.md").is_file():
        return main_root
    return target


def validate_workspace(root: Path, strict: bool = False, since_ref: str = "") -> dict:
    target_dir = root
    root = governance_root(target_dir)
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
        agents_txt = agents.read_text(encoding="utf-8", errors="ignore")
        lines = agents_txt.splitlines()
        checks["agents_lines"] = len(lines)
        if len(lines) > 200:
            errors.append(f"AGENTS.md exceeds 200 lines ({len(lines)})")
        hdr = parse_agents_header(agents_txt)
        if hdr["conflict"]:
            errors.append(
                f"AGENTS.md header is ambiguous: {hdr['conflict']}; keep exactly one header line with each field once "
                "(OSS checks cannot run)"
            )
        if hdr["line_index"] is None:
            warnings.append("AGENTS.md missing '框架版本：' header in first 10 lines")
        if hdr["tier"]:
            tier = hdr["tier"]
            checks["tier"] = tier
        if hdr["oss_mode"]:
            oss_mode = hdr["oss_mode"]
            checks["oss_mode"] = oss_mode
        elif hdr["line_index"] is not None:
            warnings.append("AGENTS.md header has no 'OSS 模式：' field; OSS checks skipped (run bootstrap.py --upgrade)")

    # 2. docs/AGENT-PROTOCOL.md & Parallel requirements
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

    # 5, 7, 8, 9, 11. Git checks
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
            # Local-only process docs (research, design drafts, PRD, prototypes) must never leak into the public repo
            internal_dir = root / "docs" / "internal"
            # H1: ignore rules never apply to index entries, so check tracked/staged files explicitly
            tracked_internal, idx_err = git_tracked_under(root, "docs/internal")
            checks["docs_internal_tracked"] = tracked_internal
            if idx_err:
                errors.append(
                    f"OSS mode '{oss_mode}': cannot read the Git index to verify 'docs/internal/' ({idx_err})"
                )
            if tracked_internal:
                errors.append(
                    f"OSS mode '{oss_mode}': files under 'docs/internal/' are tracked by Git and will leak: "
                    f"{tracked_internal[:10]} (confirm with the user, then 'git rm --cached' or move them out)"
                )
            # M2: check every real file (handles '*' + '!' negation rules), plus a probe for future files
            probe_paths = ["docs/internal/.repokeel-probe.md"]
            if internal_dir.is_dir():
                for dp, dns, fns in os.walk(internal_dir):
                    for fn in fns:
                        probe_paths.append(Path(dp, fn).relative_to(root).as_posix())
            r_int = subprocess.run(
                ["git", "check-ignore", "--no-index", "--stdin", "-z"],
                input="\0".join(probe_paths) + "\0",
                cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace"
            )
            ignored = {x for x in r_int.stdout.split("\0") if x}
            not_ignored = [x for x in probe_paths if x not in ignored]
            checks["docs_internal_ignored"] = not not_ignored and not tracked_internal and not idx_err
            real_leaks = [x for x in not_ignored if x != probe_paths[0]]
            if real_leaks:
                errors.append(
                    f"OSS mode '{oss_mode}' expects 'docs/internal/' to be git-ignored, but these files are not: "
                    f"{real_leaks[:10]} (run bootstrap.py --upgrade and remove negation rules)"
                )
            elif probe_paths[0] in not_ignored:
                if internal_dir.is_dir():
                    errors.append(
                        f"OSS mode '{oss_mode}' expects 'docs/internal/' to be git-ignored "
                        "(run bootstrap.py --upgrade to add the rule)"
                    )
                else:
                    warnings.append(
                        "OSS mode: 'docs/internal/' is not git-ignored yet; "
                        "run bootstrap.py --upgrade before writing internal process docs"
                    )
        elif oss_mode == "tracked":
            r_ign = subprocess.run(
                ["git", "check-ignore", "-q", "--no-index", "AGENTS.md"],
                cwd=str(root), capture_output=True, text=True
            )
            if r_ign.returncode == 0:
                errors.append("OSS mode 'tracked' expects 'AGENTS.md' NOT to be git-ignored")

        log_deletions = check_append_only_logs(root, since_ref=since_ref)
        checks["log_deletions"] = log_deletions
        if log_deletions:
            errors.append(f"Append-only handoff/ log has deleted lines: {log_deletions}")

        done_ids: set[str] = set()
        if (root / "tasks").is_dir():
            for tf in (root / "tasks").glob("T*.md"):
                tid, st, _ = parse_write_scopes(tf)
                if st == "done":
                    done_ids.add(tid)
        leftover_wt = check_merged_worktrees(root, done_ids)
        checks["merged_worktrees"] = leftover_wt
        if leftover_wt:
            msg = f"Merged worktrees not cleaned up: {leftover_wt}"
            (errors if strict else warnings).append(msg)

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

    # 12. Spec gate & done-card acceptance check: requirement spec -> design -> task cards
    spec_issues: list[str] = []
    done_acceptance_issues: list[str] = []
    if tasks_dir.is_dir():
        for tf in sorted(tasks_dir.glob("T*.md")):
            tid = tf.stem
            try:
                # Same parser as dispatch.py, so the gate and dispatching can never disagree on a card
                spec_ref = parse_card_field(tf, "spec")
                st = parse_card_field(tf, "status") or "todo"
                tid = parse_card_field(tf, "id") or tid
            except CardFieldError as exc:
                errors.append(f"Task card {tf.name}: {exc}")
                spec_issues.append(tid)
                continue
            if st == "done":
                parts = split_card(tf.read_text(encoding="utf-8", errors="ignore"), tf.name)
                if parts is not None:
                    acc = check_acceptance_boxes(parts[1])
                    if not acc["ok"]:
                        errors.append(f"Task {tid} (done): {acc['reason']}")
                        done_acceptance_issues.append(tid)
            if not spec_ref:
                continue
            b = load_spec_bundle(root, spec_ref)
            if b["error"]:
                errors.append(f"Task {tid}: {b['error']}")
                spec_issues.append(tid)
                continue
            if b["missing"]:
                errors.append(f"Task {tid}: spec folder {spec_ref} is missing {b['missing']}")
                spec_issues.append(tid)
            draft_ok = st in SPEC_DRAFT_OK_STATUSES
            if b["unfilled"]:
                msg = f"Task {tid} ({st}): {b['unfilled']} under {spec_ref} still contain '[待填写' markers"
                (warnings if draft_ok else errors).append(msg)
                spec_issues.append(tid)
            if b["too_long"]:
                msg = f"Task {tid} ({st}): {b['too_long']} under {spec_ref} are too long to embed; split the requirement"
                (warnings if draft_ok else errors).append(msg)
                spec_issues.append(tid)
            # Design/spec consistency (AC coverage, status order, spec fingerprint); finished tasks are not re-checked
            if st != "done":
                consistency = check_spec_consistency(b["files"])
                if consistency:
                    msg = f"Task {tid} ({st}): spec/design under {spec_ref} inconsistent: {format_issues(consistency)}"
                    (warnings if draft_ok else errors).append(msg)
                    spec_issues.append(tid)
    checks["spec_gate_issues"] = sorted(set(spec_issues))
    checks["done_acceptance_issues"] = sorted(set(done_acceptance_issues))

    # 10. HANDOFF.md index limit (<= 10)
    idx_count = count_handoff_index_entries(root / "HANDOFF.md")
    checks["handoff_index_count"] = idx_count
    if idx_count > 10:
        msg = f"HANDOFF.md recent log index has {idx_count} entries (limit <= 10; archive older logs)"
        (errors if strict else warnings).append(msg)

    result = {
        "ok": len(errors) == 0,
        "strict": strict,
        "target_dir": str(target_dir),
        "checks": checks,
        "warnings": warnings,
        "errors": errors,
    }
    if root != target_dir:
        result["governance_root"] = str(root)
        result["note"] = "治理文件只在主工作区，已对主工作区校验"
    return result


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Validate RepoKeel workspace governance skeleton.")
    parser.add_argument("target_dir", nargs="?", default=".", help="Target project directory")
    parser.add_argument("--strict", action="store_true", help="Promote governance warnings to errors (for CI)")
    parser.add_argument("--since", default="", help="Optional git ref to check append-only log history against")
    args = parser.parse_args()

    res = validate_workspace(Path(args.target_dir).resolve(), strict=args.strict, since_ref=args.since)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
