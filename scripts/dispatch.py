#!/usr/bin/env python3
"""Lightweight multi-agent dispatcher for RepoKeel (v2.2.1).

Security & reliability guarantees:
- Passes prompts via stdin (never via CLI args) to avoid Windows .cmd truncation/injection
- Grants explicit write flags in `work` mode (codex --sandbox workspace-write, claude --permission-mode acceptEdits)
- Validates task card path inside repo, strict task ID format, and real git worktree registration
- Auto-claims or verifies active claim before `work`, and checks post-run changes against `write_scope`
- `review` uses `git diff HEAD` + untracked file list + strict `--base` validation
- Read-only verification uses file path + SHA256 content hashes (not just `git status` labels)
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import date
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
DEFAULT_AGENTS_FILE = SKILL_DIR / "agents.json"
USER_AGENTS_FILE = Path.home() / ".config" / "repokeel" / "agents.json"
REVIEW_TEMPLATE = SKILL_DIR / "templates" / "REVIEW.md"

sys.path.insert(0, str(SCRIPT_DIR))
import claim  # noqa: E402
from _common import (  # noqa: E402
    SPEC_EMBED_LIMIT,
    CardFieldError,
    clean_scalar,
    ensure_utf8_stdio,
    load_spec_bundle,
    main_worktree_root,
    split_card,
    parse_card_field,
    validate_task_id,
)

SKIP_HASH_DIRS = {".git", "node_modules", "target", "__pycache__", ".venv", "venv", ".worktrees"}


def load_agents() -> dict[str, dict]:
    agents: dict[str, dict] = {}
    for cfg in (DEFAULT_AGENTS_FILE, USER_AGENTS_FILE):
        if cfg.is_file():
            data = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and "id" in item:
                        agents[item["id"]] = item
    return agents


def find_binary(agent_cfg: dict) -> str | None:
    for name in agent_cfg.get("find", []):
        p = shutil.which(name)
        if p:
            return p
    for raw in agent_cfg.get("paths", []):
        expanded = Path(os.path.expanduser(raw))
        if expanded.is_file() and os.access(expanded, os.X_OK):
            return str(expanded)
    return None


def snapshot_tree_hashes(repo: Path, max_files: int = 2000) -> dict[str, str]:
    """Hash working-tree files so read-only checks catch re-edits of already-modified or ignored files."""
    hashes: dict[str, str] = {}
    count = 0
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_HASH_DIRS)
        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            if fp.is_symlink():
                hashes[str(fp.relative_to(repo))] = f"symlink:{os.readlink(fp)}"
                continue
            try:
                h = hashlib.sha256(fp.read_bytes()).hexdigest()
            except OSError:
                h = "unreadable"
            hashes[str(fp.relative_to(repo))] = h
            count += 1
            if count >= max_files:
                return hashes
    return hashes


def build_command(agent_cfg: dict, binary: str, readonly: bool, model: str = "") -> list[str]:
    """Construct CLI invocation reading prompt from stdin (safe on all platforms)."""
    kind = agent_cfg.get("kind", "generic")
    if kind == "codex":
        cmd = [binary, "exec", "--skip-git-repo-check"]
        cmd.extend(["--sandbox", "read-only" if readonly else "workspace-write"])
        if model:
            cmd.extend(["--model", model])
        cmd.append("-")  # Read prompt from stdin
        return cmd
    if kind == "claude":
        cmd = [binary, "-p"]
        if model:
            cmd.extend(["--model", model])
        if readonly:
            cmd.extend(["--tools", "Read,Grep,Glob"])
        else:
            cmd.extend(["--permission-mode", "acceptEdits"])
        return cmd
    if kind == "gemini":
        cmd = [binary]
        if model:
            cmd.extend(["-m", model])
        if not readonly:
            cmd.append("--yolo")
        return cmd
    raw_args = agent_cfg.get("args", [])
    return [binary] + [a.replace("{model}", model) for a in raw_args if "{prompt}" not in a]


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
                scopes.append(re.sub(r"\s+#.*$", "", m_it.group(1)).strip().strip("'\"").rstrip("/"))
                continue
            elif line.strip() and not line.startswith(" "):
                in_scope = False
        if ":" in line and not line.startswith(" ") and not line.startswith("-"):
            k, v = line.split(":", 1)
            meta[k.strip()] = clean_scalar(v)
    meta["scopes"] = scopes
    return meta


def spec_brief(repo: Path, spec_ref: str, for_review: bool) -> str:
    """Embed spec.md / design.md into a brief. Specs may live in ignored docs/internal/ that a fresh
    worktree does not contain, so the content is inlined. Missing or unfilled specs block dispatch."""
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
    if b["unfilled"] and not for_review:
        raise RuntimeError(
            f"Spec not ready: {b['unfilled']} under {spec_ref} still contain '[待填写' markers; "
            "finish and confirm the spec/design before dispatching work"
        )
    parts = []
    for name, txt in b["files"].items():
        parts.append(f"--- {spec_ref}/{name} ---\n{txt}\n")
    head = (
        "【关联规格】请逐条对照 spec.md 的验收标准（AC-1、AC-2…）审查，并为每条 AC 给出「满足 / 不满足 / 无法验证」及依据。\n"
        "并对照 spec.md 的「防护边界」判断问题是否阻断：落在「不防」或超出承诺范围的问题单列为「边界外（登记为已知限制）」，不阻断合并。\n"
        if for_review
        else "【关联规格】实现必须满足 spec.md 的每条验收标准（AC），按 design.md 的方案与接口实现；"
        "如发现规格或设计有问题，停下来回报，不要自行改动规格。\n"
    )
    return head + "".join(parts)


def card_spec_ref(card_path: Path) -> str:
    try:
        return parse_card_field(card_path, "spec")
    except CardFieldError as exc:
        raise RuntimeError(str(exc)) from exc


def review_card_and_spec(repo: Path, card: str) -> str:
    """Card + spec section of a review brief, resolved with the main checkout as the authority.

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
    return note


