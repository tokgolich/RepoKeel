#!/usr/bin/env python3
"""Lightweight multi-agent dispatcher for RepoKeel (v2.7.0).

Security & reliability guarantees:
- Data-driven command templates via scripts/agent.py (no per-Agent branching, no shell=True)
- Per-project user consent gate before probing or sending any repository content
- Automatic capability probing in an isolated temporary Git repo before first invocation
- Capability-aware review diff delivery (inline truncated / inline full / 0600 external temp file)
- Validates task card path inside repo, strict task ID format, and real git worktree registration
- Auto-claims or verifies active claim before `work`, and checks post-run changes against `write_scope`
- `review` uses `merge-base` on non-coordination branches (`--base` overrides) and refuses empty diffs
- Read-only verification uses file path + SHA256 content hashes (not just `git status` labels)
- Never interactive (no input()); `work` and `ask` never auto-switch agents
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Sequence
from datetime import date
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
DEFAULT_AGENTS_FILE = SKILL_DIR / "agents.json"
REVIEW_TEMPLATE = SKILL_DIR / "templates" / "REVIEW.md"
DESIGN_REVIEW_TEMPLATE = SKILL_DIR / "templates" / "DESIGN-REVIEW.md"

sys.path.insert(0, str(SCRIPT_DIR))
import agent  # noqa: E402
import claim  # noqa: E402
from _common import (  # noqa: E402
    SPEC_EMBED_LIMIT,
    CardFieldError,
    TerminatedBySignal,
    canonical_agent_name,
    check_spec_consistency,
    clean_scalar,
    ensure_utf8_stdio,
    fence_candidate,
    format_issues,
    has_unfilled,
    infer_coord_ref,
    install_termination_handlers,
    load_spec_bundle,
    main_worktree_root,
    parse_card_field,
    run_process_group,
    split_card,
    validate_task_id,
)

SKIP_HASH_DIRS = {".git", "node_modules", "target", "__pycache__", ".venv", "venv", ".worktrees"}
DIFF_INLINE_TRUNCATE_CHARS = 24_000
ARG_LIMIT_WINDOWS_CHARS = 30_000
ARG_LIMIT_POSIX_BYTES = 100_000
COPY_MAX_FILES = 20_000
COPY_DEFAULT_MAX_MB = 512
COPY_INDEX_MARK = "<index>"
COPY_HEAD_MARK = "HEAD"


def _consent_bypass_enabled() -> bool:
    # Test-only hook: skip per-project consent gate ONLY when REPOKEEL_TEST_CONSENT_ALL=1.
    return os.environ.get("REPOKEEL_TEST_CONSENT_ALL") == "1"


def _normalize_agent_id(raw: str) -> str:
    """Strip multi-instance '#n' suffix from a card owner (e.g. 'codex#1' -> 'codex')."""
    if not raw:
        return ""
    return raw.split("#", 1)[0].strip()


def _agent_vendor(agent_id: str, agents: dict[str, dict[str, Any]]) -> str:
    """Return configured vendor for agent_id (falls back to KNOWN_KIND_TEMPLATES)."""
    aid = _normalize_agent_id(agent_id)
    if not aid:
        return ""
    cfg = agents.get(aid)
    if cfg is not None:
        try:
            resolved = agent.resolve_template(cfg)
            vendor = resolved.get("vendor")
            if isinstance(vendor, str) and vendor:
                return vendor
        except ValueError:
            vendor = cfg.get("vendor")
            if isinstance(vendor, str) and vendor:
                return vendor
    known = agent.KNOWN_KIND_TEMPLATES.get(aid)
    if known and isinstance(known.get("vendor"), str):
        return known["vendor"]
    return ""


def _probe_summary(probe_res: dict[str, Any]) -> dict[str, Any]:
    rec = probe_res.get("probe") or {}
    summary: dict[str, Any] = {
        "ran": not bool(probe_res.get("cached", False)),
        "cached": bool(probe_res.get("cached", False)),
        "ok": bool(probe_res.get("ok")),
        "readonly_ok": rec.get("readonly_ok"),
        "write_ok": rec.get("write_ok"),
        "can_read_files": rec.get("can_read_files"),
        "can_run_commands": rec.get("can_run_commands"),
        "can_read_external": rec.get("can_read_external"),
    }
    if "mutations" in rec:
        summary["mutations"] = rec.get("mutations") or []
        summary["mutations_truncated"] = bool(rec.get("mutations_truncated"))
    if probe_res.get("reason"):
        summary["reason"] = probe_res["reason"]
    if probe_res.get("error"):
        summary["error"] = probe_res["error"]
    return summary


def build_alternatives(
    repo: Path,
    agents: dict[str, dict[str, Any]],
    state: dict[str, Any],
    *,
    exclude: set[str] | None = None,
    implementer: str = "",
    readonly: bool = True,
) -> list[dict[str, Any]]:
    """Build ranked replacement agent candidates per design section 1.5 (Q2):
    1. Consented in this project AND different vendor from implementer
    2. Consented in this project
    3. Installed locally, not yet consented (requires asking the user)
    Within each tier, project-selected agents (preferred reviewer, fallback order) rank first.
    """
    excluded = set(exclude or ())
    proj = agent.get_project_state(repo, state=state)
    consented = set(proj["consented"])
    preferred = proj.get("reviewer") or ""
    fallback_order = list(proj.get("fallback", []))
    impl_vendor = _agent_vendor(implementer, agents)

    ranked: list[tuple[tuple[int, int, int, int, str], dict[str, Any]]] = []
    for aid, cfg in agents.items():
        if aid in excluded:
            continue
        binary = agent.find_binary(cfg)
        if not binary:
            continue
        try:
            resolved = agent.resolve_template(cfg)
        except ValueError:
            continue
        if not readonly and resolved.get("readonly_args") is not None and resolved.get("write_args") is None:
            continue
        probe = agent.get_valid_probe(state, aid, cfg, binary)
        if readonly and agent.get_readonly_taint(state, aid, cfg):
            continue
        if probe is not None:
            if readonly and probe.get("readonly_ok") is False:
                continue
            if not readonly and probe.get("write_ok") is False:
                continue
        vendor = str(resolved.get("vendor") or "")
        is_cons = aid in consented
        diff_vendor = bool(impl_vendor and vendor and vendor.lower() != impl_vendor.lower())
        if is_cons and diff_vendor:
            tier = 0
        elif is_cons:
            tier = 1
        else:
            tier = 2
        pref_rank = 0 if aid == preferred else 1
        fb_rank = fallback_order.index(aid) if aid in fallback_order else len(fallback_order)
        vendor_tie = 0 if diff_vendor else 1
        sort_key = (tier, pref_rank, fb_rank, vendor_tie, aid)
        ranked.append((
            sort_key,
            {
                "id": aid,
                "name": cfg.get("name", aid),
                "vendor": vendor,
                "consented": is_cons,
                "different_vendor": diff_vendor,
                "preferred": aid == preferred,
                "needs_consent": not is_cons,
                "probed": probe is not None,
                "binary": binary,
            },
        ))

    ranked.sort(key=lambda item: item[0])
    return [item[1] for item in ranked]


def _failure_result(
    agent_id: str,
    cwd: Path,
    reason: str,
    detail: str,
    *,
    alternatives: list[dict[str, Any]],
    returncode: int | None = None,
    stdout: str = "",
    stderr: str = "",
    readonly_violation: bool = False,
    mutated_files: list[str] | None = None,
    probe: dict[str, Any] | None = None,
    diff_delivery: str | None = None,
) -> dict[str, Any]:
    res: dict[str, Any] = {
        "ok": False,
        "agent": agent_id,
        "cwd": str(cwd),
        "returncode": returncode,
        "readonly_violation": readonly_violation,
        "mutated_files": (mutated_files or [])[:20],
        "stdout": stdout,
        "stderr": stderr,
        "failure": {"reason": reason, "detail": detail},
        "alternatives": alternatives,
    }
    if probe is not None:
        res["probe"] = probe
    if diff_delivery is not None:
        res["diff_delivery"] = diff_delivery
    return res


class IsolationError(RuntimeError):
    """The read-only copy could not be built; the agent must not run anywhere else instead."""

    def __init__(self, reason: str, detail: str, info: dict[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.info = info or {}


def _git_text(cwd: Path, *args: str) -> str | None:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.stdout.strip() if proc.returncode == 0 else None


def _git_bytes(cwd: Path, *args: str) -> bytes | None:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def _abs_git_path(cwd: Path, raw: str | None) -> Path | None:
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else (cwd / path).resolve()


_ALLOWED_ENV_NAMES = frozenset({".env.example", ".env.sample", ".env.template"})
_SSH_KEY_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")


def _is_abs_or_drive_path(raw: str) -> bool:
    return (
        raw.startswith(("/", "\\"))
        or (len(raw) >= 2 and raw[1] == ":")
        or Path(raw).is_absolute()
        or PureWindowsPath(raw).is_absolute()
    )


def _is_symlink_or_junction(path: Path) -> bool:
    return path.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def _is_sensitive_filename(name: str) -> bool:
    """Return True for common credential and private-key basenames (case-insensitive)."""
    low = name.lower()
    if low == ".env" or low.startswith(".env."):
        return low not in _ALLOWED_ENV_NAMES
    if low.endswith((".pem", ".key")):
        return True
    if low.startswith(_SSH_KEY_PREFIXES):
        return not low.endswith(".pub")
    return False


def _has_symlink_component(root: Path, parts: tuple[str, ...]) -> bool:
    cur = root
    for part in parts:
        cur = cur / part
        if _is_symlink_or_junction(cur):
            return True
    return False


def _git_ls_files(src: Path, *pathspecs: str) -> tuple[list[str], list[str]]:
    extra = ("--", *pathspecs) if pathspecs else ()
    staged = _git_bytes(src, "ls-files", "-z", "--stage", *extra)
    others = _git_bytes(src, "ls-files", "-z", "--others", "--exclude-standard", *extra)
    if staged is None or others is None:
        raise IsolationError("isolation_failed", f"Could not list files in '{src}' with git ls-files.")
    seen: set[str] = set()
    paths: list[str] = []
    submodules: list[str] = []
    for entry in staged.split(b"\0"):
        if not entry:
            continue
        meta, _, raw_path = entry.partition(b"\t")
        rel = raw_path.decode("utf-8", errors="surrogateescape")
        if rel in seen:
            continue  # conflicted paths appear once per stage
        seen.add(rel)
        if meta.startswith(b"160000"):
            submodules.append(rel)
        else:
            paths.append(rel)
    for raw_path in others.split(b"\0"):
        rel = raw_path.decode("utf-8", errors="surrogateescape")
        if rel and rel not in seen:
            seen.add(rel)
            paths.append(rel)
    return paths, submodules


def _validate_only_entry(src_res: Path, raw: Any) -> tuple[str, Path, os.stat_result]:
    if not isinstance(raw, str) or not raw or not raw.strip():
        raise IsolationError("isolation_failed", "Invalid --only path: provide a non-empty relative path.")
    if "\x00" in raw:
        raise IsolationError("isolation_failed", f"Invalid --only path {raw!r}: NUL byte is not allowed.")
    if "\\" in raw:
        raise IsolationError(
            "isolation_failed",
            f"Invalid --only path {raw!r}: backslashes are not allowed; use '/' separators.",
        )
    if _is_abs_or_drive_path(raw):
        raise IsolationError(
            "isolation_failed",
            f"Invalid --only path {raw!r}: absolute paths, UNC paths, and drive prefixes are not allowed.",
        )
    posix = PurePosixPath(raw)
    if posix.anchor or not posix.parts:
        raise IsolationError(
            "isolation_failed",
            f"Invalid --only path {raw!r}: provide a relative file or subdirectory path inside the repository.",
        )
    for part in posix.parts:
        if part == "..":
            raise IsolationError("isolation_failed", f"Invalid --only path {raw!r}: '..' is not allowed.")
        if part.lower() == ".git":
            raise IsolationError("isolation_failed", f"Invalid --only path {raw!r}: '.git' paths are not allowed.")

    cur = src_res
    for part in posix.parts:
        cur = cur / part
        try:
            is_link = _is_symlink_or_junction(cur)
        except OSError as exc:
            raise IsolationError("isolation_failed", f"Invalid --only path {raw!r}: {exc}") from exc
        if is_link:
            link_rel = cur.relative_to(src_res).as_posix()
            raise IsolationError(
                "isolation_failed",
                f"--only does not accept symlinks ({link_rel!r} via {raw!r}); pass a regular file or directory path.",
            )

    try:
        st = os.lstat(cur)
    except FileNotFoundError:
        raise IsolationError("isolation_failed", f"--only path does not exist: {raw!r}.") from None
    except OSError as exc:
        raise IsolationError("isolation_failed", f"Cannot access --only path {raw!r}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise IsolationError(
            "isolation_failed",
            f"--only does not accept symlinks ({raw!r}); pass a regular file or directory path.",
        )

    try:
        target_res = cur.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise IsolationError("isolation_failed", f"Cannot resolve --only path {raw!r}: {exc}") from exc
    if not target_res.is_relative_to(src_res):
        raise IsolationError("isolation_failed", f"--only path escapes the repository: {raw!r}.")
    return posix.as_posix(), cur, st


def _subset_listing(
    src_res: Path,
    only: Sequence[str],
    *,
    max_files: int = COPY_MAX_FILES,
) -> tuple[list[str], list[str], list[str]]:
    """Resolve explicit `--only` paths to (sorted_files, skipped_submodules, skipped_links)."""
    is_git: bool | None = None
    selected: set[str] = set()
    submodules: dict[str, None] = {}
    skipped_links: dict[str, None] = {}

    for raw in only:
        rel_norm, target, st = _validate_only_entry(src_res, raw)
        if stat.S_ISREG(st.st_mode):
            if _is_sensitive_filename(target.name):
                raise IsolationError(
                    "isolation_failed",
                    f"Refusing sensitive credential/key file in --only: {rel_norm!r}.",
                )
            selected.add(rel_norm)
            continue
        if not stat.S_ISDIR(st.st_mode):
            raise IsolationError(
                "isolation_failed",
                f"--only path must be a regular file or directory: {raw!r}.",
            )

        if is_git is None:
            is_git = _git_text(src_res, "rev-parse", "--is-inside-work-tree") == "true"

        found_in_dir = 0
        if is_git:
            try:
                chk = subprocess.run(
                    ["git", "check-ignore", "-q", "--", rel_norm],
                    cwd=str(src_res),
                    capture_output=True,
                )
            except OSError as exc:
                raise IsolationError(
                    "isolation_failed",
                    f"Could not check Git ignore status for {rel_norm!r}: {exc}",
                ) from exc
            if chk.returncode == 0:
                raise IsolationError(
                    "isolation_failed",
                    (
                        f"--only directory {rel_norm!r} is ignored by Git; refusing directory expansion to avoid "
                        "copying sensitive files. Pass ignored files individually with repeated --only flags."
                    ),
                )
            if chk.returncode != 1:
                err = chk.stderr.decode("utf-8", errors="replace").strip()
                raise IsolationError(
                    "isolation_failed",
                    f"Could not check Git ignore status for {rel_norm!r}: {err or f'exit code {chk.returncode}'}.",
                )

            raw_paths, raw_subs = _git_ls_files(src_res, f":(literal){rel_norm}")
            for sub in raw_subs:
                submodules[sub] = None
            for rel_file in raw_paths:
                fposix = PurePosixPath(rel_file)
                fparts = fposix.parts
                if not fparts or any(p.lower() == ".git" for p in fparts):
                    continue
                rel_clean = fposix.as_posix()
                fp = src_res.joinpath(*fparts)
                try:
                    if _has_symlink_component(src_res, fparts):
                        skipped_links[rel_clean] = None
                        continue
                    fst = os.lstat(fp)
                except FileNotFoundError:
                    continue  # tracked/staged file deleted from the working tree
                except OSError as exc:
                    raise IsolationError(
                        "isolation_failed",
                        f"Cannot access {rel_clean!r} under {rel_norm!r}: {exc}",
                    ) from exc
                if stat.S_ISLNK(fst.st_mode):
                    skipped_links[rel_clean] = None
                    continue
                if not stat.S_ISREG(fst.st_mode):
                    continue
                try:
                    fp_res = fp.resolve(strict=False)
                except (OSError, RuntimeError) as exc:
                    raise IsolationError("isolation_failed", f"Cannot resolve {rel_clean!r}: {exc}") from exc
                if not fp_res.is_relative_to(src_res):
                    raise IsolationError("isolation_failed", f"Path {rel_clean!r} under --only escapes the repository.")
                if _is_sensitive_filename(fparts[-1]):
                    raise IsolationError(
                        "isolation_failed",
                        f"Refusing sensitive credential/key file {rel_clean!r} inside --only directory {rel_norm!r}.",
                    )
                selected.add(rel_clean)
                found_in_dir += 1
                if len(selected) > max_files:
                    break
            if found_in_dir == 0:
                raise IsolationError(
                    "isolation_failed",
                    (
                        f"--only directory {rel_norm!r} contains no unignored files; "
                        "pass ignored files individually with repeated --only flags if needed."
                    ),
                )
        else:
            overflow = False
            for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
                base = Path(dirpath)
                kept_dirs: list[str] = []
                for d in sorted(dirnames):
                    if d.lower() == ".git":
                        continue
                    dp = base / d
                    if _is_symlink_or_junction(dp):
                        skipped_links[dp.relative_to(src_res).as_posix()] = None
                        continue
                    kept_dirs.append(d)
                dirnames[:] = kept_dirs
                for fn in sorted(filenames):
                    fp = base / fn
                    rel_clean = fp.relative_to(src_res).as_posix()
                    if _is_symlink_or_junction(fp):
                        skipped_links[rel_clean] = None
                        continue
                    try:
                        fst = os.lstat(fp)
                    except OSError as exc:
                        raise IsolationError(
                            "isolation_failed",
                            f"Cannot access {rel_clean!r} under {rel_norm!r}: {exc}",
                        ) from exc
                    if stat.S_ISLNK(fst.st_mode):
                        skipped_links[rel_clean] = None
                        continue
                    if not stat.S_ISREG(fst.st_mode):
                        continue
                    try:
                        fp_res = fp.resolve(strict=False)
                    except (OSError, RuntimeError) as exc:
                        raise IsolationError("isolation_failed", f"Cannot resolve {rel_clean!r}: {exc}") from exc
                    if not fp_res.is_relative_to(src_res):
                        raise IsolationError("isolation_failed", f"Path {rel_clean!r} under --only escapes the repository.")
                    if _is_sensitive_filename(fn):
                        raise IsolationError(
                            "isolation_failed",
                            f"Refusing sensitive credential/key file {rel_clean!r} inside --only directory {rel_norm!r}.",
                        )
                    selected.add(rel_clean)
                    found_in_dir += 1
                    if len(selected) > max_files:
                        overflow = True
                        break
                if overflow:
                    break
            if found_in_dir == 0:
                raise IsolationError(
                    "isolation_failed",
                    f"--only directory {rel_norm!r} contains no regular files.",
                )

    return sorted(selected), list(submodules), list(skipped_links)


def _safe_readonly_symlink_target(src_res: Path, copy_dir_res: Path, path: Path, dest: Path) -> str | None:
    """Return the raw symlink target if it stays inside both `src_res` and `copy_dir_res`, else None."""
    try:
        target_raw = os.readlink(path)
    except OSError:
        return None
    if not target_raw or _is_abs_or_drive_path(target_raw):
        return None
    try:
        dest_target = (dest.parent.resolve() / target_raw).resolve(strict=False)
        src_target = path.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if not dest_target.is_relative_to(copy_dir_res) or not src_target.is_relative_to(src_res):
        return None
    return target_raw


def _copy_listing(src: Path) -> tuple[bool, list[str], list[str]]:
    """Return (is_git, paths_to_copy, skipped_submodules). Ignored files are never listed."""
    if _git_text(src, "rev-parse", "--is-inside-work-tree") != "true":
        paths: list[str] = []
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = sorted(d for d in dirnames if d != ".git")
            for fn in sorted(filenames):
                paths.append((Path(dirpath) / fn).relative_to(src).as_posix())
            if len(paths) > COPY_MAX_FILES:
                break
        return False, paths, []
    paths, submodules = _git_ls_files(src)
    return True, paths, submodules


def create_readonly_copy(
    src: Path,
    *,
    max_bytes: int,
    max_files: int = COPY_MAX_FILES,
    only: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Copy the working tree at `src` into a disposable repository outside every repo (design section 1.1).

    The copy has its own refs, index and HEAD; only the object store is shared, through `alternates`, so
    writes the agent makes (files, index, commits, branches) stay in the copy. When `only` is non-empty,
    only the validated subset of regular files is copied into a plain directory with no `.git` or
    `alternates`. Files are copied, never hard-linked: an in-place write to a hard link would change the
    user's file.
    """
    if isinstance(only, (str, bytes, os.PathLike)):
        raise IsolationError("isolation_failed", "Invalid --only value: expected a sequence of relative paths.")
    src = src.resolve()
    subset = bool(only)
    if subset:
        assert only is not None
        is_git = False
        paths, submodules, pre_skipped_links = _subset_listing(src, only, max_files=max_files)
    else:
        is_git, paths, submodules = _copy_listing(src)
        pre_skipped_links = []
    files: list[tuple[str, Path]] = []
    total = 0
    for rel in paths:
        path = src / rel
        if subset:
            if _is_symlink_or_junction(path):
                raise IsolationError(
                    "isolation_failed",
                    f"--only does not accept symlinks ({rel!r}); pass a regular file or directory path.",
                )
            if path.is_file():
                files.append((rel, path))
                try:
                    total += os.lstat(path).st_size
                except OSError:
                    pass
            continue
        if path.is_symlink() or path.is_file():
            files.append((rel, path))
            if not path.is_symlink():
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    if len(files) > max_files or total > max_bytes:
        raise IsolationError(
            "isolation_too_large",
            (
                f"Working tree too large to copy for a read-only call: {len(files)} files, {total} bytes "
                f"(limits: {max_files} files, {max_bytes} bytes). The agent was not run; raise the limit "
                "with --max-copy-mb after the user agrees."
            ),
            {"files": len(files), "bytes": total},
        )
    if subset and not files:
        raise IsolationError("isolation_failed", "No regular files remained to copy for --only.")

    repo_res = src
    main_res = (main_worktree_root(src) or src).resolve()
    tmp_root = Path(tempfile.gettempdir()).resolve()
    if tmp_root.is_relative_to(repo_res) or tmp_root.is_relative_to(main_res):
        raise IsolationError("isolation_failed", f"Temporary directory '{tmp_root}' lies inside the repository.")

    holder = Path(tempfile.mkdtemp(prefix="repokeel-ro-"))
    copy_dir = holder / "repo"
    info: dict[str, Any] = {
        "copy": True,
        "path": str(copy_dir),
        "holder": str(holder),
        "git": is_git,
        "files": len(files),
        "bytes": total,
        "skipped_submodules": submodules,
        "skipped_links": list(pre_skipped_links),
    }
    if subset:
        info["subset"] = True
        info["selected_files"] = [rel for rel, _ in files]
    try:
        copy_dir.mkdir()
        copy_dir_res = copy_dir.resolve()
        if is_git:
            common = _abs_git_path(src, _git_text(src, "rev-parse", "--git-common-dir"))
            index = _abs_git_path(src, _git_text(src, "rev-parse", "--git-path", "index"))
            if common is None:
                raise IsolationError("isolation_failed", f"Could not locate the Git directory of '{src}'.")
            if subprocess.run(["git", "init", "-q", str(copy_dir)], capture_output=True).returncode != 0:
                raise IsolationError("isolation_failed", "git init failed for the read-only copy.")
            git_dir = copy_dir / ".git"
            (git_dir / "objects" / "info").mkdir(parents=True, exist_ok=True)
            # Git reads these files literally: text mode on Windows would add "\r" and break the object path.
            (git_dir / "objects" / "info" / "alternates").write_bytes(((common / "objects").as_posix() + "\n").encode("utf-8"))
            if (common / "refs").is_dir():
                shutil.rmtree(git_dir / "refs", ignore_errors=True)
                shutil.copytree(common / "refs", git_dir / "refs", symlinks=True)
            for name in ("packed-refs", "shallow"):
                if (common / name).is_file():
                    shutil.copy2(common / name, git_dir / name)
            head_ref = _git_text(src, "symbolic-ref", "-q", "HEAD")
            head_sha = _git_text(src, "rev-parse", "--verify", "-q", "HEAD")
            if head_ref:  # branches of linked worktrees live in the shared refs copied above
                (git_dir / "HEAD").write_bytes(f"ref: {head_ref}\n".encode("utf-8"))
            elif head_sha:
                (git_dir / "HEAD").write_bytes(f"{head_sha}\n".encode("utf-8"))
            if index is not None and index.is_file():
                shutil.copy2(index, git_dir / "index")
        for rel, path in files:
            dest = copy_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if subset:
                if _is_symlink_or_junction(path):
                    raise IsolationError(
                        "isolation_failed",
                        f"--only does not accept symlinks ({rel!r}); pass a regular file or directory path.",
                    )
                shutil.copy2(path, dest)
                continue
            if path.is_symlink():
                target_raw = _safe_readonly_symlink_target(src, copy_dir_res, path, dest)
                if target_raw is None:
                    info["skipped_links"].append(rel)
                    continue
                try:
                    os.symlink(target_raw, dest)
                except OSError:
                    info["skipped_links"].append(rel)
                continue
            shutil.copy2(path, dest)
    except IsolationError:
        remove_readonly_copy(info)
        raise
    except (OSError, shutil.Error) as exc:
        remove_readonly_copy(info)
        raise IsolationError("isolation_failed", f"Could not build the read-only copy: {exc}") from exc
    except BaseException:
        remove_readonly_copy(info)
        raise
    return info


