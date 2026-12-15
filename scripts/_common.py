#!/usr/bin/env python3
"""Shared utilities for RepoKeel scripts (zero external dependencies, Python 3.10+)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

AGENT_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}$")
TASK_ID_RE = re.compile(r"^T\d{3,}$")


def ensure_utf8_stdio() -> None:
    """Ensure stdout/stderr use UTF-8 on Windows CP1252 pipes."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def validate_agent_name(name: str) -> str:
    if not name or not AGENT_NAME_RE.match(name):
        raise ValueError(f"Invalid agent name '{name}'; must match {AGENT_NAME_RE.pattern}")
    return name


def validate_task_id(tid: str) -> str:
    if not tid or not TASK_ID_RE.match(tid):
        raise ValueError(f"Invalid task ID '{tid}'; must match {TASK_ID_RE.pattern} (e.g. T001)")
    return tid


def assert_safe_write_path(root: Path, target: Path, allow_git_dir: Path | None = None) -> None:
    """Prevent writing outside root via symlinked files or parent directories."""
    root_res = root.resolve()
    git_res = allow_git_dir.resolve() if allow_git_dir else None

    if target.is_symlink():
        resolved = target.resolve()
        if not resolved.is_relative_to(root_res):
            raise RuntimeError(f"Refusing to write through out-of-repo symlink: {target} -> {resolved}")

    cur = target.parent
    while True:
        if cur.exists():
            cur_res = cur.resolve()
            in_root = cur_res.is_relative_to(root_res)
            in_git = bool(git_res and cur_res.is_relative_to(git_res))
            if not (in_root or in_git):
                raise RuntimeError(
                    f"Refusing to write outside workspace boundary: {target} (parent resolves to {cur_res})"
                )
            break
        if cur == cur.parent:
            break
        cur = cur.parent


def config_dir() -> Path:
    """Resolve user config directory: REPOKEEL_CONFIG_DIR -> $XDG_CONFIG_HOME/repokeel -> ~/.config/repokeel."""
    explicit = os.environ.get("REPOKEEL_CONFIG_DIR", "")
    if explicit:
        return Path(os.path.expanduser(explicit))
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    if xdg:
        return Path(os.path.expanduser(xdg)) / "repokeel"
    return Path.home() / ".config" / "repokeel"


def main_worktree_root(repo: Path) -> Path | None:
    """The main checkout of this repository (first entry of `git worktree list`), or None."""
    r = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        if line.startswith("worktree "):
            return Path(line[len("worktree "):]).resolve()  # keep the path verbatim: trailing spaces are legal
    return None


def infer_coord_ref(repo: Path) -> str | None:
    r = subprocess.run(
        ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip().split("/", 1)[-1]
    for cand in ("main", "master"):
        chk = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{cand}"],
            cwd=str(repo), capture_output=True,
        )
        if chk.returncode == 0:
            return cand
    return None


