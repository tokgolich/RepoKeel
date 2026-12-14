#!/usr/bin/env python3
"""Read-only release preflight for RepoKeel.

`check <dir> <version>` verifies, without writing anything, that a repository is ready to be tagged:

1. <version> is valid SemVer 2.0 (an optional leading 'v' is accepted; tags are always 'v<version>')
2. every registered version location holds exactly <version>
3. the changelog has a '## v<version>' / '## <version>' / '## [<version>]' heading ('Unreleased' does not count)
4. neither tag 'v<version>' nor '<version>' exists
5. the working tree is clean (ignored files do not count)

Every file the check looks at (release.json, version files, the changelog) is read from the committed blob of
the HEAD commit pinned at the start - never from the working tree - so local edits hidden from `git status`
(assume-unchanged / skip-worktree), ignored files and special files cannot change or stall the verdict.

Version locations come from `release.json` at the repository root:

    {"version_files": [{"path": "SKILL.md", "pattern": "^# RepoKeel（v(?P<version>[^）]+)）"}],
     "changelog": "CHANGELOG.md"}

Without it, pyproject.toml ([project] / [tool.poetry]) and Cargo.toml ([package]) are detected on Python 3.11+
(tomllib), and package.json on any version.
All problems are reported at once; only an invalid version stops the check early. Exit code 0 = ready.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # read-only also for this checkout: no __pycache__ when importing _common
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from _common import ensure_utf8_stdio  # noqa: E402

CONFIG_NAME = "release.json"
DEFAULT_CHANGELOG = "CHANGELOG.md"
# ASCII digits only ([0-9], never \d: '1２.0.0' must be rejected)
SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)


def decode_text(data: bytes) -> str:
    """Decode file content tolerating a UTF-8 BOM and CRLF line endings."""
    return data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def normalize_version(raw: str) -> str:
    v = raw.strip()
    if v[:1] in ("v", "V"):
        v = v[1:]
    if not SEMVER_RE.match(v):
        raise ValueError(f"Not a SemVer 2.0 version: '{raw}' (expected e.g. 2.3.0 or 2.3.0-rc.1)")
    return v


def inside_repo(root: Path, rel: str) -> Path:
    if not rel or Path(rel).is_absolute():
        raise ValueError(f"path must be relative to the repository: '{rel}'")
    p = (root / rel).resolve()
    if not p.is_relative_to(root):
        raise ValueError(f"path escapes the repository: '{rel}'")
    return p


TOML_NEEDS_311 = (
    "reading versions from TOML needs Python 3.11+ (tomllib); "
    "use Python 3.11+ or register the version location in release.json"
)


def toml_section_version(text: str, sections: tuple[str, ...]) -> list[str]:
    """`version` values of ALL the given [sections] of a TOML file (the caller requires them to agree).

    Only the standard tomllib parser is trusted (Python 3.11+). There is deliberately no hand-written
    fallback: a partial TOML parser gives different release verdicts on different Python versions.
    """
    try:
        import tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        raise ValueError(TOML_NEEDS_311) from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"invalid TOML: {exc}") from exc
    found: list[str] = []
    for sec in sections:
        node = data
        for part in sec.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict) and "version" in node:
            if not isinstance(node["version"], str):
                raise ValueError(
                    f"[{sec}] declares a version that is not a plain string "
                    "(e.g. workspace inheritance); register the real location in release.json"
                )
            found.append(node["version"])
    return found


def present(root: Path, commit: str | None, rel: str) -> bool | None:
    """True when rel exists in the pinned commit or (to be reported by the gate) in the working tree,
    False only when git proves it is absent, None when git could not answer."""
    p = root / rel
    if p.exists() or p.is_symlink():
        return True
    if commit is None:
        return False
    entry = committed_entry(root, commit, rel)
    if entry is None:
        return None
    return bool(entry[0])


def detect_locations(root: Path, commit: str | None) -> list[dict]:
    """Built-in version locations used when release.json is absent."""
    known = (("pyproject.toml", "pyproject"), ("package.json", "package.json"), ("Cargo.toml", "cargo"))
    # A candidate git could not answer for is kept: the gate then reports the failure instead of skipping it
    return [{"path": rel, "kind": kind} for rel, kind in known if present(root, commit, rel) is not False]


def extract_versions(text: str, loc: dict) -> list[str]:
    kind = loc.get("kind", "pattern")
    if kind == "pyproject":
        return toml_section_version(text, ("project", "tool.poetry"))
    if kind == "cargo":
        return toml_section_version(text, ("package",))
    if kind == "package.json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{loc['path']}: invalid JSON: {exc}") from exc
        v = data.get("version") if isinstance(data, dict) else None
        return [v] if isinstance(v, str) else []
    try:
        rx = re.compile(loc["pattern"], re.M)
    except re.error as exc:
        raise ValueError(f"{loc['path']}: invalid pattern: {exc}") from exc
    if "version" not in rx.groupindex:
        raise ValueError(f"{loc['path']}: pattern must contain a named group (?P<version>...)")
    return [m.group("version") for m in rx.finditer(text) if m.group("version") is not None]


def load_config(root: Path, commit: str | None) -> tuple[list[dict], str, list[str]]:
    """(version locations, changelog path, config errors).

    release.json decides what the check looks at, so it passes the same committed-regular-file gate as every
    other file and is read from the pinned commit; a config that fails the gate is an error (no silent
    fallback to detection).
    """
    cfg_present = present(root, commit, CONFIG_NAME)
    if cfg_present is None:  # never fall back to auto-detection when the config's existence is unknown
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME}: cannot verify whether it is committed (git failed)"]
    if not cfg_present:
        locs = detect_locations(root, commit)
        if not locs:
            return [], DEFAULT_CHANGELOG, [
                f"No version locations registered: create {CONFIG_NAME} with 'version_files' "
                "(package.json, and pyproject.toml / Cargo.toml on Python 3.11+, are detected automatically)"
            ]
        return locs, DEFAULT_CHANGELOG, []
    problem, oid = committed_file_problem(root, CONFIG_NAME, commit)
    if problem:
        return [], DEFAULT_CHANGELOG, [problem]
    try:
        cfg = json.loads(read_committed(root, CONFIG_NAME, oid))
    except json.JSONDecodeError as exc:
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} is not valid JSON: {exc}"]
    except OSError as exc:
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} cannot be read: {exc}"]
    if not isinstance(cfg, dict):
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} must be a JSON object"]
    changelog = cfg.get("changelog", DEFAULT_CHANGELOG)
    errors: list[str] = []
    if not isinstance(changelog, str) or not changelog:
        errors.append(f"{CONFIG_NAME}: 'changelog' must be a non-empty string")
        changelog = DEFAULT_CHANGELOG
    raw_locs = cfg.get("version_files")
    if not isinstance(raw_locs, list) or not raw_locs:
        errors.append(f"{CONFIG_NAME}: 'version_files' must be a non-empty list")
        return [], changelog, errors
    locs: list[dict] = []
    for i, item in enumerate(raw_locs):
        if not (isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("pattern"), str)):
            errors.append(f"{CONFIG_NAME}: version_files[{i}] needs string 'path' and 'pattern'")
            continue
        locs.append({"path": item["path"], "pattern": item["pattern"], "kind": "pattern"})
    return locs, changelog, errors


# Every git call: no optional index refresh, no replacement objects (the pinned commit's real content), and no
# on-demand fetch of missing objects in a partial clone (no network, no writes to the object store; Git 2.45+)
GIT_ARGS = ["git", "--no-optional-locks", "--no-replace-objects"]


def git_env() -> dict:
    return dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    """Run a read-only git query (see GIT_ARGS / git_env)."""
    return subprocess.run(
        [*GIT_ARGS, *args],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", env=git_env(),
    )


LAZY_FETCH_SAFE_GIT = (2, 45)  # GIT_NO_LAZY_FETCH is honoured from Git 2.45 on


def lazy_fetch_problem(root: Path) -> str | None:
    """Why reading objects could fetch from the network (partial clone on Git without GIT_NO_LAZY_FETCH), or None.

    Any doubt (a config query that fails, an unreadable git version) counts as a problem.
    """
    ext = git(root, "config", "--get", "extensions.partialClone")
    remotes = git(root, "config", "--get-regexp", r"^remote\..*\.(promisor|partialclonefilter)$")
    if ext.returncode not in (0, 1) or remotes.returncode not in (0, 1):
        return "Cannot tell whether this is a partial clone (git config failed); refusing to read objects"
    if ext.returncode == 1 and remotes.returncode == 1:
        return None
    m = re.search(r"(\d+)\.(\d+)", git(root, "--version").stdout)
    if m and (int(m.group(1)), int(m.group(2))) >= LAZY_FETCH_SAFE_GIT:
        return None
    return ("Partial clone: reading committed files could fetch from the network; use Git 2.45+ "
            "(GIT_NO_LAZY_FETCH) or a full clone")


def changelog_has_heading(text: str, version: str) -> bool:
    """A real '## v<version>' / '## <version>' / '## [<version>]' heading line, outside fenced code blocks."""
    heading = re.compile(rf"^##[ \t]+(?:\[v?{re.escape(version)}\]|v?{re.escape(version)})(?:[ \t].*)?$")
    fence: str | None = None
    for line in text.split("\n"):
        if fence is None:
            m_open = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
            # CommonMark: a backtick fence's info string may not contain backticks
            if m_open and not (m_open.group(1)[0] == "`" and "`" in m_open.group(2)):
                fence = m_open.group(1)
                continue
            if heading.match(line):
                return True
            continue
        # Inside a fence: only the same character, at least as long, followed by blanks only, closes it
        m_close = re.match(r"^ {0,3}(`{3,}|~{3,})[ \t]*$", line)
        if m_close and m_close.group(1)[0] == fence[0] and len(m_close.group(1)) >= len(fence):
            fence = None
    return False


def committed_entry(root: Path, commit: str, rel: str) -> tuple[str, str] | None:
    """(mode, blob id) of rel in the pinned commit; ('', '') when absent; None when git fails."""
    r = git(root, "-c", "core.quotePath=false", "ls-tree", "-z", "--full-tree", commit, "--", rel)
    if r.returncode != 0:
        return None
    for entry in r.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if path == rel and len(parts) == 3:
            return parts[0], parts[2]
    return "", ""


def read_committed(root: Path, rel: str, oid: str) -> str:
    """Content of a committed blob (never the working-tree file)."""
    r = subprocess.run(
        [*GIT_ARGS, "cat-file", "blob", oid],
        cwd=str(root), capture_output=True, env=git_env(),
    )
    if r.returncode != 0:
        raise OSError(f"git cat-file failed for {rel}")
    return decode_text(r.stdout)


def committed_file_problem(root: Path, rel: str, commit: str | None) -> tuple[str | None, str]:
    """(why rel may NOT be read, blob id). No problem only when git proves rel is a regular file in the commit.

    Applied to every file the check reads (release.json, version files, the changelog).
    """
    try:
        target = inside_repo(root, rel)
    except ValueError as exc:
        return str(exc), ""
    lexical = root / rel
    if lexical.is_symlink() or any(p.is_symlink() for p in lexical.parents if p.is_relative_to(root) and p != root):
        return f"{rel}: must be a regular file, not a symlink", ""
    if commit is None:
        return f"{rel}: cannot verify that it is committed (not a git repository root, or git failed)", ""
    entry = committed_entry(root, commit, target.relative_to(root).as_posix())
    if entry is None:
        return f"{rel}: cannot verify that it is committed (git failed)", ""
    mode, oid = entry
    if not mode:
        return f"{rel}: not committed in HEAD (files read by the check must be committed; staged is not enough)", ""
    if mode not in ("100644", "100755"):
        return f"{rel}: must be a regular file, not a symlink", ""
    return None, oid


def is_repo_root(root: Path) -> bool:
    """The check must run on the repository root: committed paths are looked up relative to it."""
    r = git(root, "rev-parse", "--show-toplevel")
    if r.returncode != 0 or not r.stdout.strip():
        return False
    try:
        return Path(r.stdout.strip()).resolve().samefile(root)
    except OSError:
        return False


def check(root: Path, raw_version: str) -> dict:
    version = normalize_version(raw_version)  # invalid SemVer stops here (ValueError)
    if not root.is_dir():
        raise ValueError(f"Repository directory not found: {root}")
    tag = f"v{version}"
    errors: list[str] = []
    files_report: list[dict] = []
    is_git = git(root, "rev-parse", "--is-inside-work-tree").returncode == 0
    git_ok = is_git and is_repo_root(root)
    checked: list[str] = []  # only the checks that actually ran

    def result() -> dict:
        return {
            "ok": not errors,
            "version": version,
            "tag": tag,
            "commit": commit,
            "checked": checked,
            "version_files": files_report,
            "changelog": changelog,
            "errors": errors,
        }

    commit: str | None = None  # every file is read from this one commit
    changelog = DEFAULT_CHANGELOG
    if is_git and not git_ok:  # refuse at once: nothing else is queried from a subdirectory
        errors.append("Run the check on the repository root (git rev-parse --show-toplevel), not a subdirectory")
        return result()
    lazy = lazy_fetch_problem(root) if git_ok else None
    if lazy:  # stop before any query that could read (and so fetch) objects
        errors.append(lazy)
        return result()
    if git_ok:
        head = git(root, "rev-parse", "-q", "--verify", "HEAD^{commit}")
        if head.returncode == 0 and head.stdout.strip():
            commit = head.stdout.strip()
        else:
            errors.append("No HEAD commit: commit the release first")

    # 1. Version locations: read only committed regular files; values must be SemVer
    locs, changelog, cfg_errors = load_config(root, commit)
    errors.extend(cfg_errors)
    for loc in locs:
        problem, oid = committed_file_problem(root, loc["path"], commit)
        if problem:
            errors.append(problem)
            files_report.append({"path": loc["path"], "found": None})
            continue
        try:
            found = extract_versions(read_committed(root, loc["path"], oid), loc)
        except (OSError, ValueError) as exc:
            msg = str(exc) if isinstance(exc, ValueError) else f"{loc['path']}: cannot be read ({exc})"
            if not msg.startswith(loc["path"]):
                msg = f"{loc['path']}: {msg}"
            errors.append(msg)
            files_report.append({"path": loc["path"], "found": None})
            continue
        valid = [v for v in found if SEMVER_RE.match(v.removeprefix("v"))]
        invalid = len(found) - len(valid)
        values = sorted({v.removeprefix("v") for v in valid})
        files_report.append({"path": loc["path"], "found": values[0] if len(values) == 1 else (values or None)})
        if invalid:
            # Never echo a non-version capture: it may come from a file that should stay private
            errors.append(f"{loc['path']}: {invalid} captured value(s) are not SemVer versions")
        if not found:
            errors.append(f"{loc['path']}: no version found")
        elif values and set(values) != {version}:
            errors.append(f"{loc['path']}: version is {', '.join(values)}, expected {version}")

    checked.append("version_files")

    # 2. Changelog heading (same read gate as version files)
    problem, oid = committed_file_problem(root, changelog, commit)
    if problem:
        errors.append(problem)
    else:
        try:
            if not changelog_has_heading(read_committed(root, changelog, oid), version):
                errors.append(f"{changelog}: no '## v{version}' section (an 'Unreleased' heading does not count)")
        except OSError as exc:
            errors.append(f"{changelog}: cannot be read ({exc})")

    checked.append("changelog")

    # 3. Tags and 4. working tree (untracked files always count, whatever status.showUntrackedFiles says)
    if not is_git:
        errors.append("Not a git repository: cannot check tags or the working tree")
    else:
        # List every tag once instead of looking names up: a lookup's exit code 1 means both "absent" and
        # "could not look" (e.g. a name too long for the filesystem, while the tag sits in packed-refs)
        tags = git(root, "for-each-ref", "--format=%(refname)", "refs/tags/")
        if tags.returncode != 0:
            errors.append("Cannot list tags (git failed)")
        else:
            existing = set(tags.stdout.split("\n"))  # git separates with LF only; str.splitlines() also splits on U+2028 etc.
            for t in (tag, version):
                if f"refs/tags/{t}" in existing:
                    errors.append(f"Tag {t} already exists")
            checked.append("tag")
        st = git(root, "status", "--porcelain", "--untracked-files=normal")
        if st.returncode != 0:
            errors.append(f"git status failed: {st.stderr.strip()}")
        else:
            checked.append("worktree")
            if st.stdout.strip():
                dirty = [l[3:] for l in st.stdout.splitlines() if l.strip()]
                errors.append(f"Working tree is not clean ({len(dirty)} paths, e.g. {dirty[:3]}); commit or stash first")

    return result()


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Read-only release preflight (version files, changelog, tag, worktree).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_chk = sub.add_parser("check", help="Verify a repository is ready to tag <version>; never writes")
    p_chk.add_argument("repo", help="Repository directory")
    p_chk.add_argument("version", help="Target version, e.g. 2.3.0 or v2.3.0")
    args = parser.parse_args()
    root = Path(args.repo).resolve()
    try:
        result = check(root, args.version)
    except Exception as exc:  # always answer in JSON, never with a traceback
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
