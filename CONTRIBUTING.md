# Contributing to RepoKeel

Thanks for helping improve RepoKeel!

RepoKeel stays intentionally lightweight: **Python 3.10+ standard library only**, zero external dependencies, cross-platform (macOS, Linux, Windows), and strictly focused on repository-side collaboration contracts, isolation boundaries, and quality gates.

## Before Opening a PR

1. **Keep scope lightweight**: RepoKeel is a single-repository contract and isolation base, not an outer orchestration engine (no task queues, daemons, cross-repo schedulers, or quota managers). If you're unsure whether a change fits, open an issue or discussion first.
2. **Use a dedicated branch**: Keep changes minimal and scoped. Never include secrets, API tokens, cookies, or machine-specific absolute paths.
3. **Add tests for new behavior or fixes**:
   - Regression tests live in `tests/test_skill.py` and must run completely offline (no live LLM calls).
   - For bug fixes, verify the new test fails on the old code first.
   - If you add or rename `test_*` methods, keep the scenario count in `README.md` and `README.zh-CN.md` in sync (`test_25` checks this automatically).
4. **Keep docs & CLI flags in sync**: `test_25_docs_cli_consistency_lint` checks that every CLI flag documented in `SKILL.md`, `README.md`, `README.zh-CN.md`, and `references/*.md` matches the actual `--help` output of `scripts/*.py`.
5. **Follow Conventional Commits**: e.g. `fix(dispatch): ...`, `feat(spec): ...`, `docs: ...`, `test: ...`.

## Running Checks Locally

```bash
# Run full offline regression suite
python3 tests/test_skill.py

# Check whitespace and diff hygiene
git diff --check
```

## Contributing a New CLI Template

To share a verified template for another local AI coding CLI (like `codex`, `claude`, `gemini`, or `agy`):

1. Verify read-only isolation with `python3 scripts/agent.py probe <id> --force` (zero mutated files in the disposable repo).
2. Open a [Feature Request / Template Proposal](https://github.com/tokgolich/RepoKeel/issues/new/choose) or PR updating `references/agents.md` (and `agents.json` if widely adopted), including the tested CLI version and OS.