def remove_readonly_copy(info: dict[str, Any]) -> None:
    holder = Path(str(info.get("holder") or ""))
    if not info.get("holder"):
        return
    agent._rmtree_force(holder)
    info["removed"] = not holder.exists()
    if not info["removed"]:
        info["leftover"] = str(holder)


def public_isolation(info: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in info.items() if k != "holder"}
    out.setdefault("removed", False)
    out["user_repo_untouched"] = True
    return out


def _copy_state(copy_dir: Path, is_git: bool) -> dict[str, str]:
    """Hash every file in the copy (no file cap: the copy holds only what was copied) plus index and HEAD."""
    state = snapshot_tree_hashes(copy_dir, max_files=10**9, skip_dirs={".git"})
    if is_git:
        # Compare staged entries, not index bytes: `git status` legitimately rewrites cached stat data.
        entries = _git_bytes(copy_dir, "ls-files", "-z", "--stage")
        state[COPY_INDEX_MARK] = hashlib.sha256(entries).hexdigest() if entries is not None else "unreadable"
        head_file = copy_dir / ".git" / "HEAD"
        head_txt = head_file.read_text(encoding="utf-8", errors="replace") if head_file.is_file() else ""
        state[COPY_HEAD_MARK] = head_txt + "|" + (_git_text(copy_dir, "rev-parse", "--verify", "-q", "HEAD") or "")
    return state


