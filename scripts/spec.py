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
import re
import sys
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


def write_new(root: Path, path: Path, content: str, dry_run: bool) -> None:
    assert_safe_write_path(root, path)
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing file: {path.relative_to(root).as_posix()}")
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def cmd_new(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    today = datetime.date.today()
    folder = process_docs_root(root) / "specs" / f"{today.strftime('%Y%m%d')}-{make_slug(args.title, args.slug)}"
    spec_ref = folder.relative_to(root).as_posix()
    if folder.exists():
        raise FileExistsError(f"Spec folder already exists: {spec_ref}")
    ctx = {"TITLE": args.title, "DATE": today.isoformat(), "SPEC_REF": spec_ref}
    created = []
    for tpl, name in (("SPEC.md", "spec.md"), ("DESIGN.md", "design.md")):
        write_new(root, folder / name, render(tpl, ctx), args.dry_run)
        created.append(f"{spec_ref}/{name}")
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
    used = [
        int(m.group(1))
        for p in (adr_dir.iterdir() if adr_dir.is_dir() else [])
        if (m := re.match(r"^ADR-(\d{4})-", p.name))
    ]
    num = f"{(max(used) + 1) if used else 1:04d}"
    path = adr_dir / f"ADR-{num}-{make_slug(args.title, args.slug)}.md"
    ctx = {"TITLE": args.title, "DATE": datetime.date.today().isoformat(), "ADR_ID": f"ADR-{num}"}
    write_new(root, path, render("ADR.md", ctx), args.dry_run)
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
