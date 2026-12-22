#!/usr/bin/env python3
"""Build the RepoKeel static documentation site for GitHub Pages.

Zero external dependencies (Python 3.10+ standard library only).
Outputs:
  - index.html (English primary landing & docs, with JSON-LD SoftwareApplication + FAQPage)
  - zh/index.html (Simplified Chinese mirror, localized JSON-LD + hreflang)
  - 404.html
  - llms.txt & llms-full.txt (agent/LLM-friendly curated index & digest)
  - sitemap.xml & robots.txt & .nojekyll
  - assets/social-preview.png & assets/demo.gif (when present)
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

SITE_URL = "https://tokgolich.github.io/RepoKeel"
REPO_URL = "https://github.com/tokgolich/RepoKeel"
RAW_BASE = "https://raw.githubusercontent.com/tokgolich/RepoKeel/main"


def read_versions(root: Path) -> tuple[str, str, int]:
    detect_txt = (root / "scripts" / "detect.py").read_text(encoding="utf-8")
    m_skill = re.search(r'^SKILL_VERSION\s*=\s*"([^"]+)"', detect_txt, re.MULTILINE)
    m_fw = re.search(r'^CURRENT_VERSION\s*=\s*"([^"]+)"', detect_txt, re.MULTILINE)
    skill_ver = m_skill.group(1) if m_skill else "0.0.0"
    fw_ver = m_fw.group(1) if m_fw else ""
    test_file = root / "tests" / "test_skill.py"
    test_count = 0
    if test_file.is_file():
        test_count = len(re.findall(r"^\s+def test_[a-zA-Z0-9_]+\(", test_file.read_text(encoding="utf-8"), re.MULTILINE))
    return skill_ver, fw_ver, test_count


def last_modified_date(root: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "log", "-1", "--format=%cs"], cwd=str(root), stderr=subprocess.DEVNULL, text=True
        ).strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", out):
            return out
    except Exception:
        pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


SHARED_CSS = """
:root {
  --bg: #0b101b;
  --surface: #111827;
  --surface-2: #172033;
  --border: rgba(148, 163, 184, 0.20);
  --text: #eef2f7;
  --muted: #94a3b8;
  --accent: #38bdf8;
  --accent-2: #818cf8;
  --ok: #34d399;
  --warn: #fbbf24;
  --code-bg: #080d17;
}
@media (prefers-color-scheme: light) {
  :root {
    --bg: #f8fafc;
    --surface: #ffffff;
    --surface-2: #f1f5f9;
    --border: rgba(15, 23, 42, 0.12);
    --text: #0f172a;
    --muted: #475569;
    --accent: #0284c7;
    --accent-2: #4f46e5;
    --ok: #059669;
    --warn: #d97706;
    --code-bg: #0f172a;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, "Noto Sans SC", sans-serif;
  line-height: 1.65;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.wrap { max-width: 980px; margin: 0 auto; padding: 0 22px; }
header.nav {
  position: sticky; top: 0; z-index: 20;
  backdrop-filter: blur(12px);
  background: color-mix(in srgb, var(--bg) 86%, transparent);
  border-bottom: 1px solid var(--border);
}
.nav-inner {
  display: flex; align-items: center; justify-content: space-between;
  height: 60px; gap: 16px;
}
.brand { font-weight: 800; font-size: 18px; letter-spacing: -0.02em; color: var(--text); }
.brand span { color: var(--accent); }
.nav-links { display: flex; flex-wrap: wrap; align-items: center; gap: 18px; font-size: 14px; }
.nav-links a { color: var(--muted); font-weight: 500; }
.nav-links a:hover { color: var(--text); }
.hero { padding: 56px 0 36px; }
.pill {
  display: inline-flex; align-items: center; gap: 8px;
  padding: 5px 12px; border-radius: 999px;
  background: color-mix(in srgb, var(--accent) 12%, transparent);
  border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px; font-weight: 600; color: var(--accent);
}
h1 {
  margin: 16px 0 12px;
  font-size: clamp(32px, 5vw, 52px);
  line-height: 1.1; letter-spacing: -0.03em;
}
.lead { font-size: 19px; color: var(--muted); max-width: 780px; margin: 0 0 24px; }
.install-box {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  background: var(--code-bg); color: #f8fafc;
  border: 1px solid var(--border); border-radius: 12px;
  padding: 14px 18px; max-width: 660px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 15px;
}
.install-box code { color: #f8fafc; overflow-x: auto; }
.install-box .prompt { color: #38bdf8; margin-right: 8px; user-select: none; }
.btn {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 8px 14px; border-radius: 8px; font-size: 13px; font-weight: 600;
  border: 1px solid var(--border); cursor: pointer;
  background: var(--surface); color: var(--text);
}
.btn-primary {
  background: var(--accent); color: #08101c; border-color: transparent;
}
.btn-primary:hover { filter: brightness(1.08); text-decoration: none; }
.cta-row { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 18px; }
.demo-frame {
  margin-top: 32px; border-radius: 14px; overflow: hidden;
  border: 1px solid var(--border); background: #1e1e2e;
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.28);
}
.demo-frame img { display: block; width: 100%; height: auto; }
section { padding: 36px 0; border-top: 1px solid var(--border); }
h2 { font-size: 26px; letter-spacing: -0.02em; margin: 0 0 16px; }
h3 { font-size: 18px; margin: 22px 0 8px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; }
.card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px;
}
.card-tag {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; font-weight: 700;
  color: var(--accent); text-transform: uppercase; letter-spacing: 0.05em;
}
.card h3 { margin: 8px 0 6px; font-size: 17px; }
.card p { margin: 0; font-size: 14px; color: var(--muted); }
table {
  width: 100%; border-collapse: collapse; margin: 14px 0; font-size: 14px;
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px; overflow: hidden;
}
th, td { padding: 11px 14px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
th { background: var(--surface-2); font-weight: 700; }
tr:last-child td { border-bottom: none; }
pre {
  background: var(--code-bg); color: #e2e8f0; padding: 16px 18px; border-radius: 10px;
  overflow-x: auto; font-size: 13.5px; line-height: 1.55; border: 1px solid var(--border);
}
code { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 0.92em; }
.note {
  padding: 14px 16px; border-radius: 10px; border-left: 4px solid var(--accent);
  background: var(--surface); color: var(--muted); font-size: 14px; margin-top: 14px;
}
.faq-item {
  background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
  padding: 16px 18px; margin-bottom: 12px;
}
.faq-item h3 { margin: 0 0 6px; font-size: 16px; }
.faq-item p { margin: 0; color: var(--muted); font-size: 14.5px; }
footer {
  padding: 36px 0 48px; border-top: 1px solid var(--border);
  color: var(--muted); font-size: 13.5px; display: flex; flex-wrap: wrap; justify-content: space-between; gap: 12px;
}
""".strip()


EN_CONTENT = {
    "lang": "en",
    "canonical": f"{SITE_URL}/",
    "alt_href": f"{SITE_URL}/zh/",
    "alt_label": "简体中文",
    "asset_prefix": "./assets",
    "title": "RepoKeel — Cross-Agent Handoff, Worktree Isolation & Read-Only Review Skill",
    "meta_desc": (
        "Lightweight zero-dependency Agent Skill (Python 3.10+, MIT) for Claude Code, Codex CLI, Gemini CLI & "
        "Antigravity: cross-agent handoff, isolated git worktree dispatch, strictly read-only review & clean OSS governance."
    ),
    "pill_fmt": "AGENT SKILL · v{ver} · PYTHON 3.10+ · ZERO DEPS · {tests} TESTS · MIT",
    "h1": "One repo. One keel. Every agent.",
    "lead": (
        "RepoKeel is a lightweight, zero-dependency Agent Skill for Claude Code, Codex CLI, Gemini CLI, and Antigravity. "
        "It solves context loss when switching coding agents, file conflicts during parallel edits, and dirty git status in open-source repos."
    ),
    "copy_btn": "Copy",
    "copied_btn": "Copied!",
    "cta_gh": "Star on GitHub",
    "cta_spec": "Read SKILL.md",
    "cta_llms": "llms.txt (For AI)",
    "demo_alt": "RepoKeel CLI demo: zero-pollution OSS bootstrap, clean git status, resume, and strict validation",
    "pillars_h2": "What RepoKeel Solves at the Repository Layer",
    "pillars": [
        ("RELAY", "Cross-Agent Handoff", "Single-source AGENTS.md with CLAUDE.md / GEMINI.md symlinks (or @AGENTS.md on Windows), HANDOFF.md dashboard, and append-only handoff/ logs."),
        ("ISOLATED", "Parallel Worktree Dispatch", "Atomic task claiming via isolated GIT_INDEX_FILE, automatic .worktrees/<task> isolation, and post-run write_scope verification."),
        ("READ-ONLY", "Tamper-Evident Review & ask --only", "Disposable read-only copy outside your repo, escaping-symlink protection, ToolSearch preservation to prevent MCP token bloat, and readonly_tainted latch."),
        ("CLEAN OSS", "Zero-Pollution Open-Source Mode", "Auto-detects OSS repos and writes root-anchored rules to .git/info/exclude plus local docs/internal/, keeping public git status and README untouched."),
    ],
    "install_h2": "10-Second Install",
    "install_code": """# Option 1: Agent Skills CLI (recommended, cross-agent)
npx skills add tokgolich/RepoKeel

# Option 2: Claude Code Plugin Marketplace (one-step)
/plugin install repokeel --marketplace tokgolich/RepoKeel

# Option 3: Clone & symlink once
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel""",
    "compare_h2": "RepoKeel vs. Alternatives",
    "compare_headers": ["Dimension", "Hand-written AGENTS.md", "Heavy Multi-Agent Frameworks", "RepoKeel"],
    "compare_rows": [
        ["Cross-CLI handoff", "Manual copy-paste", "Server / DB required", "One-line resume / handoff + single-source symlinks"],
        ["Parallel edit safety", "None", "Custom daemon & queue", "Atomic GIT_INDEX_FILE claims + .worktrees/ + write_scope"],
        ["Read-only review", "Prompt-only", "Varies", "Disposable copy outside repo + hash check + taint latch"],
        ["Public OSS cleanliness", "Pollutes git status", "Adds config directories", "Root-anchored .git/info/exclude + local docs/internal/"],
        ["Dependencies", "None", "Node / Docker / API keys", "Python 3.10+ stdlib only, zero external deps"],
    ],
    "not_for": (
        "When NOT to use RepoKeel: RepoKeel intentionally stays a lightweight single-repository contract, isolation, and gate layer. "
        "For multi-repo schedulers, background task queues, or billing/quota orchestration, pair it with an outer orchestrator."
    ),
    "faq_h2": "Frequently Asked Questions",
    "faqs": [
        (
            "How do I share context and hand off tasks between Claude Code and Codex CLI?",
            "Run session.py handoff (or tell your agent to write a handoff) to append a structured per-agent log under handoff/ and refresh HANDOFF.md. When opening the repo in Codex, Claude Code, Gemini CLI, or Antigravity next time, session.py resume briefs the new agent read-only on locked decisions, dirty files, and active tasks in seconds.",
        ),
        (
            "How do I run multiple AI coding agents in parallel with git worktrees without conflicts?",
            "Use the Parallel governance tier with scoped task cards (task.py new ... --scope src/auth/). dispatch.py work atomically claims the card via an isolated GIT_INDEX_FILE, creates .worktrees/<task>, and verifies post-run diffs against write_scope.",
        ),
        (
            "How do I use AGENTS.md and HANDOFF.md in an open-source repo without polluting git status?",
            "RepoKeel auto-detects open-source repositories via LICENSE or public remotes and defaults to --oss-mode exclude, writing root-anchored patterns to .git/info/exclude and keeping draft specs in local docs/internal/ without touching .gitignore or README.md.",
        ),
        (
            "How do I run a strictly read-only code review or inspect files in a huge repo without burning tokens?",
            "Use dispatch.py review for diff reviews or dispatch.py ask --to claude --only <relative-path> for targeted files (including explicitly listed files in git-ignored tmp/). Both run in a disposable copy outside your repo, preserve ToolSearch so Claude Code keeps deferred MCP loading, and reject symlinks or credential files.",
        ),
        (
            "Does RepoKeel require Node.js, Docker, or extra API keys?",
            "No. All 10 scripts use Python 3.10+ standard library only with zero third-party packages and invoke the local AI CLIs you already installed. npx skills add is only an optional one-line installer.",
        ),
    ],
    "cli_h2": "Direct CLI & CI Commands",
    "cli_code_fmt": """python3 scripts/detect.py /path/to/repo --guide
python3 scripts/bootstrap.py /path/to/repo --summary "One-line summary" --dry-run
python3 scripts/validate.py /path/to/repo --strict
python3 scripts/session.py resume /path/to/repo --agent codex
python3 scripts/dispatch.py review /path/to/repo --to claude
python3 scripts/dispatch.py ask /path/to/repo --to claude --only README.md --prompt "Summarize this file"
python3 tests/test_skill.py   # {tests} offline scenarios""",
    "footer_left_fmt": "RepoKeel v{ver} (framework {fw}) · MIT License · Python 3.10+ stdlib only",
}

ZH_CONTENT = {
    "lang": "zh-Hans",
    "canonical": f"{SITE_URL}/zh/",
    "alt_href": f"{SITE_URL}/",
    "alt_label": "English",
    "asset_prefix": "../assets",
    "title": "RepoKeel — 多 AI 编程助手跨工具接力、隔离 worktree 派活与只读审查 Skill",
    "meta_desc": (
        "面向 Claude Code、Codex CLI、Gemini CLI 与 Antigravity 的零依赖轻量级 Agent Skill（Python 3.10+，MIT）："
        "跨助手接力交接、隔离 git worktree 并行、严格只读独立审查与开源仓零污染治理。"
    ),
    "pill_fmt": "AGENT SKILL · v{ver} · PYTHON 3.10+ · 零依赖 · {tests} 场景测试 · MIT",
    "h1": "一个仓库，一条龙骨，所有 AI 助手无缝协作。",
    "lead": (
        "RepoKeel 是面向 Claude Code、Codex CLI、Gemini CLI 与 Antigravity 的零依赖轻量级 Agent Skill。"
        "专注在仓库层解决换助手失忆、多 Agent 并行改文件撞车、以及给开源仓写本地协作笔记弄脏 git status 三大日常痛点。"
    ),
    "copy_btn": "复制命令",
    "copied_btn": "已复制！",
    "cta_gh": "前往 GitHub 点 Star",
    "cta_spec": "查看 SKILL.md",
    "cta_llms": "llms.txt（AI 索引）",
    "demo_alt": "RepoKeel 终端演示：开源仓零污染初始化、保持 git status 干净、跨 Agent 接手与严格校验",
    "pillars_h2": "在仓库层解决 4 个核心工程问题",
    "pillars": [
        ("接力交接", "单源规范 + 只追加日志", "单源 AGENTS.md 配合 CLAUDE.md / GEMINI.md 软链（Windows 自动降级 @AGENTS.md）、HANDOFF.md 看板与分 Agent 只追加 handoff/ 日志。"),
        ("隔离并行", "原子认领 + 独立 worktree", "基于独立 GIT_INDEX_FILE 原子认领任务卡，自动创建 .worktrees/<任务> 物理隔离目录，并在执行后核验 write_scope 越界。"),
        ("严格只读", "一次性副本 + ask --only", "ask / review 在仓库外一次性副本运行、跳过逃逸软链、保留 ToolSearch 防 MCP Token 暴涨，写过一次即永久熔断（readonly_tainted）。"),
        ("开源洁净", "开源仓零污染模式", "自动识别开源仓，将协作文件与本地过程文档 docs/internal/ 根锚定写入 .git/info/exclude，公开仓 git status 与 README 100% 干净。"),
    ],
    "install_h2": "10 秒安装",
    "install_code": """# 方式一：Agent Skills 标准命令（推荐，跨工具通用）
npx skills add tokgolich/RepoKeel

# 方式二：Claude Code 插件市场一步安装
/plugin install repokeel --marketplace tokgolich/RepoKeel

# 方式三：手动克隆并软链（多工具共享同一份）
git clone https://github.com/tokgolich/RepoKeel.git ~/.skills/repokeel
ln -s ~/.skills/repokeel ~/.claude/skills/repokeel
ln -s ~/.skills/repokeel ~/.codex/skills/repokeel
ln -s ~/.skills/repokeel ~/.gemini/config/skills/repokeel""",
    "compare_h2": "同类方案对比",
    "compare_headers": ["维度", "纯手写 AGENTS.md", "重型多 Agent 编排框架", "RepoKeel"],
    "compare_rows": [
        ["跨工具接力", "手动复制上下文", "需搭服务端/数据库", "一句话 resume / handoff + 单源软链"],
        ["并行防撞车", "无保护", "需常驻调度进程", "独立 GIT_INDEX_FILE 原子认领 + .worktrees/ + 写入边界检查"],
        ["只读审查", "靠提示词约束", "视实现而定", "仓库外一次性副本 + 哈希核验 + 写过即熔断"],
        ["开源仓卫生", "弄脏 git status", "常新增配置目录", "根锚定 .git/info/exclude + 本地 docs/internal/"],
        ["运行依赖", "无", "Node / Docker / 额外 Key", "纯 Python 3.10+ 标准库，零外部依赖"],
    ],
    "not_for": (
        "什么时候不该用 RepoKeel？RepoKeel 刻意保持单仓库、轻量级契约/隔离/门禁底座的定位；"
        "如需常驻任务队列、跨多仓调度或额度管理平台，建议搭配外层编排系统使用。"
    ),
    "faq_h2": "常见问题（FAQ）",
    "faqs": [
        (
            "昨天用 Claude Code 写到一半，今天换 Codex 怎么无缝接手？",
            "收尾时让助手跑 session.py handoff（或直接说“写交接”），按 Agent 追加写入 handoff/ 并刷新 HANDOFF.md；次日换任意助手打开仓库，运行 session.py resume 即可秒级只读掌握已锁决策、未提交改动与活跃任务。",
        ),
        (
            "多个 AI 编程助手怎么用 git worktree 并行写代码不撞车？",
            "启用 Parallel 档并建带 --scope 的任务卡，用 dispatch.py work --worktree 派活：通过独立 GIT_INDEX_FILE 原子认领、自动开独立 .worktrees/ 隔离目录，并在执行后核验写入边界。",
        ),
        (
            "在开源项目里怎么用 AGENTS.md 和 HANDOFF.md 而不污染 git status？",
            "RepoKeel 通过 LICENSE 或公开 remote 自动识别开源仓并默认采用 --oss-mode exclude，将所有本地协作文件与 docs/internal/ 根锚定写入 .git/info/exclude，绝不改动 .gitignore 或 README.md。",
        ),
        (
            "怎么在超大仓库里让 Claude 严格只读审查或看 tmp/ 产物，同时避免 Token 暴涨？",
            "diff 审查用 dispatch.py review，超大仓或需看被忽略的 tmp/ 产物用 dispatch.py ask --to claude --only <相对路径>。均在仓库外一次性副本运行，内置模板保留 ToolSearch 维持 MCP 延迟加载，并自动拒绝软链与敏感凭据文件。",
        ),
        (
            "运行 RepoKeel 需要安装 Node.js、Docker 或额外 API Key 吗？",
            "不需要。10 个核心脚本全部使用 Python 3.10+ 纯标准库，零第三方依赖，直接调用本机已登录的 AI CLI（npx skills add 仅为可选一键安装命令）。",
        ),
    ],
    "cli_h2": "进阶：底层脚本与回归测试",
    "cli_code_fmt": """python3 scripts/detect.py /path/to/repo --guide
python3 scripts/bootstrap.py /path/to/repo --summary "一句话定位" --dry-run
python3 scripts/validate.py /path/to/repo --strict
python3 scripts/session.py resume /path/to/repo --agent codex
python3 scripts/dispatch.py review /path/to/repo --to claude
python3 scripts/dispatch.py ask /path/to/repo --to claude --only README.md --prompt "总结该文件"
python3 tests/test_skill.py   # {tests} 场景离线回归测试""",
    "footer_left_fmt": "RepoKeel v{ver}（框架 {fw}）· MIT 协议 · Python 3.10+ 纯标准库",
}


def render_page(cfg: dict, skill_ver: str, fw_ver: str, test_count: int) -> str:
    esc = html.escape
    pill = cfg["pill_fmt"].format(ver=skill_ver, tests=test_count)
    cli_code = cfg["cli_code_fmt"].format(tests=test_count)
    footer_left = cfg["footer_left_fmt"].format(ver=skill_ver, fw=fw_ver)
    og_img = f"{SITE_URL}/assets/social-preview.png"

    json_ld = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "SoftwareApplication",
                "name": "RepoKeel",
                "applicationCategory": "DeveloperApplication",
                "operatingSystem": "macOS, Linux, Windows",
                "softwareVersion": skill_ver,
                "license": "https://opensource.org/licenses/MIT",
                "url": cfg["canonical"],
                "codeRepository": REPO_URL,
                "description": cfg["meta_desc"],
                "image": og_img,
                "programmingLanguage": "Python",
                "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": q,
                        "acceptedAnswer": {"@type": "Answer", "text": a},
                    }
                    for q, a in cfg["faqs"]
                ],
            },
        ],
    }
    ld_str = json.dumps(json_ld, ensure_ascii=False, indent=2).replace("</", "<\\/")

    cards_html = "\n".join(
        f'<div class="card"><div class="card-tag">{esc(tag)}</div>'
        f"<h3>{esc(title)}</h3><p>{esc(body)}</p></div>"
        for tag, title, body in cfg["pillars"]
    )
    th_html = "".join(f"<th>{esc(h)}</th>" for h in cfg["compare_headers"])
    tr_html = "\n".join(
        "<tr>"
        + "".join(
            f"<td><strong>{esc(c)}</strong></td>" if idx == len(row) - 1 else f"<td>{esc(c)}</td>"
            for idx, c in enumerate(row)
        )
        + "</tr>"
        for row in cfg["compare_rows"]
    )
    faq_html = "\n".join(
        f'<div class="faq-item"><h3>{esc(q)}</h3><p>{esc(a)}</p></div>'
        for q, a in cfg["faqs"]
    )

    return f"""<!doctype html>
<html lang="{esc(cfg['lang'])}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="google-site-verification" content="w11EW4RDly0C69i8va67K94T5vpl7D2ulX8yDTcMQ6E" />
  <title>{esc(cfg['title'])}</title>
  <meta name="description" content="{esc(cfg['meta_desc'])}" />
  <link rel="canonical" href="{esc(cfg['canonical'])}" />
  <link rel="alternate" hreflang="en" href="{SITE_URL}/" />
  <link rel="alternate" hreflang="zh-Hans" href="{SITE_URL}/zh/" />
  <link rel="alternate" hreflang="x-default" href="{SITE_URL}/" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="RepoKeel" />
  <meta property="og:title" content="{esc(cfg['title'])}" />
  <meta property="og:description" content="{esc(cfg['meta_desc'])}" />
  <meta property="og:url" content="{esc(cfg['canonical'])}" />
  <meta property="og:image" content="{og_img}" />
  <meta property="og:image:width" content="1280" />
  <meta property="og:image:height" content="640" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{esc(cfg['title'])}" />
  <meta name="twitter:description" content="{esc(cfg['meta_desc'])}" />
  <meta name="twitter:image" content="{og_img}" />
  <style>{SHARED_CSS}</style>
  <script type="application/ld+json">
{ld_str}
  </script>
</head>
<body>
  <header class="nav">
    <div class="wrap nav-inner">
      <a class="brand" href="{esc(cfg['canonical'])}">Repo<span>Keel</span></a>
      <nav class="nav-links" aria-label="Main navigation">
        <a href="#install">{esc(cfg['install_h2'])}</a>
        <a href="#compare">{esc(cfg['compare_h2'])}</a>
        <a href="#faq">FAQ</a>
        <a href="{SITE_URL}/llms.txt">llms.txt</a>
        <a href="{esc(cfg['alt_href'])}">{esc(cfg['alt_label'])}</a>
        <a href="{REPO_URL}" rel="noopener">GitHub</a>
      </nav>
    </div>
  </header>

  <main class="wrap">
    <div class="hero">
      <div class="pill">{esc(pill)}</div>
      <h1>{esc(cfg['h1'])}</h1>
      <p class="lead">{esc(cfg['lead'])}</p>
      <div class="install-box">
        <code><span class="prompt">$</span>npx skills add tokgolich/RepoKeel</code>
        <button class="btn" id="copy-btn" type="button" data-copied="{esc(cfg['copied_btn'])}">{esc(cfg['copy_btn'])}</button>
      </div>
      <div class="cta-row">
        <a class="btn btn-primary" href="{REPO_URL}" rel="noopener">{esc(cfg['cta_gh'])}</a>
        <a class="btn" href="{REPO_URL}/blob/main/SKILL.md" rel="noopener">{esc(cfg['cta_spec'])}</a>
        <a class="btn" href="{SITE_URL}/llms.txt">{esc(cfg['cta_llms'])}</a>
      </div>
      <div class="demo-frame">
        <img src="{esc(cfg['asset_prefix'])}/demo.gif" alt="{esc(cfg['demo_alt'])}" loading="eager" />
      </div>
    </div>

    <section id="features">
      <h2>{esc(cfg['pillars_h2'])}</h2>
      <div class="grid">{cards_html}</div>
    </section>

    <section id="install">
      <h2>{esc(cfg['install_h2'])}</h2>
      <pre><code>{esc(cfg['install_code'])}</code></pre>
    </section>

    <section id="compare">
      <h2>{esc(cfg['compare_h2'])}</h2>
      <table>
        <thead><tr>{th_html}</tr></thead>
        <tbody>{tr_html}</tbody>
      </table>
      <div class="note">{esc(cfg['not_for'])}</div>
    </section>

    <section id="faq">
      <h2>{esc(cfg['faq_h2'])}</h2>
      {faq_html}
    </section>

    <section id="cli">
      <h2>{esc(cfg['cli_h2'])}</h2>
      <pre><code>{esc(cli_code)}</code></pre>
    </section>
  </main>

  <footer class="wrap">
    <div>{esc(footer_left)}</div>
    <div>
      <a href="{REPO_URL}/blob/main/SECURITY.md" rel="noopener">Security</a> ·
      <a href="{REPO_URL}/blob/main/CONTRIBUTING.md" rel="noopener">Contributing</a> ·
      <a href="{REPO_URL}/blob/main/CHANGELOG.md" rel="noopener">Changelog</a> ·
      <a href="{SITE_URL}/llms-full.txt">llms-full.txt</a>
    </div>
  </footer>

  <script>
    (function () {{
      var btn = document.getElementById("copy-btn");
      if (!btn || !navigator.clipboard) return;
      var orig = btn.textContent;
      btn.addEventListener("click", function () {{
        navigator.clipboard.writeText("npx skills add tokgolich/RepoKeel").then(function () {{
          btn.textContent = btn.getAttribute("data-copied") || "Copied!";
          setTimeout(function () {{ btn.textContent = orig; }}, 1800);
        }});
      }});
    }})();
  </script>
</body>
</html>
"""