def _describe_copy_changes(before: dict[str, str], after: dict[str, str]) -> list[dict[str, str]]:
    """Name each change in the copy the way probe mutations are named."""
    changes: list[dict[str, str]] = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) == after.get(key):
            continue
        if key == COPY_HEAD_MARK:
            kind = "moved"
        elif key == COPY_INDEX_MARK:
            kind = "modified"
        elif key not in before:
            kind = "added"
        elif key not in after:
            kind = "removed"
        else:
            kind = "modified"
        changes.append({"path": key, "change": kind})
    return changes


def snapshot_tree_hashes(repo: Path, max_files: int = 2000, skip_dirs: set[str] | None = None) -> dict[str, str]:
    """Hash working-tree files so read-only checks catch re-edits of already-modified or ignored files."""
    hashes: dict[str, str] = {}
    count = 0
    skipped = SKIP_HASH_DIRS if skip_dirs is None else skip_dirs
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(d for d in dirnames if d not in skipped)
        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            if fp.is_symlink():
                hashes[fp.relative_to(repo).as_posix()] = f"symlink:{os.readlink(fp)}"
                continue
            try:
                h = hashlib.sha256(fp.read_bytes()).hexdigest()
            except OSError:
                h = "unreadable"
            hashes[fp.relative_to(repo).as_posix()] = h
            count += 1
            if count >= max_files:
                return hashes
    return hashes


def parse_card(card_path: Path) -> dict:
    txt = card_path.read_text(encoding="utf-8", errors="ignore")
    meta: dict[str, object] = {"scopes": [], "body": txt}
    try:
        parts = split_card(txt, card_path.name)  # same extractor and key rules as validate.py / claim.py
    except CardFieldError as exc:
        raise RuntimeError(str(exc)) from exc
    if parts is None:
        return meta
    fm, body = parts
    meta["body"] = body.strip()
    in_scope = False
    scopes: list[str] = []
    for line in fm.splitlines():
        m_in = re.match(r"^write_scope\s*:\s*\[(.*?)\]", line)
        if m_in:
            scopes.extend(x.strip().strip("'\"").rstrip("/") for x in m_in.group(1).split(",") if x.strip())
            in_scope = False
            continue
        if re.match(r"^write_scope\s*:", line):
            in_scope = True
            continue
        if in_scope:
            m_it = re.match(r"^\s+-\s+(.+)", line)
            if m_it:
                item = clean_scalar(m_it.group(1)).rstrip("/")
                if item:  # a comment-only item must never become an empty (match-everything) scope
                    scopes.append(item)
                continue
            elif line.strip() and not line.startswith(" "):
                in_scope = False
        if ":" in line and not line.startswith(" ") and not line.startswith("-"):
            k, v = line.split(":", 1)
            meta[k.strip()] = clean_scalar(v)
    meta["scopes"] = scopes
    return meta


def consistency_note(issues: list[dict[str, str]]) -> str:
    """Mechanical spec/design check result as shown to reviewers (spec.py check)."""
    if not issues:
        return "【设计与规格机械检查】通过（AC 覆盖、状态顺序、规格指纹均无问题）。\n"
    return "【设计与规格机械检查】未通过：\n" + "".join(f"- {i['code']}：{i['detail']}\n" for i in issues)


def _load_spec_for_brief(repo: Path, spec_ref: str) -> dict:
    b = load_spec_bundle(repo, spec_ref)
    if b["error"]:
        raise RuntimeError(f"Task card spec is invalid: {b['error']}")
    if b["missing"]:
        raise RuntimeError(f"Spec folder {spec_ref} is missing {b['missing']} (run spec.py new first)")
    if b["too_long"]:
        raise RuntimeError(
            f"Spec files {b['too_long']} under {spec_ref} exceed {SPEC_EMBED_LIMIT} characters; "
            "split the requirement instead of sending a truncated spec"
        )
    return b


def _embedded_spec(spec_ref: str, files: dict[str, str]) -> str:
    return "".join(f"--- {spec_ref}/{name} ---\n{txt}\n" for name, txt in files.items())


def spec_brief(repo: Path, spec_ref: str, for_review: bool) -> str:
    """Embed spec.md / design.md into a brief. Specs may live in ignored docs/internal/ that a fresh
    worktree does not contain, so the content is inlined. Missing or unfilled specs, and (for work) a
    design that fails the mechanical consistency check, block dispatch; a review still runs and is told
    the check result."""
    b = _load_spec_for_brief(repo, spec_ref)
    issues = check_spec_consistency(b["files"])
    if not for_review and (b["unfilled"] or issues):
        # Report every problem in one refusal: fill-in markers and all consistency issues
        problems = []
        if b["unfilled"]:
            problems.append(f"Spec not ready: {b['unfilled']} still contain '[待填写' markers")
        if issues:
            problems.append(f"Spec/design inconsistent: {format_issues(issues)}")
        raise RuntimeError(
            f"{'; '.join(problems)} (under {spec_ref}). Finish the spec/design and run "
            f"`spec.py confirm-design <repo> {spec_ref}` after the user confirms the design"
        )
    head = (
        "【关联规格】请逐条对照 spec.md 的验收标准（AC-1、AC-2…）审查，并为每条 AC 给出「满足 / 不满足 / 无法验证」及依据。\n"
        "并对照 spec.md 的「防护边界」判断问题是否阻断：落在「不防」或超出承诺范围的问题单列为「边界外（登记为已知限制）」，不阻断合并。\n"
        "并核对 design.md 是否偏离 spec.md：设计本身违背验收标准、越出「不做」或突破「防护边界」的问题，单列为「设计偏离规格」，"
        "与「代码偏离设计」分开；由此导致的 AC 不满足照常分级。\n"
        + consistency_note(issues)
        if for_review
        else "【关联规格】实现必须满足 spec.md 的每条验收标准（AC），按 design.md 的方案与接口实现；"
        "如发现规格或设计有问题，停下来回报，不要自行改动规格。\n"
    )
    return head + _embedded_spec(spec_ref, b["files"])


def design_review_prompt(workdir: Path, repo: Path, spec_ref: str, rubric: str) -> str:
    """Read-only semantic review of design.md against spec.md (`review --spec`, no diff)."""
    b = _load_spec_for_brief(repo, spec_ref)
    if has_unfilled(b["files"]["spec.md"]) or has_unfilled(b["files"]["design.md"], skip_confirmer=True):
        raise RuntimeError(
            f"Spec not ready: {spec_ref} still contains '[待填写' markers; finish spec.md / design.md before a design review"
        )
    return (
        "【RepoKeel 设计审查｜只读】严禁修改任何文件、严禁执行 git commit；只审查技术设计是否忠实于需求规格，不审查代码。\n"
        f"工作目录：{workdir}\n"
        f"规格目录：`{spec_ref}`（内容已内嵌如下，无需在工作目录中查找）\n"
        + consistency_note(check_spec_consistency(b["files"]))
        + "\n"
        + _embedded_spec(spec_ref, b["files"])
        + f"\n请严格按以下设计审查规范输出结论：\n{rubric}\n"
    )


def card_spec_ref(card_path: Path) -> str:
    try:
        return parse_card_field(card_path, "spec")
    except CardFieldError as exc:
        raise RuntimeError(str(exc)) from exc


def _review_card_and_owner(repo: Path, card: str) -> tuple[str, str]:
    """Resolve authoritative task card + spec section and return (brief_note, card_owner).

    OSS mode ignores tasks/ and docs/internal/, so a task worktree usually lacks the card and its spec and
    they are read from the main (coordination) checkout. When both checkouts hold a copy, they must agree
    (same `spec:` ref, identical spec files): a stale copy must never drop or alter the AC check.
    A requested card that exists nowhere is an error, never silently skipped.
    """
    main_root = main_worktree_root(repo) or repo
    # Normalise the card path by the registered worktree that owns it (longest match), so that e.g.
    # '.worktrees/T001/tasks/T001.md' given from the main checkout is compared with 'tasks/T001.md'
    raw = Path(card)
    abs_card = (raw if raw.is_absolute() else repo / raw).resolve()
    candidates = list(dict.fromkeys([main_root, repo, *get_registered_worktrees(repo).keys()]))
    # Match by filesystem identity, deepest directory first: on case-insensitive filesystems
    # '.worktrees/t001' and the registered '.worktrees/T001' are the same directory
    owner: Path | None = None
    rel: Path | None = None
    for parent in abs_card.parents:
        if not parent.is_dir():
            continue
        hit = next((r for r in candidates if r.is_dir() and os.path.samefile(parent, r)), None)
        if hit is not None:
            owner, rel = hit, abs_card.relative_to(parent)
            break
    if owner is None or rel is None:
        raise RuntimeError(f"Task card must reside inside the repository: {card}")
    roots = list(dict.fromkeys([main_root, repo, owner]))
    found: dict[Path, Path] = {}
    for root in roots:
        cp = (root / rel).resolve()
        if not cp.is_relative_to(root):
            raise RuntimeError(f"Task card must reside inside repo: {cp}")
        if cp.is_file():
            found[root] = cp
    if not found:
        raise FileNotFoundError(f"Task card not found: {rel.as_posix()} (looked in {', '.join(str(r) for r in roots)})")
    refs = {root: card_spec_ref(cp) for root, cp in found.items()}
    if len(set(refs.values())) > 1:
        raise RuntimeError(
            f"Task card {rel.as_posix()} disagrees between checkouts on spec: "
            + "; ".join(f"{r}: '{v}'" for r, v in refs.items())
            + " (sync the card from the main checkout before reviewing)"
        )
    card_root = next(r for r in roots if r in found)  # main checkout first: it is the authority
    cp = found[card_root]
    try:
        card_owner = parse_card_field(cp, "owner")
    except CardFieldError as exc:
        raise RuntimeError(str(exc)) from exc
    origin = "" if card_root == repo else (f"，读取自主工作区 {card_root}" if card_root == main_root else f"，读取自 {card_root}")
    note = f"\n关联任务卡（{rel.as_posix()}{origin}）：\n{cp.read_text(encoding='utf-8', errors='ignore')[:4000]}\n"
    spec_ref = refs[card_root]
    if spec_ref:
        if card_root == main_root and not (main_root / spec_ref).is_dir():
            # The official card lives in the main checkout: its spec must too; never fall back to a copy
            raise FileNotFoundError(f"Spec {spec_ref} referenced by {rel.as_posix()} is missing in the main checkout {main_root}")
        holders = [r for r in roots if (r / spec_ref).is_dir()]
        if len(holders) > 1:
            base = load_spec_bundle(holders[0], spec_ref)
            for other in holders[1:]:
                ob = load_spec_bundle(other, spec_ref)
                if ob["files"] != base["files"] or ob["error"] or base["error"]:
                    raise RuntimeError(
                        f"Spec {spec_ref} differs between {holders[0]} and {other}; "
                        "sync it from the main checkout before reviewing"
                    )
        spec_root = holders[0] if holders else card_root
        note += "\n" + spec_brief(spec_root, spec_ref, for_review=True)
    return note, card_owner


