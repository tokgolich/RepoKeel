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
import uuid
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
TEMPLATES_DIR = SKILL_DIR / "templates"
sys.path.insert(0, str(SCRIPT_DIR))
from _common import assert_local_only, assert_safe_write_path, ensure_utf8_stdio, process_docs_root  # noqa: E402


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


def write_new(root: Path, path: Path, content: str, dry_run: bool) -> None:
    """Create a file that must not exist yet; 'x' mode makes the existence check and creation atomic."""
    assert_safe_write_path(root, path)
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing file: {path.relative_to(root).as_posix()}")
    if not dry_run:
        with path.open("x", encoding="utf-8", newline="\n") as f:
            f.write(content)


def cmd_new(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    today = datetime.date.today()
    docs_root = process_docs_root(root)
    folder = docs_root / "specs" / f"{today.strftime('%Y%m%d')}-{make_slug(args.title, args.slug)}"
    spec_ref = folder.relative_to(root).as_posix()
    assert_local_only(root, docs_root, [folder / "spec.md", folder / "design.md"])
    if folder.exists():
        raise FileExistsError(f"Spec folder already exists: {spec_ref}")
    ctx = {"TITLE": args.title, "DATE": today.isoformat(), "SPEC_REF": spec_ref}
    files = [("SPEC.md", "spec.md"), ("DESIGN.md", "design.md")]
    created = [f"{spec_ref}/{name}" for _, name in files]
    assert_safe_write_path(root, folder / "spec.md")
    if not args.dry_run:
        folder.parent.mkdir(parents=True, exist_ok=True)
        # Build both files in a private staging folder (unique name, created by us), then publish it with a
        # single rename. The final folder never holds a half-written spec, and a failure only ever deletes
        # our own staging folder, never files of another process.
        staging = folder.parent / f".staging-{folder.name}-{uuid.uuid4().hex}"
        assert_safe_write_path(root, staging / "spec.md")
        # The staging copies hold the same private content: they must be protected exactly like the final files
        assert_local_only(root, docs_root, [staging / "spec.md", staging / "design.md"])
        staging.mkdir()
        try:
            for tpl, name in files:
                write_new(root, staging / name, render(tpl, ctx), False)
            if folder.exists() or folder.is_symlink():
                raise FileExistsError(f"Spec folder already exists: {spec_ref}")
            try:
                os.rename(staging, folder)  # fails if a concurrent run published first
            except OSError as exc:
                raise FileExistsError(f"Spec folder already exists: {spec_ref}") from exc
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
    return {
        "ok": True,
        "action": "new",
        "dry_run": args.dry_run,
        "spec_ref": spec_ref,
        "created": created,
        "next": "填写 spec.md 并获用户确认 → 填写 design.md 并获确认 → 拆任务卡（frontmatter 写 spec: " + spec_ref + "）",
    }


ADR_NAME_RE = re.compile(r"^ADR-(\d{4,})-")


def cmd_adr(args: argparse.Namespace) -> dict:
    """Allocate the next ADR number without locks: each number is claimed by atomically creating an empty
    marker directory `.adr-ids/<n>` (mkdir either succeeds for exactly one process or fails), so a paused
    process can never lose its number and no stale-lock recovery is needed. Numbers grow past 9999."""
    root = Path(args.repo).resolve()
    docs_root = process_docs_root(root)
    adr_dir = docs_root / "adr"
    ids_dir = adr_dir / ".adr-ids"
    slug = make_slug(args.title, args.slug)
    assert_safe_write_path(root, ids_dir / "x")

    def used_numbers() -> set[int]:
        nums = {int(m.group(1)) for p in (adr_dir.iterdir() if adr_dir.is_dir() else []) if (m := ADR_NAME_RE.match(p.name))}
        nums |= {int(p.name) for p in (ids_dir.iterdir() if ids_dir.is_dir() else []) if p.name.isdigit()}
        return nums

    def path_for(n: int) -> Path:
        return adr_dir / f"ADR-{n:04d}-{slug}.md"

    n = max(used_numbers(), default=0) + 1
    assert_local_only(root, docs_root, [path_for(n)])
    if not args.dry_run:
        ids_dir.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                (ids_dir / str(n)).mkdir()  # atomic: exactly one process gets number n
                break
            except FileExistsError:
                n += 1
        try:
            assert_local_only(root, docs_root, [path_for(n)])  # re-check the number we actually got
            ctx = {"TITLE": args.title, "DATE": datetime.date.today().isoformat(), "ADR_ID": f"ADR-{n:04d}"}
            write_new(root, path_for(n), render("ADR.md", ctx), False)
        except BaseException:
            try:
                (ids_dir / str(n)).rmdir()  # release only our own number
            except OSError:
                pass
            raise
    return {"ok": True, "action": "adr", "dry_run": args.dry_run, "adr_id": f"ADR-{n:04d}",
            "created": [path_for(n).relative_to(root).as_posix()]}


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
