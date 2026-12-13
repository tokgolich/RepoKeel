#!/usr/bin/env python3
"""Lightweight multi-agent dispatcher for RepoKeel (v2.2.0).

Natively bridges the 3 mainstream local coding CLIs (Codex, Claude Code, Gemini CLI)
via agents.json (user-extensible at ~/.config/repokeel/agents.json).

Subcommands:
- `scan`:   Detect installed local AI CLIs (read-only, <1s)
- `ask`:    Read-only consultation with another model (post-checks zero file mutations)
- `work`:   Dispatch a task card to another agent (optionally creating an isolated git worktree)
- `review`: Independent read-only code review with git diff + templates/REVIEW.md rubric
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
DEFAULT_AGENTS_FILE = SKILL_DIR / "agents.json"
USER_AGENTS_FILE = Path.home() / ".config" / "repokeel" / "agents.json"
REVIEW_TEMPLATE = SKILL_DIR / "templates" / "REVIEW.md"


def load_agents() -> dict[str, dict]:
    agents: dict[str, dict] = {}
    for cfg in (DEFAULT_AGENTS_FILE, USER_AGENTS_FILE):
        if cfg.is_file():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                for item in data if isinstance(data, list) else []:
                    if "id" in item:
                        agents[item["id"]] = item
            except Exception:
                continue
    return agents


def find_binary(agent_cfg: dict) -> str | None:
    for name in agent_cfg.get("find", []):
        p = shutil.which(name)
        if p:
            return p
    for raw in agent_cfg.get("paths", []):
        expanded = Path(os.path.expanduser(raw))
        if expanded.is_file():
            return str(expanded)
    return None


def snapshot_git_status(repo: Path) -> str:
    r = subprocess.run(["git", "status", "--porcelain"], cwd=str(repo), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def build_command(agent_cfg: dict, binary: str, prompt: str, readonly: bool, model: str = "") -> list[str]:
    kind = agent_cfg.get("kind", "generic")
    if kind == "codex":
        cmd = [binary, "exec", "--skip-git-repo-check"]
        if readonly:
            cmd.extend(["--sandbox", "read-only"])
        if model:
            cmd.extend(["--model", model])
        cmd.append(prompt)
        return cmd
    if kind == "claude":
        cmd = [binary, "-p"]
        if model:
            cmd.extend(["--model", model])
        if readonly:
            cmd.extend(["--tools", "Read,Grep,Glob"])
        cmd.extend(["--", prompt])
        return cmd
    if kind == "gemini":
        cmd = [binary]
        if model:
            cmd.extend(["-m", model])
        cmd.extend(["-p", prompt])
        return cmd
    # Custom user-defined template: args list with "{prompt}" placeholder
    raw_args = agent_cfg.get("args", ["{prompt}"])
    return [binary] + [a.replace("{prompt}", prompt).replace("{model}", model) for a in raw_args]


def parse_card(card_path: Path) -> dict:
    txt = card_path.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", txt, re.S)
    meta: dict[str, object] = {"scopes": [], "body": txt}
    if not m:
        return meta
    fm, body = m.group(1), m.group(2)
    meta["body"] = body.strip()
    in_scope = False
    scopes: list[str] = []
    for line in fm.splitlines():
        m_in = re.match(r"^write_scope\s*:\s*\[(.*?)\]", line)
        if m_in:
            scopes.extend(x.strip().strip("'\"") for x in m_in.group(1).split(",") if x.strip())
            in_scope = False
            continue
        if re.match(r"^write_scope\s*:", line):
            in_scope = True
            continue
        if in_scope:
            m_it = re.match(r"^\s+-\s+(.+)", line)
            if m_it:
                scopes.append(re.sub(r"\s+#.*$", "", m_it.group(1)).strip().strip("'\""))
                continue
            elif line.strip() and not line.startswith(" "):
                in_scope = False
        if ":" in line and not line.startswith(" ") and not line.startswith("-"):
            k, v = line.split(":", 1)
            meta[k.strip()] = re.sub(r"\s+#.*$", "", v).strip().strip("'\"")
    meta["scopes"] = scopes
    return meta


def invoke_agent(
    agent_id: str,
    cwd: Path,
    prompt: str,
    readonly: bool,
    timeout: int,
    model: str = "",
    command_override: str = "",
) -> dict:
    if command_override:
        cmd = [sys.executable, "-c", command_override, prompt]
    else:
        agents = load_agents()
        if agent_id not in agents:
            raise RuntimeError(f"Unknown agent '{agent_id}'. Available: {sorted(agents.keys())}")
        binary = find_binary(agents[agent_id])
        if not binary:
            raise RuntimeError(f"Agent CLI '{agent_id}' is not installed or not found in PATH.")
        cmd = build_command(agents[agent_id], binary, prompt, readonly=readonly, model=model)

    before_st = snapshot_git_status(cwd) if readonly else ""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Agent '{agent_id}' timed out after {timeout}s.") from exc

    after_st = snapshot_git_status(cwd) if readonly else ""
    mutated = readonly and (before_st != after_st)

    return {
        "ok": proc.returncode == 0 and not mutated,
        "agent": agent_id,
        "cwd": str(cwd),
        "returncode": proc.returncode,
        "readonly_violation": mutated,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip()[:1000] if proc.returncode != 0 else "",
    }


def cmd_scan() -> dict:
    agents = load_agents()
    found = []
    for aid, cfg in agents.items():
        binary = find_binary(cfg)
        found.append({
            "id": aid,
            "name": cfg.get("name", aid),
            "installed": bool(binary),
            "binary": binary or "",
        })
    return {"ok": True, "action": "scan", "agents": found}


def cmd_ask(args: argparse.Namespace) -> dict:
    repo = Path(args.repo).resolve()
    prompt = (
        "【只读咨询模式】严禁修改任何文件、严禁执行 git commit、严禁转派给其他 Agent。\n\n"
        f"工作目录：{repo}\n\n"
        f"问题：\n{args.prompt}\n"
    )
    if args.dry_run:
        return {"ok": True, "action": "ask", "dry_run": True, "to": args.to, "prompt": prompt}
    res = invoke_agent(args.to, repo, prompt, readonly=True, timeout=args.timeout, model=args.model, command_override=args.command_override)
    res["action"] = "ask"
    return res


def cmd_work(args: argparse.Namespace) -> dict:
    repo = Path(args.repo).resolve()
    card_path = (repo / args.card).resolve()
    if not card_path.is_file():
        raise FileNotFoundError(f"Task card not found: {card_path}")
    card = parse_card(card_path)
    tid = str(card.get("id") or card_path.stem)
    scopes = card.get("scopes") or []
    scope_str = ", ".join(scopes) if scopes else "（按任务卡约定）"

    work_dir = repo
    worktree_created = False
    if args.worktree:
        wt_path = repo / ".worktrees" / tid
        branch = f"agent/{args.to}/{tid}"
        if not wt_path.exists() and not args.dry_run:
            wt_path.parent.mkdir(parents=True, exist_ok=True)
            r_wt = subprocess.run(
                ["git", "worktree", "add", str(wt_path), "-b", branch],
                cwd=str(repo), capture_output=True, text=True
            )
            if r_wt.returncode != 0:
                # Branch may already exist; attach existing branch
                r_wt2 = subprocess.run(
                    ["git", "worktree", "add", str(wt_path), branch],
                    cwd=str(repo), capture_output=True, text=True
                )
                if r_wt2.returncode != 0:
                    raise RuntimeError(f"Failed to create worktree {wt_path}: {r_wt2.stderr.strip()}")
            worktree_created = True
        work_dir = wt_path

    prompt = (
        f"【RepoKeel 派活单｜任务 {tid}】\n"
        f"- 必须先 cd 到工作目录：{work_dir}\n"
        f"- 允许写入边界（write_scope）：{scope_str}（越界文件严禁修改）\n"
        f"- 严禁擅自修改 AGENTS.md / HANDOFF.md，严禁转派其他 Agent。\n"
        f"- 完成后回报：改动文件清单、实跑验证命令与结果、未验证风险。\n\n"
        f"任务标题：{card.get('title', '')}\n\n"
        f"任务详情：\n{card.get('body', '')}\n"
    )
    if args.dry_run:
        return {
            "ok": True,
            "action": "work",
            "dry_run": True,
            "to": args.to,
            "task_id": tid,
            "work_dir": str(work_dir),
            "prompt": prompt,
        }
    res = invoke_agent(args.to, work_dir, prompt, readonly=False, timeout=args.timeout, model=args.model, command_override=args.command_override)
    res["action"] = "work"
    res["task_id"] = tid
    res["worktree_created"] = worktree_created
    return res


def cmd_review(args: argparse.Namespace) -> dict:
    repo = Path(args.repo).resolve()
    diff_cmd = ["git", "diff", args.base] if args.base else ["git", "diff"]
    r_diff = subprocess.run(diff_cmd, cwd=str(repo), capture_output=True, text=True)
    diff_txt = r_diff.stdout.strip()
    if not diff_txt:
        r_cached = subprocess.run(["git", "diff", "--cached"], cwd=str(repo), capture_output=True, text=True)
        diff_txt = r_cached.stdout.strip()
    if len(diff_txt) > 24000:
        diff_txt = diff_txt[:24000] + "\n... [diff truncated at 24KB] ..."

    rubric = REVIEW_TEMPLATE.read_text(encoding="utf-8") if REVIEW_TEMPLATE.is_file() else ""
    card_note = ""
    if args.card:
        cp = (repo / args.card).resolve()
        if cp.is_file():
            card_note = f"\n关联任务卡（{args.card}）：\n{cp.read_text(encoding='utf-8', errors='ignore')[:4000]}\n"

    prompt = (
        "【RepoKeel 独立只读审查】严禁修改任何代码文件、严禁执行 git commit。\n"
        f"工作目录：{repo}\n"
        f"{card_note}\n"
        f"请严格按以下审查规范输出结论：\n{rubric}\n\n"
        f"待审查 Diff：\n```diff\n{diff_txt or '(no unstaged/staged diff found; inspect working tree as needed)'}\n```\n"
    )
    if args.dry_run:
        return {"ok": True, "action": "review", "dry_run": True, "to": args.to, "diff_bytes": len(diff_txt), "prompt": prompt}
    res = invoke_agent(args.to, repo, prompt, readonly=True, timeout=args.timeout, model=args.model, command_override=args.command_override)
    res["action"] = "review"
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description="RepoKeel lightweight multi-agent dispatcher.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="Scan locally installed AI CLIs")

    p_ask = sub.add_parser("ask", help="Read-only consultation with another local AI CLI")
    p_ask.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_ask.add_argument("--to", required=True, help="Target agent id (codex / claude / gemini)")
    p_ask.add_argument("--prompt", required=True, help="Question or consultation brief")
    p_ask.add_argument("--model", default="", help="Optional model override")
    p_ask.add_argument("--timeout", type=int, default=180, help="Timeout in seconds")
    p_ask.add_argument("--dry-run", action="store_true", help="Render prompt without executing")
    p_ask.add_argument("--command-override", default="", help=argparse.SUPPRESS)

    p_work = sub.add_parser("work", help="Dispatch a task card to another agent (with optional worktree isolation)")
    p_work.add_argument("repo", help="Repository directory")
    p_work.add_argument("card", help="Relative path to task card")
    p_work.add_argument("--to", required=True, help="Target agent id (codex / claude / gemini)")
    p_work.add_argument("--worktree", action="store_true", help="Create isolated .worktrees/<task_id> before running")
    p_work.add_argument("--model", default="", help="Optional model override")
    p_work.add_argument("--timeout", type=int, default=300, help="Timeout in seconds")
    p_work.add_argument("--dry-run", action="store_true", help="Render work brief without executing")
    p_work.add_argument("--command-override", default="", help=argparse.SUPPRESS)

    p_rev = sub.add_parser("review", help="Run an independent read-only review with REVIEW.md rubric")
    p_rev.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_rev.add_argument("--to", required=True, help="Reviewer agent id (codex / claude / gemini)")
    p_rev.add_argument("--card", default="", help="Optional task card path")
    p_rev.add_argument("--base", default="", help="Optional git base ref for diff (e.g. main)")
    p_rev.add_argument("--model", default="", help="Optional model override")
    p_rev.add_argument("--timeout", type=int, default=180, help="Timeout in seconds")
    p_rev.add_argument("--dry-run", action="store_true", help="Render review brief without executing")
    p_rev.add_argument("--command-override", default="", help=argparse.SUPPRESS)

    args = parser.parse_args()
    try:
        if args.cmd == "scan":
            res = cmd_scan()
        elif args.cmd == "ask":
            res = cmd_ask(args)
        elif args.cmd == "work":
            res = cmd_work(args)
        elif args.cmd == "review":
            res = cmd_review(args)
        else:
            raise RuntimeError(f"Unknown command: {args.cmd}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
