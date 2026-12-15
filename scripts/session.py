#!/usr/bin/env python3
"""Session resume (repo read-only) & append-only handoff helper for RepoKeel (v2.2.1).

- `resume`: Strictly read-only on the target repository (only updates the agent-discovery
  snapshot in the user config directory). Summarizes HANDOFF.md, recent logs, claimed tasks,
  git status, active worktrees, and local agent changes so any AI agent can pick up seamlessly.
- `handoff`: Appends a structured session entry to handoff/YYYY-MM-DD-<agent>.md
  with symlink-escape and agent-name validation.
  NEVER modifies HANDOFF.md unless `--as-lead` is explicitly passed (the Lead, or in Lite/Standard
  an agent acting for the user-Lead per collaboration.md §1; never a Parallel-tier Worker).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import agent  # noqa: E402
from _common import assert_safe_write_path, ensure_utf8_stdio, validate_agent_name  # noqa: E402


def run_git(cwd: Path, *args: str, strip_output: bool = True) -> tuple[int, str]:
    try:
        r = subprocess.run(
            ["git", *args],
            cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
        )
        out = r.stdout.strip() if strip_output else r.stdout.rstrip("\r\n")
        return r.returncode, out
    except Exception:
        return 1, ""


def owner_matches(owner: str, agent: str) -> bool:
    if not owner or not agent:
        return False
    return owner == agent or owner.startswith(agent + "#")


def parse_handoff_summary(handoff_path: Path) -> dict:
    if not handoff_path.is_file():
        return {"exists": False}
    txt = handoff_path.read_text(encoding="utf-8", errors="ignore")
    stage = re.search(r"当前阶段\**[：:]\**\s*(.+)", txt)
    lead = re.search(r"当前\s*Lead\**[：:]\**\s*(.+)", txt)
    tier = re.search(r"治理等级\**[：:]\**\s*(.+)", txt)

    decisions: list[str] = []
    in_dec = False
    for line in txt.splitlines():
        if re.match(r"^##\s+1\.\s+已敲定", line):
            in_dec = True
            continue
        if in_dec:
            if line.startswith("## "):
                break
            if re.match(r"^\d+\.\s+", line):
                decisions.append(line.strip())

    return {
        "exists": True,
        "stage": stage.group(1).strip() if stage else "",
        "lead": lead.group(1).strip() if lead else "",
        "tier": tier.group(1).strip() if tier else "",
        "decisions": decisions[:6],
    }


def parse_tasks(root: Path, agent: str = "") -> list[dict]:
    tasks_dir = root / "tasks"
    if not tasks_dir.is_dir():
        return []
    result: list[dict] = []
    for tf in sorted(tasks_dir.glob("T*.md")):
        txt = tf.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")
        m = re.match(r"^---\n(.*?)\n---", txt, re.S)
        if not m:
            continue
        fm = m.group(1)
        meta: dict[str, str] = {}
        for line in fm.splitlines():
            if ":" in line and not line.startswith(" ") and not line.startswith("-"):
                k, v = line.split(":", 1)
                meta[k.strip()] = re.sub(r"\s+#.*$", "", v).strip().strip("'\"")
        item = {
            "file": tf.relative_to(root).as_posix(),
            "id": meta.get("id", tf.stem),
            "title": meta.get("title", ""),
            "status": meta.get("status", "todo"),
            "owner": meta.get("owner", ""),
            "lease_until": meta.get("lease_until", ""),
        }
        if agent and item["owner"] and not owner_matches(item["owner"], agent):
            item["owned_by_other"] = True
        result.append(item)
    return result


def recent_logs(root: Path, limit: int = 3) -> list[dict]:
    hdir = root / "handoff"
    if not hdir.is_dir():
        return []
    logs = sorted(
        [p for p in hdir.glob("*.md") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    items = []
    for p in logs:
        lines = [l.strip() for l in p.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
        items.append({
            "file": p.relative_to(root).as_posix(),
            "tail_preview": lines[-6:] if lines else [],
        })
    return items


def _configured_search_dirs() -> list[Path] | None:
    """Test-only hook: override common_bin_dirs via REPOKEEL_AGENT_DIRS (os.pathsep-separated)."""
    raw = os.environ.get("REPOKEEL_AGENT_DIRS")
    if raw is None:
        return None
    return [Path(os.path.expanduser(p)) for p in raw.split(os.pathsep) if p]


def detect_agents_changed(
    search_dirs: list[Path] | None = None,
    cfg_dir: Path | None = None,
) -> tuple[dict[str, list[str]], str | None]:
    """Compare current local agents/commands against state.json `seen` snapshot and refresh it.

    First run (no prior snapshot) records the baseline without reporting existing commands as new.
    Only writes to the user config directory; never touches the target repository.
    """
    empty: dict[str, list[str]] = {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []}
    effective_dirs = _configured_search_dirs() if search_dirs is None else search_dirs
    try:
        agents_map = agent.load_agents(cfg_dir)
        current_agents = sorted(
            aid for aid, cfg in agents_map.items()
            if agent.find_binary(cfg, search_dirs=effective_dirs)
        )
        found = agent.find_commands(list_dirs=True, search_dirs=effective_dirs)
        # A directory over the listing cap yields an arbitrary subset each run, so comparing it would report
        # long-installed commands as new. Leave such directories out of the snapshot and say so.
        partial_dirs = sorted(str(t.get("dir")) for t in found.get("truncated", []) if t.get("dir"))
        current_commands = sorted({
            cmd
            for d, cmds in found.get("dirs", {}).items()
            if d not in partial_dirs
            for cmd in cmds
        })
        sfile = agent.state_file(cfg_dir)

        def _compare_and_update(state: dict) -> dict[str, list[str]]:
            seen = state.get("seen") or {}
            prev_agents = [x for x in seen.get("agents", []) if isinstance(x, str)]
            prev_commands = [x for x in seen.get("commands", []) if isinstance(x, str)]
            is_first_snapshot = (
                not sfile.exists()
                or (
                    not prev_agents
                    and not prev_commands
                    and (bool(state.get("probes")) or bool(state.get("projects")))
                )
            )
            state["seen"] = {
                "agents": current_agents,
                "commands": current_commands,
            }
            if is_first_snapshot:
                return {"installed": [], "removed": [], "new_commands": []}
            prev_agent_set = set(prev_agents)
            curr_agent_set = set(current_agents)
            prev_cmd_set = set(prev_commands)
            return {
                "installed": sorted(curr_agent_set - prev_agent_set),
                "removed": sorted(prev_agent_set - curr_agent_set),
                "new_commands": sorted(set(current_commands) - prev_cmd_set),
            }

        changed = agent.update_state(_compare_and_update, cfg_dir=cfg_dir)
        changed["unscanned_dirs"] = partial_dirs
        return changed, None
    except Exception as exc:
        return empty, str(exc)


def cmd_resume(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Repository not found: {root}")

    rc_git, _ = run_git(root, "rev-parse", "--is-inside-work-tree")
    is_git = rc_git == 0
    branch = ""
    dirty_files: list[str] = []
    worktrees: list[str] = []
    if is_git:
        _, branch = run_git(root, "symbolic-ref", "--short", "HEAD")
        # Preserve leading space in porcelain lines like " M foo.py"
        _, st = run_git(root, "status", "--porcelain", strip_output=False)
        dirty_files = [l for l in st.splitlines() if l.strip()]
        _, wt = run_git(root, "worktree", "list")
        worktrees = [l for l in wt.splitlines() if l.strip()]

    handoff_info = parse_handoff_summary(root / "HANDOFF.md")
    tasks = parse_tasks(root, agent=args.agent)
    active_tasks = [t for t in tasks if t["status"] not in ("done",)]
    my_tasks = [t for t in active_tasks if owner_matches(t["owner"], args.agent)] if args.agent else []

    next_hint = "查看 HANDOFF.md 与未完成任务卡，选择或续跑下一步任务。"
    if my_tasks:
        next_hint = f"你当前有 {len(my_tasks)} 个进行中的任务（{my_tasks[0]['id']}），优先续跑并检查未提交改动。"
    elif dirty_files:
        next_hint = f"工作区有 {len(dirty_files)} 处未提交改动，先核对 diff 再决定继续还是提交。"

    agents_changed, agents_changed_error = detect_agents_changed()

    res = {
        "ok": True,
        "action": "resume",
        "repo": str(root),
        "is_git": is_git,
        "branch": branch,
        "dirty_count": len(dirty_files),
        "dirty_files": dirty_files[:15],
        "worktrees": worktrees,
        "handoff": handoff_info,
        "active_tasks": active_tasks,
        "my_tasks": my_tasks,
        "recent_logs": recent_logs(root),
        "agents_changed": agents_changed,
        "suggested_next": next_hint,
    }
    if agents_changed_error:
        res["agents_changed_error"] = agents_changed_error
    return res


def update_handoff_index_as_lead(root: Path, handoff_path: Path, index_line: str) -> bool:
    if not handoff_path.is_file():
        return False
    assert_safe_write_path(root, handoff_path)
    lines = handoff_path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_sec = False
    sec_entries: list[str] = []
    inserted = False

    def flush_entries() -> None:
        nonlocal inserted
        merged = [index_line] + [e for e in sec_entries if e != index_line]
        out.extend(merged[:10])
        inserted = True

    for line in lines:
        if re.match(r"^##\s+.*最近交接记录索引", line):
            out.append(line)
            in_sec = True
            continue
        if in_sec:
            if line.startswith("## "):
                flush_entries()
                in_sec = False
                out.append(line)
            elif re.match(r"^\s*[-*]\s+\S", line):
                sec_entries.append(line)
            elif not line.strip():
                continue
            else:
                flush_entries()
                in_sec = False
                out.append(line)
        else:
            out.append(line)
    if in_sec and not inserted:
        flush_entries()

    if inserted:
        handoff_path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return inserted


def cmd_handoff(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Repository not found: {root}")
    agent = validate_agent_name(args.agent)

    today = datetime.date.today().isoformat()
    now_hm = datetime.datetime.now().strftime("%H:%M")
    hdir = root / "handoff"
    assert_safe_write_path(root, hdir)
    hdir.mkdir(parents=True, exist_ok=True)
    log_path = hdir / f"{today}-{agent}.md"
    assert_safe_write_path(root, log_path)

    changed = args.files
    if not changed:
        rc, st = run_git(root, "status", "--porcelain", strip_output=False)
        if rc == 0 and st:
            changed = ", ".join(f"`{l[3:].strip()}`" for l in st.splitlines()[:8] if len(l) > 3)
        else:
            changed = "（无未提交改动）"

    entry = (
        f"\n## {now_hm} 会话交接\n"
        f"- **任务**：{args.task or '日常推进'}\n"
        f"- **已完成**：{args.done}\n"
        f"- **改动文件**：{changed}\n"
        f"- **已验证**：{args.verified or '[待补充实测命令与结果]'}\n"
        f"- **未验证 / 风险**：{args.risks or '无'}\n"
        f"- **下一步**：{args.next}\n"
        f"- **需 Lead 决策**：{args.blocked or '无'}\n"
    )

    if log_path.exists():
        with log_path.open("a", encoding="utf-8") as f:
            f.write(entry)
    else:
        log_path.write_text(f"# {today}｜{agent} 交接日志\n" + entry, encoding="utf-8")

    rel_log = log_path.relative_to(root).as_posix()
    summary_one = args.done.replace("\n", " ")[:60]
    index_line = f"- {today}｜{agent}｜{summary_one} → `{rel_log}`"

    handoff_updated = False
    if args.as_lead:
        handoff_updated = update_handoff_index_as_lead(root, root / "HANDOFF.md", index_line)

    return {
        "ok": True,
        "action": "handoff",
        "log_file": rel_log,
        "suggested_handoff_index": index_line,
        "handoff_md_updated": handoff_updated,
    }


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="RepoKeel session resume & append-only handoff helper.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_res = sub.add_parser("resume", help="Read-only project briefing for seamless agent handoff")
    p_res.add_argument("repo", nargs="?", default=".", help="Target repository directory")
    p_res.add_argument("--agent", default="", help="Current agent name")

    p_ho = sub.add_parser("handoff", help="Append structured session log to handoff/YYYY-MM-DD-<agent>.md")
    p_ho.add_argument("repo", nargs="?", default=".", help="Target repository directory")
    p_ho.add_argument("--agent", required=True, help="Current agent name")
    p_ho.add_argument("--done", required=True, help="Summary of completed work")
    p_ho.add_argument("--next", required=True, help="Recommended next step")
    p_ho.add_argument("--task", default="", help="Task ID or name")
    p_ho.add_argument("--files", default="", help="Changed files summary")
    p_ho.add_argument("--verified", default="", help="Commands/checks actually verified")
    p_ho.add_argument("--risks", default="", help="Unverified parts or risks")
    p_ho.add_argument("--blocked", default="", help="Decisions needed from Lead")
    p_ho.add_argument("--as-lead", action="store_true", help="Also update HANDOFF.md recent index (Lead, or Lite/Standard agent acting for the user-Lead)")

    args = parser.parse_args()
    try:
        res = cmd_resume(args) if args.cmd == "resume" else cmd_handoff(args)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
