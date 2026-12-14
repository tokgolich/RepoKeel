#!/usr/bin/env python3
"""Read-only release preflight for RepoKeel.

`check <dir> <version>` verifies, without writing anything, that a repository is ready to be tagged:

1. <version> is valid SemVer 2.0 (an optional leading 'v' is accepted; tags are always 'v<version>')
2. every registered version location holds exactly <version>
3. the changelog has a '## v<version>' / '## <version>' / '## [<version>]' heading ('Unreleased' does not count)
4. neither tag 'v<version>' nor '<version>' exists
5. the working tree is clean (ignored files do not count)

Version locations come from `release.json` at the repository root:

    {"version_files": [{"path": "SKILL.md", "pattern": "^# RepoKeel（v(?P<version>[^）]+)）"}],
     "changelog": "CHANGELOG.md"}

Without it, pyproject.toml ([project] / [tool.poetry]), package.json and Cargo.toml ([package]) are detected.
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


def read_text(path: Path) -> str:
    """Read a text file tolerating a UTF-8 BOM and CRLF line endings (Windows checkouts)."""
    return path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")


def normalize_version(raw: str) -> str:
    v = raw.strip()
    if v[:1] in ("v", "V"):
        v = v[1:]
    if not SEMVER_RE.match(v):
        raise ValueError(f"Not a SemVer 2.0 version: '{raw}' (expected e.g. 2.3.0 or 2.3.0-rc.1)")
    return v


def inside_repo(root: Path, rel: str) -> Path:
    if not rel or Path(rel).is_absolute():
        raise ValueError(f"version file path must be relative to the repository: '{rel}'")
    p = (root / rel).resolve()
    if not p.is_relative_to(root):
        raise ValueError(f"version file path escapes the repository: '{rel}'")
    return p


def toml_section_version(text: str, sections: tuple[str, ...]) -> list[str]:
    """`version` values of ALL the given [sections] of a TOML file (several sections may each declare one;
    the caller then requires them to agree).

    Uses tomllib (Python 3.11+). On 3.10 a conservative line parser is used; because it cannot track
    multi-line strings reliably, a file containing triple quotes is refused instead of being guessed.
    """
    try:
        import tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        tomllib = None
    found: list[str] = []
    if tomllib is not None:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"invalid TOML: {exc}") from exc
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
    if '"""' in text or "'''" in text:
        raise ValueError(
            "multi-line TOML strings cannot be parsed reliably without tomllib (Python 3.11+); "
            "use Python 3.11+ or register the version location in release.json"
        )
    current = ""
    for line in text.split("\n"):
        s = line.strip()
        if s.startswith("[["):
            current = ""  # array of tables: never a package/project table
            continue
        m_sec = re.match(r"^\[([^\[\]]+)\]\s*(?:#.*)?$", s)
        if m_sec:
            current = m_sec.group(1).strip()
            continue
        # Dotted keys (project.version = ..., version.workspace = ...) are not parsed: refuse instead of guessing
        if re.match(r"""^(?:[\w"'-]+\.)+["']?version["']?\s*=""", s) and (current in sections or current == ""):
            raise ValueError("dotted TOML keys cannot be parsed without tomllib (Python 3.11+); register the version in release.json")
        if current in sections and re.match(r"""^["']?version["']?\s*\.""", s):
            raise ValueError(f"[{current}] version is not a plain string; register the real location in release.json")
        if current in sections:
            m = re.match(r"""^(?:version|"version"|'version')\s*=\s*(.+)$""", s)
            if m:
                mv = re.match(r"""^(["'])([^"']*)\1\s*(?:#.*)?$""", m.group(1))
                if not mv:
                    raise ValueError(f"[{current}] declares a version that is not a plain string; register it in release.json")
                found.append(mv.group(2))
    return found


def detect_locations(root: Path) -> list[dict]:
    """Built-in version locations used when release.json is absent."""
    locs: list[dict] = []
    if (root / "pyproject.toml").is_file():
        locs.append({"path": "pyproject.toml", "kind": "pyproject"})
    if (root / "package.json").is_file():
        locs.append({"path": "package.json", "kind": "package.json"})
    if (root / "Cargo.toml").is_file():
        locs.append({"path": "Cargo.toml", "kind": "cargo"})
    return locs


def extract_versions(root: Path, loc: dict) -> list[str]:
    path = inside_repo(root, loc["path"])
    if not path.is_file():
        raise FileNotFoundError(f"{loc['path']}: file not found")
    text = read_text(path)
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