def review_card_and_spec(repo: Path, card: str) -> str:
    note, _ = _review_card_and_owner(repo, card)
    return note


_HANDOFF_LOG_RE = re.compile(r"^handoff/\d{4}-\d{2}-\d{2}-([^/]+)\.md$")


def path_in_scopes(rel_path: str, scopes: list[str], *, card_rel: str = "", worker: str = "") -> bool:
    # Git porcelain / diff -z always emits '/' as path separator; do NOT rewrite '\\' in rel_path,
    # otherwise a POSIX root filename like 'scripts\\x.py' could masquerade as 'scripts/x.py'.
    norm = rel_path.removeprefix("./")
    if card_rel and norm == card_rel.replace("\\", "/").removeprefix("./"):
        return True
    if worker:
        m = _HANDOFF_LOG_RE.match(norm)
        if m and canonical_agent_name(m.group(1)) == canonical_agent_name(worker):
            return True
    if not scopes:
        return False
    for s in scopes:
        sn = s.replace("\\", "/").removeprefix("./").rstrip("/")
        if norm == sn or norm.startswith(sn + "/"):
            return True
    return False


def _worktree_file_sig(work_dir: Path, rel_path: str) -> str:
    target = work_dir / rel_path
    try:
        st = target.lstat()
    except OSError:
        return "missing"
    if stat.S_ISLNK(st.st_mode):
        try:
            return f"symlink:{os.readlink(target)}"
        except OSError:
            return "symlink:unreadable"
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    try:
        h = hashlib.sha256()
        with target.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return f"file:{h.hexdigest()}"
    except OSError:
        return "file:unreadable"


def _status_entries(work_dir: Path) -> tuple[list[tuple[str, str, str]], str]:
    """Return ordered list of (path, xy_code, file_sig) from `git status --porcelain -z -uall`.

    Renames/copies emit both the destination and source paths so neither side can escape checks.
    """
    try:
        proc = subprocess.run(["git", "status", "--porcelain", "-z", "-uall"], cwd=work_dir, capture_output=True)
    except OSError as exc:
        return [], f"无法确认写入边界：git status 失败（{exc}）"
    if proc.returncode:
        return [], f"无法确认写入边界：git status 失败（返回码 {proc.returncode}）"
    entries: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    records = iter(proc.stdout.decode("utf-8", errors="replace").split("\0"))
    for record in records:
        if not record:
            continue
        xy = record[:2]
        dst = record[3:]
        if dst not in seen:
            seen.add(dst)
            entries.append((dst, xy, _worktree_file_sig(work_dir, dst)))
        if "R" in xy or "C" in xy:
            # In -z mode a rename/copy is followed by its source, without another status prefix.
            source = next(records, "")
            if not source:
                return entries, "无法确认写入边界：git status 缺少重命名或复制的源路径"
            if source not in seen:
                seen.add(source)
                entries.append((source, f"{xy}:src", _worktree_file_sig(work_dir, source)))
    return entries, ""


def changed_paths(work_dir: Path) -> tuple[list[str], str]:
    """Read NUL-delimited paths without quoting, whitespace stripping or newline translation."""
    entries, err = _status_entries(work_dir)
    return [p for p, _, _ in entries], err


def _git_head_sha(work_dir: Path) -> tuple[str | None, bool]:
    """Return (sha_or_none, ok). ok=False only when git itself fails unexpectedly."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except OSError:
        return None, False
    if proc.returncode != 0:
        return None, True
    sha = proc.stdout.strip()
    return (sha or None), True


def _parse_name_status_z(raw: bytes) -> list[str]:
    tokens = raw.decode("utf-8", errors="replace").split("\0")
    paths: list[str] = []
    i = 0
    while i < len(tokens):
        status = tokens[i]
        i += 1
        if not status:
            continue
        if status[0] in ("R", "C"):
            if i + 1 < len(tokens):
                paths.append(tokens[i])
                paths.append(tokens[i + 1])
                i += 2
            else:
                break
        else:
            if i < len(tokens):
                paths.append(tokens[i])
                i += 1
    return list(dict.fromkeys(p for p in paths if p))


def snapshot_work_state(work_dir: Path) -> dict[str, Any]:
    """Capture HEAD and pre-existing dirty file signatures right before running a Worker."""
    head, head_ok = _git_head_sha(work_dir)
    entries, err = _status_entries(work_dir)
    dirty = {p: (xy, sig) for p, xy, sig in entries}
    return {"head": head, "head_ok": head_ok, "dirty": dirty, "error": err}


def _committed_paths_range(work_dir: Path, base_sha: str | None, head_sha: str) -> tuple[list[str], str]:
    """Collect all paths touched in commits from base_sha..head_sha (or entire history when base_sha is None)."""
    if base_sha is None:
        r_log = subprocess.run(
            ["git", "log", "--format=", "--name-status", "-z", "-M", head_sha],
            cwd=work_dir, capture_output=True,
        )
        if r_log.returncode != 0:
            return [], f"无法确认写入边界：git log 提交记录失败（返回码 {r_log.returncode}）"
        return _parse_name_status_z(r_log.stdout), ""

    r_log = subprocess.run(
        ["git", "log", "--format=", "--name-status", "-z", "-M", f"{base_sha}..{head_sha}"],
        cwd=work_dir, capture_output=True,
    )
    if r_log.returncode != 0:
        return [], f"无法确认写入边界：git log 提交记录失败（返回码 {r_log.returncode}）"
    r_diff = subprocess.run(
        ["git", "diff", "--name-status", "-z", "-M", base_sha, head_sha],
        cwd=work_dir, capture_output=True,
    )
    if r_diff.returncode != 0:
        return [], f"无法确认写入边界：git diff 提交记录失败（返回码 {r_diff.returncode}）"
    return list(dict.fromkeys([*_parse_name_status_z(r_log.stdout), *_parse_name_status_z(r_diff.stdout)])), ""


def _resolve_coord_merge_base(repo: Path) -> tuple[str, str, str]:
    """Resolve coordination-branch merge-base for a non-coordination branch.

    Returns (merge_base_sha, base_label, error_detail):
    - ("", "", "") when HEAD is on the coordination branch, detached, unborn, or in a single-branch repo.
    - (sha, label, "") when a local or origin/<coord> merge-base is resolved.
    - ("", "", error_detail) when on a non-coordination branch with other refs present but no resolvable base.
    """
    has_head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=str(repo), capture_output=True).returncode == 0
    if not has_head:
        return "", "", ""
    cur_proc = subprocess.run(
        ["git", "symbolic-ref", "--short", "HEAD"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    cur_branch = cur_proc.stdout.strip() if cur_proc.returncode == 0 else ""
    if not cur_branch:
        return "", "", ""

    coord_ref = infer_coord_ref(repo)
    if coord_ref and cur_branch == coord_ref:
        return "", "", ""

    # Gather candidate base refs (local coord, origin/<coord>, origin/HEAD, fallback main/master).
    candidates: list[str] = []
    if coord_ref:
        candidates.extend([coord_ref, f"origin/{coord_ref}"])
    r_oh = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_oh.returncode == 0 and r_oh.stdout.strip():
        oh_ref = r_oh.stdout.strip()
        if oh_ref.startswith("refs/remotes/"):
            candidates.append(oh_ref[len("refs/remotes/"):])
        else:
            candidates.append(oh_ref)
    for fallback_name in ("main", "master"):
        if cur_branch != fallback_name:
            candidates.extend([fallback_name, f"origin/{fallback_name}"])
    candidates = list(dict.fromkeys(c for c in candidates if c and c != cur_branch))

    for cand in candidates:
        chk = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{cand}^{{commit}}"],
            cwd=str(repo), capture_output=True,
        )
        if chk.returncode != 0:
            continue
        r_mb = subprocess.run(
            ["git", "merge-base", cand, "HEAD"],
            cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r_mb.returncode == 0 and r_mb.stdout.strip():
            return r_mb.stdout.strip(), f"merge-base({cand}, HEAD)", ""

    # If this is a standalone single-branch repo (no other local branches and no remote refs), HEAD is the trunk.
    r_refs = subprocess.run(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/", "refs/remotes/"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    other_refs = [
        line.strip() for line in (r_refs.stdout.splitlines() if r_refs.returncode == 0 else [])
        if line.strip() and line.strip() != cur_branch
    ]
    if not other_refs and not coord_ref:
        return "", "", ""

    return (
        "",
        "",
        f"当前分支 '{cur_branch}' 无法解析协调主干基线（已尝试 {', '.join(candidates) or 'main/master'}）；"
        "为防止漏审已提交改动，请显式传入 --base <ref>。",
    )


def _worktree_base_config_key(branch: str) -> str:
    return f"branch.{branch}.repokeel-base"


def _read_branch_base_sha(work_dir: Path, branch: str) -> str:
    if not branch:
        return ""
    r = subprocess.run(
        ["git", "config", "--get", _worktree_base_config_key(branch)],
        cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    sha = r.stdout.strip() if r.returncode == 0 else ""
    if not sha:
        return ""
    chk = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"],
        cwd=work_dir, capture_output=True,
    )
    return sha if chk.returncode == 0 else ""


def _diff_worktree_entries(
    post_entries: list[tuple[str, str, str]],
    pre_dirty: dict[str, tuple[str, str]],
) -> list[str]:
    post_dirty = {p: (xy, sig) for p, xy, sig in post_entries}
    changed = [p for p, xy, sig in post_entries if pre_dirty.get(p) != (xy, sig)]
    for p in pre_dirty:
        if p not in post_dirty:
            changed.append(p)
    return list(dict.fromkeys(changed))


def collect_work_changes(
    work_dir: Path,
    pre_state: dict[str, Any],
    *,
    cumulative_worktree: bool = False,
) -> tuple[list[str], str, bool]:
    """Collect paths touched during Worker execution across new commits and working-tree edits.

    When cumulative_worktree=True (reusing a dedicated task worktree or existing task branch), also includes
    prior branch commits since recorded worktree base / merge-base and all current working-tree dirty files so
    leftover violations cannot be washed away. Returns (changed_paths, scope_error, history_rewritten).
    """
    pre_head: str | None = pre_state.get("head")
    pre_dirty: dict[str, tuple[str, str]] = pre_state.get("dirty") or {}
    post_head, post_head_ok = _git_head_sha(work_dir)

    def current_wt_changed() -> list[str]:
        entries, err = _status_entries(work_dir)
        if err:
            return []
        return [p for p, _, _ in entries] if cumulative_worktree else _diff_worktree_entries(entries, pre_dirty)

    committed: list[str] = []
    if pre_head is not None:
        if not post_head_ok or post_head is None:
            return current_wt_changed(), "无法确认写入边界：派活前提交历史被改写（HEAD 已失效）", True
        if post_head != pre_head:
            anc = subprocess.run(
                ["git", "merge-base", "--is-ancestor", pre_head, post_head],
                cwd=work_dir, capture_output=True,
            )
            if anc.returncode != 0:
                return (
                    current_wt_changed(),
                    f"无法确认写入边界：派活前提交历史被改写（原 HEAD {pre_head[:12]} 不再是当前 HEAD {post_head[:12]} 的祖先）",
                    True,
                )
            committed, err = _committed_paths_range(work_dir, pre_head, post_head)
            if err:
                return [], err, False
    elif post_head is not None:
        committed, err = _committed_paths_range(work_dir, None, post_head)
        if err:
            return [], err, False

    if cumulative_worktree and post_head is not None:
        cur_branch_proc = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        cur_branch = cur_branch_proc.stdout.strip() if cur_branch_proc.returncode == 0 else ""
        base_sha = _read_branch_base_sha(work_dir, cur_branch)
        mb_sha = ""
        mb_err = ""
        if base_sha:
            r_mb = subprocess.run(
                ["git", "merge-base", base_sha, post_head],
                cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if r_mb.returncode == 0 and r_mb.stdout.strip():
                mb_sha = r_mb.stdout.strip()
        if not mb_sha:
            mb_sha, _, mb_err = _resolve_coord_merge_base(work_dir)
        if mb_err or (not mb_sha and not cur_branch):
            return (
                committed,
                f"无法确认写入边界：复用 worktree 无法解析分支基线（{mb_err or '游离 HEAD'}）",
                False,
            )
        if mb_sha and mb_sha != post_head:
            branch_committed, err = _committed_paths_range(work_dir, mb_sha, post_head)
            if err:
                return committed, err, False
            committed = list(dict.fromkeys([*branch_committed, *committed]))

    post_entries, status_err = _status_entries(work_dir)
    if status_err:
        return committed, status_err, False

    if cumulative_worktree:
        worktree_changed = [p for p, _, _ in post_entries]
    else:
        worktree_changed = _diff_worktree_entries(post_entries, pre_dirty)

    merged = list(dict.fromkeys([*committed, *worktree_changed]))
    return merged, "", False


def get_registered_worktrees(repo: Path) -> dict[Path, str]:
    r = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        return {}
    wts: dict[Path, str] = {}
    cur_wt: Path | None = None
    cur_br = ""
    for line in r.stdout.splitlines() + [""]:
        if line.startswith("worktree "):
            cur_wt = Path(line[len("worktree "):].strip()).resolve()
            cur_br = ""
        elif line.startswith("branch refs/heads/"):
            cur_br = line[len("branch refs/heads/"):].strip()
        elif line == "" and cur_wt is not None:
            wts[cur_wt] = cur_br
            cur_wt = None
            cur_br = ""
    return wts


def _prepare_agent(
    agent_id: str,
    cwd: Path,
    *,
    readonly: bool,
    implementer: str = "",
    exclude_alternatives: set[str] | None = None,
    project_repo: Path | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Run pre-invocation gates in order: binary lookup -> consent check -> auto-probe -> capability gate.

    Returns (prepared_context, None) on success, or (None, failure_result) on rejection.
    """
    repo_for_project = project_repo if project_repo is not None else cwd
    test_override = os.environ.get("REPOKEEL_TEST_DISPATCH_CMD", "")
    agents = agent.load_agents()
    state = agent.load_state()
    excl = set(exclude_alternatives or ()) | {agent_id}

    if test_override:
        if not _consent_bypass_enabled() and not agent.is_consented(repo_for_project, agent_id, state=state):
            alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
            pkey = agent.project_key(repo_for_project)
            return None, _failure_result(
                agent_id,
                cwd,
                "needs_consent",
                f"Agent '{agent_id}' is not consented for project '{pkey}'. Ask the user and run `agent.py consent <repo> {agent_id}`.",
                alternatives=alts,
            )
        return {
            "test_override": test_override,
            "agent_id": agent_id,
            "agent_cfg": agents.get(agent_id),
            "binary": None,
            "agents": agents,
            "state": state,
            "probe_record": None,
            "probe_summary": None,
        }, None

    # 1. Binary lookup
    agent_cfg = agents.get(agent_id)
    if agent_cfg is None:
        alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
        return None, _failure_result(
            agent_id,
            cwd,
            "not_installed",
            f"Unknown agent '{agent_id}'. Configured agents: {sorted(agents.keys())}",
            alternatives=alts,
        )
    binary = agent.find_binary(agent_cfg)
    if not binary:
        alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
        return None, _failure_result(
            agent_id,
            cwd,
            "not_installed",
            f"Agent CLI '{agent_id}' is not installed or not found in PATH or common directories.",
            alternatives=alts,
        )

    # 2. Per-project consent gate (before any probe or sending any content)
    if not _consent_bypass_enabled() and not agent.is_consented(repo_for_project, agent_id, state=state):
        alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
        pkey = agent.project_key(repo_for_project)
        return None, _failure_result(
            agent_id,
            cwd,
            "needs_consent",
            f"Agent '{agent_id}' is not consented for project '{pkey}'. Ask the user and run `agent.py consent <repo> {agent_id}`.",
            alternatives=alts,
        )

    # 3. Cached probe check / automatic probe
    probe_rec = agent.get_valid_probe(state, agent_id, agent_cfg, binary)
    need_probe = probe_rec is None or (not readonly and probe_rec.get("write_ok") is None)
    probe_sum: dict[str, Any] | None = None
    if need_probe:
        probe_res = agent.probe_agent(agent_id, check_write=not readonly)
        probe_sum = _probe_summary(probe_res)
        state = agent.load_state()
        if not probe_res.get("ok"):
            alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
            detail = str(probe_res.get("error") or probe_res.get("reason") or f"Probe failed for agent '{agent_id}'.")
            return None, _failure_result(
                agent_id,
                cwd,
                "probe_failed",
                detail,
                alternatives=alts,
                probe=probe_sum,
            )
        probe_rec = probe_res.get("probe") or {}

    # 4. Capability gate
    if readonly and not probe_rec.get("readonly_ok"):
        alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
        taint = probe_rec.get("readonly_tainted") or {}
        if taint:
            changed = agent.format_mutations(taint.get("mutations") or [], bool(taint.get("mutations_truncated")))
            where = "read-only probe" if taint.get("source") == "probe" else "real read-only call (in its copy)"
            changed_note = (
                f" Its read-only template changed files during a {where} ({taint.get('source')}) at {taint.get('at')}"
                f"{': ' + changed if changed else ''}. Later clean probes do not clear this; change the read-only "
                "args with `agent.py save --replace` to re-evaluate."
            )
        else:
            changed = agent.format_mutations(probe_rec.get("mutations") or [], bool(probe_rec.get("mutations_truncated")))
            changed_note = f" The read-only probe changed: {changed}." if changed else ""
        if probe_sum is None:
            probe_sum = _probe_summary({"ok": probe_rec.get("ok"), "cached": True, "probe": probe_rec})
        return None, _failure_result(
            agent_id,
            cwd,
            "readonly_unverified",
            f"Agent '{agent_id}' failed read-only verification (probe readonly_ok=False); refusing read-only invocation.{changed_note}",
            alternatives=alts,
            probe=probe_sum,
        )
    if not readonly and not probe_rec.get("write_ok"):
        alts = build_alternatives(repo_for_project, agents, state, exclude=excl, implementer=implementer, readonly=readonly)
        extra = f" ({probe_sum['error']})" if probe_sum and probe_sum.get("error") else ""
        return None, _failure_result(
            agent_id,
            cwd,
            "write_unverified",
            f"Agent '{agent_id}' failed write capability verification (probe write_ok=False){extra}.",
            alternatives=alts,
            probe=probe_sum,
        )

    return {
        "test_override": "",
        "agent_id": agent_id,
        "agent_cfg": agent_cfg,
        "binary": binary,
        "agents": agents,
        "state": state,
        "probe_record": probe_rec,
        "probe_summary": probe_sum,
    }, None


