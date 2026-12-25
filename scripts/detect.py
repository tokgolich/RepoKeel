#!/usr/bin/env python3
"""Read-only workspace detector & runtime guide for RepoKeel (version: SKILL_VERSION).

Strictly read-only on the target directory: NEVER writes to target_dir.
Symlink capability probe runs inside the OS temporary directory and cleans up immediately.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import agent  # noqa: E402
from _common import ensure_utf8_stdio, parse_agents_header  # noqa: E402

CURRENT_VERSION = "2026-12-13"
SKILL_VERSION = "2.12.1"

PUBLIC_GIT_HOSTS = {
    "github.com", "gitlab.com", "gitee.com", "codeberg.org", "bitbucket.org",
}

PYTHON_MANIFESTS = ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile")
PY_SKIP_DIRS = {"venv", "node_modules", "site-packages", "__pycache__"}
PY_SCAN_DEPTH = 2
PY_SCAN_LIMIT = 2000
PY_CONFIG_BYTE_LIMIT = 256 * 1024
DEP_TEXT_LIMIT = 8192

ENGINEERING_FILES = {
    "package.json", *PYTHON_MANIFESTS, "Cargo.toml",
    "go.mod", "pom.xml", "build.gradle", "Makefile", "Dockerfile",
    "docker-compose.yml", "tsconfig.json",
}
ENGINEERING_DIRS = {"src", "crates", "packages", "app", "cli", "backend", "frontend", "cmd", "lib"}

FINANCE_DEPS = {
    "ccxt", "akshare", "tushare", "yfinance", "backtrader", "vectorbt",
    "zipline", "quantlib", "rust_decimal", "stripe", "ta-lib", "talib",
}
FINANCE_DIRS = {"backtest", "portfolio", "trading", "ledger", "quant", "risk"}

CONTENT_DIRS = {"videos", "episodes", "content-ops"}
CONTENT_PREFIXES = ("xiaohongshu-", "douyin-", "youtube-", "bilibili-", "wechat-")

AI_DEPS = {
    "openai", "@anthropic-ai/sdk", "anthropic", "@google/genai", "google-genai",
    "langchain", "langgraph", "llama-index", "@modelcontextprotocol/sdk",
    "mcp", "scrapy", "chromadb", "qdrant-client",
}
AI_DIRS = {"prompts", "evals", "mcp", "agents"}


def run_git(cwd: Path, *args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.returncode, proc.stdout.strip()
    except Exception:
        return 1, ""


def read_text_safe(path: Path, limit: int = DEP_TEXT_LIMIT) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:limit]
    except Exception:
        return ""


def sanitize_remote_url(url: str) -> str:
    """Strip embedded credentials, query strings, and fragments from remote URLs."""
    if not url or "://" not in url:
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except Exception:
        pass
    return url


def extract_remote_host(url: str) -> str:
    if not url:
        return ""
    if "://" in url:
        try:
            return (urlsplit(url).hostname or "").lower()
        except Exception:
            return ""
    # SSH syntax: git@github.com:user/repo.git
    m = re.match(r"^[^@]+@([^:]+):", url)
    return m.group(1).lower() if m else ""


def probe_symlink() -> bool:
    """Test real symlink creation in OS temp dir (never touches target_dir)."""
    if os.environ.get("REPOKEEL_FORCE_NO_SYMLINK") == "1":
        return False
    td = Path(tempfile.mkdtemp(prefix="repokeel-symprobe-"))
    try:
        src = td / "target.txt"
        lnk = td / "link.txt"
        src.write_text("ok", encoding="utf-8")
        lnk.symlink_to("target.txt")
        return lnk.is_symlink() and os.readlink(lnk) == "target.txt"
    except Exception:
        return False
    finally:
        shutil.rmtree(td, ignore_errors=True)


def match_dep_tokens(text: str, candidates: set[str]) -> set[str]:
    found: set[str] = set()
    low = text.lower()
    for dep in candidates:
        if re.search(rf"(?<![a-z0-9_@-]){re.escape(dep)}(?![a-z0-9_-])", low):
            found.add(dep)
    return found


def is_regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def scan_python_sources(root: Path) -> tuple[bool, bool]:
    """Return (has_sources, has_direct_tests) from one bounded breadth-first scan."""
    pending = deque([(root, 0)])
    remaining = PY_SCAN_LIMIT
    has_sources = False
    while pending and remaining:
        directory, depth = pending.popleft()
        in_tests = depth == 1 and directory.name == "tests"  # exact: the command names `-s tests`
        if has_sources and not in_tests:
            continue  # Only direct test files can add information now.
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    remaining -= 1
                    name = entry.name.lower()
                    if name.endswith(".py") and entry.is_file(follow_symlinks=False):
                        has_sources = True
                        if in_tests and name.startswith("test_"):
                            return True, True
                    if not remaining:
                        break
                    if (depth < PY_SCAN_DEPTH and not name.startswith(".")
                            and name not in PY_SKIP_DIRS and entry.is_dir(follow_symlinks=False)):
                        pending.append((Path(entry.path), depth + 1))
        except OSError:
            continue
    return has_sources, False


def read_python_config(path: Path) -> tuple[bool, set[str]]:
    """Look for pytest by line, retaining only the legacy dependency prefix."""
    is_tox = path.name == "tox.ini"
    pattern = re.compile(r"^[ \t]*\[pytest\][ \t]*$" if is_tox else r"\bpytest\b", re.I)
    dep_limit = DEP_TEXT_LIMIT if path.name in ("pyproject.toml", "requirements.txt") else 0
    prefix = ""
    has_pytest = False
    remaining = PY_CONFIG_BYTE_LIMIT
    try:
        # Align buffered reads with the byte cap, including for a single oversized line.
        with path.open("rb", buffering=8192) as stream:
            while remaining:
                raw = stream.readline(remaining)
                if not raw:
                    break
                remaining -= len(raw)
                line = raw.decode("utf-8", errors="ignore").replace("\r\n", "\n")
                if len(prefix) < dep_limit:
                    prefix += line[:dep_limit - len(prefix)]
                if not has_pytest and pattern.search(line):
                    has_pytest = True
                if has_pytest and len(prefix) >= dep_limit:
                    break
    except OSError:
        pass
    deps = match_dep_tokens(prefix, FINANCE_DEPS | AI_DEPS) if prefix else set()
    return has_pytest, deps


def python_test_command(root: Path, has_pytest: bool, has_direct_tests: bool) -> str | None:
    if has_pytest or any(is_regular_file(root / name) for name in ("pytest.ini", "conftest.py")):
        return "pytest"
    tox = root / "tox.ini"
    if is_regular_file(tox) and read_python_config(tox)[0]:
        return "pytest"
    if has_direct_tests:
        return "python3 -m unittest discover -s tests"
    return None


def python_manifests(root: Path) -> set[str]:
    return {name for name in PYTHON_MANIFESTS if is_regular_file(root / name)}


def detect_tech_stack(root: Path, manifests: set[str] | None = None) -> tuple[list[str], list[str], set[str]]:
    stack: list[str] = []
    cmds: list[str] = []
    deps: set[str] = set()

    pkg_json = root / "package.json"
    if pkg_json.is_file():
        stack.append("Node.js / npm")
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore"))
            for sec in ("dependencies", "devDependencies", "peerDependencies"):
                for k in (data.get(sec) or {}).keys():
                    deps.add(k.lower())
            scripts = data.get("scripts") or {}
            for k in ("dev", "build", "test", "lint", "typecheck", "check"):
                if k in scripts:
                    cmds.append(f"npm run {k}")
        except Exception:
            pass

    if (root / "Cargo.toml").is_file():
        stack.append("Rust / Cargo")
        cmds.extend(["cargo check", "cargo test"])
        deps |= match_dep_tokens(read_text_safe(root / "Cargo.toml"), FINANCE_DEPS | AI_DEPS)

    if manifests is None:
        manifests = python_manifests(root)
    has_sources, has_direct_tests = scan_python_sources(root)
    if manifests or has_sources:
        stack.append("Python")
    has_pytest = False
    for name in manifests - {"setup.py"}:
        found_pytest, manifest_deps = read_python_config(root / name)
        has_pytest |= found_pytest
        deps |= manifest_deps
    command = python_test_command(root, has_pytest, has_direct_tests)
    if command:
        cmds.append(command)

    if (root / "go.mod").is_file():
        stack.append("Go")
        cmds.append("go test ./...")

    return stack, list(dict.fromkeys(cmds)), deps


def _configured_search_dirs() -> list[Path] | None:
    """Test-only hook: override common_bin_dirs via REPOKEEL_AGENT_DIRS (os.pathsep-separated)."""
    raw = os.environ.get("REPOKEEL_AGENT_DIRS")
    if raw is None:
        return None
    return [Path(os.path.expanduser(p)) for p in raw.split(os.pathsep) if p]


def _agent_vendor(aid: str, cfg: dict) -> str:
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


def detect_local_agents(search_dirs: list[Path] | None = None) -> tuple[list[dict], str | None]:
    """Stat-only discovery of locally installed configured agents; never runs CLIs or writes files."""
    effective_dirs = _configured_search_dirs() if search_dirs is None else search_dirs
    try:
        agents_map = agent.load_agents()
    except Exception as exc:
        return [], str(exc)

    error: str | None = None
    try:
        state = agent.load_state()
    except Exception as exc:
        error = str(exc)
        state = None

    local_agents: list[dict] = []
    for aid, cfg in agents_map.items():
        binary = agent.find_binary(cfg, search_dirs=effective_dirs)
        if not binary:
            continue
        probed = False
        if state is not None:
            try:
                probed = agent.get_valid_probe(state, aid, cfg, binary) is not None
            except ValueError as exc:
                if error is None:
                    error = str(exc)
        local_agents.append({
            "id": aid,
            "binary": binary,
            "vendor": _agent_vendor(aid, cfg),
            "probed": probed,
        })
    return local_agents, error


def build_guide(info: dict) -> dict:
    steps: list[str] = []
    if info["is_multi_repo_parent"]:
        steps.append("当前目录包含多个独立 Git 子仓库，请进入具体子项目后再初始化。")
    elif info["is_monorepo_subdir"]:
        steps.append(f"当前位于 Monorepo 子目录（Git 根：{info['git_root']}），全局骨架应落根，子包只放局部 AGENTS.md。")
    elif not info["has_existing_governance"]:
        steps.append(
            f"未初始化：调用 bootstrap.py 落地骨架（推荐等级 {info['recommended_tier']}，OSS 模式 {info['recommended_oss_mode']}），随后跑 validate.py 验收。"
        )
    elif info["needs_upgrade"]:
        steps.append("检测到旧版框架：先读 MIGRATIONS.md，再带 --upgrade 执行增量升级并跑 validate.py。")
    else:
        steps.append("仓库已完成治理初始化：可运行 session.py resume 快速接手，或用 dispatch.py 派活/独立审查。")

    if not info["is_git"]:
        steps.append("当前不是 Git 仓库：汇报中提醒用户是否需要 git init，不擅自初始化。")

    return {
        "next_steps": steps,
        "tone_hint": "用自然聊天的口吻向用户汇报结果，不要照念底层脚本命令，也不要堆砌专业术语。",
    }


def detect_workspace(target: Path, summary: str = "", include_guide: bool = False) -> dict:
    root = target.resolve()
    if not root.exists():
        raise FileNotFoundError(f"Target directory does not exist: {root}")

    entries = list(root.iterdir())
    visible_entries = [e for e in entries if e.name not in (".DS_Store", ".git")]
    is_empty = len(visible_entries) == 0

    entry_names = {e.name for e in entries}
    dir_names = {e.name for e in entries if e.is_dir() and not e.name.startswith(".")}

    # Git & Monorepo check
    rc, top = run_git(root, "rev-parse", "--show-toplevel")
    is_git = rc == 0 and bool(top)
    git_root = str(Path(top).resolve()) if is_git else None
    is_monorepo_subdir = bool(is_git and git_root and Path(git_root) != root)

    child_git_repos = [
        e.name for e in entries if e.is_dir() and (e / ".git").exists()
    ]
    is_multi_repo_parent = (not is_git) and len(child_git_repos) > 0

    # Real symlink capability probe (in OS temp dir) intersected with git core.symlinks
    symlinks_supported = probe_symlink()
    if is_git and symlinks_supported:
        rc_sym, val_sym = run_git(root, "config", "--get", "core.symlinks")
        if rc_sym == 0 and val_sym.lower() == "false":
            symlinks_supported = False

    # Existing framework version & files
    agents_file = root / "AGENTS.md"
    existing_version = None
    existing_tier = None
    existing_oss_mode = None
    header_conflict = None
    if agents_file.is_file():
        hdr = parse_agents_header(agents_file.read_text(encoding="utf-8", errors="ignore"))
        header_conflict = hdr["conflict"]
        existing_version = hdr["version"]
        existing_tier = hdr["tier"]
        existing_oss_mode = hdr["oss_mode"]

    has_existing_governance = (
        agents_file.is_file()
        or (root / "HANDOFF.md").is_file()
        or (root / "docs" / "AGENT-PROTOCOL.md").is_file()
    )
    needs_upgrade = bool(
        has_existing_governance
        and (existing_version is None or existing_version < CURRENT_VERSION)
    )

    # OSS detection (no hardcoded personal directory names)
    oss_signals: list[str] = []
    if any(n.lower().startswith("license") for n in entry_names):
        oss_signals.append("license")
    remote_url = ""
    if is_git:
        rc_r, r_out = run_git(root, "remote", "get-url", "origin")
        if rc_r == 0:
            remote_url = sanitize_remote_url(r_out)
            if extract_remote_host(remote_url) in PUBLIC_GIT_HOSTS:
                oss_signals.append("public_remote")
    is_oss = len(oss_signals) > 0
    oss_confidence = "none"
    if "license" in oss_signals:
        oss_confidence = "high"
    elif "public_remote" in oss_signals:
        oss_confidence = "low"
    recommended_oss_mode = "exclude" if (is_oss and is_git) else "none"
    # Upgrades keep the OSS mode already recorded in AGENTS.md (never silently switch gitignore/tracked -> exclude)
    if existing_oss_mode:
        recommended_oss_mode = existing_oss_mode

    # Weighted Profile detection
    manifests = python_manifests(root)
    stack, cmds, deps = detect_tech_stack(root, manifests)
    profiles: list[str] = []
    reasons: dict[str, list[str]] = {}

    a_signals = []
    engineering_files = (entry_names & ENGINEERING_FILES).difference(PYTHON_MANIFESTS) | manifests
    if engineering_files:
        a_signals.append(f"files:{sorted(engineering_files)[:3]}")
    if dir_names & ENGINEERING_DIRS:
        a_signals.append(f"dirs:{sorted(dir_names & ENGINEERING_DIRS)[:3]}")
    if "Python" in stack and not manifests:
        a_signals.append("python_sources")
    if not a_signals and is_empty and re.search(r"开发|后端|前端|应用|网站|脚本|CLI|SDK|工具台|桌面", summary, re.I):
        a_signals.append("summary_empty_dir")
    if a_signals:
        profiles.append("A")
        reasons["A"] = a_signals

    b_signals = []
    if deps & FINANCE_DEPS:
        b_signals.append(f"deps:{sorted(deps & FINANCE_DEPS)}")
    if dir_names & FINANCE_DIRS:
        b_signals.append(f"dirs:{sorted(dir_names & FINANCE_DIRS)}")
    if re.search(r"金融|量化|交易|行情|回测|投资组合|实盘|风控|账务|支付|清结算", summary):
        b_signals.append("summary_finance")
    if b_signals:
        if "A" not in profiles:
            profiles.append("A")
            reasons.setdefault("A", []).append("required_by_B")
        profiles.append("B")
        reasons["B"] = b_signals

    c_signals = []
    if dir_names & CONTENT_DIRS or any(d.startswith(CONTENT_PREFIXES) for d in dir_names):
        c_signals.append("content_dirs")
    if re.search(r"自媒体|博主|视频号|公众号|小红书|抖音|短视频|内容矩阵|虚拟\s*IP", summary, re.I):
        c_signals.append("summary_content")
    if c_signals:
        profiles.append("C")
        reasons["C"] = c_signals

    d_signals = []
    if deps & AI_DEPS:
        d_signals.append(f"deps:{sorted(deps & AI_DEPS)}")
    if dir_names & AI_DIRS:
        d_signals.append(f"dirs:{sorted(dir_names & AI_DIRS)}")
    if "A" in profiles and re.search(r"AI\s*Agent|LLM|RAG|知识库问答|Prompt\s*工程|MCP\s*Server|自动化流水线|定时任务|爬虫|采集", summary, re.I):
        d_signals.append("summary_ai_engineering")
    if d_signals:
        profiles.append("D")
        reasons["D"] = d_signals

    if existing_tier:
        recommended_tier = existing_tier
    elif (root / "tasks").is_dir() and (root / "docs" / "AGENT-PROTOCOL.md").is_file():
        recommended_tier = "parallel"
    elif "A" in profiles and len(dir_names) >= 2:
        recommended_tier = "standard"
    else:
        recommended_tier = "lite"

    governance_dirs = {"docs", "tmp", "tasks", "handoff", "samples", "outputs", "shared"}
    business_dirs = sorted(d for d in dir_names if d not in governance_dirs)

    extra_tools = []
    if (root / ".cursor").exists():
        extra_tools.append("cursor")
    if (root / ".github" / "copilot-instructions.md").is_file():
        extra_tools.append("github-copilot")

    info = {
        "target_dir": str(root),
        "project_name": root.name,
        "skill_version": SKILL_VERSION,
        "current_framework_version": CURRENT_VERSION,
        "is_empty": is_empty,
        "is_git": is_git,
        "git_root": git_root,
        "is_monorepo_subdir": is_monorepo_subdir,
        "is_multi_repo_parent": is_multi_repo_parent,
        "child_git_repos": sorted(child_git_repos),
        "is_oss": is_oss,
        "oss_signals": oss_signals,
        "oss_confidence": oss_confidence,
        "remote_url": remote_url,
        "existing_oss_mode": existing_oss_mode,
        "agents_header_conflict": header_conflict,
        "recommended_oss_mode": recommended_oss_mode,
        "symlinks_supported": symlinks_supported,
        "has_existing_governance": has_existing_governance,
        "existing_framework_version": existing_version,
        "needs_upgrade": needs_upgrade,
        "tech_stack": stack or ["[待选型，进入 A 档设计时确定]"],
        "detected_commands": cmds,
        "business_dirs": business_dirs,
        "recommended_profiles": profiles,
        "profile_reasons": reasons,
        "recommended_tier": recommended_tier,
        "extra_tools": extra_tools,
    }
    if include_guide:
        info["guide"] = build_guide(info)
        local_agents, local_agents_error = detect_local_agents()
        info["local_agents"] = local_agents
        if local_agents_error:
            info["local_agents_error"] = local_agents_error
    return info


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Read-only workspace detector for RepoKeel.")
    parser.add_argument("target_dir", nargs="?", default=".", help="Target workspace directory")
    parser.add_argument("--summary", default="", help="Optional one-line project summary from user")
    parser.add_argument("--guide", action="store_true", help="Include runtime next-step guidance")
    args = parser.parse_args()

    try:
        info = detect_workspace(Path(args.target_dir), summary=args.summary, include_guide=args.guide)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