def path_in_scopes(rel_path: str, scopes: list[str]) -> bool:
    if not scopes:
        return True
    # Git porcelain uses forward slashes. A leading dot can be part of the filename.
    norm = rel_path.removeprefix("./")
    if norm.startswith("tasks/") or norm.startswith("handoff/"):
        return True
    for s in scopes:
        sn = s.replace("\\", "/").removeprefix("./").rstrip("/")
        if norm == sn or norm.startswith(sn + "/"):
            return True
    return False


def changed_paths(work_dir: Path) -> tuple[list[str], str]:
    """Read NUL-delimited paths without quoting, whitespace stripping or newline translation."""
    try:
        proc = subprocess.run(["git", "status", "--porcelain", "-z", "-uall"], cwd=work_dir, capture_output=True)
    except OSError as exc:
        return [], f"无法确认写入边界：git status 失败（{exc}）"
    if proc.returncode:
        return [], f"无法确认写入边界：git status 失败（返回码 {proc.returncode}）"
    paths = []
    records = iter(proc.stdout.decode("utf-8", errors="replace").split("\0"))
    for record in records:
        if not record:
            continue
        paths.append(record[3:])
        if "R" in record[:2] or "C" in record[:2]:
            # In -z mode a rename/copy is followed by its source, without another status prefix.
            source = next(records, "")
            if not source:
                return paths, "无法确认写入边界：git status 缺少重命名或复制的源路径"
            paths.append(source)
    # Git may also list a copy source separately as modified.
    return list(dict.fromkeys(paths)), ""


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


def invoke_agent(
    agent_id: str,
    cwd: Path,
    prompt: str,
    readonly: bool,
    timeout: int,
    model: str = "",
) -> dict:
    test_override = os.environ.get("REPOKEEL_TEST_DISPATCH_CMD", "")
    if test_override:
        cmd = [sys.executable, "-c", test_override]
    else:
        agents = load_agents()
        if agent_id not in agents:
            raise RuntimeError(f"Unknown agent '{agent_id}'. Available: {sorted(agents.keys())}")
        binary = find_binary(agents[agent_id])
        if not binary:
            raise RuntimeError(f"Agent CLI '{agent_id}' is not installed or not found in PATH.")
        if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
            raise RuntimeError(f"Refusing direct Windows batch wrapper '{binary}'; configure node entrypoint in agents.json.")
        cmd = build_command(agents[agent_id], binary, readonly=readonly, model=model)

    before_hashes = snapshot_tree_hashes(cwd) if readonly else {}
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Agent '{agent_id}' timed out after {timeout}s.") from exc

    mutated_files: list[str] = []
    if readonly:
        after_hashes = snapshot_tree_hashes(cwd)
        all_keys = set(before_hashes) | set(after_hashes)
        mutated_files = sorted(k for k in all_keys if before_hashes.get(k) != after_hashes.get(k))

    return {
        "ok": proc.returncode == 0 and len(mutated_files) == 0,
        "agent": agent_id,
        "cwd": str(cwd),
        "returncode": proc.returncode,
        "readonly_violation": len(mutated_files) > 0,
        "mutated_files": mutated_files[:20],
        "stdout": proc.stdout.strip(),
        "stderr": clip_stderr(proc.stderr) if proc.returncode != 0 else "",
    }