def _execute_prepared(
    prepared: dict[str, Any],
    cwd: Path,
    prompt: str,
    *,
    readonly: bool,
    timeout: int,
    model: str = "",
    implementer: str = "",
    exclude_alternatives: set[str] | None = None,
    project_repo: Path | None = None,
    diff_delivery: str | None = None,
    isolation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expand template and execute an already-prepared agent with hash checks, timeout and stderr clipping.

    Read-only calls run in the disposable copy described by `isolation` (never in `cwd`), and the copy is
    compared before and after; `cwd` is only reported.
    """
    if readonly and not isolation:
        raise RuntimeError("Read-only calls must run in a disposable copy (create_readonly_copy).")
    run_dir = Path(isolation["path"]) if readonly and isolation else cwd
    agent_id = str(prepared["agent_id"])
    repo_for_project = project_repo if project_repo is not None else cwd
    excl = set(exclude_alternatives or ()) | {agent_id}
    probe_sum = prepared.get("probe_summary")

    if prepared["test_override"]:
        cmd = [sys.executable, "-c", prepared["test_override"]]
        stdin_prompt: str | None = prompt
    else:
        try:
            cmd, stdin_prompt = agent.expand_template(
                prepared["agent_cfg"],
                prepared["binary"],
                prompt,
                readonly=readonly,
                model=model,
            )
        except ValueError as exc:
            alts = build_alternatives(
                repo_for_project, prepared["agents"], prepared["state"],
                exclude=excl, implementer=implementer, readonly=readonly,
            )
            return _failure_result(
                agent_id,
                cwd,
                "template_error",
                str(exc),
                alternatives=alts,
                probe=probe_sum,
                diff_delivery=diff_delivery,
            )

    before_hashes = _copy_state(run_dir, bool(isolation and isolation.get("git"))) if readonly else {}

    try:
        proc = run_process_group(cmd, cwd=run_dir, stdin_input=stdin_prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        alts = build_alternatives(
            repo_for_project, prepared["agents"], prepared["state"],
            exclude=excl, implementer=implementer, readonly=readonly,
        )
        return _failure_result(
            agent_id,
            cwd,
            "timeout",
            f"Agent '{agent_id}' timed out after {timeout}s.",
            alternatives=alts,
            probe=probe_sum,
            diff_delivery=diff_delivery,
        )
    except OSError as exc:
        alts = build_alternatives(
            repo_for_project, prepared["agents"], prepared["state"],
            exclude=excl, implementer=implementer, readonly=readonly,
        )
        return _failure_result(
            agent_id,
            cwd,
            "exec_error",
            f"Failed to execute agent '{agent_id}': {exc}",
            alternatives=alts,
            probe=probe_sum,
            diff_delivery=diff_delivery,
        )

    mutated_files: list[str] = []
    if readonly:
        after_hashes = _copy_state(run_dir, bool(isolation and isolation.get("git")))
        all_keys = set(before_hashes) | set(after_hashes)
        mutated_files = sorted(k for k in all_keys if before_hashes.get(k) != after_hashes.get(k))

    stderr_clipped = clip_stderr(proc.stderr) if proc.returncode != 0 else ""
    stdout_text = proc.stdout.strip()

    if mutated_files:
        if not prepared["test_override"] and prepared.get("agent_cfg"):
            agent.record_readonly_taint(
                agent_id, prepared["agent_cfg"], "run", _describe_copy_changes(before_hashes, after_hashes),
            )
            prepared["state"] = agent.load_state()
        alts = build_alternatives(
            repo_for_project, prepared["agents"], prepared["state"],
            exclude=excl, implementer=implementer, readonly=readonly,
        )
        return _failure_result(
            agent_id,
            cwd,
            "readonly_violation",
            (
                f"Read-only agent '{agent_id}' changed files in its disposable copy: {mutated_files[:5]}. "
                "The user's repository was not touched."
            ),
            alternatives=alts,
            returncode=proc.returncode,
            stdout=stdout_text,
            stderr=stderr_clipped,
            readonly_violation=True,
            mutated_files=mutated_files,
            probe=probe_sum,
            diff_delivery=diff_delivery,
        )

    if proc.returncode != 0:
        alts = build_alternatives(
            repo_for_project, prepared["agents"], prepared["state"],
            exclude=excl, implementer=implementer, readonly=readonly,
        )
        detail = stderr_clipped or f"Agent '{agent_id}' exited with code {proc.returncode}."
        return _failure_result(
            agent_id,
            cwd,
            "nonzero_exit",
            detail,
            alternatives=alts,
            returncode=proc.returncode,
            stdout=stdout_text,
            stderr=stderr_clipped,
            probe=probe_sum,
            diff_delivery=diff_delivery,
        )

    res: dict[str, Any] = {
        "ok": True,
        "agent": agent_id,
        "cwd": str(cwd),
        "returncode": proc.returncode,
        "readonly_violation": False,
        "mutated_files": [],
        "stdout": stdout_text,
        "stderr": "",
    }
    if probe_sum is not None:
        res["probe"] = probe_sum
    if diff_delivery is not None:
        res["diff_delivery"] = diff_delivery
    return res


def clip_stderr(text: str, head: int = 200, tail: int = 800) -> str:
    """Agent CLIs print a startup banner first; the actual error is usually at the end."""
    text = text.strip()
    if len(text) <= head + tail:
        return text
    return f"{text[:head]}\n…（中间省略 {len(text) - head - tail} 字）…\n{text[-tail:]}"


def cmd_scan() -> dict[str, Any]:
    agents = agent.load_agents()
    state = agent.load_state()
    found = []
    for aid, cfg in agents.items():
        binary = agent.find_binary(cfg)
        probe = agent.get_valid_probe(state, aid, cfg, binary)
        vendor = _agent_vendor(aid, agents)
        found.append({
            "id": aid,
            "name": cfg.get("name", aid),
            "vendor": vendor,
            "installed": bool(binary),
            "binary": binary or "",
            "probed": probe is not None,
        })
    return {"ok": True, "action": "scan", "agents": found}


def _ask_prompt(workdir: Path, question: str) -> str:
    return (
        "【只读咨询模式】严禁修改任何文件、严禁执行 git commit、严禁转派给其他 Agent。\n\n"
        f"工作目录：{workdir}\n\n"
        f"问题：\n{question}\n"
    )


def _max_copy_bytes(args: argparse.Namespace) -> int:
    mb = getattr(args, "max_copy_mb", None)
    return int((COPY_DEFAULT_MAX_MB if mb is None else mb) * 1024 * 1024)


def _isolation_failure(agent_id: str, repo: Path, exc: IsolationError, prepared: dict[str, Any],
                       *, implementer: str = "", exclude: set[str] | None = None) -> dict[str, Any]:
    alts = build_alternatives(repo, prepared["agents"], prepared["state"],
                              exclude=set(exclude or ()) | {agent_id}, implementer=implementer, readonly=True)
    res = _failure_result(agent_id, repo, exc.reason, exc.detail, alternatives=alts, probe=prepared.get("probe_summary"))
    res["isolation"] = {"copy": False, **exc.info}
    return res


def cmd_ask(args: argparse.Namespace) -> dict[str, Any]:
    repo = Path(args.repo).resolve()
    if args.dry_run:
        return {"ok": True, "action": "ask", "dry_run": True, "to": args.to, "prompt": _ask_prompt(repo, args.prompt)}
    # ask never auto-switches agents; gates return failure + alternatives on rejection.
    prepared, failure = _prepare_agent(args.to, repo, readonly=True)
    if failure is not None:
        failure["action"] = "ask"
        return failure
    assert prepared is not None
    only = getattr(args, "only", None)
    try:
        iso = create_readonly_copy(repo, max_bytes=_max_copy_bytes(args), only=only)
    except IsolationError as exc:
        if not only and exc.reason == "isolation_too_large":
            exc = IsolationError(
                exc.reason,
                f"{exc.detail} Alternatively, pass --only <relative-path> to copy only the needed files or subdirectories.",
                exc.info,
            )
        res = _isolation_failure(args.to, repo, exc, prepared)
        res["action"] = "ask"
        return res
    try:
        res = _execute_prepared(
            prepared, repo, _ask_prompt(Path(iso["path"]), args.prompt),
            readonly=True, timeout=args.timeout, model=args.model, isolation=iso,
        )
    finally:
        remove_readonly_copy(iso)
    res["isolation"] = public_isolation(iso)
    res["action"] = "ask"
    return res


def single_line(text: str) -> str:
    """Keep untrusted text on one Markdown line, including for Unicode-aware readers."""
    return "".join(c for c in text if unicodedata.category(c) not in {"Cc", "Cf", "Zl", "Zp"})


def progress_item(line: str) -> str:
    """A list item can itself start a heading, fence, nested list or HTML block."""
    text = html.escape(line[:300].lstrip(), quote=False)
    if text and text[0] in "#-*+=|`~_":
        text = "\\" + text
    else:
        text = re.sub(r"^([0-9]+)([.)])", r"\1\\\2", text)
    return "  - " + text


def worker_progress(stdout: str) -> tuple[list[str], str]:
    """Only the final block counts. An unfinished last block invalidates earlier declarations."""
    lines: list[str] = []
    status = ""
    inside = complete = False
    for raw in stdout.split("\n"):
        if raw.strip() == "【任务卡进度】":
            lines, status = [], ""
            inside, complete = True, False
        elif inside and raw.strip() == "【/任务卡进度】":
            inside, complete = False, True
        elif inside:
            line = single_line(raw)
            if line.strip().startswith("状态："):
                # Validate before truncation. A later invalid or discarded declaration cancels an earlier one.
                value = line.strip().removeprefix("状态：").strip()
                status = value if len(lines) < 40 and value in {"review", "blocked", "in-progress"} else ""
            if len(lines) < 40:
                lines.append(progress_item(line))
    return (lines, status) if complete else ([], "")


def escape_invisible(text: str) -> str:
    """Reversibly escape characters single_line() would drop, so recorded paths stay distinguishable."""
    out = []
    for c in text:
        if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"}:
            out.append(f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF else f"\\U{ord(c):08x}")
        else:
            out.append(c)
    return "".join(out)


def progress_end(body: str) -> int | None:
    """Return the body line before which to insert, or None to append at EOF."""
    in_progress = False
    fence = ""
    for i, line in enumerate(body.split("\n")):
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", fence_candidate(line))
        if fence:
            # A closing fence must use the same character, be at least as long and have no info string.
            if marker and marker[1].startswith(fence) and not marker[2].strip(" \t"):
                fence = ""
            continue
        if marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
            continue
        if in_progress and re.match(r"^ {0,3}##[ \t]+", line):
            return i
        if re.match(r"^ {0,3}##[ \t]+进度记录(?:$|[（( \t])", line):
            in_progress = True
    return None


def append_progress(card_path: Path, entries: list[str]) -> None:
    raw = card_path.read_bytes()
    text = raw.decode("utf-8")
    parts = split_card(text, card_path.name)
    if parts is None:
        raise RuntimeError(f"Missing front matter: {card_path}")
    # Search only the body. Insert by line number to preserve the original bytes, including CRLF.
    fm, body = parts
    lines = raw.splitlines(keepends=True)
    end = progress_end(body)
    index = len(lines) if end is None else fm.count("\n") + 3 + end
    newline = "\r\n" if "\r\n" in text else "\n"
    record = newline.join(entries) + newline
    if index == len(lines) and not raw.endswith(b"\n"):
        record = newline + record
    lines.insert(index, record.encode("utf-8"))

    tmp = tempfile.NamedTemporaryFile(dir=card_path.parent, delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.writelines(lines)
        shutil.copymode(card_path, temp_path)
        if card_path.resolve(strict=True) != card_path or card_path.read_bytes() != raw:
            raise RuntimeError(f"Task card changed during progress update: {card_path}")
        os.replace(temp_path, card_path)
    finally:
        temp_path.unlink(missing_ok=True)


def update_worker_card(repo: Path, card_path: Path, tid: str, worker: str, result: dict,
                       changed: list[str], scope_error: str, lock_dir: Path) -> dict:
    update = {"appended": False, "status_from": "", "status_to": "", "error": scope_error}
    try:
        lines, target = worker_progress(result["stdout"])
        violations = result["scope_violations"]
        summary = f"- {date.today()}｜{worker}｜dispatch 代记：返回码 {result['returncode']}；"
        summary += scope_error or (
            f"改动文件 {escape_invisible(json.dumps(changed, ensure_ascii=False))}；"
            f"越界 {escape_invisible(json.dumps(violations, ensure_ascii=False))}"
        )
        entries = [html.escape(single_line(summary), quote=False), *lines]

        # Serialize the entire read/validate/replace with claim.py, then let status take its own lock.
        claim.acquire_lock(lock_dir)
        try:
            if card_path.resolve(strict=True) != card_path or parse_card_field(card_path, "id") != tid:
                raise RuntimeError(f"Task card moved or replaced: {card_path}")
            current = parse_card_field(card_path, "status")
            update["status_from"] = update["status_to"] = current
            append_progress(card_path, entries)
            update["appended"] = True
        finally:
            shutil.rmtree(lock_dir, ignore_errors=True)

        if target in {"review", "blocked"} and result["returncode"] == 0 and not violations and not scope_error:
            # The appended card is now locally modified even in tracked mode. Keep both edits local
            # and let claim.py enforce the worker identity, transition rules and coordination lock.
            steps = ["in-progress", target] if current == "claimed" else [target]
            for step in steps:
                proc = subprocess.run(
                    [sys.executable, str(SCRIPT_DIR / "claim.py"), "status", str(repo),
                     card_path.relative_to(repo).as_posix(), "--agent", worker, "--role", "worker",
                     "--to", step, "--no-commit"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                if proc.returncode:
                    reason = proc.stdout.strip() or proc.stderr.strip() or f"Cannot transition to {step}"
                    if reason.startswith("{"):
                        reason = json.loads(reason).get("error", reason)
                    raise RuntimeError(reason)
                update["status_to"] = step
    except (OSError, ValueError, RuntimeError) as exc:
        update["error"] = f"{scope_error}；{exc}" if scope_error else str(exc)
    return update


def cmd_work(args: argparse.Namespace) -> dict[str, Any]:
    repo = Path(args.repo).resolve()
    card_path = (repo / args.card).resolve()
    try:
        rel_card = card_path.relative_to(repo).as_posix()
    except ValueError as exc:
        raise RuntimeError(f"Task card must reside inside repo: {card_path}") from exc
    if not card_path.is_file():
        raise FileNotFoundError(f"Task card not found: {card_path}")

    card = parse_card(card_path)
    tid = validate_task_id(str(card.get("id") or ""))
    # Spec gate runs before any side effect (claim, worktree creation); same parser as validate.py
    spec_ref = card_spec_ref(card_path)
    spec_section = spec_brief(repo, spec_ref, for_review=False) if spec_ref else ""
    cur_status = str(card.get("status") or "todo")
    cur_owner = str(card.get("owner") or "")
    if cur_status in ("review", "blocked", "done"):
        raise RuntimeError(f"Task {tid} is frozen/closed in status '{cur_status}'; cannot dispatch.")
    if cur_owner and cur_owner != args.to and not cur_owner.startswith(args.to + "#"):
        raise RuntimeError(f"Task {tid} is already owned by '{cur_owner}'; refusing dispatch to '{args.to}'.")

    scopes = [str(s) for s in (card.get("scopes") or [])]
    scope_str = ", ".join(scopes) if scopes else "（未声明，仅允许修改当前任务卡与本人日志，严禁修改业务文件）"
    implementer = _normalize_agent_id(cur_owner)

    # Validate worktree path before any side effects (even on --dry-run)
    work_dir = repo
    wt_root = (repo / ".worktrees").resolve()
    wt_path = (wt_root / tid).resolve()
    if args.worktree:
        if not wt_path.is_relative_to(wt_root):
            raise RuntimeError(f"Invalid worktree target outside .worktrees/: {wt_path}")
        registered = get_registered_worktrees(repo)
        if wt_path.exists() and wt_path not in registered:
            raise RuntimeError(f"Existing path '{wt_path}' is NOT a registered git worktree of this repo.")
        work_dir = wt_path

    prompt = (
        f"【RepoKeel 派活单｜任务 {tid}】\n"
        f"- 必须先 cd 到工作目录：{work_dir}\n"
        f"- 允许写入边界（write_scope）：{scope_str}（越界文件严禁修改）\n"
        f"- 已提交与未提交变动均受 write_scope 边界校验，严禁改写派活前提交历史。\n"
        f"- 严禁擅自修改 AGENTS.md / HANDOFF.md，严禁转派其他 Agent。\n"
        f"- 完成后回报：改动文件清单、实跑验证命令与结果、未验证风险。\n\n"
        "回报末尾请按以下格式填写任务卡进度（整块最多 40 行，每行最多 300 字）。\n"
        "末行状态只能写 review（完成，交审）、blocked（受阻）或 in-progress（未完成）。\n"
        "【任务卡进度】\n- AC-1：满足｜依据…\n- …\n状态：review\n【/任务卡进度】\n\n"
        f"任务标题：{card.get('title', '')}\n\n"
        f"任务详情：\n{card.get('body', '')}\n"
    )
    if spec_section:
        prompt += "\n" + spec_section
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

    # Pre-invocation gates (install / consent / write probe) run BEFORE auto-claim or worktree creation
    # so a refused dispatch leaves zero side effects. `work` never auto-switches agents.
    prepared, failure = _prepare_agent(
        args.to,
        repo,
        readonly=False,
        implementer=implementer,
        project_repo=repo,
    )
    if failure is not None:
        failure["action"] = "work"
        failure["task_id"] = tid
        failure["auto_claimed"] = False
        failure["worktree_created"] = False
        return failure
    assert prepared is not None

    # Auto-claim if unclaimed
    claimed = False
    if not cur_owner:
        r_claim = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "claim.py"), "claim", str(repo), rel_card, "--agent", args.to],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r_claim.returncode != 0:
            raise RuntimeError(f"Auto-claim failed before dispatch: {r_claim.stdout.strip() or r_claim.stderr.strip()}")
        claimed = True

    worktree_created = False
    reused_existing_branch = False
    if args.worktree and not wt_path.exists():
        branch = f"agent/{args.to}/{tid}"
        wt_root.mkdir(parents=True, exist_ok=True)
        r_wt = subprocess.run(
            ["git", "worktree", "add", str(wt_path), "-b", branch],
            cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r_wt.returncode != 0:
            r_wt2 = subprocess.run(
                ["git", "worktree", "add", str(wt_path), branch],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if r_wt2.returncode != 0:
                raise RuntimeError(f"Failed to create worktree {wt_path}: {r_wt2.stderr.strip()}")
            reused_existing_branch = True
        else:
            start_sha, _ = _git_head_sha(wt_path)
            if start_sha:
                subprocess.run(
                    ["git", "config", "--local", _worktree_base_config_key(branch), start_sha],
                    cwd=str(wt_path), capture_output=True,
                )
        worktree_created = True

    # Determine the coordination location and snapshot HEAD/dirty state AFTER auto-claim and worktree setup,
    # so auto-claim commits are never mistaken for Worker changes.
    is_git = (repo / ".git").exists() or claim.run_git(repo, ["rev-parse", "--is-inside-work-tree"]).returncode == 0
    lock_dir = claim.get_lock_dir(repo, is_git)
    pre_state = snapshot_work_state(work_dir) if is_git else {}
    worker_id = cur_owner or args.to
    res = _execute_prepared(
        prepared,
        work_dir,
        prompt,
        readonly=False,
        timeout=args.timeout,
        model=args.model,
        implementer=implementer,
        project_repo=repo,
    )
    if is_git:
        changed, scope_error, history_rewritten = collect_work_changes(
            work_dir,
            pre_state,
            cumulative_worktree=bool(args.worktree and (not worktree_created or reused_existing_branch)),
        )
    else:
        changed, scope_error, history_rewritten = [], "", False
    scope_violations = [
        path for path in changed
        if not path_in_scopes(path, scopes, card_rel=rel_card, worker=worker_id)
    ]
    res["action"] = "work"
    res["task_id"] = tid
    res["auto_claimed"] = claimed
    res["worktree_created"] = worktree_created
    res["scope_violations"] = scope_violations
    res["history_rewritten"] = history_rewritten
    res["card_update"] = update_worker_card(repo, card_path, tid, worker_id, res,
                                            changed, scope_error, lock_dir)
    if scope_violations or history_rewritten:
        res["ok"] = False
    return res


def _exceeds_arg_limit(argv: list[str], *, is_windows: bool | None = None) -> bool:
    """Check whether passing argv exceeds OS CLI argument length limits (design section 1.5)."""
    win = (os.name == "nt") if is_windows is None else is_windows
    if win:
        total_chars = sum(len(a) for a in argv) + max(len(argv) - 1, 0)
        return total_chars > ARG_LIMIT_WINDOWS_CHARS
    total_bytes = sum(len(a.encode("utf-8")) for a in argv)
    return total_bytes > ARG_LIMIT_POSIX_BYTES


def _write_external_review_file(content: str, repo: Path) -> Path:
    """Write the complete review brief to a 0600 temporary file outside the repository."""
    repo_res = repo.resolve()
    main_res = (main_worktree_root(repo) or repo).resolve()
    tmp_root = Path(tempfile.gettempdir()).resolve()
    if tmp_root.is_relative_to(repo_res) or tmp_root.is_relative_to(main_res):
        raise RuntimeError(f"Temporary directory '{tmp_root}' lies inside repository; refusing to write external review file")
    fd, raw_path = tempfile.mkstemp(prefix="repokeel-review-", suffix=".md", dir=str(tmp_root))
    path = Path(raw_path)
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            fd = -1
            stream.write(content)
        return path
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        path.unlink(missing_ok=True)
        raise


def _cleanup_temp_file(path: Path) -> str:
    """Delete a temporary review file; return error message if deletion fails."""
    try:
        path.unlink()
        return ""
    except FileNotFoundError:
        return ""
    except OSError as exc:
        return f"Failed to delete temporary review file {path}: {exc}"


def _format_review_prompt(
    repo: Path,
    base_line: str,
    card_note: str,
    untracked_block: str,
    rubric: str,
    diff_body: str,
) -> str:
    return (
        "【RepoKeel 独立只读审查】严禁修改任何代码文件、严禁执行 git commit。\n"
        f"工作目录：{repo}\n"
        f"{base_line}"
        f"{card_note}{untracked_block}\n"
        f"请严格按以下审查规范输出结论：\n{rubric}\n\n"
        f"待审查 Diff：\n```diff\n{diff_body or '(no tracked diff found; inspect working tree as needed)'}\n```\n"
    )


def _format_external_file_prompt(repo: Path, temp_file: Path, mode: str = "diff") -> str:
    if mode == "design":
        head = "【RepoKeel 设计审查｜只读】严禁修改任何文件、严禁执行 git commit。\n"
        what = "完整设计审查单（含机械检查结果、spec.md、design.md 与设计审查规范）"
    else:
        head = "【RepoKeel 独立只读审查】严禁修改任何代码文件、严禁执行 git commit。\n"
        what = "完整审查单（含 Diff 基线、关联任务卡与规格（如有）、审查规范与 Diff）"
    return (
        head
        + f"工作目录：{repo}\n"
        f"由于审查单超过命令行参数长度上限，{what}已写入仓库外的临时文件：\n`{temp_file}`\n\n"
        "请先完整读取该文件，再严格按其中的审查规范与验收标准输出审查结论。\n"
    )


def untracked_as_diff(repo: Path, files: list[str]) -> str:
    """Render untracked files as new-file diff hunks for reviewers that can neither run commands nor read files.

    Such reviewers only see what the brief contains; without this, new modules would be silently unreviewed.
    """
    parts: list[str] = []
    for rel in files:
        path = repo / rel
        try:
            data = path.read_bytes()
        except OSError as exc:
            parts.append(f"diff --git a/{rel} b/{rel}\nnew file (unreadable: {exc})")
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            parts.append(f"diff --git a/{rel} b/{rel}\nnew file\nBinary file {rel} ({len(data)} bytes) not shown")
            continue
        lines = text.splitlines()
        body = "\n".join("+" + line for line in lines)
        parts.append(
            f"diff --git a/{rel} b/{rel}\nnew file\n--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n{body}"
        )
    return "\n".join(parts)


def _truncate_diff_for_cmd_agent(raw_diff: str, diff_cmd: list[str]) -> tuple[str, bool, str]:
    if len(raw_diff) > DIFF_INLINE_TRUNCATE_CHARS:
        hint = " ".join(diff_cmd)
        txt = raw_diff[:DIFF_INLINE_TRUNCATE_CHARS] + f"\n... [diff truncated at 24KB; run `{hint}` for full diff] ..."
        return txt, True, "inline_truncated"
    return raw_diff, False, "inline_full"


def cmd_review(args: argparse.Namespace) -> dict[str, Any]:
    repo = Path(args.repo).resolve()
    raw_spec = getattr(args, "spec", None)
    if raw_spec is not None and not raw_spec.strip():
        # An empty --spec (e.g. an unset variable) must never fall back to sending a code diff
        raise ValueError("--spec needs a spec folder; it is empty")
    spec_ref = (raw_spec or "").strip()
    mode = "design" if raw_spec is not None else "diff"
    card_note = ""
    card_owner = ""
    if mode == "design":
        # Semantic design review: spec.md + design.md only, no diff, no task card
        if args.card or args.base:
            raise ValueError("--spec reviews a design against its spec; it cannot be combined with --card or --base")
        rubric = DESIGN_REVIEW_TEMPLATE.read_text(encoding="utf-8")
        design_review_prompt(repo, repo, spec_ref, rubric)  # refuse unready / invalid specs before anything else
        diff_cmd: list[str] = []
        raw_diff = ""
        base_ref = base_sha = base_line = ""
        untracked_files: list[str] = []
    else:
        if args.base:
            r_chk = subprocess.run(["git", "rev-parse", "--verify", args.base], cwd=str(repo), capture_output=True, text=True)
            if r_chk.returncode != 0:
                raise RuntimeError(f"Invalid --base git ref '{args.base}'.")
            diff_cmd = ["git", "diff", args.base]
            base_ref = args.base
            base_target = args.base
        else:
            has_head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=str(repo), capture_output=True).returncode == 0
            mb_sha, mb_label, mb_err = _resolve_coord_merge_base(repo) if has_head else ("", "", "")
            if mb_err:
                return {
                    "ok": False,
                    "action": "review",
                    "mode": mode,
                    "dry_run": bool(args.dry_run),
                    "diff_base": "",
                    "diff_base_sha": "",
                    "diff_bytes": 0,
                    "truncated": False,
                    "untracked_files": [],
                    "failure": {
                        "reason": "base_unresolvable",
                        "detail": mb_err,
                    },
                }
            if mb_sha:
                diff_cmd = ["git", "diff", mb_sha]
                base_ref = mb_label
                base_target = mb_sha
            else:
                diff_cmd = ["git", "diff", "HEAD"] if has_head else ["git", "diff"]
                base_ref = "HEAD" if has_head else ""
                base_target = base_ref
        # Name the base commit: the rubric grades pre-existing issues against it
        base_sha = ""
        if base_target:
            r_sha = subprocess.run(["git", "rev-parse", "--verify", "--end-of-options", f"{base_target}^{{commit}}"],
                                   cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace")
            base_sha = r_sha.stdout.strip() if r_sha.returncode == 0 else ""
        base_line = (
            f"Diff 基线：`{base_ref}`（{base_sha or '无法解析为提交'}）；待审查 Diff 为该基线与当前工作树的差异，"
            "判断问题是否为「既有问题」时以该基线的代码为准。\n"
            if base_ref
            else "Diff 基线：仓库尚无提交，所有内容都视为本次改动。\n"
        )

        r_diff = subprocess.run(diff_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r_diff.returncode != 0:
            raise RuntimeError(f"git diff failed (exit {r_diff.returncode}): {r_diff.stderr.strip()}")
        raw_diff = r_diff.stdout.rstrip("\n")

        # Include untracked file list so new modules are never silently skipped
        r_untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        untracked_files = [l.strip() for l in r_untracked.stdout.splitlines() if l.strip()] if r_untracked.returncode == 0 else []

        rubric = REVIEW_TEMPLATE.read_text(encoding="utf-8") if REVIEW_TEMPLATE.is_file() else ""
        if args.card:
            card_note, card_owner = _review_card_and_owner(repo, args.card)

        if not raw_diff.strip() and not untracked_files:
            return {
                "ok": False,
                "action": "review",
                "mode": mode,
                "dry_run": bool(args.dry_run),
                "diff_base": base_ref,
                "diff_base_sha": base_sha,
                "diff_bytes": 0,
                "truncated": False,
                "untracked_files": [],
                "failure": {
                    "reason": "empty_diff",
                    "detail": (
                        f"待审查 Diff 与未跟踪文件均为空（基线：{base_ref or '无提交'}）；"
                        "若改动已提交在当前分支，请显式传入 --base <ref>。"
                    ),
                },
            }

    implementer = _normalize_agent_id(card_owner) or _normalize_agent_id(args.implementer)

    def build_prompt(workdir: Path, diff_txt: str) -> str:
        if mode == "design":
            return design_review_prompt(workdir, repo, spec_ref, rubric)
        return _format_review_prompt(workdir, base_line, card_note, untracked_block, rubric, diff_txt)

    untracked_block = ""
    if untracked_files:
        untracked_block = "\n未跟踪的新建文件（请一并审阅）：\n" + "\n".join(f"- `{u}`" for u in untracked_files[:30]) + "\n"

    # Resolve target reviewer (--to optional: falls back to project's remembered reviewer)
    state = agent.load_state()
    proj = agent.get_project_state(repo, state=state)
    primary_id = (args.to or "").strip() or (proj.get("reviewer") or "")
    if not primary_id:
        agents = agent.load_agents()
        alts = build_alternatives(repo, agents, state, implementer=implementer, readonly=True)
        pkey = agent.project_key(repo)
        return {
            "ok": False,
            "action": "review",
            "failure": {
                "reason": "needs_reviewer",
                "detail": (
                    f"No reviewer specified (--to) and no preferred reviewer remembered for project '{pkey}'. "
                    "Ask the user to pick a reviewer and save it via `agent.py prefer <repo> --reviewer <id>`."
                ),
            },
            "alternatives": alts,
            "truncated": False,
            "untracked_files": untracked_files,
            "mode": mode,
        }

    if args.dry_run:
        diff_txt, truncated, diff_delivery = _truncate_diff_for_cmd_agent(raw_diff, diff_cmd)
        prompt = build_prompt(repo, diff_txt)
        return {
            "ok": True,
            "action": "review",
            "mode": mode,
            "dry_run": True,
            "to": primary_id,
            "diff_base": base_ref,
            "diff_base_sha": base_sha,
            "diff_bytes": len(diff_txt),
            "truncated": truncated,
            "diff_delivery": "none" if mode == "design" else diff_delivery,
            "untracked_files": untracked_files,
            "prompt": prompt,
        }

    # Build candidate order: primary reviewer first, then authorized project fallback order (if any).
    fallback_order = list(proj.get("fallback", []))
    candidates = [primary_id]
    for fid in fallback_order:
        if fid not in candidates:
            candidates.append(fid)

    iso_box: dict[str, Any] = {"info": None}

    def _attempt_reviewers() -> dict[str, Any]:
        attempts: list[dict[str, Any]] = []
        tried: set[str] = set()
        last_res: dict[str, Any] | None = None
        last_truncated = False

        for cand_id in candidates:
            tried.add(cand_id)
            # Re-check consent and probe on every attempt (design section 5).
            prepared, failure = _prepare_agent(
                cand_id,
                repo,
                readonly=True,
                implementer=implementer,
                exclude_alternatives=tried,
                project_repo=repo,
            )
            if failure is not None:
                attempts.append({
                    "agent": cand_id,
                    "ok": False,
                    "returncode": failure.get("returncode"),
                    "failure": failure.get("failure"),
                    "diff_delivery": None,
                })
                last_res = failure
                last_truncated = False
                # If the explicitly requested / primary reviewer lacks consent, stop and ask the user (AC-7).
                if cand_id == primary_id and (failure.get("failure") or {}).get("reason") == "needs_consent":
                    break
                continue
            assert prepared is not None
            if iso_box.get("info") is None:
                try:
                    iso_box["info"] = create_readonly_copy(repo, max_bytes=_max_copy_bytes(args))
                except IsolationError as exc:
                    fail = _isolation_failure(cand_id, repo, exc, prepared, implementer=implementer, exclude=tried)
                    attempts.append({
                        "agent": cand_id, "ok": False, "returncode": None,
                        "failure": fail.get("failure"), "diff_delivery": None,
                    })
                    last_res = fail
                    break  # the copy does not depend on the reviewer: trying another one cannot help
            workdir = Path(iso_box["info"]["path"])

            # Choose diff delivery according to this reviewer's probed capabilities (design section 1.5).
            temp_file: Path | None = None
            cleanup_error = ""
            truncated = False
            diff_delivery = "inline_full"
            prompt_to_send = ""

            if prepared["test_override"]:
                diff_txt, truncated, diff_delivery = _truncate_diff_for_cmd_agent(raw_diff, diff_cmd)
                prompt_to_send = build_prompt(workdir, diff_txt)
            else:
                probe_rec = prepared["probe_record"] or {}
                can_run_commands = bool(probe_rec.get("can_run_commands"))
                can_read_external = bool(probe_rec.get("can_read_external"))
                review_diff = raw_diff
                if not can_run_commands and not probe_rec.get("can_read_files") and untracked_files:
                    # The reviewer cannot open the listed new files itself: inline their full content.
                    extra = untracked_as_diff(repo, untracked_files)
                    review_diff = f"{raw_diff}\n{extra}" if raw_diff else extra
                uses_stdin = agent.template_uses_stdin(prepared["agent_cfg"], readonly=True)

                if can_run_commands:
                    # The reviewer can run `git diff` itself: a long diff is cut, never the rest of the brief
                    diff_txt, truncated, diff_delivery = _truncate_diff_for_cmd_agent(raw_diff, diff_cmd)
                    full_prompt = build_prompt(workdir, diff_txt)
                else:
                    truncated = False
                    diff_delivery = "inline_full"
                    full_prompt = build_prompt(workdir, review_diff)
                if uses_stdin:
                    prompt_to_send = full_prompt
                else:
                    # Embedded spec / design alone can exceed the argv limit, whatever the diff delivery
                    try:
                        test_argv, _ = agent.expand_template(
                            prepared["agent_cfg"],
                            prepared["binary"],
                            full_prompt,
                            readonly=True,
                            model=args.model,
                        )
                    except ValueError as exc:
                        alts = build_alternatives(
                            repo, prepared["agents"], prepared["state"],
                            exclude=tried, implementer=implementer, readonly=True,
                        )
                        fail = _failure_result(
                            cand_id, repo, "template_error", str(exc),
                            alternatives=alts, probe=prepared.get("probe_summary"),
                        )
                        attempts.append({
                            "agent": cand_id,
                            "ok": False,
                            "returncode": None,
                            "failure": fail.get("failure"),
                            "diff_delivery": None,
                        })
                        last_res = fail
                        continue

                    if not _exceeds_arg_limit(test_argv):
                        prompt_to_send = full_prompt
                    elif can_read_external:
                        temp_file = _write_external_review_file(full_prompt, repo)
                        diff_delivery = "file"
                        prompt_to_send = _format_external_file_prompt(workdir, temp_file, mode)
                    else:
                        alts = build_alternatives(
                            repo, prepared["agents"], prepared["state"],
                            exclude=tried, implementer=implementer, readonly=True,
                        )
                        fail = _failure_result(
                            cand_id,
                            repo,
                            "diff_undeliverable",
                            (
                                f"Review brief exceeds the CLI argument limit for '{cand_id}', which cannot "
                                "read external files."
                            ),
                            alternatives=alts,
                            probe=prepared.get("probe_summary"),
                        )
                        attempts.append({
                            "agent": cand_id,
                            "ok": False,
                            "returncode": None,
                            "failure": fail.get("failure"),
                            "diff_delivery": None,
                        })
                        last_res = fail
                        continue

            if mode == "design" and diff_delivery != "file":
                diff_delivery = "none"  # nothing but spec.md / design.md is sent
            try:
                res = _execute_prepared(
                    prepared,
                    repo,
                    prompt_to_send,
                    readonly=True,
                    timeout=args.timeout,
                    model=args.model,
                    implementer=implementer,
                    exclude_alternatives=tried,
                    project_repo=repo,
                    diff_delivery=diff_delivery,
                    isolation=iso_box["info"],
                )
            finally:
                if temp_file is not None:
                    cleanup_error = _cleanup_temp_file(temp_file)

            if cleanup_error:
                res["temp_file_cleanup_error"] = cleanup_error

            attempts.append({
                "agent": cand_id,
                "ok": bool(res.get("ok")),
                "returncode": res.get("returncode"),
                "failure": res.get("failure"),
                "diff_delivery": diff_delivery,
            })

            if res.get("ok"):
                res["action"] = "review"
                res["truncated"] = truncated
                res["untracked_files"] = untracked_files
                res["diff_delivery"] = diff_delivery
                if cand_id != primary_id:
                    res["attempts"] = attempts
                    first_failure = attempts[0].get("failure") or {}
                    res["reviewer_switched"] = {
                        "from": primary_id,
                        "to": cand_id,
                        "reason": str(first_failure.get("reason") or "failed"),
                    }
                return res

            last_res = res
            last_truncated = truncated
            # Never mask a read-only violation by switching to another reviewer.
            if res.get("readonly_violation"):
                break

        # All candidate reviewers failed
        if len(attempts) == 1 and last_res is not None:
            last_res["action"] = "review"
            last_res["truncated"] = last_truncated
            last_res["untracked_files"] = untracked_files
            return last_res

        agents = agent.load_agents()
        latest_state = agent.load_state()
        alts = build_alternatives(repo, agents, latest_state, exclude=tried, implementer=implementer, readonly=True)
        summary_parts = []
        for att in attempts:
            fobj = att.get("failure") or {}
            summary_parts.append(f"{att['agent']}: {fobj.get('reason', 'failed')} ({fobj.get('detail', '')})")
        res_fail = _failure_result(
            primary_id,
            repo,
            "all_reviewers_failed",
            "; ".join(summary_parts) or "All configured reviewers failed.",
            alternatives=alts,
            returncode=(last_res.get("returncode") if last_res else None),
            stdout=(last_res.get("stdout", "") if last_res else ""),
            stderr=(last_res.get("stderr", "") if last_res else ""),
            readonly_violation=bool(last_res and last_res.get("readonly_violation")),
            mutated_files=(last_res.get("mutated_files") if last_res else None),
        )
        res_fail["action"] = "review"
        res_fail["attempts"] = attempts
        res_fail["truncated"] = False
        res_fail["untracked_files"] = untracked_files
        return res_fail


    try:
        result = _attempt_reviewers()
        result["mode"] = mode
    finally:
        if iso_box["info"] is not None:
            remove_readonly_copy(iso_box["info"])
    if iso_box["info"] is not None:
        result["isolation"] = public_isolation(iso_box["info"])
    return result

def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="RepoKeel lightweight multi-agent dispatcher.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="Scan configured AI CLI templates and local installation/probe status")

    p_ask = sub.add_parser("ask", help="Read-only consultation with another local AI CLI")
    p_ask.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_ask.add_argument("--to", required=True, help="Target agent id (e.g. codex / claude / gemini / custom)")
    p_ask.add_argument("--prompt", required=True, help="Question or consultation brief")
    p_ask.add_argument("--model", default="", help="Optional model override")
    p_ask.add_argument("--timeout", type=int, default=180, help="Timeout in seconds")
    p_ask.add_argument("--dry-run", action="store_true", help="Render prompt without executing")
    p_ask.add_argument("--max-copy-mb", type=float, default=None,
                       help=f"Size limit for the read-only working-tree copy (default {COPY_DEFAULT_MAX_MB} MB)")
    p_ask.add_argument("--only", action="append", default=None, metavar="PATH",
                       help="Copy only this repo-relative file or subdirectory into a plain directory without Git (repeatable)")

    p_work = sub.add_parser("work", help="Dispatch a task card to another agent (with optional worktree isolation)")
    p_work.add_argument("repo", help="Repository directory")
    p_work.add_argument("card", help="Relative path to task card")
    p_work.add_argument("--to", required=True, help="Target agent id (e.g. codex / claude / gemini / custom)")
    p_work.add_argument("--worktree", action="store_true", help="Create isolated .worktrees/<task_id> before running")
    p_work.add_argument("--model", default="", help="Optional model override")
    p_work.add_argument("--timeout", type=int, default=300, help="Timeout in seconds")
    p_work.add_argument("--dry-run", action="store_true", help="Render work brief without executing")

    p_rev = sub.add_parser("review", help="Run an independent read-only review with REVIEW.md rubric (or a design review with --spec)")
    p_rev.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_rev.add_argument("--to", default="", help="Optional reviewer agent id (defaults to project's remembered reviewer)")
    p_rev.add_argument("--card", default="", help="Optional task card path")
    p_rev.add_argument("--implementer", default="", help="Optional implementer agent id (used when --card has no owner)")
    p_rev.add_argument("--base", default="", help="Optional git base ref for diff (e.g. main)")
    p_rev.add_argument("--spec", default=None,
                       help="Review design.md against spec.md in this spec folder (no diff; not with --card/--base)")
    p_rev.add_argument("--model", default="", help="Optional model override")
    p_rev.add_argument("--timeout", type=int, default=180, help="Timeout in seconds")
    p_rev.add_argument("--dry-run", action="store_true", help="Render review brief without executing")
    p_rev.add_argument("--max-copy-mb", type=float, default=None,
                       help=f"Size limit for the read-only working-tree copy (default {COPY_DEFAULT_MAX_MB} MB)")

    args = parser.parse_args()
    try:
        with install_termination_handlers():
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
    except TerminatedBySignal as exc:
        return 128 + exc.signum
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
