#!/usr/bin/env python3
"""Regression test suite (15 core & safety scenarios) for RepoKeel v2.0.1."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
PYTHON = sys.executable


def run_script(name: str, *args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [PYTHON, str(SCRIPTS_DIR / name), *args],
        capture_output=True,
        text=True,
    )
    out = proc.stdout.strip()
    data = json.loads(out) if out.startswith("{") else {"raw": out, "stderr": proc.stderr}
    return proc.returncode, data


def init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "tester"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "tester@local"], cwd=str(repo), check=True)


class TestAgentWorkspaceInit(unittest.TestCase):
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
            (p / "scripts").mkdir()  # Common engineering dir must NOT trigger Profile C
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

            # Without --upgrade, AGENTS.md is untouched
            rc_no, _ = run_script("bootstrap.py", str(p))
            self.assertEqual(rc_no, 0)
            self.assertEqual((p / "AGENTS.md").read_text(encoding="utf-8"), orig)

            # With --upgrade, header upgrades and custom content is preserved
            rc_u, _ = run_script("bootstrap.py", str(p), "--upgrade", "--tier", "parallel")
            self.assertEqual(rc_u, 0)
            after = (p / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("2026-12-13", after)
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
            p = Path(td) / "projects-oss" / "CoolTool"
            p.mkdir(parents=True)
            init_git(p)
            (p / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            orig_readme = "# CoolTool\n\nPublic README only.\n"
            (p / "README.md").write_text(orig_readme, encoding="utf-8")
            # Nested src/tasks/ must NOT be ignored by root-anchored /tasks/
            (p / "src" / "tasks").mkdir(parents=True)
            (p / "src" / "tasks" / "worker.py").write_text("def run(): pass\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "initial public"], cwd=str(p), check=True)

            rc_b, res = run_script("bootstrap.py", str(p), "--summary", "开源工具")
            self.assertEqual(rc_b, 0, res)
            self.assertEqual((p / "README.md").read_text(encoding="utf-8"), orig_readme)
            # Working tree must remain 100% clean in OSS exclude mode!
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

            diff_files = subprocess.check_output(
                ["git", "-c", "core.quotepath=false", "show", "--name-only", "--format=", "HEAD"], cwd=str(p), text=True
            ).splitlines()
            self.assertEqual(diff_files, [str(card)])

            # CRITICAL: Main index must have NO reverse-staged diff for the card, and unrelated.txt stays staged
            card_staged_diff = subprocess.check_output(
                ["git", "diff", "--cached", "--", str(card)], cwd=str(p), text=True
            ).strip()
            self.assertEqual(card_staged_diff, "", "Main index was not synced after isolated commit!")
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
            rc, _ = run_script("detect.py", str(p))
            self.assertEqual(rc, 0)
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
            # Point origin to a non-existent path so push fails
            subprocess.run(["git", "remote", "add", "origin", "/nonexistent/remote.git"], cwd=str(p), check=True)

            # Create dirty working tree changes that MUST survive push failure
            (p / "app.py").write_text("uncommitted_important_work\n", encoding="utf-8")
            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)
            rc, r = run_script("claim.py", "claim", str(p), str(card), "--agent", "codex", "--remote", "origin")
            self.assertEqual(rc, 2)
            self.assertFalse(r["ok"])
            self.assertEqual((p / "app.py").read_text(encoding="utf-8"), "uncommitted_important_work\n")

    def test_12_claim_state_machine_permissions_and_malformed_lease(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fsm"
            p.mkdir()
            init_git(p)
            run_script("bootstrap.py", str(p), "--tier", "parallel", "--tasks", "T001:状态机测试:src/")
            subprocess.run(["git", "add", "-A"], cwd=str(p), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(p), check=True)
            card = next((p / "tasks").glob("T001-*.md")).relative_to(p)

            # Claim -> in-progress -> review
            self.assertEqual(run_script("claim.py", "claim", str(p), str(card), "--agent", "alice")[0], 0)
            self.assertEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "alice", "--to", "in-progress")[0], 0)
            # Non-owner worker bob cannot move alice's task
            rc_bob, _ = run_script("claim.py", "status", str(p), str(card), "--agent", "bob", "--to", "review")
            self.assertNotEqual(rc_bob, 0)
            # Worker alice moves to review
            self.assertEqual(run_script("claim.py", "status", str(p), str(card), "--agent", "alice", "--to", "review")[0], 0)
            # Worker cannot mark done; reviewer can
            rc_wdone, _ = run_script("claim.py", "status", str(p), str(card), "--agent", "alice", "--role", "worker", "--to", "done")
            self.assertNotEqual(rc_wdone, 0)
            rc_rdone, _ = run_script("claim.py", "status", str(p), str(card), "--agent", "bob", "--role", "reviewer", "--to", "done")
            self.assertEqual(rc_rdone, 0)
            # Done task cannot be re-claimed
            rc_reclaim, _ = run_script("claim.py", "claim", str(p), str(card), "--agent", "alice")
            self.assertNotEqual(rc_reclaim, 0)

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
            p = Path(td) / "projects-oss" / "OssParallel"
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
