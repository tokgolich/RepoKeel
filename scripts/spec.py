#!/usr/bin/env python3
"""Spec-driven development helper for RepoKeel (v2.2.5).

Requirement spec -> technical design -> task cards -> implementation, with every artifact in a
deterministic, tool-neutral location:

- `new`: create <docs>/specs/YYYYMMDD-<slug>/{spec.md, design.md} from templates/SPEC.md and DESIGN.md
- `adr`: create <docs>/adr/ADR-NNNN-<slug>.md (next free number) from templates/ADR.md
- `check`: read-only mechanical spec/design consistency check (AC coverage, status order, spec fingerprint)
- `confirm-design`: after the user confirms design.md, mark it confirmed and record the spec fingerprint

<docs> is docs/internal/ in OSS exclude/gitignore mode (process docs stay local), docs/ otherwise.
`new` and `adr` never overwrite existing files; `confirm-design` rewrites only the header lines of the one
design.md it was pointed at (never through a symlink). All writes stay inside the repository.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import stat
import sys
import uuid
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
TEMPLATES_DIR = SKILL_DIR / "templates"
sys.path.insert(0, str(SCRIPT_DIR))
from _common import (  # noqa: E402
    CONFIRM_RESOLVES,
    CONFIRMER_LINE_RE,
    DESIGN_FP_LINE_RE,
    FINGERPRINT_LINE_RE,
    STATUS_LINE_RE,
    UNFILLED_MARK,
    assert_local_only,
    assert_safe_write_path,
    check_spec_consistency,
    design_body_fingerprint,
    ensure_utf8_stdio,
    has_unfilled,
    header_end,
    load_spec_bundle,
    process_docs_root,
    spec_fingerprint,
)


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


def _load_pair(root: Path, spec_ref: str) -> dict:
    b = load_spec_bundle(root, spec_ref)
    if b["error"]:
        raise RuntimeError(b["error"])
    if b["missing"]:
        raise RuntimeError(f"Spec folder {spec_ref} is missing {b['missing']} (run spec.py new first)")
    return b


def cmd_check(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    b = _load_pair(root, args.spec_ref)
    issues = check_spec_consistency(b["files"])
    return {
        "ok": not issues,
        "action": "check",
        "spec_ref": args.spec_ref,
        "issues": issues,
        "fingerprint": spec_fingerprint(b["files"]["spec.md"]),
        "design_fingerprint": design_body_fingerprint(b["files"]["design.md"]),
    }


_EOL_SPLIT_RE = re.compile(r"(\r\n|\n|\r)")
FP_NOTE = "（由 spec.py confirm-design 写入，勿手改）"


def confirm_design_text(
    design: str,
    fingerprint: str,
    by: str,
    date: str,
    design_fp: str | None = None,
) -> str:
    """Rewrite only the header status, confirmer and fingerprint lines of design.md (above the first `## `
    heading); every other byte, including the line endings, is kept. Missing header lines are inserted after
    the anchor line."""
    body_fp = design_fp if design_fp is not None else design_body_fingerprint(design)
    parts = _EOL_SPLIT_RE.split(design)
    lines, eols = parts[0::2], parts[1::2] + [""]
    eol = next((e for e in eols if e), "\n")
    fp_line = f"sha256:{fingerprint}{FP_NOTE}"
    dfp_line = f"sha256:{body_fp}{FP_NOTE}"
    i_status = i_conf = i_fp = i_dfp = None
    for i, line in enumerate(lines[:header_end(lines)]):
        if i_status is None and (m := STATUS_LINE_RE.match(line)):
            lines[i] = line[:m.start(1)] + "已确认" + line[m.end(1):]
            i_status = i
        elif i_conf is None and (m := CONFIRMER_LINE_RE.match(line)):
            lines[i] = line[:m.end()] + f"{by} / {date}"
            i_conf = i
        elif i_fp is None and (m := FINGERPRINT_LINE_RE.match(line)):
            lines[i] = line[:m.start(1)] + fp_line
            i_fp = i
        elif i_dfp is None and (m := DESIGN_FP_LINE_RE.match(line)):
            lines[i] = line[:m.start(1)] + dfp_line
            i_dfp = i
    if i_status is None:
        raise RuntimeError("design.md has no '- **状态**：' line")
    inserts = []
    if i_conf is None:
        inserts.append(f"- **确认人 / 日期**：{by} / {date}")
    if i_fp is None:
        inserts.append(f"- **基于规格指纹**：{fp_line}")
    if inserts:
        at = (i_conf if i_conf is not None else i_status) + 1
        if eols[at - 1] == "":  # the anchor line was the last line without a line ending
            eols[at - 1] = eol
        for k, text in enumerate(inserts):
            lines.insert(at + k, text)
            eols.insert(at + k, eol)
        if i_fp is None:
            i_fp = at + len(inserts) - 1
        elif i_fp >= at:
            i_fp += len(inserts)
        if i_dfp is not None and i_dfp >= at:
            i_dfp += len(inserts)
    if i_dfp is None:
        at = i_fp + 1
        if eols[at - 1] == "":
            eols[at - 1] = eol
        lines.insert(at, f"- **设计正文指纹**：{dfp_line}")
        eols.insert(at, eol)
    return "".join(l + e for l, e in zip(lines, eols))


def cmd_confirm_design(args: argparse.Namespace) -> dict:
    root = Path(args.repo).resolve()
    by = args.by.strip()
    if not by or any(c in by for c in "\r\n") or UNFILLED_MARK in by:
        raise ValueError("--by must be a single non-empty line")
    b = _load_pair(root, args.spec_ref)
    ref = args.spec_ref.strip().rstrip("/")
    rel = f"{ref}/design.md"
    design_path = b["dir"] / "design.md"
    issues: list[dict] = []
    # Write only the design.md that was named: no symlinked spec folder or design file (they could make
    # one confirmation rewrite another requirement's design or any other file in the repository)
    if Path(os.path.normpath(root / ref)) != b["dir"] or design_path.is_symlink():
        issues.append({"code": "design_symlink", "detail": f"{rel} is reached through a symlink; confirm the real file"})
    # One read of design.md feeds every check and the rewrite; the file must be unchanged when it is replaced
    raw = design_path.read_bytes()
    try:
        original = raw.decode("utf-8")
    except UnicodeDecodeError:
        issues.append({"code": "design_encoding", "detail": "design.md is not valid UTF-8"})
        original = ""
    spec = b["files"]["spec.md"]
    pair = {"spec.md": spec, "design.md": original}
    issues += [i for i in check_spec_consistency(pair) if i["code"] not in CONFIRM_RESOLVES]
    if has_unfilled(spec):
        issues.append({"code": "spec_unfilled", "detail": "spec.md still contains fill-in markers"})
    if has_unfilled(original, skip_confirmer=True):
        issues.append({"code": "design_unfilled", "detail": "design.md still contains fill-in markers"})
    if b["too_long"]:
        issues.append({"code": "too_long", "detail": f"{b['too_long']} exceed the embed limit; split the requirement"})
    fp = spec_fingerprint(spec)
    dfp = design_body_fingerprint(original) if original else ""
    if not issues:
        updated = confirm_design_text(original, fp, by, datetime.date.today().isoformat(), design_fp=dfp)
        # Never write a design the check would still reject
        issues += check_spec_consistency({"spec.md": spec, "design.md": updated})
    if not issues and not args.dry_run:
        assert_safe_write_path(root, design_path)
        tmp = design_path.with_name(f".{design_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            # Owner-only from creation, so private content is never readable by others while it is written;
            # then take over the original mode (e.g. keep 0600, or 0644 for a shared design)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(updated.encode("utf-8"))
            os.chmod(tmp, stat.S_IMODE(design_path.stat().st_mode))
            if design_path.is_symlink() or design_path.read_bytes() != raw:
                issues.append({"code": "design_changed", "detail": f"{rel} changed while confirming; run it again"})
            else:
                os.replace(tmp, design_path)
        finally:
            if tmp.exists():
                tmp.unlink()
    if issues:
        return {"ok": False, "action": "confirm-design", "spec_ref": args.spec_ref, "issues": issues,
                "fingerprint": fp, "design_fingerprint": dfp, "changed": []}
    return {"ok": True, "action": "confirm-design", "dry_run": args.dry_run, "spec_ref": args.spec_ref,
            "fingerprint": fp, "design_fingerprint": dfp, "changed": [rel]}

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
    p_chk = sub.add_parser("check", help="Read-only spec/design consistency check")
    p_chk.add_argument("repo", help="Repository directory")
    p_chk.add_argument("spec_ref", help="Spec folder relative to the repo, e.g. docs/internal/specs/20261215-x")
    p_cd = sub.add_parser("confirm-design", help="Mark design.md confirmed and record the spec fingerprint")
    p_cd.add_argument("repo", help="Repository directory")
    p_cd.add_argument("spec_ref", help="Spec folder relative to the repo")
    p_cd.add_argument("--by", default="用户", help="Who confirmed the design (default: 用户)")
    p_cd.add_argument("--dry-run", action="store_true", help="Check and preview without writing")
    args = parser.parse_args()
    handlers = {"new": cmd_new, "adr": cmd_adr, "check": cmd_check, "confirm-design": cmd_confirm_design}
    try:
        result = handlers[args.cmd](args)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
