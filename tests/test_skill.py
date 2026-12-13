#!/usr/bin/env python3
"""Regression test suite (28 scenarios + docs-CLI consistency lint) for RepoKeel v2.2.0."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
PYTHON = sys.executable

sys.path.insert(0, str(SCRIPTS_DIR))
from detect import CURRENT_VERSION, probe_symlink  # noqa: E402


def run_script(name: str, *args: str, env_extra: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    if env_extra:
        env.update(env_extra)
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
            for sub in ("claim", "renew", "status", "release", "resume", "handoff", "scan", "ask", "work", "review"):
                r = subprocess.run([PYTHON, str(py), sub, "--help"], capture_output=True, text=True)
                if r.returncode == 0:
                    flags |= set(re.findall(r"--[a-z][a-z0-9-]+", r.stdout))
            script_flags[py.name] = flags

        # 2. Verify docs only reference flags that exist in the corresponding script
        doc_files = [
            SKILL_DIR / "SKILL.md",
            SKILL_DIR / "README.md",
            SKILL_DIR / "README.en.md",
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
        readme_zh = (SKILL_DIR / "README.md").read_text(encoding="utf-8")
        readme_en = (SKILL_DIR / "README.en.md").read_text(encoding="utf-8")
        self.assertIn(f"{actual_tests} 场景", readme_zh)
        self.assertIn(f"{actual_tests} scenarios", readme_en)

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
        import dispatch as disp
        codex_ro = disp.build_command({"kind": "codex"}, "/bin/codex", readonly=True)
        codex_rw = disp.build_command({"kind": "codex"}, "/bin/codex", readonly=False)
        self.assertIn("read-only", codex_ro)
        self.assertIn("workspace-write", codex_rw)
        self.assertEqual(codex_rw[-1], "-")

        claude_ro = disp.build_command({"kind": "claude"}, "/bin/claude", readonly=True)
        claude_rw = disp.build_command({"kind": "claude"}, "/bin/claude", readonly=False)
        self.assertIn("--tools", claude_ro)
        self.assertIn("--permission-mode", claude_rw)
        self.assertIn("acceptEdits", claude_rw)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