def build_llms_txt(skill_ver: str, fw_ver: str, test_count: int) -> str:
    return f"""# RepoKeel

> Lightweight, zero-dependency Agent Skill (Python 3.10+ stdlib only, MIT) for Claude Code, Codex CLI, Gemini CLI, and Antigravity: cross-agent handoff, isolated git worktree dispatch, strictly read-only code review, and zero-pollution open-source repository governance.

- Version: v{skill_ver} (governance framework {fw_ver}, {test_count} offline regression scenarios)
- Install: `npx skills add tokgolich/RepoKeel` or `/plugin install repokeel --marketplace tokgolich/RepoKeel`
- Repository: {REPO_URL}
- Website: {SITE_URL}/

## Core Documentation

- [README (English)]({RAW_BASE}/README.md): Overview, installation, comparison table, FAQ, and CLI usage
- [README (Simplified Chinese)]({RAW_BASE}/README.zh-CN.md): Full Chinese documentation mirror
- [SKILL.md]({RAW_BASE}/SKILL.md): Agent Skill intent routing table and safety redlines
- [Full Digest]({SITE_URL}/llms-full.txt): Combined plain-text documentation digest for single-fetch ingestion

## Deep-Dive References

- [Multi-Agent CLI & Read-Only Isolation]({RAW_BASE}/references/agents.md): Built-in codex / claude / gemini templates, verified agy template, consent gate, disposable read-only copies, and ask --only
- [Core Governance Rules]({RAW_BASE}/references/core.md): 3-tier governance (Lite / Standard / Parallel), OSS modes, and document gates
- [Collaboration & Worktree Protocol]({RAW_BASE}/references/collaboration.md): Atomic card claiming, worktrees, and review rubrics
- [Release Checklist]({RAW_BASE}/references/release.md): SemVer, release.py check, and CI-verified fast-forward releases
- [Security Policy]({RAW_BASE}/SECURITY.md): Threat model, symlink escape protection, and private vulnerability reporting
- [Changelog]({RAW_BASE}/CHANGELOG.md): Release history and verified fixes
"""


