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
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from _common import ensure_utf8_stdio  # noqa: E402

CONFIG_NAME = "release.json"
DEFAULT_CHANGELOG = "CHANGELOG.md"
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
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
    """`version = "x"` lines inside the given [sections] of a simple TOML file."""
    found: list[str] = []
    current = ""
    for line in text.split("\n"):
        s = line.strip()
        m_sec = re.match(r"^\[([^\[\]]+)\]\s*(?:#.*)?$", s)
        if m_sec:
            current = m_sec.group(1).strip()
            continue
        if current in sections:
            m = re.match(r"""^version\s*=\s*["']([^"']+)["']\s*(?:#.*)?$""", s)
            if m:
                found.append(m.group(1))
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
        data = json.loads(text)
        v = data.get("version") if isinstance(data, dict) else None
        return [v] if isinstance(v, str) else []
    try:
        rx = re.compile(loc["pattern"], re.M)
    except re.error as exc:
        raise ValueError(f"{loc['path']}: invalid pattern: {exc}") from exc
    if "version" not in rx.groupindex:
        raise ValueError(f"{loc['path']}: pattern must contain a named group (?P<version>...)")
    return [m.group("version") for m in rx.finditer(text)]


def load_config(root: Path) -> tuple[list[dict], str, list[str]]:
    """(version locations, changelog path, config errors)."""
    cfg_path = root / CONFIG_NAME
    if not cfg_path.is_file():
        locs = detect_locations(root)
        if not locs:
            return [], DEFAULT_CHANGELOG, [
                f"No version locations registered: create {CONFIG_NAME} with 'version_files' "
                "(pyproject.toml / package.json / Cargo.toml are detected automatically)"
            ]
        return locs, DEFAULT_CHANGELOG, []
    try:
        cfg = json.loads(read_text(cfg_path))
    except json.JSONDecodeError as exc:
        return [], DEFAULT_CHANGELOG, [f"{CONFIG_NAME} is not valid JSON: {exc}"]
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
    return subprocess.run(
        ["git", *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def check(root: Path, raw_version: str) -> dict:
    version = normalize_version(raw_version)  # invalid SemVer stops here (ValueError)
    tag = f"v{version}"
    errors: list[str] = []
    files_report: list[dict] = []

    # 1. Version locations
    locs, changelog, cfg_errors = load_config(root)
    errors.extend(cfg_errors)
    for loc in locs:
        try:
            found = extract_versions(root, loc)
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
            files_report.append({"path": loc["path"], "found": None})
            continue
        files_report.append({"path": loc["path"], "found": found[0] if len(set(found)) == 1 else found})
        if not found:
            errors.append(f"{loc['path']}: no version found")
        elif set(found) != {version}:
            shown = ", ".join(sorted(set(found)))
            errors.append(f"{loc['path']}: version is {shown}, expected {version}")

    # 2. Changelog heading
    try:
        cl_path = inside_repo(root, changelog)
        heading = re.compile(rf"^##\s+\[?v?{re.escape(version)}\]?(?=\s|$)", re.M)
        if not cl_path.is_file():
            errors.append(f"{changelog}: file not found")
        elif not heading.search(read_text(cl_path)):
            errors.append(f"{changelog}: no '## v{version}' section (an 'Unreleased' heading does not count)")
    except ValueError as exc:
        errors.append(str(exc))

    # 3. Tags and 4. working tree
    if git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        errors.append("Not a git repository: cannot check tags or the working tree")
    else:
        for t in (tag, version):
            if git(root, "rev-parse", "-q", "--verify", f"refs/tags/{t}").returncode == 0:
                errors.append(f"Tag {t} already exists")
        st = git(root, "status", "--porcelain")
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
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
