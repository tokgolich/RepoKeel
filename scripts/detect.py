#!/usr/bin/env python3
"""Read-only workspace detector & runtime guide for RepoKeel (v2.2.0).

Strictly read-only on the target directory: NEVER writes to target_dir.
Symlink capability probe runs inside the OS temporary directory and cleans up immediately.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from _common import ensure_utf8_stdio, parse_agents_header  # noqa: E402

CURRENT_VERSION = "2026-12-13"
SKILL_VERSION = "2.2.2"

PUBLIC_GIT_HOSTS = {
    "github.com", "gitlab.com", "gitee.com", "codeberg.org", "bitbucket.org",
}

ENGINEERING_FILES = {
    "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml",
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


def read_text_safe(path: Path, limit: int = 8192) -> str:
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


def detect_tech_stack(root: Path) -> tuple[list[str], list[str], set[str]]:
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

    for py_file in ("pyproject.toml", "requirements.txt"):
        pf = root / py_file
        if pf.is_file():
            if "Python" not in stack:
                stack.append("Python")
                cmds.append("pytest")
            deps |= match_dep_tokens(read_text_safe(pf), FINANCE_DEPS | AI_DEPS)

    if (root / "go.mod").is_file():
        stack.append("Go")
        cmds.append("go test ./...")

    return stack, list(dict.fromkeys(cmds)), deps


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
    stack, cmds, deps = detect_tech_stack(root)
    profiles: list[str] = []
    reasons: dict[str, list[str]] = {}

    a_signals = []
    if entry_names & ENGINEERING_FILES:
        a_signals.append(f"files:{sorted(entry_names & ENGINEERING_FILES)[:3]}")
    if dir_names & ENGINEERING_DIRS:
        a_signals.append(f"dirs:{sorted(dir_names & ENGINEERING_DIRS)[:3]}")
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