def build_llms_full_txt(root: Path, skill_ver: str, fw_ver: str, test_count: int) -> str:
    parts = [build_llms_txt(skill_ver, fw_ver, test_count).strip()]
    for rel in ("README.md", "SKILL.md", "SECURITY.md", "references/agents.md"):
        p = root / rel
        if p.is_file():
            parts.append(f"\n---\n# FILE: {rel}\n---\n" + p.read_text(encoding="utf-8").strip())
    return "\n\n".join(parts) + "\n"


def build_sitemap(lastmod: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <url>
    <loc>{SITE_URL}/</loc>
    <xhtml:link rel="alternate" hreflang="en" href="{SITE_URL}/" />
    <xhtml:link rel="alternate" hreflang="zh-Hans" href="{SITE_URL}/zh/" />
    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE_URL}/" />
    <lastmod>{lastmod}</lastmod>
    <priority>1.0</priority>
  </url>
  <url>
    <loc>{SITE_URL}/zh/</loc>
    <xhtml:link rel="alternate" hreflang="en" href="{SITE_URL}/" />
    <xhtml:link rel="alternate" hreflang="zh-Hans" href="{SITE_URL}/zh/" />
    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE_URL}/" />
    <lastmod>{lastmod}</lastmod>
    <priority>0.9</priority>
  </url>
  <url>
    <loc>{SITE_URL}/llms.txt</loc>
    <lastmod>{lastmod}</lastmod>
    <priority>0.6</priority>
  </url>
