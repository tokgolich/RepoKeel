#!/usr/bin/env python3
"""Atomic, concurrency-safe task card claim/renew/status/release tool (v2.0.1).

Safety guarantees:
- Unique identity: <agent>[#<instance>]
- Shared cross-worktree lock in git-common-dir with stale-lock recovery
- Pre-check that the target card has no uncommitted staged/unstaged changes
- Isolated GIT_INDEX_FILE commit of ONLY the target card, followed by
  `git reset -q HEAD -- <card>` to keep the main index synchronized
- NEVER runs `git reset --hard` on push failure; preserves working tree
- Automatic local-only coordination when the card is git-ignored (OSS mode)
- Explicit state machine transitions, owner/role checks, and fail-closed lease parsing
- Restores original card content if git commit fails
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from _common import (  # noqa: E402
    canonical_agent_name,
    check_acceptance_boxes,
    clean_scalar,
    ensure_utf8_stdio,
    infer_coord_ref,
    split_card,
)

VALID_STATUSES = {"todo", "claimed", "in-progress", "review", "blocked", "done"}
ALLOWED_TRANSITIONS = {
    "todo": {"claimed", "blocked"},
    "claimed": {"in-progress", "blocked", "todo"},
    "in-progress": {"review", "blocked", "todo"},
    "review": {"in-progress", "done", "blocked"},
    "blocked": {"in-progress", "claimed", "todo"},
    "done": set(),
}
STALE_LOCK_SECONDS = 300


def parse_frontmatter(text: str) -> tuple[dict[str, str], str, str, str]:
    newline = "\r\n" if "\r\n" in text else "\n"
    parts = split_card(text)  # shared with dispatch/validate; CardFieldError is a ValueError
    if parts is None:
        raise ValueError("Task card missing YAML frontmatter (--- ... ---)")
    fm_raw, body = parts
    meta: dict[str, str] = {}
    for line in fm_raw.splitlines():
        if ":" in line and not line.startswith(" ") and not line.startswith("-"):
            k, v = line.split(":", 1)
            meta[k.strip()] = clean_scalar(v)
    return meta, fm_raw, body, newline


def update_fm_field(fm_raw: str, key: str, value: str) -> str:
    pattern = rf"^({re.escape(key)}\s*:).*$"
    replacement = f"{key}: {value}" if value else f"{key}:"
    if re.search(pattern, fm_raw, re.M):
        return re.sub(pattern, replacement, fm_raw, count=1, flags=re.M)
    return fm_raw.rstrip() + f"\n{replacement}"


def is_lease_expired(lease_str: str) -> bool:
    """Fail-closed: unparseable non-empty lease is NOT treated as expired."""
    if not lease_str:
        return True
    try:
        dt = datetime.datetime.fromisoformat(lease_str)
    except ValueError as exc:
        raise RuntimeError(f"Unparseable lease_until '{lease_str}'; refusing automatic takeover.") from exc
    now = datetime.datetime.now(dt.tzinfo or datetime.timezone.utc)
    return now >= dt


def make_lease(hours: int) -> str:
    local_tz = datetime.datetime.now().astimezone().tzinfo
    dt = datetime.datetime.now(local_tz) + datetime.timedelta(hours=hours)
    return dt.replace(second=0, microsecond=0).isoformat()


def run_git(repo: Path, args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )


def get_lock_dir(repo: Path, is_git: bool) -> Path:
    if is_git:
        r = run_git(repo, ["rev-parse", "--git-common-dir"])
        if r.returncode == 0 and r.stdout.strip():
            common = Path(r.stdout.strip())
            if not common.is_absolute():
                common = (repo / common).resolve()
            return common / ".agent-claim.lock"
    return repo / "tasks" / ".agent-claim.lock"


_IS_WINDOWS = os.name == "nt"


def acquire_lock(lock_dir: Path, timeout: float = 5.0) -> None:
    lock_dir.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    last_denied: OSError | None = None
    while True:
        try:
            lock_dir.mkdir(parents=False, exist_ok=False)
            (lock_dir / "owner.txt").write_text(f"pid={os.getpid()} ts={time.time()}\n", encoding="utf-8")
            return
        except FileExistsError:
            last_denied = None
            try:
                age = time.time() - lock_dir.stat().st_mtime
                if age > STALE_LOCK_SECONDS:
                    shutil.rmtree(lock_dir, ignore_errors=True)
                    continue
            except FileNotFoundError:
                continue
        except PermissionError as exc:
            # Windows reports a lock directory another process is still deleting as access denied: busy, retry.
            if not _IS_WINDOWS:
                raise
            last_denied = exc
        if time.monotonic() >= deadline:
            denied = f" Last error: {last_denied}." if last_denied is not None else ""
            raise TimeoutError(f"Could not acquire claim lock: {lock_dir}.{denied}")
        time.sleep(0.05)


def check_card_clean(repo: Path, rel_path: str) -> None:
    r = run_git(repo, ["status", "--porcelain", "--", rel_path])
    if r.returncode == 0 and r.stdout.strip():
        raise RuntimeError(f"Task card has uncommitted changes ({r.stdout.strip()}); refusing to overwrite.")


def is_card_ignored(repo: Path, rel_path: str) -> bool:
    r = run_git(repo, ["check-ignore", "-q", "--", rel_path])
    return r.returncode == 0


def check_coord_branch(repo: Path, explicit_ref: str) -> str:
    cur = run_git(repo, ["symbolic-ref", "--short", "HEAD"])
    if cur.returncode != 0 or not cur.stdout.strip():
        raise RuntimeError("Detached HEAD detected; cd back to the coordination branch (e.g. main) or pass --coord-ref.")
    cur_branch = cur.stdout.strip()
    expected = explicit_ref.strip() or infer_coord_ref(repo)
    if not expected:
        raise RuntimeError(f"Cannot infer coordination branch (currently on '{cur_branch}'); pass --coord-ref explicitly.")
    if cur_branch != expected:
        raise RuntimeError(
            f"Refusing to commit coordination change on branch '{cur_branch}' (expected '{expected}'). "
            f"Switch to main worktree or pass --coord-ref {cur_branch}."
        )
    return expected


def atomic_commit_single_file(repo: Path, rel_path: str, identity: str, agent_type: str, msg: str, verify_hooks: bool = False) -> str:
    """Commit ONLY rel_path using an isolated GIT_INDEX_FILE and sync main index.

    By default passes --no-verify because isolated GIT_INDEX_FILE commits only touch
    a task card's frontmatter; lint-staged hooks may inspect the main index unexpectedly.
    Pass --verify-hooks to opt in to running repository hooks.
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="agent-claim-idx-"))
    tmp_index = tmp_dir / "index"
    try:
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(tmp_index)
        has_head = run_git(repo, ["rev-parse", "--verify", "HEAD"]).returncode == 0
        if has_head:
            r = run_git(repo, ["read-tree", "HEAD"], env=env)
            if r.returncode != 0:
                raise RuntimeError(f"git read-tree failed: {r.stderr.strip()}")
        r_add = run_git(repo, ["add", "--", rel_path], env=env)
        if r_add.returncode != 0:
            raise RuntimeError(f"git add failed: {r_add.stderr.strip()}")
        commit_cmd = [
            "-c", f"user.name={identity}",
            "-c", f"user.email={agent_type}@agents.local",
            "commit",
        ]
        if not verify_hooks:
            commit_cmd.append("--no-verify")
        commit_cmd.extend(["-m", f"{msg}\n\nAgent: {identity}"])
        r_commit = run_git(repo, commit_cmd, env=env)
        if r_commit.returncode != 0:
            raise RuntimeError(f"git commit failed: {r_commit.stderr.strip()}")
        r_sync = run_git(repo, ["reset", "-q", "HEAD", "--", rel_path])
        if r_sync.returncode != 0:
            raise RuntimeError(f"main index sync failed: {r_sync.stderr.strip()}")
        return run_git(repo, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Atomic task card claim/renew/status/release tool.")
    parser.add_argument("action", choices=["claim", "renew", "status", "release"])
    parser.add_argument("repo", help="Repository or project directory")
    parser.add_argument("card", help="Relative path to task card, e.g. tasks/T001-demo.md")
    parser.add_argument("--agent", required=True, help="Agent type, e.g. codex / claude-code / gemini")
    parser.add_argument("--instance", default="", help="Optional instance id to distinguish concurrent same-type agents")
    parser.add_argument("--role", choices=["worker", "reviewer", "lead"], default="worker", help="Caller role for status transitions")
    parser.add_argument("--hours", type=int, default=24, help="Lease duration in hours (default: 24)")
    parser.add_argument("--to", default="", help="Target status for 'status' action")
    parser.add_argument("--remote", default="", help="Optional git remote for push check (never runs reset --hard)")
    parser.add_argument("--coord-ref", default="", help="Expected coordination branch (default: auto-infer main/master)")
    parser.add_argument("--verify-hooks", action="store_true", help="Run git pre-commit hooks instead of --no-verify")
    parser.add_argument("--no-commit", action="store_true", help="Skip git commit (local coordination mode)")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    card_path = (repo / args.card).resolve()
    try:
        rel_card = str(card_path.relative_to(repo))
    except ValueError:
        print(json.dumps({"ok": False, "error": f"Task card must reside inside repo: {card_path}"}, ensure_ascii=False))
        return 1
    if not card_path.is_file():
        print(json.dumps({"ok": False, "error": f"Task card not found: {card_path}"}, ensure_ascii=False))
        return 1

    identity = f"{args.agent}#{args.instance}" if args.instance else args.agent
    is_git = run_git(repo, ["rev-parse", "--is-inside-work-tree"]).returncode == 0
    card_ignored = is_git and is_card_ignored(repo, rel_card)
    should_commit = is_git and (not args.no_commit) and (not card_ignored)
    lock_dir = get_lock_dir(repo, is_git)

    try:
        acquire_lock(lock_dir)
        try:
            coord_ref = None
            if should_commit:
                coord_ref = check_coord_branch(repo, args.coord_ref)
                check_card_clean(repo, rel_card)

            raw = card_path.read_text(encoding="utf-8")
            meta, fm_raw, body, newline = parse_frontmatter(raw)
            cur_owner = meta.get("owner", "")
            cur_status = meta.get("status", "todo")
            cur_lease = meta.get("lease_until", "")

            if args.action == "claim":
                if cur_status in ("review", "blocked", "done"):
                    raise RuntimeError(f"Task is frozen/closed in '{cur_status}' (owner={cur_owner or 'none'}); cannot claim.")
                if cur_owner and cur_owner != identity:
                    if not is_lease_expired(cur_lease):
                        raise RuntimeError(f"Task already claimed by {cur_owner} until {cur_lease}.")
                new_lease = make_lease(args.hours)
                fm_new = update_fm_field(fm_raw, "owner", identity)
                fm_new = update_fm_field(fm_new, "status", "claimed")
                fm_new = update_fm_field(fm_new, "lease_until", new_lease)
                msg = f"chore({meta.get('id', 'task')}): claim by {identity}"

            elif args.action == "renew":
                if cur_owner != identity:
                    raise RuntimeError(f"Only current owner ({cur_owner}) can renew; got {identity}.")
                if cur_status in ("review", "blocked", "done"):
                    raise RuntimeError(f"Lease is frozen/closed in status '{cur_status}'.")
                new_lease = make_lease(args.hours)
                fm_new = update_fm_field(fm_raw, "lease_until", new_lease)
                msg = f"chore({meta.get('id', 'task')}): renew lease by {identity}"

            elif args.action == "status":
                target_st = args.to.strip()
                if target_st not in VALID_STATUSES:
                    raise RuntimeError(f"Invalid target status '{target_st}'; must be one of {sorted(VALID_STATUSES)}.")
                if target_st not in ALLOWED_TRANSITIONS.get(cur_status, set()):
                    raise RuntimeError(f"Disallowed transition: {cur_status} -> {target_st}.")
                if target_st == "done" and args.role not in ("reviewer", "lead"):
                    raise RuntimeError("Only reviewer or lead may mark a task 'done'.")
                if target_st == "done":
                    if (
                        args.role == "reviewer"
                        and cur_owner
                        and canonical_agent_name(identity) == canonical_agent_name(cur_owner)
                    ):
                        raise RuntimeError(
                            f"Owner '{cur_owner}' cannot self-approve as '--role reviewer'; "
                            "use an independent reviewer or pass '--role lead' for single-agent/user acceptance."
                        )
                    acc = check_acceptance_boxes(body)
                    if not acc["ok"]:
                        raise RuntimeError(f"Cannot mark task 'done': {acc['reason']}")
                if args.role == "worker" and cur_owner and cur_owner != identity:
                    raise RuntimeError(f"Worker {identity} cannot change status of task owned by {cur_owner}.")
                fm_new = update_fm_field(fm_raw, "status", target_st)
                if target_st == "done" and not meta.get("reviewer", "").strip():
                    fm_new = update_fm_field(fm_new, "reviewer", identity)
                msg = f"chore({meta.get('id', 'task')}): status {cur_status} -> {target_st}"

            elif args.action == "release":
                if cur_owner and cur_owner != identity and args.role != "lead":
                    raise RuntimeError(f"Only owner ({cur_owner}) or lead can release; got {identity}.")
                if cur_status == "done":
                    raise RuntimeError("Cannot release a completed ('done') task.")
                fm_new = update_fm_field(fm_raw, "owner", "")
                fm_new = update_fm_field(fm_new, "status", "todo")
                fm_new = update_fm_field(fm_new, "lease_until", "")
                msg = f"chore({meta.get('id', 'task')}): release by {identity}"
            else:
                raise RuntimeError(f"Unknown action: {args.action}")

            new_content = f"---\n{fm_new}\n---\n{body}".replace("\n", newline)
            card_path.write_text(new_content, encoding="utf-8")

            sha = None
            mode = "local-lock"
            if should_commit:
                mode = "git-commit"
                try:
                    sha = atomic_commit_single_file(repo, rel_card, identity, args.agent, msg, verify_hooks=args.verify_hooks)
                except Exception:
                    # Restore card on commit failure so no half-written state remains
                    card_path.write_text(raw, encoding="utf-8")
                    raise
                if args.remote:
                    r_push = run_git(repo, ["push", args.remote, "HEAD"])
                    if r_push.returncode != 0:
                        # NEVER run git reset --hard; preserve working tree and report commit SHA
                        print(json.dumps({
                            "ok": False,
                            "error": f"Remote push failed ({args.remote}); working tree preserved: {r_push.stderr.strip()}",
                            "local_commit": sha,
                            "recovery_hint": f"Sync remote and resolve manually; do NOT use reset --hard.",
                        }, ensure_ascii=False))
                        return 2

            print(json.dumps({
                "ok": True,
                "action": args.action,
                "mode": mode,
                "coord_ref": coord_ref,
                "identity": identity,
                "card": rel_card,
                "commit": sha,
            }, ensure_ascii=False))
            return 0
        finally:
            shutil.rmtree(lock_dir, ignore_errors=True)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