def clip_stderr(text: str, head: int = 200, tail: int = 800) -> str:
    """Agent CLIs print a startup banner first; the actual error is usually at the end."""
    text = text.strip()
    if len(text) <= head + tail:
        return text
    return f"{text[:head]}\n…（中间省略 {len(text) - head - tail} 字）…\n{text[-tail:]}"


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
    res = invoke_agent(args.to, repo, prompt, readonly=True, timeout=args.timeout, model=args.model)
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


def fence_candidate(line: str) -> str:
    """Strip common container prefixes so fences inside lists, quotes or indented continuations count.

    Covers block quotes (any depth), one list marker and continuation indentation. Deeper container
    nesting is a registered known limitation (spec section 5).
    """
    s = line
    while True:
        m = re.match(r"^ {0,3}>[ \t]?", s)
        if not m:
            break
        s = s[m.end():]
    s = re.sub(r"^[ \t]*(?:[-*+]|[0-9]{1,9}[.)])[ \t]+", "", s, count=1)
    return s.lstrip(" \t")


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


def cmd_work(args: argparse.Namespace) -> dict:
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

    # Auto-claim if unclaimed (unless --dry-run)
    claimed = False
    if not cur_owner and not args.dry_run:
        r_claim = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "claim.py"), "claim", str(repo), rel_card, "--agent", args.to],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r_claim.returncode != 0:
            raise RuntimeError(f"Auto-claim failed before dispatch: {r_claim.stdout.strip() or r_claim.stderr.strip()}")
        claimed = True

    scopes = [str(s) for s in (card.get("scopes") or [])]
    scope_str = ", ".join(scopes) if scopes else "（按任务卡约定）"

    work_dir = repo
    worktree_created = False
    if args.worktree:
        wt_root = (repo / ".worktrees").resolve()
        wt_path = (wt_root / tid).resolve()
        if not wt_path.is_relative_to(wt_root):
            raise RuntimeError(f"Invalid worktree target outside .worktrees/: {wt_path}")
        branch = f"agent/{args.to}/{tid}"
        registered = get_registered_worktrees(repo)
        if wt_path.exists():
            if wt_path not in registered:
                raise RuntimeError(f"Existing path '{wt_path}' is NOT a registered git worktree of this repo.")
        elif not args.dry_run:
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
            worktree_created = True
        work_dir = wt_path

    prompt = (
        f"【RepoKeel 派活单｜任务 {tid}】\n"
        f"- 必须先 cd 到工作目录：{work_dir}\n"
        f"- 允许写入边界（write_scope）：{scope_str}（越界文件严禁修改）\n"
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

    # Determine the coordination location before the worker can change the checkout.
    is_git = (repo / ".git").exists() or claim.run_git(repo, ["rev-parse", "--is-inside-work-tree"]).returncode == 0
    lock_dir = claim.get_lock_dir(repo, is_git)
    res = invoke_agent(args.to, work_dir, prompt, readonly=False, timeout=args.timeout, model=args.model)
    changed, scope_error = changed_paths(work_dir) if is_git else ([], "")
    scope_violations = [path for path in changed if not path_in_scopes(path, scopes)]
    res["action"] = "work"
    res["task_id"] = tid
    res["auto_claimed"] = claimed
    res["worktree_created"] = worktree_created
    res["scope_violations"] = scope_violations
    res["card_update"] = update_worker_card(repo, card_path, tid, cur_owner or args.to, res,
                                            changed, scope_error, lock_dir)
    if scope_violations:
        res["ok"] = False
    return res


def cmd_review(args: argparse.Namespace) -> dict:
    repo = Path(args.repo).resolve()
    if args.base:
        r_chk = subprocess.run(["git", "rev-parse", "--verify", args.base], cwd=str(repo), capture_output=True, text=True)
        if r_chk.returncode != 0:
            raise RuntimeError(f"Invalid --base git ref '{args.base}'.")
        diff_cmd = ["git", "diff", args.base]
        base_ref = args.base
    else:
        has_head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=str(repo), capture_output=True).returncode == 0
        diff_cmd = ["git", "diff", "HEAD"] if has_head else ["git", "diff"]
        base_ref = "HEAD" if has_head else ""
    # Name the base commit: the rubric grades pre-existing issues against it
    base_sha = ""
    if base_ref:
        r_sha = subprocess.run(["git", "rev-parse", "--verify", "--end-of-options", f"{base_ref}^{{commit}}"],
                               cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace")
        base_sha = r_sha.stdout.strip() if r_sha.returncode == 0 else ""
    base_line = (
        f"Diff 基线：`{base_ref}`（{base_sha or '无法解析为提交'}）；待审查 Diff 为该基线与当前工作树的差异，"
        "判断问题是否为「既有问题」时以该基线的代码为准。\n"
        if base_ref
        else "Diff 基线：仓库尚无提交，所有内容都视为本次改动。\n"
    )

    r_diff = subprocess.run(diff_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace")
    diff_txt = r_diff.stdout.rstrip("\n")
    truncated = False
    if len(diff_txt) > 24000:
        diff_txt = diff_txt[:24000] + "\n... [diff truncated at 24KB] ..."
        truncated = True

    # Include untracked file list so new modules are never silently skipped
    r_untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    untracked_files = [l.strip() for l in r_untracked.stdout.splitlines() if l.strip()] if r_untracked.returncode == 0 else []

    rubric = REVIEW_TEMPLATE.read_text(encoding="utf-8") if REVIEW_TEMPLATE.is_file() else ""
    card_note = ""
    if args.card:
        card_note = review_card_and_spec(repo, args.card)

    untracked_block = ""
    if untracked_files:
        untracked_block = "\n未跟踪的新建文件（请一并审阅）：\n" + "\n".join(f"- `{u}`" for u in untracked_files[:30]) + "\n"

    prompt = (
        "【RepoKeel 独立只读审查】严禁修改任何代码文件、严禁执行 git commit。\n"
        f"工作目录：{repo}\n"
        f"{base_line}"
        f"{card_note}{untracked_block}\n"
        f"请严格按以下审查规范输出结论：\n{rubric}\n\n"
        f"待审查 Diff：\n```diff\n{diff_txt or '(no tracked diff found; inspect working tree as needed)'}\n```\n"
    )
    if args.dry_run:
        return {
            "ok": True,
            "action": "review",
            "dry_run": True,
            "to": args.to,
            "diff_base": base_ref,
            "diff_base_sha": base_sha,
            "diff_bytes": len(diff_txt),
            "truncated": truncated,
            "untracked_files": untracked_files,
            "prompt": prompt,
        }
    res = invoke_agent(args.to, repo, prompt, readonly=True, timeout=args.timeout, model=args.model)
    res["action"] = "review"
    res["truncated"] = truncated
    res["untracked_files"] = untracked_files
    return res


def main() -> int:
    ensure_utf8_stdio()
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

    p_work = sub.add_parser("work", help="Dispatch a task card to another agent (with optional worktree isolation)")
    p_work.add_argument("repo", help="Repository directory")
    p_work.add_argument("card", help="Relative path to task card")
    p_work.add_argument("--to", required=True, help="Target agent id (codex / claude / gemini)")
    p_work.add_argument("--worktree", action="store_true", help="Create isolated .worktrees/<task_id> before running")
    p_work.add_argument("--model", default="", help="Optional model override")
    p_work.add_argument("--timeout", type=int, default=300, help="Timeout in seconds")
    p_work.add_argument("--dry-run", action="store_true", help="Render work brief without executing")

    p_rev = sub.add_parser("review", help="Run an independent read-only review with REVIEW.md rubric")
    p_rev.add_argument("repo", nargs="?", default=".", help="Repository directory")
    p_rev.add_argument("--to", required=True, help="Reviewer agent id (codex / claude / gemini)")
    p_rev.add_argument("--card", default="", help="Optional task card path")
    p_rev.add_argument("--base", default="", help="Optional git base ref for diff (e.g. main)")
    p_rev.add_argument("--model", default="", help="Optional model override")
    p_rev.add_argument("--timeout", type=int, default=180, help="Timeout in seconds")
    p_rev.add_argument("--dry-run", action="store_true", help="Render review brief without executing")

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
