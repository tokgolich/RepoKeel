#!/usr/bin/env python3
"""Create RepoKeel task cards from templates/TASK.md without overwriting existing cards."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import socket
import stat
import sys
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path, PurePosixPath, PureWindowsPath

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from _common import (  # noqa: E402
    TASK_ID_RE,
    assert_safe_write_path,
    clean_scalar,
    ensure_utf8_stdio,
    load_spec_bundle,
    split_card,
    validate_agent_name,
    validate_task_id,
)
from detect import run_git  # noqa: E402
from spec import make_slug  # noqa: E402
from validate import parse_write_scopes, scopes_overlap  # noqa: E402


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def single_line(value: str, option: str) -> str:
    if not value.strip() or value.splitlines() != [value]:
        raise ValueError(f"Expected a non-empty, single-line {option}")
    return value


def card_path_value(value: str, option: str) -> str:
    # The shared readers strip comments and quotes. Never store a different path than we checked.
    if clean_scalar(single_line(value, option)) != value:
        raise ValueError(f"Invalid {option} path: {value!r}")
    return value


def checked_scope(value: str) -> str:
    path = PurePosixPath(value.replace("\\", "/"))
    if not path.parts or ".." in path.parts or PureWindowsPath(path.as_posix()).anchor:
        raise ValueError(f"Invalid --scope: expected a relative path without '..', got {value!r}")
    normalized = path.as_posix() + ("/" if value.endswith(("/", "\\")) else "")
    return card_path_value(normalized, "--scope")


def lock_holder(lock: Path) -> str:
    owner = lock / "owner.txt"
    try:
        if not lock.is_symlink() and stat.S_ISREG(owner.lstat().st_mode):
            with owner.open(encoding="utf-8", errors="replace") as stream:
                return stream.readline(512).strip() or "unknown"
    except OSError:
        pass  # A process may have died before recording its details.
    return "unknown"


_IS_WINDOWS = os.name == "nt"


@contextmanager
def creation_lock(tasks: Path):
    # Different slugs can have the same ID. Serialize the scan and write, including scope checks.
    tasks.mkdir(exist_ok=True)
    lock = tasks / ".task-new.lock"
    owner = lock / "owner.txt"
    deadline = time.monotonic() + 5
    last_denied: OSError | None = None
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            last_denied = None
        except PermissionError as exc:
            # Windows reports a lock directory another process is still deleting as access denied: busy, retry.
            if not _IS_WINDOWS:
                raise
            last_denied = exc
        if time.monotonic() >= deadline:
            denied = f" Last error: {last_denied}." if last_denied is not None else ""
            raise TimeoutError(
                f"Timed out waiting for task creation lock: {lock} (owner: {lock_holder(lock)}).{denied} "
                "确认没有建卡进程在运行后手动删除该目录"
            ) from None
        time.sleep(0.02)
    try:
        with owner.open("x", encoding="utf-8") as stream:
            now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
            stream.write(f"pid={os.getpid()} host={socket.gethostname()} time={now}\n")
        yield
    finally:
        owner.unlink(missing_ok=True)
        lock.rmdir()


def ignore_scope_case(tasks: Path) -> bool:
    if run_git(tasks.parent, "config", "--bool", "core.ignorecase") == (0, "true"):
        return True
    # Probe an existing directory without writing anything, including in non-Git projects.
    try:
        return tasks.samefile(tasks.with_name("TASKS"))
    except FileNotFoundError:
        return False


def task_cards(tasks: Path, dry_run: bool):
    # glob and is_file can swallow I/O errors. A partial scan cannot establish uniqueness.
    if dry_run:
        try:
            tasks.stat()
        except FileNotFoundError:
            return
    with os.scandir(tasks) as entries:
        for entry in entries:
            card = Path(entry.path)
            if not card.match("T*.md"):
                continue
            if not stat.S_ISREG(entry.stat().st_mode):
                raise ValueError(f"Expected a regular task card file: {card}")
            # parse_write_scopes ignores decoding errors. Reject lossy input before using it.
            try:
                card.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"Cannot read {card}: {exc}") from exc
            yield card


def next_id(tasks: Path, args: argparse.Namespace, last_collision: int, ignore_case: bool) -> str:
    ids = set()
    reserved = set()
    for card in task_cards(tasks, args.dry_run):
        # Reserve the filename's ID even if a manual card has missing or inconsistent metadata.
        prefix = card.stem.split("-", 1)[0]
        if TASK_ID_RE.fullmatch(prefix):
            reserved.add(prefix)
        tid, status, scopes = parse_write_scopes(card)
        if TASK_ID_RE.fullmatch(tid):
            ids.add(tid)
        if status != "done":
            for scope in args.scope:
                for existing in scopes:
                    a, b = (scope.casefold(), existing.casefold()) if ignore_case else (scope, existing)
                    if scopes_overlap(a, b):
                        raise ValueError(f"Scope {scope!r} overlaps {tid} ({existing})")
    reserved.update(ids)
    if args.id in reserved:
        raise ValueError(f"Task ID already exists: {args.id}")
    for dep in args.depends:
        if dep not in ids:
            raise ValueError(f"Dependency does not exist: {dep}")
    if args.id:
        return args.id
    highest = max((int(t[1:]) for t in reserved), default=0)
    return f"T{max(highest, last_collision) + 1:03d}"


def render(args: argparse.Namespace, tid: str, is_git: bool) -> str:
    template = (SCRIPT_DIR.parent / "templates" / "TASK.md").read_text(encoding="utf-8")
    template = template.replace("depends_on: []", "depends_on: [{{DEPENDS}}]")
    template = template.replace("\nspec:\n", "\nspec:{{SPEC}}\n").replace("\nreviewer:\n", "\nreviewer:{{REVIEWER}}\n")
    values = {
        "TASK_ID": tid,
        "TASK_TITLE": json.dumps(args.title, ensure_ascii=False),
        "TASK_TITLE_RAW": args.title,
        "WRITE_SCOPE": "\n  - ".join(args.scope),
        "WORKSPACE": f"agent/<agent>/{tid}" if is_git else f"outputs/{tid}/",
        "DEPENDS": ", ".join(args.depends),
        "SPEC": f" {args.spec}" if args.spec else "",
        "REVIEWER": f" {args.reviewer}" if args.reviewer else "",
        "DATE": datetime.date.today().isoformat(),
        "AGENT": args.agent,
    }
    # Substitute in one pass so literal template markers in user input remain literal.
    return re.sub(r"{{(\w+)}}", lambda m: values[m[1]], template)


def cmd_new(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Repository directory not found: {root}")
    tasks = root / "tasks"
    if tasks.is_symlink():
        raise ValueError(f"Refusing to create cards through a symlink: {tasks}")
    assert_safe_write_path(root, tasks / ".task-new.lock")
    single_line(args.title, "title")
    validate_agent_name(single_line(args.agent, "--agent"))
    if args.reviewer is not None:
        validate_agent_name(single_line(args.reviewer, "--reviewer"))
    if args.id is not None:
        validate_task_id(single_line(args.id, "--id"))
    for dep in args.depends:
        validate_task_id(single_line(dep, "--depends"))
    args.scope = [checked_scope(s) for s in args.scope]
    slug = make_slug(args.title, args.slug)
    if args.spec is not None:
        bundle = load_spec_bundle(root, card_path_value(args.spec, "--spec"))
        if bundle["error"]:
            raise ValueError(bundle["error"])
        if bundle["missing"]:
            raise ValueError(f"Spec folder {args.spec} is missing {bundle['missing']}")
    rc, top = run_git(root, "rev-parse", "--show-toplevel")
    lock = nullcontext() if args.dry_run else creation_lock(tasks)
    with lock:
        ignore_case = ignore_scope_case(tasks)
        last_collision = 0
        for _ in range(20):
            tid = next_id(tasks, args, last_collision, ignore_case)
            path = tasks / f"{tid}-{slug}.md"
            assert_safe_write_path(root, path)
            result = {"ok": True, "task_id": tid, "card": path.relative_to(root).as_posix(), "dry_run": args.dry_run}
            content = render(args, tid, rc == 0 and bool(top))
            if args.dry_run:
                return result
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            except FileExistsError:
                if args.id:
                    raise
                last_collision = int(tid[1:])
                continue
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(content)
                if split_card(path.read_text(encoding="utf-8"), path.name) is None:
                    raise ValueError(f"Missing front matter in generated card: {path.name}")
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            return result
    raise FileExistsError("Could not allocate a task ID after 20 attempts")


def main() -> int:
    ensure_utf8_stdio()
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    new = sub.add_parser("new", help="Create a task card")
    new.add_argument("repo")
    new.add_argument("title")
    new.add_argument("--scope", action="append", required=True, help="Relative write path (repeatable)")
    new.add_argument("--spec", help="Spec directory relative to the repository")
    new.add_argument("--depends", nargs="+", action="extend", default=[])
    new.add_argument("--reviewer")
    new.add_argument("--id")
    new.add_argument("--slug", default="")
    new.add_argument("--agent", default="lead")
    new.add_argument("--dry-run", action="store_true")
    try:
        result = cmd_new(parser.parse_args())
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
