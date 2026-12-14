#!/usr/bin/env python3
"""Spec-driven development helper for RepoKeel (v2.2.5).

Requirement spec -> technical design -> task cards -> implementation, with every artifact in a
deterministic, tool-neutral location:

- `new`: create <docs>/specs/YYYYMMDD-<slug>/{spec.md, design.md} from templates/SPEC.md and DESIGN.md
- `adr`: create <docs>/adr/ADR-NNNN-<slug>.md (next free number) from templates/ADR.md

<docs> is docs/internal/ in OSS exclude/gitignore mode (process docs stay local), docs/ otherwise.
Existing files are never overwritten; all writes stay inside the repository.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
TEMPLATES_DIR = SKILL_DIR / "templates"
sys.path.insert(0, str(SCRIPT_DIR))
from _common import assert_safe_write_path, ensure_utf8_stdio, process_docs_root  # noqa: E402


def make_slug(title: str, slug: str = "") -> str:
    raw = slug or title
    s = re.sub(r"[^\w一-鿿-]+", "-", raw).strip("-_").lower()[:40].strip("-_")
    if not s:
        raise ValueError("Cannot derive a slug from the title; pass --slug")
    return s


def render(template_name: str, ctx: dict[str, str]) -> str:
    txt = (TEMPLATES_DIR / template_name).read_text(encoding="utf-8")
    for k, v in ctx.items():
        txt = txt.replace("{{" + k + "}}", v)
    return txt


ADR_LOCK_STALE_SECONDS = 60


def write_new(root: Path, path: Path, content: str, dry_run: bool) -> None:
    """Create a file that must not exist yet; 'x' mode makes the existence check and creation atomic."""
    assert_safe_write_path(root, path)
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing file: {path.relative_to(root).as_posix()}")
    if not dry_run:
        with path.open("x", encoding="utf-8", newline="\n") as f:
            f.write(content)


class DirLock:
    """Cross-process lock via atomic mkdir (works on every OS); stale locks are reclaimed."""

    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.path = path
        self.timeout = timeout

    def __enter__(self) -> "DirLock":
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.path.mkdir()
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > ADR_LOCK_STALE_SECONDS:
                        os.rmdir(self.path)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise TimeoutError(f"Timed out waiting for lock {self.path}")
                time.sleep(0.05)

    def __exit__(self, *exc: object) -> None:
        try:
            os.rmdir(self.path)
        except OSError:
            pass


def cmd_new(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    today = datetime.date.today()
    folder = process_docs_root(root) / "specs" / f"{today.strftime('%Y%m%d')}-{make_slug(args.title, args.slug)}"
    spec_ref = folder.relative_to(root).as_posix()
    if folder.exists():
        raise FileExistsError(f"Spec folder already exists: {spec_ref}")
    ctx = {"TITLE": args.title, "DATE": today.isoformat(), "SPEC_REF": spec_ref}
    files = [("SPEC.md", "spec.md"), ("DESIGN.md", "design.md")]
    created = [f"{spec_ref}/{name}" for _, name in files]
    assert_safe_write_path(root, folder / "spec.md")
    if not args.dry_run:
        folder.parent.mkdir(parents=True, exist_ok=True)
        folder.mkdir()  # atomic claim: a concurrent run with the same title fails here
        try:
            for tpl, name in files:
                write_new(root, folder / name, render(tpl, ctx), False)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)  # never leave a half-created spec behind
            raise
    return {
        "ok": True,
        "action": "new",
        "dry_run": args.dry_run,
        "spec_ref": spec_ref,
        "created": created,
        "next": "填写 spec.md 并获用户确认 → 填写 design.md 并获确认 → 拆任务卡（frontmatter 写 spec: " + spec_ref + "）",
    }


def cmd_adr(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    adr_dir = process_docs_root(root) / "adr"
    slug = make_slug(args.title, args.slug)
    assert_safe_write_path(root, adr_dir / "x.md")

    def allocate() -> Path:
        used = [
            int(m.group(1))
            for p in (adr_dir.iterdir() if adr_dir.is_dir() else [])
            if (m := re.match(r"^ADR-(\d{4})-", p.name))
        ]
        return adr_dir / f"ADR-{(max(used) + 1) if used else 1:04d}-{slug}.md"

    if args.dry_run:
        path = allocate()
    else:
        adr_dir.mkdir(parents=True, exist_ok=True)
        with DirLock(adr_dir / ".adr.lock"):  # numbering + creation are one critical section
            path = allocate()
            num = path.name[4:8]
            ctx = {"TITLE": args.title, "DATE": datetime.date.today().isoformat(), "ADR_ID": f"ADR-{num}"}
            write_new(root, path, render("ADR.md", ctx), False)
    num = path.name[4:8]
    return {"ok": True, "action": "adr", "dry_run": args.dry_run, "adr_id": f"ADR-{num}",
            "created": [path.relative_to(root).as_posix()]}


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Spec-driven development helper (SPEC / DESIGN / ADR).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_new = sub.add_parser("new", help="Create spec.md + design.md for a requirement")
    p_new.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_new.add_argument("title", help="Requirement title")
    p_new.add_argument("--slug", default="", help="Optional ASCII slug for the folder name")
    p_new.add_argument("--dry-run", action="store_true", help="Preview without writing")
    p_adr = sub.add_parser("adr", help="Create the next numbered ADR")
    p_adr.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_adr.add_argument("title", help="Decision title")
    p_adr.add_argument("--slug", default="", help="Optional ASCII slug for the file name")
    p_adr.add_argument("--dry-run", action="store_true", help="Preview without writing")
    args = parser.parse_args()
    try:
        result = cmd_new(args) if args.cmd == "new" else cmd_adr(args)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