</urlset>
"""


def build_site(root: Path, out_dir: Path) -> dict[str, object]:
    root = root.resolve()
    out_dir = out_dir.resolve()
    skill_ver, fw_ver, test_count = read_versions(root)
    lastmod = last_modified_date(root)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "zh").mkdir(parents=True, exist_ok=True)
    (out_dir / "assets").mkdir(parents=True, exist_ok=True)

    en_html = render_page(EN_CONTENT, skill_ver, fw_ver, test_count)
    zh_html = render_page(ZH_CONTENT, skill_ver, fw_ver, test_count)

    (out_dir / "index.html").write_text(en_html, encoding="utf-8")
    (out_dir / "zh" / "index.html").write_text(zh_html, encoding="utf-8")
    (out_dir / "404.html").write_text(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8" />'
        f'<meta http-equiv="refresh" content="0;url={SITE_URL}/" />'
        f"<title>RepoKeel</title></head><body>"
        f'<p>Redirecting to <a href="{SITE_URL}/">RepoKeel</a>...</p></body></html>\n',
        encoding="utf-8",
    )
    (out_dir / "llms.txt").write_text(build_llms_txt(skill_ver, fw_ver, test_count), encoding="utf-8")
    (out_dir / "llms-full.txt").write_text(build_llms_full_txt(root, skill_ver, fw_ver, test_count), encoding="utf-8")
    (out_dir / "sitemap.xml").write_text(build_sitemap(lastmod), encoding="utf-8")
    (out_dir / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n", encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    copied_assets: list[str] = []
    for asset_name in ("social-preview.png", "demo.gif"):
        src = root / "assets" / asset_name
        if src.is_file():
            shutil.copy2(src, out_dir / "assets" / asset_name)
            copied_assets.append(asset_name)

    return {
        "ok": True,
        "version": skill_ver,
        "framework": fw_ver,
        "tests": test_count,
        "lastmod": lastmod,
        "out_dir": str(out_dir),
        "copied_assets": copied_assets,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build RepoKeel static GitHub Pages site.")
    parser.add_argument("--root", default=".", help="Repository root directory")
    parser.add_argument("--out", default="_site", help="Output directory")
    args = parser.parse_args()
    res = build_site(Path(args.root), Path(args.out))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