def git_tracked_under(root: Path, rel_dir: str) -> tuple[list[str], str | None]:
    """Return (index entries under rel_dir, error). Ignore rules never apply to tracked/staged files.

    On case-insensitive repos (core.ignorecase=true, default on macOS/Windows) the pathspec uses
    ':(icase)' so that e.g. 'Docs/Internal/x.md' is still found. A failing git call is reported as
    an error instead of being treated as "nothing tracked".
    """
    r_case = subprocess.run(
        ["git", "config", "--bool", "core.ignorecase"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    pathspec = f":(icase){rel_dir}" if r_case.stdout.strip() == "true" else rel_dir
    r = subprocess.run(
        ["git", "-c", "core.quotePath=false", "ls-files", "--cached", "-z", "--", pathspec],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        return [], (r.stderr.strip() or f"git ls-files exited {r.returncode}")
    return [x for x in r.stdout.split("\0") if x], None


# ---- AGENTS.md framework header (single source for detect / bootstrap / validate) ----
HEADER_SCAN_LINES = 10
# Metadata line must START with the field (optionally after a UTF-8 BOM and as a blockquote:
# "> 框架版本：..."); list items, headings and inline-code examples are never metadata.
HEADER_LINE_RE = re.compile(r"^\ufeff?\s*(?:>\s*)?框架版本[：:]")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
# Each metadata field is one '｜'-separated segment that must START with its key; text such as
# "旧版示例：`OSS 模式：none`" inside another segment is never read as a field.
HEADER_FIELD_RES = {
    "version": re.compile(r"^\ufeff?\s*(?:>\s*)?框架版本[：:]\s*(?P<v>[^｜|\s]*)"),
    "tier": re.compile(r"^\s*治理等级[：:]\s*(?P<v>Lite|Standard|Parallel)(?![A-Za-z])", re.I),
    "oss_mode": re.compile(r"^\s*OSS\s*模式[：:]\s*(?P<v>none|exclude|gitignore|tracked)(?![A-Za-z])", re.I),
}


def header_fields(line: str) -> dict[str, list[tuple[int, int, str]]]:
    """Map field -> [(value_start, value_end, value)] with absolute offsets in line, one entry per segment."""
    out: dict[str, list[tuple[int, int, str]]] = {k: [] for k in HEADER_FIELD_RES}
    pos = 0
    for seg in re.split(r"[｜|]", line):
        for key, rx in HEADER_FIELD_RES.items():
            m = rx.match(seg)
            if m:
                out[key].append((pos + m.start("v"), pos + m.end("v"), m.group("v")))
        pos += len(seg) + 1
    return out


def find_header_lines(lines: list[str]) -> list[int]:
    """Indexes of all line-anchored metadata lines within the first HEADER_SCAN_LINES physical lines."""
    return [i for i, line in enumerate(lines[:HEADER_SCAN_LINES]) if HEADER_LINE_RE.search(line)]


def find_header_line(lines: list[str]) -> int | None:
    """Index of the framework metadata line within the first HEADER_SCAN_LINES lines (body text is never metadata)."""
    found = find_header_lines(lines)
    return found[0] if found else None


def parse_agents_header(text: str) -> dict:
    """Parse version / tier / oss_mode from the AGENTS.md metadata line only.

    Callers pass the full file text; only the first HEADER_SCAN_LINES physical lines are inspected,
    so detect / bootstrap / validate always see exactly the same header. Ambiguity (several metadata
    lines, or a field given twice) is reported in 'conflict' and values are left unset: never guess,
    since a wrong pick could silently disable OSS checks.
    """
    lines = text.splitlines()
    found = find_header_lines(lines)
    idx = found[0] if found else None
    res: dict = {"line_index": idx, "version": None, "tier": None, "oss_mode": None, "conflict": None}
    if idx is None:
        return res
    if len(found) > 1:
        res["conflict"] = f"multiple '框架版本：' metadata lines (lines {[i + 1 for i in found]})"
        return res
    fields = header_fields(lines[idx])
    dup = [k for k, v in fields.items() if len(v) > 1]
    if dup:
        res["conflict"] = f"duplicate header fields {dup} on line {idx + 1}"
        return res
    if fields["version"] and DATE_RE.match(fields["version"][0][2]):
        res["version"] = fields["version"][0][2]
    if fields["tier"]:
        res["tier"] = fields["tier"][0][2].lower()
    if fields["oss_mode"]:
        res["oss_mode"] = fields["oss_mode"][0][2].lower()
    return res


# ---- Spec-driven development (SPEC -> DESIGN -> task cards) ----
UNFILLED_MARK = "[待填写"
SPEC_FILES = ("spec.md", "design.md")
# Specs are embedded whole into dispatch briefs (a fresh worktree may not contain ignored docs/internal/),
# so nothing may be cut off: anything larger is rejected and must be split, never truncated.
SPEC_EMBED_LIMIT = 50000
# Task statuses (claim.py state machine) in which a referenced spec may still be a draft
SPEC_DRAFT_OK_STATUSES = frozenset({"todo"})
# Non-hidden probe: a global "." rule ignoring dotfiles must not make an unprotected docs/internal/ look safe
SPEC_PROBE = "docs/internal/repokeel-probe.md"


def process_docs_root(root: Path) -> Path:
    """Where process docs (specs, designs, ADRs) go: docs/internal/ in OSS exclude/gitignore mode, else docs/.

    Never guesses towards the public docs/: an ambiguous AGENTS.md header raises; when the OSS mode is not
    recorded (e.g. AGENTS.md is missing in a fresh worktree because it is git-ignored), docs/internal/ is used
    if git already ignores it, otherwise the caller must initialise the repo first.
    """
    agents = root / "AGENTS.md"
    if agents.is_file():
        hdr = parse_agents_header(agents.read_text(encoding="utf-8", errors="ignore"))
        if hdr["conflict"]:
            raise RuntimeError(f"AGENTS.md header is ambiguous ({hdr['conflict']}); cannot decide where process docs go")
        if hdr["oss_mode"]:
            return root / "docs" / ("internal" if hdr["oss_mode"] in ("exclude", "gitignore") else "")
    r = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", SPEC_PROBE],
        cwd=str(root), capture_output=True, text=True,
    )
    if r.returncode == 0:
        return root / "docs" / "internal"
    raise RuntimeError(
        "Cannot determine the OSS mode (AGENTS.md missing or without 'OSS 模式'); "
        "run bootstrap.py first or work from the main checkout"
    )


def assert_local_only(root: Path, docs_root: Path, targets: list[Path]) -> None:
    """When process docs go to docs/internal/, every real target path must be git-ignored (checked one by one,
    so dotfile-only or negation rules cannot leak a spec into the public repo). No-op for public docs/."""
    if docs_root.name != "internal":
        return
    # docs/internal/ only exists for OSS exclude/gitignore repos, so git must answer; any failure fails closed
    rels = [t.relative_to(root).as_posix() for t in targets]
    r = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],
        input="\0".join(rels) + "\0",
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode not in (0, 1):
        raise RuntimeError(f"Cannot verify that local-only docs stay out of git: {r.stderr.strip()}")
    ignored = {x for x in r.stdout.split("\0") if x}
    # Ignore rules never protect files already in the index; on case-insensitive repos 'Docs/Internal/x.md'
    # in the index is the same file as 'docs/internal/x.md' on disk (same rule as git_tracked_under)
    r_case = subprocess.run(
        ["git", "config", "--bool", "core.ignorecase"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    magic = ":(icase,literal)" if r_case.stdout.strip() == "true" else ":(literal)"
    t = subprocess.run(
        ["git", "-c", "core.quotePath=false", "ls-files", "--cached", "-z", "--", *(magic + x for x in rels)],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if t.returncode != 0:
        raise RuntimeError(f"Cannot read the git index to protect local-only docs: {t.stderr.strip()}")
    tracked = {x for x in t.stdout.split("\0") if x}
    if tracked:
        raise RuntimeError(f"Refusing to write local-only process docs over paths tracked by git: {sorted(tracked)}")
    leaks = [x for x in rels if x not in ignored]
    if leaks:
        raise RuntimeError(
            f"Refusing to write local-only process docs that git would NOT ignore: {leaks}; "
            "add '/docs/internal/' to the ignore rules (bootstrap.py --upgrade) and remove negation rules"
        )


class CardFieldError(ValueError):
    """A task card front-matter field is duplicated, so scripts could disagree on its value."""


_DQ_SCALAR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_SQ_SCALAR_RE = re.compile(r"'((?:[^']|'')*)'")
_TRAILING_COMMENT_RE = re.compile(r"\s*(?:#.*)?")


def clean_scalar(value: str) -> str:
    """Normalise a front-matter scalar like YAML does.

    A quoted value ends at its closing quote, so a '#' inside it is text (`title: "Fix #42"`); after the
    closing quote only spaces and a '# comment' may follow. Double-quoted escapes (as written by
    json.dumps) are decoded and '' in single quotes is one quote. Unquoted values drop a ' #' comment
    (also when the value is only a comment, e.g. `spec:  # optional`), surrounding whitespace and quotes.
    Malformed quoting falls back to the unquoted rule.
    """
    text = value.strip()
    if text[:1] in {'"', "'"}:
        quoted = (_DQ_SCALAR_RE if text[0] == '"' else _SQ_SCALAR_RE).match(text)
        if quoted and _TRAILING_COMMENT_RE.fullmatch(text[quoted.end():]):
            inner = quoted.group(1)
            if text[0] == "'":
                return inner.replace("''", "'")
            try:
                decoded = json.loads(f'"{inner}"')
            except json.JSONDecodeError:
                return inner
            return decoded if isinstance(decoded, str) else inner
    return re.sub(r"(?:^|\s+)#.*$", "", value).strip().strip("'\"")


CARD_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*[ \t]*")


def card_key_problems(frontmatter: str) -> tuple[list[str], list[str]]:
    """(duplicated keys, malformed key lines) of a task card front matter.

    Every line that the card parsers treat as a top-level `key: value` (not starting with an ASCII space,
    not a list item or comment) must use a plain ASCII key, optionally followed by spaces/tabs; anything else
    (e.g. a no-break space before the colon, a leading tab) is malformed, because parsers that strip() the key
    would otherwise read it as a second copy of a real field.
    """
    seen: dict[str, int] = {}
    bad: list[str] = []
    for line in frontmatter.replace("\r\n", "\n").splitlines():
        if not line.strip() or line.startswith(" ") or line.lstrip().startswith(("#", "-")) or ":" not in line:
            continue
        raw_key = line.split(":", 1)[0]
        if not CARD_KEY_RE.fullmatch(raw_key):
            bad.append(repr(raw_key))
            continue
        k = raw_key.rstrip(" \t")
        seen[k] = seen.get(k, 0) + 1
    return sorted(k for k, n in seen.items() if n > 1), bad


def assert_no_duplicate_keys(frontmatter: str, card_name: str) -> None:
    dups, bad = card_key_problems(frontmatter)
    if bad:
        raise CardFieldError(f"{card_name}: malformed front-matter keys {bad} (use plain ASCII keys)")
    if dups:
        raise CardFieldError(f"{card_name}: front-matter fields appear more than once: {dups}")


# Characters str.splitlines() treats as line breaks besides '\n': a parser splitting on '\n' and one using
# splitlines() would see different lines, so cards containing them in the front matter are refused.
_EXOTIC_LINE_BREAKS = "\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"


def split_card(text: str, card_name: str = "task card") -> tuple[str, str] | None:
    """The single front-matter extractor used by claim, dispatch and validate: (front matter, body).

    The card must start with a line '---' and the front matter ends at the first line that is exactly '---'.
    Returns None when the card has no front matter at all. Raises CardFieldError when the result could be
    read differently by another parser (a line starting with '---' that is not the closing fence, exotic
    line breaks, malformed or duplicated keys).
    """
    norm = text.replace("\r\n", "\n")
    lines = norm.split("\n")
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise CardFieldError(f"{card_name}: front matter is not closed by a '---' line") from None
    fm_lines = lines[1:end]
    fm = "\n".join(fm_lines)
    if any(ch in fm for ch in _EXOTIC_LINE_BREAKS):
        raise CardFieldError(f"{card_name}: front matter contains unsupported line-break characters")
    if any(l.startswith("---") for l in fm_lines):
        raise CardFieldError(f"{card_name}: ambiguous '---' line inside the front matter")
    assert_no_duplicate_keys(fm, card_name)
    return fm, "\n".join(lines[end + 1:])


def parse_card_field(card_path: Path, key: str) -> str:
    """Read one scalar front-matter field (e.g. 'spec') from a task card; '' when absent or empty."""
    parts = split_card(card_path.read_text(encoding="utf-8", errors="ignore"), card_path.name)
    if parts is None:
        return ""
    hit = re.search(rf"^{re.escape(key)}[ \t]*:[ \t]*(.*)$", parts[0], re.M)
    return clean_scalar(hit.group(1)) if hit else ""


def load_spec_bundle(repo: Path, spec_ref: str) -> dict:
    """Resolve a task card's `spec:` folder (relative to repo) and read spec.md / design.md.

    Returns {"dir", "files": {name: text}, "missing", "unfilled", "too_long", "error"}; never raises.
    The folder AND every file must resolve inside the repo (no '..', absolute path or symlink escape),
    because the content is sent to other agents.
    """
    res: dict = {"dir": None, "files": {}, "missing": [], "unfilled": [], "too_long": [], "error": None}
    ref = spec_ref.strip().rstrip("/")
    if not ref:
        res["error"] = "empty spec reference"
        return res
    repo_res = repo.resolve()
    target = (repo / ref).resolve()
    if Path(ref).is_absolute() or not target.is_relative_to(repo_res):
        res["error"] = f"spec path escapes the repository: {spec_ref}"
        return res
    res["dir"] = target
    if not target.is_dir():
        res["error"] = f"spec folder not found: {spec_ref}"
        return res
    for name in SPEC_FILES:
        f = target / name
        if not (f.exists() or f.is_symlink()):
            res["missing"].append(name)
            continue
        if not f.resolve().is_relative_to(repo_res):
            res["error"] = f"spec file escapes the repository via symlink: {spec_ref}/{name}"
            res["files"] = {}
            return res
        if not f.is_file():
            res["missing"].append(name)
            continue
        txt = f.read_text(encoding="utf-8", errors="ignore")
        res["files"][name] = txt
        if UNFILLED_MARK in txt:
            res["unfilled"].append(name)
        if len(txt) > SPEC_EMBED_LIMIT:
            res["too_long"].append(name)
    return res
