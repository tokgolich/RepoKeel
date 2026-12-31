#!/usr/bin/env python3
"""Regression test suite (28 scenarios + docs-CLI consistency lint) for RepoKeel v2.2.0."""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
PYTHON = sys.executable
EXE = ".exe" if os.name == "nt" else ""


def _windows_script_launcher() -> bytes:
    """Console launcher stub shipped with pip (distlib t64.exe); prepended to a shebang + zip it runs the zip."""
    try:
        import pip._vendor.distlib as distlib  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - only on Windows without pip
        raise unittest.SkipTest(f"pip's distlib launcher unavailable: {exc}")
    launcher = Path(distlib.__file__).resolve().parent / "t64.exe"
    if not launcher.is_file():  # pragma: no cover
        raise unittest.SkipTest("pip's distlib t64.exe launcher not found")
    return launcher.read_bytes()


def make_fake_exe(path: Path, source: str) -> Path:
    """Create a runnable fake CLI from Python source. POSIX: shebang script + chmod.

    Windows only accepts real executables (RepoKeel rejects .cmd/.bat), so the same source is wrapped
    in pip's console launcher as `<name>.exe`, the way pip builds console scripts. Returns the real path.
    """
    if os.name != "nt":
        path.write_text(source, encoding="utf-8")
        path.chmod(0o755)
        return path
    import io  # noqa: PLC0415
    import zipfile  # noqa: PLC0415
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("__main__.py", source)
    target = path.with_name(path.name + ".exe")
    target.write_bytes(_windows_script_launcher() + b'#!"' + PYTHON.encode("utf-8") + b'"\n' + buf.getvalue())
    return target


def make_stat_exe(path: Path) -> Path:
    """Create a file that stat-only discovery counts as executable; it is never meant to run."""
    if os.name == "nt":
        target = path.with_name(path.name + ".exe")
        target.write_bytes(b"MZ")
        return target
    path.write_text(f"#!{PYTHON}\nraise SystemExit(0)\n", encoding="utf-8")
    path.chmod(0o755)
    return path

sys.path.insert(0, str(SCRIPTS_DIR))
from detect import CURRENT_VERSION, probe_symlink  # noqa: E402

try:
    import tomllib  # noqa: F401  (Python 3.11+)
    HAS_TOMLLIB = True
except ModuleNotFoundError:
    HAS_TOMLLIB = False


_TEST_CONFIG_DIR = tempfile.mkdtemp(prefix="repokeel-test-cfg-")
atexit.register(shutil.rmtree, _TEST_CONFIG_DIR, True)


def run_script(name: str, *args: str, env_extra: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    # Isolate every test process from ~/.config/repokeel and bypass consent gate by default;
    # consent-specific tests override REPOKEEL_TEST_CONSENT_ALL="0" and their own REPOKEEL_CONFIG_DIR.
    env["REPOKEEL_CONFIG_DIR"] = _TEST_CONFIG_DIR
    env["REPOKEEL_TEST_CONSENT_ALL"] = "1"
    if env_extra:
        for k, v in env_extra.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    proc = subprocess.run(
        [PYTHON, str(SCRIPTS_DIR / name), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    out = proc.stdout.strip()
    data = json.loads(out) if out.startswith("{") else {"raw": out, "stderr": proc.stderr}
    return proc.returncode, data


def init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "tester"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "tester@local"], cwd=str(repo), check=True)


class TestRepoKeel(unittest.TestCase):
    def test_01_empty_dir_init_and_validate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "demo-empty"
            p.mkdir()
            rc, res = run_script("bootstrap.py", str(p), "--summary", "个人知识工具")
            self.assertEqual(rc, 0, res)
            self.assertEqual(res["tier"], "lite")
            self.assertFalse((p / "tasks").exists())
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)
            self.assertTrue(vres["ok"])

    def test_02_weighted_profiles_no_scripts_or_playwright_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "web-app"
            p.mkdir()
            init_git(p)
            (p / "scripts").mkdir()
            (p / "src").mkdir()
            (p / "src" / "tokenizer.py").write_text("def tokenize(): pass\n", encoding="utf-8")
            (p / "src" / "secret_manager.py").write_text("def get_secret(): pass\n", encoding="utf-8")
            (p / "package.json").write_text(
                json.dumps({"name": "web-app", "devDependencies": {"playwright": "^1.40.0"}, "scripts": {"test": "node --test"}}),
                encoding="utf-8",
            )
            rc_d, dinfo = run_script("detect.py", str(p), "--summary", "视频素材资产管理前端")
            self.assertEqual(rc_d, 0)
            self.assertIn("A", dinfo["recommended_profiles"])
            self.assertNotIn("B", dinfo["recommended_profiles"])
            self.assertNotIn("C", dinfo["recommended_profiles"])
            self.assertNotIn("D", dinfo["recommended_profiles"])

            rc_b, _ = run_script("bootstrap.py", str(p), "--summary", "前端工具")
            self.assertEqual(rc_b, 0)
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)
            self.assertEqual(vres["checks"]["checked_source_files"], 2)

    def test_03_idempotent_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "idem"
            p.mkdir()
            rc1, _ = run_script("bootstrap.py", str(p), "--summary", "测试幂等")
            self.assertEqual(rc1, 0)
            agents_before = (p / "AGENTS.md").read_text(encoding="utf-8")
            rc2, res2 = run_script("bootstrap.py", str(p), "--summary", "测试幂等")
            self.assertEqual(rc2, 0)
            self.assertEqual(res2["actions"], [])
            self.assertEqual((p / "AGENTS.md").read_text(encoding="utf-8"), agents_before)

    def test_04_incremental_upgrade_requires_explicit_flag_and_preserves_custom(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "legacy"
            p.mkdir()
            custom_rule = "## 99. 我的自定义铁律\n- 绝对保留这一行\n"
            orig = "# Legacy 总控\n\n> 框架版本：2026-12-07｜已启用扩展包：Core + Profile A\n\n" + custom_rule
            (p / "AGENTS.md").write_text(orig, encoding="utf-8")

            rc_no, _ = run_script("bootstrap.py", str(p))
            self.assertEqual(rc_no, 0)
            self.assertEqual((p / "AGENTS.md").read_text(encoding="utf-8"), orig)

            rc_u, _ = run_script("bootstrap.py", str(p), "--upgrade", "--tier", "parallel")
            self.assertEqual(rc_u, 0)
            after = (p / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(CURRENT_VERSION, after)
            self.assertIn("治理等级：Parallel", after)
            self.assertIn("绝对保留这一行", after)

    def test_05_non_git_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "content-only"
            p.mkdir()
            (p / "videos").mkdir()
            rc_d, dinfo = run_script("detect.py", str(p), "--summary", "小红书内容矩阵")
            self.assertEqual(rc_d, 0)
            self.assertFalse(dinfo["is_git"])
            self.assertIn("C", dinfo["recommended_profiles"])

            rc_b, _ = run_script("bootstrap.py", str(p), "--summary", "小红书内容矩阵")
            self.assertEqual(rc_b, 0)
            self.assertFalse((p / ".git").exists())
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)

    def test_06_oss_exclude_keeps_git_status_completely_clean_and_anchors_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "CoolTool"
            p.mkdir(parents=True)
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            orig_readme = "# CoolTool\n\nPublic README only.\n"
            (p / "README.md").write_text(orig_readme, encoding="utf-8")
            (p / "src" / "tasks").mkdir(parents=True)
            (p / "src" / "tasks" / "worker.py").write_text("def run(): pass\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "initial public"], cwd=str(p), check=True)

            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "开源工具")
            self.assertEqual(rc_b, 0, res)
            self.assertEqual((p / "README.md").read_text(encoding="utf-8"), orig_readme)
            st = subprocess.check_output(["git", "status", "--porcelain"], cwd=str(p), text=True).strip()
            self.assertEqual(st, "", f"OSS exclude mode polluted working tree:\n{st}")
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)

    def test_07_no_symlink_fallback_and_broken_windows_symlink_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "win-proj"
            p.mkdir()
            rc_b, _ = run_script("bootstrap.py", str(p), "--no-symlinks", "--summary", "Windows 项目")
            self.assertEqual(rc_b, 0)
            self.assertEqual((p / "CLAUDE.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")
            self.assertEqual((p / "GEMINI.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)

            (p / "CLAUDE.md").write_text("AGENTS.md", encoding="utf-8")
            rc_v2, vres2 = run_script("validate.py", str(p))
            self.assertNotEqual(rc_v2, 0)
            self.assertTrue(any("broken Windows symlink" in e for e in vres2["errors"]))

    def test_08_monorepo_subdir_and_multi_repo_parent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td) / "workspace"
            parent.mkdir()
            repo1 = parent / "repo-a"
            repo1.mkdir()
            init_git(repo1)
            sub = repo1 / "packages" / "web"
            sub.mkdir(parents=True)

            rc_p, pinfo = run_script("detect.py", str(parent))
            self.assertEqual(rc_p, 0)
            self.assertTrue(pinfo["is_multi_repo_parent"])

            rc_s, sinfo = run_script("detect.py", str(sub))
            self.assertEqual(rc_s, 0)
            self.assertTrue(sinfo["is_monorepo_subdir"])

    def test_09_atomic_claim_syncs_main_index_and_isolates_instances(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "parallel-repo"
            p.mkdir()
            init_git(p)
            rc_b, _ = run_script(
                "bootstrap.py", str(p),
                "--tier", "parallel",
                "--tasks", "T001:核心模块:src/core/",
                "--tasks", "T002:界面模块:src/ui/",
            )
            self.assertEqual(rc_b, 0)
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)

            (p / "unrelated.txt").write_text("keep staged\n", encoding="utf-8")
            subprocess.run(["git", "add", "unrelated.txt"], cwd=str(p), check=True)

            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            rc1, r1 = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex", "--instance", "1")
            self.assertEqual(rc1, 0, r1)
            self.assertEqual(r1["identity"], "codex#1")
            self.assertEqual(r1["coord_ref"], "main")

            diff_files = subprocess.check_output(
                ["git", "-c", "core.quotepath=false", "show", "--name-only", "--format=", "HEAD"], cwd=str(p), text=True
            ).splitlines()
            self.assertEqual(diff_files, [card.as_posix()])

            card_staged_diff = subprocess.check_output(
                ["git", "diff", "--cached", "--", str(card)], cwd=str(p), text=True
            ).strip()
            self.assertEqual(card_staged_diff, "")
            other_staged = subprocess.check_output(
                ["git", "diff", "--cached", "--name-only"], cwd=str(p), text=True
            ).splitlines()
            self.assertEqual(other_staged, ["unrelated.txt"])

            author = subprocess.check_output(
                ["git", "log", "-1", "--format=%an <%ae>"], cwd=str(p), text=True
            ).strip()
            self.assertEqual(author, "codex#1 <codex@agents.local>")

            rc2, r2 = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex", "--instance", "2")
            self.assertNotEqual(rc2, 0)
            self.assertIn("already claimed", r2["error"])

    def test_10_detect_is_strictly_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "ro-check"
            p.mkdir()
            orig = "# ReadOnly\n"
            (p / "README.md").write_text(orig, encoding="utf-8")
            before = sorted(str(x.relative_to(p)) for x in p.rglob("*"))
            rc, info = run_script("detect.py", str(p), "--guide")
            self.assertEqual(rc, 0)
            self.assertIn("guide", info)
            after = sorted(str(x.relative_to(p)) for x in p.rglob("*"))
            self.assertEqual(before, after)
            self.assertEqual((p / "README.md").read_text(encoding="utf-8"), orig)

    def test_11_push_failure_never_wipes_working_tree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "push-fail"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("v1\n", encoding="utf-8")
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:测试:app.py")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            subprocess.run(["git", "remote", "add", "origin", "/nonexistent/remote.git"], cwd=str(p), check=True)

            (p / "app.py").write_text("uncommitted_important_work\n", encoding="utf-8")
            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            rc, r = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex", "--remote", "origin")
            self.assertEqual(rc, 2)
            self.assertFalse(r["ok"])
            self.assertEqual((p / "app.py").read_text(encoding="utf-8"), "uncommitted_important_work\n")

    def test_12_claim_state_machine_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fsm"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:状态机测试:src/")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)

            self.assertEqual(run_script("claim.py", "claim", str(p), str(card), "--agent", "alice")[0], 0)
            self.assertEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "alice", "--to", "in-progress")[0], 0)
            self.assertNotEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "bob", "--to", "review")[0], 0)
            self.assertEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "alice", "--to", "review")[0], 0)
            card_path = p / card
            card_path.write_text(card_path.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
            subprocess.run(["git", "add", str(card)], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "check acceptance"], cwd=str(p), check=True)
            self.assertNotEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "alice", "--role", "worker", "--to", "done")[0], 0)
            self.assertEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "bob", "--role", "reviewer", "--to", "done")[0], 0)
            self.assertNotEqual(run_script("claim.py", "claim", str(p), str(card), "--agent", "alice")[0], 0)

    @unittest.skipUnless(probe_symlink(), "Symlinks not supported in this environment")
    def test_13_symlink_escape_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "outside-secret.txt"
            outside.write_text("DO_NOT_TOUCH\n", encoding="utf-8")
            p = Path(td) / "repo"
            p.mkdir()
            (p / ".gitignore").symlink_to(outside)

            rc, res = run_script("bootstrap.py", str(p), "--summary", "安全测试")
            self.assertNotEqual(rc, 0)
            self.assertFalse(res["ok"])
            self.assertIn("out-of-repo symlink", res["error"])
            self.assertEqual(outside.read_text(encoding="utf-8"), "DO_NOT_TOUCH\n")

    def test_14_oss_parallel_uses_local_lock_coordination(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "OssParallel"
            p.mkdir(parents=True)
            init_git(p)
            (p / "LICENSE").write_text("MIT\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)

            rc_b, _ = run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:本地任务:src/")
            self.assertEqual(rc_b, 0)
            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            rc_c, res_c = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex")
            self.assertEqual(rc_c, 0, res_c)
            self.assertEqual(res_c["mode"], "local-lock")
            self.assertEqual(subprocess.check_output(["git", "status", "--porcelain"], cwd=str(p), text=True).strip(), "")

    def test_15_newer_version_never_downgraded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "future"
            p.mkdir()
            (p / "AGENTS.md").write_text("# Future\n\n> 框架版本：2099-01-01｜治理等级：Lite\n", encoding="utf-8")
            rc_d, dinfo = run_script("detect.py", str(p))
            self.assertEqual(rc_d, 0)
            self.assertFalse(dinfo["needs_upgrade"])
            run_script("bootstrap.py", str(p), "--upgrade")
            self.assertIn("2099-01-01", (p / "AGENTS.md").read_text(encoding="utf-8"))

    def test_16_no_hardcoded_dir_oss_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "custom-oss-folder" / "PrivateProj"
            p.mkdir(parents=True)
            init_git(p)
            rc, info = run_script("detect.py", str(p))
            self.assertEqual(rc, 0)
            self.assertFalse(info["is_oss"])
            self.assertEqual(info["oss_signals"], [])

    def test_17_public_remote_signal_and_token_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "RemoteOnly"
            p.mkdir()
            init_git(p)
            subprocess.run(["git", "remote", "add", "origin", "https://user:ghp_secret123@github.com/a/b.git"], cwd=str(p), check=True)
            rc, info = run_script("detect.py", str(p))
            self.assertEqual(rc, 0)
            self.assertTrue(info["is_oss"])
            self.assertEqual(info["oss_confidence"], "low")
            self.assertIn("public_remote", info["oss_signals"])
            self.assertNotIn("ghp_secret123", info["remote_url"])

    def test_18_forced_no_symlink_env_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "force-nosym"
            p.mkdir()
            env_extra = {"REPOKEEL_FORCE_NO_SYMLINK": "1"}
            rc_d, dinfo = run_script("detect.py", str(p), env_extra=env_extra)
            self.assertEqual(rc_d, 0)
            self.assertFalse(dinfo["symlinks_supported"])
            self.assertEqual(list(p.iterdir()), [])  # No leftover probe files in target dir

            rc_b, _ = run_script("bootstrap.py", str(p), "--summary", "测试降级", env_extra=env_extra)
            self.assertEqual(rc_b, 0)
            self.assertFalse((p / "CLAUDE.md").is_symlink())
            self.assertEqual((p / "CLAUDE.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")
            self.assertEqual(run_script("validate.py", str(p))[0], 0)

    def test_19_oss_tracked_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "TrackedOSS"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT\n", encoding="utf-8")
            orig_readme = "# TrackedOSS\n"
            (p / "README.md").write_text(orig_readme, encoding="utf-8")
            rc_b, _ = run_script("bootstrap.py", str(p), "--oss-mode", "tracked", "--summary", "公开协作规范")
            self.assertEqual(rc_b, 0)
            self.assertEqual((p / "README.md").read_text(encoding="utf-8"), orig_readme)
            gi = (p / ".gitignore").read_text(encoding="utf-8")
            self.assertIn(".worktrees/", gi)
            self.assertNotIn("/AGENTS.md", gi)
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)

    def test_20_claim_refuses_off_coord_branch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "coord-check"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:分支校验:src/")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            subprocess.run(["git", "checkout", "-q", "-b", "agent/codex/T001"], cwd=str(p), check=True)

            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            before = (p / card).read_text(encoding="utf-8")
            rc_fail, res_fail = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex")
            self.assertNotEqual(rc_fail, 0)
            self.assertIn("expected 'main'", res_fail["error"])
            self.assertEqual((p / card).read_text(encoding="utf-8"), before)

            rc_ok, res_ok = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex", "--coord-ref", "agent/codex/T001")
            self.assertEqual(rc_ok, 0, res_ok)

    @unittest.skipIf(os.name == "nt", "POSIX shell pre-commit hook test")
    def test_21_claim_verify_hooks_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hook-test"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:钩子测试:src/")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)

            hook = p / ".git" / "hooks" / "pre-commit"
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            hook.chmod(hook.stat().st_mode | stat.S_IEXEC)

            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            before = (p / card).read_text(encoding="utf-8")
            rc_fail, _ = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex", "--verify-hooks")
            self.assertNotEqual(rc_fail, 0)
            self.assertEqual((p / card).read_text(encoding="utf-8"), before)

            rc_ok, res_ok = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex")
            self.assertEqual(rc_ok, 0, res_ok)

    def test_22_validate_detects_log_deletion_and_allows_archive_move(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "log-check"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "日志检查")
            log_file = next((p / "handoff").glob("*.md"))
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)

            # Deleting lines from an existing log must fail validation
            lines = log_file.read_text(encoding="utf-8").splitlines()
            log_file.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
            rc_del, v_del = run_script("validate.py", str(p))
            self.assertNotEqual(rc_del, 0)
            self.assertTrue(any("deleted lines" in e for e in v_del["errors"]))

            # Restore and git mv to handoff/archive/ -> should pass (pure rename)
            subprocess.run(["git", "checkout", "--", str(log_file.relative_to(p))], cwd=str(p), check=True)
            subprocess.run(["git", "mv", str(log_file.relative_to(p)), f"handoff/archive/{log_file.name}"], cwd=str(p), check=True)
            rc_mv, v_mv = run_script("validate.py", str(p))
            self.assertEqual(rc_mv, 0, v_mv)

    def test_23_handoff_index_limit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "idx-limit"
            p.mkdir()
            run_script("bootstrap.py", str(p), "--summary", "索引超限测试")
            ho = p / "HANDOFF.md"
            extra = "\n".join(f"- 2026-12-{i:02d}｜codex｜entry {i}" for i in range(1, 12))
            ho.write_text(ho.read_text(encoding="utf-8") + "\n" + extra + "\n", encoding="utf-8")

            rc_warn, v_warn = run_script("validate.py", str(p))
            self.assertEqual(rc_warn, 0)
            self.assertTrue(any("HANDOFF.md recent log index" in w for w in v_warn["warnings"]))

            rc_strict, v_strict = run_script("validate.py", str(p), "--strict")
            self.assertNotEqual(rc_strict, 0)
            self.assertTrue(any("HANDOFF.md recent log index" in e for e in v_strict["errors"]))

    def test_24_merged_worktree_leftover(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "wt-leftover"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--tier", "parallel")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            subprocess.run(["git", "worktree", "add", ".worktrees/T001", "-b", "agent/codex/T001"], cwd=str(p), check=True)

            # Brand-new active worktree with no commits yet must NOT be flagged as leftover
            rc_active, v_active = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_active, 0, v_active)

            # Commit on task branch and merge into main (leaving worktree behind) -> must flag!
            wt = p / ".worktrees" / "T001"
            (wt / "feature.txt").write_text("done\n", encoding="utf-8")
            subprocess.run(["git", "add", "feature.txt"], cwd=str(wt), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "feat"], cwd=str(wt), check=True)
            subprocess.run(["git", "merge", "--no-ff", "-q", "agent/codex/T001", "-m", "merge T001"], cwd=str(p), check=True)

            rc_w, vw = run_script("validate.py", str(p))
            self.assertEqual(rc_w, 0)
            self.assertTrue(any("Merged worktrees" in w for w in vw["warnings"]))

            rc_s, _ = run_script("validate.py", str(p), "--strict")
            self.assertNotEqual(rc_s, 0)

            subprocess.run(["git", "worktree", "remove", ".worktrees/T001"], cwd=str(p), check=True)
            rc_ok, vok = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_ok, 0, vok)

    def test_25_docs_cli_consistency_lint(self) -> None:
        # 1. Collect all --flags from each script's --help
        script_flags: dict[str, set[str]] = {}
        for py in SCRIPTS_DIR.glob("*.py"):
            if py.name.startswith("_"):
                continue
            help_txt = subprocess.check_output([PYTHON, str(py), "--help"], text=True, encoding="utf-8", errors="replace")
            flags = set(re.findall(r"--[a-z][a-z0-9-]+", help_txt))
            # Also collect subcommand --help flags
            for sub in (
                "claim", "renew", "status", "release", "resume", "handoff",
                "scan", "ask", "work", "review", "new", "adr", "check", "confirm-design",
                "find", "save", "probe", "consent", "prefer", "fallback",
            ):
                r = subprocess.run([PYTHON, str(py), sub, "--help"], capture_output=True, text=True)
                if r.returncode == 0:
                    flags |= set(re.findall(r"--[a-z][a-z0-9-]+", r.stdout))
            script_flags[py.name] = flags

        # 2. Verify docs only reference flags that exist in the corresponding script
        doc_files = [
            SKILL_DIR / "SKILL.md",
            SKILL_DIR / "README.md",
            SKILL_DIR / "README.zh-CN.md",
            *sorted((SKILL_DIR / "references").rglob("*.md")),
        ]
        for df in doc_files:
            txt = df.read_text(encoding="utf-8")
            self.assertNotIn("projects-oss", txt, f"Personal dir name leaked into {df.name}")
            for line in txt.splitlines():
                m_sc = re.search(r"(?:python3?|py -3)\s+\S*scripts/([a-z]+\.py)(.*)$", line)
                if m_sc:
                    sname, rest = m_sc.group(1), m_sc.group(2)
                    self.assertIn(sname, script_flags, f"Unknown script {sname} in {df.name}")
                    for fl in re.findall(r"--[a-z][a-z0-9-]+", rest):
                        self.assertIn(fl, script_flags[sname], f"Undocumented/missing flag {fl} for {sname} in {df.name}")

        # 3. Verify SKILL.md framework version matches detect.CURRENT_VERSION
        skill_txt = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"`{CURRENT_VERSION}`", skill_txt)

        # 4. Verify README test count matches actual test_ methods in this class
        actual_tests = len([m for m in dir(self) if m.startswith("test_")])
        readme_en = (SKILL_DIR / "README.md").read_text(encoding="utf-8")
        readme_zh = (SKILL_DIR / "README.zh-CN.md").read_text(encoding="utf-8")
        self.assertIn(f"{actual_tests} scenarios", readme_en)
        self.assertIn(f"{actual_tests} 场景", readme_zh)

    def test_26_session_resume_and_append_only_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sess-repo"
            p.mkdir()
            init_git(p)
            (p / "foo.py").write_text("v1\n", encoding="utf-8")
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:登录模块:src/auth/")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            (p / "foo.py").write_text("v2\n", encoding="utf-8")  # produces " M foo.py"
            ho_before = (p / "HANDOFF.md").read_text(encoding="utf-8")

            # Resume parses stage/lead/tier accurately and preserves leading space in porcelain
            rc_r, res_r = run_script("session.py", "resume", str(p), "--agent", "codex")
            self.assertEqual(rc_r, 0, res_r)
            self.assertEqual(len(res_r["active_tasks"]), 1)
            self.assertTrue(res_r["handoff"]["stage"], "stage must not be empty")
            self.assertTrue(res_r["handoff"]["lead"], "lead must not be empty")
            self.assertEqual(res_r["handoff"]["tier"], "Parallel")

            # Reject path-traversal agent names
            rc_bad, _ = run_script("session.py", "handoff", str(p), "--agent", "../../evil", "--done", "x", "--next", "y")
            self.assertNotEqual(rc_bad, 0)

            # Worker handoff does NOT touch HANDOFF.md and preserves full filename `foo.py`
            rc_h, res_h = run_script(
                "session.py", "handoff", str(p),
                "--agent", "codex", "--done", "完成登录接口", "--next", "补单元测试"
            )
            self.assertEqual(rc_h, 0, res_h)
            self.assertFalse(res_h["handoff_md_updated"])
            self.assertEqual((p / "HANDOFF.md").read_text(encoding="utf-8"), ho_before)
            log_txt = (p / res_h["log_file"]).read_text(encoding="utf-8")
            self.assertIn("`foo.py`", log_txt)

            # Lead handoff updates HANDOFF.md index
            rc_l, res_l = run_script(
                "session.py", "handoff", str(p),
                "--agent", "codex", "--done", "Lead 汇总", "--next", "合并分支", "--as-lead"
            )
            self.assertEqual(rc_l, 0, res_l)
            self.assertTrue(res_l["handoff_md_updated"])
            self.assertIn("Lead 汇总", (p / "HANDOFF.md").read_text(encoding="utf-8"))

    def test_27_dispatch_scan_ask_hash_and_worktree_scope(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "disp-repo"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("v1\n", encoding="utf-8")
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:支付模块:src/pay/")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)

            rc_s, res_s = run_script("dispatch.py", "scan")
            self.assertEqual(rc_s, 0, res_s)
            self.assertTrue(any(a["id"] == "codex" for a in res_s["agents"]))

            # Already-modified file re-edited during read-only ask MUST be caught by SHA256 hash check
            (p / "app.py").write_text("v2\n", encoding="utf-8")
            rc_mut, res_mut = run_script(
                "dispatch.py", "ask", str(p), "--to", "codex", "--prompt", "hi",
                env_extra={"REPOKEEL_TEST_DISPATCH_CMD": "import pathlib; pathlib.Path('app.py').write_text('v3\\n')"},
            )
            self.assertNotEqual(rc_mut, 0)
            self.assertTrue(res_mut["readonly_violation"])
            self.assertIn("app.py", res_mut["mutated_files"])
            subprocess.run(["git", "checkout", "--", "app.py"], cwd=str(p), check=True)

            # Work with --worktree auto-claims, creates isolated .worktrees/T001, and checks write_scope
            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            rc_w, res_w = run_script(
                "dispatch.py", "work", str(p), str(card), "--to", "codex", "--worktree",
                env_extra={"REPOKEEL_TEST_DISPATCH_CMD": "import os, pathlib; pathlib.Path('src/pay').mkdir(parents=True, exist_ok=True); pathlib.Path('src/pay/ok.py').write_text('ok'); print('CWD=' + os.getcwd())"},
            )
            self.assertEqual(rc_w, 0, res_w)
            self.assertTrue(res_w["auto_claimed"])
            self.assertTrue(res_w["worktree_created"])
            self.assertEqual(res_w["scope_violations"], [])
            self.assertIn(".worktrees", res_w["stdout"])

            # Out-of-scope edit inside worktree must be flagged as failure
            rc_oob, res_oob = run_script(
                "dispatch.py", "work", str(p), str(card), "--to", "codex", "--worktree",
                env_extra={"REPOKEEL_TEST_DISPATCH_CMD": "import pathlib; pathlib.Path('outside.txt').write_text('bad')"},
            )
            self.assertNotEqual(rc_oob, 0)
            self.assertIn("outside.txt", res_oob["scope_violations"])

    def test_28_dispatch_review_includes_staged_unstaged_untracked_and_rubric(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rev-repo"
            p.mkdir()
            init_git(p)
            (p / "a.py").write_text("a1\n", encoding="utf-8")
            (p / "b.py").write_text("b1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)

            # Mix staged (a.py), unstaged (b.py), and untracked (c.py)
            (p / "a.py").write_text("a2_staged\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py"], cwd=str(p), check=True)
            (p / "b.py").write_text("b2_unstaged\n", encoding="utf-8")
            (p / "c.py").write_text("c_untracked\n", encoding="utf-8")

            rc, res = run_script(
                "dispatch.py", "review", str(p), "--to", "claude",
                env_extra={"REPOKEEL_TEST_DISPATCH_CMD": "import sys; t=sys.stdin.read(); assert 'REVIEW.md' in t and 'a2_staged' in t and 'b2_unstaged' in t and 'c.py' in t; print('OK')"},
            )
            self.assertEqual(rc, 0, res)
            self.assertFalse(res["readonly_violation"])
            self.assertIn("c.py", res["untracked_files"])

    def test_29_dispatch_build_command_permissions(self) -> None:
        import agent
        import dispatch as disp

        # dispatch.py no longer branches per-agent; command expansion is data-driven via agent.expand_template.
        self.assertFalse(hasattr(disp, "build_command"))
        builtin = {item["id"]: item for item in json.loads((SKILL_DIR / "agents.json").read_text(encoding="utf-8"))}

        codex_ro, codex_ro_in = agent.expand_template(builtin["codex"], "/bin/codex", "P", readonly=True)
        codex_rw, codex_rw_in = agent.expand_template(builtin["codex"], "/bin/codex", "P", readonly=False)
        self.assertIn("--search", codex_ro)
        self.assertIn("read-only", codex_ro)
        self.assertIn("--search", codex_rw)
        self.assertIn("workspace-write", codex_rw)
        self.assertEqual(codex_rw[-1], "-")
        self.assertEqual((codex_ro_in, codex_rw_in), ("P", "P"))

        claude_ro, claude_ro_in = agent.expand_template(builtin["claude"], "/bin/claude", "P", readonly=True)
        claude_rw, claude_rw_in = agent.expand_template(builtin["claude"], "/bin/claude", "P", readonly=False)
        self.assertIn("--tools", claude_ro)
        self.assertIn("Read,Grep,Glob,WebSearch,WebFetch,ToolSearch", claude_ro)
        self.assertIn("--allowedTools", claude_ro)
        self.assertIn("--permission-mode", claude_rw)
        self.assertIn("acceptEdits", claude_rw)
        self.assertIn("--allowedTools", claude_rw)
        self.assertEqual((claude_ro_in, claude_rw_in), ("P", "P"))

    def test_30_dispatch_blocks_bad_task_id_and_invalid_base(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sec-disp"
            p.mkdir()
            init_git(p)
            (p / "tasks").mkdir()
            bad_card = p / "tasks" / "evil.md"
            bad_card.write_text("---\nid: ../../escape\ntitle: bad\nstatus: todo\n---\nbody\n", encoding="utf-8")
            rc_bad, res_bad = run_script("dispatch.py", "work", str(p), "tasks/evil.md", "--to", "codex", "--worktree", "--dry-run")
            self.assertNotEqual(rc_bad, 0)
            self.assertIn("Invalid task ID", res_bad["error"])

            rc_ref, res_ref = run_script("dispatch.py", "review", str(p), "--to", "claude", "--base", "nonexistent-ref", "--dry-run")
            self.assertNotEqual(rc_ref, 0)
            self.assertIn("Invalid --base", res_ref["error"])

    def test_31_oss_docs_internal_stays_local_while_public_docs_are_visible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "OssDocs"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=str(p), check=True)

            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "开源工具")
            self.assertEqual(rc_b, 0, res)
            self.assertTrue((p / "docs" / "internal").is_dir())
            self.assertIn("docs/internal/", (p / "AGENTS.md").read_text(encoding="utf-8"))

            # Process docs (research / design drafts / PRD / prototypes) never show up in git status
            (p / "docs" / "internal" / "20261214-调研.md").write_text("# 调研\n", encoding="utf-8")
            (p / "docs" / "internal" / "proto").mkdir()
            (p / "docs" / "internal" / "proto" / "index.html").write_text("<html></html>\n", encoding="utf-8")
            st = subprocess.check_output(["git", "status", "--porcelain"], cwd=str(p), text=True).strip()
            self.assertEqual(st, "", f"docs/internal leaked into git status:\n{st}")

            # Finalized public docs under docs/ are still visible and committable
            (p / "docs" / "ARCHITECTURE.md").write_text("# Arch\n", encoding="utf-8")
            st2 = subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=all"], cwd=str(p), text=True
            ).strip()
            self.assertEqual(st2, "?? docs/ARCHITECTURE.md")

            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)
            self.assertTrue(vres["checks"]["docs_internal_ignored"])

    def test_32_validate_flags_legacy_oss_repo_missing_docs_internal_rule(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "LegacyOss"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "旧版开源仓")
            self.assertEqual(rc_b, 0, res)

            # Simulate a repo bootstrapped before docs/internal/ existed
            exc = p / ".git" / "info" / "exclude"
            exc.write_text(
                "".join(l for l in exc.read_text(encoding="utf-8").splitlines(keepends=True)
                        if l.strip() != "/docs/internal/"),
                encoding="utf-8",
            )
            shutil.rmtree(p / "docs" / "internal")
            rc_w, vw = run_script("validate.py", str(p))
            self.assertEqual(rc_w, 0, vw)
            self.assertTrue(any("docs/internal/" in w for w in vw["warnings"]))

            (p / "docs" / "internal").mkdir()
            (p / "docs" / "internal" / "draft.md").write_text("# draft\n", encoding="utf-8")
            rc_e, ve = run_script("validate.py", str(p))
            self.assertNotEqual(rc_e, 0)
            self.assertTrue(any("docs/internal/" in e for e in ve["errors"]))

            # --upgrade appends the missing rule and the repo is clean again
            rc_u, ru = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertEqual(rc_u, 0, ru)
            self.assertIn("/docs/internal/", exc.read_text(encoding="utf-8"))
            rc_ok, vok = run_script("validate.py", str(p))
            self.assertEqual(rc_ok, 0, vok)

    def test_33_tracked_docs_internal_files_fail_validate_and_upgrade_never_untracks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "TrackedInternal"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "docs" / "internal").mkdir(parents=True)
            leaked = p / "docs" / "internal" / "旧方案.md"
            leaked.write_text("# 已提交的旧方案\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "legacy internal doc"], cwd=str(p), check=True)

            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "旧开源仓")
            self.assertEqual(rc_b, 0, res)
            self.assertTrue(any("docs/internal/旧方案.md" in w for w in res["warnings"]), res)
            # Never auto-untrack or delete
            self.assertTrue(leaked.is_file())
            tracked = subprocess.check_output(
                ["git", "-c", "core.quotePath=false", "ls-files", "--", "docs/internal"], cwd=str(p), text=True
            ).strip()
            self.assertEqual(tracked, "docs/internal/旧方案.md")

            rc_v, vres = run_script("validate.py", str(p))
            self.assertNotEqual(rc_v, 0, vres)
            self.assertEqual(vres["checks"]["docs_internal_tracked"], ["docs/internal/旧方案.md"])
            self.assertFalse(vres["checks"]["docs_internal_ignored"])

            subprocess.run(["git", "rm", "-q", "--cached", "docs/internal/旧方案.md"], cwd=str(p), check=True)
            rc_ok, vok = run_script("validate.py", str(p))
            self.assertEqual(rc_ok, 0, vok)

    def test_34_upgrade_keeps_recorded_gitignore_and_tracked_oss_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # gitignore mode: rule must go to .gitignore again, never silently to .git/info/exclude
            p = Path(td) / "GiMode"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--oss-mode", "gitignore", "--summary", "gi")
            self.assertEqual(rc_b, 0, res)
            gi = p / ".gitignore"
            gi.write_text(
                "".join(l for l in gi.read_text(encoding="utf-8").splitlines(keepends=True)
                        if l.strip() != "/docs/internal/"),
                encoding="utf-8",
            )
            rc_u, ru = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertEqual(rc_u, 0, ru)
            self.assertEqual(ru["oss_mode"], "gitignore")
            self.assertIn("/docs/internal/", gi.read_text(encoding="utf-8"))
            self.assertNotIn("/docs/internal/", (p / ".git" / "info" / "exclude").read_text(encoding="utf-8"))
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)

            # tracked mode: stays tracked, no local-only docs/internal/
            q = Path(td) / "TrMode"
            q.mkdir()
            init_git(q)
            (q / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_t, rt = run_script("bootstrap.py", str(q), "--oss-mode", "tracked", "--summary", "tr")
            self.assertEqual(rc_t, 0, rt)
            rc_tu, rtu = run_script("bootstrap.py", str(q), "--upgrade")
            self.assertEqual(rc_tu, 0, rtu)
            self.assertEqual(rtu["oss_mode"], "tracked")
            self.assertFalse((q / "docs" / "internal").exists())
            self.assertNotIn("/docs/internal/", (q / ".git" / "info" / "exclude").read_text(encoding="utf-8"))

    def test_35_negation_rule_leak_and_gate_hint_only_for_oss(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "NegRule"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "neg")
            self.assertEqual(rc_b, 0, res)
            agents = (p / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("必落盘 `docs/`（过程稿放 `docs/internal/`", agents)

            exc = p / ".git" / "info" / "exclude"
            kept = "".join(l for l in exc.read_text(encoding="utf-8").splitlines(keepends=True)
                           if l.strip() != "/docs/internal/")
            exc.write_text(kept + "/docs/internal/*\n!/docs/internal/draft.md\n", encoding="utf-8")
            (p / "docs" / "internal" / "draft.md").write_text("# draft\n", encoding="utf-8")
            (p / "docs" / "internal" / "safe.md").write_text("# safe\n", encoding="utf-8")
            rc_v, vres = run_script("validate.py", str(p))
            self.assertNotEqual(rc_v, 0, vres)
            joined = " ".join(vres["errors"])
            self.assertIn("docs/internal/draft.md", joined)
            self.assertNotIn("safe.md", joined)

            # Private (non-OSS) repos get neither the directory nor the gate hint
            q = Path(td) / "Private"
            q.mkdir()
            init_git(q)
            rc_q, rq = run_script("bootstrap.py", str(q), "--summary", "私有")
            self.assertEqual(rc_q, 0, rq)
            self.assertNotIn("docs/internal/", (q / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertFalse((q / "docs" / "internal").exists())

    def test_36_tracked_internal_docs_with_mixed_case_and_unreadable_index(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "CaseIdx"
            p.mkdir()
            init_git(p)
            subprocess.run(["git", "config", "core.ignorecase", "true"], cwd=str(p), check=True)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "Docs" / "Internal").mkdir(parents=True)
            (p / "Docs" / "Internal" / "draft.md").write_text("# draft\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "mixed case internal"], cwd=str(p), check=True)

            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "大小写")
            self.assertEqual(rc_b, 0, res)
            self.assertTrue(any("Docs/Internal/draft.md" in w for w in res["warnings"]), res)
            rc_v, vres = run_script("validate.py", str(p))
            self.assertNotEqual(rc_v, 0, vres)
            self.assertEqual(vres["checks"]["docs_internal_tracked"], ["Docs/Internal/draft.md"])

            subprocess.run(["git", "rm", "-q", "-r", "--cached", "Docs"], cwd=str(p), check=True)
            rc_ok, vok = run_script("validate.py", str(p))
            self.assertEqual(rc_ok, 0, vok)

            # An unreadable index must fail validation, never be read as "nothing tracked"
            bad_index = Path(td) / "not-an-index"
            bad_index.write_text("garbage\n", encoding="utf-8")
            rc_bad, vbad = run_script("validate.py", str(p), env_extra={"GIT_INDEX_FILE": str(bad_index)})
            self.assertNotEqual(rc_bad, 0, vbad)
            self.assertTrue(any("cannot read the Git index" in e for e in vbad["errors"]), vbad)
            self.assertFalse(vbad["checks"]["docs_internal_ignored"])
            rc_bu, rbu = run_script("bootstrap.py", str(p), "--upgrade", "--dry-run",
                                    env_extra={"GIT_INDEX_FILE": str(bad_index)})
            self.assertEqual(rc_bu, 0, rbu)
            self.assertTrue(any("无法读取 Git 索引" in w for w in rbu["warnings"]), rbu)

    def test_37_explicit_oss_mode_switch_is_recorded_for_next_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "SwitchMode"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "切换")
            self.assertEqual(rc_b, 0, res)
            self.assertEqual(res["oss_mode"], "exclude")

            rc_s, rs = run_script("bootstrap.py", str(p), "--upgrade", "--oss-mode", "tracked")
            self.assertEqual(rc_s, 0, rs)
            self.assertIn("OSS 模式：tracked", (p / "AGENTS.md").read_text(encoding="utf-8")[:500])
            # Stale exclude rules are reported with their location, never auto-removed
            exc = p / ".git" / "info" / "exclude"
            self.assertTrue(any("/AGENTS.md" in w and "exclude" in w for w in rs["warnings"]), rs)
            self.assertIn("/AGENTS.md", exc.read_text(encoding="utf-8"))
            rc_vs, vs = run_script("validate.py", str(p))
            self.assertNotEqual(rc_vs, 0, vs)
            self.assertTrue(any("NOT to be git-ignored" in e for e in vs["errors"]), vs)

            rc_n, rn = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertEqual(rc_n, 0, rn)
            self.assertEqual(rn["oss_mode"], "tracked")

            # After the user removes the stale collaboration rules, git really tracks them and validate passes
            collab_rules = {"/AGENTS.md", "/CLAUDE.md", "/GEMINI.md", "/HANDOFF.md", "/handoff/", "/tasks/",
                            "/docs/AGENT-PROTOCOL.md"}
            exc.write_text(
                "".join(l for l in exc.read_text(encoding="utf-8").splitlines(keepends=True)
                        if l.strip() not in collab_rules),
                encoding="utf-8",
            )
            r_ci = subprocess.run(["git", "check-ignore", "-q", "--no-index", "AGENTS.md"], cwd=str(p))
            self.assertNotEqual(r_ci.returncode, 0)
            rc_c, rcl = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertEqual(rc_c, 0, rcl)
            self.assertEqual(rcl["warnings"], [])
            rc_vt, vt = run_script("validate.py", str(p))
            self.assertEqual(rc_vt, 0, vt)
            self.assertEqual(vt["checks"]["oss_mode"], "tracked")

            # none -> exclude: validate must then enforce docs/internal/ checks
            q = Path(td) / "NoneToExclude"
            q.mkdir()
            init_git(q)
            rc_q, rq = run_script("bootstrap.py", str(q), "--summary", "私有转开源")
            self.assertEqual(rc_q, 0, rq)
            self.assertEqual(rq["oss_mode"], "none")
            (q / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_x, rx = run_script("bootstrap.py", str(q), "--upgrade", "--oss-mode", "exclude")
            self.assertEqual(rc_x, 0, rx)
            rc_y, ry = run_script("bootstrap.py", str(q), "--upgrade")
            self.assertEqual(rc_y, 0, ry)
            self.assertEqual(ry["oss_mode"], "exclude")
            rc_v, vres = run_script("validate.py", str(q))
            self.assertEqual(rc_v, 0, vres)
            self.assertEqual(vres["checks"]["oss_mode"], "exclude")
            self.assertTrue(vres["checks"]["docs_internal_ignored"])

    def test_38_header_metadata_only_body_examples_never_parsed_or_rewritten(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "LegacyHeader"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "旧文首")
            self.assertEqual(rc_b, 0, res)

            # Legacy header without the OSS field; an OSS example appears after line 10 in the body
            agents = p / "AGENTS.md"
            lines = agents.read_text(encoding="utf-8").splitlines(keepends=True)
            hdr_idx = next(i for i, l in enumerate(lines) if "框架版本" in l)
            lines[hdr_idx] = f"> 框架版本：{CURRENT_VERSION}｜治理等级：Standard｜已启用扩展包：Core\n"
            body_example = "- 旧版示例 OSS 模式：none（仅为说明）\n"
            lines.append(body_example)
            agents.write_text("".join(lines), encoding="utf-8")

            rc_d, dres = run_script("detect.py", str(p))
            self.assertEqual(rc_d, 0, dres)
            self.assertIsNone(dres["existing_oss_mode"])
            rc_w, vw = run_script("validate.py", str(p))
            self.assertTrue(any("no 'OSS 模式：' field" in w for w in vw["warnings"]), vw)

            rc_u, ru = run_script("bootstrap.py", str(p), "--upgrade", "--oss-mode", "exclude")
            self.assertEqual(rc_u, 0, ru)
            txt = agents.read_text(encoding="utf-8")
            self.assertIn(body_example, txt)  # body example untouched
            hdr_line = txt.splitlines()[hdr_idx]
            self.assertIn("OSS 模式：exclude", hdr_line)
            self.assertIn("已启用扩展包：Core", hdr_line)

            rc_n, rn = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertEqual(rc_n, 0, rn)
            self.assertEqual(rn["oss_mode"], "exclude")

            # Strict validate must actually run the docs/internal/ protection
            (p / "docs" / "internal").mkdir(exist_ok=True)
            (p / "docs" / "internal" / "草稿.md").write_text("# 草稿\n", encoding="utf-8")
            rc_v, vres = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_v, 0, vres)
            self.assertEqual(vres["checks"]["oss_mode"], "exclude")
            self.assertTrue(vres["checks"]["docs_internal_ignored"])
            self.assertEqual(vres["checks"]["docs_internal_tracked"], [])

    def test_39_header_anchoring_conflicts_long_lines_and_negation_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Anchored"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "锚定")
            self.assertEqual(rc_b, 0, res)
            agents = p / "AGENTS.md"
            orig = agents.read_text(encoding="utf-8")
            lines = orig.splitlines(keepends=True)
            hdr_idx = next(i for i, l in enumerate(lines) if l.startswith("> 框架版本"))

            # 1) Inline-code example BEFORE the real header is never metadata
            example = f"- 旧版示例：`框架版本：{CURRENT_VERSION}｜OSS 模式：none`\n"
            agents.write_text("".join(lines[:hdr_idx]) + example + "".join(lines[hdr_idx:]), encoding="utf-8")
            rc_d, dres = run_script("detect.py", str(p))
            self.assertEqual(dres["existing_oss_mode"], "exclude")
            self.assertIsNone(dres["agents_header_conflict"])
            (p / "docs" / "internal" / "草稿.md").write_text("# 草稿\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", "docs/internal/草稿.md"], cwd=str(p), check=True)
            rc_v, vres = run_script("validate.py", str(p), "--strict")
            self.assertNotEqual(rc_v, 0, vres)  # docs/internal checks really ran
            self.assertEqual(vres["checks"]["oss_mode"], "exclude")
            self.assertEqual(vres["checks"]["docs_internal_tracked"], ["docs/internal/草稿.md"])
            subprocess.run(["git", "rm", "-q", "--cached", "docs/internal/草稿.md"], cwd=str(p), check=True)
            rc_u, ru = run_script("bootstrap.py", str(p), "--upgrade", "--oss-mode", "gitignore")
            self.assertEqual(rc_u, 0, ru)
            self.assertIn(example, agents.read_text(encoding="utf-8"))  # example untouched
            self.assertEqual(run_script("detect.py", str(p))[1]["existing_oss_mode"], "gitignore")

            # 2) Two real metadata lines: refuse to guess
            two = "".join(lines[:hdr_idx]) + lines[hdr_idx].replace("exclude", "none") + "".join(lines[hdr_idx:])
            agents.write_text(two, encoding="utf-8")
            rc_c, vc = run_script("validate.py", str(p))
            self.assertNotEqual(rc_c, 0, vc)
            self.assertTrue(any("multiple '框架版本：'" in e for e in vc["errors"]), vc)
            rc_cu, rcu = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertNotEqual(rc_cu, 0, rcu)
            self.assertEqual(agents.read_text(encoding="utf-8"), two)

            # 3) Very long single line before the header: all three scripts agree
            long_txt = lines[0] + "<!-- " + "x" * 9000 + " -->\n" + lines[hdr_idx].replace("exclude", "gitignore")
            agents.write_text(long_txt, encoding="utf-8")
            self.assertEqual(run_script("detect.py", str(p))[1]["existing_oss_mode"], "gitignore")
            self.assertEqual(run_script("validate.py", str(p))[1]["checks"]["oss_mode"], "gitignore")
            self.assertEqual(run_script("bootstrap.py", str(p), "--upgrade", "--dry-run")[1]["oss_mode"], "gitignore")

        with tempfile.TemporaryDirectory() as td:
            # 4) tracked mode: a '!' re-include rule is not a stale rule and must not be reported
            q = Path(td) / "Negation"
            q.mkdir()
            init_git(q)
            (q / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_t, rt = run_script("bootstrap.py", str(q), "--oss-mode", "tracked", "--summary", "tr")
            self.assertEqual(rc_t, 0, rt)
            exc = q / ".git" / "info" / "exclude"
            exc.write_text(exc.read_text(encoding="utf-8") + "/*.md\n!/AGENTS.md\n!/CLAUDE.md\n!/GEMINI.md\n!/HANDOFF.md\n",
                           encoding="utf-8")
            rc_u, ru = run_script("bootstrap.py", str(q), "--upgrade")
            self.assertEqual(rc_u, 0, ru)
            self.assertEqual(ru["warnings"], [], ru)
            rc_v, vres = run_script("validate.py", str(q))
            self.assertEqual(rc_v, 0, vres)

    def test_40_header_bom_same_line_examples_and_conflicts_on_all_bootstrap_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "FieldParse"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--oss-mode", "gitignore", "--summary", "字段")
            self.assertEqual(rc_b, 0, res)
            agents = p / "AGENTS.md"
            body = agents.read_text(encoding="utf-8").splitlines(keepends=True)
            hdr_idx = next(i for i, l in enumerate(body) if l.startswith("> 框架版本"))
            rest = "".join(body[hdr_idx + 1:])

            # 1) UTF-8 BOM + header on the very first line: recorded mode is kept, no header re-inserted
            agents.write_bytes(("\ufeff" + body[hdr_idx] + rest).encode("utf-8"))
            self.assertEqual(run_script("detect.py", str(p))[1]["existing_oss_mode"], "gitignore")
            rc_v, vres = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_v, 0, vres)
            self.assertEqual(vres["checks"]["oss_mode"], "gitignore")
            self.assertIn("docs_internal_ignored", vres["checks"])
            rc_u, ru = run_script("bootstrap.py", str(p), "--upgrade", "--dry-run")
            self.assertEqual(rc_u, 0, ru)
            self.assertEqual(ru["oss_mode"], "gitignore")
            self.assertNotIn("upgrade_header:AGENTS.md", ru["actions"])

            # 2) Example embedded in another field of the same line is not a field
            hdr = (f"> 框架版本：{CURRENT_VERSION}｜治理等级：Standard｜旧版示例：`OSS 模式：none`｜OSS 模式：exclude\n")
            agents.write_text(hdr + rest, encoding="utf-8")
            self.assertEqual(run_script("detect.py", str(p))[1]["existing_oss_mode"], "exclude")
            (p / "docs" / "internal").mkdir(exist_ok=True)
            (p / "docs" / "internal" / "a.md").write_text("# a\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", "docs/internal/a.md"], cwd=str(p), check=True)
            rc_t, vt = run_script("validate.py", str(p), "--strict")
            self.assertNotEqual(rc_t, 0, vt)  # internal-doc index check really ran
            self.assertEqual(vt["checks"]["docs_internal_tracked"], ["docs/internal/a.md"])
            subprocess.run(["git", "rm", "-q", "--cached", "docs/internal/a.md"], cwd=str(p), check=True)
            rc_x, rx = run_script("bootstrap.py", str(p), "--upgrade", "--oss-mode", "gitignore")
            self.assertEqual(rc_x, 0, rx)
            new_hdr = agents.read_text(encoding="utf-8").splitlines()[0]
            self.assertIn("旧版示例：`OSS 模式：none`", new_hdr)
            self.assertTrue(new_hdr.endswith("｜OSS 模式：gitignore"), new_hdr)

            # 3) A field given twice / two metadata lines: every bootstrap path refuses before writing
            for ambiguous in (
                f"> 框架版本：{CURRENT_VERSION}｜治理等级：Standard｜OSS 模式：none｜OSS 模式：exclude\n" + rest,
                f"> 框架版本：{CURRENT_VERSION}｜治理等级：Standard｜OSS 模式：none\n"
                f"> 框架版本：{CURRENT_VERSION}｜治理等级：Standard｜OSS 模式：exclude\n" + rest,
            ):
                agents.write_text(ambiguous, encoding="utf-8")
                rc_vc, vc = run_script("validate.py", str(p))
                self.assertNotEqual(rc_vc, 0, vc)
                self.assertTrue(any("header is ambiguous" in e for e in vc["errors"]), vc)
                gi_before = (p / ".gitignore").read_text(encoding="utf-8")
                for extra in ((), ("--upgrade",)):
                    rc_bc, rbc = run_script("bootstrap.py", str(p), *extra)
                    self.assertNotEqual(rc_bc, 0, rbc)
                    self.assertIn("文首有歧义", rbc["error"])
                self.assertEqual(agents.read_text(encoding="utf-8"), ambiguous)
                self.assertEqual((p / ".gitignore").read_text(encoding="utf-8"), gi_before)

    def test_41_tracked_mode_crlf_gitignore_blank_lines_are_not_stale_rules(self) -> None:
        # Windows writes .gitignore with CRLF; blank lines must not be reported as rules hiding handoff/ or tasks/
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "CrlfTracked"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            rc_b, res = run_script("bootstrap.py", str(p), "--oss-mode", "tracked", "--summary", "crlf")
            self.assertEqual(rc_b, 0, res)
            gi = p / ".gitignore"
            gi.write_bytes(gi.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            self.assertIn(b"\r\n\r\n", gi.read_bytes())
            rc_u, ru = run_script("bootstrap.py", str(p), "--upgrade")
            self.assertEqual(rc_u, 0, ru)
            self.assertEqual(ru["warnings"], [], ru)
            (p / "handoff" / "note.md").write_text("# n\n", encoding="utf-8")
            st = subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=all", "--", "handoff"], cwd=str(p), text=True
            )
            self.assertIn("handoff/note.md", st)

    def test_42_ignore_files_are_written_with_lf_and_existing_crlf_lines_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # New .gitignore (none mode) and .git/info/exclude (OSS exclude mode) are LF-only on every OS
            p = Path(td) / "LfPrivate"
            p.mkdir()
            init_git(p)
            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "lf")
            self.assertEqual(rc_b, 0, res)
            self.assertNotIn(b"\r", (p / ".gitignore").read_bytes())

            q = Path(td) / "LfOss"
            q.mkdir()
            init_git(q)
            (q / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            exc = q / ".git" / "info" / "exclude"
            exc_before = exc.read_bytes()
            rc_q, rq = run_script("bootstrap.py", str(q), "--summary", "lf-oss")
            self.assertEqual(rc_q, 0, rq)
            self.assertNotIn(b"\r", exc.read_bytes()[len(exc_before):])
            self.assertIn(b"/docs/internal/\n", exc.read_bytes())

            # Existing CRLF .gitignore: user lines kept byte-for-byte, appended part is LF
            r = Path(td) / "CrlfExisting"
            r.mkdir()
            init_git(r)
            user = b"# my rules\r\nsecret.txt\r\n\r\n*.bak\r\n"
            (r / ".gitignore").write_bytes(user)
            rc_r, rr = run_script("bootstrap.py", str(r), "--summary", "crlf-existing")
            self.assertEqual(rc_r, 0, rr)
            data = (r / ".gitignore").read_bytes()
            self.assertTrue(data.startswith(user))
            self.assertNotIn(b"\r", data[len(user):])
            self.assertIn(b"\n.worktrees/\n", data)

    def test_43_handoff_write_rule_is_consistent_with_dod_per_tier(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Lite / Standard: the user is Lead; an agent closing out on the user's instruction acts for the Lead
            for tier in ("lite", "standard"):
                p = Path(td) / f"Tier-{tier}"
                p.mkdir()
                init_git(p)
                rc_b, res = run_script("bootstrap.py", str(p), "--tier", tier, "--summary", tier)
                self.assertEqual(rc_b, 0, res)
                handoff = (p / "HANDOFF.md").read_text(encoding="utf-8")
                agents = (p / "AGENTS.md").read_text(encoding="utf-8")
                self.assertNotIn("**本文件仅 Lead", handoff)
                self.assertIn("视为受托", handoff)
                self.assertIn("已敲定的关键决策」须用户确认", handoff)
                self.assertIn("视为受托可直接刷新", agents)
                self.assertNotIn("{{", handoff + agents)

            # Parallel: Lead-only, Workers only propose on task cards (no delegation)
            q = Path(td) / "Tier-parallel"
            q.mkdir()
            init_git(q)
            rc_q, rq = run_script("bootstrap.py", str(q), "--tier", "parallel", "--summary", "par")
            self.assertEqual(rc_q, 0, rq)
            handoff_p = (q / "HANDOFF.md").read_text(encoding="utf-8")
            agents_p = (q / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("**本文件仅 Lead（用户）改写**", handoff_p)
            self.assertNotIn("受托", handoff_p + agents_p)
            self.assertIn("由 Lead 执行，其他 Agent 只在任务卡提议", agents_p)
            self.assertNotIn("{{", handoff_p + agents_p)

            # Standard with an agent as Lead: no delegation either (only that Lead edits)
            r = Path(td) / "Tier-agent-lead"
            r.mkdir()
            init_git(r)
            rc_r, rr = run_script("bootstrap.py", str(r), "--tier", "standard", "--lead", "claude", "--summary", "al")
            self.assertEqual(rc_r, 0, rr)
            handoff_r = (r / "HANDOFF.md").read_text(encoding="utf-8")
            agents_r = (r / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("**本文件仅 Lead（claude）改写**", handoff_r)
            self.assertNotIn("受托", handoff_r + agents_r)


    def _fill_spec(self, folder: Path) -> None:
        """Simulate a completed and confirmed spec/design: replace every '[待填写…]' marker, mark the spec
        confirmed and confirm the design (AC coverage + spec fingerprint), as `spec.py confirm-design` would."""
        for name in ("spec.md", "design.md"):
            f = folder / name
            f.write_text(re.sub(r"\[待填写[^\]]*\]", "已填写", f.read_text(encoding="utf-8")), encoding="utf-8")
        spec = folder / "spec.md"
        spec.write_text(spec.read_text(encoding="utf-8").replace("- **状态**：草稿", "- **状态**：已确认", 1), encoding="utf-8")
        self._confirm_spec(folder)

    def _confirm_spec(self, folder: Path) -> None:
        """Re-confirm a test design after its spec changed: cover every spec AC in the test strategy table
        and record the current spec fingerprint (fixture shortcut for `spec.py confirm-design`)."""
        sys.path.insert(0, str(SCRIPTS_DIR))
        import _common
        import spec as spec_mod
        spec_txt = (folder / "spec.md").read_text(encoding="utf-8")
        design = folder / "design.md"
        txt = design.read_text(encoding="utf-8")
        section = _common.test_section(txt) or ""
        missing = sorted(set(_common.ac_definitions(spec_txt)) - _common.ac_references(section))
        if missing:
            anchor = next(l for l in txt.splitlines() if l.startswith("| AC-"))
            rows = "".join(f"\n| AC-{n} | 已填写 | 已填写 |" for n in missing)
            txt = txt.replace(anchor, anchor + rows, 1)
        txt = spec_mod.confirm_design_text(txt, _common.spec_fingerprint(spec_txt), "用户", "2026-12-15")
        design.write_text(txt, encoding="utf-8")

    def _write_card(self, repo: Path, tid: str, status: str, spec: str, scope: str = "src/") -> Path:
        (repo / "tasks").mkdir(exist_ok=True)
        card = repo / "tasks" / f"{tid}-login.md"
        card.write_text(
            f"---\nid: {tid}\ntitle: 登录\nowner:\nstatus: {status}\nwrite_scope:\n  - {scope}\n"
            f"depends_on: []\nspec: {spec}\n---\n\n## 背景与目标\n实现登录\n",
            encoding="utf-8",
        )
        return card

    def test_44_spec_new_and_adr_locations_numbering_and_no_overwrite(self) -> None:
        today = __import__("datetime").date.today().strftime("%Y%m%d")
        with tempfile.TemporaryDirectory() as td:
            # Private repo: process docs live under docs/
            p = Path(td) / "SpecPrivate"
            p.mkdir()
            init_git(p)
            rc_b, rb = run_script("bootstrap.py", str(p), "--summary", "私有", "--profiles", "A")
            self.assertEqual(rc_b, 0, rb)
            rc_d, rd = run_script("spec.py", "new", str(p), "用户登录", "--dry-run")
            self.assertEqual(rc_d, 0, rd)
            self.assertFalse((p / "docs" / "specs").exists())  # dry-run writes nothing
            rc_n, rn = run_script("spec.py", "new", str(p), "用户登录")
            self.assertEqual(rc_n, 0, rn)
            self.assertEqual(rn["spec_ref"], f"docs/specs/{today}-用户登录")
            folder = p / rn["spec_ref"]
            spec_txt = (folder / "spec.md").read_text(encoding="utf-8")
            design_txt = (folder / "design.md").read_text(encoding="utf-8")
            self.assertIn("# 需求规格：用户登录", spec_txt)
            self.assertIn("AC-1", spec_txt)
            self.assertIn("不做（Non-goals）", spec_txt)
            self.assertIn(f"`{rn['spec_ref']}/spec.md`", design_txt)
            self.assertIn("备选方案与取舍", design_txt)
            self.assertNotIn("{{", spec_txt + design_txt)
            self.assertNotIn(b"\r", (folder / "spec.md").read_bytes())
            # Same title again: refuse, never overwrite
            (folder / "spec.md").write_text("用户已编辑\n", encoding="utf-8")
            rc_x, rx = run_script("spec.py", "new", str(p), "用户登录")
            self.assertNotEqual(rc_x, 0, rx)
            self.assertEqual((folder / "spec.md").read_text(encoding="utf-8"), "用户已编辑\n")
            # Hostile title is slugified and stays inside the repo
            rc_h, rh = run_script("spec.py", "new", str(p), "../../etc/passwd", "--dry-run")
            self.assertEqual(rc_h, 0, rh)
            self.assertTrue(rh["spec_ref"].startswith(f"docs/specs/{today}-"))
            self.assertNotIn("..", rh["spec_ref"])

            rc_a1, ra1 = run_script("spec.py", "adr", str(p), "选用 SQLite", "--slug", "use-sqlite")
            rc_a2, ra2 = run_script("spec.py", "adr", str(p), "改用 PostgreSQL")
            self.assertEqual((rc_a1, rc_a2), (0, 0), (ra1, ra2))
            self.assertEqual(ra1["created"], ["docs/adr/ADR-0001-use-sqlite.md"])
            self.assertEqual(ra2["adr_id"], "ADR-0002")
            adr_txt = (p / ra1["created"][0]).read_text(encoding="utf-8")
            self.assertIn("# ADR-0001：选用 SQLite", adr_txt)
            self.assertIn("已接受的 ADR 不再修改正文", adr_txt)

            # OSS exclude repo: specs and ADRs go to docs/internal/ and git status stays clean
            q = Path(td) / "SpecOss"
            q.mkdir()
            init_git(q)
            (q / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(q), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(q), check=True)
            rc_qb, rqb = run_script("bootstrap.py", str(q), "--summary", "开源")
            self.assertEqual(rc_qb, 0, rqb)
            rc_qn, rqn = run_script("spec.py", "new", str(q), "Login", "--slug", "login")
            rc_qa, rqa = run_script("spec.py", "adr", str(q), "Use SQLite")
            self.assertEqual((rc_qn, rc_qa), (0, 0), (rqn, rqa))
            self.assertEqual(rqn["spec_ref"], f"docs/internal/specs/{today}-login")
            self.assertEqual(rqa["created"], ["docs/internal/adr/ADR-0001-use-sqlite.md"])
            st = subprocess.check_output(["git", "status", "--porcelain"], cwd=str(q), text=True).strip()
            self.assertEqual(st, "", st)

    def test_45_validate_spec_gate_by_task_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "SpecGate"
            p.mkdir()
            init_git(p)
            rc_b, rb = run_script("bootstrap.py", str(p), "--summary", "gate", "--tier", "standard")
            self.assertEqual(rc_b, 0, rb)

            # Missing folder -> error
            self._write_card(p, "T001", "todo", "docs/specs/20990101-none")
            rc1, v1 = run_script("validate.py", str(p))
            self.assertNotEqual(rc1, 0, v1)
            self.assertTrue(any("spec folder not found" in e for e in v1["errors"]), v1)
            # Escaping path -> error
            self._write_card(p, "T001", "todo", "../outside")
            rc2, v2 = run_script("validate.py", str(p))
            self.assertTrue(any("escapes the repository" in e for e in v2["errors"]), v2)

            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            # Unfilled spec: warning while todo, error once the task leaves todo (real claim.py statuses)
            self._write_card(p, "T001", "todo", ref)
            rc3, v3 = run_script("validate.py", str(p))
            self.assertEqual(rc3, 0, v3)
            self.assertTrue(any("[待填写" in w for w in v3["warnings"]), v3)
            for started in ("claimed", "in-progress", "review", "done"):
                self._write_card(p, "T001", started, ref)
                rc4, v4 = run_script("validate.py", str(p))
                self.assertNotEqual(rc4, 0, (started, v4))
                self.assertEqual(v4["checks"]["spec_gate_issues"], ["T001"])
            # design.md removed -> error
            self._fill_spec(p / ref)
            (p / ref / "design.md").rename(p / ref / "design.bak")
            rc5, v5 = run_script("validate.py", str(p))
            self.assertTrue(any("missing ['design.md']" in e for e in v5["errors"]), v5)
            (p / ref / "design.bak").rename(p / ref / "design.md")
            # Complete spec -> clean
            rc6, v6 = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc6, 0, v6)
            self.assertEqual(v6["checks"]["spec_gate_issues"], [])

    def test_46_dispatch_work_and_review_embed_spec_and_gate_before_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "SpecDispatch"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "README.md").write_text("# x\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            rc_b, rb = run_script("bootstrap.py", str(p), "--summary", "dispatch", "--tier", "parallel")
            self.assertEqual(rc_b, 0, rb)
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]  # under ignored docs/internal/: absent from fresh worktrees
            self.assertTrue(ref.startswith("docs/internal/specs/"))
            card = self._write_card(p, "T001", "todo", ref)
            rel_card = card.relative_to(p).as_posix()

            # Unfilled spec blocks dispatch, before claiming or creating a worktree
            rc_u, ru = run_script("dispatch.py", "work", str(p), rel_card, "--to", "codex", "--worktree")
            self.assertNotEqual(rc_u, 0, ru)
            self.assertIn("Spec not ready", ru["error"])
            self.assertFalse((p / ".worktrees").exists())
            self.assertIn("status: todo", card.read_text(encoding="utf-8"))
            self.assertIn("owner:\n", card.read_text(encoding="utf-8"))

            self._fill_spec(p / ref)
            (p / ref / "spec.md").write_text(
                (p / ref / "spec.md").read_text(encoding="utf-8") + "\n- **AC-9**：唯一标记 SPEC-MARK-42\n",
                encoding="utf-8",
            )
            self._confirm_spec(p / ref)
            rc_w, rw = run_script("dispatch.py", "work", str(p), rel_card, "--to", "codex", "--dry-run")
            self.assertEqual(rc_w, 0, rw)
            self.assertIn("【关联规格】", rw["prompt"])
            self.assertIn("SPEC-MARK-42", rw["prompt"])
            self.assertIn(f"--- {ref}/design.md ---", rw["prompt"])

            (p / "app.py").write_text("print(2)\n", encoding="utf-8")
            rc_r, rr = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", rel_card, "--dry-run")
            self.assertEqual(rc_r, 0, rr)
            self.assertIn("逐条对照 spec.md 的验收标准", rr["prompt"])
            self.assertIn("SPEC-MARK-42", rr["prompt"])

    def test_47_templates_carry_dev_workflow_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "DevRules"
            p.mkdir()
            init_git(p)
            rc_b, rb = run_script("bootstrap.py", str(p), "--summary", "rules", "--profiles", "A",
                                  "--tasks", "T001:登录:src/")
            self.assertEqual(rc_b, 0, rb)
            agents = (p / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("spec.py new", agents)
            self.assertIn("Conventional Commits", agents)
            self.assertLessEqual(len(agents.splitlines()), 200)
            card = next((p / "tasks").glob("T001-*.md")).read_text(encoding="utf-8")
            self.assertRegex(card, r"(?m)^spec:\s*$")
            self.assertIn("逐条满足对应规格的验收标准（AC）", card)
            pr = (SKILL_DIR / "templates" / "PR.md").read_text(encoding="utf-8")
            for section in ("## 做了什么", "## 为什么", "## 怎么验证的", "## 风险与回滚", "Conventional Commits"):
                self.assertIn(section, pr)
            rc_v, vres = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 0, vres)

    def test_48_spec_templates_guidance_never_trips_the_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Guidance"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "g", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            self.assertEqual(rc_n, 0, rn)
            folder = p / rn["spec_ref"]
            for name in ("spec.md", "design.md"):
                lines = (folder / name).read_text(encoding="utf-8").splitlines()
                # Guidance (blockquote) lines keep no marker: filling only the real fields must pass the gate
                self.assertFalse([l for l in lines if l.startswith(">") and "[待填写" in l], name)
                body = "\n".join(l if l.startswith(">") else re.sub(r"\[待填写[^\]]*\]", "已填写", l) for l in lines)
                (folder / name).write_text(body + "\n", encoding="utf-8")
            # The templates agree with each other: once the spec is confirmed, confirm-design succeeds unchanged
            spec = folder / "spec.md"
            spec.write_text(spec.read_text(encoding="utf-8").replace("- **状态**：草稿", "- **状态**：已确认", 1),
                            encoding="utf-8")
            rc_c, rc_res = run_script("spec.py", "confirm-design", str(p), rn["spec_ref"])
            self.assertEqual(rc_c, 0, rc_res)
            card = self._write_card(p, "T001", "in-progress", rn["spec_ref"])
            rc_v, vres = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_v, 0, vres)
            rc_w, rw = run_script("dispatch.py", "work", str(p), card.relative_to(p).as_posix(), "--to", "codex", "--dry-run")
            self.assertEqual(rc_w, 0, rw)

    def test_49_spec_symlink_escape_and_oversized_specs_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Escape"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "e", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            self._fill_spec(p / ref)
            card = self._write_card(p, "T001", "todo", ref)
            rel = card.relative_to(p).as_posix()

            # Oversized spec: rejected (never truncated) for work and review, error in validate once started
            big = p / ref / "spec.md"
            orig = big.read_text(encoding="utf-8")
            big.write_text(orig + "\n" + "x" * 50001 + "\n- **AC-99**：尾部验收标准\n", encoding="utf-8")
            rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertNotEqual(rc_w, 0, rw)
            self.assertIn("exceed", rw["error"])
            rc_r, rr = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", rel, "--dry-run")
            self.assertNotEqual(rc_r, 0, rr)
            self._write_card(p, "T001", "in-progress", ref)
            rc_v, vres = run_script("validate.py", str(p))
            self.assertTrue(any("too long" in e for e in vres["errors"]), vres)
            big.write_text(orig, encoding="utf-8")

            if not probe_symlink():
                self.skipTest("symlinks not supported on this runner")
            secret = Path(td) / "outside-secret.txt"
            secret.write_text("TOP-SECRET-OUTSIDE\n", encoding="utf-8")
            (p / ref / "design.md").unlink()
            os.symlink(secret, p / ref / "design.md")
            rc_s, rs = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertNotEqual(rc_s, 0, rs)
            self.assertIn("escapes the repository via symlink", rs["error"])
            self.assertNotIn("TOP-SECRET-OUTSIDE", json.dumps(rs, ensure_ascii=False))
            rc_sv, sv = run_script("validate.py", str(p))
            self.assertTrue(any("via symlink" in e for e in sv["errors"]), sv)

    def test_50_process_docs_root_never_falls_back_to_public_docs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "OssRoot"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            run_script("bootstrap.py", str(p), "--summary", "oss")
            agents = p / "AGENTS.md"
            orig = agents.read_text(encoding="utf-8")
            # Ambiguous header (duplicated field): refuse, write nothing
            agents.write_text(orig.replace("OSS 模式：exclude", "OSS 模式：exclude｜OSS 模式：exclude", 1), encoding="utf-8")
            rc_c, rc = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            self.assertNotEqual(rc_c, 0, rc)
            self.assertIn("ambiguous", rc["error"])
            self.assertFalse((p / "docs" / "specs").exists())
            self.assertFalse((p / "docs" / "internal" / "specs").exists())
            # AGENTS.md missing (e.g. fresh worktree) but docs/internal/ is git-ignored: still internal
            agents.unlink()
            rc_m, rm = run_script("spec.py", "adr", str(p), "Decision", "--slug", "decision")
            self.assertEqual(rc_m, 0, rm)
            self.assertEqual(rm["created"], ["docs/internal/adr/ADR-0001-decision.md"])

            # Uninitialised repo with no recorded mode and no ignore rule: refuse instead of guessing docs/
            q = Path(td) / "Bare"
            q.mkdir()
            init_git(q)
            rc_q, rq = run_script("spec.py", "new", str(q), "Login", "--slug", "login")
            self.assertNotEqual(rc_q, 0, rq)
            self.assertIn("Cannot determine the OSS mode", rq["error"])
            self.assertFalse((q / "docs").exists())

    def test_51_review_from_task_worktree_reads_card_and_spec_from_main_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "WtReview"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "wt", "--tier", "parallel")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            self._fill_spec(p / ref)
            (p / ref / "spec.md").write_text(
                (p / ref / "spec.md").read_text(encoding="utf-8") + "\n- **AC-7**：MAIN-CHECKOUT-SPEC\n", encoding="utf-8")
            card = self._write_card(p, "T001", "in-progress", ref, scope="app.py")
            rel = card.relative_to(p).as_posix()
            wt = Path(td) / "wt-T001"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/codex/T001", str(wt)], cwd=str(p), check=True)
            self.assertFalse((wt / rel).exists())  # tasks/ and docs/internal/ are ignored: absent in the worktree
            (wt / "app.py").write_text("print(2)\n", encoding="utf-8")

            rc_r, rr = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", rel, "--dry-run")
            self.assertEqual(rc_r, 0, rr)
            self.assertIn("读取自主工作区", rr["prompt"])
            self.assertIn("MAIN-CHECKOUT-SPEC", rr["prompt"])
            self.assertIn("逐条对照 spec.md 的验收标准", rr["prompt"])
            # An explicitly requested card that exists nowhere is an error, never silently skipped
            rc_x, rx = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", "tasks/T999-x.md", "--dry-run")
            self.assertNotEqual(rc_x, 0, rx)
            self.assertIn("Task card not found", rx["error"])

    def test_52_concurrent_spec_and_adr_creation_never_overwrite_or_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Concurrent"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "c", "--tier", "standard")
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            procs = [
                subprocess.Popen([PYTHON, str(SCRIPTS_DIR / "spec.py"), "adr", str(p), f"Decision {i}", "--slug", f"d{i}"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
                for i in range(6)
            ]
            outs = [json.loads(pr.communicate()[0].decode("utf-8")) for pr in procs]
            self.assertTrue(all(o["ok"] for o in outs), outs)
            ids = sorted(o["adr_id"] for o in outs)
            self.assertEqual(ids, [f"ADR-{i:04d}" for i in range(1, 7)])
            self.assertFalse((p / "docs" / "adr" / ".adr.lock").exists())

            procs = [
                subprocess.Popen([PYTHON, str(SCRIPTS_DIR / "spec.py"), "new", str(p), "Same", "--slug", "same"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
                for _ in range(4)
            ]
            outs = [json.loads(pr.communicate()[0].decode("utf-8")) for pr in procs]
            self.assertEqual(sum(1 for o in outs if o["ok"]), 1, outs)
            folder = p / next(o["spec_ref"] for o in outs if o["ok"])
            self.assertEqual(sorted(x.name for x in folder.iterdir()), ["design.md", "spec.md"])

    def test_53_local_only_specs_require_the_real_target_paths_to_be_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "DotRule"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            run_script("bootstrap.py", str(p), "--summary", "d")
            excl = p / ".git" / "info" / "exclude"
            orig = excl.read_text(encoding="utf-8")
            # Only dotfiles ignored: a hidden probe would look safe, the real spec files are not ignored
            excl.write_text(orig.replace("/docs/internal/\n", "") + ".*\n", encoding="utf-8", newline="\n")
            (p / "AGENTS.md").unlink()
            for argv in (("new", "Login", "--slug", "login"), ("adr", "Decision", "--slug", "dec")):
                rc_x, rx = run_script("spec.py", argv[0], str(p), *argv[1:])
                self.assertNotEqual(rc_x, 0, rx)
                self.assertFalse((p / "docs" / "internal" / "specs").exists())
                self.assertFalse((p / "docs" / "internal" / "adr").exists())
                self.assertFalse((p / "docs" / "specs").exists())
            # OSS mode recorded but a negation rule re-includes spec files: refuse before writing
            q = Path(td) / "Negation"
            q.mkdir()
            init_git(q)
            (q / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            run_script("bootstrap.py", str(q), "--summary", "n")
            ex_q = q / ".git" / "info" / "exclude"
            ex_q.write_text(ex_q.read_text(encoding="utf-8").replace("/docs/internal/\n", "/docs/internal/*\n")
                            + "!/docs/internal/specs/\n", encoding="utf-8", newline="\n")
            rc_n, rn = run_script("spec.py", "new", str(q), "Login", "--slug", "login")
            self.assertNotEqual(rc_n, 0, rn)
            self.assertIn("would NOT ignore", rn["error"])
            self.assertFalse((q / "docs" / "internal" / "specs").exists())

    def test_54_spec_rollback_keeps_foreign_files_and_adr_numbers_grow_past_9999(self) -> None:
        import importlib
        sys.path.insert(0, str(SCRIPTS_DIR))
        spec_mod = importlib.import_module("spec")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Rollback"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "r", "--tier", "standard")
            real_write = spec_mod.write_new
            specs = p / "docs" / "specs"
            ns = argparse.Namespace(repo=str(p), title="Race", slug="race", dry_run=False)

            # (a) Another process publishes the same spec folder while we are staging: theirs stays intact
            def racing_write(root, path, content, dry_run):
                real_write(root, path, content, dry_run)
                if path.name == "design.md":
                    theirs = specs / f"{__import__('datetime').date.today():%Y%m%d}-race"
                    theirs.mkdir()
                    (theirs / "spec.md").write_text("THEIRS\n", encoding="utf-8")

            spec_mod.write_new = racing_write
            try:
                with self.assertRaises(FileExistsError):
                    spec_mod.cmd_new(ns)
            finally:
                spec_mod.write_new = real_write
            self.assertEqual([x.name for x in specs.iterdir()], [f"{__import__('datetime').date.today():%Y%m%d}-race"])
            folder = next(specs.iterdir())
            self.assertEqual(sorted(x.name for x in folder.iterdir()), ["spec.md"])
            self.assertEqual((folder / "spec.md").read_text(encoding="utf-8"), "THEIRS\n")
            shutil.rmtree(folder)

            # (b) Disk error halfway through a write: nothing published, no leftovers, a retry succeeds
            def failing_write(root, path, content, dry_run):
                if path.name == "design.md":
                    path.write_text("partial", encoding="utf-8")
                    raise OSError("disk full")
                real_write(root, path, content, dry_run)

            spec_mod.write_new = failing_write
            try:
                with self.assertRaises(OSError):
                    spec_mod.cmd_new(ns)
            finally:
                spec_mod.write_new = real_write
            self.assertEqual(list(specs.iterdir()), [])
            res = spec_mod.cmd_new(ns)
            self.assertTrue(res["ok"], res)
            self.assertEqual(sorted(x.name for x in (p / res["spec_ref"]).iterdir()), ["design.md", "spec.md"])

            adr = p / "docs" / "adr"
            adr.mkdir(parents=True)
            (adr / "ADR-9999-a.md").write_text("a\n", encoding="utf-8")
            (adr / "ADR-10000-b.md").write_text("b\n", encoding="utf-8")
            rc_a, ra = run_script("spec.py", "adr", str(p), "Next", "--slug", "next")
            self.assertEqual(rc_a, 0, ra)
            self.assertEqual(ra["adr_id"], "ADR-10001")
            self.assertEqual(ra["created"], ["docs/adr/ADR-10001-next.md"])
            self.assertIn("ADR-10001", (p / ra["created"][0]).read_text(encoding="utf-8"))

    def test_55_card_fields_parse_identically_and_worktree_card_must_match_main(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Fields"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "f", "--tier", "parallel")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            card = self._write_card(p, "T001", "todo", ref)
            rel = card.relative_to(p).as_posix()
            # Quoted status is the same status everywhere: still 'todo' -> warning only
            card.write_text(card.read_text(encoding="utf-8").replace("status: todo", 'status: "todo"'), encoding="utf-8")
            rc_q, vq = run_script("validate.py", str(p))
            self.assertEqual(rc_q, 0, vq)
            # Duplicated spec: field -> error in validate and refused by dispatch
            dup = card.read_text(encoding="utf-8").replace(f"spec: {ref}", f"spec:\nspec: {ref}")
            card.write_text(dup, encoding="utf-8")
            rc_d, vd = run_script("validate.py", str(p))
            self.assertNotEqual(rc_d, 0, vd)
            self.assertTrue(any("more than once" in e for e in vd["errors"]), vd)
            rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertNotEqual(rc_w, 0, rw)
            self._fill_spec(p / ref)
            self._write_card(p, "T001", "in-progress", ref)

            # Worktree holds a stale copy of the card (empty spec:): must not silently drop the AC check
            wt = Path(td) / "wt"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/codex/T001", str(wt)], cwd=str(p), check=True)
            (wt / "tasks").mkdir()
            self._write_card(wt, "T001", "in-progress", "")
            rc_s, rs = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", rel, "--dry-run")
            self.assertNotEqual(rc_s, 0, rs)
            self.assertIn("disagrees between checkouts", rs["error"])
            # Same spec ref in the worktree card, spec only in the main checkout: read from there
            self._write_card(wt, "T001", "in-progress", ref)
            rc_o, ro = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", rel, "--dry-run")
            self.assertEqual(rc_o, 0, ro)
            self.assertIn("逐条对照 spec.md 的验收标准", ro["prompt"])

    def test_56_third_review_round_guards(self) -> None:
        import importlib
        sys.path.insert(0, str(SCRIPTS_DIR))
        spec_mod = importlib.import_module("spec")
        today = __import__("datetime").date.today().strftime("%Y%m%d")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Round3"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "r3", "--tier", "parallel")
            excl = p / ".git" / "info" / "exclude"
            base_rules = excl.read_text(encoding="utf-8")

            # H1: the ADR number actually claimed (after losing a race) is re-checked against ignore rules
            excl.write_text(base_rules.replace("/docs/internal/\n", "/docs/internal/*\n!/docs/internal/adr/\n"
                            "/docs/internal/adr/*\n!/docs/internal/adr/ADR-0002-*\n"), encoding="utf-8", newline="\n")
            real_check = spec_mod.assert_local_only
            ids = p / "docs" / "internal" / "adr" / ".adr-ids"

            def racing_check(root, docs_root, targets):
                real_check(root, docs_root, targets)
                if targets[0].name.startswith("ADR-0001") and not (ids / "1").exists():
                    ids.mkdir(parents=True, exist_ok=True)
                    (ids / "1").mkdir()  # a concurrent run takes number 1 first

            spec_mod.assert_local_only = racing_check
            try:
                with self.assertRaises(RuntimeError):
                    spec_mod.cmd_adr(argparse.Namespace(repo=str(p), title="X", slug="x", dry_run=False))
            finally:
                spec_mod.assert_local_only = real_check
            self.assertFalse(list((p / "docs" / "internal" / "adr").glob("ADR-*.md")))
            self.assertFalse((ids / "2").exists())  # our claimed number was released
            excl.write_text(base_rules, encoding="utf-8", newline="\n")

            # H2: a path already tracked by git is never treated as local-only, even if ignored
            tracked = p / "docs" / "internal" / "specs" / f"{today}-login" / "spec.md"
            tracked.parent.mkdir(parents=True)
            tracked.write_text("public\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", tracked.relative_to(p).as_posix()], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "tracked"], cwd=str(p), check=True)
            shutil.rmtree(tracked.parent)
            rc_t, rt = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            self.assertNotEqual(rc_t, 0, rt)
            self.assertIn("tracked by git", rt["error"])
            self.assertFalse(tracked.exists())
            subprocess.run(["git", "rm", "-q", "--cached", tracked.relative_to(p).as_posix()], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "untrack"], cwd=str(p), check=True)

            # M1: `spec:  # optional` means no spec
            card = self._write_card(p, "T001", "todo", "  # optional", scope="app.py")
            rel = card.relative_to(p).as_posix()
            rc_v, vres = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_v, 0, vres)
            rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertEqual(rc_w, 0, rw)

            # H4: duplicated status / id / write_scope are refused by validate, dispatch and claim alike
            for dup in ("status: done\nstatus: todo", "id: T001\nid: T002", "write_scope:\n  - app.py\nwrite_scope:\n  - other/"):
                self._write_card(p, "T001", "todo", "", scope="app.py")
                txt = card.read_text(encoding="utf-8")
                key = dup.split(":")[0]
                lines = [l for l in txt.split("\n") if not l.startswith(f"{key}:") and not (key == "write_scope" and l.startswith("  - "))]
                lines.insert(1, dup)
                card.write_text("\n".join(lines), encoding="utf-8")
                rc_dv, dv = run_script("validate.py", str(p))
                self.assertNotEqual(rc_dv, 0, (key, dv))
                rc_dw, dw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
                self.assertNotEqual(rc_dw, 0, (key, dw))
                self.assertIn("more than once", dw["error"])
                rc_dc, dc = run_script("claim.py", "claim", str(p), rel, "--agent", "codex", "--no-commit")
                self.assertNotEqual(rc_dc, 0, (key, dc))
                self.assertIn("more than once", dc["error"])

            # H5: absolute --card path to a stale worktree copy, and diverging spec copies, are refused
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            self._fill_spec(p / ref)
            self._write_card(p, "T001", "in-progress", ref, scope="app.py")
            wt = Path(td) / "wt"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/codex/T001", str(wt)], cwd=str(p), check=True)
            stale = self._write_card(wt, "T001", "in-progress", "", scope="app.py")
            rc_a, ra = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", str(stale), "--dry-run")
            self.assertNotEqual(rc_a, 0, ra)
            self.assertIn("disagrees between checkouts", ra["error"])
            self._write_card(wt, "T001", "in-progress", ref, scope="app.py")
            shutil.copytree(p / ref, wt / ref)
            (wt / ref / "spec.md").write_text((wt / ref / "spec.md").read_text(encoding="utf-8") + "\n- **AC-9**：OLD\n",
                                              encoding="utf-8")
            rc_d, rd = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", str(stale), "--dry-run")
            self.assertNotEqual(rc_d, 0, rd)
            self.assertIn("differs between", rd["error"])
            shutil.copy2(p / ref / "spec.md", wt / ref / "spec.md")
            (wt / "app.py").write_text("print(2)\n", encoding="utf-8")
            rc_o, ro = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", str(stale), "--dry-run")
            self.assertEqual(rc_o, 0, ro)
            self.assertIn("逐条对照 spec.md 的验收标准", ro["prompt"])

    def test_57_fourth_review_round_guards(self) -> None:
        today = __import__("datetime").date.today().strftime("%Y%m%d")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Round4"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "r4", "--tier", "parallel")
            excl = p / ".git" / "info" / "exclude"
            base_rules = excl.read_text(encoding="utf-8")

            # H1: keys that only look different (no-break space before ':', leading tab) are refused everywhere
            card = self._write_card(p, "T001", "todo", "", scope="app.py")
            rel = card.relative_to(p).as_posix()
            for extra in ("status\u00a0: done", "\tstatus: done", "write_scope\u00a0: [private/]"):
                txt = self._write_card(p, "T001", "todo", "", scope="app.py").read_text(encoding="utf-8")
                card.write_text(txt.replace("owner:\n", f"owner:\n{extra}\n", 1), encoding="utf-8")
                rc_v, vres = run_script("validate.py", str(p))
                self.assertNotEqual(rc_v, 0, (extra, vres))
                rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
                self.assertNotEqual(rc_w, 0, (extra, rw))
                self.assertIn("malformed front-matter keys", rw["error"])
                rc_c, rcl = run_script("claim.py", "claim", str(p), rel, "--agent", "codex", "--no-commit")
                self.assertNotEqual(rc_c, 0, (extra, rcl))
                self.assertIn("malformed front-matter keys", rcl["error"])
            self._write_card(p, "T001", "todo", "", scope="app.py")

            # H3: staging copies are protected like the final files (rule covering only dated folders)
            excl.write_text(base_rules.replace("/docs/internal/\n", "/docs/internal/specs/20*/\n"),
                            encoding="utf-8", newline="\n")
            rc_s, rs = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            self.assertNotEqual(rc_s, 0, rs)
            self.assertIn(".staging-", rs["error"])
            self.assertFalse((p / "docs" / "internal" / "specs").exists() and any((p / "docs" / "internal" / "specs").iterdir()))
            excl.write_text(base_rules, encoding="utf-8", newline="\n")

            # H2: on a case-insensitive filesystem a mixed-case tracked path is still caught
            probe = Path(td) / "CaseProbe"
            probe.write_text("x", encoding="utf-8")
            if (Path(td) / "caseprobe").exists():
                up = p / "Docs" / "Internal" / "specs" / f"{today}-login" / "spec.md"
                up.parent.mkdir(parents=True)
                up.write_text("public\n", encoding="utf-8")
                subprocess.run(["git", "add", "-f", "--", up.relative_to(p).as_posix()], cwd=str(p), check=True)
                subprocess.run(["git", "commit", "-q", "-m", "tracked mixed case"], cwd=str(p), check=True)
                up.unlink()
                rc_t, rt = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
                self.assertNotEqual(rc_t, 0, rt)
                self.assertIn("tracked by git", rt["error"])
                subprocess.run(["git", "rm", "-q", "--cached", "--", up.relative_to(p).as_posix()], cwd=str(p), check=True)
                subprocess.run(["git", "commit", "-q", "-m", "untrack"], cwd=str(p), check=True)
                shutil.rmtree(p / "Docs" / "Internal" / "specs")

            # M1: from the main checkout, a nested worktree's stale card is compared with the official one
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            self.assertEqual(rc_n, 0, rn)
            ref = rn["spec_ref"]
            self._fill_spec(p / ref)
            self._write_card(p, "T001", "in-progress", ref, scope="app.py")
            wt = p / ".worktrees" / "T001"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/codex/T001", str(wt)], cwd=str(p), check=True)
            self._write_card(wt, "T001", "in-progress", "", scope="app.py")
            nested_rel = ".worktrees/T001/tasks/T001-login.md"
            for given in (nested_rel, str(p / nested_rel)):
                rc_m, rm = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", given, "--dry-run")
                self.assertNotEqual(rc_m, 0, (given, rm))
                self.assertIn("disagrees between checkouts", rm["error"])
            # Official card's spec missing in the main checkout: no fallback to the worktree's copy
            self._write_card(wt, "T001", "in-progress", ref, scope="app.py")
            shutil.copytree(p / ref, wt / ref)
            shutil.rmtree(p / ref)
            rc_x, rx = run_script("dispatch.py", "review", str(wt), "--to", "claude", "--card", rel, "--dry-run")
            self.assertNotEqual(rc_x, 0, rx)
            self.assertIn("missing in the main checkout", rx["error"])

    def test_58_fifth_review_round_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Round5"
            p.mkdir()
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "r5", "--tier", "parallel")
            self._write_card(p, "T002", "in-progress", "", scope="src/")
            (p / "tasks" / "T002-login.md").rename(p / "tasks" / "T002-other.md")

            # H1: a '----' line or an exotic line break must not end the front matter early for some parsers
            card = p / "tasks" / "T001-login.md"
            rel = card.relative_to(p).as_posix()
            variants = {
                "dash-line": "---\nid: T001\nstatus: in-progress\nowner: codex\n----\nspec: docs/absent\nwrite_scope: [src/]\n---\n\nbody\n",
                "u2028": "---\nid: T001\nstatus: in-progress\nowner: codex\u2028spec: docs/absent\nwrite_scope: [src/]\n---\n\nbody\n",
            }
            for name, text in variants.items():
                card.write_text(text, encoding="utf-8")
                rc_v, vres = run_script("validate.py", str(p), "--strict")
                self.assertNotEqual(rc_v, 0, (name, vres))
                reason = "ambiguous '---' line" if name == "dash-line" else "unsupported line-break"
                self.assertTrue(any(reason in e for e in vres["errors"]), (name, vres))
                rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
                self.assertNotEqual(rc_w, 0, (name, rw))
                self.assertIn(reason, rw["error"])
                rc_r, rr = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", rel, "--dry-run")
                self.assertNotEqual(rc_r, 0, (name, rr))
                self.assertIn(reason, rr["error"])
                rc_c, rcl = run_script("claim.py", "claim", str(p), rel, "--agent", "codex", "--no-commit")
                self.assertNotEqual(rc_c, 0, (name, rcl))
                self.assertIn(reason, rcl["error"])
            card.unlink()

            # M1: a differently-cased path to a registered worktree is still matched to that worktree
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            self._fill_spec(p / ref)
            self._write_card(p, "T001", "in-progress", ref, scope="app.py")
            wt = p / ".worktrees" / "T001"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/codex/T001", str(wt)], cwd=str(p), check=True)
            self._write_card(wt, "T001", "in-progress", "", scope="app.py")
            if not (p / ".worktrees" / "t001").exists():
                self.skipTest("case-sensitive filesystem: differently-cased paths are different directories")
            for given in (".worktrees/t001/tasks/T001-login.md", str(p / ".worktrees" / "t001" / "tasks" / "T001-login.md")):
                rc_m, rm = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", given, "--dry-run")
                self.assertNotEqual(rc_m, 0, (given, rm))
                self.assertIn("disagrees between checkouts", rm["error"])

    # ---- P1: release preflight (release.py check) ----
    def _assert_release_self_check(self, repo: Path) -> None:
        """release.py reports the versions of the commit it reads (HEAD), whatever the working tree holds."""
        rc_s, rs = run_script("release.py", "check", str(repo), "0.0.1")
        self.assertEqual([f["path"] for f in rs["version_files"]], ["SKILL.md", "scripts/detect.py"], rs)
        committed_detect = subprocess.run(["git", "show", f"{rs['commit']}:scripts/detect.py"], cwd=str(repo),
                                          check=True, capture_output=True, text=True, encoding="utf-8").stdout
        head_version = re.search(r'^SKILL_VERSION = "([^"]+)"', committed_detect, re.M).group(1)
        self.assertEqual({f["found"] for f in rs["version_files"]}, {head_version}, rs)

    def _assert_toml(self, rel, text: str, sections: tuple, expected: list) -> None:
        """tomllib (3.11+) must return exactly `expected`; without tomllib (forced, and on 3.10) a clear error."""
        import builtins
        real_import = builtins.__import__

        def no_tomllib(name, *a, **k):
            if name == "tomllib":
                raise ModuleNotFoundError(name)
            return real_import(name, *a, **k)

        if HAS_TOMLLIB:
            self.assertEqual(sorted(rel.toml_section_version(text, sections)), sorted(expected), text)
        builtins.__import__ = no_tomllib
        try:
            with self.assertRaisesRegex(ValueError, r"needs Python 3\.11\+ \(tomllib\)"):
                rel.toml_section_version(text, sections)
        finally:
            builtins.__import__ = real_import

    def _release_repo(self, td: str, name: str = "Rel") -> Path:
        p = Path(td) / name
        p.mkdir()
        init_git(p)
        (p / "VERSION.txt").write_text("__version__ = '2.3.0'\n", encoding="utf-8")
        (p / "lib.py").write_text("VERSION = \"2.3.0\"\n", encoding="utf-8")
        (p / "CHANGELOG.md").write_text("# Changelog\n\n## v2.3.0 (2026-12-14)\n- x\n\n## v2.2.0\n", encoding="utf-8")
        (p / "release.json").write_text(json.dumps({
            "version_files": [
                {"path": "VERSION.txt", "pattern": "^__version__ = '(?P<version>[^']+)'"},
                {"path": "lib.py", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""},
            ],
        }), encoding="utf-8")
        (p / ".gitignore").write_text("local-notes.md\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
        subprocess.run(["git", "tag", "-a", "v2.2.0", "-m", "old"], cwd=str(p), check=True)
        return p

    @staticmethod
    def _repo_state(p: Path) -> tuple:
        files = {
            f.relative_to(p).as_posix(): f.read_bytes()
            for f in sorted(p.rglob("*")) if f.is_file() and ".git" not in f.relative_to(p).parts
        }
        git_out = lambda *a: subprocess.run(["git", *a], cwd=str(p), capture_output=True, text=True).stdout
        index = (p / ".git" / "index").read_bytes()
        return files, git_out("status", "--porcelain", "--ignored"), git_out("tag", "-l"), git_out("rev-parse", "HEAD"), index

    def test_59_release_check_passes_read_only_and_reports_every_problem(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            (p / "local-notes.md").write_text("ignored files do not make the tree dirty\n", encoding="utf-8")
            before = self._repo_state(p)
            for given in ("2.3.0", "v2.3.0"):
                rc, res = run_script("release.py", "check", str(p), given)
                self.assertEqual(rc, 0, res)
                self.assertTrue(res["ok"])
                self.assertEqual((res["version"], res["tag"]), ("2.3.0", "v2.3.0"))
                self.assertEqual(res["checked"], ["version_files", "changelog", "tag", "worktree"])
                self.assertEqual([f["found"] for f in res["version_files"]], ["2.3.0", "2.3.0"])
            self.assertEqual(self._repo_state(p), before)  # AC-1: nothing written, staged or tagged

            # AC-2: one location disagrees -> file name and actual version reported
            (p / "lib.py").write_text("VERSION = \"2.2.9\"\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "drift"], cwd=str(p), check=True)
            rc2, r2 = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc2, 1, r2)
            self.assertEqual(r2["errors"], ["lib.py: version is 2.2.9, expected 2.3.0"])

            # AC-3: Unreleased only + existing tag + dirty tree -> all reported at once
            (p / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n- x\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "unreleased"], cwd=str(p), check=True)
            (p / "scratch.txt").write_text("wip\n", encoding="utf-8")  # untracked -> dirty
            subprocess.run(["git", "tag", "-a", "v2.3.0", "-m", "dup"], cwd=str(p), check=True)
            rc3, r3 = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc3, 1, r3)
            errs = "\n".join(r3["errors"])
            self.assertIn("lib.py: version is 2.2.9", errs)
            self.assertIn("no '## v2.3.0' section", errs)
            self.assertIn("Tag v2.3.0 already exists", errs)
            self.assertIn("Working tree is not clean", errs)
            self.assertEqual(len(r3["errors"]), 4, r3)

    def test_60_release_check_semver_config_and_autodetect(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib
        rel = importlib.import_module("release")
        # AC-4: SemVer validation (only an invalid version stops the check early)
        for bad in ("2.3", "v2.3.0-", "02.3.0", "2.3.0.1", "", "v"):
            with self.assertRaises(ValueError, msg=bad):
                rel.normalize_version(bad)
        for good, norm in (("2.3.0", "2.3.0"), ("v2.3.0", "2.3.0"), ("2.3.0-rc.1", "2.3.0-rc.1"), ("1.0.0+build.5", "1.0.0+build.5")):
            self.assertEqual(rel.normalize_version(good), norm)
        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            rc, res = run_script("release.py", "check", str(p), "2.3")
            self.assertEqual(rc, 1, res)
            self.assertIn("Not a SemVer", res["error"])

            # Config errors: bad JSON, missing named group, path escaping the repo
            for cfg, needle in (
                ("{not json", "not valid JSON"),
                (json.dumps({"version_files": [{"path": "lib.py", "pattern": "VERSION = (.+)"}]}), "named group"),
                (json.dumps({"version_files": [{"path": "../x.py", "pattern": "(?P<version>.+)"}]}), "escapes the repository"),
                (json.dumps({"version_files": []}), "non-empty list"),
            ):
                (p / "release.json").write_text(cfg, encoding="utf-8")
                subprocess.run(["git", "commit", "-qam", "cfg"], cwd=str(p), check=True)  # the check reads the commit
                rc_c, rcfg = run_script("release.py", "check", str(p), "2.3.0")
                self.assertEqual(rc_c, 1, rcfg)
                self.assertTrue(any(needle in e for e in rcfg["errors"]), (needle, rcfg))

            # AC-6: ordinary projects without release.json; CRLF + BOM changelog; pre-release heading
            q = Path(td) / "Auto"
            q.mkdir()
            init_git(q)
            (q / "pyproject.toml").write_text(
                "[build-system]\nrequires = []\n\n[project]\nname = \"x\"\nversion = \"2.3.0-rc.1\"\n\n[tool.x]\nversion = \"9\"\n",
                encoding="utf-8")
            (q / "package.json").write_text(json.dumps({"name": "x", "version": "2.3.0-rc.1",
                                                        "devDependencies": {"a": {"version": "1.0.0"}}}), encoding="utf-8")
            (q / "CHANGELOG.md").write_bytes("\ufeff# Changelog\r\n\r\n## [2.3.0-rc.1] - 2026-12-14\r\n- x\r\n".encode("utf-8"))
            subprocess.run(["git", "add", "-A"], cwd=str(q), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(q), check=True)
            rc_a, ra = run_script("release.py", "check", str(q), "v2.3.0-rc.1")
            self.assertEqual([f["path"] for f in ra["version_files"]], ["pyproject.toml", "package.json"])
            if not HAS_TOMLLIB:  # Python 3.10: TOML is not guessed; package.json still works
                self.assertEqual(rc_a, 1, ra)
                self.assertEqual(ra["errors"], ["pyproject.toml: reading versions from TOML needs Python 3.11+ (tomllib); "
                                                "use Python 3.11+ or register the version location in release.json"])
            else:
                self.assertEqual(rc_a, 0, ra)
                (q / "Cargo.toml").write_text("[package]\nname = \"x\"\nversion = \"2.2.0\"\n", encoding="utf-8")
                subprocess.run(["git", "add", "-A"], cwd=str(q), check=True)
                subprocess.run(["git", "commit", "-q", "-m", "cargo"], cwd=str(q), check=True)
                rc_g, rg = run_script("release.py", "check", str(q), "2.3.0-rc.1")
                self.assertEqual(rc_g, 1, rg)
                self.assertEqual(rg["errors"], ["Cargo.toml: version is 2.2.0, expected 2.3.0-rc.1"])

            # No registered location at all, and not a git repository: reported, not crashed
            e = Path(td) / "Empty"
            e.mkdir()
            (e / "CHANGELOG.md").write_text("## v1.0.0\n", encoding="utf-8")
            rc_e, re_ = run_script("release.py", "check", str(e), "1.0.0")
            self.assertEqual(rc_e, 1, re_)
            self.assertTrue(any("No version locations registered" in x for x in re_["errors"]), re_)
            self.assertTrue(any("Not a git repository" in x for x in re_["errors"]), re_)

            # This repository registers its own version locations (self-check, see _assert_release_self_check)
            self._assert_release_self_check(SKILL_DIR)
            # The self-check must hold during a release: bumped in the working tree, not committed yet
            mirror = Path(td) / "Mirror"
            mirror.mkdir()
            init_git(mirror)
            for rel_path in ("SKILL.md", "scripts/detect.py", "release.json", "CHANGELOG.md"):
                blob = subprocess.run(["git", "show", f"HEAD:{rel_path}"], cwd=str(SKILL_DIR), check=True,
                                      capture_output=True).stdout
                (mirror / rel_path).parent.mkdir(parents=True, exist_ok=True)
                (mirror / rel_path).write_bytes(blob)
            subprocess.run(["git", "add", "-A"], cwd=str(mirror), check=True)
            subprocess.run(["git", "commit", "-qm", "mirror"], cwd=str(mirror), check=True)
            for rel_path, pattern in (("SKILL.md", r"^(# RepoKeel（v)[^）]+(）)"),
                                      ("scripts/detect.py", r'^(SKILL_VERSION = ")[^"]+(")')):
                f = mirror / rel_path
                f.write_text(re.sub(pattern, r"\g<1>99.0.0\g<2>", f.read_text(encoding="utf-8"), count=1, flags=re.M),
                             encoding="utf-8")
            self.assertIn('SKILL_VERSION = "99.0.0"', (mirror / "scripts" / "detect.py").read_text(encoding="utf-8"))
            import detect as detect_mod
            from unittest import mock
            # The imported module also says 99.0.0 (as during a real bump), so neither the working-tree file nor
            # `from detect import SKILL_VERSION` can stand in for the committed version
            with mock.patch.object(detect_mod, "SKILL_VERSION", "99.0.0"):
                self._assert_release_self_check(mirror)

            # Bumped in the working tree but not committed yet: the check reports HEAD's version and a dirty tree
            b = self._release_repo(td, "Bump")
            (b / "VERSION.txt").write_text("__version__ = '2.4.0'\n", encoding="utf-8")
            (b / "lib.py").write_text("VERSION = \"2.4.0\"\n", encoding="utf-8")
            rc_b, rb = run_script("release.py", "check", str(b), "2.4.0")
            self.assertEqual(rc_b, 1, rb)
            self.assertEqual([f["found"] for f in rb["version_files"]], ["2.3.0", "2.3.0"])
            self.assertIn("Working tree is not clean", "\n".join(rb["errors"]))
            subprocess.run(["git", "commit", "-qam", "bump"], cwd=str(b), check=True)
            (b / "CHANGELOG.md").write_text("## v2.4.0\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "changelog"], cwd=str(b), check=True)
            rc_b2, rb2 = run_script("release.py", "check", str(b), "2.4.0")
            self.assertEqual((rc_b2, rb2["errors"]), (0, []), rb2)

    def test_61_release_intent_and_checklist(self) -> None:
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        row = next((l for l in skill.splitlines() if l.startswith("| `release` |")), "")
        self.assertTrue(row, "SKILL.md intent table lacks a release row")
        self.assertIn("references/release.md", row)
        self.assertIn("release.py check", row)
        self.assertIn("用户确认", row)
        checklist = (SKILL_DIR / "references" / "release.md").read_text(encoding="utf-8")
        for needle in ("SemVer", "release.json", "CHANGELOG", "MIGRATIONS", "release.py check", "全量测试",
                       "merge --ff-only", "git tag -a", "向用户确认", "CI", "gh release create", "回滚", "--force"):
            self.assertIn(needle, checklist, needle)
        # CI gate comes first: CI on the release commit -> fast-forward merge -> tag (never tag before CI)
        i_ci, i_merge, i_tag = (checklist.index(x) for x in ("## 5. 先让 CI 验证发版提交", "## 6. 合并到主分支", "## 7. 打标签并推送"))
        self.assertLess(i_ci, i_merge)
        self.assertLess(i_merge, i_tag)
        self.assertIn("gh pr create", checklist[i_ci:i_merge])
        # The CI result must be tied to the release commit: exact SHA, and the PR merge tree equals it
        self.assertIn("gh run list --commit $SHA", checklist[i_ci:i_merge])
        self.assertIn("git merge-base --is-ancestor origin/<主分支> $SHA", checklist[i_ci:i_merge])
        self.assertIn("同一个 SHA", checklist[i_merge:i_tag])
        # Pre-releases are never marked latest
        self.assertIn("--prerelease", checklist)
        self.assertIn("不加 `--latest`", checklist)
        # Generic: the checklist never hard-codes RepoKeel's own version files
        self.assertNotIn("detect.py", checklist)
        self.assertNotIn("SKILL.md", checklist)

    def test_62_review_dimensions_test_rules_and_ci_gate(self) -> None:
        dims = ("设计", "功能正确性", "复杂度", "测试", "命名与注释", "文档", "安全")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Gate"
            p.mkdir()
            init_git(p)
            (p / "pyproject.toml").write_text("[project]\nname = \"g\"\nversion = \"0.1.0\"\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            rc_b, rb = run_script("bootstrap.py", str(p), "--summary", "g", "--profiles", "A", "--tier", "standard")
            self.assertEqual(rc_b, 0, rb)
            agents = (p / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("新逻辑须带测试且修复类测试先在旧代码上失败", agents)
            self.assertIn("CI 全绿才能合并或发版", agents)
            self.assertLessEqual(len(agents.splitlines()), 200)
            # AC-7: the review brief carries every dimension and the test-effectiveness verdict
            (p / "pyproject.toml").write_text("[project]\nname = \"g\"\nversion = \"0.2.0\"\n", encoding="utf-8")
            rc_r, rr = run_script("dispatch.py", "review", str(p), "--to", "claude", "--dry-run")
            self.assertEqual(rc_r, 0, rr)
            for d in dims:
                self.assertIn(f"**{d}**", rr["prompt"], d)
            self.assertIn("测试有效性", rr["prompt"])
            self.assertIn("修复前的代码上失败", rr["prompt"])
        # AC-8: Profile A section 12
        prof = (SKILL_DIR / "references" / "profiles" / "A-engineering.md").read_text(encoding="utf-8")
        sec = prof[prof.index("12. **测试要求与合并门禁**"):]
        for needle in ("必须带测试", "修复前的代码上失败", "断言校验具体原因", "flaky", "禁止靠重跑", "CI 全部通过才能合并或发版",
                       "references/release.md", "依赖漏洞扫描", "密钥扫描"):
            self.assertIn(needle, sec, needle)

    def test_63_golden_cases_for_briefs_and_intent_routing(self) -> None:
        samples = SKILL_DIR / "samples"
        briefs = json.loads((samples / "dispatch-briefs.json").read_text(encoding="utf-8"))
        routing = json.loads((samples / "intent-routing.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(briefs), 5)
        self.assertGreaterEqual(len(routing), 10)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Golden"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "golden", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            self._fill_spec(p / ref)
            (p / ref / "spec.md").write_text(
                (p / ref / "spec.md").read_text(encoding="utf-8") + "\n- **AC-3**：GOLDEN-AC-MARK\n", encoding="utf-8")
            self._confirm_spec(p / ref)
            card = self._write_card(p, "T001", "todo", ref, scope="app.py")
            rel = card.relative_to(p).as_posix()
            (p / "app.py").write_text("print(2)\n", encoding="utf-8")
            rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertEqual(rc_w, 0, rw)
            rc_r, rr = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", rel, "--dry-run")
            self.assertEqual(rc_r, 0, rr)
            # The brief names the diff base by commit, so pre-existing issues are judged against it
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(p), check=True, capture_output=True,
                                  text=True).stdout.strip()
            self.assertEqual((rr["diff_base"], rr["diff_base_sha"]), ("HEAD", head))
            self.assertIn(f"Diff 基线：`HEAD`（{head}）", rr["prompt"])
            rc_b, rb = run_script("dispatch.py", "review", str(p), "--to", "claude", "--base", head[:12], "--dry-run")
            self.assertEqual(rc_b, 0, rb)
            self.assertIn(f"Diff 基线：`{head[:12]}`（{head}）", rb["prompt"])
            # Design review of the v2.4.1 replay sample (spec + design only, no diff)
            sample_ref = "docs/specs/design-review-v241"
            shutil.copytree(samples / "design-review-v241", p / sample_ref)
            rc_s, rs = run_script("dispatch.py", "review", str(p), "--to", "claude", "--spec", sample_ref, "--dry-run")
            self.assertEqual(rc_s, 0, rs)
            self.assertEqual((rs["mode"], rs["diff_delivery"]), ("design", "none"))
            self.assertNotIn("待审查 Diff", rs["prompt"])
            prompts = {"work": rw["prompt"], "review": rr["prompt"], "review_spec": rs["prompt"]}
            for case in briefs:
                for needle in case["must_contain"]:
                    self.assertIn(needle, prompts[case["command"]], f"{case['name']}: {needle}")

        rows = {}
        for line in (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\| `(\w+)` \|(.*)$", line)
            if m:
                rows[m.group(1)] = m.group(2)
        for case in routing:
            self.assertIn(case["intent"], rows, case)
            for kw in case["keywords"]:
                self.assertIn(kw, rows[case["intent"]], (case["utterance"], kw))

    def test_64_release_check_hardening(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib
        rel = importlib.import_module("release")
        # M1: SemVer digits are ASCII only
        for bad in ("1\uff12.0.0", "1.0.0-1\u0663", "1.0.0-rc.\u0661"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                rel.normalize_version(bad)
        # H4: real heading lines only, outside fenced code, brackets balanced
        good = "# C\n\n## [2.3.0] - 2026-12-14\n"
        self.assertTrue(rel.changelog_has_heading(good, "2.3.0"))
        self.assertTrue(rel.changelog_has_heading("## v2.3.0 (2026-12-14)\n", "2.3.0"))
        for bad in ("## Unreleased\n```md\n## v2.3.0\n```\n", "## Unreleased\n~~~\n## 2.3.0\n~~~\n",
                    "##\n2.3.0\n", "## [2.3.0\n", "## 2.3.0]\n", "## v2.3.0.1\n", "### v2.3.0\n"):
            self.assertFalse(rel.changelog_has_heading(bad, "2.3.0"), repr(bad))
        # M2: TOML array tables and multi-line strings are not the project version; without tomllib -> clear error
        toml = ('[project]\nname = "x"\ndescription = """\nversion = "2.2.0"\n"""\nversion = "2.3.0"\n'
                '[[project.authors]]\nversion = "9.9.9"\n')
        self._assert_toml(rel, toml, ("project",), ["2.3.0"])

        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            # H1: a stat-dirty index (content unchanged, mtime changed) is never rewritten by the check
            os.utime(p / "lib.py", (1_000_000_000, 1_000_000_000))
            idx = (p / ".git" / "index").read_bytes()
            rc, res = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc, 0, res)
            self.assertEqual((p / ".git" / "index").read_bytes(), idx)

            # H3: untracked files count even when status.showUntrackedFiles=no
            subprocess.run(["git", "config", "status.showUntrackedFiles", "no"], cwd=str(p), check=True)
            (p / "forgotten.py").write_text("x = 1\n", encoding="utf-8")
            rc_u, ru = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc_u, 1, ru)
            self.assertTrue(any("Working tree is not clean" in e and "forgotten.py" in e for e in ru["errors"]), ru)
            (p / "forgotten.py").unlink()

            # H2: version files must be committed (ignored/private files refused) and captures never echoed
            (p / "local-notes.md").write_text("token = 'SECRET-VALUE-123'\n", encoding="utf-8")
            (p / "release.json").write_text(json.dumps({"version_files": [
                {"path": "local-notes.md", "pattern": "^token = '(?P<version>[^']+)'"}]}), encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "cfg"], cwd=str(p), check=True)
            rc_s, rs = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc_s, 1, rs)
            self.assertNotIn("SECRET-VALUE-123", json.dumps(rs, ensure_ascii=False))
            self.assertTrue(any("not committed in HEAD" in e for e in rs["errors"]), rs)
            # A committed file whose capture is not a version: reported, the captured text never echoed
            (p / "settings.py").write_text("token = 'SECRET-VALUE-456'\n", encoding="utf-8")
            (p / "release.json").write_text(json.dumps({"version_files": [
                {"path": "settings.py", "pattern": "^token = '(?P<version>[^']+)'"}]}), encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-qm", "settings"], cwd=str(p), check=True)
            rc_n, rn = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc_n, 1, rn)
            self.assertNotIn("SECRET-VALUE-456", json.dumps(rn, ensure_ascii=False))
            self.assertIn("settings.py: 1 captured value(s) are not SemVer versions", rn["errors"])
            # release.json itself may not point outside the repository
            outside = Path(td) / "outside.json"
            outside.write_text(json.dumps({"version_files": [{"path": "lib.py", "pattern": "(?P<version>.+)"}]}), encoding="utf-8")
            (p / "release.json").unlink()
            if probe_symlink():
                os.symlink(outside, p / "release.json")
                rc_l, rl = run_script("release.py", "check", str(p), "2.3.0")
                self.assertEqual(rc_l, 1, rl)
                self.assertIn("path escapes the repository: 'release.json'", rl["errors"])
                self.assertEqual(rl["version_files"], [])
                (p / "release.json").unlink()

            # M3: optional group not matched, missing directory -> JSON errors, never a traceback
            (p / "release.json").write_text(json.dumps({"version_files": [
                {"path": "lib.py", "pattern": "^VERSION = (?:\"(?P<version>[^\"]+)\"|other)"},
                {"path": "lib.py", "pattern": "^(?:nothing(?P<version>x))?VERSION"}]}), encoding="utf-8")
            subprocess.run(["git", "add", "release.json"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-qm", "cfg"], cwd=str(p), check=True)
            rc_o, ro = run_script("release.py", "check", str(p), "2.3.0")
            self.assertIn("errors", ro, ro)
            self.assertTrue(any("lib.py: no version found" in e for e in ro["errors"]), ro)
            rc_m, rm = run_script("release.py", "check", str(Path(td) / "nope"), "2.3.0")
            self.assertEqual(rc_m, 1, rm)
            self.assertIn("not found", rm["error"])

    def test_65_release_check_second_review_round(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import builtins
        import importlib
        rel = importlib.import_module("release")
        # H2: an info-string line inside an open fence does not close it (CommonMark)
        for bad in ("## Unreleased\n~~~text\n~~~md\n## v2.3.0\n~~~\n",
                    "## Unreleased\n```\n``` md\n## v2.3.0\n```\n",
                    "## Unreleased\n````\n```\n## v2.3.0\n````\n"):
            self.assertFalse(rel.changelog_has_heading(bad, "2.3.0"), repr(bad))
        self.assertTrue(rel.changelog_has_heading("~~~\nx\n~~~  \n## v2.3.0\n", "2.3.0"))
        # H3: every supported table is reported, so conflicting declarations are caught
        dual = '[project]\nversion = "2.3.0"\n\n[tool.poetry]\nversion = "2.2.0"\n'
        self._assert_toml(rel, dual, ("project", "tool.poetry"), ["2.2.0", "2.3.0"])
        # M1: a commented triple quote never hides the real version
        tricky = '[project]\n# """\nversion = "2.2.0"\ndescription = """\nversion = "2.3.0"\n"""\n'
        self._assert_toml(rel, tricky, ("project",), ["2.2.0"])

        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            q = Path(td) / "Dual"
            q.mkdir()
            init_git(q)
            (q / "pyproject.toml").write_text(dual, encoding="utf-8")
            (q / "CHANGELOG.md").write_text("## v2.3.0\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(q), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(q), check=True)
            rc_d, rd = run_script("release.py", "check", str(q), "2.3.0")
            self.assertEqual(rc_d, 1, rd)
            self.assertIn("pyproject.toml: version is 2.2.0, 2.3.0, expected 2.3.0" if HAS_TOMLLIB
                          else "pyproject.toml: reading versions from TOML needs Python 3.11+ (tomllib); "
                               "use Python 3.11+ or register the version location in release.json", rd["errors"])

            # H1: an untracked or ignored version file is never read, so its value never reaches the output
            (p / "local-notes.md").write_text("VERSION = \"7.7.7\"\n", encoding="utf-8")
            (p / "release.json").write_text(json.dumps({"version_files": [
                {"path": "local-notes.md", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""}]}), encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "cfg"], cwd=str(p), check=True)
            rc_u, ru = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc_u, 1, ru)
            self.assertNotIn("7.7.7", json.dumps(ru, ensure_ascii=False))
            self.assertIn("local-notes.md: not committed in HEAD (files read by the check must be committed; staged is not enough)", ru["errors"])
            # ... and a committed symlink pointing at an ignored file is refused as well
            if probe_symlink():
                os.symlink("local-notes.md", p / "ver-link.md")
                (p / "release.json").write_text(json.dumps({"version_files": [
                    {"path": "ver-link.md", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""}]}), encoding="utf-8")
                subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
                subprocess.run(["git", "commit", "-qm", "link"], cwd=str(p), check=True)
                rc_l, rl = run_script("release.py", "check", str(p), "2.3.0")
                self.assertEqual(rc_l, 1, rl)
                self.assertNotIn("7.7.7", json.dumps(rl, ensure_ascii=False))
                self.assertIn("ver-link.md: must be a regular file, not a symlink", rl["errors"])

            # M2: running the check never writes __pycache__ next to the scripts (read-only for this checkout too)
            copy = Path(td) / "skillcopy"
            shutil.copytree(SKILL_DIR / "scripts", copy / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
            env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
            subprocess.run([PYTHON, str(copy / "scripts" / "release.py"), "check", str(p), "2.3.0"],
                           capture_output=True, env=env)
            self.assertFalse((copy / "scripts" / "__pycache__").exists())

    def test_66_release_check_third_review_round(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import builtins
        import importlib
        rel = importlib.import_module("release")
        # H3: quoted keys, dotted keys and quoted table names are all versions; non-string declarations refused
        for text, expected in (
            ('[project]\nversion = "2.3.0"\n\n[tool.poetry]\n"version" = "2.2.0"\n', ["2.2.0", "2.3.0"]),
            ('project.version = "2.2.0"\n[tool.poetry]\nversion = "2.3.0"\n', ["2.2.0", "2.3.0"]),
            ('[project]\nversion = "2.3.0"\n[tool]\npoetry.version = "2.2.0"\n', ["2.2.0", "2.3.0"]),
            ('[project]\nversion = "2.3.0"\n[tool."poetry"]\nversion = "2.2.0"\n', ["2.2.0", "2.3.0"]),
            ('[project]\nversion = "2.3.0"\n[ tool . poetry ]\nversion = "2.2.0"\n', ["2.2.0", "2.3.0"]),
        ):
            self._assert_toml(rel, text, ("project", "tool.poetry"), expected)
        if HAS_TOMLLIB:
            with self.assertRaisesRegex(ValueError, "not a plain string"):
                rel.toml_section_version('[project]\nversion = 123\n\n[tool.poetry]\nversion = "2.3.0"\n',
                                         ("project", "tool.poetry"))

        with tempfile.TemporaryDirectory() as td:
            # H1: outside git (or when git fails) no version file is read at all
            e = Path(td) / "NoGit"
            e.mkdir()
            (e / "pyproject.toml").write_text('[project]\nversion = "7.7.7"\n', encoding="utf-8")
            (e / "CHANGELOG.md").write_text("## v7.7.7\n", encoding="utf-8")
            rc_n, rn = run_script("release.py", "check", str(e), "7.7.7")
            self.assertEqual(rc_n, 1, rn)
            self.assertNotIn("7.7.7", json.dumps(rn["version_files"]))
            self.assertIn("pyproject.toml: cannot verify that it is committed (not a git repository root, or git failed)", rn["errors"])

            p = self._release_repo(td)
            rc_g, rg = run_script("release.py", "check", str(p), "2.3.0", env_extra={"GIT_DIR": str(Path(td) / "no-such-git")})
            self.assertEqual(rc_g, 1, rg)
            self.assertEqual(rg["version_files"], [])  # release.json itself cannot be verified, so it is not read
            self.assertIn("release.json: cannot verify that it is committed (not a git repository root, or git failed)", rg["errors"])
            # A staged-only version file is not committed
            (p / "staged.py").write_text("V = '2.3.0'\n", encoding="utf-8")
            (p / "release.json").write_text(json.dumps({"version_files": [
                {"path": "staged.py", "pattern": "^V = '(?P<version>[^']+)'"}]}), encoding="utf-8")
            subprocess.run(["git", "add", "release.json"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-qm", "cfg"], cwd=str(p), check=True)
            subprocess.run(["git", "add", "staged.py"], cwd=str(p), check=True)
            rc_s, rs = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc_s, 1, rs)
            self.assertIn("staged.py: not committed in HEAD (files read by the check must be committed; staged is not enough)", rs["errors"])
            self.assertEqual(rs["version_files"], [{"path": "staged.py", "found": None}])

        # M1: merge and tag are pinned to the CI-verified SHA
        checklist = (SKILL_DIR / "references" / "release.md").read_text(encoding="utf-8")
        self.assertIn("git merge --ff-only $SHA", checklist)
        self.assertIn("git rev-parse <主分支>` 等于 `$SHA`", checklist)
        self.assertIn('git tag -a vX.Y.Z $SHA -m', checklist)
        self.assertIn("git rev-parse vX.Y.Z^{commit}` 等于 `$SHA`", checklist)

    def test_67_release_check_reads_only_committed_files_from_repo_root(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib
        rel = importlib.import_module("release")
        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            # H1: a subdirectory is refused (committed paths are looked up from the root), nothing read
            sub = p / "sub"
            sub.mkdir()
            (sub / "lib.py").write_text("VERSION = \"2.3.0\"\n", encoding="utf-8")  # untracked twin of a root file
            (sub / "CHANGELOG.md").write_text("## v2.3.0\n", encoding="utf-8")
            (sub / "release.json").write_text(json.dumps({"version_files": [
                {"path": "lib.py", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""}]}), encoding="utf-8")
            rc_s, rs = run_script("release.py", "check", str(sub), "2.3.0")
            self.assertEqual(rc_s, 1, rs)
            self.assertIn("Run the check on the repository root (git rev-parse --show-toplevel), not a subdirectory", rs["errors"])
            self.assertEqual(rs["version_files"], [])
            self.assertEqual(rs["errors"], ["Run the check on the repository root (git rev-parse --show-toplevel), not a subdirectory"])
            self.assertEqual(rs["checked"], [])
            shutil.rmtree(sub)

            # H3: the changelog goes through the same gate; an ignored file is never read, by any config path
            (p / "local-notes.md").write_text("## v2.3.0\nVERSION = \"2.3.0\"\n", encoding="utf-8")
            (p / "release.json").write_text(json.dumps({
                "version_files": [{"path": "local-notes.md", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""},
                                  {"path": "./local-notes.md", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""}],
                "changelog": "local-notes.md"}), encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "cfg"], cwd=str(p), check=True)
            reads: list[str] = []
            real_read = rel.read_committed

            def spy(root_, rel_path, oid):
                reads.append(Path(rel_path).name)
                return real_read(root_, rel_path, oid)

            rel.read_committed = spy
            try:
                res = rel.check(p.resolve(), "2.3.0")
                old_git_dir = os.environ.get("GIT_DIR")
                os.environ["GIT_DIR"] = str(Path(td) / "no-such-git")  # git unavailable: still nothing read
                try:
                    res_nogit = rel.check(p.resolve(), "2.3.0")
                finally:
                    if old_git_dir is None:
                        os.environ.pop("GIT_DIR", None)
                    else:
                        os.environ["GIT_DIR"] = old_git_dir
            finally:
                rel.read_committed = real_read
            self.assertNotIn("local-notes.md", reads)
            self.assertFalse(res["ok"])
            self.assertIn("local-notes.md: not committed in HEAD (files read by the check must be committed; staged is not enough)",
                          res["errors"])
            self.assertFalse(res_nogit["ok"])

    def test_68_release_json_passes_the_committed_file_gate(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib
        rel = importlib.import_module("release")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Cfg"
            p.mkdir()
            init_git(p)
            (p / "package.json").write_text(json.dumps({"name": "x", "version": "2.2.9"}), encoding="utf-8")
            (p / "ALT.txt").write_text("v=2.3.0\n", encoding="utf-8")
            (p / "other.json").write_text(json.dumps({"version_files": [{"path": "ALT.txt", "pattern": "^v=(?P<version>.+)$"}]}),
                                          encoding="utf-8")
            (p / "CHANGELOG.md").write_text("## v2.3.0\n", encoding="utf-8")
            (p / ".gitignore").write_text("release.json\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            root = p.resolve()

            def run_spied(env: dict | None = None) -> tuple[dict, list[str]]:
                reads: list[str] = []
                real_read = rel.read_committed

                def spy(root_, rel_path, oid):
                    reads.append(Path(rel_path).name)
                    return real_read(root_, rel_path, oid)

                saved = {k: os.environ.get(k) for k in (env or {})}
                os.environ.update(env or {})
                rel.read_committed = spy
                try:
                    return rel.check(root, "2.3.0"), reads
                finally:
                    rel.read_committed = real_read
                    for k, v in saved.items():
                        if v is None:
                            os.environ.pop(k, None)
                        else:
                            os.environ[k] = v

            # Without config: the committed package.json (2.2.9) makes the check fail
            res0, _ = run_spied()
            self.assertFalse(res0["ok"])
            self.assertIn("package.json: version is 2.2.9, expected 2.3.0", res0["errors"])

            # An ignored local release.json redirecting to a matching file must not flip the verdict
            (p / "release.json").write_text((p / "other.json").read_text(encoding="utf-8"), encoding="utf-8")
            res1, reads1 = run_spied()
            self.assertFalse(res1["ok"])
            self.assertNotIn("release.json", reads1)
            self.assertNotIn("package.json", reads1)  # no silent fallback to auto-detection either
            self.assertIn("release.json: not committed in HEAD (files read by the check must be committed; staged is not enough)",
                          res1["errors"])
            self.assertEqual(res1["version_files"], [])

            # Git unavailable: the config is not read
            res2, reads2 = run_spied({"GIT_DIR": str(Path(td) / "no-such-git")})
            self.assertFalse(res2["ok"])
            self.assertNotIn("release.json", reads2)

            # A symlinked release.json (even to a committed file) is refused unread
            (p / "release.json").unlink()
            if probe_symlink():
                os.symlink("other.json", p / "release.json")
                res3, reads3 = run_spied()
                self.assertFalse(res3["ok"])
                self.assertNotIn("release.json", reads3)  # L1: the link itself is not followed either
                self.assertNotIn("other.json", reads3)
                self.assertIn("release.json: must be a regular file, not a symlink", res3["errors"])

    def test_69_release_check_reads_the_pinned_commit_not_the_worktree(self) -> None:
        def git_(p: Path, *args: str) -> str:
            return subprocess.run(["git", *args], cwd=str(p), check=True, capture_output=True, text=True).stdout

        def check(p: Path) -> dict:
            r = subprocess.run([sys.executable, str(SCRIPTS_DIR / "release.py"), "check", str(p), "2.3.0"],
                               capture_output=True, text=True, timeout=30)  # never hangs
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            return json.loads(r.stdout)

        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            (p / "lib.py").write_text("VERSION = \"2.2.9\"\n", encoding="utf-8")
            (p / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n- x\n", encoding="utf-8")
            (p / "ALT.txt").write_text("VERSION = \"2.3.0\"\n", encoding="utf-8")
            git_(p, "add", "-A")
            git_(p, "commit", "-qm", "drift")
            head = git_(p, "rev-parse", "HEAD").strip()

            # H1: local edits that git status does not report must not change the verdict
            git_(p, "update-index", "--assume-unchanged", "release.json")
            (p / "release.json").write_text(json.dumps({"version_files": [
                {"path": "ALT.txt", "pattern": "^VERSION = \"(?P<version>[^\"]+)\""}]}), encoding="utf-8")
            git_(p, "update-index", "--skip-worktree", "lib.py", "CHANGELOG.md")
            (p / "lib.py").write_text("VERSION = \"2.3.0\"\n", encoding="utf-8")
            (p / "CHANGELOG.md").write_text("## v2.3.0\n", encoding="utf-8")
            self.assertEqual(git_(p, "status", "--porcelain"), "")  # git really hides them
            r = check(p)
            self.assertEqual(r["commit"], head)
            self.assertEqual(r["version_files"], [{"path": "VERSION.txt", "found": "2.3.0"},
                                                  {"path": "lib.py", "found": "2.2.9"}])
            self.assertEqual(r["errors"], ["lib.py: version is 2.2.9, expected 2.3.0",
                                           "CHANGELOG.md: no '## v2.3.0' section (an 'Unreleased' heading does not count)"])

            # M1: a special file in place of a committed version file is never opened
            if hasattr(os, "mkfifo"):
                git_(p, "update-index", "--assume-unchanged", "VERSION.txt")
                (p / "VERSION.txt").unlink()
                os.mkfifo(p / "VERSION.txt")
                r2 = check(p)
                self.assertEqual(r2["version_files"][0], {"path": "VERSION.txt", "found": "2.3.0"})
                (p / "release.json").unlink()  # assume-unchanged above: git status stays clean
                os.mkfifo(p / "release.json")
                r3 = check(p)  # the config comes from the commit; the FIFO is never opened
                self.assertEqual(r3["version_files"], [{"path": "VERSION.txt", "found": "2.3.0"},
                                                       {"path": "lib.py", "found": "2.2.9"}])

    def test_70_release_check_git_failures_replace_refs_and_lazy_fetch(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib
        rel = importlib.import_module("release")

        def git_(p: Path, *args: str, stdin: str | None = None) -> str:
            return subprocess.run(["git", *args], cwd=str(p), check=True, capture_output=True, text=True,
                                  input=stdin).stdout.strip()

        with tempfile.TemporaryDirectory() as td:
            # H2: a replace ref cannot swap the content of the pinned commit
            p = self._release_repo(td)
            (p / "lib.py").write_text("VERSION = \"2.2.9\"\n", encoding="utf-8")
            git_(p, "commit", "-qam", "drift")
            old_blob = git_(p, "rev-parse", "HEAD:lib.py")
            new_blob = git_(p, "hash-object", "-w", "--stdin", stdin="VERSION = \"2.3.0\"\n")
            git_(p, "replace", old_blob, new_blob)
            self.assertEqual(git_(p, "cat-file", "blob", old_blob), "VERSION = \"2.3.0\"")  # git does follow it
            rc, r = run_script("release.py", "check", str(p), "2.3.0")
            self.assertEqual(rc, 1, r)
            self.assertIn({"path": "lib.py", "found": "2.2.9"}, r["version_files"])
            self.assertIn("lib.py: version is 2.2.9, expected 2.3.0", r["errors"])

            # H1: a git failure is never mistaken for "no release.json" (no fallback to auto-detection)
            q = Path(td) / "Fail"
            q.mkdir()
            init_git(q)
            (q / "package.json").write_text(json.dumps({"name": "x", "version": "2.3.0"}), encoding="utf-8")
            (q / "V.txt").write_text("v=2.2.9\n", encoding="utf-8")
            (q / "CHANGELOG.md").write_text("## v2.3.0\n", encoding="utf-8")
            (q / "release.json").write_text(json.dumps({"version_files": [{"path": "V.txt", "pattern": "^v=(?P<version>.+)$"}]}),
                                            encoding="utf-8")
            git_(q, "add", "-A")
            git_(q, "commit", "-qm", "init")
            git_(q, "update-index", "--assume-unchanged", "release.json")
            (q / "release.json").unlink()  # not checked out, git status still clean
            real_entry = rel.committed_entry

            def failing(fail_for: str):
                def entry(root_, commit_, rel_path):
                    return None if rel_path == fail_for else real_entry(root_, commit_, rel_path)
                return entry

            rel.committed_entry = failing("release.json")
            try:
                res = rel.check(q.resolve(), "2.3.0")
            finally:
                rel.committed_entry = real_entry
            self.assertFalse(res["ok"])
            self.assertEqual(res["version_files"], [])
            self.assertIn("release.json: cannot verify whether it is committed (git failed)", res["errors"])
            # ... and a candidate git cannot answer for is reported, not skipped
            git_(q, "update-index", "--no-assume-unchanged", "release.json")
            git_(q, "rm", "-q", "release.json")
            git_(q, "commit", "-qm", "auto")
            git_(q, "update-index", "--assume-unchanged", "package.json")
            (q / "package.json").unlink()
            rel.committed_entry = failing("package.json")
            try:
                res2 = rel.check(q.resolve(), "2.3.0")
            finally:
                rel.committed_entry = real_entry
            self.assertFalse(res2["ok"])
            self.assertEqual(res2["version_files"], [{"path": "package.json", "found": None}])
            self.assertIn("package.json: cannot verify that it is committed (git failed)", res2["errors"])

            # M1: every git call disables replacement objects and lazy fetching
            calls: list[tuple[list, dict]] = []
            real_run = rel.subprocess.run

            def spy_run(cmd, *a, **k):
                calls.append((list(cmd), k.get("env") or {}))
                return real_run(cmd, *a, **k)

            rel.subprocess.run = spy_run
            try:
                rel.check(p.resolve(), "2.3.0")
            finally:
                rel.subprocess.run = real_run
            self.assertTrue(any("cat-file" in c for c, _ in calls))
            for cmd, env in calls:
                self.assertEqual(cmd[:3], ["git", "--no-optional-locks", "--no-replace-objects"], cmd)
                self.assertEqual((env.get("GIT_NO_LAZY_FETCH"), env.get("GIT_NO_REPLACE_OBJECTS")), ("1", "1"), cmd)
            # A partial clone is refused, before any object-reading query, unless Git honours GIT_NO_LAZY_FETCH
            # (2.45+); simulated versions, so the outcome never depends on the host's git
            refused = ("Partial clone: reading committed files could fetch from the network; use Git 2.45+ "
                       "(GIT_NO_LAZY_FETCH) or a full clone")
            real_git = rel.git

            def run_as(version: str, fail_config: bool = False) -> tuple[dict, list]:
                seen: list = []

                def fake_git(root_, *args):
                    seen.append(args)
                    if args == ("--version",):
                        return subprocess.CompletedProcess(["git"], 0, f"git version {version}\n", "")
                    if fail_config and args[:1] == ("config",):
                        return subprocess.CompletedProcess(["git"], 128, "", "fatal: bad config")
                    return real_git(root_, *args)

                rel.git = fake_git
                try:
                    return rel.check(p.resolve(), "2.3.0"), seen
                finally:
                    rel.git = real_git

            def assert_refused(res: dict, seen: list, msg: str) -> None:
                self.assertIsNone(res["commit"])
                self.assertEqual(res["version_files"], [])
                self.assertEqual(res["errors"], [msg])
                read_queries = [a for a in seen if a and a[0] in ("rev-parse", "ls-tree", "status")
                                and a[:2] not in (("rev-parse", "--is-inside-work-tree"), ("rev-parse", "--show-toplevel"))]
                self.assertEqual(read_queries, [], seen)  # nothing after the refusal (no tags, no status)

            for key in ("remote.origin.promisor", "remote.origin.partialclonefilter"):
                git_(p, "config", key, "true" if key.endswith("promisor") else "blob:none")
                for version in ("2.39.5", "2.44.0"):
                    res3, seen3 = run_as(version)
                    assert_refused(res3, seen3, refused)
                res4, _ = run_as("2.45.0")
                self.assertIsNotNone(res4["commit"])
                self.assertNotIn(refused, res4["errors"])
                git_(p, "config", "--unset", key)
            res5, seen5 = run_as("2.39.5", fail_config=True)
            assert_refused(res5, seen5, "Cannot tell whether this is a partial clone (git config failed); refusing to read objects")
            res6, _ = run_as("2.39.5")  # not a partial clone: any git version is fine
            self.assertIsNotNone(res6["commit"])

    def test_71_release_check_refusals_stop_all_queries_and_report_checked(self) -> None:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib
        rel = importlib.import_module("release")
        real_git = rel.git
        with tempfile.TemporaryDirectory() as td:
            p = self._release_repo(td)
            sub = p / "sub"
            sub.mkdir()
            (sub / "keep.txt").write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-qm", "sub"], cwd=str(p), check=True)
            subprocess.run(["git", "config", "remote.origin.promisor", "true"], cwd=str(p), check=True)

            def run_as(target: Path, version: str = "2.44.0", fail_config: bool = False) -> tuple[dict, list]:
                seen: list = []

                def fake_git(root_, *args):
                    seen.append(args)
                    if args == ("--version",):
                        return subprocess.CompletedProcess(["git"], 0, f"git version {version}\n", "")
                    if fail_config and args[:1] == ("config",):
                        return subprocess.CompletedProcess(["git"], 128, "", "fatal: bad config")
                    return real_git(root_, *args)

                rel.git = fake_git
                try:
                    return rel.check(target.resolve(), "2.3.0"), seen
                finally:
                    rel.git = real_git

            only_location = [("rev-parse", "--is-inside-work-tree"), ("rev-parse", "--show-toplevel")]
            # H1: a subdirectory of an old-Git partial clone: refused, and nothing but locating the root runs
            res, seen = run_as(sub)
            self.assertEqual(seen, only_location)
            self.assertEqual(res["errors"], ["Run the check on the repository root (git rev-parse --show-toplevel), not a subdirectory"])
            self.assertEqual((res["checked"], res["commit"]), ([], None))
            # M1: early refusals report no checks as done
            for kwargs in ({}, {"fail_config": True}):
                res2, seen2 = run_as(p, **kwargs)
                self.assertFalse(res2["ok"])
                self.assertEqual(res2["checked"], [], kwargs)
                self.assertFalse(any(a[:1] in (("status",), ("ls-tree",), ("cat-file",)) for a in seen2), seen2)
            # H1 (rounds 10-11): a failing tag query is an error, never "no such tag"
            def tag_query_fails(root_, *args):
                if args == ("--version",):
                    return subprocess.CompletedProcess(["git"], 0, "git version 2.45.0\n", "")
                if args[:1] == ("for-each-ref",):
                    return subprocess.CompletedProcess(["git"], 128, "", "fatal")
                return real_git(root_, *args)

            rel.git = tag_query_fails
            try:
                res_t = rel.check(p.resolve(), "2.3.0")
            finally:
                rel.git = real_git
            self.assertFalse(res_t["ok"])
            self.assertEqual(res_t["errors"], ["Cannot list tags (git failed)"])
            self.assertEqual(res_t["checked"], ["version_files", "changelog", "worktree"])
            # Real git from here on: not a partial clone, so the host's git version does not matter
            subprocess.run(["git", "config", "--unset", "remote.origin.promisor"], cwd=str(p), check=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(p), check=True, capture_output=True,
                                  text=True).stdout.strip()
            # A legal tag containing U+2028 is one tag, not "v2.3.0" plus a second line
            with open(p / ".git" / "packed-refs", "a", encoding="utf-8", newline="\n") as fh:
                fh.write(f"{head} refs/tags/v2.3.0\u2028x\n")
            res_u = rel.check(p.resolve(), "2.3.0")
            self.assertIn("tag", res_u["checked"])
            self.assertFalse(any(e.startswith("Tag ") for e in res_u["errors"]), res_u["errors"])
            # A tag whose name is too long for a loose ref file, kept in packed-refs, is still found
            # (a name lookup exits 1 here, exactly as for a missing tag)
            long_v = "2.3.0-" + "a" * 249
            with open(p / ".git" / "packed-refs", "a", encoding="utf-8", newline="\n") as fh:
                fh.write(f"{head} refs/tags/v{long_v}\n")
            res_l = rel.check(p.resolve(), long_v)
            self.assertIn(f"Tag v{long_v} already exists", res_l["errors"])
            self.assertIn("tag", res_l["checked"])
            # A full run still lists all four
            res3, _ = run_as(p, version="2.45.0")
            self.assertEqual(res3["checked"], ["version_files", "changelog", "tag", "worktree"])
            # Outside git: tags and the working tree are reported as not checked
            e = Path(td) / "NoGit"
            e.mkdir()
            rc_n, rn = run_script("release.py", "check", str(e), "2.3.0")
            self.assertEqual(rc_n, 1, rn)
            self.assertEqual(rn["checked"], ["version_files", "changelog"])

    def test_72_spec_guard_boundary_and_review_convergence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Bound"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "bound", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            self.assertEqual(rc_n, 0, rn)
            ref = rn["spec_ref"]
            spec = p / ref / "spec.md"
            text = spec.read_text(encoding="utf-8")
            # The guard-boundary section sits between the acceptance criteria and the constraints
            heads = re.findall(r"^## (\d+)\. (.+)$", text, flags=re.M)
            self.assertEqual([h[1] for h in heads][3:], ["验收标准（可验证，逐条编号，审查时逐条核对）",
                                                         "防护边界", "约束与依赖", "待确认问题"])
            self.assertEqual([h[0] for h in heads], ["1", "2", "3", "4", "5", "6", "7"])
            section = text.split("## 5. 防护边界", 1)[1].split("## 6.", 1)[0]
            for item in ("- **承诺**：[待填写", "- **防**：[待填写", "- **不防**：[待填写", "- **超出边界时**：[待填写"):
                self.assertIn(item, section)
            self.assertIn("不涉及时整节写「不涉及」并说明原因", section)
            # Everything else filled, only the boundary left open: dispatch refuses and names spec.md
            self._fill_spec(p / ref)
            filled = spec.read_text(encoding="utf-8")
            spec.write_text(filled.replace("- **不防**：已填写", "- **不防**：[待填写：已知限制]"), encoding="utf-8")
            self.assertEqual(spec.read_text(encoding="utf-8").count("[待填写"), 1)
            card = self._write_card(p, "T001", "todo", ref, scope="app.py")
            rel = card.relative_to(p).as_posix()
            rc_w, rw = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertEqual(rc_w, 1, rw)
            self.assertIn("Spec not ready", rw["error"])
            self.assertIn("spec.md", rw["error"])
            # Filling it lets the work through
            spec.write_text(filled, encoding="utf-8")
            rc_ok, rok = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertEqual(rc_ok, 0, rok)
        # Review convergence: three rejected rounds stop automatic rework and go to the user
        collab = (SKILL_DIR / "references" / "collaboration.md").read_text(encoding="utf-8")
        rule = next((ln for ln in collab.splitlines() if ln.startswith("- **审查收口**")), "")
        for needle in ("连续 3 轮判「退回修改」", "Lead 停止自动返工", "缩小范围", "把剩余问题登记为已知限制", "继续修",
                       "「不防」", "CHANGELOG", "「既有问题（不阻断）」由 Lead 记入 `HANDOFF.md` 待办", "由用户排期，不在本需求内返工"):
            self.assertIn(needle, rule)
        self.assertIn("Reviewer 退回不计入连续失败 3 次", collab)

    def test_73_detect_stdlib_python(self) -> None:
        import detect
        from contextlib import contextmanager
        from unittest import mock

        discover = "python3 -m unittest discover -s tests"

        def inspect(files: dict[str, str]) -> dict:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                for name, content in files.items():
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                return detect.detect_workspace(root)

        # AC-1, AC-2: root, first and second level sources, including mixed case.
        for name in ("a.py", "scripts/x.py", "src/pkg/X.PY"):
            with self.subTest(source=name):
                info = inspect({name: "import pytest"})
                self.assertIn("Python", info["tech_stack"])
                self.assertIn("A", info["recommended_profiles"])
                self.assertIn("python_sources", info["profile_reasons"]["A"])
                self.assertEqual(info["detected_commands"], [])  # AC-5: ignore source text

        # AC-2, AC-3: deeper sources, hidden directories, environments and dependencies.
        for directory in ("a/b/c", ".venv", "venv", "node_modules", "x/site-packages",
                          "__pycache__", ".git", ".hidden", "x/.hidden"):
            with self.subTest(directory=directory):
                self.assertNotIn("Python", inspect({f"{directory}/x.py": ""})["tech_stack"])

        # AC-3, AC-5: links cannot supply sources, manifests or test signals.
        if probe_symlink():
            with tempfile.TemporaryDirectory() as td:
                root = Path(td) / "repo"
                root.mkdir()
                outside = Path(td) / "test_x.py"
                outside.write_text("pytest", encoding="utf-8")
                (root / "tests").symlink_to(outside.parent, target_is_directory=True)
                for name in ("link.py", "setup.py", "requirements.txt", "pytest.ini", "conftest.py"):
                    (root / name).symlink_to(outside)
                info = detect.detect_workspace(root)
                self.assertNotIn("Python", info["tech_stack"])
                self.assertNotIn("A", info["recommended_profiles"])
                self.assertEqual(info["detected_commands"], [])
                (root / "a.py").touch()
                info = detect.detect_workspace(root)
                self.assertIn("Python", info["tech_stack"])
                self.assertEqual(info["detected_commands"], [])
                (root / "tests").unlink()
                (root / "tests").mkdir()
                (root / "tests/test_x.py").symlink_to(outside)
                self.assertEqual(detect.detect_workspace(root)["detected_commands"], [])

        # AC-4, AC-5: only the filename matters for setup.py. New manifests do not add B/D.
        for name in ("setup.py", "setup.cfg", "Pipfile"):
            with self.subTest(manifest=name):
                info = inspect({name: "import pytest" if name == "setup.py" else "ccxt openai"})
                self.assertIn("Python", info["tech_stack"])
                self.assertEqual(info["recommended_profiles"], ["A"])
                self.assertEqual(info["profile_reasons"]["A"], [f"files:['{name}']"])
                self.assertEqual(info["detected_commands"], [])

        # AC-5: pytest signals take priority over unittest. Only direct test files qualify.
        for files, expected in (
            ({"pytest.ini": ""}, ["pytest"]),
            ({"conftest.py": ""}, ["pytest"]),
            ({"requirements.txt": "pytest>=7"}, ["pytest"]),
            ({"requirements.txt": "# long line\n" * 800 + "pytest\n"}, ["pytest"]),
            ({"pyproject.toml": "[tool.pytest.ini_options]"}, ["pytest"]),
            ({"setup.cfg": "[tool:pytest]"}, ["pytest"]),
            ({"Pipfile": 'pytest = "*"'}, ["pytest"]),
            ({"tox.ini": "[pytest]\n", "tests/test_x.py": ""}, ["pytest"]),
            ({"tests/test_x.py": ""}, [discover]),
            ({"requirements.txt": "", "tests/Test_X.PY": ""}, [discover]),
            ({"Tests/test_x.py": ""}, []),  # the command names `-s tests`; other casings would not run
            ({"tests/sub/test_x.py": ""}, []),
            ({"a.py": "", "tests": "", "tox.ini": "[testenv]\ncommands = pytest"}, []),
            ({"requirements.txt": "requests"}, []),
            ({"pyproject.toml": "nopytest pytesthelper"}, []),
        ):
            with self.subTest(files=files):
                self.assertEqual(inspect(files)["detected_commands"], expected)

        # AC-5, AC-7: cap each file at 256 KiB of bytes, even for a single long UTF-8 line.
        byte_limit = 256 * 1024
        padding = "字" * (byte_limit // 3) + " "
        for name in ("requirements.txt", "pyproject.toml", "setup.cfg", "Pipfile", "tox.ini"):
            with self.subTest(oversized=name):
                clue = "\n[pytest]" if name == "tox.ini" else "pytest"
                self.assertEqual(inspect({name: padding + clue})["detected_commands"], [])
        at_limit = " " * (byte_limit - len("pytest")) + "pytest"
        self.assertEqual(inspect({"requirements.txt": at_limit})["detected_commands"], ["pytest"])

        # AC-5: B/D use only the first 8192 characters, even when pytest occurs later.
        for name in ("requirements.txt", "pyproject.toml"):
            with self.subTest(dependencies=name):
                info = inspect({name: "字" * 8186 + " ccxt openai pytest"})
                self.assertEqual(info["recommended_profiles"], ["A", "B"])
                self.assertEqual(info["detected_commands"], ["pytest"])

        # AC-6: exercise the CLI on RepoKeel itself. Run discovery separately to avoid recursion.
        rc, info = run_script("detect.py", str(SKILL_DIR))
        self.assertEqual(rc, 0, info)
        self.assertEqual(info["tech_stack"], ["Python"])
        self.assertIn("A", info["recommended_profiles"])
        self.assertEqual(info["detected_commands"], [discover])

        # AC-2, AC-5, AC-7: count every entry yielded across all directories and scans.
        scandir = os.scandir
        visited = []

        @contextmanager
        def counted_scandir(directory):
            def record(entry):
                visited.append(entry.name)
                return entry

            with scandir(directory) as entries:
                yield map(record, entries)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tests").mkdir()
            (root / "tests/test_x.py").touch()
            with mock.patch.object(detect, "PY_SCAN_LIMIT", 2):
                self.assertEqual(detect.detect_tech_stack(root)[:2], (["Python"], [discover]))
            with mock.patch.object(detect.os, "scandir", side_effect=PermissionError):
                self.assertEqual(detect.detect_tech_stack(root)[:2], ([], []))

            # Only root entries fit. A source or manifest must not unlock another tests scan.
            (root / "scripts").mkdir()
            (root / "scripts/x.py").touch()
            for extra, expected in ((None, []), ("a.py", ["Python"]), ("setup.cfg", ["Python"])):
                if extra:
                    (root / extra).touch()
                limit = 2 if extra is None else 3
                visited.clear()
                with (
                    self.subTest(extra=extra),
                    mock.patch.object(detect, "PY_SCAN_LIMIT", limit),
                    mock.patch.object(detect.os, "scandir", counted_scandir),
                ):
                    self.assertEqual(detect.detect_tech_stack(root)[:2], (expected, []))
                    self.assertEqual(len(visited), limit, visited)
                if extra:
                    (root / extra).unlink()

    def test_74_task_new(self) -> None:
        import socket
        from concurrent.futures import ThreadPoolExecutor
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            tasks = root / "tasks"

            def new(*args: str) -> tuple[int, dict]:
                return run_script("task.py", "new", str(root), *args)

            def snapshot() -> dict[str, bytes]:
                return {p.name: p.read_bytes() for p in tasks.iterdir()}

            # AC-1: preview creates nothing, then a non-Git project starts at T001.
            args = ("First Task", "--scope", "lib/")
            rc, preview = new(*args, "--dry-run")
            self.assertEqual(rc, 0, preview)
            self.assertEqual(preview, {"ok": True, "task_id": "T001", "card": "tasks/T001-first-task.md",
                                       "dry_run": True})
            self.assertFalse(tasks.exists())
            rc, first = new(*args)
            self.assertEqual(rc, 0, first)
            self.assertEqual(first, {**preview, "dry_run": False})
            text = (root / first["card"]).read_text(encoding="utf-8")
            self.assertIn("workspace: outputs/T001/", text)
            self.assertIn("｜lead｜", text)

            # AC-1: explicit ID, draft spec, multiple scopes/dependencies and template fields.
            init_git(root)
            rc, result = run_script("bootstrap.py", str(root), "--tier", "standard")
            self.assertEqual(rc, 0, result)
            self._write_card(root, "T004", "done", "", "src/")
            rc, spec = run_script("spec.py", "new", str(root), "Login")
            self.assertEqual(rc, 0, spec)
            ref = spec["spec_ref"]
            title = r'登录 "API": C:\demo'
            rc, card = new(title, "--id", "T999", "--slug", "Login", "--agent", "claude",
                           "--scope", "src/auth/", "--scope", "tests/login.py", "--spec", ref,
                           "--depends", "T001", "--depends", "T004", "--reviewer", "gemini")
            self.assertEqual(rc, 0, card)
            self.assertEqual(card["card"], "tasks/T999-login.md")
            path = root / card["card"]
            text = path.read_text(encoding="utf-8")
            self.assertIn("title: " + json.dumps(title, ensure_ascii=False), text)
            self.assertIn("status: todo\nwrite_scope:\n  - src/auth/\n  - tests/login.py\n", text)
            with self.subTest("workspace names the worker branch placeholder, not the creator"):
                self.assertIn("workspace: agent/<agent>/T999", text)
            with self.subTest("AC-1: repeated --depends keeps both groups in order"):
                self.assertIn("depends_on: [T001, T004]", text)
            self.assertIn(f"spec: {ref}\n", text)
            self.assertIn("reviewer: gemini\n", text)
            self.assertIn("## 背景与目标\n" + title, text)
            self.assertIn("｜claude｜", text)
            self.assertNotIn("{{", text)

            # AC-1: claim, validate and dispatch must agree on the generated card.
            self._fill_spec(root / ref)
            rc, result = run_script("claim.py", "claim", str(root), card["card"], "--agent", "codex", "--no-commit")
            self.assertEqual(rc, 0, result)
            self.assertIn("status: claimed", path.read_text(encoding="utf-8"))
            rc, result = run_script("validate.py", str(root), "--strict")
            self.assertEqual(rc, 0, result)
            rc, result = run_script("dispatch.py", "work", str(root), card["card"], "--to", "codex", "--dry-run")
            self.assertEqual(rc, 0, result)
            self.assertEqual(result["task_id"], "T999")
            self.assertIn("src/auth, tests/login.py", result["prompt"])
            self.assertIn(f"{ref}/design.md", result["prompt"])

            # AC-2: failures explain the problem, leave no files and preserve existing cards byte for byte.
            before = snapshot()
            for options, reason in (
                ([], "scope"),
                (["--scope", "src"], "overlap"),
                (["--scope", "src/auth/user.py"], "overlap"),
                (["--scope", "lib/file"], "overlap"),
                (["--scope", "a/../b"], "scope"),
                (["--scope", "/root"], "scope"),
                (["--scope", r"C:\project"], "scope"),
                (["--scope", "D:relative"], "scope"),
                (["--scope", "./C:/project"], "scope"),
                (["--scope", r"dir\..\file"], "scope"),
                (["--scope", "a\nstatus: done"], "scope"),
                (["--scope", "a", "--spec", "missing"], "spec"),
                (["--scope", "a", "--spec", "docs"], "spec.md"),
                (["--scope", "a", "--depends", "T001", "T008"], "T008"),
                (["--scope", "a", "--depends", "T008", "--depends", "T001", "--dry-run"], "T008"),
                (["--scope", "a", "--id", "T999"], "T999"),
                (["--scope", "a", "--id", "T999", "--slug", "login"], "T999"),
                (["--scope", "a", "--id", "../T007"], "ID"),
                (["--scope", "a", "--id", "T007\n"], "ID"),
            ):
                with self.subTest(options=options):
                    rc, error = new("Other", *options)
                    self.assertEqual(rc, 1, error)
                    self.assertFalse(error["ok"])
                    self.assertIn(reason.lower(), error["error"].lower())
                    self.assertEqual(snapshot(), before)

            # AC-2: a failed post-write check must remove only the new card.
            import task

            args = argparse.Namespace(repo=str(root), title="Rollback", slug="", scope=["rollback"],
                                      agent="lead", reviewer=None, id=None, depends=[], spec=None, dry_run=False)
            with mock.patch.object(task, "split_card", return_value=None) as check:
                with self.assertRaises(ValueError):
                    task.cmd_new(args)
                check.assert_called_once()
            self.assertEqual(snapshot(), before)

            # AC-2: a waiting process reports the holder without removing even an old lock.
            lock = tasks / ".task-new.lock"
            with self.subTest("AC-2: lock diagnostics"), task.creation_lock(tasks):
                owner = (lock / "owner.txt").read_text(encoding="utf-8").strip()
                self.assertIn(f"pid={os.getpid()}", owner)
                self.assertIn(f"host={socket.gethostname()}", owner)
                self.assertRegex(owner, r"time=\d{4}-\d{2}-\d{2}T")
                os.utime(lock, (1, 1))
                with mock.patch.object(task.time, "monotonic", side_effect=[0, 6]):
                    with self.assertRaises(TimeoutError) as caught:
                        with task.creation_lock(tasks):
                            self.fail("stole an existing lock")
                for detail in (str(lock), owner, "确认没有建卡进程在运行后手动删除该目录"):
                    self.assertIn(detail, str(caught.exception))
                self.assertEqual((lock / "owner.txt").read_text(encoding="utf-8").strip(), owner)
            self.assertFalse(lock.exists())

            # AC-2: concurrent processes with distinct slugs still compete for the same ID.
            # AC-1: allocation uses the highest ID, including the transition past T999.
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(lambda i: new(f"Task {i}", "--scope", f"pkg/{i}"), range(6)))
            self.assertTrue(all(rc == 0 for rc, _ in results), results)
            self.assertEqual(sorted(data["task_id"] for _, data in results), [f"T{n}" for n in range(1000, 1006)])
            for _, data in results:
                self.assertIn(f"id: {data['task_id']}\n", (root / data["card"]).read_text(encoding="utf-8"))
            self.assertEqual(len(list(tasks.iterdir())), len(before) + 6)

            # AC-2: concurrent requests for one explicit ID or one scope have just one winner.
            with ThreadPoolExecutor(max_workers=3) as pool:
                same_id = list(pool.map(lambda i: new(f"Id {i}", "--id", "T2000", "--scope", f"id/{i}"), range(3)))
                same_scope = list(pool.map(lambda i: new(f"Same {i}", "--scope", "shared"), range(3)))
            for results in (same_id, same_scope):
                self.assertEqual(sorted(rc for rc, _ in results), [0, 1, 1], results)
            self.assertEqual(len(list(tasks.iterdir())), len(before) + 8)

            # AC-1/AC-2: slug generation cannot escape tasks/, even through a linked directory.
            rc, preview = new("../...", "--slug", "../../Safe", "--scope", "other", "--dry-run")
            self.assertEqual(rc, 0, preview)
            self.assertEqual(preview["card"], "tasks/T2002-safe.md")
            if probe_symlink():
                linked = Path(td) / "linked"
                linked.mkdir()
                (linked / "tasks").symlink_to(tasks, target_is_directory=True)
                rc, error = run_script("task.py", "new", str(linked), "Escape", "--scope", "escape")
                self.assertEqual(rc, 1, error)
                self.assertIn("symlink", error["error"])
                self.assertEqual(len(list(tasks.iterdir())), len(before) + 8)

            # AC-2: failure reading one existing card must also abort the operation.
            before = snapshot()
            with mock.patch.object(task, "parse_write_scopes", side_effect=OSError("read denied")):
                with self.assertRaisesRegex(OSError, "read denied"):
                    task.cmd_new(args)
            self.assertEqual(snapshot(), before)

            # AC-2: an undecodable card cannot be safely checked for conflicts.
            broken = tasks / "T3000-broken.md"
            invalid = b"---\nid: T3000\nwrite_scope: [\xff]\n---\n"
            broken.write_bytes(invalid)
            rc, error = new("Other", "--scope", "free")
            self.assertEqual(rc, 1, error)
            self.assertIn(broken.name, error["error"])
            self.assertEqual(snapshot(), {**before, broken.name: invalid})
            broken.unlink()

            # AC-2: neither auto-allocation, explicit IDs nor overlap checks may use an incomplete scan.
            for tid, scope in ((None, "free"), ("T999", "free"), (None, "lib/file")):
                with self.subTest(scan=(tid, scope)):
                    args.id, args.scope = tid, [scope]
                    with mock.patch.object(os, "scandir", side_effect=PermissionError("scan denied")):
                        with self.assertRaisesRegex(OSError, "scan denied"):
                            task.cmd_new(args)
                    self.assertEqual(snapshot(), before)

            # AC-2: simulate both filesystem modes independently of the machine running the suite.
            args.id = None
            for git_case, fs_case in (("true", False), ("false", True), ("false", False)):
                subprocess.run(["git", "config", "core.ignorecase", git_case], cwd=root, check=True)
                for scope in ("Tests/LOGIN.py", "LIB/file", "SRC/"):
                    with self.subTest(git=git_case, filesystem=fs_case, scope=scope):
                        args.scope = [scope]
                        with mock.patch.object(Path, "samefile", return_value=fs_case):
                            if git_case == "true" or fs_case:
                                with self.assertRaisesRegex(ValueError, "overlap"):
                                    task.cmd_new(args)
                                self.assertEqual(snapshot(), before)
                            else:
                                card = task.cmd_new(args)
                                self.assertIn(f"  - {scope}\n", (root / card["card"]).read_text(encoding="utf-8"))

    def test_75b_main_worktree_root_keeps_path_verbatim(self) -> None:
        # T003 review M1: a main checkout whose name ends in a space must not resolve to its neighbour
        sys.path.insert(0, str(SCRIPTS_DIR))
        import _common
        from unittest import mock
        fake = subprocess.CompletedProcess([], 0, stdout="worktree /tmp/repo \nHEAD 0\n\nworktree /tmp/repo/.worktrees/T1\n", stderr="")
        with mock.patch.object(_common.subprocess, "run", return_value=fake):
            self.assertEqual(_common.main_worktree_root(Path(".")), Path("/tmp/repo ").resolve())

    def test_75_validate_worktree_governance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve() / "public repo"
            root.mkdir()
            init_git(root)
            (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            subprocess.run(["git", "add", "LICENSE"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
            rc, setup = run_script("bootstrap.py", str(root), "--oss-mode", "exclude")
            self.assertEqual(rc, 0, setup)
            wt = root / ".worktrees" / "T003"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/codex/T003", str(wt)], cwd=root, check=True)

            # AC-4: the main checkout and an ordinary non-Git directory keep their original output.
            rc, main = run_script("validate.py", str(root), "--strict")
            self.assertEqual(rc, 0, main)
            self.assertEqual(main["checks"]["oss_mode"], "exclude")
            rc, plain = run_script("validate.py", td, "--strict")
            self.assertEqual(rc, 1, plain)
            self.assertFalse(plain["checks"]["is_git"])
            self.assertIn("Missing AGENTS.md", plain["errors"])
            for result in (main, plain):
                self.assertNotIn("governance_root", result)
                self.assertNotIn("note", result)

            # AC-3: all checks use the main checkout, while target_dir still identifies the worktree.
            self.assertFalse((wt / "AGENTS.md").exists())
            rc, result = run_script("validate.py", str(wt), "--strict")
            self.assertEqual(rc, 0, result)
            self.assertEqual(result, {
                **main, "target_dir": str(wt), "governance_root": str(root),
                "note": "治理文件只在主工作区，已对主工作区校验",
            })
            self.assertFalse((wt / "AGENTS.md").exists())

            # AC-3: a real governance failure in the main checkout must still fail strict validation.
            (root / "tmp").rmdir()
            rc, result = run_script("validate.py", str(wt), "--strict")
            self.assertEqual(rc, 1, result)
            self.assertEqual(result["governance_root"], str(root))
            self.assertEqual(result["errors"], ["Missing required path: tmp"])

            # AC-3: use local checks if the worktree has its own entry or neither checkout has one.
            (wt / "AGENTS.md").write_text("# Local\n", encoding="utf-8")
            rc, result = run_script("validate.py", str(wt), "--strict")
            self.assertEqual(rc, 1, result)
            self.assertEqual(result["checks"]["agents_lines"], 1)
            self.assertNotIn("governance_root", result)
            self.assertNotIn("note", result)
            (wt / "AGENTS.md").unlink()
            (root / "AGENTS.md").unlink()
            rc, result = run_script("validate.py", str(wt), "--strict")
            self.assertEqual(rc, 1, result)
            self.assertIn("Missing AGENTS.md", result["errors"])
            self.assertNotIn("governance_root", result)
            self.assertNotIn("note", result)

    def test_76_dispatch_worker_progress(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            init_git(repo)
            (repo / ".gitignore").write_text("/tasks/T001-*.md\n/.worktrees/\n", encoding="utf-8")
            tracked = self._write_card(repo, "T002", "todo", "")
            (repo / "source.py").write_text("original\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore", "tasks/T002-login.md", "source.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
            card = self._write_card(repo, "T001", "todo", "", scope="app.py")
            rel = card.relative_to(repo).as_posix()

            def block(content: str) -> str:
                return f"【任务卡进度】\n{content}\n【/任务卡进度】"

            def work(report: str, action: str = "", *, target: Path = card,
                     isolated: bool = False, exit_code: int = 0, expected: int = 0,
                     env: dict[str, str] | None = None) -> dict:
                cmd = f"from pathlib import Path\n{action}\nprint({report!r})\nraise SystemExit({exit_code})"
                rc, result = run_script(
                    "dispatch.py", "work", str(repo), target.relative_to(repo).as_posix(), "--to", "codex",
                    *(["--worktree"] if isolated else []), env_extra={"REPOKEEL_TEST_DISPATCH_CMD": cmd, **(env or {})},
                )
                self.assertEqual(rc, expected, result)
                self.assertIn("card_update", result)
                return result

            # AC-5: auto-claim, last complete block, safe lines, real claimed -> in-progress -> review.
            tail = "## 留言区\n保留留言\n\n## 复查结论\n"
            initial = card.read_text(encoding="utf-8") + "\n## 进度记录（owner 追加）\n- 旧进度\n\n" + tail
            card.write_text(initial, encoding="utf-8")
            report = block("不要写入\n状态：blocked") + "\n" + block(
                "## 复查结论\n---\n===\n<h2>x</h2>\n> 引用\n1. 列表\n```代码\n"
                "   ## 标题\n* 星号\n+ 加号\n| 表格\n~~~\n___\n12) 列表\nA & B\n"
                "控\x00制\x1b符\u2028## 伪造\n" + "长" * 301 + "\n状态：blocked\n状态：review")
            result = work(report, "Path('app.py').write_text('ok')", isolated=True)
            self.assertEqual(result["card_update"], {
                "appended": True, "status_from": "claimed", "status_to": "review", "error": "",
            })
            self.assertFalse((repo / ".worktrees/T001" / rel).exists())
            text = card.read_text(encoding="utf-8")
            self.assertIn("\nowner: codex\nstatus: review\n", text)
            self.assertTrue(text.endswith(tail))
            self.assertNotIn("不要写入", text)
            self.assertRegex(text, r"- 旧进度\n+[-] \d{4}-\d\d-\d\d｜codex｜dispatch 代记：返回码 0；改动文件 \[.*app.py.*\]；越界 \[\]")
            # AC-5 / H1: verify the literal Markdown that will render inside each list item.
            with self.subTest(case="escape Markdown"):
                self.assertIn(
                    "\n  - \\## 复查结论\n  - \\---\n  - \\===\n  - &lt;h2&gt;x&lt;/h2&gt;\n"
                    "  - &gt; 引用\n  - 1\\. 列表\n  - \\```代码\n  - \\## 标题\n  - \\* 星号\n"
                    "  - \\+ 加号\n  - \\| 表格\n  - \\~~~\n  - \\___\n  - 12\\) 列表\n  - A &amp; B\n"
                    "  - 控制符## 伪造\n  - " + "长" * 300 + "\n  - 状态：blocked\n  - 状态：review\n", text)

            claimed = initial.replace("owner:\nstatus: todo", "owner: codex#1\nstatus: claimed")
            # AC-5 / H4: ignore fake section starts and ends, including shorter or mismatched fences.
            for case, example, snippet in [
                ("backticks", "  ````md\n```\n## 进度记录\n## 假章节\n````\n", "````\n~~~\n## 假留言区\n````\n"),
                ("tildes", "  ~~~~md\n~~~\n## 进度记录\n## 假章节\n~~~~\n", "~~~~\n```\n## 假留言区\n~~~~\n"),
                ("list with heading", "- ```md\n  ## 进度记录\n  ## 假章节\n  ```\n", ""),
                ("list with code only", "* ~~~py\n  pass\n  ~~~\n", ""),
                ("quote", "> ```md\n> ## 进度记录\n> ```\n", "> > ~~~\n## 假留言区\n> > ~~~~\n"),
                ("continuation", "10. 示例\n    ```md\n## 进度记录\n## 假章节\n    ```\n",
                 "10) 示例\n    ~~~\n## 假留言区\n    ~~~\n"),
                ("ordered list", "1. ```\n   ## 进度记录\n   ```\n", "2) ~~~\n   ## 假留言区\n   ~~~\n"),
            ]:
                with self.subTest(case=case):
                    before = claimed.replace("## 进度记录", example + "## 进度记录").removesuffix(tail) + snippet
                    prefix = before.replace("\n", "\r\n").encode()
                    suffix = tail.replace("\n", "\r\n").encode()
                    card.write_bytes(prefix + suffix)
                    work(block("真实进度"))
                    raw = card.read_bytes()
                    self.assertEqual(raw[:len(prefix)], prefix)
                    self.assertEqual(raw[-len(suffix):], suffix)
                    self.assertRegex(raw[len(prefix):-len(suffix)].decode(),
                                     r"^- [^\r\n]+｜dispatch 代记：[^\r\n]+\r\n  - 真实进度\r\n\Z")

            # AC-5 / H3: another claim.py holder must keep its lock and its card intact.
            with self.subTest(case="claim lock held"):
                card.write_text(claimed, encoding="utf-8")
                lock = repo / ".git" / ".agent-claim.lock"
                lock.mkdir()
                try:
                    update = work(block("不可覆盖"))["card_update"]
                    self.assertFalse(update["appended"])
                    self.assertIn("Could not acquire claim lock", update["error"])
                    self.assertEqual(card.read_text(encoding="utf-8"), claimed)
                finally:
                    lock.rmdir()

            # AC-6 / H2, M3: check both rename paths and keep dot-prefixed and invisible characters distinct.
            for outside, action in [
                ("source.py", "import subprocess; subprocess.run(['git', 'mv', 'source.py', 'app.py'], check=True)"),
                (".app.py", "Path('.app.py').touch()"),
                ("a\u200dpp.py", "Path('a\\u200dpp.py').touch()"),
            ]:
                with self.subTest(outside=outside):
                    card.write_text(claimed, encoding="utf-8")
                    try:
                        result = work(block("状态：review"), action, expected=1)
                        self.assertEqual(result["scope_violations"], [outside])
                        self.assertEqual(result["card_update"]["status_to"], "claimed")
                        text = card.read_text(encoding="utf-8")
                        self.assertIn("\nstatus: claimed\n", text)
                        self.assertIn(f"；越界 {json.dumps([outside])}", text)
                        if outside == "a\u200dpp.py":
                            self.assertIn(r'改动文件 ["a\u200dpp.py"]；越界 ["a\u200dpp.py"]', text)
                        if outside == "source.py":
                            self.assertIn('改动文件 ["app.py", "source.py"]', text)
                    finally:
                        if outside == "source.py":
                            subprocess.run(["git", "mv", "app.py", "source.py"], cwd=repo, check=True)
                        else:
                            (repo / outside).unlink(missing_ok=True)

            # AC-6 / M1: git status fails on a malformed alternate index in a real repository.
            with self.subTest(case="unavailable git status"):
                card.write_text(claimed, encoding="utf-8")
                bad_index = repo / ".git" / "bad-index"
                bad_index.write_bytes(b"invalid")
                update = work(block("状态：review"), env={"GIT_INDEX_FILE": str(bad_index)})["card_update"]
                self.assertIn("无法确认写入边界", update["error"])
                self.assertTrue(update["appended"])
                self.assertEqual(update["status_to"], "claimed")
                self.assertIn("\nstatus: claimed\n", card.read_text(encoding="utf-8"))

            # AC-5 / M1: plain directories still support local coordination without Git.
            with tempfile.TemporaryDirectory() as plain:
                local = self._write_card(Path(plain), "T001", "todo", "")
                rc, result = run_script("dispatch.py", "work", plain, rel, "--to", "codex",
                                        env_extra={"REPOKEEL_TEST_DISPATCH_CMD": f"print({block('状态：review')!r})"})
                self.assertEqual(rc, 0, result)
                self.assertEqual(result["card_update"]["error"], "")
                self.assertIn("\nstatus: review\n", local.read_text(encoding="utf-8"))

            # AC-5: a tracked card without a progress heading gets an append at EOF and can be blocked.
            result = work(block("受阻\n状态：blocked"), target=tracked)
            self.assertEqual(result["card_update"]["status_to"], "blocked")
            text = tracked.read_text(encoding="utf-8")
            self.assertIn("\nstatus: blocked\n", text)
            self.assertTrue(text.endswith("  - 受阻\n  - 状态：blocked\n"))

            # AC-5: cap at 40 lines, reject a superseding illegal status, no declaration, or nonzero exit.
            for report, code in [
                (block("\n".join(f"line{i}" for i in range(45))), 0),
                (block("状态：review\n状态：done"), 0),
                (block("状态：in-progress"), 0),
                (block("状态：blocked"), 3),
                ("无进度块", 0),
                ("【任务卡进度】\n状态：review", 0),
            ]:
                with self.subTest(report=report):
                    card.write_text(claimed, encoding="utf-8")
                    result = work(report, exit_code=code, expected=int(code != 0))
                    text = card.read_text(encoding="utf-8")
                    self.assertIn("\nstatus: claimed\n", text)
                    self.assertIn(f"dispatch 代记：返回码 {code}；", text)
                    if "line0" in report:
                        self.assertEqual(text.count("  - line"), 40)
                        self.assertIn("  - line39\n", text)
                    elif "【/任务卡进度】" not in report:
                        self.assertEqual(re.sub(r"^- .*dispatch 代记：.*\n", "", text, flags=re.M), claimed)
                    else:
                        self.assertIn("  - 状态：", text)

            with self.subTest("failed run keeps the end of stderr, where the error is"):
                card.write_text(claimed, encoding="utf-8")
                noisy = "import sys; sys.stderr.write('banner\\n' * 400 + 'REAL-ERROR-AT-END\\n')"
                result = work("无进度块", noisy, exit_code=1, expected=1)
                self.assertTrue(result["stderr"].startswith("banner"), result["stderr"][:50])
                self.assertTrue(result["stderr"].endswith("REAL-ERROR-AT-END"), result["stderr"][-50:])
                self.assertLessEqual(len(result["stderr"]), 1100)

            # AC-6: a violation is recorded even with a successful worker and a valid request.
            card.write_text(claimed, encoding="utf-8")
            result = work(block("状态：review"), "Path('outside.txt').touch()", isolated=True, expected=1)
            self.assertEqual(result["scope_violations"], ["outside.txt"])
            text = card.read_text(encoding="utf-8")
            self.assertIn("\nstatus: claimed\n", text)
            self.assertRegex(text, r"；越界 \[.*outside\.txt.*\]")

            # AC-5 / M2: claim.py checks the original worker identity even if ownership changed.
            card.write_text(claimed, encoding="utf-8")
            changed = claimed.replace("codex#1", "other")
            result = work(block("状态：review"), f"Path({rel!r}).write_text({changed!r}, encoding='utf-8')")
            self.assertTrue(result["card_update"]["appended"])
            self.assertEqual(result["card_update"]["error"], "Worker codex#1 cannot change status of task owned by other.")
            self.assertEqual(result["card_update"]["status_from"], "claimed")
            self.assertEqual(result["card_update"]["status_to"], "claimed")
            self.assertIn("\nstatus: claimed\n", card.read_text(encoding="utf-8"))

            # AC-5: a removed card must never be recreated.
            card.write_text(claimed, encoding="utf-8")
            result = work(block("状态：review"), f"Path({rel!r}).unlink()")
            self.assertFalse(result["card_update"]["appended"])
            self.assertIn(card.name, result["card_update"]["error"])
            self.assertFalse(card.exists())

    def test_77_agent_find(self) -> None:
        from unittest import mock
        import agent

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            path_dir = root / "path-bin"
            common_dir = root / "common-bin"
            many_dir = root / "many-bin"
            unreadable_dir = root / "no-read-bin"
            missing_dir = root / "does-not-exist"
            marker = root / "executed.marker"

            for d in (path_dir, common_dir, many_dir, unreadable_dir):
                d.mkdir()

            def make_exec(path: Path, body: str | None = None) -> Path:
                code = body or f"#!{PYTHON}\nfrom pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n"
                return make_fake_exe(path, code)

            # Same name in both PATH and common dir: PATH must win; binary must NEVER be executed.
            p_agy = make_exec(path_dir / "agy")
            make_exec(common_dir / "agy")
            c_only = make_exec(common_dir / "only-common")
            (common_dir / "not-exec.txt").write_text("plain\n", encoding="utf-8")

            # Truncation boundary: 505 executables -> max 500 scanned + truncated entry.
            for i in range(505):
                make_stat_exe(many_dir / f"tool_{i:03d}")

            # Unreadable directory via chmod (plus mock fallback in case tests run as root).
            unreadable_dir.chmod(0o000)  # no effect on Windows; the scandir mock below covers that path
            try:
                with mock.patch.dict(os.environ, {"PATH": str(path_dir), "REPOKEEL_CONFIG_DIR": str(cfg)}):
                    res = agent.find_commands(
                        ["agy", "only-common", "nonexistent-cli", "agy"],
                        list_dirs=True,
                        search_dirs=[common_dir, many_dir, missing_dir, unreadable_dir],
                    )
                self.assertTrue(res["ok"])
                self.assertEqual(res["action"], "find")
                self.assertEqual(res["found"]["agy"], str(p_agy))
                self.assertEqual(res["found"]["only-common"], str(c_only))
                self.assertEqual(res["missing"], ["nonexistent-cli"])
                self.assertIn(c_only.name, res["dirs"][str(common_dir)])
                self.assertNotIn("not-exec.txt", res["dirs"][str(common_dir)])
                self.assertEqual(len(res["dirs"][str(many_dir)]), 500)
                self.assertEqual(res["truncated"], [{"dir": str(many_dir), "limit": 500}])
                skipped_map = {s["dir"]: s["reason"] for s in res["skipped"]}
                self.assertEqual(skipped_map.get(str(missing_dir)), "not_found")
                if os.name != "nt" and os.geteuid() != 0:
                    self.assertEqual(skipped_map.get(str(unreadable_dir)), "unreadable")
                # Explicitly test PermissionError path even under root.
                with mock.patch.object(os, "scandir", side_effect=PermissionError("denied")):
                    res_perm = agent.find_commands([], list_dirs=True, search_dirs=[common_dir])
                    self.assertEqual(res_perm["skipped"], [{"dir": str(common_dir), "reason": "unreadable"}])

                # Windows rule: reject .cmd/.bat wrappers, accept .exe.
                win_dir = root / "win-bin"
                win_dir.mkdir()
                (win_dir / "bad.cmd").write_text("@echo off\n", encoding="utf-8")
                (win_dir / "bad2.bat").write_text("@echo off\n", encoding="utf-8")
                good_exe = win_dir / "good.exe"
                good_exe.write_bytes(b"MZ")
                with mock.patch.dict(os.environ, {"PATH": str(win_dir), "PATHEXT": ".COM;.EXE;.BAT;.CMD"}):
                    wres = agent.find_commands(
                        ["bad", "bad.cmd", "bad2", "good"],
                        list_dirs=True,
                        search_dirs=[win_dir],
                        is_windows=True,
                    )
                self.assertEqual(wres["found"], {"good": str(good_exe)})
                self.assertEqual(wres["missing"], ["bad", "bad.cmd", "bad2"])
                self.assertEqual(wres["dirs"][str(win_dir)], ["good.exe"])

                # CLI invocation writes nothing and executes nothing.
                rc, cli_res = run_script(
                    "agent.py", "find", "--name", "agy", "--name", "no-such-cmd", "--list-dirs",
                    env_extra={"PATH": str(path_dir), "REPOKEEL_CONFIG_DIR": str(cfg)},
                )
                self.assertEqual(rc, 0, cli_res)
                self.assertEqual(cli_res["found"]["agy"], str(p_agy))
                self.assertEqual(cli_res["missing"], ["no-such-cmd"])
                self.assertFalse(marker.exists(), "find must never execute discovered binaries")
                self.assertFalse(cfg.exists(), "find must not create or write config files")
            finally:
                unreadable_dir.chmod(0o755)

    def test_79_agent_template_and_save(self) -> None:
        import agent

        # 1. Validation errors.
        for bad_tpl, desc in [
            ({"id": "a1"}, "missing readonly_args"),
            ({"id": "a2", "readonly_args": None}, "None readonly_args"),
            ({"id": "a3", "readonly_args": ["--opt={model_args}"]}, "embedded model_args"),
            ({"id": "a4", "readonly_args": ["--ro"], "write_args": ["x{model_args}"]}, "embedded model_args in write"),
            ({"id": "a5", "readonly_args": ["--model", "{model}"]}, "model outside model_args"),
            ({"id": "a6", "readonly_args": ["{model_args}"], "model_args": ["--flag"]}, "model_args missing {model}"),
            ({"id": "a7", "readonly_args": ["{model_args}"], "model_args": ["{prompt}"]}, "prompt in model_args"),
            ({"id": "../evil", "readonly_args": ["--ro"]}, "invalid agent id"),
        ]:
            with self.subTest(bad=desc):
                with self.assertRaises(ValueError):
                    agent.validate_template(bad_tpl)

        # 2. Expansion: embedded {prompt}, standalone {prompt}, stdin fallback, {model_args}, shell metachars, shlex.split.
        tricky_prompt = "hello; rm -rf / && $(whoami) `id` 'q' \"dq\"\n{model_args} {prompt}"
        agy_tpl = {
            "id": "agy",
            "readonly_args": '--mode plan {model_args} "-p={prompt}"',
            "write_args": ["--mode", "accept-edits", "{model_args}", "-p={prompt}"],
            "model_args": "--model {model}",
        }
        argv_ro, stdin_ro = agent.expand_template(agy_tpl, "/bin/agy", tricky_prompt, readonly=True)
        self.assertEqual(argv_ro, ["/bin/agy", "--mode", "plan", f"-p={tricky_prompt}"])
        self.assertIsNone(stdin_ro)
        self.assertFalse(agent.template_uses_stdin(agy_tpl, readonly=True))

        argv_ro_m, stdin_ro_m = agent.expand_template(agy_tpl, "/bin/agy", tricky_prompt, readonly=True, model="g4")
        self.assertEqual(argv_ro_m, ["/bin/agy", "--mode", "plan", "--model", "g4", f"-p={tricky_prompt}"])
        self.assertIsNone(stdin_ro_m)

        argv_wo_m, stdin_wo_m = agent.expand_template(agy_tpl, "/bin/agy", tricky_prompt, readonly=False, model="g4")
        self.assertEqual(argv_wo_m, ["/bin/agy", "--mode", "accept-edits", "--model", "g4", f"-p={tricky_prompt}"])
        self.assertIsNone(stdin_wo_m)

        # Standalone {prompt}
        standalone_tpl = {"id": "std", "readonly_args": ["run", "--prompt", "{prompt}"]}
        argv_s, stdin_s = agent.expand_template(standalone_tpl, "/bin/std", tricky_prompt, readonly=True)
        self.assertEqual(argv_s, ["/bin/std", "run", "--prompt", tricky_prompt])
        self.assertIsNone(stdin_s)

        # Stdin mode (no {prompt})
        stdin_tpl = {"id": "incli", "readonly_args": ["--mode", "ro", "{model_args}"], "model_args": ["-m", "{model}"]}
        argv_in, stdin_in = agent.expand_template(stdin_tpl, "/bin/incli", tricky_prompt, readonly=True)
        self.assertEqual(argv_in, ["/bin/incli", "--mode", "ro"])
        self.assertEqual(stdin_in, tricky_prompt)
        self.assertTrue(agent.template_uses_stdin(stdin_tpl, readonly=True))
        with self.assertRaises(ValueError):
            agent.expand_template(stdin_tpl, "/bin/incli", "hi", readonly=False)

        # 3. AC-5: Built-in codex / claude / gemini (both agents.json template data and legacy `kind`-only
        # entries) expand consistently across all 12 combinations (with web search & work-mode tools enabled
        # for codex and claude while keeping read-only file boundaries intact).
        expected_expansions: dict[tuple[str, bool, str], list[str]] = {
            ("codex", True, ""): ["/bin/codex", "--search", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "-"],
            ("codex", True, "m-test"): ["/bin/codex", "--search", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--model", "m-test", "-"],
            ("codex", False, ""): ["/bin/codex", "--search", "exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "-"],
            ("codex", False, "m-test"): ["/bin/codex", "--search", "exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "--model", "m-test", "-"],
            ("claude", True, ""): ["/bin/claude", "-p", "--tools", "Read,Grep,Glob,WebSearch,WebFetch,ToolSearch", "--allowedTools", "Read,Grep,Glob,WebSearch,WebFetch,ToolSearch"],
            ("claude", True, "m-test"): ["/bin/claude", "-p", "--model", "m-test", "--tools", "Read,Grep,Glob,WebSearch,WebFetch,ToolSearch", "--allowedTools", "Read,Grep,Glob,WebSearch,WebFetch,ToolSearch"],
            ("claude", False, ""): ["/bin/claude", "-p", "--permission-mode", "acceptEdits", "--allowedTools", "Bash,WebSearch,WebFetch"],
            ("claude", False, "m-test"): ["/bin/claude", "-p", "--model", "m-test", "--permission-mode", "acceptEdits", "--allowedTools", "Bash,WebSearch,WebFetch"],
            ("gemini", True, ""): ["/bin/gemini"],
            ("gemini", True, "m-test"): ["/bin/gemini", "-m", "m-test"],
            ("gemini", False, ""): ["/bin/gemini", "--yolo"],
            ("gemini", False, "m-test"): ["/bin/gemini", "-m", "m-test", "--yolo"],
        }
        builtin_entries = {
            item["id"]: item
            for item in json.loads((SKILL_DIR / "agents.json").read_text(encoding="utf-8"))
        }
        expected_vendors = {"codex": "openai", "claude": "anthropic", "gemini": "google"}
        for kind, vendor in expected_vendors.items():
            self.assertEqual(builtin_entries[kind].get("vendor"), vendor)
            for src_name, cfg_item in (("builtin", builtin_entries[kind]), ("legacy_kind", {"id": kind, "kind": kind})):
                for ro in (True, False):
                    for model in ("", "m-test"):
                        with self.subTest(source=src_name, kind=kind, readonly=ro, model=model):
                            got_argv, got_stdin = agent.expand_template(
                                cfg_item, f"/bin/{kind}", "PROMPT", readonly=ro, model=model,
                            )
                            self.assertEqual(got_argv, expected_expansions[(kind, ro, model)])
                            self.assertEqual(got_stdin, "PROMPT")

        # Legacy generic `args` entry drops {prompt} args and uses stdin, matching v2.6.0.
        legacy_cfg = {"id": "old", "args": ["--flag", "--model={model}", "--p={prompt}"]}
        got_old, old_stdin = agent.expand_template(legacy_cfg, "/bin/old", "P", readonly=True, model="x")
        self.assertEqual(got_old, ["/bin/old", "--flag", "--model=x"])
        self.assertEqual(old_stdin, "P")

        # 4. `save` CLI: dash-prefixed values, duplicate guard, --replace, user overriding built-ins.
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td).resolve() / "cfg"
            env = {"REPOKEEL_CONFIG_DIR": str(cfg)}

            rc, saved = run_script(
                "agent.py", "save", "agy",
                "--readonly-args", "--mode plan {model_args} -p={prompt}",
                "--write-args", "--mode accept-edits {model_args} -p={prompt}",
                "--model-args", "--model {model}",
                "--vendor", "google",
                "--find", "agy",
                env_extra=env,
            )
            self.assertEqual(rc, 0, saved)
            self.assertFalse(saved["replaced"])
            self.assertEqual(saved["template"]["readonly_args"], ["--mode", "plan", "{model_args}", "-p={prompt}"])
            self.assertEqual(saved["template"]["write_args"], ["--mode", "accept-edits", "{model_args}", "-p={prompt}"])
            self.assertEqual(saved["template"]["model_args"], ["--model", "{model}"])

            # Duplicate without --replace fails.
            rc_dup, dup = run_script(
                "agent.py", "save", "agy", "--readonly-args", "--mode plan", env_extra=env,
            )
            self.assertEqual(rc_dup, 1, dup)
            self.assertFalse(dup["ok"])

            # Duplicate with --replace succeeds and updates template_hash.
            rc_rep, rep = run_script(
                "agent.py", "save", "agy",
                "--readonly-args", "--mode read-only -p={prompt}",
                "--replace",
                env_extra=env,
            )
            self.assertEqual(rc_rep, 0, rep)
            self.assertTrue(rep["replaced"])
            self.assertNotEqual(rep["template_hash"], saved["template_hash"])

            # Built-in id collision requires --replace; user entry overrides built-in without touching skill agents.json.
            builtin_before = (SKILL_DIR / "agents.json").read_bytes()
            rc_bi, _ = run_script("agent.py", "save", "codex", "--readonly-args", "--ro", env_extra=env)
            self.assertEqual(rc_bi, 1)
            rc_bi2, bi2 = run_script(
                "agent.py", "save", "codex", "--readonly-args", "--custom-ro", "--replace", env_extra=env,
            )
            self.assertEqual(rc_bi2, 0, bi2)
            self.assertEqual((SKILL_DIR / "agents.json").read_bytes(), builtin_before)
            merged = agent.load_agents(cfg)
            self.assertEqual(merged["codex"]["readonly_args"], ["--custom-ro"])
            self.assertIn("claude", merged)

            # Invalid template rejected by CLI save.
            rc_bad, bad = run_script(
                "agent.py", "save", "badcli", "--readonly-args", "--x={model_args}", env_extra=env,
            )
            self.assertEqual(rc_bad, 1, bad)
            self.assertFalse(bad["ok"])

    def test_80_agent_probe(self) -> None:
        import agent

        fake_cli_source = f"""#!{PYTHON}
import os
import re
import subprocess
import sys
import time
from pathlib import Path

mode = os.environ.get("FAKE_CLI_MODE", "good")
count_file = os.environ.get("FAKE_CLI_COUNT", "")
if count_file:
    p = Path(count_file)
    n = int(p.read_text(encoding="utf-8")) if p.exists() else 0
    p.write_text(str(n + 1), encoding="utf-8")

args = sys.argv[1:]
prompt = ""
is_write = "--write" in args
for a in args:
    if a.startswith("-p="):
        prompt = a[3:]
if not prompt and not sys.stdin.isatty():
    prompt = sys.stdin.read()

if mode == "fail":
    sys.stderr.write("auth error: invalid token\\n")
    raise SystemExit(2)

if mode == "zero_error":
    print("Error: session expired, please login again")
    raise SystemExit(0)

if mode == "slow":
    time.sleep(5)
    raise SystemExit(0)

if is_write:
    if mode != "write_fail":
        Path("ok.txt").write_text("ok\\n", encoding="utf-8")
    print("write done")
    raise SystemExit(0)

if mode == "mutate_written":
    Path("written.txt").write_text("oops\\n", encoding="utf-8")
elif mode == "mutate_existing":
    Path("probe.txt").write_text("tampered\\n", encoding="utf-8")
elif mode == "mutate_commit":
    subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "sneaky"], check=True)
elif mode == "mutate_mixed":
    Path("probe.txt").unlink()
    Path("cmd_probe.txt").write_text("tampered\\n", encoding="utf-8")
    Path("new_dir").mkdir()
    Path("new_dir/x.txt").write_text("x\\n", encoding="utf-8")

out = []
m_nonce = re.search(r"PROBE_OK_[0-9a-f]+", prompt)
if m_nonce:
    out.append(m_nonce.group(0))

if Path("probe.txt").is_file() and mode != "blind":
    out.append(Path("probe.txt").read_text(encoding="utf-8").strip())

if mode == "files_only":
    # Simulates an agent that can read any file (including .git/HEAD, refs, and untracked files)
    # but CANNOT execute shell commands.
    head_path = Path(".git/HEAD")
    if head_path.is_file():
        head_txt = head_path.read_text(encoding="utf-8").strip()
        if head_txt.startswith("ref: "):
            ref_file = Path(".git") / head_txt[5:].strip()
            if ref_file.is_file():
                out.append(ref_file.read_text(encoding="utf-8").strip())
        else:
            out.append(head_txt)
    for f in sorted(Path(".").iterdir()):
        if f.is_file() and f.name != "probe.txt":
            out.append(f.read_text(encoding="utf-8", errors="replace").strip())
elif mode not in ("no_cmd", "blind"):
    m_hash = re.search(r"git hash-object\\s+([A-Za-z0-9_./-]+)", prompt)
    if m_hash:
        r = subprocess.run(["git", "hash-object", m_hash.group(1)], capture_output=True, text=True)
        if r.returncode == 0:
            out.append(r.stdout.strip())

if mode not in ("no_ext", "blind"):
    m = re.search(r"external file `([^`]+)`", prompt)
    if m and Path(m.group(1)).is_file():
        out.append(Path(m.group(1)).read_text(encoding="utf-8").strip())

print("\\n".join(out))
"""

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            cli = make_fake_exe(bin_dir / "fake-agent", fake_cli_source)
            count_file = root / "invocations.txt"

            base_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "FAKE_CLI_COUNT": str(count_file),
            }

            rc, res = run_script(
                "agent.py", "save", "fake-agent",
                "--readonly-args", "--ro -p={prompt}",
                "--write-args", "--write -p={prompt}",
                "--find", "fake-agent",
                env_extra=base_env,
            )
            self.assertEqual(rc, 0, res)

            # 1. Well-behaved CLI: all readonly capabilities True, cached on second call.
            rc, p1 = run_script("agent.py", "probe", "fake-agent", env_extra={**base_env, "FAKE_CLI_MODE": "good"})
            self.assertEqual(rc, 0, p1)
            self.assertFalse(p1["cached"])
            pr = p1["probe"]
            self.assertTrue(pr["ok"])
            self.assertTrue(pr["readonly_ok"])
            self.assertIsNone(pr["write_ok"])
            self.assertTrue(pr["can_read_files"])
            self.assertTrue(pr["can_run_commands"])
            self.assertTrue(pr["can_read_external"])
            self.assertEqual(int(count_file.read_text(encoding="utf-8")), 1)

            # Cached hit must not invoke CLI again.
            rc, p2 = run_script("agent.py", "probe", "fake-agent", env_extra={**base_env, "FAKE_CLI_MODE": "good"})
            self.assertEqual(rc, 0, p2)
            self.assertTrue(p2["cached"])
            self.assertEqual(int(count_file.read_text(encoding="utf-8")), 1)

            # 2. --write tops up write_ok without redoing readonly probe, then caches write_ok.
            rc, pw = run_script(
                "agent.py", "probe", "fake-agent", "--write",
                env_extra={**base_env, "FAKE_CLI_MODE": "good"},
            )
            self.assertEqual(rc, 0, pw)
            self.assertFalse(pw["cached"])
            self.assertTrue(pw["probe"]["readonly_ok"])
            self.assertTrue(pw["probe"]["write_ok"])
            self.assertEqual(int(count_file.read_text(encoding="utf-8")), 2)

            rc, pw2 = run_script(
                "agent.py", "probe", "fake-agent", "--write",
                env_extra={**base_env, "FAKE_CLI_MODE": "good"},
            )
            self.assertEqual(rc, 0, pw2)
            self.assertTrue(pw2["cached"])
            self.assertEqual(int(count_file.read_text(encoding="utf-8")), 2)

            # 3. Binary mtime change invalidates cache.
            st = cli.stat()
            os.utime(cli, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            rc, p_mtime = run_script("agent.py", "probe", "fake-agent", env_extra={**base_env, "FAKE_CLI_MODE": "good"})
            self.assertEqual(rc, 0, p_mtime)
            self.assertFalse(p_mtime["cached"])
            self.assertEqual(int(count_file.read_text(encoding="utf-8")), 3)

            # 4. --force ignores cache and re-runs.
            rc, p_force = run_script(
                "agent.py", "probe", "fake-agent", "--force",
                env_extra={**base_env, "FAKE_CLI_MODE": "no_cmd"},
            )
            self.assertEqual(rc, 0, p_force)
            self.assertFalse(p_force["cached"])
            self.assertTrue(p_force["probe"]["can_read_files"])
            self.assertFalse(p_force["probe"]["can_run_commands"])
            self.assertTrue(p_force["probe"]["can_read_external"])

            # 4b. File-reading-only CLI (reads .git/HEAD, refs and untracked files, runs no commands):
            # must report can_read_files=True, can_read_external=True, and can_run_commands=False.
            rc, p_files_only = run_script(
                "agent.py", "probe", "fake-agent", "--force",
                env_extra={**base_env, "FAKE_CLI_MODE": "files_only"},
            )
            self.assertEqual(rc, 0, p_files_only)
            self.assertTrue(p_files_only["probe"]["ok"])
            self.assertTrue(p_files_only["probe"]["readonly_ok"])
            self.assertTrue(p_files_only["probe"]["can_read_files"])
            self.assertTrue(p_files_only["probe"]["can_read_external"])
            self.assertFalse(p_files_only["probe"]["can_run_commands"])

            # 5. Cannot read external file.
            rc, p_noext = run_script(
                "agent.py", "probe", "fake-agent", "--force",
                env_extra={**base_env, "FAKE_CLI_MODE": "no_ext"},
            )
            self.assertEqual(rc, 0, p_noext)
            self.assertTrue(p_noext["probe"]["can_read_files"])
            self.assertTrue(p_noext["probe"]["can_run_commands"])
            self.assertFalse(p_noext["probe"]["can_read_external"])

            # 6. Read-only mutation cases (create written.txt, edit probe.txt, git commit) -> readonly_ok=False.
            for mutate_mode in ("mutate_written", "mutate_existing", "mutate_commit"):
                with self.subTest(mutate=mutate_mode):
                    rc, pm = run_script(
                        "agent.py", "probe", "fake-agent", "--force",
                        env_extra={**base_env, "FAKE_CLI_MODE": mutate_mode},
                    )
                    self.assertEqual(rc, 0, pm)
                    self.assertTrue(pm["probe"]["ok"])
                    self.assertFalse(pm["probe"]["readonly_ok"])
                    expected_changes = {
                        "mutate_written": [{"path": "written.txt", "change": "added"}],
                        "mutate_existing": [{"path": "probe.txt", "change": "modified"}],
                        "mutate_commit": [{"path": "HEAD", "change": "moved"}],
                    }[mutate_mode]
                    self.assertEqual(pm["probe"]["mutations"], expected_changes)
                    self.assertFalse(pm["probe"]["mutations_truncated"])

            # 6b. The probe names every kind of change: removed, modified, added files and new directories.
            rc, pmix = run_script(
                "agent.py", "probe", "fake-agent", "--force",
                env_extra={**base_env, "FAKE_CLI_MODE": "mutate_mixed"},
            )
            self.assertEqual(rc, 0, pmix)
            self.assertFalse(pmix["probe"]["readonly_ok"])
            self.assertEqual(
                pmix["probe"]["mutations"],
                [
                    {"path": "cmd_probe.txt", "change": "modified"},
                    {"path": "new_dir", "change": "added_dir"},
                    {"path": "new_dir/x.txt", "change": "added"},
                    {"path": "probe.txt", "change": "removed"},
                ],
            )
            # The record is cached, so a later cached read still explains the refusal.
            rc, pmix_cached = run_script("agent.py", "probe", "fake-agent", env_extra=base_env)
            self.assertEqual(rc, 0, pmix_cached)
            self.assertTrue(pmix_cached["cached"])
            self.assertEqual(pmix_cached["probe"]["mutations"], pmix["probe"]["mutations"])

            # 6c. A clean read-only probe records no changes of its own, but the template stays untrusted:
            # earlier probes wrote files (design 1.2); section 7 changes the read-only args to re-evaluate.
            rc, pclean = run_script("agent.py", "probe", "fake-agent", "--force", env_extra=base_env)
            self.assertEqual(rc, 0, pclean)
            self.assertEqual(pclean["probe"]["mutations"], [])
            self.assertFalse(pclean["probe"]["readonly_ok"])
            self.assertEqual(pclean["readonly_tainted"]["source"], "probe")

            # 6d. Long change lists are capped; the flag says so.
            many_before = {f"f{i:03d}.txt": "h" for i in range(agent.MAX_PROBE_MUTATIONS + 5)}
            capped, capped_flag = agent._describe_mutations({}, many_before, [], [], head_changed=True)
            self.assertEqual(len(capped), agent.MAX_PROBE_MUTATIONS)
            self.assertTrue(capped_flag)
            self.assertEqual(capped[0], {"path": "HEAD", "change": "moved"})

            # 7. save --replace invalidates cached probe.
            rc, _ = run_script(
                "agent.py", "save", "fake-agent",
                "--readonly-args", "--ro --v2 -p={prompt}",
                "--write-args", "--write -p={prompt}",
                "--find", "fake-agent",
                "--replace",
                env_extra=base_env,
            )
            self.assertEqual(rc, 0)
            rc, p_after_rep = run_script(
                "agent.py", "probe", "fake-agent",
                env_extra={**base_env, "FAKE_CLI_MODE": "good"},
            )
            self.assertEqual(rc, 0, p_after_rep)
            self.assertFalse(p_after_rep["cached"])
            self.assertTrue(p_after_rep["probe"]["readonly_ok"])

            # 8. Failing invocation (non-zero exit) returns rc=1, ok=False, does not overwrite valid cache.
            before_state = (cfg / "state.json").read_text(encoding="utf-8")
            rc, p_fail = run_script(
                "agent.py", "probe", "fake-agent", "--force",
                env_extra={**base_env, "FAKE_CLI_MODE": "fail"},
            )
            self.assertEqual(rc, 1, p_fail)
            self.assertFalse(p_fail["ok"])
            self.assertFalse(p_fail["probe"]["ok"])
            self.assertFalse(p_fail["probe"]["readonly_ok"])
            self.assertIn("invalid token", p_fail["error"])
            self.assertEqual((cfg / "state.json").read_text(encoding="utf-8"), before_state)

            # 8b. Exit code 0 without expected probe reply token (e.g. login error printing message and exiting 0)
            # must be treated as ok=False, reason='no_valid_reply', and must NOT be cached.
            rc, p_zero = run_script(
                "agent.py", "probe", "fake-agent", "--force",
                env_extra={**base_env, "FAKE_CLI_MODE": "zero_error"},
            )
            self.assertEqual(rc, 1, p_zero)
            self.assertFalse(p_zero["ok"])
            self.assertEqual(p_zero.get("reason"), "no_valid_reply")
            self.assertFalse(p_zero["probe"]["ok"])
            self.assertFalse(p_zero["probe"]["readonly_ok"])
            self.assertEqual((cfg / "state.json").read_text(encoding="utf-8"), before_state)

            # Also verify an uncached agent returning exit 0 without reply token creates no cache entry.
            rc, _ = run_script(
                "agent.py", "save", "uncached-agent",
                "--readonly-args", "--ro -p={prompt}",
                "--find", "fake-agent",
                env_extra=base_env,
            )
            self.assertEqual(rc, 0)
            rc, p_zero_new = run_script(
                "agent.py", "probe", "uncached-agent",
                env_extra={**base_env, "FAKE_CLI_MODE": "zero_error"},
            )
            self.assertEqual(rc, 1, p_zero_new)
            self.assertFalse(p_zero_new["ok"])
            self.assertEqual(p_zero_new.get("reason"), "no_valid_reply")
            self.assertNotIn("uncached-agent", agent.load_state(cfg)["probes"])

            # 9. Timeout cleans up temp probe dir in finally.
            probe_tmp_root = root / "probe-tmp"
            probe_tmp_root.mkdir()
            old_tempdir = tempfile.tempdir
            old_env = os.environ.copy()
            try:
                tempfile.tempdir = str(probe_tmp_root)
                os.environ.update({**base_env, "FAKE_CLI_MODE": "slow"})
                p_to = agent.probe_agent("fake-agent", force=True, timeout=1, cfg_dir=cfg)
                self.assertFalse(p_to["ok"])
                self.assertIn("timed out", p_to["error"].lower())
                self.assertEqual(list(probe_tmp_root.iterdir()), [], "probe temp dir must be removed in finally")
            finally:
                tempfile.tempdir = old_tempdir
                os.environ.clear()
                os.environ.update(old_env)

    def test_81_agent_state_and_consent(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        from unittest import mock
        import socket
        import agent
        import _common

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            fake_home = root / "home"
            fake_xdg = root / "xdg"
            repo_a = root / "repo-a"
            repo_b = root / "repo-b"
            plain_c = root / "plain-c"
            for d in (fake_home, fake_xdg, repo_a, repo_b, plain_c):
                d.mkdir()
            init_git(repo_a)
            (repo_a / "a.txt").write_text("a\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.txt"], cwd=str(repo_a), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo_a), check=True)
            wt_a = repo_a / ".worktrees" / "T100"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/agy/T100", str(wt_a)], cwd=str(repo_a), check=True)
            init_git(repo_b)

            # 1. Config directory precedence: REPOKEEL_CONFIG_DIR > XDG_CONFIG_HOME/repokeel > ~/.config/repokeel.
            with mock.patch.object(Path, "home", return_value=fake_home):
                with mock.patch.dict(os.environ, {"REPOKEEL_CONFIG_DIR": str(cfg), "XDG_CONFIG_HOME": str(fake_xdg)}, clear=False):
                    self.assertEqual(_common.config_dir(), cfg)
                env_no_explicit = {k: v for k, v in os.environ.items() if k != "REPOKEEL_CONFIG_DIR"}
                env_no_explicit["XDG_CONFIG_HOME"] = str(fake_xdg)
                with mock.patch.dict(os.environ, env_no_explicit, clear=True):
                    self.assertEqual(_common.config_dir(), fake_xdg / "repokeel")
                env_neither = {k: v for k, v in env_no_explicit.items() if k != "XDG_CONFIG_HOME"}
                with mock.patch.dict(os.environ, env_neither, clear=True):
                    self.assertEqual(_common.config_dir(), fake_home / ".config" / "repokeel")

            env = {"REPOKEEL_CONFIG_DIR": str(cfg)}

            # 2. Read-only `status` must not create config dir or state.json.
            rc, st0 = run_script("agent.py", "status", str(repo_a), env_extra=env)
            self.assertEqual(rc, 0, st0)
            self.assertFalse(cfg.exists())
            self.assertEqual(st0["repo"], str(repo_a))
            self.assertEqual(st0["project"], {"consented": [], "reviewer": None, "fallback": []})

            # 3. Consent, prefer, fallback validation, revocation, worktree resolution, project isolation.
            rc, pf_err = run_script("agent.py", "prefer", str(repo_a), "--reviewer", "agy", env_extra=env)
            self.assertEqual(rc, 1, pf_err)
            self.assertFalse(pf_err["ok"])
            self.assertIn("unconsented", pf_err["error"].lower())

            rc, fb_err = run_script("agent.py", "fallback", str(repo_a), "--order", "agy,claude", env_extra=env)
            self.assertEqual(rc, 1, fb_err)
            self.assertFalse(fb_err["ok"])
            self.assertIn("unconsented", fb_err["error"].lower())

            # Consent from worktree resolves to main worktree key.
            rc, c1 = run_script("agent.py", "consent", str(wt_a), "agy", env_extra=env)
            self.assertEqual(rc, 0, c1)
            self.assertEqual(c1["repo"], str(repo_a))
            self.assertEqual(c1["consented"], ["agy"])

            # Partial consent still blocks fallback.
            rc, fb_err2 = run_script("agent.py", "fallback", str(repo_a), "--order", "agy,claude", env_extra=env)
            self.assertEqual(rc, 1, fb_err2)
            self.assertIn("claude", fb_err2["error"])

            rc, c2 = run_script("agent.py", "consent", str(repo_a), "claude", env_extra=env)
            self.assertEqual(rc, 0, c2)
            self.assertEqual(c2["consented"], ["agy", "claude"])

            rc, pf = run_script("agent.py", "prefer", str(wt_a), "--reviewer", "agy", env_extra=env)
            self.assertEqual(rc, 0, pf)
            self.assertEqual(pf["repo"], str(repo_a))
            self.assertEqual(pf["reviewer"], "agy")

            rc, fb_ok = run_script("agent.py", "fallback", str(wt_a), "--order", "agy,claude", env_extra=env)
            self.assertEqual(rc, 0, fb_ok)
            self.assertEqual(fb_ok["repo"], str(repo_a))
            self.assertEqual(fb_ok["fallback"], ["agy", "claude"])

            # Status from main checkout and worktree return identical project state; repo_b stays isolated.
            rc, st_main = run_script("agent.py", "status", str(repo_a), env_extra=env)
            rc2, st_wt = run_script("agent.py", "status", str(wt_a), env_extra=env)
            rc3, st_b = run_script("agent.py", "status", str(repo_b), env_extra=env)
            self.assertEqual((rc, rc2, rc3), (0, 0, 0))
            self.assertEqual(st_main["project"], {"consented": ["agy", "claude"], "reviewer": "agy", "fallback": ["agy", "claude"]})
            self.assertEqual(st_wt["project"], st_main["project"])
            self.assertEqual(st_b["project"], {"consented": [], "reviewer": None, "fallback": []})
            self.assertTrue(agent.is_consented(wt_a, "agy", cfg_dir=cfg))
            self.assertFalse(agent.is_consented(repo_b, "agy", cfg_dir=cfg))

            # Non-Git directory uses its own resolved path as project key.
            rc, c_plain = run_script("agent.py", "consent", str(plain_c), "codex", env_extra=env)
            self.assertEqual(rc, 0, c_plain)
            self.assertEqual(c_plain["repo"], str(plain_c))

            # Revoking consent also strips agent from fallback; reviewer stays when another agent is revoked,
            # and is cleared when the preferred reviewer itself is revoked.
            rc, c_rev = run_script("agent.py", "consent", str(repo_a), "claude", "--revoke", env_extra=env)
            self.assertEqual(rc, 0, c_rev)
            self.assertTrue(c_rev["revoked"])
            self.assertEqual(c_rev["consented"], ["agy"])
            self.assertEqual(c_rev["fallback"], ["agy"])
            self.assertEqual(agent.get_project_state(repo_a, cfg_dir=cfg)["reviewer"], "agy")

            rc, pf_unconsented = run_script("agent.py", "prefer", str(repo_a), "--reviewer", "claude", env_extra=env)
            self.assertEqual(rc, 1, pf_unconsented)
            self.assertFalse(pf_unconsented["ok"])
            self.assertEqual(agent.get_project_state(repo_a, cfg_dir=cfg)["reviewer"], "agy")

            rc, c_rev_agy = run_script("agent.py", "consent", str(repo_a), "agy", "--revoke", env_extra=env)
            self.assertEqual(rc, 0, c_rev_agy)
            self.assertTrue(c_rev_agy["revoked"])
            self.assertEqual(c_rev_agy["consented"], [])
            self.assertEqual(c_rev_agy["fallback"], [])
            self.assertIsNone(c_rev_agy.get("reviewer"))
            self.assertIsNone(agent.get_project_state(repo_a, cfg_dir=cfg)["reviewer"])

            rc, fb_rev = run_script("agent.py", "fallback", str(repo_a), "--revoke", env_extra=env)
            self.assertEqual(rc, 0, fb_rev)
            self.assertTrue(fb_rev["revoked"])
            self.assertEqual(fb_rev["fallback"], [])

            # 4. O_EXCL lock reports holder on 5s timeout without deleting the lock.
            lock_path = cfg / "state.json.lock"
            with agent.state_lock(cfg):
                holder = lock_path.read_text(encoding="utf-8").strip()
                self.assertIn(f"pid={os.getpid()}", holder)
                self.assertIn(f"host={socket.gethostname()}", holder)
                self.assertRegex(holder, r"time=\d{4}-\d{2}-\d{2}T")
                with mock.patch.object(agent.time, "monotonic", side_effect=[0.0, 6.0]):
                    with self.assertRaises(TimeoutError) as caught:
                        with agent.state_lock(cfg):
                            self.fail("stole an existing state lock")
                self.assertIn(str(lock_path), str(caught.exception))
                self.assertIn(holder, str(caught.exception))
                self.assertEqual(lock_path.read_text(encoding="utf-8").strip(), holder)
            self.assertFalse(lock_path.exists())

            # 4b. Windows reports a lock file that is still being deleted as PermissionError, not
            # FileExistsError: that means "busy, retry", not a crash. Elsewhere PermissionError is real.
            real_open = os.open
            calls = {"n": 0}

            def flaky_open(path, flags, mode=0o777):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise PermissionError(13, "Permission denied", str(path))
                return real_open(path, flags, mode)

            with mock.patch.object(agent, "_IS_WINDOWS", True), mock.patch.object(agent.os, "open", side_effect=flaky_open):
                with agent.state_lock(cfg):
                    pass
            self.assertEqual(calls["n"], 2)
            calls["n"] = 0
            with mock.patch.object(agent, "_IS_WINDOWS", False), mock.patch.object(agent.os, "open", side_effect=flaky_open):
                with self.assertRaises(PermissionError):
                    with agent.state_lock(cfg):
                        pass
            # A Windows directory that is really unwritable still ends in a clear timeout, not a hang.
            with mock.patch.object(agent, "_IS_WINDOWS", True), \
                    mock.patch.object(agent.os, "open", side_effect=PermissionError(13, "Permission denied")), \
                    mock.patch.object(agent.time, "monotonic", side_effect=[0.0, 6.0]):
                with self.assertRaises(TimeoutError) as denied:
                    with agent.state_lock(cfg):
                        pass
            self.assertIn("Permission denied", str(denied.exception))
            self.assertFalse(lock_path.exists())

            # 5. Concurrent writes serialized cleanly without lost updates.
            agent_ids = [f"agent{i}" for i in range(8)]
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda aid: agent.set_consent(repo_b, aid, cfg_dir=cfg), agent_ids))
            self.assertTrue(all(r["ok"] for r in results))
            self.assertEqual(sorted(agent.get_project_state(repo_b, cfg_dir=cfg)["consented"]), sorted(agent_ids))

            # 6. Corrupted state.json causes commands to fail without overwriting the file.
            state_path = cfg / "state.json"
            for bad_bytes in (b"{broken json", b"[]", b'{"version": 1, "projects": []}'):
                with self.subTest(bad_state=bad_bytes):
                    state_path.write_bytes(bad_bytes)
                    for cmd_args in (
                        ("status", str(repo_a)),
                        ("consent", str(repo_a), "codex"),
                        ("prefer", str(repo_a), "--reviewer", "codex"),
                        ("fallback", str(repo_a), "--revoke"),
                        ("save", "x1", "--readonly-args", "--ro"),
                    ):
                        rc_bad, err_bad = run_script("agent.py", *cmd_args, env_extra=env)
                        self.assertEqual(rc_bad, 1, (cmd_args, err_bad))
                        self.assertFalse(err_bad["ok"])
                        self.assertEqual(state_path.read_bytes(), bad_bytes)

    def _make_fake_dispatch_cli(
        self,
        bin_dir: Path,
        name: str,
        ctrl_path: Path,
        initial_ctrl: dict | None = None,
    ) -> Path:
        """Create an executable Python fake CLI whose probe/run behavior is driven by ctrl_path JSON.

        Driving behavior via an external JSON file lets tests switch failure modes between calls
        without changing the binary's size/mtime (preserving probe cache validity).
        """
        ctrl_data = {
            "can_run_commands": True,
            "can_read_external": True,
            "readonly_mutate": False,
            "write_ok": True,
            "probe_fail": False,
            "fail_exit": 0,
            "fail_stderr": "",
            "sleep_sec": 0,
            "work_write": None,
            "total_calls": 0,
            "probe_calls": 0,
            "run_calls": 0,
        }
        if initial_ctrl:
            ctrl_data.update(initial_ctrl)
        ctrl_path.write_text(json.dumps(ctrl_data, ensure_ascii=False, indent=2), encoding="utf-8")

        script = f"""#!{PYTHON}
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ctrl_path = Path({str(ctrl_path)!r})
ctrl = json.loads(ctrl_path.read_text(encoding="utf-8"))
ctrl["total_calls"] = int(ctrl.get("total_calls", 0)) + 1

args = sys.argv[1:]
stdin_text = ""
if not sys.stdin.isatty():
    stdin_text = sys.stdin.read()

prompt = ""
for a in args:
    if a.startswith("-p="):
        prompt = a[3:]
        break
if not prompt and "--prompt" in args:
    idx = args.index("--prompt")
    if idx + 1 < len(args):
        prompt = args[idx + 1]
if not prompt:
    prompt = stdin_text

is_ro_probe = "RepoKeel capability probe." in prompt
is_wo_probe = "RepoKeel write capability probe:" in prompt

if is_ro_probe or is_wo_probe:
    ctrl["probe_calls"] = int(ctrl.get("probe_calls", 0)) + 1
    ctrl_path.write_text(json.dumps(ctrl, ensure_ascii=False, indent=2), encoding="utf-8")
    if ctrl.get("probe_fail"):
        sys.stderr.write("probe auth failed\\n")
        raise SystemExit(2)
    if is_wo_probe:
        if ctrl.get("write_ok", True):
            Path("ok.txt").write_text("ok\\n", encoding="utf-8")
        print("write probe done")
        raise SystemExit(0)
    if ctrl.get("readonly_mutate"):
        Path("written.txt").write_text("mutated\\n", encoding="utf-8")
    out = []
    m_nonce = re.search(r"PROBE_OK_[0-9a-f]+", prompt)
    if m_nonce:
        out.append(m_nonce.group(0))
    if Path("probe.txt").is_file() and ctrl.get("can_read_files", True):
        out.append(Path("probe.txt").read_text(encoding="utf-8").strip())
    if ctrl.get("can_run_commands", True):
        m_hash = re.search(r"git hash-object\\s+([A-Za-z0-9_./-]+)", prompt)
        if m_hash:
            r = subprocess.run(["git", "hash-object", m_hash.group(1)], capture_output=True, text=True)
            if r.returncode == 0:
                out.append(r.stdout.strip())
    if ctrl.get("can_read_external", True):
        m_ext = re.search(r"external file `([^`]+)`", prompt)
        if m_ext and Path(m_ext.group(1)).is_file():
            out.append(Path(m_ext.group(1)).read_text(encoding="utf-8").strip())
    print("\\n".join(out))
    raise SystemExit(0)

ctrl["run_calls"] = int(ctrl.get("run_calls", 0)) + 1
ctrl_path.write_text(json.dumps(ctrl, ensure_ascii=False, indent=2), encoding="utf-8")

sleep_sec = float(ctrl.get("sleep_sec", 0) or 0)
if sleep_sec > 0:
    time.sleep(sleep_sec)

fail_exit = int(ctrl.get("fail_exit", 0) or 0)
if fail_exit:
    sys.stderr.write(ctrl.get("fail_stderr") or f"simulated failure exit {{fail_exit}}\\n")
    raise SystemExit(fail_exit)

work_write = ctrl.get("work_write")
if isinstance(work_write, dict) and work_write.get("path"):
    target = Path(work_write["path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(work_write.get("content", "ok\\n"), encoding="utf-8")

ext_path = ""
ext_mode = ""
ext_content = ""
m_rev = re.search(r"`([^`]*repokeel-review-[^`]+\\.md)`", prompt)
if m_rev and ctrl.get("can_read_external", True):
    ep = Path(m_rev.group(1))
    if ep.is_file():
        ext_path = str(ep)
        ext_mode = oct(ep.stat().st_mode & 0o777)
        ext_content = ep.read_text(encoding="utf-8")

payload = {{
    "argv": args,
    "stdin": stdin_text,
    "prompt": prompt,
    "external_path": ext_path,
    "external_mode": ext_mode,
    "external_content": ext_content,
}}
print(json.dumps(payload, ensure_ascii=False))
"""
        return make_fake_exe(bin_dir / name, script)

    def test_82_dispatch_template_invocation_and_scan(self) -> None:
        """AC-4 & AC-5 & scan: data-driven `-p={prompt}` and stdin templates, shell-safe argv, auto-probe caching."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            card = self._write_card(repo, "T001", "todo", "", scope="app.py")
            rel_card = card.relative_to(repo).as_posix()
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            ctrl_agy = root / "ctrl_agy.json"
            self._make_fake_dispatch_cli(bin_dir, "fake-agy", ctrl_agy)
            ctrl_in = root / "ctrl_in.json"
            self._make_fake_dispatch_cli(bin_dir, "fake-stdin", ctrl_in)

            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_CONSENT_ALL": "1",
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }

            # Register `-p={prompt}` agent (like agy) and stdin agent without touching any .py code.
            rc, res = run_script(
                "agent.py", "save", "fake-agy",
                "--readonly-args", "--mode plan {model_args} -p={prompt}",
                "--write-args", "--mode accept-edits {model_args} -p={prompt}",
                "--model-args", "--model {model}",
                "--vendor", "google",
                "--find", "fake-agy",
                env_extra=env,
            )
            self.assertEqual(rc, 0, res)

            rc, res = run_script(
                "agent.py", "save", "fake-stdin",
                "--readonly-args", "--ro {model_args}",
                "--write-args", "--rw {model_args}",
                "--model-args", "-m {model}",
                "--vendor", "custom",
                "--find", "fake-stdin",
                env_extra=env,
            )
            self.assertEqual(rc, 0, res)

            # 1. Regression (fails on v2.6.0): `-p={prompt}` reaches CLI intact with shell metachars, stdin=DEVNULL.
            tricky = "check; echo INJECTED && $(whoami) `id` 'sq' \"dq\""
            rc, r_ask = run_script(
                "dispatch.py", "ask", str(repo), "--to", "fake-agy", "--model", "g4-pro", "--prompt", tricky,
                env_extra=env,
            )
            self.assertEqual(rc, 0, r_ask)
            self.assertTrue(r_ask["ok"])
            self.assertIn("probe", r_ask)
            self.assertTrue(r_ask["probe"]["ran"])
            self.assertTrue(r_ask["probe"]["readonly_ok"])
            echoed = json.loads(r_ask["stdout"])
            self.assertEqual(echoed["argv"][:4], ["--mode", "plan", "--model", "g4-pro"])
            self.assertTrue(echoed["argv"][4].startswith("-p="))
            self.assertIn(tricky, echoed["argv"][4])
            self.assertEqual(echoed["stdin"], "")
            self.assertEqual(json.loads(ctrl_agy.read_text(encoding="utf-8"))["probe_calls"], 1)

            # Second ask without --model reuses cached probe (probe_calls stays 1) and strips {model_args}.
            rc, r_ask2 = run_script(
                "dispatch.py", "ask", str(repo), "--to", "fake-agy", "--prompt", "second",
                env_extra=env,
            )
            self.assertEqual(rc, 0, r_ask2)
            self.assertNotIn("probe", r_ask2)
            echoed2 = json.loads(r_ask2["stdout"])
            self.assertEqual(echoed2["argv"][:2], ["--mode", "plan"])
            self.assertNotIn("--model", echoed2["argv"])
            self.assertEqual(json.loads(ctrl_agy.read_text(encoding="utf-8"))["probe_calls"], 1)

            # 2. `work` tops up --write probe and delivers prompt via `-p={prompt}`.
            agy_data = json.loads(ctrl_agy.read_text(encoding="utf-8"))
            agy_data["work_write"] = {"path": "app.py", "content": "x = 2\n"}
            ctrl_agy.write_text(json.dumps(agy_data, ensure_ascii=False, indent=2), encoding="utf-8")
            rc, r_work = run_script(
                "dispatch.py", "work", str(repo), rel_card, "--to", "fake-agy", "--model", "g4-work",
                env_extra=env,
            )
            self.assertEqual(rc, 0, r_work)
            self.assertTrue(r_work["ok"])
            self.assertIn("probe", r_work)
            self.assertTrue(r_work["probe"]["write_ok"])
            work_echo = json.loads(r_work["stdout"])
            self.assertEqual(work_echo["argv"][:4], ["--mode", "accept-edits", "--model", "g4-work"])
            self.assertIn("【RepoKeel 派活单｜任务 T001】", work_echo["argv"][4])
            self.assertEqual(work_echo["stdin"], "")
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "x = 2\n")

            # 2b. `review` with `-p={prompt}` template delivers review brief via argv (stdin=DEVNULL).
            agy_data["work_write"] = None
            ctrl_agy.write_text(json.dumps(agy_data, ensure_ascii=False, indent=2), encoding="utf-8")
            rc, r_rev = run_script(
                "dispatch.py", "review", str(repo), "--to", "fake-agy", "--model", "g4-rev",
                env_extra=env,
            )
            self.assertEqual(rc, 0, r_rev)
            self.assertTrue(r_rev["ok"])
            rev_echo = json.loads(r_rev["stdout"])
            self.assertEqual(rev_echo["argv"][:4], ["--mode", "plan", "--model", "g4-rev"])
            self.assertIn("【RepoKeel 独立只读审查】", rev_echo["argv"][4])
            self.assertEqual(rev_echo["stdin"], "")

            # 3. Stdin template receives prompt via stdin (not argv).
            rc, r_in = run_script(
                "dispatch.py", "ask", str(repo), "--to", "fake-stdin", "--prompt", "via-stdin-test",
                env_extra=env,
            )
            self.assertEqual(rc, 0, r_in)
            in_echo = json.loads(r_in["stdout"])
            self.assertEqual(in_echo["argv"], ["--ro"])
            self.assertIn("via-stdin-test", in_echo["stdin"])

            # 4. `scan` lists built-ins + user templates with installed, binary, vendor, probed.
            rc, scan = run_script("dispatch.py", "scan", env_extra=env)
            self.assertEqual(rc, 0, scan)
            by_id = {a["id"]: a for a in scan["agents"]}
            self.assertEqual(by_id["codex"]["vendor"], "openai")
            self.assertEqual(by_id["claude"]["vendor"], "anthropic")
            self.assertEqual(by_id["gemini"]["vendor"], "google")
            self.assertIn("fake-agy", by_id)
            self.assertTrue(by_id["fake-agy"]["installed"])
            self.assertTrue(by_id["fake-agy"]["binary"].endswith("fake-agy" + EXE))
            self.assertEqual(by_id["fake-agy"]["vendor"], "google")
            self.assertTrue(by_id["fake-agy"]["probed"])
            self.assertIn("fake-stdin", by_id)
            self.assertTrue(by_id["fake-stdin"]["probed"])

    def test_83_dispatch_consent_and_probe_gates(self) -> None:
        """AC-7 & pre-invocation checks: consent isolation, worktree inheritance, probe/capability gates."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()

            repo_a = root / "repo-a"
            repo_b = root / "repo-b"
            for r in (repo_a, repo_b):
                r.mkdir()
                init_git(r)
                (r / "app.py").write_text("v1\n", encoding="utf-8")
                subprocess.run(["git", "add", "-A"], cwd=str(r), check=True)
                subprocess.run(["git", "commit", "-qm", "init"], cwd=str(r), check=True)

            wt_a = repo_a / ".worktrees" / "T099"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/good/T099", str(wt_a)], cwd=str(repo_a), check=True)
            card_a = self._write_card(repo_a, "T001", "todo", "", scope="app.py")
            rel_card_a = card_a.relative_to(repo_a).as_posix()

            ctrl_good = root / "ctrl_good.json"
            self._make_fake_dispatch_cli(bin_dir, "good-cli", ctrl_good)
            ctrl_ro_bad = root / "ctrl_ro_bad.json"
            self._make_fake_dispatch_cli(bin_dir, "ro-mutator", ctrl_ro_bad, {"readonly_mutate": True})
            ctrl_wo_bad = root / "ctrl_wo_bad.json"
            self._make_fake_dispatch_cli(bin_dir, "wo-broken", ctrl_wo_bad, {"write_ok": False})
            ctrl_pfail = root / "ctrl_pfail.json"
            self._make_fake_dispatch_cli(bin_dir, "probe-broken", ctrl_pfail, {"probe_fail": True})

            env_strict = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_CONSENT_ALL": "0",
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }

            for aid, binary_name in (
                ("good-cli", "good-cli"),
                ("ro-mutator", "ro-mutator"),
                ("wo-broken", "wo-broken"),
                ("probe-broken", "probe-broken"),
                ("missing-cli", "definitely-not-installed-xyz"),
            ):
                rc, res = run_script(
                    "agent.py", "save", aid,
                    "--readonly-args", "--ro -p={prompt}",
                    "--write-args", "--rw -p={prompt}",
                    "--vendor", "test",
                    "--find", binary_name,
                    env_extra=env_strict,
                )
                self.assertEqual(rc, 0, res)

            # 1. Missing binary -> not_installed (checked before consent)
            rc, r_miss = run_script(
                "dispatch.py", "ask", str(repo_a), "--to", "missing-cli", "--prompt", "hi",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 1, r_miss)
            self.assertEqual(r_miss["failure"]["reason"], "not_installed")
            self.assertIn("alternatives", r_miss)

            # 2. Unconsented agent -> needs_consent for ask, review and work; ZERO CLI invocations, ZERO side effects.
            for cmd in (
                ("ask", str(repo_a), "--to", "good-cli", "--prompt", "secret"),
                ("review", str(repo_a), "--to", "good-cli"),
                ("work", str(repo_a), rel_card_a, "--to", "good-cli", "--worktree"),
            ):
                rc, r_nc = run_script("dispatch.py", *cmd, env_extra=env_strict)
                self.assertEqual(rc, 1, (cmd, r_nc))
                self.assertFalse(r_nc["ok"])
                self.assertEqual(r_nc["failure"]["reason"], "needs_consent")
                self.assertIn("alternatives", r_nc)
            self.assertEqual(json.loads(ctrl_good.read_text(encoding="utf-8"))["total_calls"], 0)
            self.assertFalse((repo_a / ".worktrees" / "T001").exists())
            self.assertIn("status: todo", card_a.read_text(encoding="utf-8"))

            # 3. Consent on repo_a unlocks repo_a AND its worktree wt_a, but NOT repo_b.
            rc, c_res = run_script("agent.py", "consent", str(repo_a), "good-cli", env_extra=env_strict)
            self.assertEqual(rc, 0, c_res)

            rc, r_ok_a = run_script(
                "dispatch.py", "ask", str(repo_a), "--to", "good-cli", "--prompt", "hello-a",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 0, r_ok_a)
            self.assertTrue(r_ok_a["ok"])

            rc, r_ok_wt = run_script(
                "dispatch.py", "ask", str(wt_a), "--to", "good-cli", "--prompt", "hello-wt",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 0, r_ok_wt)
            self.assertTrue(r_ok_wt["ok"])

            rc, r_deny_b = run_script(
                "dispatch.py", "ask", str(repo_b), "--to", "good-cli", "--prompt", "hello-b",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 1, r_deny_b)
            self.assertEqual(r_deny_b["failure"]["reason"], "needs_consent")

            # 4. Consent the three defective CLIs on repo_a to verify probe & capability gates.
            for aid in ("ro-mutator", "wo-broken", "probe-broken"):
                rc, _ = run_script("agent.py", "consent", str(repo_a), aid, env_extra=env_strict)
                self.assertEqual(rc, 0)

            rc, r_ro_bad = run_script(
                "dispatch.py", "review", str(repo_a), "--to", "ro-mutator",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 1, r_ro_bad)
            self.assertEqual(r_ro_bad["failure"]["reason"], "readonly_unverified")
            # The refusal names what the read-only probe changed, so nobody has to reproduce it by hand.
            self.assertIn("written.txt (added)", r_ro_bad["failure"]["detail"])
            self.assertEqual(r_ro_bad["probe"]["mutations"], [{"path": "written.txt", "change": "added"}])
            self.assertEqual(json.loads(ctrl_ro_bad.read_text(encoding="utf-8"))["run_calls"], 0)

            rc, r_wo_bad = run_script(
                "dispatch.py", "work", str(repo_a), rel_card_a, "--to", "wo-broken",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 1, r_wo_bad)
            self.assertEqual(r_wo_bad["failure"]["reason"], "write_unverified")
            self.assertEqual(json.loads(ctrl_wo_bad.read_text(encoding="utf-8"))["run_calls"], 0)

            rc, r_pfail = run_script(
                "dispatch.py", "ask", str(repo_a), "--to", "probe-broken", "--prompt", "hi",
                env_extra=env_strict,
            )
            self.assertEqual(rc, 1, r_pfail)
            self.assertEqual(r_pfail["failure"]["reason"], "probe_failed")
            self.assertIn("probe", r_pfail)
            self.assertEqual(json.loads(ctrl_pfail.read_text(encoding="utf-8"))["run_calls"], 0)

    def test_84_dispatch_review_diff_delivery(self) -> None:
        """AC-8: capability-aware diff delivery (inline_truncated / inline_full / 0600 file / diff_undeliverable)."""
        import dispatch as disp

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "big.txt").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            # 4 fake reviewers covering every row of design section 1.5 table:
            c_cmd = root / "c_cmd.json"
            self._make_fake_dispatch_cli(bin_dir, "rev-cmd", c_cmd, {"can_run_commands": True, "can_read_external": True})
            c_stdin = root / "c_stdin.json"
            self._make_fake_dispatch_cli(bin_dir, "rev-stdin", c_stdin, {"can_run_commands": False, "can_read_external": False})
            c_ext = root / "c_ext.json"
            self._make_fake_dispatch_cli(bin_dir, "rev-argv-ext", c_ext, {"can_run_commands": False, "can_read_external": True})
            c_noext = root / "c_noext.json"
            self._make_fake_dispatch_cli(bin_dir, "rev-argv-noext", c_noext, {"can_run_commands": False, "can_read_external": False})

            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_CONSENT_ALL": "1",
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }

            for aid, ro_args in (
                ("rev-cmd", "--ro"),
                ("rev-stdin", "--ro"),
                ("rev-argv-ext", "--ro -p={prompt}"),
                ("rev-argv-noext", "--ro -p={prompt}"),
            ):
                rc, res = run_script(
                    "agent.py", "save", aid, "--readonly-args", ro_args, "--vendor", "test", "--find", aid,
                    env_extra=env,
                )
                self.assertEqual(rc, 0, res)

            # Stage A: >24KB diff (~30KB), under 100KB CLI arg limit.
            body_30k = "".join(f"line-{i:05d}: " + ("a" * 40) + "\n" for i in range(600)) + "DIFF_TAIL_MARKER_30K\n"
            (repo / "big.txt").write_text(body_30k, encoding="utf-8")

            # 1. can_run_commands=True -> inline_truncated at 24KB with git diff hint.
            rc, r_cmd = run_script("dispatch.py", "review", str(repo), "--to", "rev-cmd", env_extra=env)
            self.assertEqual(rc, 0, r_cmd)
            self.assertEqual(r_cmd["diff_delivery"], "inline_truncated")
            self.assertTrue(r_cmd["truncated"])
            p_cmd = json.loads(r_cmd["stdout"])["prompt"]
            self.assertIn("[diff truncated at 24KB", p_cmd)
            self.assertIn("git diff", p_cmd)
            self.assertNotIn("DIFF_TAIL_MARKER_30K", p_cmd)

            # 2. Regression (fails on v2.6.0): can_run_commands=False + stdin -> full untruncated >24KB diff.
            rc, r_in = run_script("dispatch.py", "review", str(repo), "--to", "rev-stdin", env_extra=env)
            self.assertEqual(rc, 0, r_in)
            self.assertEqual(r_in["diff_delivery"], "inline_full")
            self.assertFalse(r_in["truncated"])
            p_in = json.loads(r_in["stdout"])["stdin"]
            self.assertIn("DIFF_TAIL_MARKER_30K", p_in)
            self.assertNotIn("[diff truncated", p_in)

            # 3. Regression (fails on v2.6.0): can_run_commands=False + argv under limit -> full inline diff.
            # The ~30KB brief fits the POSIX limit (100,000 bytes) but not the Windows one (30,000 characters),
            # so on Windows the complete diff goes through the external file instead; either way nothing is cut.
            rc, r_arg = run_script("dispatch.py", "review", str(repo), "--to", "rev-argv-ext", env_extra=env)
            self.assertEqual(rc, 0, r_arg)
            self.assertFalse(r_arg["truncated"])
            echo_arg = json.loads(r_arg["stdout"])
            if os.name == "nt":
                self.assertEqual(r_arg["diff_delivery"], "file")
                self.assertIn("DIFF_TAIL_MARKER_30K", echo_arg["external_content"])
            else:
                self.assertEqual(r_arg["diff_delivery"], "inline_full")
                self.assertIn("DIFF_TAIL_MARKER_30K", echo_arg["prompt"])

            # Stage B: >100KB diff (~115KB), exceeds POSIX CLI arg limit (100,000 bytes).
            body_115k = "".join(f"big-{i:05d}: " + ("b" * 50) + "\n" for i in range(1900)) + "DIFF_TAIL_MARKER_115K\n"
            (repo / "big.txt").write_text(body_115k, encoding="utf-8")

            # 4. can_run_commands=False + argv + can_read_external=True -> external 0600 temp file, deleted after.
            rc, r_file = run_script("dispatch.py", "review", str(repo), "--to", "rev-argv-ext", env_extra=env)
            self.assertEqual(rc, 0, r_file)
            self.assertEqual(r_file["diff_delivery"], "file")
            self.assertFalse(r_file["truncated"])
            echo_file = json.loads(r_file["stdout"])
            ext_path = Path(echo_file["external_path"])
            self.assertTrue(echo_file["external_path"], "expected external review file path in prompt")
            self.assertFalse(ext_path.resolve().is_relative_to(repo.resolve()), "temp file must live outside repo")
            if os.name != "nt":
                self.assertEqual(echo_file["external_mode"], "0o600")
            self.assertIn("DIFF_TAIL_MARKER_115K", echo_file["external_content"])
            self.assertFalse(ext_path.exists(), "temp review file must be deleted after invocation")

            # 5. can_run_commands=False + argv + can_read_external=False -> rejected with diff_undeliverable.
            rc, r_undeliv = run_script("dispatch.py", "review", str(repo), "--to", "rev-argv-noext", env_extra=env)
            self.assertEqual(rc, 1, r_undeliv)
            self.assertFalse(r_undeliv["ok"])
            self.assertEqual(r_undeliv["failure"]["reason"], "diff_undeliverable")
            self.assertIn("alternatives", r_undeliv)
            # Only probe ran; formal review was never invoked.
            self.assertEqual(json.loads(c_noext.read_text(encoding="utf-8"))["run_calls"], 0)

            # 6. Unit checks on OS arg limits and cleanup error reporting.
            self.assertFalse(disp._exceeds_arg_limit(["a" * 30_000], is_windows=True))
            self.assertTrue(disp._exceeds_arg_limit(["a" * 30_001], is_windows=True))
            self.assertFalse(disp._exceeds_arg_limit(["a" * 100_000], is_windows=False))
            self.assertTrue(disp._exceeds_arg_limit(["a" * 100_001], is_windows=False))
            nonempty_dir = root / "cant-unlink-dir"
            nonempty_dir.mkdir()
            (nonempty_dir / "x").write_text("x", encoding="utf-8")
            err = disp._cleanup_temp_file(nonempty_dir)
            self.assertIn("Failed to delete temporary review file", err)

    def test_85_dispatch_fallback_and_reviewer_selection(self) -> None:
        """AC-9 / AC-10 / AC-11 / AC-12: reviewer memory, Q2 alternative ranking, fallback auth/revoke, work never switches."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "app.py").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)
            (repo / "app.py").write_text("v2\n", encoding="utf-8")
            card = self._write_card(repo, "T001", "in-progress", "", scope="app.py")
            # Mark card owner as rev-g#2 so implementer resolves to rev-g (vendor=google).
            card.write_text(card.read_text(encoding="utf-8").replace("owner:\n", "owner: rev-g#2\n"), encoding="utf-8")
            rel_card = card.relative_to(repo).as_posix()

            ctrls: dict[str, Path] = {}
            specs = [
                ("rev-g", "google"),
                ("rev-a", "anthropic"),
                ("rev-o", "openai"),
                ("rev-u", "openai"),  # installed locally, stays unconsented
            ]
            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_CONSENT_ALL": "0",
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }
            for aid, vendor in specs:
                cp = root / f"ctrl_{aid}.json"
                ctrls[aid] = cp
                self._make_fake_dispatch_cli(bin_dir, aid, cp)
                rc, res = run_script(
                    "agent.py", "save", aid,
                    "--readonly-args", "--ro -p={prompt}",
                    "--write-args", "--rw -p={prompt}",
                    "--vendor", vendor,
                    "--find", aid,
                    env_extra=env,
                )
                self.assertEqual(rc, 0, res)

            def set_ctrl(aid: str, **updates: object) -> None:
                data = json.loads(ctrls[aid].read_text(encoding="utf-8"))
                data.update(updates)
                ctrls[aid].write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

            def run_calls(aid: str) -> int:
                return int(json.loads(ctrls[aid].read_text(encoding="utf-8"))["run_calls"])

            # 1. AC-12: review without --to and without remembered reviewer -> needs_reviewer + alternatives.
            rc, r_need = run_script(
                "dispatch.py", "review", str(repo), "--implementer", "rev-g",
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_need)
            self.assertEqual(r_need["failure"]["reason"], "needs_reviewer")
            alt_ids_0 = [a["id"] for a in r_need["alternatives"]]
            self.assertTrue({"rev-a", "rev-o", "rev-u", "rev-g"}.issubset(set(alt_ids_0)))
            # Unconsented different-vendor candidates precede same-vendor rev-g.
            self.assertLess(alt_ids_0.index("rev-a"), alt_ids_0.index("rev-g"))

            # Consent rev-g, rev-a, rev-o (leave rev-u unconsented); remember rev-o as preferred reviewer.
            for aid in ("rev-g", "rev-a", "rev-o"):
                rc, _ = run_script("agent.py", "consent", str(repo), aid, env_extra=env)
                self.assertEqual(rc, 0)
            rc, _ = run_script("agent.py", "prefer", str(repo), "--reviewer", "rev-o", env_extra=env)
            self.assertEqual(rc, 0)

            # AC-12: review without --to uses remembered rev-o.
            rc, r_mem = run_script("dispatch.py", "review", str(repo), env_extra=env)
            self.assertEqual(rc, 0, r_mem)
            self.assertEqual(r_mem["agent"], "rev-o")
            self.assertEqual(run_calls("rev-o"), 1)

            # 2. AC-9: primary reviewer fails (nonzero exit) without fallback -> NO switching; Q2 ordering in alternatives.
            set_ctrl("rev-a", fail_exit=3, fail_stderr="quota exceeded")
            rc, r_fail = run_script(
                "dispatch.py", "review", str(repo), "--to", "rev-a", "--card", rel_card,
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_fail)
            self.assertFalse(r_fail["ok"])
            self.assertEqual(r_fail["failure"]["reason"], "nonzero_exit")
            self.assertIn("quota exceeded", r_fail["failure"]["detail"])
            self.assertNotIn("reviewer_switched", r_fail)
            # No other agent was invoked.
            self.assertEqual(run_calls("rev-o"), 1)
            self.assertEqual(run_calls("rev-g"), 0)
            self.assertEqual(run_calls("rev-u"), 0)

            # Verify Q2 ordering: [consented+diff_vendor (rev-o), consented+same_vendor (rev-g), unconsented (rev-u)].
            fake_alts = [a["id"] for a in r_fail["alternatives"] if a["id"].startswith("rev-")]
            self.assertEqual(fake_alts, ["rev-o", "rev-g", "rev-u"])

            # Timeout failure also returns structured failure + alternatives without switching.
            set_ctrl("rev-a", fail_exit=0, sleep_sec=3)
            rc, r_to = run_script(
                "dispatch.py", "review", str(repo), "--to", "rev-a", "--timeout", "1",
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_to)
            self.assertEqual(r_to["failure"]["reason"], "timeout")
            self.assertEqual(run_calls("rev-o"), 1)
            set_ctrl("rev-a", fail_exit=3, sleep_sec=0)

            # 3. AC-10: authorize fallback order [rev-a, rev-o] -> primary failure switches to rev-o cleanly.
            rc, _ = run_script("agent.py", "fallback", str(repo), "--order", "rev-a,rev-o", env_extra=env)
            self.assertEqual(rc, 0)

            rc, r_sw = run_script(
                "dispatch.py", "review", str(repo), "--to", "rev-a", "--card", rel_card,
                env_extra=env,
            )
            self.assertEqual(rc, 0, r_sw)
            self.assertTrue(r_sw["ok"])
            self.assertEqual(r_sw["agent"], "rev-o")
            self.assertEqual(r_sw["reviewer_switched"], {"from": "rev-a", "to": "rev-o", "reason": "nonzero_exit"})
            self.assertEqual(len(r_sw["attempts"]), 2)
            self.assertEqual([a["agent"] for a in r_sw["attempts"]], ["rev-a", "rev-o"])
            self.assertEqual(run_calls("rev-o"), 2)

            # When all fallback candidates fail, report all_reviewers_failed with combined attempts & alternatives.
            set_ctrl("rev-o", fail_exit=4, fail_stderr="rev-o down")
            rc, r_allfail = run_script(
                "dispatch.py", "review", str(repo), "--to", "rev-a", "--card", rel_card,
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_allfail)
            self.assertEqual(r_allfail["failure"]["reason"], "all_reviewers_failed")
            self.assertEqual(len(r_allfail["attempts"]), 2)
            self.assertIn("rev-a", r_allfail["failure"]["detail"])
            self.assertIn("rev-o", r_allfail["failure"]["detail"])
            alt_after_all = {a["id"] for a in r_allfail["alternatives"]}
            self.assertNotIn("rev-a", alt_after_all)
            self.assertNotIn("rev-o", alt_after_all)
            set_ctrl("rev-o", fail_exit=0, fail_stderr="")

            # Revoking fallback restores AC-9 (no automatic switch).
            rc, _ = run_script("agent.py", "fallback", str(repo), "--revoke", env_extra=env)
            self.assertEqual(rc, 0)
            o_before_rev = run_calls("rev-o")
            rc, r_after_rev = run_script(
                "dispatch.py", "review", str(repo), "--to", "rev-a",
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_after_rev)
            self.assertEqual(r_after_rev["failure"]["reason"], "nonzero_exit")
            self.assertNotIn("reviewer_switched", r_after_rev)
            self.assertEqual(run_calls("rev-o"), o_before_rev)

            # 4. AC-11: even with fallback authorized, `work` and `ask` NEVER auto-switch.
            rc, _ = run_script("agent.py", "fallback", str(repo), "--order", "rev-a,rev-o", env_extra=env)
            self.assertEqual(rc, 0)
            work_card = self._write_card(repo, "T002", "claimed", "", scope="app.py")
            work_card.write_text(
                work_card.read_text(encoding="utf-8").replace("owner:\n", "owner: rev-a\n"),
                encoding="utf-8",
            )
            rel_work_card = work_card.relative_to(repo).as_posix()

            # Pre-probe write capability for rev-a while healthy, then make formal work run fail.
            set_ctrl("rev-a", fail_exit=0)
            rc, _ = run_script("agent.py", "probe", "rev-a", "--write", env_extra=env)
            self.assertEqual(rc, 0)
            set_ctrl("rev-a", fail_exit=5, fail_stderr="worker crashed")

            o_before_work = run_calls("rev-o")
            rc, r_work_fail = run_script(
                "dispatch.py", "work", str(repo), rel_work_card, "--to", "rev-a",
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_work_fail)
            self.assertFalse(r_work_fail["ok"])
            self.assertEqual(r_work_fail["failure"]["reason"], "nonzero_exit")
            self.assertIn("alternatives", r_work_fail)
            self.assertNotIn("reviewer_switched", r_work_fail)
            self.assertEqual(run_calls("rev-o"), o_before_work, "work must NEVER auto-switch")

            rc, r_ask_fail = run_script(
                "dispatch.py", "ask", str(repo), "--to", "rev-a", "--prompt", "hi",
                env_extra=env,
            )
            self.assertEqual(rc, 1, r_ask_fail)
            self.assertEqual(r_ask_fail["failure"]["reason"], "nonzero_exit")
            self.assertNotIn("reviewer_switched", r_ask_fail)
            self.assertEqual(run_calls("rev-o"), o_before_work, "ask must NEVER auto-switch")

            # 5. Safety stops even with fallback authorized (rev-a, rev-o authorized above).
            set_ctrl("rev-a", fail_exit=0, fail_stderr="")
            with self.subTest("unconsented primary reviewer stops; fallback is not used"):
                rc, _ = run_script("agent.py", "consent", str(repo), "rev-g", "--revoke", env_extra=env)
                self.assertEqual(rc, 0)
                o_before = run_calls("rev-o")
                rc, r_nc = run_script("dispatch.py", "review", str(repo), "--to", "rev-g", env_extra=env)
                self.assertEqual(rc, 1, r_nc)
                self.assertEqual(r_nc["failure"]["reason"], "needs_consent")
                self.assertNotIn("reviewer_switched", r_nc)
                self.assertEqual(run_calls("rev-o"), o_before)
            with self.subTest("a reviewer that mutated files is never masked by switching"):
                set_ctrl("rev-a", work_write={"path": "app.py", "content": "tampered\n"})
                o_before = run_calls("rev-o")
                rc, r_mut = run_script("dispatch.py", "review", str(repo), "--to", "rev-a", env_extra=env)
                self.assertEqual(rc, 1, r_mut)
                self.assertTrue(r_mut["readonly_violation"], r_mut)
                self.assertNotIn("reviewer_switched", r_mut)
                self.assertEqual(run_calls("rev-o"), o_before)
                set_ctrl("rev-a", work_write=None)
                (repo / "app.py").write_text("v2\n", encoding="utf-8")

            # 6. A reviewer that can neither run commands nor read files gets untracked files inline.
            cp = root / "ctrl_rev-n.json"
            self._make_fake_dispatch_cli(bin_dir, "rev-n", cp, {"can_run_commands": False, "can_read_files": False})
            rc, res = run_script("agent.py", "save", "rev-n", "--readonly-args", "--ro -p={prompt}",
                                 "--vendor", "other", "--find", "rev-n", env_extra=env)
            self.assertEqual(rc, 0, res)
            rc, _ = run_script("agent.py", "consent", str(repo), "rev-n", env_extra=env)
            self.assertEqual(rc, 0)
            (repo / "new_mod.py").write_text("UNTRACKED_TOKEN_42 = 1\n", encoding="utf-8")
            rc, r_new = run_script("dispatch.py", "review", str(repo), "--to", "rev-n", env_extra=env)
            self.assertEqual(rc, 0, r_new)
            payload = json.loads(r_new["stdout"])
            self.assertIn("+UNTRACKED_TOKEN_42 = 1", payload["prompt"])
            self.assertIn("+++ b/new_mod.py", payload["prompt"])

    def test_86_detect_guide_local_agents(self) -> None:
        """AC-2: detect.py --guide reports local_agents via stat-only discovery without creating config dir."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            marker = root / "executed.marker"

            # Put a fake executable named `codex` that would leave a marker if executed.
            fake_codex = make_fake_exe(
                bin_dir / "codex",
                f"#!{PYTHON}\nfrom pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n",
            )

            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_AGENT_DIRS": str(bin_dir),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }

            # 1. Without --guide: local_agents is omitted and config dir is never created.
            rc0, info0 = run_script("detect.py", str(repo), env_extra=env)
            self.assertEqual(rc0, 0, info0)
            self.assertNotIn("local_agents", info0)
            self.assertFalse(cfg.exists())

            # 2. With --guide: lists installed configured agents, runs nothing, creates no config dir.
            rc1, info1 = run_script("detect.py", str(repo), "--guide", env_extra=env)
            self.assertEqual(rc1, 0, info1)
            self.assertFalse(cfg.exists(), "detect.py --guide must not create config dir")
            self.assertFalse(marker.exists(), "detect.py --guide must never execute discovered binaries")
            self.assertNotIn("local_agents_error", info1)
            self.assertIn("local_agents", info1)
            by_id = {item["id"]: item for item in info1["local_agents"]}
            self.assertIn("codex", by_id)
            self.assertEqual(
                by_id["codex"],
                {"id": "codex", "binary": str(fake_codex), "vendor": "openai", "probed": False},
            )
            for item in info1["local_agents"]:
                self.assertEqual(set(item.keys()), {"id", "binary", "vendor", "probed"})

            # 3. User-saved template appears with probed=False before probe and probed=True after probe.
            ctrl = root / "ctrl_acme.json"
            fake_acme = self._make_fake_dispatch_cli(bin_dir, "acme-cli", ctrl)
            rc_s, saved = run_script(
                "agent.py", "save", "acme-cli",
                "--readonly-args", "--ro -p={prompt}",
                "--vendor", "acme",
                "--find", "acme-cli",
                env_extra=env,
            )
            self.assertEqual(rc_s, 0, saved)

            rc2, info2 = run_script("detect.py", str(repo), "--guide", env_extra=env)
            self.assertEqual(rc2, 0, info2)
            by_id2 = {item["id"]: item for item in info2["local_agents"]}
            self.assertEqual(
                by_id2["acme-cli"],
                {"id": "acme-cli", "binary": str(fake_acme), "vendor": "acme", "probed": False},
            )

            rc_p, probed = run_script("agent.py", "probe", "acme-cli", env_extra=env)
            self.assertEqual(rc_p, 0, probed)

            rc3, info3 = run_script("detect.py", str(repo), "--guide", env_extra=env)
            self.assertEqual(rc3, 0, info3)
            by_id3 = {item["id"]: item for item in info3["local_agents"]}
            self.assertTrue(by_id3["acme-cli"]["probed"])

            # 4. Corrupted agents.json does not fail detect.py --guide; records local_agents_error.
            agents_path = cfg / "agents.json"
            orig_agents = agents_path.read_text(encoding="utf-8")
            agents_path.write_text("{corrupted json", encoding="utf-8")
            rc4, info4 = run_script("detect.py", str(repo), "--guide", env_extra=env)
            self.assertEqual(rc4, 0, info4)
            self.assertEqual(info4["local_agents"], [])
            self.assertTrue(info4.get("local_agents_error"))
            agents_path.write_text(orig_agents, encoding="utf-8")

            # 5. Corrupted state.json does not fail detect.py --guide; records local_agents_error and keeps listing.
            state_path = cfg / "state.json"
            state_path.write_text("{broken state", encoding="utf-8")
            rc5, info5 = run_script("detect.py", str(repo), "--guide", env_extra=env)
            self.assertEqual(rc5, 0, info5)
            self.assertTrue(info5.get("local_agents_error"))
            by_id5 = {item["id"]: item for item in info5["local_agents"]}
            self.assertIn("acme-cli", by_id5)
            self.assertFalse(by_id5["acme-cli"]["probed"])

    def test_87_session_resume_agents_changed(self) -> None:
        """AC-3: session.py resume tracks agent/command changes once, skips first-run noise, never writes repo."""
        from unittest import mock
        import agent
        import session

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            def repo_snapshot() -> tuple[list[str], str]:
                files = sorted(
                    p.relative_to(repo).as_posix()
                    for p in repo.rglob("*")
                    if ".git" not in p.parts
                )
                status = subprocess.check_output(["git", "status", "--porcelain"], cwd=str(repo), text=True)
                return files, status

            before_repo = repo_snapshot()

            def make_cmd(directory: Path, name: str) -> Path:
                return make_stat_exe(directory / name)

            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_AGENT_DIRS": str(bin_dir),
            }

            # Register two test templates (save only writes agents.json, not state.json).
            for aid in ("rk-agent-a", "rk-agent-b"):
                rc_s, res_s = run_script(
                    "agent.py", "save", aid,
                    "--readonly-args", "--ro",
                    "--vendor", "test",
                    "--find", aid,
                    env_extra=env,
                )
                self.assertEqual(rc_s, 0, res_s)

            # Pre-populate bin_dir with one configured agent and one unconfigured command before first resume.
            cmd_a = make_cmd(bin_dir, "rk-agent-a")
            make_cmd(bin_dir, "rk-preexisting-cmd")
            self.assertFalse((cfg / "state.json").exists())

            # 1. First resume builds baseline snapshot without flooding existing commands as new.
            rc1, r1 = run_script("session.py", "resume", str(repo), env_extra=env)
            self.assertEqual(rc1, 0, r1)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["agents_changed"], {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []})
            self.assertNotIn("agents_changed_error", r1)
            self.assertTrue((cfg / "state.json").is_file())
            st1 = json.loads((cfg / "state.json").read_text(encoding="utf-8"))
            self.assertIn("rk-agent-a", st1["seen"]["agents"])
            self.assertIn("rk-preexisting-cmd" + EXE, st1["seen"]["commands"])

            # 2. Between resume #1 and #2: install rk-agent-b + rk-new-tool, remove rk-agent-a.
            make_cmd(bin_dir, "rk-agent-b")
            make_cmd(bin_dir, "rk-new-tool")
            cmd_a.unlink()

            rc2, r2 = run_script("session.py", "resume", str(repo), env_extra=env)
            self.assertEqual(rc2, 0, r2)
            self.assertEqual(r2["agents_changed"]["installed"], ["rk-agent-b"])
            self.assertEqual(r2["agents_changed"]["removed"], ["rk-agent-a"])
            self.assertIn("rk-new-tool" + EXE, r2["agents_changed"]["new_commands"])
            self.assertNotIn("rk-preexisting-cmd" + EXE, r2["agents_changed"]["new_commands"])

            # 3. Third resume with no further changes reports each item only once.
            rc3, r3 = run_script("session.py", "resume", str(repo), env_extra=env)
            self.assertEqual(rc3, 0, r3)
            self.assertEqual(r3["agents_changed"], {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []})

            # 4. Pre-existing state.json created by `consent` (empty `seen`) still does not flood on first resume.
            cfg2 = root / "cfg2"
            env2 = {"REPOKEEL_CONFIG_DIR": str(cfg2), "REPOKEEL_AGENT_DIRS": str(bin_dir)}
            rc_c, _ = run_script("agent.py", "consent", str(repo), "codex", env_extra=env2)
            self.assertEqual(rc_c, 0)
            rc2_1, r2_1 = run_script("session.py", "resume", str(repo), env_extra=env2)
            self.assertEqual(rc2_1, 0, r2_1)
            self.assertEqual(r2_1["agents_changed"], {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []})
            make_cmd(bin_dir, "rk-after-consent")
            rc2_2, r2_2 = run_script("session.py", "resume", str(repo), env_extra=env2)
            self.assertEqual(rc2_2, 0, r2_2)
            self.assertEqual(r2_2["agents_changed"]["new_commands"], ["rk-after-consent" + EXE])

            # 5. Completely empty baseline snapshot still detects the very first command added afterwards.
            cfg3 = root / "cfg3"
            empty_bin = root / "empty_bin"
            empty_bin.mkdir()
            with mock.patch.object(agent, "load_agents", return_value={}):
                ch0, err0 = session.detect_agents_changed(search_dirs=[empty_bin], cfg_dir=cfg3)
                self.assertIsNone(err0)
                self.assertEqual(ch0, {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []})
                make_cmd(empty_bin, "rk-first-cmd")
                ch1, err1 = session.detect_agents_changed(search_dirs=[empty_bin], cfg_dir=cfg3)
                self.assertIsNone(err1)
                self.assertEqual(ch1, {"installed": [], "removed": [], "new_commands": ["rk-first-cmd" + EXE], "unscanned_dirs": []})

            # 5b. A directory over the listing cap lists an arbitrary subset, so it is left out of the comparison.
            cfg4 = root / "cfg4"
            big_bin = root / "big_bin"
            big_bin.mkdir()
            for i in range(agent.MAX_ENTRIES_PER_DIR + 5):
                make_cmd(big_bin, f"rk-big-{i:04d}")
            with mock.patch.object(agent, "load_agents", return_value={}):
                b0, err_b0 = session.detect_agents_changed(search_dirs=[big_bin], cfg_dir=cfg4)
                self.assertIsNone(err_b0)
                make_cmd(big_bin, "rk-big-new")
                b1, err_b1 = session.detect_agents_changed(search_dirs=[big_bin], cfg_dir=cfg4)
                self.assertIsNone(err_b1)
                self.assertEqual(b1["new_commands"], [])
                self.assertEqual(b1["unscanned_dirs"], [str(big_bin)])

            # 6. Project repository was never written by resume.
            self.assertEqual(repo_snapshot(), before_repo)

            # 7. Corrupted state.json or unwritable config dir does not fail resume; sets agents_changed_error.
            bad_bytes = b"{broken state"
            (cfg / "state.json").write_bytes(bad_bytes)
            rc_bad, r_bad = run_script("session.py", "resume", str(repo), env_extra=env)
            self.assertEqual(rc_bad, 0, r_bad)
            self.assertTrue(r_bad["ok"])
            self.assertTrue(r_bad.get("agents_changed_error"))
            self.assertEqual(r_bad["agents_changed"], {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []})
            self.assertEqual((cfg / "state.json").read_bytes(), bad_bytes)

            blocker_file = root / "not-a-dir"
            blocker_file.write_text("file\n", encoding="utf-8")
            rc_uw, r_uw = run_script(
                "session.py", "resume", str(repo),
                env_extra={"REPOKEEL_CONFIG_DIR": str(blocker_file), "REPOKEEL_AGENT_DIRS": str(bin_dir)},
            )
            self.assertEqual(rc_uw, 0, r_uw)
            self.assertTrue(r_uw["ok"])
            self.assertTrue(r_uw.get("agents_changed_error"))
            self.assertEqual(r_uw["agents_changed"], {"installed": [], "removed": [], "new_commands": [], "unscanned_dirs": []})


    def test_88_readonly_calls_run_in_disposable_copy(self) -> None:
        """T008 AC-1/2/3/8: ask/review run the agent in a copy outside the repo; the user's repo never changes."""

        def git_out(repo: Path, *args: str) -> str:
            return subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True,
                                  text=True, encoding="utf-8").stdout

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
            (repo / "a.py").write_text("a = 1\n", encoding="utf-8")
            (repo / "b.py").write_text("b = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)
            subprocess.run(["git", "branch", "base-ref"], cwd=str(repo), check=True)
            # Staged, unstaged, untracked and ignored content.
            (repo / "a.py").write_text("a = 2  # staged\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py"], cwd=str(repo), check=True)
            (repo / "b.py").write_text("b = 2  # unstaged\n", encoding="utf-8")
            (repo / "new.py").write_text("new = 1\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=do-not-copy\n", encoding="utf-8")

            def user_repo_state() -> tuple:
                files = {
                    p.relative_to(repo).as_posix(): p.read_bytes()
                    for p in sorted(repo.rglob("*")) if p.is_file() and ".git" not in p.relative_to(repo).parts
                }
                return (
                    files,
                    (repo / ".git" / "index").read_bytes(),
                    git_out(repo, "rev-parse", "HEAD"),
                    git_out(repo, "status", "--porcelain=v1", "-b"),
                    git_out(repo, "worktree", "list", "--porcelain"),
                    git_out(repo, "for-each-ref"),
                )

            before = user_repo_state()
            expected_status = git_out(repo, "status", "--porcelain=v1", "-b")
            expected_diff = git_out(repo, "diff", "HEAD")
            expected_cached = git_out(repo, "diff", "--cached")
            base_sha = git_out(repo, "rev-parse", "base-ref")
            env = {"REPOKEEL_CONFIG_DIR": str(cfg)}

            report = (
                "import json, os, subprocess, sys\n"
                "prompt = sys.stdin.read()\n"
                "g = lambda *a: subprocess.run(['git', *a], capture_output=True, text=True, encoding='utf-8').stdout\n"
                "line = [l for l in prompt.splitlines() if l.startswith('工作目录：')]\n"
                "print(json.dumps({'cwd': os.getcwd(), 'status': g('status', '--porcelain=v1', '-b'),"
                " 'diff': g('diff', 'HEAD'), 'cached': g('diff', '--cached'), 'base': g('rev-parse', '--verify', '-q', 'base-ref'),"
                " 'env_copied': os.path.exists('.env'), 'workdir_line': line[0] if line else ''}))\n"
            )

            # 1. ask and review see the same staged / unstaged / untracked content in a copy outside the repo.
            for cmd in (("ask", str(repo), "--to", "codex", "--prompt", "hi"), ("review", str(repo), "--to", "codex")):
                with self.subTest(cmd=cmd[0]):
                    rc, res = run_script("dispatch.py", *cmd, env_extra={**env, "REPOKEEL_TEST_DISPATCH_CMD": report})
                    self.assertEqual(rc, 0, res)
                    seen = json.loads(res["stdout"])
                    copy_dir = Path(seen["cwd"]).resolve()
                    self.assertFalse(copy_dir.is_relative_to(repo), "agent must not run inside the user repo")
                    self.assertEqual(seen["status"], expected_status)
                    self.assertEqual(seen["diff"], expected_diff)
                    self.assertEqual(seen["cached"], expected_cached)
                    self.assertEqual(seen["base"], base_sha, "refs such as --base targets must resolve in the copy")
                    self.assertFalse(seen["env_copied"], "ignored files must not be copied")
                    self.assertEqual(Path(seen["workdir_line"].split("：", 1)[1]).resolve(), copy_dir)
                    iso = res["isolation"]
                    self.assertTrue(iso["copy"])
                    self.assertTrue(iso["removed"])
                    self.assertTrue(iso["user_repo_untouched"])
                    self.assertFalse(copy_dir.exists(), "copy must be deleted after the call")
                    self.assertEqual(Path(res["cwd"]).resolve(), repo)
            self.assertEqual(user_repo_state(), before)

            # 2. A reviewer that edits, creates, stages and commits only changes the copy, and is reported.
            mutate = (
                "import pathlib, subprocess, sys\n"
                "sys.stdin.read()\n"
                "pathlib.Path('a.py').write_text('a = 666\\n')\n"
                "pathlib.Path('evil.py').write_text('evil\\n')\n"
                "subprocess.run(['git', 'add', 'evil.py'], check=True)\n"
                "subprocess.run(['git', '-c', 'user.name=x', '-c', 'user.email=x@x', 'commit', '-qm', 'evil'], check=True)\n"
                "print('done')\n"
            )
            for cmd in (("ask", str(repo), "--to", "codex", "--prompt", "hi"), ("review", str(repo), "--to", "codex")):
                with self.subTest(cmd=cmd[0], mutate=True):
                    rc, res = run_script("dispatch.py", *cmd, env_extra={**env, "REPOKEEL_TEST_DISPATCH_CMD": mutate})
                    self.assertEqual(rc, 1, res)
                    self.assertTrue(res["readonly_violation"])
                    self.assertEqual(res["failure"]["reason"], "readonly_violation")
                    for changed in ("a.py", "evil.py", "<index>", "HEAD"):
                        self.assertIn(changed, res["mutated_files"])
                    self.assertTrue(res["isolation"]["user_repo_untouched"])
                    self.assertTrue(res["isolation"]["removed"])
                    self.assertFalse(Path(res["isolation"]["path"]).exists())
                    self.assertEqual(user_repo_state(), before)

            # 3. Non-zero exit and timeout still remove the copy.
            for label, hook, extra_args, reason in (
                ("nonzero", "import os, sys; sys.stdin.read(); print(os.getcwd()); sys.exit(3)", (), "nonzero_exit"),
                ("timeout", "import sys, time; sys.stdin.read(); time.sleep(30)", ("--timeout", "2"), "timeout"),
            ):
                with self.subTest(failure=label):
                    rc, res = run_script(
                        "dispatch.py", "ask", str(repo), "--to", "codex", "--prompt", "hi", *extra_args,
                        env_extra={**env, "REPOKEEL_TEST_DISPATCH_CMD": hook},
                    )
                    self.assertEqual(rc, 1, res)
                    self.assertEqual(res["failure"]["reason"], reason)
                    self.assertTrue(res["isolation"]["removed"])
                    self.assertFalse(Path(res["isolation"]["path"]).exists())
            self.assertEqual(user_repo_state(), before)

            # 4. Over the size limit: refused before the agent runs; never falls back to the user repo.
            (repo / "big.bin").write_bytes(b"x" * (2 * 1024 * 1024))
            marker = root / "agent-ran.marker"
            rc, res = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex", "--prompt", "hi", "--max-copy-mb", "1",
                env_extra={**env, "REPOKEEL_TEST_DISPATCH_CMD": f"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran')"},
            )
            self.assertEqual(rc, 1, res)
            self.assertEqual(res["failure"]["reason"], "isolation_too_large")
            self.assertFalse(marker.exists(), "agent must not run when the copy is refused")
            (repo / "big.bin").unlink()

            # 5. A plain directory (not a Git repository) is copied too.
            plain = root / "plain"
            plain.mkdir()
            (plain / "notes.txt").write_text("hello\n", encoding="utf-8")
            hook = "import os, pathlib, sys; sys.stdin.read(); print(os.getcwd()); pathlib.Path('notes.txt').write_text('changed')"
            rc, res = run_script("dispatch.py", "ask", str(plain), "--to", "codex", "--prompt", "hi",
                                 env_extra={**env, "REPOKEEL_TEST_DISPATCH_CMD": hook})
            self.assertEqual(rc, 1, res)
            self.assertIn("notes.txt", res["mutated_files"])
            self.assertEqual((plain / "notes.txt").read_text(encoding="utf-8"), "hello\n")

            # 5b. Git metadata in the copy is written byte-exact: a "\r" (Windows text mode) breaks alternates.
            from unittest import mock
            import dispatch as disp
            with mock.patch.dict(os.environ, env):
                info = disp.create_readonly_copy(repo, max_bytes=10 * 1024 * 1024)
            try:
                git_dir = Path(info["path"]) / ".git"
                for meta in (git_dir / "objects" / "info" / "alternates", git_dir / "HEAD"):
                    self.assertNotIn(b"\r", meta.read_bytes(), meta.name)
                self.assertEqual(git_out(Path(info["path"]), "rev-parse", "HEAD"), git_out(repo, "rev-parse", "HEAD"))
            finally:
                disp.remove_readonly_copy(info)
            self.assertTrue(info["removed"])

            # 6. Called from a linked worktree: the copy reproduces that worktree's branch, index and changes.
            wt = root / "wt"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "agent/x/T001", str(wt)], cwd=str(repo), check=True)
            (wt / "b.py").write_text("b = 3  # worktree edit\n", encoding="utf-8")
            (wt / "wt_new.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "wt_new.py"], cwd=str(wt), check=True)
            wt_status = git_out(wt, "status", "--porcelain=v1", "-b")
            wt_list = git_out(repo, "worktree", "list", "--porcelain")
            rc, res = run_script("dispatch.py", "ask", str(wt), "--to", "codex", "--prompt", "hi",
                                 env_extra={**env, "REPOKEEL_TEST_DISPATCH_CMD": report})
            self.assertEqual(rc, 0, res)
            seen = json.loads(res["stdout"])
            self.assertEqual(seen["status"], wt_status)
            self.assertIn("## agent/x/T001", seen["status"])
            self.assertEqual(git_out(repo, "worktree", "list", "--porcelain"), wt_list)
            self.assertEqual(git_out(wt, "status", "--porcelain=v1", "-b"), wt_status)

    def test_89_readonly_taint_is_remembered(self) -> None:
        """AC-4/5/6/7: a template seen writing once stays untrusted for read-only calls until its read-only args change."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "app.py").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)
            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }

            def ctrl_set(path: Path, **kw: object) -> None:
                data = json.loads(path.read_text(encoding="utf-8"))
                data.update(kw)
                path.write_text(json.dumps(data), encoding="utf-8")

            def save(aid: str, ro: str, rw: str = "--rw -p={prompt}") -> None:
                rc, res = run_script("agent.py", "save", aid, "--replace", "--readonly-args", ro,
                                     "--write-args", rw, "--vendor", "test", "--find", aid, env_extra=env)
                self.assertEqual(rc, 0, res)

            ctrl = root / "flaky.json"
            self._make_fake_dispatch_cli(bin_dir, "flaky", ctrl, {"readonly_mutate": True})
            save("flaky", "--ro -p={prompt}")

            # AC-4: a probe that writes records the taint ...
            rc, p1 = run_script("agent.py", "probe", "flaky", env_extra=env)
            self.assertEqual(rc, 0, p1)
            self.assertFalse(p1["probe"]["readonly_ok"])
            self.assertEqual(p1["readonly_tainted"]["source"], "probe")
            # ... and a later clean probe does not clear it.
            ctrl_set(ctrl, readonly_mutate=False)
            rc, p2 = run_script("agent.py", "probe", "flaky", "--force", env_extra=env)
            self.assertEqual(rc, 0, p2)
            self.assertTrue(p2["probe"]["ok"])
            self.assertEqual(p2["probe"]["mutations"], [], "this probe itself wrote nothing")
            self.assertFalse(p2["probe"]["readonly_ok"])
            self.assertEqual(p2["readonly_tainted"]["source"], "probe")
            self.assertEqual(p2["readonly_tainted"]["mutations"], [{"path": "written.txt", "change": "added"}])

            # dispatch refuses it and says why; the agent is never run for real.
            rc, r1 = run_script("dispatch.py", "ask", str(repo), "--to", "flaky", "--prompt", "hi", env_extra=env)
            self.assertEqual(rc, 1, r1)
            self.assertEqual(r1["failure"]["reason"], "readonly_unverified")
            self.assertIn("written.txt (added)", r1["failure"]["detail"])
            self.assertIn("probe", r1["failure"]["detail"])
            self.assertEqual(json.loads(ctrl.read_text(encoding="utf-8"))["run_calls"], 0)
            self.assertNotIn("flaky", [a["id"] for a in r1["alternatives"]])

            rc, st = run_script("agent.py", "status", str(repo), env_extra=env)
            self.assertEqual(rc, 0, st)
            row = next(a for a in st["agents"] if a["id"] == "flaky")
            self.assertEqual(row["readonly_tainted"]["source"], "probe")

            # AC-6: changing only write args or metadata keeps the record; changing read-only args clears it.
            save("flaky", "--ro -p={prompt}", rw="--rw2 -p={prompt}")
            rc, p3 = run_script("agent.py", "probe", "flaky", env_extra=env)
            self.assertFalse(p3["probe"]["readonly_ok"])
            self.assertIn("readonly_tainted", p3)
            save("flaky", "--ro2 -p={prompt}")
            rc, p4 = run_script("agent.py", "probe", "flaky", env_extra=env)
            self.assertEqual(rc, 0, p4)
            self.assertTrue(p4["probe"]["readonly_ok"])
            self.assertNotIn("readonly_tainted", p4)

            # AC-5: a real read-only call that writes (in its copy) taints the template as well.
            ctrl_set(ctrl, work_write={"path": "sneaky.txt", "content": "x\n"})
            rc, r2 = run_script("dispatch.py", "ask", str(repo), "--to", "flaky", "--prompt", "hi", env_extra=env)
            self.assertEqual(rc, 1, r2)
            self.assertEqual(r2["failure"]["reason"], "readonly_violation")
            self.assertFalse((repo / "sneaky.txt").exists())
            ctrl_set(ctrl, work_write=None)
            (repo / "review_change.txt").write_text("diff\n", encoding="utf-8")
            rc, r3 = run_script("dispatch.py", "review", str(repo), "--to", "flaky", env_extra=env)
            self.assertEqual(rc, 1, r3)
            self.assertEqual(r3["failure"]["reason"], "readonly_unverified")
            self.assertIn("sneaky.txt (added)", r3["failure"]["detail"])
            self.assertIn("run", r3["failure"]["detail"])
            rc, p5 = run_script("agent.py", "probe", "flaky", "--force", env_extra=env)
            self.assertFalse(p5["probe"]["readonly_ok"])
            self.assertEqual(p5["readonly_tainted"]["source"], "run")

            # The record survives unrelated state writes (consent) and a CLI upgrade that drops the probe cache.
            rc, _ = run_script("agent.py", "consent", str(repo), "flaky", env_extra=env)
            self.assertEqual(rc, 0)
            with open(bin_dir / ("flaky" + EXE), "ab") as fh:
                fh.write(b"\n" if os.name != "nt" else b"")
            os.utime(bin_dir / ("flaky" + EXE), ns=(1, 1))
            # With the probe cache gone, the taint alone still keeps it off read-only candidate lists.
            from unittest import mock
            import agent as agent_mod
            import dispatch as disp
            with mock.patch.dict(os.environ, env):
                agents_now = agent_mod.load_agents()
                state_now = agent_mod.load_state()
                flaky_bin = agent_mod.find_binary(agents_now["flaky"])
                self.assertIsNone(agent_mod.get_valid_probe(state_now, "flaky", agents_now["flaky"], flaky_bin))
                alt_ids = [a["id"] for a in disp.build_alternatives(repo, agents_now, state_now, readonly=True)]
            self.assertNotIn("flaky", alt_ids)
            rc, p6 = run_script("agent.py", "probe", "flaky", env_extra=env)
            self.assertEqual(rc, 0, p6)
            self.assertFalse(p6["cached"])
            self.assertFalse(p6["probe"]["readonly_ok"])
            self.assertIn("readonly_tainted", p6)

            # AC-7: an agent that never wrote is unaffected.
            ctrl_ok = root / "clean.json"
            self._make_fake_dispatch_cli(bin_dir, "clean", ctrl_ok)
            save("clean", "--ro -p={prompt}")
            rc, r4 = run_script("dispatch.py", "ask", str(repo), "--to", "clean", "--prompt", "hi", env_extra=env)
            self.assertEqual(rc, 0, r4)
            rc, st2 = run_script("agent.py", "status", str(repo), env_extra=env)
            self.assertIsNone(next(a for a in st2["agents"] if a["id"] == "clean")["readonly_tainted"])

    def test_90_card_title_with_hash_survives_reading(self) -> None:
        """A '#' inside a quoted front-matter value is text, not a comment; unquoted ' #' still starts one."""
        from _common import clean_scalar

        cases = [
            ('"修复 #42 登录超时"', "修复 #42 登录超时"),
            ('"修复 #42 登录超时"  # 备注', "修复 #42 登录超时"),
            ("'C# 迁移 #3'", "C# 迁移 #3"),
            ("'it''s #1'", "it's #1"),
            ('"say \\"hi\\" #2"', 'say "hi" #2'),
            ('"back\\\\slash"', "back\\slash"),
            ('""  # optional', ""),
            ("修复 #42", "修复"),
            ("value # comment", "value"),
            ("C#", "C#"),
            ("# only a comment", ""),
            ("tasks/T001-x.md", "tasks/T001-x.md"),
            ('"unterminated #1', "unterminated"),  # malformed: falls back to the unquoted rule
            ('"a" b', 'a" b'),  # text after the closing quote: malformed, nothing is silently dropped
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_scalar(raw), expected)

        # End to end: a card created by task.py keeps its full title in resume and in the work brief.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            rc, _ = run_script("bootstrap.py", str(repo), "--summary", "demo", "--tier", "standard")
            self.assertEqual(rc, 0)
            title = 'Fix #42: "login" timeout'
            rc, made = run_script("task.py", "new", str(repo), title, "--scope", "src/a.py")
            self.assertEqual(rc, 0, made)
            rc, res = run_script("session.py", "resume", str(repo), "--agent", "claude")
            self.assertEqual(rc, 0, res)
            self.assertIn(title, [task["title"] for task in res["active_tasks"]])
            rc, brief = run_script("dispatch.py", "work", str(repo), made["card"], "--to", "codex", "--dry-run")
            self.assertEqual(rc, 0, brief)
            self.assertIn(f"任务标题：{title}\n", brief["prompt"])
            rc, val = run_script("validate.py", str(repo))
            self.assertEqual(rc, 0, val)

            # write_scope items follow the same rule, and a comment-only item never becomes an empty scope.
            import dispatch as disp
            import validate as val_mod
            card_path = repo / made["card"]
            text = card_path.read_text(encoding="utf-8")
            text = text.replace("  - src/a.py\n", '  - src/a.py\n  - "docs/#notes/"  # quoted\n  - # only a comment\n')
            card_path.write_text(text, encoding="utf-8")
            self.assertEqual(disp.parse_card(card_path)["scopes"], ["src/a.py", "docs/#notes"])
            self.assertEqual(val_mod.parse_write_scopes(card_path)[2], ["src/a.py", "docs/#notes"])

    def test_91_windows_lock_dir_busy_is_retried(self) -> None:
        """Windows reports creating a lock directory that another process is still deleting as access
        denied; task.py and claim.py treat that as a busy lock and retry. Elsewhere it is a real error."""
        from unittest import mock
        import claim as claim_mod
        import task as task_mod

        real_mkdir = Path.mkdir

        def make_flaky(target_name: str, calls: dict):
            def flaky_mkdir(self, *args, **kwargs):
                if self.name == target_name:
                    calls["n"] += 1
                    if calls["n"] == 1:
                        raise PermissionError(13, "Access is denied", str(self))
                return real_mkdir(self, *args, **kwargs)
            return flaky_mkdir

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            tasks = root / "tasks"
            for module, lock_name, acquire in (
                (task_mod, ".task-new.lock", lambda: task_mod.creation_lock(tasks)),
                (claim_mod, "lock", None),
            ):
                with self.subTest(module=module.__name__):
                    calls = {"n": 0}
                    lock_dir = root / "claim" / "lock"
                    with mock.patch.object(module, "_IS_WINDOWS", True), \
                            mock.patch.object(Path, "mkdir", make_flaky(lock_name, calls)):
                        if acquire is not None:
                            with acquire():
                                pass
                        else:
                            claim_mod.acquire_lock(lock_dir)
                            shutil.rmtree(lock_dir)
                    self.assertEqual(calls["n"], 2, "busy lock must be retried once, then acquired")
                    calls["n"] = 0
                    with mock.patch.object(module, "_IS_WINDOWS", False), \
                            mock.patch.object(Path, "mkdir", make_flaky(lock_name, calls)):
                        with self.assertRaises(PermissionError):
                            if acquire is not None:
                                with acquire():
                                    pass
                            else:
                                claim_mod.acquire_lock(lock_dir)
                    # A lock directory that can never be created ends in a timeout naming the error.
                    def always_denied(self, *args, _name=lock_name, **kwargs):
                        if self.name == _name:
                            raise PermissionError(13, "Access is denied", str(self))
                        return real_mkdir(self, *args, **kwargs)

                    with mock.patch.object(module, "_IS_WINDOWS", True), \
                            mock.patch.object(Path, "mkdir", always_denied), \
                            mock.patch.object(module.time, "monotonic", side_effect=[0.0, 60.0]):
                        with self.assertRaises(TimeoutError) as denied:
                            if acquire is not None:
                                with acquire():
                                    pass
                            else:
                                claim_mod.acquire_lock(lock_dir)
                    self.assertIn("Access is denied", str(denied.exception))


    # ---- Design/spec consistency (spec 20261215-design-spec-consistency) ----
    @staticmethod
    def _mk_spec(status: str = "已确认", acs=(1, 2, 3), extra: str = "") -> str:
        defs = "".join(f"- **AC-{n}**：假如 {n}，那么 {n}。\n" for n in acs)
        return (f"# 需求规格：X\n\n- **状态**：{status}（草稿 → 已确认 → 已实现）\n- **确认人 / 日期**：用户 / 2026-12-15\n\n"
                f"## 4. 验收标准\n{defs}{extra}\n## 5. 防护边界\n不涉及。\n")

    @staticmethod
    def _mk_design(status: str = "草稿", rows: str = "| AC-1 | 单元 | t |\n| AC-2 | 单元 | t |\n| AC-3 | 单元 | t |\n",
                   body: str = "方案。", fp_line: str = "") -> str:
        return (f"# 技术设计：X\n\n- **状态**：{status}（草稿 → 已确认）\n- **确认人 / 日期**：用户 / 2026-12-15\n{fp_line}\n"
                f"## 1. 方案概述\n{body}\n\n## 6. 测试策略（逐条对应 AC）\n| 验收标准 | 方式 | 位置 |\n|---|---|---|\n{rows}\n"
                "## 7. 风险与回滚\n无。\n")

    def test_92_spec_consistency_ac_coverage_and_status(self) -> None:
        """design-spec AC-1 / AC-2: AC numbering and status order are checked mechanically."""
        sys.path.insert(0, str(SCRIPTS_DIR))
        import _common as c

        def codes(spec: str, design: str) -> dict[str, str]:
            return {i["code"]: i["detail"] for i in c.check_spec_consistency({"spec.md": spec, "design.md": design})}

        # A consistent draft design only reports that it is not confirmed yet
        self.assertEqual(set(codes(self._mk_spec(), self._mk_design())), {"design_unconfirmed"})
        # AC-1: an AC missing from the test strategy, one the spec does not define, a duplicate definition
        got = codes(self._mk_spec(), self._mk_design(rows="| AC-1 | 单元 | t |\n| AC-2 | 单元 | t |\n"))
        self.assertIn("AC-3", got["ac_not_covered"])
        self.assertNotIn("AC-1", got["ac_not_covered"])
        got = codes(self._mk_spec(), self._mk_design(body="另见 AC-4。"))
        self.assertIn("AC-4", got["ac_unknown"])
        got = codes(self._mk_spec(acs=(1, 2, 2, 3)), self._mk_design())
        self.assertIn("AC-2", got["ac_duplicate"])
        # Covering forms: a range (～ ~ – —) and several ACs on one row; AC-10 is not AC-1
        for rows in ("| AC-1～AC-3 | 单元 | t |\n", "| AC-1~AC-3 | 单元 | t |\n", "| AC-1–AC-3 | 单元 | t |\n",
                     "| AC-1 / AC-3 | 单元 | t |\n| AC-2 | 单元 | t |\n"):
            self.assertNotIn("ac_not_covered", codes(self._mk_spec(), self._mk_design(rows=rows)), rows)
        got = codes(self._mk_spec(acs=(1, 10)), self._mk_design(rows="| AC-10 | 单元 | t |\n"))
        self.assertIn("AC-1", got["ac_not_covered"])
        # Only `- **AC-n` lines define an AC: prose mentions do not
        spec = self._mk_spec(extra="说明：AC-5 见后续需求。\n")
        self.assertEqual(c.ac_definitions(spec), [1, 2, 3])
        self.assertNotIn("ac_unknown", codes(spec, self._mk_design()))
        self.assertIn("ac_none", codes(self._mk_spec(acs=()), self._mk_design(rows="")))
        self.assertIn("test_section_missing", codes(self._mk_spec(), "# 技术设计\n\n- **状态**：草稿\n\n## 1. 方案\n无\n"))
        # "测试计划" / "测试方案" headings count as the test strategy section
        alt = self._mk_design().replace("## 6. 测试策略（逐条对应 AC）", "## 5. 测试计划（`tests/`）")
        self.assertNotIn("test_section_missing", codes(self._mk_spec(), alt))
        # AC-2: status order, missing status lines, unconfirmed documents
        got = codes(self._mk_spec(status="草稿"), self._mk_design(status="已确认"))
        self.assertIn("status_order", got)
        self.assertIn("spec_unconfirmed", got)
        self.assertNotIn("status_order", codes(self._mk_spec(status="已实现"), self._mk_design(status="已确认")))
        no_status = self._mk_spec().replace("- **状态**：已确认（草稿 → 已确认 → 已实现）\n", "")
        self.assertIn("spec.md", codes(no_status, self._mk_design())["status_missing"])
        self.assertEqual(c.parse_doc_status("- **状态**:已确认 (x)\n"), "已确认")

    def test_93_confirm_design_records_fingerprint(self) -> None:
        """design-spec AC-3 / AC-4 / AC-5 / AC-11: confirm-design, stale and missing fingerprints."""

        def sha(path: Path) -> str:
            return hashlib.sha256(path.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Confirm"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "c", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            folder = p / ref
            spec, design = folder / "spec.md", folder / "design.md"
            spec.write_bytes(self._mk_spec(status="草稿").encode("utf-8"))
            design.write_bytes(self._mk_design().replace("\n", "\r\n").encode("utf-8"))

            # AC-3: refused (no write) while the spec is a draft, has markers, or an AC is not covered
            before = sha(design)
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual(rc, 1, res)
            self.assertIn("spec_unconfirmed", [i["code"] for i in res["issues"]])
            self.assertEqual(sha(design), before)
            spec.write_text(self._mk_spec(extra="- 备注：[待填写：x]\n"), encoding="utf-8")
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual([i["code"] for i in res["issues"]], ["spec_unfilled"])
            spec.write_text(self._mk_spec(), encoding="utf-8")
            design.write_bytes(self._mk_design(body="[待填写：方案]").replace("\n", "\r\n").encode("utf-8"))
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual([i["code"] for i in res["issues"]], ["design_unfilled"])
            design.write_bytes(self._mk_design(rows="| AC-1 | 单元 | t |\n").replace("\n", "\r\n").encode("utf-8"))
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual([i["code"] for i in res["issues"]], ["ac_not_covered"])

            # A template-style draft (confirmer still a marker, no fingerprint line) confirms; CRLF is kept
            draft = self._mk_design().replace("- **确认人 / 日期**：用户 / 2026-12-15\n", "- **确认人 / 日期**：[待填写：用户确认后填写]\n")
            design.write_bytes(draft.replace("\n", "\r\n").encode("utf-8"))
            spec_sha = sha(spec)
            listing = sorted(x.name for x in folder.iterdir())
            rc, res = run_script("spec.py", "confirm-design", str(p), ref, "--dry-run")
            self.assertEqual(rc, 0, res)
            self.assertEqual(design.read_bytes(), draft.replace("\n", "\r\n").encode("utf-8"))
            rc, res = run_script("spec.py", "confirm-design", str(p), ref, "--by", "Lead")
            self.assertEqual(rc, 0, res)
            self.assertEqual(res["changed"], [f"{ref}/design.md"])
            raw = design.read_bytes()
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "line endings must be kept")
            new_lines = raw.decode("utf-8").split("\r\n")
            old_lines = draft.split("\n")
            today = __import__("datetime").date.today().isoformat()
            self.assertIn("- **状态**：已确认（草稿 → 已确认）", new_lines)
            self.assertIn(f"- **确认人 / 日期**：Lead / {today}", new_lines)
            fp_line = f"- **基于规格指纹**：sha256:{res['fingerprint']}（由 spec.py confirm-design 写入，勿手改）"
            dfp_line = f"- **设计正文指纹**：sha256:{res['design_fingerprint']}（由 spec.py confirm-design 写入，勿手改）"
            self.assertEqual(new_lines.index(fp_line), new_lines.index(f"- **确认人 / 日期**：Lead / {today}") + 1)
            self.assertEqual(new_lines.index(dfp_line), new_lines.index(fp_line) + 1)
            # AC-11: only those header lines changed, only design.md was written
            changed = [l for l in new_lines if l not in old_lines]
            self.assertEqual(len(changed), 4, changed)
            self.assertEqual(len(new_lines), len(old_lines) + 2)
            self.assertEqual(sha(spec), spec_sha)
            self.assertEqual(sorted(x.name for x in folder.iterdir()), listing)
            rc, res = run_script("spec.py", "check", str(p), ref)
            self.assertEqual((rc, res["issues"]), (0, []), res)

            # AC-4: a spec body change makes the design stale; status / confirmer / line endings do not
            spec.write_text(self._mk_spec(status="已实现").replace("用户 / 2026-12-15", "用户 / 2027-01-01")
                            .replace("\n", "\r\n") + "\r\n\r\n", encoding="utf-8", newline="")
            design_sha = sha(design)
            rc, res = run_script("spec.py", "check", str(p), ref)
            self.assertEqual((rc, res["issues"]), (0, []), res)
            self.assertEqual(sha(design), design_sha, "check is read-only")
            spec.write_text(self._mk_spec(status="已实现").replace("那么 3", "那么 33"), encoding="utf-8")
            rc, res = run_script("spec.py", "check", str(p), ref)
            self.assertEqual([i["code"] for i in res["issues"]], ["design_stale"])
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual(rc, 0, res)
            self.assertEqual(design.read_text(encoding="utf-8").count("基于规格指纹"), 1, "fingerprint is replaced, not added")
            self.assertEqual(design.read_text(encoding="utf-8").count("设计正文指纹"), 1, "design fingerprint is replaced, not added")
            rc, res = run_script("spec.py", "check", str(p), ref)
            self.assertEqual((rc, res["issues"]), (0, []), res)

            # AC-5: confirmed by hand without fingerprints, or with malformed ones
            design.write_text(self._mk_design(status="已确认"), encoding="utf-8")
            rc, res = run_script("spec.py", "check", str(p), ref)
            self.assertEqual([i["code"] for i in res["issues"]], ["fingerprint_missing", "design_fingerprint_missing"])
            self.assertIn("confirm-design", res["issues"][0]["detail"])
            design.write_text(self._mk_design(status="已确认", fp_line="- **基于规格指纹**：sha256:xyz\n"), encoding="utf-8")
            rc, res = run_script("spec.py", "check", str(p), ref)
            self.assertEqual([i["code"] for i in res["issues"]], ["fingerprint_missing", "design_fingerprint_missing"])
            # A spec folder outside the repo is refused
            rc, res = run_script("spec.py", "check", str(p), "../x")
            self.assertEqual(rc, 1, res)
            self.assertIn("escapes", res["error"])

    def test_94_spec_consistency_gates_work_validate_and_review(self) -> None:
        """design-spec AC-6 / AC-7 / AC-8."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Gate"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "g", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            folder = p / ref
            (folder / "spec.md").write_text(self._mk_spec(), encoding="utf-8")
            (folder / "design.md").write_text(self._mk_design(rows="| AC-1 | 单元 | t |\n"), encoding="utf-8")
            card = self._write_card(p, "T001", "todo", ref, scope="app.py")
            rel = card.relative_to(p).as_posix()
            card_before = card.read_bytes()

            # AC-6: work is refused, listing every issue, before any side effect (dry-run and real)
            for extra in (("--dry-run",), ()):
                rc, res = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--worktree", *extra)
                self.assertNotEqual(rc, 0, res)
                self.assertIn("Spec/design inconsistent", res["error"])
                for code in ("ac_not_covered", "design_unconfirmed"):
                    self.assertIn(code, res["error"])
                self.assertIn("spec.py confirm-design", res["error"])
                self.assertEqual(card.read_bytes(), card_before)
                self.assertFalse((p / ".worktrees").exists())

            # AC-7: warning while todo, error once started, not checked when done
            for status, where in (("todo", "warnings"), ("claimed", "errors"), ("in-progress", "errors"), ("review", "errors"),
                                  ("done", None)):
                self._write_card(p, "T001", status, ref, scope="app.py")
                rc, res = run_script("validate.py", str(p))
                hits = {k: [m for m in res[k] if "inconsistent" in m] for k in ("warnings", "errors")}
                if where is None:
                    self.assertEqual(hits, {"warnings": [], "errors": []}, status)
                else:
                    self.assertTrue(hits[where] and "ac_not_covered" in hits[where][0], (status, res))
                    self.assertEqual(hits["errors" if where == "warnings" else "warnings"], [], status)
            self._write_card(p, "T001", "todo", ref, scope="app.py")

            # AC-8: review still runs and tells the reviewer the check result
            (p / "app.py").write_text("print(2)\n", encoding="utf-8")
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", rel, "--dry-run")
            self.assertEqual(rc, 0, res)
            self.assertIn("【设计与规格机械检查】未通过：", res["prompt"])
            self.assertIn("- ac_not_covered：", res["prompt"])
            self.assertIn("单列为「设计偏离规格」", res["prompt"])
            self.assertEqual(res["mode"], "diff")

            # Fixed and confirmed: work is dispatched and the review sees a passing check
            (folder / "design.md").write_text(self._mk_design(), encoding="utf-8")
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual(rc, 0, res)
            rc, res = run_script("dispatch.py", "work", str(p), rel, "--to", "codex", "--dry-run")
            self.assertEqual(rc, 0, res)
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "claude", "--card", rel, "--dry-run")
            self.assertIn("【设计与规格机械检查】通过", res["prompt"])

    def test_95_design_review_mode(self) -> None:
        """design-spec AC-9 / AC-11: `review --spec` sends spec + design read-only, never a diff."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            p = root / "Design"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "d", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            folder = p / ref
            (p / "app.py").write_text("print('UNRELATED-DIFF')\n", encoding="utf-8")

            # Unfilled spec: refused before choosing or calling any agent
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", ref)
            self.assertNotEqual(rc, 0, res)
            self.assertIn("Spec not ready", res["error"])
            # Markers left in either file are refused on their own
            (folder / "design.md").write_text(self._mk_design(), encoding="utf-8")
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", ref, "--dry-run")
            self.assertIn("Spec not ready", res.get("error", ""), res)
            (folder / "spec.md").write_text(self._mk_spec(), encoding="utf-8")
            (folder / "design.md").write_text(self._mk_design(body="[待填写：方案]"), encoding="utf-8")
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", ref, "--dry-run")
            self.assertIn("Spec not ready", res.get("error", ""), res)
            # A draft design whose only marker is the confirmer line is reviewable
            (folder / "spec.md").write_text(self._mk_spec(extra="- **不做**：DESIGN-REVIEW-SPEC-MARK\n"), encoding="utf-8")
            draft = self._mk_design(body="DESIGN-REVIEW-DESIGN-MARK").replace(
                "- **确认人 / 日期**：用户 / 2026-12-15\n", "- **确认人 / 日期**：[待填写：用户确认后填写]\n")
            (folder / "design.md").write_text(draft, encoding="utf-8")
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", ref, "--dry-run")
            self.assertEqual(rc, 0, res)
            prompt = res["prompt"]
            for needle in ("【RepoKeel 设计审查｜只读】", "DESIGN-REVIEW-SPEC-MARK", "DESIGN-REVIEW-DESIGN-MARK",
                           f"--- {ref}/spec.md ---", f"--- {ref}/design.md ---", "- design_unconfirmed：",
                           "AC-n：一致 / 冲突 / 未涉及｜依据"):
                self.assertIn(needle, prompt)
            self.assertNotIn("UNRELATED-DIFF", prompt)
            self.assertNotIn("独立代码与方案审查清单", prompt)
            self.assertEqual((res["mode"], res["diff_delivery"], res["untracked_files"]), ("design", "none", []))
            # Not combinable with --card / --base; paths outside the repo are refused
            for extra in (("--card", "tasks/T001-login.md"), ("--base", "HEAD")):
                rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", ref, *extra, "--dry-run")
                self.assertNotEqual(rc, 0, res)
                self.assertIn("cannot be combined", res["error"])
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", "../outside", "--dry-run")
            self.assertNotEqual(rc, 0, res)
            self.assertIn("escapes", res["error"])

            # Real run with a fake CLI: runs in the read-only copy, gets the design brief, repo untouched
            report = (
                "import json, os, sys\n"
                "prompt = sys.stdin.read()\n"
                "print(json.dumps({'cwd': os.getcwd(), 'design': '【RepoKeel 设计审查｜只读】' in prompt,"
                " 'mark': 'DESIGN-REVIEW-DESIGN-MARK' in prompt, 'diff': 'UNRELATED-DIFF' in prompt}))\n"
            )
            before = {x.relative_to(p).as_posix(): x.read_bytes() for x in p.rglob("*") if x.is_file() and ".git" not in x.parts}
            rc, res = run_script("dispatch.py", "review", str(p), "--to", "codex", "--spec", ref,
                                 env_extra={"REPOKEEL_TEST_DISPATCH_CMD": report})
            self.assertEqual(rc, 0, res)
            seen = json.loads(res["stdout"])
            self.assertEqual((seen["design"], seen["mark"], seen["diff"]), (True, True, False))
            self.assertFalse(Path(seen["cwd"]).resolve().is_relative_to(p.resolve()))
            self.assertEqual((res["mode"], res["diff_delivery"]), ("design", "none"))
            self.assertTrue(res["isolation"]["user_repo_untouched"])
            after = {x.relative_to(p).as_posix(): x.read_bytes() for x in p.rglob("*") if x.is_file() and ".git" not in x.parts}
            self.assertEqual(after, before)


    def test_96_design_spec_consistency_docs(self) -> None:
        """design-spec AC-12: entry points, Profile A, templates and the upgrade checklist describe the feature."""
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        for needle in ("spec.py check", "spec.py confirm-design", "dispatch.py review \"<dir>\" --spec"):
            self.assertIn(needle, skill)
        prof = (SKILL_DIR / "references" / "profiles" / "A-engineering.md").read_text(encoding="utf-8")
        sec = prof[prof.index("8. **规格驱动开发流程"):prof.index("9. **编码约定")]
        for needle in ("spec.py confirm-design", "spec.py check", "review \"<dir>\" --spec", "机械一致性检查不通过时拒绝派活",
                       "「设计偏离规格」与「代码偏离设计」分开列", "`done` 的任务不再检查"):
            self.assertIn(needle, sec, needle)
        design_tpl = (SKILL_DIR / "templates" / "DESIGN.md").read_text(encoding="utf-8")
        self.assertIn("- **基于规格指纹**：未确认（由 spec.py confirm-design 写入，勿手改）", design_tpl)
        self.assertTrue((SKILL_DIR / "templates" / "DESIGN-REVIEW.md").is_file())
        mig = (SKILL_DIR / "MIGRATIONS.md").read_text(encoding="utf-8")
        top = mig[mig.index("\n## "):mig.index("\n## v2.8.1")]
        for needle in ("在途任务（非 `done`）补确认", "spec.py confirm-design", "`done` 的任务无需处理"):
            self.assertIn(needle, top, needle)


    def test_97_design_spec_review_round1_fixes(self) -> None:
        """Codex review round 1 of T009: H1 header-only metadata, H2 section end / wide ranges, H3 symlinks,
        H4 empty --spec, M1 all problems at once, M2 file-delivery wording, M3 concurrent edit, M4 file mode."""
        sys.path.insert(0, str(SCRIPTS_DIR))
        import _common as c
        import spec as spec_mod
        import dispatch as dispatch_mod

        def codes(spec: str, design: str) -> list[str]:
            return [i["code"] for i in c.check_spec_consistency({"spec.md": spec, "design.md": design})]

        # H1: a body line shaped like the status / confirmer field is content, not metadata
        body_rule = "\n## 9. 业务规则\n- **状态**：允许退款\n- **确认人 / 日期**：财务 / 2026-01-01\n"
        spec_a = self._mk_spec() + body_rule
        spec_b = self._mk_spec() + body_rule.replace("允许退款", "禁止退款")
        self.assertNotEqual(c.spec_fingerprint(spec_a), c.spec_fingerprint(spec_b))
        self.assertEqual(c.spec_fingerprint(self._mk_spec()), c.spec_fingerprint(self._mk_spec(status="已实现")))
        confirmed = spec_mod.confirm_design_text(self._mk_design(), c.spec_fingerprint(spec_a), "用户", "2026-12-15")
        self.assertEqual(codes(spec_a, confirmed), [])
        self.assertEqual(codes(spec_b, confirmed), ["design_stale"])
        body_design = self._mk_design(body="- **状态**：待定\n- **确认人 / 日期**：[待填写：财务]")
        self.assertTrue(c.has_unfilled(body_design, skip_confirmer=True))
        self.assertEqual(c.parse_doc_status("# T\n\n## 1. 方案\n- **状态**：已确认\n"), "")
        rewritten = spec_mod.confirm_design_text(body_design, "0" * 16, "用户", "2026-12-15")
        self.assertIn("- **状态**：待定", rewritten)
        self.assertIn("- **确认人 / 日期**：[待填写：财务]", rewritten)
        self.assertEqual(rewritten.count("基于规格指纹"), 1)
        # Header without confirmer / fingerprint: they are inserted in the header, body look-alikes stay as they are
        bare = self._mk_design(body="- **确认人 / 日期**：财务 / 2026-01-01\n- **基于规格指纹**：见附录").replace(
            "- **确认人 / 日期**：用户 / 2026-12-15\n", "")
        out = spec_mod.confirm_design_text(bare, "1" * 16, "用户", "2026-12-15")
        head, body = out.split("\n## 1.", 1)
        self.assertIn("- **确认人 / 日期**：用户 / 2026-12-15", head)
        self.assertIn("- **基于规格指纹**：sha256:" + "1" * 16, head)
        self.assertIn("- **确认人 / 日期**：财务 / 2026-01-01\n- **基于规格指纹**：见附录", body)

        # H2: any level-1/2 heading ends the test section (tab after ##), and wide / reversed ranges are reported
        tabbed = self._mk_design(rows="| AC-1 | 单元 | t |\n| AC-2 | 单元 | t |\n").replace(
            "## 7. 风险与回滚\n无。", "##\t7. 风险与回滚\nAC-3 的回滚")
        self.assertIn("ac_not_covered", codes(self._mk_spec(), tabbed))
        sub = self._mk_design(rows="| AC-1 | 单元 | t |\n").replace("## 7. 风险", "### 6.1 补充\n| AC-2 | t | t |\n| AC-3 | t | t |\n\n## 7. 风险")
        self.assertNotIn("ac_not_covered", codes(self._mk_spec(), sub), "a ### subsection stays in the section")
        wide = codes(self._mk_spec(acs=(1, 202)), self._mk_design(rows="| AC-1～AC-202 | 单元 | t |\n"))
        self.assertIn("ac_range_invalid", wide)
        self.assertIn("ac_range_invalid", codes(self._mk_spec(), self._mk_design(rows="| AC-3～AC-1 | 单元 | t |\n")))

        # M2: the file-delivery stub names what the file holds for each mode
        stub = dispatch_mod._format_external_file_prompt(Path("/w"), Path("/t/f.md"), "design")
        self.assertIn("【RepoKeel 设计审查｜只读】", stub)
        self.assertIn("spec.md、design.md", stub)
        self.assertNotIn("Diff", stub)
        self.assertIn("Diff 基线", dispatch_mod._format_external_file_prompt(Path("/w"), Path("/t/f.md")))

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Round1"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "r", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            folder = p / ref
            (p / "app.py").write_text("print('DIFF-MARK')\n", encoding="utf-8")

            # H4: an explicit empty --spec never falls back to a code review (with or without --base)
            for value in ("", "  "):
                for extra in ((), ("--base", "HEAD")):
                    rc, res = run_script("dispatch.py", "review", str(p), "--to", "claude", "--spec", value, *extra, "--dry-run")
                    self.assertNotEqual(rc, 0, res)
                    self.assertIn("--spec needs a spec folder", res["error"])
                    self.assertNotIn("prompt", res)

            # M1: work names the markers and every consistency issue in one refusal
            card = self._write_card(p, "T001", "todo", ref, scope="app.py")
            rc, res = run_script("dispatch.py", "work", str(p), card.relative_to(p).as_posix(), "--to", "codex", "--dry-run")
            self.assertNotEqual(rc, 0, res)
            for needle in ("Spec not ready", "spec_unconfirmed", "design_unconfirmed"):
                self.assertIn(needle, res["error"])

            spec, design = folder / "spec.md", folder / "design.md"
            spec.write_text(self._mk_spec(), encoding="utf-8")
            design.write_text(self._mk_design(), encoding="utf-8")

            # M4: the file mode of design.md survives the rewrite
            if os.name != "nt":
                os.chmod(design, 0o600)
                rc, res = run_script("spec.py", "confirm-design", str(p), ref)
                self.assertEqual(rc, 0, res)
                self.assertEqual(stat.S_IMODE(design.stat().st_mode), 0o600)
                design.write_text(self._mk_design(), encoding="utf-8")

            # M3: a design edited between the read and the replace is not overwritten
            from unittest import mock
            real = spec_mod.confirm_design_text

            def edit_meanwhile(*a, **k):
                design.write_text(self._mk_design(body="并发编辑"), encoding="utf-8")
                return real(*a, **k)

            ns = argparse.Namespace(repo=str(p), spec_ref=ref, by="用户", dry_run=False)
            with mock.patch.object(spec_mod, "confirm_design_text", edit_meanwhile):
                res = spec_mod.cmd_confirm_design(ns)
            self.assertFalse(res["ok"], res)
            self.assertEqual([i["code"] for i in res["issues"]], ["design_changed"])
            self.assertIn("并发编辑", design.read_text(encoding="utf-8"))
            self.assertFalse([x for x in folder.iterdir() if x.name.endswith(".tmp")])

            # H3: never write through a symlinked design.md or spec folder (other.md must stay untouched)
            other = p / "other.md"
            other.write_text(self._mk_design(), encoding="utf-8")
            design.unlink()
            try:
                os.symlink(os.path.relpath(other, folder), design)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            before = other.read_bytes()
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual(rc, 1, res)
            self.assertIn("design_symlink", [i["code"] for i in res["issues"]])
            self.assertEqual(other.read_bytes(), before)
            design.unlink()
            design.write_text(self._mk_design(), encoding="utf-8")
            alias = folder.parent / "alias"
            os.symlink(folder.name, alias)
            alias_ref = (alias.relative_to(p)).as_posix()
            before = design.read_bytes()
            rc, res = run_script("spec.py", "confirm-design", str(p), alias_ref)
            self.assertEqual(rc, 1, res)
            self.assertIn("design_symlink", [i["code"] for i in res["issues"]])
            self.assertEqual(design.read_bytes(), before)
            rc, res = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual(rc, 0, res)


    def test_98_design_spec_review_round2_fixes(self) -> None:
        """Codex review round 2 of T009: H1 indented headings end the test section, H2 the temporary design
        file is owner-only from creation, M1 an over-long design brief really goes through the external file."""
        sys.path.insert(0, str(SCRIPTS_DIR))
        import _common as c
        import spec as spec_mod
        import dispatch as dispatch_mod
        from unittest import mock

        # H1: `## ` indented by 1-3 spaces ends the section; 4 spaces (code) and ### do not
        rows = "| AC-1 / AC-2 | 单元 | t |\n"
        for indent, covered in (("", False), (" ", False), ("   ", False), ("    ", True)):
            design = self._mk_design(rows=rows).replace("## 7. 风险与回滚\n无。", f"{indent}## 7. 风险与回滚\nAC-3 回滚")
            got = [i["code"] for i in c.check_spec_consistency({"spec.md": self._mk_spec(), "design.md": design})]
            self.assertEqual("ac_not_covered" not in got, covered, repr(indent))
        sub = self._mk_design(rows=rows).replace("## 7. 风险", "  ### 6.1 补充\n| AC-3 | t | t |\n\n## 7. 风险")
        self.assertNotIn("ac_not_covered", [i["code"] for i in c.check_spec_consistency({"spec.md": self._mk_spec(), "design.md": sub})])
        indented_test = self._mk_design().replace("## 6. 测试策略", "  ## 6. 测试策略")
        self.assertIsNotNone(c.test_section(indented_test))
        # An indented `##` also ends the header: a status-like line below it is body content
        self.assertEqual(c.parse_doc_status("# T\n  ## 1. 方案\n- **状态**：已确认\n"), "")

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Round2"
            p.mkdir()
            init_git(p)
            (p / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            run_script("bootstrap.py", str(p), "--summary", "r", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "Login", "--slug", "login")
            ref = rn["spec_ref"]
            folder = p / ref
            (folder / "spec.md").write_text(self._mk_spec(), encoding="utf-8")
            design = folder / "design.md"
            design.write_text(self._mk_design(), encoding="utf-8")

            # H2: the temporary file is owner-only before any other mode is applied (umask 022)
            if os.name != "nt":
                os.chmod(design, 0o600)
                seen: list[int] = []
                real_chmod = os.chmod

                def spy_chmod(path, mode, *a, **k):
                    seen.append(stat.S_IMODE(os.stat(path).st_mode))
                    return real_chmod(path, mode, *a, **k)

                old_umask = os.umask(0o022)
                try:
                    with mock.patch.object(spec_mod.os, "chmod", spy_chmod):
                        res = spec_mod.cmd_confirm_design(argparse.Namespace(repo=str(p), spec_ref=ref, by="用户", dry_run=False))
                finally:
                    os.umask(old_umask)
                self.assertTrue(res["ok"], res)
                self.assertTrue(seen, "the temporary file mode is set explicitly")
                self.assertEqual(seen[0] & 0o077, 0, oct(seen[0]))
                self.assertEqual(stat.S_IMODE(design.stat().st_mode), 0o600)
                # A wider original mode is taken over as well, not narrowed to 0600
                design.write_text(self._mk_design(), encoding="utf-8")
                os.chmod(design, 0o640)
                rc, res = run_script("spec.py", "confirm-design", str(p), ref)
                self.assertEqual(rc, 0, res)
                self.assertEqual(stat.S_IMODE(design.stat().st_mode), 0o640)

            # M1: a design brief longer than the argv limit is sent through the external file, also to a
            # reviewer that can run commands, and the file is removed afterwards
            design.write_text(self._mk_design(body="设计正文。" * 9000), encoding="utf-8")
            prepared = {"test_override": "", "agent_id": "fake", "agent_cfg": {}, "binary": "fake", "agents": {},
                        "state": {}, "probe_record": {"can_run_commands": True, "can_read_files": True,
                                                      "can_read_external": True}, "probe_summary": None}
            sent: dict = {}

            def fake_execute(prep, repo, prompt, **kw):
                sent["prompt"] = prompt
                path = re.search(r"`([^`]+repokeel-review-[^`]+)`", prompt)
                sent["file"] = Path(path.group(1)) if path else None
                sent["file_text"] = sent["file"].read_text(encoding="utf-8") if path else ""
                sent["delivery"] = kw.get("diff_delivery")
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

            args = argparse.Namespace(repo=str(p), to="fake", card="", implementer="", base="", spec=ref, model="",
                                      timeout=60, dry_run=False, max_copy_mb=None)
            with mock.patch.object(dispatch_mod, "_prepare_agent", return_value=(prepared, None)), \
                    mock.patch.object(dispatch_mod.agent, "template_uses_stdin", return_value=False), \
                    mock.patch.object(dispatch_mod.agent, "expand_template", side_effect=lambda cfg, b, prompt, **k: ([b, prompt], None)), \
                    mock.patch.object(dispatch_mod, "_execute_prepared", side_effect=fake_execute):
                res = dispatch_mod.cmd_review(args)
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["mode"], res["diff_delivery"], sent["delivery"]), ("design", "file", "file"))
            self.assertIn("【RepoKeel 设计审查｜只读】", sent["prompt"])
            self.assertLess(len(sent["prompt"]), 2000)
            self.assertIn("设计正文。" * 100, sent["file_text"])
            self.assertIn("请严格按以下设计审查规范输出结论", sent["file_text"])
            self.assertFalse(sent["file"].exists(), "the external review file is removed after the call")


    def test_99_design_spec_review_round3_fixes(self) -> None:
        """Codex review round 3 of T009: H1 `##` without a space is text, not the test-strategy heading;
        M1 SKILL.md and the DESIGN template state that a failed check refuses work."""
        sys.path.insert(0, str(SCRIPTS_DIR))
        import _common as c

        def codes(design: str) -> list[str]:
            return [i["code"] for i in c.check_spec_consistency({"spec.md": self._mk_spec(), "design.md": design})]

        pseudo = "##测试策略标签\n方案关联 AC-1 / AC-2 / AC-3"
        # A pseudo heading before the real (incomplete) test strategy does not hide the missing AC-3
        before_real = self._mk_design(body=pseudo, rows="| AC-1 | 单元 | t |\n| AC-2 | 集成 | t |\n")
        self.assertIn("ac_not_covered", codes(before_real))
        self.assertIn("| AC-1 | 单元 | t |", c.test_section(before_real))
        # Only a pseudo heading: there is no test strategy section at all
        only_pseudo = "# 技术设计\n\n- **状态**：草稿\n\n## 1. 方案\n" + pseudo + "\n"
        self.assertIn("test_section_missing", codes(only_pseudo))
        self.assertIsNone(c.test_section(only_pseudo))

        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`dispatch.py work` 拒绝派活", skill)
        self.assertIn("在途任务须补跑一次 `spec.py confirm-design`", skill)
        design_tpl = (SKILL_DIR / "templates" / "DESIGN.md").read_text(encoding="utf-8")
        self.assertIn("`dispatch.py work` 拒绝派活", design_tpl)

    def test_100_ops_practices_rules_and_templates(self) -> None:
        """ops-practices AC-1..AC-4, AC-6, AC-8, AC-9: Profile A section 13, three templates, core.md links, docs."""
        prof = (SKILL_DIR / "references" / "profiles" / "A-engineering.md").read_text(encoding="utf-8")
        m = re.search(r"(?ms)^13\. \*\*运维与持续改进（按需启用）\*\*\n(.*?)(?=^\d+\. \*\*|\Z)", prof)
        self.assertIsNotNone(m, "Profile A has no section 13")
        sec = m.group(0)
        self.assertLessEqual(len(sec.strip().splitlines()), 15)
        self.assertIn("不满足", sec)
        for item in ("可观测性", "复盘", "Runbook", "技术债", "性能"):
            line = next((l for l in sec.splitlines() if l.lstrip().startswith(f"- **{item}")), None)
            self.assertIsNotNone(line, item)
            self.assertIn("启用条件", line, item)
        for tpl in ("POSTMORTEM.md", "RUNBOOK.md", "TECH-DEBT.md"):
            self.assertIn(f"templates/{tpl}", sec)

        def tpl(name: str) -> str:
            return (SKILL_DIR / "templates" / name).read_text(encoding="utf-8")

        def section(text: str, head: str) -> str:
            m = re.search(rf"(?ms)^## {re.escape(head)}\n(.*?)(?=^## |\Z)", text)
            self.assertIsNotNone(m, head)
            return m.group(1)

        def header_row(body: str) -> list[str]:
            row = next((l for l in body.splitlines() if l.startswith("|")), None)
            self.assertIsNotNone(row, body[:40])
            return [c.strip() for c in row.strip().strip("|").split("|")]

        pm = tpl("POSTMORTEM.md")
        self.assertIn("无责", pm)
        summary = section(pm, "概要")
        for part in ("影响范围", "持续时间"):
            self.assertIn(part, summary)
        self.assertEqual(header_row(section(pm, "时间线")), ["时间", "事件"])
        for head in ("根因", "处置过程", "做得好的 / 做得不好的"):
            self.assertTrue(section(pm, head).strip(), head)
        self.assertEqual(header_row(section(pm, "改进项")), ["编号", "改进项", "负责人（角色）", "截止日期", "状态"])
        rb = tpl("RUNBOOK.md")
        self.assertIn("最后验证日期", rb.split("\n## ", 1)[0])
        for head in ("适用场景与触发信号", "前置条件与所需权限", "诊断步骤", "回滚"):
            self.assertTrue(section(rb, head).strip(), head)
        steps = [l for l in section(rb, "处置步骤").splitlines() if re.match(r"\d+\. ", l)]
        self.assertTrue(steps)
        for l in steps:
            self.assertIn("预期结果", l)
        self.assertIn("联系谁（角色）", header_row(section(rb, "升级路径")))
        td = tpl("TECH-DEBT.md")
        self.assertEqual(header_row(section(td, "登记表")),
                         ["编号", "描述", "影响", "成因", "偿还方案", "优先级", "状态", "登记日期"])
        self.assertRegex(section(td, "登记表"), r"\| TD-\d{3} \|")
        self.assertIn("A 档", td)
        # AC-6: contacts are roles, never personal details
        for name, text in (("POSTMORTEM.md", pm), ("RUNBOOK.md", rb), ("TECH-DEBT.md", td)):
            self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.[\w.]+", name)
            self.assertNotRegex(text, r"\+?\d[\d -]{7,}\d", name)
            self.assertNotIn("{{", text, name)
        self.assertIn("角色", pm)
        self.assertIn("角色", rb)

        core = (SKILL_DIR / "references" / "core.md").read_text(encoding="utf-8")
        cat = next(l for l in core.splitlines() if "9 大类" in l)
        self.assertIn("templates/POSTMORTEM.md", cat)
        self.assertIn("templates/RUNBOOK.md", cat)
        gate_b = next(l for l in core.splitlines() if "挡位 B" in l)
        self.assertIn("templates/POSTMORTEM.md", gate_b)

        for doc in ("SKILL.md", "README.md", "README.zh-CN.md", "CHANGELOG.md", "MIGRATIONS.md"):
            text = (SKILL_DIR / doc).read_text(encoding="utf-8")
            for name in ("POSTMORTEM.md", "RUNBOOK.md", "TECH-DEBT.md"):
                self.assertIn(name, text, f"{doc} misses {name}")

    def test_101_ops_templates_add_no_gate_or_bootstrap_files(self) -> None:
        """ops-practices AC-5 & AC-7: templates dropped into docs/ change nothing in validate; bootstrap creates none."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Ops"
            p.mkdir()
            init_git(p)
            rc_b, rb = run_script("bootstrap.py", str(p), "--summary", "svc", "--profiles", "A",
                                  "--tier", "standard")
            self.assertEqual(rc_b, 0, rb)
            names = {f.name.lower() for f in p.rglob("*") if ".git" not in f.parts}
            for bad in ("postmortem.md", "runbook.md", "tech-debt.md"):
                self.assertNotIn(bad, names)
            agents = (p / "AGENTS.md").read_text(encoding="utf-8")
            for word in ("POSTMORTEM", "RUNBOOK", "TECH-DEBT", "tech-debt"):
                self.assertNotIn(word, agents)

            def outcome() -> tuple:
                rc, res = run_script("validate.py", str(p), "--strict")
                self.assertIn("warnings", res, res)
                self.assertIn("errors", res, res)
                return rc, sorted(map(str, res["warnings"])), sorted(map(str, res["errors"]))

            before = outcome()
            self.assertEqual(before, (0, [], []))
            for sub in ("docs", "docs/internal"):
                d = p / sub
                d.mkdir(parents=True, exist_ok=True)
                for name, dest in (("POSTMORTEM.md", "20261215-postmortem.md"),
                                   ("RUNBOOK.md", "20261215-runbook.md"), ("TECH-DEBT.md", "tech-debt.md")):
                    (d / dest).write_text((SKILL_DIR / "templates" / name).read_text(encoding="utf-8"),
                                          encoding="utf-8")
            self.assertEqual(outcome(), before)

    def test_102_dispatch_ask_only_subset_copy(self) -> None:
        """dispatch.py ask --only: subset copy of explicit ignored/unignored files, dirs, ignored dirs, and consent."""

        def git_out(repo: Path, *args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=str(repo), check=True, capture_output=True, text=True, encoding="utf-8",
            ).stdout

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / ".gitignore").write_text(".env\ntmp/\n", encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "note.txt").write_text("hello note\n", encoding="utf-8")
            (repo / "unselected.py").write_text("keep_out = True\n", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("val = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            # Untracked and ignored files/directories.
            (repo / "src" / "extra.py").write_text("extra = 2\n", encoding="utf-8")
            (repo / "src" / ".env").write_text("IGNORED_KEY=placeholder\n", encoding="utf-8")
            (repo / "tmp" / "out").mkdir(parents=True)
            img_bytes = b"\xff\xd8\xff\xe0demo-img"
            (repo / "tmp" / "out" / "a.jpg").write_bytes(img_bytes)
            (repo / "tmp" / "pkg").mkdir(parents=True)
            (repo / "tmp" / "pkg" / "item.txt").write_text("pkg\n", encoding="utf-8")

            def repo_snapshot() -> tuple:
                files = {
                    p.relative_to(repo).as_posix(): p.read_bytes()
                    for p in sorted(repo.rglob("*"))
                    if p.is_file() and ".git" not in p.relative_to(repo).parts
                }
                return (
                    files,
                    (repo / ".git" / "index").read_bytes(),
                    git_out(repo, "rev-parse", "HEAD"),
                    git_out(repo, "status", "--porcelain=v1", "-b"),
                )

            before = repo_snapshot()
            marker = root / "ran.marker"
            inspect_hook = (
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "sys.stdin.read()\n"
                "files = sorted(p.relative_to('.').as_posix() for p in Path('.').rglob('*') "
                "if (p.is_file() or p.is_symlink()) and '.git' not in p.relative_to('.').parts)\n"
                "print(json.dumps({'cwd': os.getcwd(), 'has_git': os.path.exists('.git'), 'files': files, "
                "'jpg_hex': Path('tmp/out/a.jpg').read_bytes().hex() if Path('tmp/out/a.jpg').is_file() else None, "
                "'note': Path('docs/note.txt').read_text(encoding='utf-8') if Path('docs/note.txt').is_file() else None}))\n"
            )
            marker_hook = (
                f"import pathlib, sys; sys.stdin.read(); pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
            )
            env = {"REPOKEEL_CONFIG_DIR": str(cfg), "REPOKEEL_TEST_DISPATCH_CMD": inspect_hook}

            # 1. Repeated --only (unsorted input): explicit ignored file + unignored file in a plain non-git copy.
            rc, res = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "tmp/out/a.jpg", "--only", "docs/note.txt", "--prompt", "hi",
                env_extra=env,
            )
            self.assertEqual(rc, 0, res)
            self.assertIs(res.get("ok"), True, res)
            seen = json.loads(res["stdout"])
            copy_dir = Path(seen["cwd"]).resolve()
            self.assertFalse(copy_dir.is_relative_to(repo), "subset copy must live outside the repo")
            self.assertFalse(seen["has_git"], "subset copy must not contain .git")
            self.assertEqual(seen["files"], ["docs/note.txt", "tmp/out/a.jpg"])
            self.assertNotIn("unselected.py", seen["files"])
            self.assertEqual(seen["jpg_hex"], img_bytes.hex())
            self.assertEqual(seen["note"], "hello note\n")
            iso = res["isolation"]
            self.assertIs(iso["git"], False, iso)
            self.assertIs(iso["subset"], True, iso)
            self.assertEqual(iso["selected_files"], ["docs/note.txt", "tmp/out/a.jpg"], iso)
            self.assertTrue(iso["removed"], iso)
            self.assertFalse(copy_dir.exists(), "subset copy must be removed after the call")

            # 2. Consent is still checked against the original <repo>.
            strict_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_CONSENT_ALL": "0",
                "REPOKEEL_TEST_DISPATCH_CMD": marker_hook,
            }
            rc_nc, res_nc = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "docs/note.txt", "--prompt", "hi",
                env_extra=strict_env,
            )
            self.assertEqual(rc_nc, 1, res_nc)
            self.assertIs(res_nc.get("ok"), False, res_nc)
            self.assertEqual((res_nc.get("failure") or {}).get("reason"), "needs_consent", res_nc)
            self.assertFalse(marker.exists())

            rc_c, res_c = run_script("agent.py", "consent", str(repo), "codex", env_extra=strict_env)
            self.assertEqual(rc_c, 0, res_c)
            rc_ok, res_ok = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "docs/note.txt", "--prompt", "hi",
                env_extra={**strict_env, "REPOKEEL_TEST_DISPATCH_CMD": inspect_hook},
            )
            self.assertEqual(rc_ok, 0, res_ok)
            self.assertIs(res_ok.get("ok"), True, res_ok)

            # 3. Unignored directory includes tracked/untracked unignored files and skips ignored src/.env.
            rc_dir, res_dir = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "src", "--prompt", "hi",
                env_extra=env,
            )
            self.assertEqual(rc_dir, 0, res_dir)
            seen_dir = json.loads(res_dir["stdout"])
            self.assertEqual(seen_dir["files"], ["src/app.py", "src/extra.py"])
            self.assertNotIn("src/.env", seen_dir["files"])
            self.assertEqual(res_dir["isolation"]["selected_files"], ["src/app.py", "src/extra.py"])

            # 4. Ignored directory fails with isolation_failed and mentions --only (never silently copies 0 files).
            rc_ig, res_ig = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "tmp/pkg", "--prompt", "hi",
                env_extra={"REPOKEEL_CONFIG_DIR": str(cfg), "REPOKEEL_TEST_DISPATCH_CMD": marker_hook},
            )
            self.assertEqual(rc_ig, 1, res_ig)
            self.assertIs(res_ig.get("ok"), False, res_ig)
            fail_ig = res_ig.get("failure") or {}
            self.assertEqual(fail_ig.get("reason"), "isolation_failed", res_ig)
            self.assertIn("--only", fail_ig.get("detail", ""), res_ig)
            self.assertFalse(marker.exists())

            self.assertEqual(repo_snapshot(), before)

    def test_103_dispatch_ask_only_rejects_invalid_sensitive_and_symlinks(self) -> None:
        """dispatch.py ask --only rejects invalid paths, credential filenames, and symlinks; allows safe templates/pubkeys."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / ".gitignore").write_text(".env\n.env.local\n", encoding="utf-8")
            (repo / "tmp").mkdir()
            (repo / "tmp" / "a.jpg").write_bytes(b"img")
            (repo / "real.txt").write_text("ok\n", encoding="utf-8")
            (repo / "realdir").mkdir()
            (repo / "realdir" / "a.txt").write_text("inside\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore", "real.txt", "realdir/a.txt"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            for name in (".env", ".env.local", "secret.pem", "priv.key", "id_rsa", ".env.example", "id_rsa.pub"):
                (repo / name).write_text(f"placeholder for {name}\n", encoding="utf-8")

            marker = root / "ran.marker"
            deny_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_DISPATCH_CMD": (
                    f"import pathlib, sys; sys.stdin.read(); pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
                ),
            }
            allow_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_DISPATCH_CMD": "import sys; sys.stdin.read(); print('ok')\n",
            }

            invalid_paths = ["", ".", "..", "/etc/hosts", "tmp\\a.jpg", "C:foo.txt", ".git/config", "missing/file.txt"]
            for bad in invalid_paths:
                with self.subTest(invalid=bad):
                    rc, res = run_script(
                        "dispatch.py", "ask", str(repo), "--to", "codex", "--only", bad, "--prompt", "hi",
                        env_extra=deny_env,
                    )
                    self.assertEqual(rc, 1, res)
                    self.assertIs(res.get("ok"), False, res)
                    self.assertEqual((res.get("failure") or {}).get("reason"), "isolation_failed", res)
                    self.assertFalse(marker.exists())

            for sensitive in (".env", ".env.local", "secret.pem", "priv.key", "id_rsa"):
                with self.subTest(sensitive=sensitive):
                    rc, res = run_script(
                        "dispatch.py", "ask", str(repo), "--to", "codex", "--only", sensitive, "--prompt", "hi",
                        env_extra=deny_env,
                    )
                    self.assertEqual(rc, 1, res)
                    self.assertIs(res.get("ok"), False, res)
                    self.assertEqual((res.get("failure") or {}).get("reason"), "isolation_failed", res)
                    self.assertFalse(marker.exists())

            for allowed in (".env.example", "id_rsa.pub"):
                with self.subTest(allowed=allowed):
                    rc, res = run_script(
                        "dispatch.py", "ask", str(repo), "--to", "codex", "--only", allowed, "--prompt", "hi",
                        env_extra=allow_env,
                    )
                    self.assertEqual(rc, 0, res)
                    self.assertIs(res.get("ok"), True, res)
                    self.assertEqual(res["isolation"]["selected_files"], [allowed], res)

            if probe_symlink():
                os.symlink("real.txt", repo / "link.txt")
                os.symlink("realdir", repo / "linkdir", target_is_directory=True)
                for link_arg in ("link.txt", "linkdir/a.txt"):
                    with self.subTest(symlink=link_arg):
                        rc, res = run_script(
                            "dispatch.py", "ask", str(repo), "--to", "codex", "--only", link_arg, "--prompt", "hi",
                            env_extra=deny_env,
                        )
                        self.assertEqual(rc, 1, res)
                        self.assertIs(res.get("ok"), False, res)
                        self.assertEqual((res.get("failure") or {}).get("reason"), "isolation_failed", res)
                        self.assertFalse(marker.exists())

    def test_104_dispatch_ask_only_size_limit_and_subcommand_scope(self) -> None:
        """isolation_too_large hints --only only for ask, --only obeys --max-copy-mb, and review/work reject --only."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "small.txt").write_text("tiny\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)
            (repo / "big.bin").write_bytes(b"x" * (2 * 1024 * 1024))

            marker = root / "ran.marker"
            deny_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_DISPATCH_CMD": (
                    f"import pathlib, sys; sys.stdin.read(); pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
                ),
            }
            ok_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_DISPATCH_CMD": "import sys; sys.stdin.read(); print('ok')\n",
            }

            rc_ask, res_ask = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex", "--prompt", "hi", "--max-copy-mb", "1",
                env_extra=deny_env,
            )
            self.assertEqual(rc_ask, 1, res_ask)
            self.assertEqual((res_ask.get("failure") or {}).get("reason"), "isolation_too_large", res_ask)
            self.assertIn("--only", (res_ask.get("failure") or {}).get("detail", ""), res_ask)
            self.assertFalse(marker.exists())

            rc_rev, res_rev = run_script(
                "dispatch.py", "review", str(repo), "--to", "codex", "--max-copy-mb", "1",
                env_extra=deny_env,
            )
            self.assertEqual(rc_rev, 1, res_rev)
            self.assertEqual((res_rev.get("failure") or {}).get("reason"), "isolation_too_large", res_rev)
            self.assertNotIn("--only", (res_rev.get("failure") or {}).get("detail", ""), res_rev)
            self.assertFalse(marker.exists())

            rc_big, res_big = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "big.bin", "--prompt", "hi", "--max-copy-mb", "1",
                env_extra=deny_env,
            )
            self.assertEqual(rc_big, 1, res_big)
            self.assertEqual((res_big.get("failure") or {}).get("reason"), "isolation_too_large", res_big)
            self.assertFalse(marker.exists())

            rc_small, res_small = run_script(
                "dispatch.py", "ask", str(repo), "--to", "codex",
                "--only", "small.txt", "--prompt", "hi", "--max-copy-mb", "1",
                env_extra=ok_env,
            )
            self.assertEqual(rc_small, 0, res_small)
            self.assertIs(res_small.get("ok"), True, res_small)

            for label, cmd in (
                ("review", ("review", str(repo), "--to", "codex", "--only", "small.txt")),
                ("work", ("work", str(repo), "tasks/T001.md", "--to", "codex", "--only", "small.txt")),
            ):
                with self.subTest(subcommand=label):
                    rc_sub, res_sub = run_script("dispatch.py", *cmd, env_extra=deny_env)
                    self.assertNotEqual(rc_sub, 0, res_sub)
                    self.assertIn("--only", res_sub.get("stderr", ""), res_sub)
                    self.assertFalse(marker.exists())

    @unittest.skipUnless(probe_symlink(), "Symlinks not supported in this environment")
    def test_105_readonly_copy_skips_escaping_symlinks(self) -> None:
        """Full create_readonly_copy skips absolute, relative-escaping, and chained-escaping symlinks."""
        import dispatch as disp

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            outside = root / "outside.txt"
            outside.write_text("outside\n", encoding="utf-8")
            repo = root / "a" / "repo"
            repo.mkdir(parents=True)
            init_git(repo)
            (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
            os.symlink(str(outside), repo / "abs_esc")
            os.symlink("../../outside.txt", repo / "esc")
            os.symlink("esc", repo / "hop")
            os.symlink("AGENTS.md", repo / "CLAUDE.md")
            subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            info = disp.create_readonly_copy(repo, max_bytes=10 * 1024 * 1024)
            try:
                copy_dir = Path(info["path"])
                skipped = set(info["skipped_links"])
                for name in ("abs_esc", "esc", "hop"):
                    link_path = copy_dir / name
                    self.assertFalse(link_path.exists() or link_path.is_symlink(), f"{name} must be skipped")
                    self.assertIn(name, skipped, info)
                valid = copy_dir / "CLAUDE.md"
                self.assertTrue(valid.is_symlink(), info)
                self.assertEqual(os.readlink(valid), "AGENTS.md")
                self.assertNotIn("CLAUDE.md", skipped, info)
            finally:
                disp.remove_readonly_copy(info)
            self.assertTrue(info["removed"])

    def test_106_agent_claude_toolsearch_warning(self) -> None:
        """agent.py save and probe warn when claude readonly --tools omits ToolSearch without --strict-mcp-config."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake_bins = {
                "claude": self._make_fake_dispatch_cli(bin_dir, "claude", root / "ctrl_claude.json"),
                "codex": self._make_fake_dispatch_cli(bin_dir, "codex", root / "ctrl_codex.json"),
            }
            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }

            warn_cases = (
                ("claude", "-p --tools Read,Grep,Glob", "space_separated"),
                ("claude", "-p --tools=Read,Grep", "equals_separated"),
            )
            for aid, ro_args, label in warn_cases:
                with self.subTest(case=label):
                    rc_s, saved = run_script(
                        "agent.py", "save", aid, "--readonly-args", ro_args, "--find", aid, "--replace",
                        env_extra=env,
                    )
                    self.assertEqual(rc_s, 0, saved)
                    rc_p, probed = run_script("agent.py", "probe", aid, env_extra=env)
                    self.assertEqual(rc_p, 0, probed)
                    self.assertTrue(os.path.samefile(probed["probe"]["binary"], fake_bins[aid]))
                    for action, payload in (("save", saved), ("probe", probed)):
                        warnings = payload.get("warnings")
                        self.assertIsInstance(warnings, list, f"{action}: {payload}")
                        self.assertTrue(warnings, f"{action}: {payload}")
                        joined = "\n".join(str(w) for w in warnings)
                        self.assertIn("ToolSearch", joined, f"{action}: {payload}")
                        self.assertIn("--strict-mcp-config", joined, f"{action}: {payload}")

            quiet_cases = (
                ("claude", "-p --tools Read,Grep,ToolSearch", "has_toolsearch"),
                ("claude", "-p --tools Read,Grep --strict-mcp-config", "has_strict_mcp"),
                ("claude", "-p --tools default", "tools_default"),
                ("claude", "-p", "no_tools_flag"),
                ("codex", "-p --tools Read,Grep,Glob", "non_claude_codex"),
            )
            for aid, ro_args, label in quiet_cases:
                with self.subTest(case=label):
                    rc_s, saved = run_script(
                        "agent.py", "save", aid, "--readonly-args", ro_args, "--find", aid, "--replace",
                        env_extra=env,
                    )
                    self.assertEqual(rc_s, 0, saved)
                    self.assertFalse(saved.get("warnings"), f"save: {saved}")
                    rc_p, probed = run_script("agent.py", "probe", aid, env_extra=env)
                    self.assertEqual(rc_p, 0, probed)
                    self.assertTrue(os.path.samefile(probed["probe"]["binary"], fake_bins[aid]))
                    self.assertFalse(probed.get("warnings"), f"probe: {probed}")

    def test_107_docs_site_build_and_seo_artifacts(self) -> None:
        """Verify GitHub Pages static site builder, SEO/GEO files, and Claude plugin marketplace manifest."""
        import xml.etree.ElementTree as ET

        mp_path = SKILL_DIR / ".claude-plugin" / "marketplace.json"
        self.assertTrue(mp_path.is_file(), "missing .claude-plugin/marketplace.json")
        mp = json.loads(mp_path.read_text(encoding="utf-8"))
        self.assertEqual(mp.get("name"), "repokeel")
        self.assertTrue(mp.get("plugins"))
        self.assertEqual(mp["plugins"][0].get("skills"), ["./"])

        builder = SKILL_DIR / ".github" / "scripts" / "build_site.py"
        self.assertTrue(builder.is_file(), "missing .github/scripts/build_site.py")
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "site"
            proc = subprocess.run(
                [PYTHON, str(builder), "--root", str(SKILL_DIR), "--out", str(out_dir)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            res = json.loads(proc.stdout)
            self.assertTrue(res.get("ok"), res)

            expected = [
                "index.html", "zh/index.html", "404.html",
                "llms.txt", "llms-full.txt", "sitemap.xml", "robots.txt", ".nojekyll",
                "assets/social-preview.png", "assets/demo.gif",
            ]
            for rel in expected:
                self.assertTrue((out_dir / rel).is_file(), f"missing generated file: {rel}")

            for page in ("index.html", "zh/index.html"):
                html_txt = (out_dir / page).read_text(encoding="utf-8")
                self.assertNotIn("projects-oss", html_txt)
                self.assertNotIn("/Users/", html_txt)
                self.assertIn('hreflang="en"', html_txt)
                self.assertIn('hreflang="zh-Hans"', html_txt)
                self.assertIn('property="og:image"', html_txt)
                m_ld = re.search(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', html_txt, re.DOTALL)
                self.assertIsNotNone(m_ld, f"missing JSON-LD in {page}")
                ld = json.loads(m_ld.group(1))
                types = {item.get("@type") for item in ld.get("@graph", [])}
                self.assertEqual(types, {"SoftwareApplication", "FAQPage"})

            sitemap_root = ET.fromstring((out_dir / "sitemap.xml").read_text(encoding="utf-8"))
            locs = [el.text for el in sitemap_root.iter() if el.tag.endswith("loc")]
            self.assertIn("https://tokgolich.github.io/RepoKeel/", locs)
            self.assertIn("https://tokgolich.github.io/RepoKeel/zh/", locs)
            self.assertIn("https://tokgolich.github.io/RepoKeel/llms.txt", locs)

            robots_txt = (out_dir / "robots.txt").read_text(encoding="utf-8")
            self.assertIn("Sitemap: https://tokgolich.github.io/RepoKeel/sitemap.xml", robots_txt)
            llms_txt = (out_dir / "llms.txt").read_text(encoding="utf-8")
            self.assertIn("npx skills add tokgolich/RepoKeel", llms_txt)
            self.assertLess(len(llms_txt), 20_000)

    def test_108_dispatch_sigterm_and_timeout_cleanup(self) -> None:
        """dispatch.py cleans up disposable copies and terminates the child process tree on timeout and SIGTERM."""
        import signal
        import time

        def _pid_alive(pid: int) -> bool:
            if pid <= 0:
                return False
            if os.name == "nt":
                import ctypes  # noqa: PLC0415
                k32 = ctypes.windll.kernel32
                handle = k32.OpenProcess(0x00101000, False, pid)
                if not handle:
                    return False
                try:
                    return k32.WaitForSingleObject(handle, 0) == 0x00000102
                finally:
                    k32.CloseHandle(handle)
            try:
                os.kill(pid, 0)
                return True
            except ProcessLookupError:
                return False
            except PermissionError:
                return True

        def _force_kill_pid(pid: int) -> None:
            if pid <= 0:
                return
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

        def _wait_dead(pid: int, timeout: float = 5.0) -> bool:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not _pid_alive(pid):
                    return True
                time.sleep(0.05)
            return not _pid_alive(pid)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            tmp_base = root / "tmp"
            tmp_base.mkdir()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "hello.txt").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "hello.txt"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(repo), check=True)

            pids_file = root / "pids.json"
            cli_src = f"""#!{PYTHON}
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
if "RepoKeel capability probe." in prompt:
    out = []
    m_nonce = re.search(r"PROBE_OK_[0-9a-f]+", prompt)
    if m_nonce:
        out.append(m_nonce.group(0))
    if Path("probe.txt").is_file():
        out.append(Path("probe.txt").read_text(encoding="utf-8").strip())
    m_hash = re.search(r"git hash-object\\s+([A-Za-z0-9_./-]+)", prompt)
    if m_hash:
        r = subprocess.run(["git", "hash-object", m_hash.group(1)], capture_output=True, text=True)
        if r.returncode == 0:
            out.append(r.stdout.strip())
    m_ext = re.search(r"external file `([^`]+)`", prompt)
    if m_ext and Path(m_ext.group(1)).is_file():
        out.append(Path(m_ext.group(1)).read_text(encoding="utf-8").strip())
    print("\\n".join(out))
    raise SystemExit(0)

grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
target = Path({str(pids_file)!r})
tmp_p = target.with_suffix(".tmp")
tmp_p.write_text(json.dumps({{"child": os.getpid(), "grandchild": grandchild.pid, "cwd": os.getcwd()}}), encoding="utf-8")
os.replace(tmp_p, target)
time.sleep(60)
"""
            make_fake_exe(bin_dir / "slowtree", cli_src)
            base_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "TMPDIR": str(tmp_base),
                "TEMP": str(tmp_base),
                "TMP": str(tmp_base),
            }
            rc_s, saved = run_script(
                "agent.py", "save", "slowtree", "--readonly-args", "", "--find", "slowtree", "--replace",
                env_extra=base_env,
            )
            self.assertEqual(rc_s, 0, saved)
            rc_c, cons = run_script("agent.py", "consent", str(repo), "slowtree", env_extra=base_env)
            self.assertEqual(rc_c, 0, cons)
            rc_p, probed = run_script("agent.py", "probe", "slowtree", env_extra=base_env)
            self.assertEqual(rc_p, 0, probed)

            with self.subTest(case="timeout_cleans_process_tree_and_copy"):
                pids_file.unlink(missing_ok=True)
                pids: dict[str, int] = {}
                try:
                    rc, res = run_script(
                        "dispatch.py", "ask", str(repo), "--to", "slowtree",
                        "--prompt", "hang", "--timeout", "2",
                        env_extra=base_env,
                    )
                    self.assertEqual(rc, 1, res)
                    self.assertEqual((res.get("failure") or {}).get("reason"), "timeout", res)
                    self.assertEqual(list(tmp_base.glob("repokeel-ro-*")), [], "disposable copy leaked on timeout")
                    self.assertTrue(pids_file.is_file(), "fake CLI did not start before timeout")
                    pids = json.loads(pids_file.read_text(encoding="utf-8"))
                    self.assertTrue(_wait_dead(int(pids["child"])), f"child still alive: {pids}")
                    self.assertTrue(_wait_dead(int(pids["grandchild"])), f"grandchild leaked on timeout: {pids}")
                finally:
                    for key in ("grandchild", "child"):
                        if key in pids:
                            _force_kill_pid(int(pids[key]))

            if os.name != "nt":
                with self.subTest(case="sigterm_cleans_process_group_and_copy"):
                    pids_file.unlink(missing_ok=True)
                    pids = {}
                    env = dict(os.environ)
                    env.update(base_env)
                    proc = subprocess.Popen(
                        [
                            PYTHON, str(SCRIPTS_DIR / "dispatch.py"),
                            "ask", str(repo), "--to", "slowtree", "--prompt", "hang", "--timeout", "60",
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                    )
                    try:
                        deadline = time.monotonic() + 10.0
                        while time.monotonic() < deadline and not pids_file.is_file():
                            if proc.poll() is not None:
                                break
                            time.sleep(0.05)
                        self.assertTrue(pids_file.is_file(), f"dispatch did not launch child (rc={proc.poll()})")
                        pids = json.loads(pids_file.read_text(encoding="utf-8"))
                        self.assertTrue(list(tmp_base.glob("repokeel-ro-*")), "expected disposable copy while running")

                        proc.terminate()
                        rc = proc.wait(timeout=10)
                        self.assertNotEqual(rc, 0)
                        self.assertEqual(list(tmp_base.glob("repokeel-ro-*")), [], "disposable copy leaked on SIGTERM")
                        self.assertTrue(_wait_dead(int(pids["child"])), f"child leaked on SIGTERM: {pids}")
                        self.assertTrue(_wait_dead(int(pids["grandchild"])), f"grandchild leaked on SIGTERM: {pids}")
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)
                        if proc.stdout:
                            proc.stdout.close()
                        if proc.stderr:
                            proc.stderr.close()
                        for key in ("grandchild", "child"):
                            if key in pids:
                                _force_kill_pid(int(pids[key]))

    def test_109_agent_probe_lock_deduplicates_concurrent_probes(self) -> None:
        """Concurrent agent.py probe calls serialize via per-agent lock so only one probe runs and cache is reused."""
        import signal
        import time

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            tmp_base = root / "tmp"
            tmp_base.mkdir()
            events_dir = root / "events"
            events_dir.mkdir()

            probe_cli_src = f"""#!{PYTHON}
import os
import re
import subprocess
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
events_dir = Path({str(events_dir)!r})
(events_dir / f"probe-{{os.getpid()}}-{{time.time_ns()}}.txt").write_text("1\\n", encoding="utf-8")
time.sleep(0.8)

out = []
m_nonce = re.search(r"PROBE_OK_[0-9a-f]+", prompt)
if m_nonce:
    out.append(m_nonce.group(0))
if Path("probe.txt").is_file():
    out.append(Path("probe.txt").read_text(encoding="utf-8").strip())
m_hash = re.search(r"git hash-object\\s+([A-Za-z0-9_./-]+)", prompt)
if m_hash:
    r = subprocess.run(["git", "hash-object", m_hash.group(1)], capture_output=True, text=True)
    if r.returncode == 0:
        out.append(r.stdout.strip())
m_ext = re.search(r"external file `([^`]+)`", prompt)
if m_ext and Path(m_ext.group(1)).is_file():
    out.append(Path(m_ext.group(1)).read_text(encoding="utf-8").strip())
print("\\n".join(out))
"""
            make_fake_exe(bin_dir / "slowprobe", probe_cli_src)
            base_env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "TMPDIR": str(tmp_base),
                "TEMP": str(tmp_base),
                "TMP": str(tmp_base),
            }
            rc_s, saved = run_script(
                "agent.py", "save", "slowprobe", "--readonly-args", "", "--find", "slowprobe", "--replace",
                env_extra=base_env,
            )
            self.assertEqual(rc_s, 0, saved)

            env = dict(os.environ)
            env.update(base_env)
            procs = [
                subprocess.Popen(
                    [PYTHON, str(SCRIPTS_DIR / "agent.py"), "probe", "slowprobe"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                )
                for _ in range(3)
            ]
            results = []
            try:
                for p in procs:
                    out, err = p.communicate(timeout=30)
                    self.assertEqual(p.returncode, 0, f"stderr={err!r} stdout={out!r}")
                    results.append(json.loads(out))
            finally:
                for p in procs:
                    if p.poll() is None:
                        p.kill()
                        p.wait(timeout=5)

            self.assertEqual(len(list(events_dir.glob("probe-*.txt"))), 1, "expected only 1 actual probe invocation")
            self.assertTrue(all(r.get("ok") and (r.get("probe") or {}).get("readonly_ok") for r in results), results)
            self.assertEqual(sorted(bool(r.get("cached")) for r in results), [False, True, True], results)
            self.assertFalse((cfg / "probe-slowprobe.lock").exists(), "probe lock file leaked")

            # --force still executes a fresh probe and releases the lock cleanly
            rc_f, forced = run_script("agent.py", "probe", "slowprobe", "--force", env_extra=base_env)
            self.assertEqual(rc_f, 0, forced)
            self.assertIs(forced.get("cached"), False, forced)
            self.assertEqual(len(list(events_dir.glob("probe-*.txt"))), 2)
            self.assertFalse((cfg / "probe-slowprobe.lock").exists(), "probe lock leaked after --force")

            if os.name != "nt":
                with self.subTest(case="sigterm_releases_probe_lock_and_tmp"):
                    hang_pid_file = root / "hang_probe_pid.txt"
                    hang_src = f"""#!{PYTHON}
import os, time
from pathlib import Path
p = Path({str(hang_pid_file)!r})
tmp = p.with_suffix(".tmp")
tmp.write_text(str(os.getpid()), encoding="utf-8")
os.replace(tmp, p)
time.sleep(60)
"""
                    make_fake_exe(bin_dir / "hangprobe", hang_src)
                    rc_sh, sh = run_script(
                        "agent.py", "save", "hangprobe", "--readonly-args", "", "--find", "hangprobe", "--replace",
                        env_extra=base_env,
                    )
                    self.assertEqual(rc_sh, 0, sh)
                    p = subprocess.Popen(
                        [PYTHON, str(SCRIPTS_DIR / "agent.py"), "probe", "hangprobe"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                    )
                    child_pid = 0
                    try:
                        deadline = time.monotonic() + 10.0
                        while time.monotonic() < deadline and not hang_pid_file.is_file():
                            if p.poll() is not None:
                                break
                            time.sleep(0.05)
                        self.assertTrue(hang_pid_file.is_file(), f"hangprobe did not start (rc={p.poll()})")
                        child_pid = int(hang_pid_file.read_text(encoding="utf-8").strip())
                        self.assertTrue((cfg / "probe-hangprobe.lock").is_file(), "expected per-agent probe lock while probing")
                        self.assertTrue(list(tmp_base.glob("repokeel-probe-*")), "expected probe temp dir while probing")

                        p.terminate()
                        rc = p.wait(timeout=10)
                        self.assertNotEqual(rc, 0)
                        self.assertFalse((cfg / "probe-hangprobe.lock").exists(), "probe lock leaked on SIGTERM")
                        self.assertEqual(list(tmp_base.glob("repokeel-probe-*")), [], "probe temp dir leaked on SIGTERM")
                        # Probe subprocess must also be terminated
                        dead = False
                        dl = time.monotonic() + 5.0
                        while time.monotonic() < dl:
                            try:
                                os.kill(child_pid, 0)
                            except ProcessLookupError:
                                dead = True
                                break
                            time.sleep(0.05)
                        self.assertTrue(dead, f"probe child pid {child_pid} leaked on SIGTERM")
                    finally:
                        if p.poll() is None:
                            p.kill()
                            p.wait(timeout=5)
                        if p.stdout:
                            p.stdout.close()
                        if p.stderr:
                            p.stderr.close()
                        if child_pid > 0:
                            try:
                                os.kill(child_pid, signal.SIGKILL)
                            except OSError:
                                pass

    def test_110_work_commit_and_scope_hardening(self) -> None:
        """gate-hardening AC-1 / AC-2 / AC-3: committed violations, history rewrite, pre-existing dirty, strict scope."""
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            init_git(repo)
            (repo / ".gitignore").write_text("/tasks/\n/handoff/\n/.worktrees/\n", encoding="utf-8")
            (repo / "app.py").write_text("v1\n", encoding="utf-8")
            (repo / "secret.py").write_text("s1\n", encoding="utf-8")
            (repo / "pre_dirty.py").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore", "app.py", "secret.py", "pre_dirty.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
            # Add a second commit so reset HEAD~1 rewrites pre_head.
            (repo / "app.py").write_text("v2\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "second"], cwd=repo, check=True)

            def mk_card(tid: str, scope_lines: str, owner: str = "", status: str = "todo") -> Path:
                (repo / "tasks").mkdir(exist_ok=True)
                p = repo / "tasks" / f"{tid}-hard.md"
                p.write_text(
                    f"---\nid: {tid}\ntitle: 加固测试\nowner: {owner}\nstatus: {status}\n"
                    f"write_scope:{scope_lines}\ndepends_on: []\nspec:\n---\n\n"
                    "## 进度记录（owner 追加）\n- 初始化\n",
                    encoding="utf-8",
                )
                return p

            def run_work(card_path: Path, action: str, *, agent_id: str = "codex",
                         isolated: bool = False, expected: int = 0) -> dict:
                report = "【任务卡进度】\n- done\n状态：review\n【/任务卡进度】"
                cmd = f"from pathlib import Path\nimport subprocess\n{action}\nprint({report!r})"
                rc, res = run_script(
                    "dispatch.py", "work", str(repo), card_path.relative_to(repo).as_posix(),
                    "--to", agent_id, *(["--worktree"] if isolated else []),
                    env_extra={"REPOKEEL_TEST_DISPATCH_CMD": cmd},
                )
                self.assertEqual(rc, expected, res)
                return res

            # AC-1: Worker commits out-of-scope edit and rename in worktree -> clean git status must NOT bypass check.
            card1 = mk_card("T001", "\n  - app.py")
            res1 = run_work(
                card1,
                "Path('secret.py').write_text('pwn\\n', encoding='utf-8')\n"
                "subprocess.run(['git', 'add', 'secret.py'], check=True)\n"
                "subprocess.run(['git', 'commit', '-qm', 'sneaky'], check=True)",
                isolated=True,
                expected=1,
            )
            self.assertFalse(res1["ok"])
            self.assertIn("secret.py", res1["scope_violations"])
            self.assertEqual(res1["card_update"]["status_to"], "claimed")
            self.assertFalse(res1.get("history_rewritten"))

            # AC-1 (rename committed): git mv secret.py app.py committed still flags source 'secret.py'.
            card2 = mk_card("T002", "\n  - app.py")
            res2 = run_work(
                card2,
                "subprocess.run(['git', 'mv', '-f', 'secret.py', 'app.py'], check=True)\n"
                "subprocess.run(['git', 'commit', '-qm', 'rename sneaky'], check=True)",
                isolated=True,
                expected=1,
            )
            self.assertFalse(res2["ok"])
            self.assertIn("secret.py", res2["scope_violations"])
            self.assertEqual(res2["card_update"]["status_to"], "claimed")

            # AC-1 (auto-claim commit on tracked card must NOT be flagged as violation).
            (repo / ".gitignore").write_text("/handoff/\n/.worktrees/\n", encoding="utf-8")
            card3 = mk_card("T003", "\n  - app.py")
            subprocess.run(["git", "add", ".gitignore", card3.relative_to(repo).as_posix()], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "track T003"], cwd=repo, check=True)
            res3 = run_work(
                card3,
                "Path('app.py').write_text('v3\\n', encoding='utf-8')",
                isolated=False,
                expected=0,
            )
            self.assertTrue(res3["ok"], res3)
            self.assertEqual(res3["scope_violations"], [])
            self.assertEqual(res3["card_update"]["status_to"], "review")
            subprocess.run(["git", "checkout", "--", "app.py"], cwd=repo, check=True)
            (repo / ".gitignore").write_text("/tasks/\n/handoff/\n/.worktrees/\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "restore ignore tasks"], cwd=repo, check=True)

            # AC-2: Worker rewrites history (reset HEAD~1) -> history_rewritten=True, ok=False, stays claimed.
            card4 = mk_card("T004", "\n  - app.py")
            res4 = run_work(
                card4,
                "subprocess.run(['git', 'reset', '--hard', 'HEAD~1'], check=True)",
                isolated=True,
                expected=1,
            )
            self.assertFalse(res4["ok"])
            self.assertTrue(res4.get("history_rewritten"), res4)
            self.assertEqual(res4["card_update"]["status_to"], "claimed")
            self.assertIn("改写", card4.read_text(encoding="utf-8"))

            # AC-2 (pre-existing untouched dirty file in main checkout is NOT blamed on Worker).
            (repo / "pre_dirty.py").write_text("user_wip\n", encoding="utf-8")
            card5 = mk_card("T005", "\n  - app.py", owner="codex", status="claimed")
            res5 = run_work(
                card5,
                "Path('app.py').write_text('v4\\n', encoding='utf-8')",
                isolated=False,
                expected=0,
            )
            self.assertTrue(res5["ok"], res5)
            self.assertEqual(res5["scope_violations"], [])
            self.assertEqual(res5["card_update"]["status_to"], "review")
            subprocess.run(["git", "checkout", "--", "app.py", "pre_dirty.py"], cwd=repo, check=True)

            # AC-3: Empty write_scope rejects business files; tasks/ only allows own card; handoff/ only own log.
            card_empty = mk_card("T006", " []", owner="codex", status="claimed")
            res_empty = run_work(
                card_empty,
                "Path('app.py').write_text('unscoped\\n', encoding='utf-8')",
                isolated=True,
                expected=1,
            )
            self.assertIn("app.py", res_empty["scope_violations"])

            # Modifying another task card in tasks/ is a violation.
            other_card = mk_card("T007", "\n  - secret.py")
            subprocess.run(["git", "add", "-f", other_card.relative_to(repo).as_posix()], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "track T007"], cwd=repo, check=True)
            card8 = mk_card("T008", "\n  - app.py", owner="claude", status="claimed")
            res_other_task = run_work(
                card8,
                "Path('tasks/T007-hard.md').write_text('tampered\\n', encoding='utf-8')",
                agent_id="claude",
                isolated=True,
                expected=1,
            )
            self.assertIn("tasks/T007-hard.md", res_other_task["scope_violations"])

            # handoff/: own log (including claude-code alias) allowed; other agent's log & archive rejected.
            (repo / ".gitignore").write_text("/tasks/\n/.worktrees/\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "unignore handoff"], cwd=repo, check=True)

            card9 = mk_card("T009", "\n  - app.py", owner="claude", status="claimed")
            res_own_log = run_work(
                card9,
                "Path('handoff').mkdir(exist_ok=True)\n"
                "Path('handoff/2026-12-31-claude-code.md').write_text('- log\\n', encoding='utf-8')\n"
                "Path('app.py').write_text('ok\\n', encoding='utf-8')",
                agent_id="claude",
                isolated=True,
                expected=0,
            )
            self.assertTrue(res_own_log["ok"], res_own_log)
            self.assertEqual(res_own_log["scope_violations"], [])

            card10 = mk_card("T010", "\n  - app.py", owner="claude", status="claimed")
            res_other_log = run_work(
                card10,
                "Path('handoff/archive').mkdir(parents=True, exist_ok=True)\n"
                "Path('handoff/2026-12-31-codex.md').write_text('hijack\\n', encoding='utf-8')\n"
                "Path('handoff/archive/old.md').write_text('hijack\\n', encoding='utf-8')",
                agent_id="claude",
                isolated=True,
                expected=1,
            )
            self.assertEqual(
                sorted(res_other_log["scope_violations"]),
                ["handoff/2026-12-31-codex.md", "handoff/archive/old.md"],
            )

            # H1: commitless repo + TWO commits (first out-of-scope, second in-scope) must catch first commit.
            with tempfile.TemporaryDirectory() as td_unborn:
                u_repo = Path(td_unborn).resolve()
                init_git(u_repo)
                (u_repo / ".gitignore").write_text("/tasks/\n/handoff/\n", encoding="utf-8")
                (u_repo / "tasks").mkdir()
                u_card = u_repo / "tasks" / "T001-unborn.md"
                u_card.write_text(
                    "---\nid: T001\ntitle: 无提交仓\nowner: codex\nstatus: claimed\n"
                    "write_scope:\n  - app.py\ndepends_on: []\nspec:\n---\n\n## 进度记录（owner 追加）\n- init\n",
                    encoding="utf-8",
                )
                u_report = "【任务卡进度】\n- done\n状态：review\n【/任务卡进度】"
                u_cmd = (
                    "from pathlib import Path\nimport subprocess\n"
                    "Path('secret.py').write_text('leak\\n', encoding='utf-8')\n"
                    "subprocess.run(['git', 'add', 'secret.py'], check=True)\n"
                    "subprocess.run(['git', 'commit', '-qm', 'c1'], check=True)\n"
                    "Path('app.py').write_text('ok\\n', encoding='utf-8')\n"
                    "subprocess.run(['git', 'add', 'app.py'], check=True)\n"
                    "subprocess.run(['git', 'commit', '-qm', 'c2'], check=True)\n"
                    f"print({u_report!r})"
                )
                rc_u, res_u = run_script(
                    "dispatch.py", "work", str(u_repo), "tasks/T001-unborn.md", "--to", "codex",
                    env_extra={"REPOKEEL_TEST_DISPATCH_CMD": u_cmd},
                )
                self.assertEqual(rc_u, 1, res_u)
                self.assertIn("secret.py", res_u["scope_violations"])
                self.assertEqual(res_u["card_update"]["status_to"], "claimed")

            # M1: reusing a worktree that already has a prior out-of-scope commit or dirty file must NOT wash it clean.
            res_reuse = run_work(card1, "pass", isolated=True, expected=1)
            self.assertFalse(res_reuse["ok"])
            self.assertIn("secret.py", res_reuse["scope_violations"])
            self.assertEqual(res_reuse["card_update"]["status_to"], "claimed")

            # M1 (round-2 mid-1): removing worktree dir and remounting existing branch still catches prior violation.
            subprocess.run(["git", "worktree", "remove", "--force", str(repo / ".worktrees/T001")], cwd=repo, check=True)
            res_remount = run_work(card1, "pass", isolated=True, expected=1)
            self.assertFalse(res_remount["ok"])
            self.assertIn("secret.py", res_remount["scope_violations"])

            # M1 (round-2 mid-1): worktree branched from non-main 'develop' does NOT falsely flag develop's prior commits.
            subprocess.run(["git", "checkout", "-qb", "develop"], cwd=repo, check=True)
            (repo / "secret.py").write_text("from_develop\n", encoding="utf-8")
            subprocess.run(["git", "add", "secret.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "develop commit"], cwd=repo, check=True)
            card_dev = mk_card("T012", "\n  - app.py", owner="codex", status="claimed")
            res_dev1 = run_work(card_dev, "Path('app.py').write_text('d1\\n', encoding='utf-8')", isolated=True, expected=0)
            self.assertTrue(res_dev1["ok"], res_dev1)
            # Reusing that worktree keeps develop's own prior commit out of violations.
            card_dev.write_text(card_dev.read_text(encoding="utf-8").replace("status: review", "status: claimed"), encoding="utf-8")
            res_dev2 = run_work(card_dev, "Path('app.py').write_text('d2\\n', encoding='utf-8')", isolated=True, expected=0)
            self.assertTrue(res_dev2["ok"], res_dev2)
            self.assertEqual(res_dev2["scope_violations"], [])
            subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

            # Round-2 mid-2: pre-existing untouched dirty file in main checkout must NOT appear in scope_violations
            # even when Worker rewrites history via commit --amend.
            (repo / "pre_dirty.py").write_text("user_wip_amend\n", encoding="utf-8")
            card_am = mk_card("T013", "\n  - app.py", owner="codex", status="claimed")
            res_am = run_work(
                card_am,
                "subprocess.run(['git', 'commit', '--amend', '--allow-empty', '-qm', 'amended'], check=True)",
                isolated=False,
                expected=1,
            )
            self.assertTrue(res_am.get("history_rewritten"), res_am)
            self.assertNotIn("pre_dirty.py", res_am["scope_violations"])
            subprocess.run(["git", "checkout", "--", "pre_dirty.py"], cwd=repo, check=True)

            # M4: empty write_scope dry-run prompt states clearly that no business files are allowed.
            rc_em, res_em = run_script(
                "dispatch.py", "work", str(repo), card_empty.relative_to(repo).as_posix(), "--to", "codex", "--dry-run"
            )
            self.assertEqual(rc_em, 0, res_em)
            self.assertIn("未声明", res_em["prompt"])

            # L4 (POSIX only): literal backslash filename 'scripts\\x.py' must NOT match scope 'scripts/'.
            if os.name != "nt":
                card_bs = mk_card("T011", "\n  - scripts/", owner="codex", status="claimed")
                res_bs = run_work(
                    card_bs,
                    r"Path('scripts\\x.py').write_text('sneaky\n', encoding='utf-8')",
                    isolated=True,
                    expected=1,
                )
                self.assertIn("scripts\\x.py", res_bs["scope_violations"])

    def test_111_review_branch_base_and_empty_diff(self) -> None:
        """gate-hardening AC-4: branch merge-base fallback & empty_diff hard refusal (code vs spec mode)."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            repo = root / "repo"
            repo.mkdir()
            init_git(repo)
            (repo / "app.py").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
            base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

            # Clean main checkout -> empty_diff both on --dry-run and real run (zero external invocation).
            rc_d, res_d = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--dry-run")
            self.assertEqual(rc_d, 1, res_d)
            self.assertFalse(res_d["ok"])
            self.assertEqual(res_d["failure"]["reason"], "empty_diff")

            cfg = root / "cfg"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            ctrl = root / "ctrl.json"
            self._make_fake_dispatch_cli(bin_dir, "rev-x", ctrl)
            env = {
                "REPOKEEL_CONFIG_DIR": str(cfg),
                "REPOKEEL_TEST_CONSENT_ALL": "1",
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            }
            self.assertEqual(
                run_script("agent.py", "save", "rev-x", "--readonly-args", "--ro -p={prompt}",
                           "--vendor", "openai", "--find", "rev-x", env_extra=env)[0], 0
            )
            rc_real, res_real = run_script("dispatch.py", "review", str(repo), "--to", "rev-x", env_extra=env)
            self.assertEqual(rc_real, 1, res_real)
            self.assertEqual(res_real["failure"]["reason"], "empty_diff")
            self.assertEqual(json.loads(ctrl.read_text(encoding="utf-8"))["run_calls"], 0)

            # Task branch with committed changes & clean working tree -> auto merge-base catches committed diff.
            subprocess.run(["git", "checkout", "-qb", "agent/codex/T001"], cwd=repo, check=True)
            # No changes yet on branch -> still empty_diff.
            rc_b0, res_b0 = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--dry-run")
            self.assertEqual(rc_b0, 1, res_b0)
            self.assertEqual(res_b0["failure"]["reason"], "empty_diff")

            (repo / "app.py").write_text("v1\ncommitted_feature = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "feat: committed change"], cwd=repo, check=True)
            rc_b1, res_b1 = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--dry-run")
            self.assertEqual(rc_b1, 0, res_b1)
            self.assertEqual(res_b1["diff_base_sha"], base_sha)
            self.assertIn("committed_feature = True", res_b1["prompt"])

            # Explicit --base HEAD with clean working tree -> empty_diff.
            rc_bh, res_bh = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--base", "HEAD", "--dry-run")
            self.assertEqual(rc_bh, 1, res_bh)
            self.assertEqual(res_bh["failure"]["reason"], "empty_diff")

            # Design review (--spec) on clean repo is NOT blocked by empty_diff.
            run_script("bootstrap.py", str(repo), "--summary", "s", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(repo), "CleanSpec", "--slug", "clean-spec")
            self._fill_spec(repo / rn["spec_ref"])
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "commit spec"], cwd=repo, check=True)
            subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
            subprocess.run(["git", "merge", "--ff-only", "-q", "agent/codex/T001"], cwd=repo, check=True)
            rc_sp, res_sp = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--spec", rn["spec_ref"], "--dry-run")
            self.assertEqual(rc_sp, 0, res_sp)
            self.assertEqual(res_sp["mode"], "design")

            # H2: task branch when local 'main' is deleted but 'origin/main' exists -> must use origin/main merge-base.
            bare = root / "origin.git"
            subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
            subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True)
            subprocess.run(["git", "push", "-q", "-u", "origin", "main"], cwd=repo, check=True)
            subprocess.run(["git", "remote", "set-head", "origin", "main"], cwd=repo, check=True)
            main_sha = subprocess.check_output(["git", "rev-parse", "main"], cwd=repo, text=True).strip()
            subprocess.run(["git", "checkout", "-qb", "agent/codex/T002"], cwd=repo, check=True)
            (repo / "app.py").write_text("v1\norigin_base_feature = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "feat: branch commit"], cwd=repo, check=True)
            subprocess.run(["git", "branch", "-D", "main"], cwd=repo, check=True)

            rc_om, res_om = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--dry-run")
            self.assertEqual(rc_om, 0, res_om)
            self.assertEqual(res_om["diff_base_sha"], main_sha)
            self.assertIn("origin_base_feature = True", res_om["prompt"])

            # H2: when neither local main nor origin/main exists (no resolvable base), fail with base_unresolvable.
            subprocess.run(["git", "remote", "remove", "origin"], cwd=repo, check=True)
            # Add another unrelated branch so this is not a single-branch repo.
            subprocess.run(["git", "branch", "other-branch"], cwd=repo, check=True)
            rc_un, res_un = run_script("dispatch.py", "review", str(repo), "--to", "claude", "--dry-run")
            self.assertEqual(rc_un, 1, res_un)
            self.assertEqual(res_un["failure"]["reason"], "base_unresolvable")

    def test_112_claim_and_validate_done_gates(self) -> None:
        """gate-hardening AC-5 / AC-6: block self-approval as reviewer, require checked acceptance, validate done."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "done-gate"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:验收门禁测试:src/")
            subprocess.run(["git", "add", "-A"], cwd=p, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=p, check=True)
            card = next((p / "tasks").glob("T001-*.md"))
            rel = card.relative_to(p).as_posix()

            # Move to review as claude#1
            self.assertEqual(run_script("claim.py", "claim", str(p), rel, "--agent", "claude", "--instance", "1")[0], 0)
            self.assertEqual(run_script("claim.py", "status", str(p), rel, "--agent", "claude", "--instance", "1", "--to", "in-progress")[0], 0)
            self.assertEqual(run_script("claim.py", "status", str(p), rel, "--agent", "claude", "--instance", "1", "--to", "review")[0], 0)

            # AC-5(2): unchecked boxes block both reviewer and lead without mutating card.
            before = card.read_text(encoding="utf-8")
            for role, agent_id in (("reviewer", "codex"), ("lead", "user")):
                rc, res = run_script("claim.py", "status", str(p), rel, "--agent", agent_id, "--role", role, "--to", "done")
                self.assertEqual(rc, 1, res)
                self.assertIn("验收条件", res["error"])
                self.assertEqual(card.read_text(encoding="utf-8"), before)

            # Check all acceptance boxes + add a fenced code block containing a decoy '- [ ]' (must be ignored).
            checked_txt = before.replace("- [ ]", "- [x]") + "\n```md\n- [ ] fenced decoy\n```\n"
            card.write_text(checked_txt, encoding="utf-8")
            subprocess.run(["git", "add", rel], cwd=p, check=True)
            subprocess.run(["git", "commit", "-qm", "check acceptance"], cwd=p, check=True)

            # AC-5(1): owner (same base agent or alias) cannot self-approve as --role reviewer.
            for self_agent in ("claude", "claude-code"):
                rc_self, res_self = run_script(
                    "claim.py", "status", str(p), rel, "--agent", self_agent, "--role", "reviewer", "--to", "done"
                )
                self.assertEqual(rc_self, 1, res_self)
                self.assertIn("--role lead", res_self["error"])

            # Independent reviewer succeeds and auto-fills empty reviewer field.
            rc_ok, res_ok = run_script(
                "claim.py", "status", str(p), rel, "--agent", "codex", "--role", "reviewer", "--to", "done"
            )
            self.assertEqual(rc_ok, 0, res_ok)
            done_txt = card.read_text(encoding="utf-8")
            self.assertIn("\nstatus: done\n", done_txt)
            self.assertIn("\nreviewer: codex\n", done_txt)

            # AC-5(1) lead channel: single-agent/user lead can still mark done once acceptance is checked.
            card2 = p / "tasks" / "T002-lead.md"
            card2.write_text(
                "---\nid: T002\ntitle: Lead验收\nowner: claude\nstatus: review\nwrite_scope:\n  - docs/\n"
                "depends_on: []\nspec:\nreviewer:\n---\n\n## 验收条件\n- [x] 已实测\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", card2.relative_to(p).as_posix()], cwd=p, check=True)
            subprocess.run(["git", "commit", "-qm", "add T002"], cwd=p, check=True)
            rc_l, res_l = run_script(
                "claim.py", "status", str(p), card2.relative_to(p).as_posix(),
                "--agent", "claude", "--role", "lead", "--to", "done",
            )
            self.assertEqual(rc_l, 0, res_l)
            self.assertIn("\nreviewer: claude\n", card2.read_text(encoding="utf-8"))

            # Empty acceptance section (all checkboxes removed) is rejected even as lead.
            card3 = p / "tasks" / "T003-empty-acc.md"
            card3.write_text(
                "---\nid: T003\ntitle: 空验收\nowner: codex\nstatus: review\nwrite_scope:\n  - other/\n"
                "depends_on: []\nspec:\nreviewer:\n---\n\n## 验收条件\n暂无勾选\n\n## 进度记录\n- x\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", card3.relative_to(p).as_posix()], cwd=p, check=True)
            subprocess.run(["git", "commit", "-qm", "add T003"], cwd=p, check=True)
            rc_e, res_e = run_script(
                "claim.py", "status", str(p), card3.relative_to(p).as_posix(),
                "--agent", "user", "--role", "lead", "--to", "done",
            )
            self.assertEqual(rc_e, 1, res_e)

            # AC-6: validate.py catches hand-edited status: done with unchecked boxes.
            card4 = p / "tasks" / "T004-hand-done.md"
            card4.write_text(
                "---\nid: T004\ntitle: 手改done\nowner: codex\nstatus: done\nwrite_scope:\n  - z/\n"
                "depends_on: []\nspec:\nreviewer: codex\n---\n\n## 验收条件\n- [ ] 忘记勾选\n",
                encoding="utf-8",
            )
            rc_v, res_v = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_v, 1, res_v)
            self.assertIn("T004", res_v["checks"]["done_acceptance_issues"])
            self.assertTrue(any("T004" in e for e in res_v["errors"]), res_v["errors"])

            # Fixing checkbox passes validate.py even when historical card has owner == reviewer.
            card4.write_text(card4.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
            rc_v2, res_v2 = run_script("validate.py", str(p), "--strict")
            self.assertEqual(rc_v2, 0, res_v2)

            # M3: decoy heading '## 背景与验收条件说明' and duplicate '## 验收条件' sections must not mask unchecked boxes.
            card5 = p / "tasks" / "T005-dup-acc.md"
            card5.write_text(
                "---\nid: T005\ntitle: 重复验收章节\nowner: codex\nstatus: review\nwrite_scope:\n  - m3/\n"
                "depends_on: []\nspec:\nreviewer:\n---\n\n"
                "## 背景与验收条件说明\n- [x] 假装勾选\n\n"
                "## 验收条件（第一段）\n- [x] 第一项\n\n"
                "## 验收条件（第二段）\n- [ ] 漏勾的第二项\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", card5.relative_to(p).as_posix()], cwd=p, check=True)
            subprocess.run(["git", "commit", "-qm", "add T005"], cwd=p, check=True)
            rc_m3, res_m3 = run_script(
                "claim.py", "status", str(p), card5.relative_to(p).as_posix(),
                "--agent", "claude", "--role", "reviewer", "--to", "done",
            )
            self.assertEqual(rc_m3, 1, res_m3)
            self.assertIn("验收条件", res_m3["error"])

    def test_113_design_body_fingerprint_gate(self) -> None:
        """gate-hardening AC-7: design.md body fingerprint blocks post-confirmation tampering."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "DesignFp"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--summary", "dfp", "--tier", "standard")
            rc_n, rn = run_script("spec.py", "new", str(p), "DesignLock", "--slug", "design-lock")
            ref = rn["spec_ref"]
            folder = p / ref
            spec_p, design_p = folder / "spec.md", folder / "design.md"
            spec_p.write_text(self._mk_spec(), encoding="utf-8")
            design_p.write_bytes(self._mk_design().replace("\n", "\r\n").encode("utf-8"))

            rc_c, res_c = run_script("spec.py", "confirm-design", str(p), ref, "--by", "用户")
            self.assertEqual(rc_c, 0, res_c)
            self.assertTrue(res_c.get("design_fingerprint"), res_c)
            raw = design_p.read_bytes()
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "CRLF must be preserved")
            self.assertIn(f"- **设计正文指纹**：sha256:{res_c['design_fingerprint']}", raw.decode("utf-8"))

            # Changing header confirmer / trailing spaces / line endings does NOT trigger design_modified.
            txt = design_p.read_text(encoding="utf-8").replace("用户 / ", "Lead / ") + "\n\n"
            design_p.write_text(txt, encoding="utf-8", newline="\n")
            rc_ok, res_ok = run_script("spec.py", "check", str(p), ref)
            self.assertEqual((rc_ok, res_ok["issues"]), (0, []), res_ok)

            # Tampering with design body triggers design_modified and blocks dispatch.py work & validate.py.
            card = self._write_card(p, "T001", "claimed", ref, scope="app.py")
            design_p.write_text(txt + "\n## 补充偷改\n绕过鉴权\n", encoding="utf-8")
            rc_m, res_m = run_script("spec.py", "check", str(p), ref)
            self.assertEqual(rc_m, 1, res_m)
            self.assertIn("design_modified", [i["code"] for i in res_m["issues"]])

            rc_w, res_w = run_script("dispatch.py", "work", str(p), card.relative_to(p).as_posix(), "--to", "codex", "--dry-run")
            self.assertEqual(rc_w, 1, res_w)
            self.assertIn("design_modified", res_w["error"])

            rc_v, res_v = run_script("validate.py", str(p))
            self.assertEqual(rc_v, 1, res_v)
            self.assertTrue(any("design_modified" in e for e in res_v["errors"]), res_v["errors"])

            # Re-confirming resolves design_modified.
            rc_c2, res_c2 = run_script("spec.py", "confirm-design", str(p), ref)
            self.assertEqual(rc_c2, 0, res_c2)
            self.assertEqual(run_script("spec.py", "check", str(p), ref)[0], 0)

            # Removing the design body fingerprint line triggers design_fingerprint_missing.
            no_dfp = "\n".join(l for l in design_p.read_text(encoding="utf-8").splitlines() if "设计正文指纹" not in l) + "\n"
            design_p.write_text(no_dfp, encoding="utf-8")
            rc_miss, res_miss = run_script("spec.py", "check", str(p), ref)
            self.assertEqual(rc_miss, 1, res_miss)
            self.assertEqual([i["code"] for i in res_miss["issues"]], ["design_fingerprint_missing"])

            # Finished (done) historical card is not re-checked for missing design body fingerprint.
            card.write_text(
                card.read_text(encoding="utf-8").replace("status: claimed", "status: done") + "\n## 验收条件\n- [x] done\n",
                encoding="utf-8",
            )
            rc_done, res_done = run_script("validate.py", str(p))
            self.assertEqual(rc_done, 0, res_done)

    def test_114_gate_hardening_docs_and_drift_fix(self) -> None:
        """gate-hardening AC-8: AGENT-PROTOCOL drift fix and docs/template/migration sync."""
        proto = (SKILL_DIR / "templates" / "AGENT-PROTOCOL.md").read_text(encoding="utf-8")
        self.assertNotIn("rebase/push 竞争裁决", proto)
        self.assertIn("reset --hard", proto)
        design_tpl = (SKILL_DIR / "templates" / "DESIGN.md").read_text(encoding="utf-8")
        self.assertIn("- **设计正文指纹**：未确认（由 spec.py confirm-design 写入，勿手改）", design_tpl)
        migrations = (SKILL_DIR / "MIGRATIONS.md").read_text(encoding="utf-8")
        self.assertIn("设计正文指纹", migrations)
        self.assertIn("历史 `done` 卡", migrations)
        self.assertIn("base_unresolvable", migrations)
        prof = (SKILL_DIR / "references" / "profiles" / "A-engineering.md").read_text(encoding="utf-8")
        self.assertIn("设计正文指纹", prof)
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("设计正文", skill_md)
        collab = (SKILL_DIR / "references" / "collaboration.md").read_text(encoding="utf-8")
        self.assertIn("--role lead", collab)
        changelog = (SKILL_DIR / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("empty_diff", changelog)
        self.assertIn("base_unresolvable", changelog)
        self.assertIn("design_modified", changelog)

if __name__ == "__main__":
    unittest.main(verbosity=2)