def load_config(root: Path) -> tuple[list[dict], str, list[str]]:
    """(version locations, changelog path, config errors)."""
    cfg_path = root / CONFIG_NAME
    if not (cfg_path.exists() or cfg_path.is_symlink()):
        locs = detect_locations(root)
        if not locs:
            return [], DEFAULT_CHANGELOG, [
                f"No version locations registered: create {CONFIG_NAME} with 'version_files' "
                "(pyproject.toml / package.json / Cargo.toml are detected automatically)"
            ]
        return locs, DEFAULT_CHANGELOG, []
    if not cfg_path.resolve().is_relative_to(root) or not cfg_path.is_file():
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} must be a regular file inside the repository"]
    try:
        cfg = json.loads(read_text(cfg_path))
    except json.JSONDecodeError as exc:
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} is not valid JSON: {exc}"]
    except OSError as exc:
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} cannot be read: {exc.strerror or exc}"]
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


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    """Run a git query that never writes: --no-optional-locks stops `git status` from refreshing the index."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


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


def committed_mode(root: Path, rel: str) -> str | None:
    """Git file mode of rel in HEAD ('100644', '120000' for a symlink...), '' when absent; None when git fails."""
    r = git(root, "-c", "core.quotePath=false", "ls-tree", "-z", "--full-tree", "HEAD", "--", rel)
    if r.returncode != 0:
        return None
    for entry in r.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        if path == rel and meta:
            return meta.split()[0]
    return ""


def committed_file_problem(root: Path, rel: str, git_ok: bool) -> str | None:
    """Why a repository file may NOT be read, or None when git proves it is a regular file committed in HEAD.

    Applied to every file the check reads (version files and the changelog), so no path - including two
    config entries pointing at the same file - can make the check read an ignored, private or staged file.
    """
    try:
        target = inside_repo(root, rel)
    except ValueError as exc:
        return str(exc)
    lexical = root / rel
    if lexical.is_symlink() or any(p.is_symlink() for p in lexical.parents if p.is_relative_to(root) and p != root):
        return f"{rel}: must be a regular file, not a symlink"
    if not git_ok:
        return f"{rel}: cannot verify that it is committed (not a git repository root, or git failed)"
    mode = committed_mode(root, target.relative_to(root).as_posix())
    if mode is None:
        return f"{rel}: cannot verify that it is committed (git failed)"
    if not mode:
        return f"{rel}: not committed in HEAD (files read by the check must be committed; staged is not enough)"
    if mode not in ("100644", "100755"):
        return f"{rel}: must be a regular file, not a symlink"
    return None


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
    if is_git and not git_ok:
        errors.append("Run the check on the repository root (git rev-parse --show-toplevel), not a subdirectory")

    # 1. Version locations: read only committed regular files; values must be SemVer
    locs, changelog, cfg_errors = load_config(root)
    errors.extend(cfg_errors)
    for loc in locs:
        problem = committed_file_problem(root, loc["path"], git_ok)
        if problem:
            errors.append(problem)
            files_report.append({"path": loc["path"], "found": None})
            continue
        try:
            found = extract_versions(root, loc)
        except (OSError, ValueError) as exc:
            msg = str(exc) if isinstance(exc, ValueError) else f"{loc['path']}: cannot be read ({exc.strerror or exc})"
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

    # 2. Changelog heading (same read gate as version files)
    problem = committed_file_problem(root, changelog, git_ok)
    if problem:
        errors.append(problem)
    else:
        try:
            if not changelog_has_heading(read_text(inside_repo(root, changelog)), version):
                errors.append(f"{changelog}: no '## v{version}' section (an 'Unreleased' heading does not count)")
        except OSError as exc:
            errors.append(f"{changelog}: cannot be read ({exc.strerror or exc})")

    # 3. Tags and 4. working tree (untracked files always count, whatever status.showUntrackedFiles says)
    if not is_git:
        errors.append("Not a git repository: cannot check tags or the working tree")
    else:
        for t in (tag, version):
            if git(root, "rev-parse", "-q", "--verify", f"refs/tags/{t}").returncode == 0:
                errors.append(f"Tag {t} already exists")
        st = git(root, "status", "--porcelain", "--untracked-files=normal")
        if st.returncode != 0:
            errors.append(f"git status failed: {st.stderr.strip()}")
        elif st.stdout.strip():
            dirty = [l[3:] for l in st.stdout.splitlines() if l.strip()]
            errors.append(f"Working tree is not clean ({len(dirty)} paths, e.g. {dirty[:3]}); commit or stash first")

    return {
        "ok": not errors,
        "version": version,
        "tag": tag,
        "checked": ["version_files", "changelog", "tag", "worktree"],
        "version_files": files_report,
        "changelog": changelog,
        "errors": errors,
    }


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
