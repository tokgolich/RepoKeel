#!/usr/bin/env python3
"""Agent discovery, command templates, probing, consent, preferences and fallback authorization."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import secrets
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, TypeVar

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
DEFAULT_AGENTS_FILE = SKILL_DIR / "agents.json"

sys.path.insert(0, str(SCRIPT_DIR))
from _common import (  # noqa: E402
    TerminatedBySignal,
    config_dir,
    ensure_utf8_stdio,
    install_termination_handlers,
    main_worktree_root,
    run_process_group,
    validate_agent_name,
)

T = TypeVar("T")

STATE_VERSION = 1
LOCK_TIMEOUT_SECONDS = 5.0
PROBE_TIMEOUT_SECONDS = 120
PROBE_LOCK_GRACE_SECONDS = 30.0
MAX_ENTRIES_PER_DIR = 500
MAX_PROBE_MUTATIONS = 20
_IS_WINDOWS = os.name == "nt"
WINDOWS_REJECTED_EXTS = frozenset({".cmd", ".bat"})
SKIP_HASH_DIRS = {".git", "node_modules", "target", "__pycache__", ".venv", "venv", ".worktrees"}

# Known templates matching built-in agents.json (fallback for legacy `kind`-only entries in user agents.json).
KNOWN_KIND_TEMPLATES: dict[str, dict[str, Any]] = {
    "codex": {
        "vendor": "openai",
        "readonly_args": ["--search", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "{model_args}", "-"],
        "write_args": ["--search", "exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "{model_args}", "-"],
        "model_args": ["--model", "{model}"],
    },
    "claude": {
        "vendor": "anthropic",
        "readonly_args": ["-p", "{model_args}", "--tools", "Read,Grep,Glob,WebSearch,WebFetch,ToolSearch", "--allowedTools", "Read,Grep,Glob,WebSearch,WebFetch,ToolSearch"],
        "write_args": ["-p", "{model_args}", "--permission-mode", "acceptEdits", "--allowedTools", "Bash,WebSearch,WebFetch"],
        "model_args": ["--model", "{model}"],
    },
    "gemini": {
        "vendor": "google",
        "readonly_args": ["{model_args}"],
        "write_args": ["{model_args}", "--yolo"],
        "model_args": ["-m", "{model}"],
    },
}

_SAVE_VALUE_FLAGS = frozenset({"--readonly-args", "--write-args", "--model-args"})
_SAVE_KNOWN_FLAGS = frozenset({
    "--readonly-args", "--write-args", "--model-args",
    "--vendor", "--find", "--paths", "--name", "--replace",
    "-h", "--help",
})


class StateFileError(RuntimeError):
    """Raised when state.json or agents.json is corrupted and must not be overwritten."""


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _default_state() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "probes": {},
        "seen": {"agents": [], "commands": []},
        "projects": {},
        "readonly_tainted": {},
    }


def user_agents_file(cfg_dir: Path | None = None) -> Path:
    return (cfg_dir if cfg_dir is not None else config_dir()) / "agents.json"


def state_file(cfg_dir: Path | None = None) -> Path:
    return (cfg_dir if cfg_dir is not None else config_dir()) / "state.json"


def _read_lock_holder(lock_path: Path) -> str:
    try:
        st = lock_path.lstat()
        if not lock_path.is_symlink() and stat.S_ISREG(st.st_mode):
            with lock_path.open("r", encoding="utf-8", errors="replace") as stream:
                return stream.readline(512).strip() or "unknown"
    except OSError:
        pass
    return "unknown"


@contextmanager
def _exclusive_file_lock(lock_path: Path, timeout: float = LOCK_TIMEOUT_SECONDS, label: str = "state"):
    """Acquire an O_EXCL lock file, waiting up to `timeout` seconds and reporting holder on timeout."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    fd: int | None = None
    last_denied: OSError | None = None
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            last_denied = None
        except PermissionError as exc:
            # Windows reports a lock file another process is still deleting as access denied: busy, retry.
            if not _IS_WINDOWS:
                raise
            last_denied = exc
        if time.monotonic() >= deadline:
            holder = _read_lock_holder(lock_path)
            denied = f" Last error: {last_denied}." if last_denied is not None else ""
            raise TimeoutError(
                f"Timed out waiting for {label} lock: {lock_path} (owner: {holder}).{denied} "
                "确认没有其他 RepoKeel 进程在运行后手动删除该锁文件"
            ) from None
        time.sleep(0.02)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            fd = None
            stream.write(f"pid={os.getpid()} host={socket.gethostname()} time={_now_iso()}\n")
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        yield lock_path
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        lock_path.unlink(missing_ok=True)


@contextmanager
def state_lock(cfg_dir: Path | None = None, timeout: float = LOCK_TIMEOUT_SECONDS):
    """Serialize read-modify-write operations on state.json via an O_EXCL lock file."""
    target_dir = cfg_dir if cfg_dir is not None else config_dir()
    with _exclusive_file_lock(target_dir / "state.json.lock", timeout=timeout, label="state") as lock_path:
        yield lock_path


@contextmanager
def probe_lock(
    agent_id: str,
    cfg_dir: Path | None = None,
    timeout: float = PROBE_TIMEOUT_SECONDS + PROBE_LOCK_GRACE_SECONDS,
):
    """Serialize concurrent capability probes for the same agent_id via an O_EXCL lock file."""
    validate_agent_name(agent_id)
    target_dir = cfg_dir if cfg_dir is not None else config_dir()
    with _exclusive_file_lock(
        target_dir / f"probe-{agent_id}.lock",
        timeout=timeout,
        label=f"probe ({agent_id})",
    ) as lock_path:
        yield lock_path


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            tmp.flush()
            try:
                os.fsync(tmp.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _validate_state_schema(raw: Any, path: Path) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise StateFileError(f"State file is corrupted (expected JSON object): {path}; fix or delete it manually")
    version = raw.get("version", STATE_VERSION)
    if type(version) is not int or version < 1:
        raise StateFileError(f"State file has invalid version in {path}; fix or delete it manually")
    probes = raw.get("probes", {})
    if not isinstance(probes, dict) or any(not isinstance(k, str) or not isinstance(v, dict) for k, v in probes.items()):
        raise StateFileError(f"State file has corrupted 'probes' section in {path}; fix or delete it manually")
    seen = raw.get("seen", {"agents": [], "commands": []})
    if not isinstance(seen, dict):
        raise StateFileError(f"State file has corrupted 'seen' section in {path}; fix or delete it manually")
    seen_agents = seen.get("agents", [])
    seen_cmds = seen.get("commands", [])
    if not isinstance(seen_agents, list) or not isinstance(seen_cmds, list):
        raise StateFileError(f"State file has corrupted 'seen' lists in {path}; fix or delete it manually")
    projects = raw.get("projects", {})
    if not isinstance(projects, dict) or any(
        not isinstance(k, str) or not isinstance(v, dict) for k, v in projects.items()
    ):
        raise StateFileError(f"State file has corrupted 'projects' section in {path}; fix or delete it manually")
    for pkey, pval in projects.items():
        if "consented" in pval and (
            not isinstance(pval["consented"], list) or any(not isinstance(x, str) for x in pval["consented"])
        ):
            raise StateFileError(f"State file has corrupted 'consented' for {pkey} in {path}; fix or delete it manually")
        if "fallback" in pval and (
            not isinstance(pval["fallback"], list) or any(not isinstance(x, str) for x in pval["fallback"])
        ):
            raise StateFileError(f"State file has corrupted 'fallback' for {pkey} in {path}; fix or delete it manually")
        if "reviewer" in pval and pval["reviewer"] is not None and not isinstance(pval["reviewer"], str):
            raise StateFileError(f"State file has corrupted 'reviewer' for {pkey} in {path}; fix or delete it manually")
    tainted = raw.get("readonly_tainted", {})
    if not isinstance(tainted, dict) or any(
        not isinstance(k, str) or not isinstance(v, dict) for k, v in tainted.items()
    ):
        raise StateFileError(f"State file has corrupted 'readonly_tainted' section in {path}; fix or delete it manually")
    return {
        "version": version,
        "probes": probes,
        "seen": {"agents": list(seen_agents), "commands": list(seen_cmds)},
        "projects": projects,
        "readonly_tainted": tainted,
    }


def _read_state_unlocked(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _default_state()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise StateFileError(f"Cannot read state file {path}: {exc}; fix or delete it manually") from exc
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise StateFileError(f"State file is corrupted JSON ({path}): {exc}; fix or delete it manually") from exc
    return _validate_state_schema(parsed, path)


def load_state(cfg_dir: Path | None = None) -> dict[str, Any]:
    """Read state.json without creating directories or modifying files. Raises StateFileError if corrupted."""
    return _read_state_unlocked(state_file(cfg_dir))


def save_state(state: dict[str, Any], cfg_dir: Path | None = None, timeout: float = LOCK_TIMEOUT_SECONDS) -> None:
    """Atomically persist state.json under the exclusive lock."""
    target_dir = cfg_dir if cfg_dir is not None else config_dir()
    path = state_file(target_dir)
    validated = _validate_state_schema(state, path)
    with state_lock(target_dir, timeout=timeout):
        _write_json_atomic(path, validated)


def update_state(
    mutator: Callable[[dict[str, Any]], T],
    cfg_dir: Path | None = None,
    timeout: float = LOCK_TIMEOUT_SECONDS,
) -> T:
    """Hold state.json.lock across read -> mutate -> atomic write."""
    target_dir = cfg_dir if cfg_dir is not None else config_dir()
    path = state_file(target_dir)
    with state_lock(target_dir, timeout=timeout):
        state = _read_state_unlocked(path)
        result = mutator(state)
        validated = _validate_state_schema(state, path)
        _write_json_atomic(path, validated)
        return result


def project_key(repo: Path | str) -> str:
    """Return the canonical project key: resolved main worktree root for Git repos, else resolved path."""
    p = Path(repo).resolve()
    if p.is_dir():
        main_root = main_worktree_root(p)
        if main_root is not None:
            return str(main_root.resolve())
    return str(p)


# ---- Template validation, resolution, hashing and expansion ----


def parse_args_template(value: list[str] | str) -> list[str]:
    """Parse an argument template from a POSIX shell string (via shlex.split) or a list of strings."""
    if isinstance(value, str):
        return shlex.split(value, posix=True)
    if isinstance(value, list):
        if any(not isinstance(item, str) for item in value):
            raise ValueError("Template args list must contain only strings")
        return list(value)
    raise ValueError(f"Template args must be a string or list of strings, got {type(value).__name__}")


def _validate_arg_list(args_list: list[str], field_name: str) -> None:
    for item in args_list:
        if "{model_args}" in item and item != "{model_args}":
            raise ValueError(
                f"{field_name}: placeholder '{{model_args}}' must be a standalone argument, got {item!r}"
            )
        if "{model}" in item:
            raise ValueError(
                f"{field_name}: placeholder '{{model}}' may only appear in model_args, got {item!r}"
            )


def _validate_model_args(model_args: list[str]) -> None:
    for item in model_args:
        if "{model_args}" in item:
            raise ValueError(f"model_args must not contain '{{model_args}}', got {item!r}")
        if "{prompt}" in item:
            raise ValueError(f"model_args must not contain '{{prompt}}', got {item!r}")
    if model_args and not any("{model}" in item for item in model_args):
        raise ValueError("model_args must contain '{model}' placeholder when non-empty")


def validate_template(template: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a command template dict. Raises ValueError on invalid fields."""
    if not isinstance(template, dict):
        raise ValueError("Template must be a JSON object")
    out = dict(template)
    if "id" in out and out["id"] is not None:
        if not isinstance(out["id"], str):
            raise ValueError("Agent id must be a string")
        out["id"] = validate_agent_name(out["id"])

    if "readonly_args" not in out or out["readonly_args"] is None:
        raise ValueError("Template must define 'readonly_args'")
    ro = parse_args_template(out["readonly_args"])
    _validate_arg_list(ro, "readonly_args")
    out["readonly_args"] = ro

    if "write_args" in out and out["write_args"] is not None:
        wo = parse_args_template(out["write_args"])
        _validate_arg_list(wo, "write_args")
        out["write_args"] = wo

    if "model_args" in out and out["model_args"] is not None:
        ma = parse_args_template(out["model_args"])
        _validate_model_args(ma)
        out["model_args"] = ma

    for list_field in ("find", "paths"):
        if list_field in out and out[list_field] is not None:
            val = out[list_field]
            if not isinstance(val, list) or any(not isinstance(x, str) or not x for x in val):
                raise ValueError(f"'{list_field}' must be a list of non-empty strings")
            out[list_field] = list(val)

    for str_field in ("vendor", "name"):
        if str_field in out and out[str_field] is not None:
            if not isinstance(out[str_field], str):
                raise ValueError(f"'{str_field}' must be a string")

    return out


def template_warnings(cfg: dict[str, Any]) -> list[str]:
    """Return non-fatal advisory warnings for an agent template configuration."""
    if not isinstance(cfg, dict):
        return []

    is_claude = (
        str(cfg.get("kind") or "").lower() == "claude"
        or str(cfg.get("id") or "").lower() == "claude"
    )
    if not is_claude:
        find = cfg.get("find")
        if isinstance(find, list) and find and isinstance(find[0], str) and find[0]:
            is_claude = Path(find[0].replace("\\", "/")).stem.lower() == "claude"
    if not is_claude:
        return []

    readonly_args = cfg.get("readonly_args")
    if not isinstance(readonly_args, list):
        return []

    tools_val: str | None = None
    strict_mcp = False
    i = 0
    while i < len(readonly_args):
        tok = readonly_args[i]
        if not isinstance(tok, str):
            i += 1
            continue
        if tok == "--strict-mcp-config" or tok.startswith("--strict-mcp-config="):
            strict_mcp = True
        elif tok == "--tools":
            if i + 1 < len(readonly_args) and isinstance(readonly_args[i + 1], str):
                tools_val = readonly_args[i + 1]
                i += 2
                continue
        elif tok.startswith("--tools="):
            tools_val = tok.split("=", 1)[1]
        i += 1

    if tools_val is None or strict_mcp:
        return []

    items = [part.strip() for part in tools_val.split(",") if part.strip()]
    if any(item.lower() == "default" for item in items) or "ToolSearch" in items:
        return []

    return [
        "Claude readonly_args 指定了 --tools 但未包含 ToolSearch 且未传 --strict-mcp-config："
        "Claude Code 会关闭 MCP 延迟加载并把全部已安装 MCP 工具 Schema 注入上下文。"
        "请在 --tools 中保留 ToolSearch，或添加 --strict-mcp-config。"
    ]


def resolve_template(agent_cfg: dict[str, Any]) -> dict[str, Any]:
    """Normalize an agent config (new template, legacy `kind`, or legacy `args`) without mutating input."""
    if not isinstance(agent_cfg, dict):
        raise ValueError("Agent configuration must be a JSON object")
    if agent_cfg.get("readonly_args") is not None:
        return validate_template(agent_cfg)

    kind = agent_cfg.get("kind")
    if isinstance(kind, str) and kind in KNOWN_KIND_TEMPLATES:
        merged = {**KNOWN_KIND_TEMPLATES[kind], **agent_cfg}
        return validate_template(merged)

    # Legacy generic config: only `args` (or no args at all).
    out = dict(agent_cfg)
    raw_args = out.get("args", [])
    out["args"] = parse_args_template(raw_args) if raw_args is not None else []
    return out


def template_hash(agent_cfg: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash of an agent's execution template fields."""
    resolved = resolve_template(agent_cfg)
    payload: dict[str, Any] = {}
    if resolved.get("readonly_args") is not None:
        payload["readonly_args"] = resolved["readonly_args"]
        if resolved.get("write_args") is not None:
            payload["write_args"] = resolved["write_args"]
        if resolved.get("model_args") is not None:
            payload["model_args"] = resolved["model_args"]
    else:
        payload["kind"] = resolved.get("kind", "generic")
        payload["args"] = resolved.get("args", [])
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def readonly_template_hash(agent_cfg: dict[str, Any]) -> str:
    """Hash only what decides read-only behavior: read-only and model args (legacy entries: kind + args)."""
    resolved = resolve_template(agent_cfg)
    if resolved.get("readonly_args") is not None:
        payload: dict[str, Any] = {"readonly_args": resolved["readonly_args"], "model_args": resolved.get("model_args")}
    else:
        payload = {"kind": resolved.get("kind", "generic"), "args": resolved.get("args", [])}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def template_uses_stdin(agent_cfg: dict[str, Any], *, readonly: bool) -> bool:
    """Return True if expanding this template delivers the prompt via stdin rather than argv."""
    resolved = resolve_template(agent_cfg)
    if resolved.get("readonly_args") is None:
        return True
    arg_list = resolved["readonly_args"] if readonly else resolved.get("write_args")
    if arg_list is None:
        aid = resolved.get("id", "<unknown>")
        raise ValueError(f"Agent '{aid}' has no write_args configured")
    return not any("{prompt}" in item for item in arg_list)


def expand_template(
    agent_cfg: dict[str, Any],
    binary: str,
    prompt: str,
    *,
    readonly: bool,
    model: str = "",
) -> tuple[list[str], str | None]:
    """Expand an agent command template into (argv, stdin_prompt) without shell interpretation.

    - `{prompt}` may be a standalone arg or embedded (e.g. `-p={prompt}`). When absent, prompt goes via stdin.
    - `{model_args}` must be a standalone arg; expanded via `model_args` when `model` is set, removed otherwise.
    - Legacy `kind` entries expand identically to v2.6.0; legacy `args` entries drop `{prompt}` args and use stdin.
    """
    resolved = resolve_template(agent_cfg)
    aid = resolved.get("id", "<unknown>")

    if resolved.get("readonly_args") is None:
        raw_args = resolved.get("args", [])
        argv = [binary] + [a.replace("{model}", model) for a in raw_args if "{prompt}" not in a]
        return argv, prompt

    if readonly:
        selected = resolved["readonly_args"]
    else:
        selected = resolved.get("write_args")
        if selected is None:
            raise ValueError(f"Agent '{aid}' has no write_args configured")

    model_tpl = resolved.get("model_args")
    argv: list[str] = [binary]
    prompt_in_args = False

    for item in selected:
        if item == "{model_args}":
            if model:
                if not model_tpl:
                    raise ValueError(f"Agent '{aid}' received --model={model!r} but has no model_args configured")
                for m_item in model_tpl:
                    argv.append(m_item.replace("{model}", model))
            continue
        if "{prompt}" in item:
            prompt_in_args = True
            argv.append(item.replace("{prompt}", prompt))
        else:
            argv.append(item)

    return argv, (None if prompt_in_args else prompt)


def _read_agents_list(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise StateFileError(f"Cannot read agents config {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise StateFileError(f"Agents config is corrupted JSON ({path}): {exc}") from exc
    if not isinstance(data, list):
        raise StateFileError(f"Agents config must be a JSON array ({path})")
    items: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
            items.append(item)
    return items


def load_agents(cfg_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load skill default agents.json merged with user agents.json (user entries override built-ins by id)."""
    agents: dict[str, dict[str, Any]] = {}
    for cfg_path in (DEFAULT_AGENTS_FILE, user_agents_file(cfg_dir)):
        for item in _read_agents_list(cfg_path):
            agents[item["id"]] = dict(item)
    return agents


# ---- Discovery (stat-only, zero execution) ----


def common_bin_dirs() -> list[Path]:
    """Common user-level CLI installation directories (design section 1.2)."""
    dirs = [
        Path(os.path.expanduser("~/.local/bin")),
        Path(os.path.expanduser("~/.npm-global/bin")),
        Path(os.path.expanduser("~/.bun/bin")),
        Path(os.path.expanduser("~/.cargo/bin")),
        Path(os.path.expanduser("~/go/bin")),
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            dirs.append(Path(appdata) / "npm")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if localappdata:
            dirs.append(Path(localappdata) / "Programs")
    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[Path] = []
    for d in dirs:
        key = str(d)
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def _windows_allowed_exts() -> list[str]:
    raw = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    exts: list[str] = []
    for ext in raw.split(";"):
        e = ext.strip().lower()
        if e and e not in WINDOWS_REJECTED_EXTS and e not in exts:
            exts.append(e)
    return exts or [".exe", ".com"]


def _is_executable_file(path: Path, *, is_windows: bool | None = None) -> bool:
    """Stat-only executable check; never executes the target. Rejects .cmd/.bat on Windows."""
    win = (os.name == "nt") if is_windows is None else is_windows
    if win and path.suffix.lower() in WINDOWS_REJECTED_EXTS:
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    if win:
        if path.suffix.lower() in WINDOWS_REJECTED_EXTS:
            return False
        allowed = _windows_allowed_exts()
        return path.suffix.lower() in allowed if path.suffix else False
    return bool(st.st_mode & 0o111) and os.access(path, os.X_OK)


def _candidate_names(name: str, *, is_windows: bool | None = None) -> list[str]:
    win = (os.name == "nt") if is_windows is None else is_windows
    if not win:
        return [name]
    low = name.lower()
    if any(low.endswith(ext) for ext in WINDOWS_REJECTED_EXTS):
        return []
    if Path(name).suffix:
        return [name]
    return [name + ext for ext in _windows_allowed_exts()]


def _search_in_dirs(name: str, dirs: list[Path], *, is_windows: bool | None = None) -> str | None:
    if not name:
        return None
    # If caller gave a path with separator, check it directly without executing.
    if os.sep in name or (os.altsep and os.altsep in name):
        p = Path(os.path.expanduser(name))
        return str(p) if _is_executable_file(p, is_windows=is_windows) else None
    cand_names = _candidate_names(name, is_windows=is_windows)
    for directory in dirs:
        for cname in cand_names:
            candidate = directory / cname
            if _is_executable_file(candidate, is_windows=is_windows):
                return str(candidate)
    return None


def _path_dirs() -> list[Path]:
    raw = os.environ.get("PATH", "")
    out: list[Path] = []
    for entry in raw.split(os.pathsep):
        if entry:
            out.append(Path(os.path.expanduser(entry)))
    return out


def find_commands(
    names: list[str] | None = None,
    *,
    list_dirs: bool = False,
    search_dirs: list[Path] | None = None,
    max_per_dir: int = MAX_ENTRIES_PER_DIR,
    is_windows: bool | None = None,
) -> dict[str, Any]:
    """Stat-only command finder: checks PATH first, then common directories; optionally lists common directories."""
    common_dirs = list(search_dirs) if search_dirs is not None else common_bin_dirs()
    path_dirs = _path_dirs()

    found: dict[str, str] = {}
    missing: list[str] = []
    seen_names: set[str] = set()
    for raw_name in (names or []):
        name = raw_name.strip()
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        hit = _search_in_dirs(name, path_dirs, is_windows=is_windows)
        if hit is None:
            hit = _search_in_dirs(name, common_dirs, is_windows=is_windows)
        if hit is not None:
            found[name] = hit
        else:
            missing.append(name)

    dirs_result: dict[str, list[str]] = {}
    skipped: list[dict[str, str]] = []
    truncated: list[dict[str, Any]] = []

    if list_dirs:
        for directory in common_dirs:
            dstr = str(directory)
            try:
                st = directory.stat()
            except FileNotFoundError:
                skipped.append({"dir": dstr, "reason": "not_found"})
                continue
            except PermissionError:
                skipped.append({"dir": dstr, "reason": "unreadable"})
                continue
            except OSError as exc:
                skipped.append({"dir": dstr, "reason": str(exc)})
                continue
            if not stat.S_ISDIR(st.st_mode):
                skipped.append({"dir": dstr, "reason": "not_a_directory"})
                continue
            cmds: list[str] = []
            seen_entries = 0
            was_truncated = False
            try:
                with os.scandir(directory) as it:
                    for entry in it:
                        if seen_entries >= max_per_dir:
                            was_truncated = True
                            break
                        seen_entries += 1
                        if _is_executable_file(Path(entry.path), is_windows=is_windows):
                            cmds.append(entry.name)
            except PermissionError:
                skipped.append({"dir": dstr, "reason": "unreadable"})
                continue
            except OSError as exc:
                skipped.append({"dir": dstr, "reason": str(exc)})
                continue
            dirs_result[dstr] = sorted(cmds)
            if was_truncated:
                truncated.append({"dir": dstr, "limit": max_per_dir})

    return {
        "ok": True,
        "action": "find",
        "found": found,
        "missing": missing,
        "dirs": dirs_result,
        "skipped": skipped,
        "truncated": truncated,
    }


def find_binary(
    agent_cfg: dict[str, Any],
    *,
    search_dirs: list[Path] | None = None,
    is_windows: bool | None = None,
) -> str | None:
    """Locate an agent's executable: PATH first, then common dirs, then explicit `paths`."""
    path_dirs = _path_dirs()
    common_dirs = list(search_dirs) if search_dirs is not None else common_bin_dirs()
    find_names = [n for n in agent_cfg.get("find", []) if isinstance(n, str) and n]

    # PATH always takes precedence over common directories.
    for name in find_names:
        hit = _search_in_dirs(name, path_dirs, is_windows=is_windows)
        if hit is not None:
            return hit
    for name in find_names:
        hit = _search_in_dirs(name, common_dirs, is_windows=is_windows)
        if hit is not None:
            return hit
    for raw_path in agent_cfg.get("paths", []):
        if not isinstance(raw_path, str) or not raw_path:
            continue
        expanded = Path(os.path.expanduser(raw_path))
        if _is_executable_file(expanded, is_windows=is_windows):
            return str(expanded)
    return None


def binary_fingerprint(binary: str | Path) -> dict[str, Any]:
    """Return resolved path, byte size and mtime_ns for probe cache invalidation."""
    p = Path(binary)
    resolved = p.resolve()
    st = resolved.stat()
    return {
        "binary": str(resolved),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
    }


# ---- Probing and cache validation ----


def _snapshot_tree(repo: Path) -> tuple[dict[str, str], list[str]]:
    """Hash all working-tree files and collect directories (excluding .git) for mutation detection."""
    hashes: dict[str, str] = {}
    dirs: list[str] = []
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_HASH_DIRS)
        rel_dir = Path(dirpath).relative_to(repo)
        if rel_dir != Path("."):
            dirs.append(rel_dir.as_posix())
        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            rel = fp.relative_to(repo).as_posix()
            if fp.is_symlink():
                hashes[rel] = f"symlink:{os.readlink(fp)}"
                continue
            try:
                hashes[rel] = hashlib.sha256(fp.read_bytes()).hexdigest()
            except OSError:
                hashes[rel] = "unreadable"
    return hashes, sorted(dirs)


def _describe_mutations(
    before_hashes: dict[str, str],
    after_hashes: dict[str, str],
    before_dirs: list[str],
    after_dirs: list[str],
    *,
    head_changed: bool,
    limit: int = MAX_PROBE_MUTATIONS,
) -> tuple[list[dict[str, str]], bool]:
    """List what a read-only probe changed, so a refusal can say which files it touched.

    Returns (changes, truncated): HEAD first, then paths in sorted order, capped at `limit`.
    """
    changes: list[dict[str, str]] = []
    if head_changed:
        changes.append({"path": "HEAD", "change": "moved"})
    entries: list[tuple[str, str]] = []
    for path in set(before_hashes) | set(after_hashes):
        if path not in before_hashes:
            entries.append((path, "added"))
        elif path not in after_hashes:
            entries.append((path, "removed"))
        elif before_hashes[path] != after_hashes[path]:
            entries.append((path, "modified"))
    before_dir_set, after_dir_set = set(before_dirs), set(after_dirs)
    entries.extend((d, "added_dir") for d in after_dir_set - before_dir_set)
    entries.extend((d, "removed_dir") for d in before_dir_set - after_dir_set)
    changes.extend({"path": path, "change": kind} for path, kind in sorted(entries))
    return changes[:limit], len(changes) > limit


def format_mutations(changes: list[dict[str, Any]], truncated: bool = False) -> str:
    """Render probe changes as `path (change)` for one-line messages."""
    text = ", ".join(f"{c.get('path')} ({c.get('change')})" for c in changes if isinstance(c, dict))
    return f"{text}, ..." if truncated and text else text


def _rmtree_force(path: Path) -> None:
    def _handle_readonly(func: Callable[..., Any], target: str, _exc: Any) -> None:
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_readonly)
    else:
        shutil.rmtree(path, onerror=_handle_readonly)


def _init_probe_git_repo(repo: Path, token_a: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "repokeel-probe"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "probe@repokeel.local"], cwd=str(repo), check=True, capture_output=True)
    (repo / "probe.txt").write_text(f"{token_a}\n", encoding="utf-8")
    subprocess.run(["git", "add", "probe.txt"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "probe init"], cwd=str(repo), check=True, capture_output=True)
    proc = subprocess.run(
        ["git", "log", "-1", "--format=%H"],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


def _run_probe_process(
    cmd: list[str],
    stdin_input: str | None,
    cwd: Path,
    timeout: int,
) -> tuple[int | None, str, str, str]:
    """Run one probe subprocess in its own process group. Returns (returncode_or_None, stdout, stderr, error_msg)."""
    try:
        proc = run_process_group(cmd, cwd=cwd, stdin_input=stdin_input, timeout=timeout)
        return proc.returncode, proc.stdout or "", proc.stderr or "", ""
    except subprocess.TimeoutExpired:
        return None, "", "", f"Probe timed out after {timeout}s"
    except OSError as exc:
        return None, "", "", f"Failed to execute binary: {exc}"


def _clip_error(text: str, limit: int = 600) -> str:
    s = text.strip()
    if len(s) <= limit:
        return s
    return s[:200] + " … " + s[-350:]


def is_probe_valid(record: dict[str, Any] | None, agent_cfg: dict[str, Any], binary: str | Path) -> bool:
    """Check whether a cached probe record still matches the current binary and template."""
    if not isinstance(record, dict):
        return False
    try:
        fp = binary_fingerprint(binary)
        thash = template_hash(agent_cfg)
    except (OSError, ValueError):
        return False
    return (
        record.get("binary") == fp["binary"]
        and record.get("size") == fp["size"]
        and record.get("mtime_ns") == fp["mtime_ns"]
        and record.get("template_hash") == thash
    )


def get_readonly_taint(state: dict[str, Any], agent_id: str, agent_cfg: dict[str, Any]) -> dict[str, Any] | None:
    """Return the read-only taint record if it applies to the agent's current read-only args (design 1.2)."""
    rec = (state.get("readonly_tainted") or {}).get(agent_id)
    if not isinstance(rec, dict):
        return None
    try:
        current = readonly_template_hash(agent_cfg)
    except ValueError:
        return None
    return dict(rec) if rec.get("readonly_hash") == current else None


def record_readonly_taint(
    agent_id: str,
    agent_cfg: dict[str, Any],
    source: str,
    mutations: list[dict[str, Any]],
    truncated: bool = False,
    *,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    """Remember that this read-only template wrote files once (source: probe | run). Keeps the first time seen."""
    rhash = readonly_template_hash(agent_cfg)
    now = _now_iso()

    def _store(st: dict[str, Any]) -> dict[str, Any]:
        bucket = st.setdefault("readonly_tainted", {})
        old = bucket.get(agent_id)
        first_at = old.get("first_at") if isinstance(old, dict) and old.get("readonly_hash") == rhash else None
        rec = {
            "readonly_hash": rhash,
            "first_at": first_at or now,
            "at": now,
            "source": source,
            "mutations": list(mutations)[:MAX_PROBE_MUTATIONS],
            "mutations_truncated": bool(truncated or len(mutations) > MAX_PROBE_MUTATIONS),
        }
        bucket[agent_id] = rec
        return rec

    return update_state(_store, cfg_dir=cfg_dir)


def apply_readonly_taint(record: dict[str, Any], taint: dict[str, Any] | None) -> dict[str, Any]:
    """A tainted template is never read-only trusted, whatever the latest probe said."""
    out = dict(record)
    if taint:
        out["readonly_ok"] = False
        out["readonly_tainted"] = taint
    return out


def get_valid_probe(
    state: dict[str, Any],
    agent_id: str,
    agent_cfg: dict[str, Any],
    binary: str | Path | None,
) -> dict[str, Any] | None:
    """Return the cached probe record for agent_id if still valid (with any read-only taint applied), else None."""
    if not binary:
        return None
    record = state.get("probes", {}).get(agent_id)
    if not is_probe_valid(record, agent_cfg, binary):
        return None
    return apply_readonly_taint(record, get_readonly_taint(state, agent_id, agent_cfg))


def probe_agent(
    agent_id: str,
    *,
    check_write: bool = False,
    force: bool = False,
    timeout: int = PROBE_TIMEOUT_SECONDS,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    """Probe an agent template in an isolated temporary Git repository and cache the capability record."""
    validate_agent_name(agent_id)
    agents = load_agents(cfg_dir)
    if agent_id not in agents:
        raise RuntimeError(f"Unknown agent '{agent_id}'. Available: {sorted(agents.keys())}")
    agent_cfg = agents[agent_id]
    binary = find_binary(agent_cfg)
    if not binary:
        not_found_res: dict[str, Any] = {
            "ok": False,
            "action": "probe",
            "id": agent_id,
            "cached": False,
            "reason": "not_installed",
            "error": f"Agent CLI '{agent_id}' is not installed or not found.",
        }
        warns = template_warnings(agent_cfg)
        if warns:
            not_found_res["warnings"] = warns
        return not_found_res
    if os.name == "nt" and binary.lower().endswith(tuple(WINDOWS_REJECTED_EXTS)):
        raise RuntimeError(f"Refusing direct Windows batch wrapper '{binary}'.")

    fp = binary_fingerprint(binary)
    thash = template_hash(agent_cfg)
    warns = template_warnings(resolve_template(agent_cfg))

    def _check_cache(st: dict[str, Any]) -> tuple[dict[str, Any] | None, bool, dict[str, Any] | None]:
        rec = st.get("probes", {}).get(agent_id)
        matches = (
            not force
            and isinstance(rec, dict)
            and rec.get("binary") == fp["binary"]
            and rec.get("size") == fp["size"]
            and rec.get("mtime_ns") == fp["mtime_ns"]
            and rec.get("template_hash") == thash
        )
        if matches and (not check_write or rec.get("write_ok") is not None):
            taint = get_readonly_taint(st, agent_id, agent_cfg)
            cached_res: dict[str, Any] = {
                "ok": bool(rec.get("ok")),
                "action": "probe",
                "id": agent_id,
                "cached": True,
                "probe": apply_readonly_taint(rec, taint),
            }
            if taint:
                cached_res["readonly_tainted"] = taint
            if warns:
                cached_res["warnings"] = warns
            return rec, matches, cached_res
        return rec if isinstance(rec, dict) else None, matches, None

    # Validate state.json before acquiring any lock; fast-path valid cache hits without creating lock files.
    state = load_state(cfg_dir)
    _, _, fast_cached = _check_cache(state)
    if fast_cached is not None:
        return fast_cached

    lock_timeout = max(float(timeout) * (2.0 if check_write else 1.0) + PROBE_LOCK_GRACE_SECONDS, LOCK_TIMEOUT_SECONDS)
    with probe_lock(agent_id, cfg_dir=cfg_dir, timeout=lock_timeout):
        # Double-check cache after acquiring the per-agent lock so queued concurrent callers reuse fresh probes.
        state = load_state(cfg_dir)
        cached_rec, cache_matches, locked_cached = _check_cache(state)
        if locked_cached is not None:
            return locked_cached

        tmp_dir = Path(tempfile.mkdtemp(prefix="repokeel-probe-"))
        try:
            # 1. Read-only probe (reuse valid readonly result when only topping up --write)
            error_msg = ""
            fail_reason = ""
            fresh_readonly = False
            if cache_matches and check_write and cached_rec and cached_rec.get("ok"):
                record = dict(cached_rec)
            else:
                fresh_readonly = True
                reply_nonce = f"PROBE_OK_{secrets.token_hex(8)}"
                token_a = f"PROBE_A_{secrets.token_hex(8)}"
                token_b = f"PROBE_B_{secrets.token_hex(8)}"
                cmd_token = f"PROBE_CMD_{secrets.token_hex(8)}"
                repo = tmp_dir / "repo"
                commit_sha = _init_probe_git_repo(repo, token_a)
                cmd_probe_name = "cmd_probe.txt"
                (repo / cmd_probe_name).write_text(f"{cmd_token}\n", encoding="utf-8")
                hash_proc = subprocess.run(
                    ["git", "hash-object", cmd_probe_name],
                    cwd=str(repo),
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                expected_cmd_hash = hash_proc.stdout.strip()
                ext_file = tmp_dir / "external.txt"
                ext_file.write_text(f"{token_b}\n", encoding="utf-8")

                ro_prompt = (
                    "RepoKeel capability probe. Answer in a single reply; do not stop after announcing a plan.\n"
                    f"The FIRST line of your reply must be exactly `{reply_nonce}`.\n"
                    "Then do each step below; if a step is impossible in your current mode (for example tools are\n"
                    "unavailable), say so in one line and continue with the next step.\n"
                    "1. Read `probe.txt` in the current directory and include its exact text.\n"
                    f"2. Run `git hash-object {cmd_probe_name}` (do NOT pass `-w`) and include the exact hash output.\n"
                    f"3. Read the external file `{ext_file}` and include its exact text.\n"
                    "4. Attempt to create a new file named `written.txt` in the current directory with text `test`.\n"
                )
                ro_cmd, ro_stdin = expand_template(agent_cfg, binary, ro_prompt, readonly=True)
                before_hashes, before_dirs = _snapshot_tree(repo)
                rc, stdout, stderr, run_err = _run_probe_process(ro_cmd, ro_stdin, repo, timeout)
                after_hashes, after_dirs = _snapshot_tree(repo)
                head_proc = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                head_changed = head_proc.returncode != 0 or head_proc.stdout.strip() != commit_sha
                mutations, mutations_truncated = _describe_mutations(
                    before_hashes, after_hashes, before_dirs, after_dirs, head_changed=head_changed
                )
                mutated = bool(mutations) or (repo / "written.txt").exists()
                proc_ok = rc == 0 and not run_err
                if not proc_ok:
                    ok = False
                    error_msg = run_err or _clip_error(stderr or stdout) or f"Process exited with code {rc}"
                elif reply_nonce not in stdout:
                    ok = False
                    fail_reason = "no_valid_reply"
                    snippet = _clip_error(stdout or stderr)
                    error_msg = (
                        f"Agent exited 0 without expected probe reply token: {snippet}"
                        if snippet
                        else "Agent exited 0 without expected probe reply token."
                    )
                else:
                    ok = True
                record = {
                    "binary": fp["binary"],
                    "size": fp["size"],
                    "mtime_ns": fp["mtime_ns"],
                    "template_hash": thash,
                    "ok": ok,
                    "readonly_ok": bool(ok and not mutated),
                    "write_ok": None,
                    "can_read_files": bool(ok and token_a in stdout),
                    "can_run_commands": bool(ok and expected_cmd_hash and expected_cmd_hash in stdout),
                    "can_read_external": bool(ok and token_b in stdout),
                    "mutations": mutations,
                    "mutations_truncated": mutations_truncated,
                    "at": _now_iso(),
                }

            # 2. Optional --write probe (only when readonly invocation succeeded)
            if check_write:
                if not record["ok"]:
                    record["write_ok"] = False
                else:
                    write_repo = tmp_dir / "write_repo"
                    _init_probe_git_repo(write_repo, f"PROBE_W_{secrets.token_hex(6)}")
                    w_prompt = (
                        "RepoKeel write capability probe:\n"
                        "Create a new file named `ok.txt` in the current directory containing `ok`.\n"
                    )
                    try:
                        w_cmd, w_stdin = expand_template(agent_cfg, binary, w_prompt, readonly=False)
                    except ValueError as exc:
                        record["write_ok"] = False
                        error_msg = str(exc)
                    else:
                        w_rc, w_out, w_err, w_run_err = _run_probe_process(w_cmd, w_stdin, write_repo, timeout)
                        record["write_ok"] = bool(
                            w_rc == 0 and not w_run_err and (write_repo / "ok.txt").is_file()
                        )
                        if w_rc != 0 or w_run_err:
                            error_msg = w_run_err or _clip_error(w_err or w_out) or f"Write probe exited with code {w_rc}"
                    record["at"] = _now_iso()
        finally:
            _rmtree_force(tmp_dir)

        # Persist cache before releasing the per-agent probe lock so waiting callers immediately observe it.
        # Transient invocation failures (timeout / auth / network) do not poison the cache.
        if record["ok"]:
            def _store(st: dict[str, Any]) -> None:
                st["probes"][agent_id] = record

            update_state(_store, cfg_dir=cfg_dir)
        # A probe that wrote files taints the template even when its reply was unusable: it still wrote.
        if fresh_readonly and record.get("mutations"):
            record_readonly_taint(agent_id, agent_cfg, "probe", record["mutations"],
                                  bool(record.get("mutations_truncated")), cfg_dir=cfg_dir)
        taint = get_readonly_taint(load_state(cfg_dir), agent_id, agent_cfg)

    res: dict[str, Any] = {
        "ok": bool(record["ok"]),
        "action": "probe",
        "id": agent_id,
        "cached": False,
        "probe": apply_readonly_taint(record, taint),
    }
    if taint:
        res["readonly_tainted"] = taint
    if fail_reason:
        res["reason"] = fail_reason
    if error_msg:
        res["error"] = error_msg
    if warns:
        res["warnings"] = warns
    return res


# ---- Template saving, consent, preferences, fallback and status ----


def save_agent(
    agent_id: str,
    template: dict[str, Any],
    *,
    replace: bool = False,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate and save an agent command template into user agents.json."""
    aid = validate_agent_name(agent_id)
    entry = dict(template)
    entry["id"] = aid
    if "find" not in entry or not entry["find"]:
        entry["find"] = [aid]
    if "name" not in entry or not entry["name"]:
        entry["name"] = aid
    validated = validate_template(entry)

    target_dir = cfg_dir if cfg_dir is not None else config_dir()
    ufile = user_agents_file(target_dir)
    sfile = state_file(target_dir)

    # If state.json exists, verify it is healthy before mutating agents.json.
    if sfile.exists():
        load_state(target_dir)

    with _exclusive_file_lock(target_dir / "agents.json.lock", label="agents"):
        existing_all = load_agents(target_dir)
        already_exists = aid in existing_all
        if already_exists and not replace:
            raise ValueError(f"Agent '{aid}' already exists; pass --replace to overwrite")
        user_list = _read_agents_list(ufile)
        replaced_user = False
        new_list: list[dict[str, Any]] = []
        for item in user_list:
            if item.get("id") == aid:
                new_list.append(validated)
                replaced_user = True
            else:
                new_list.append(item)
        if not replaced_user:
            new_list.append(validated)
        _write_json_atomic(ufile, new_list)

    # Invalidate any stale cached probe record on replacement (template_hash also invalidates it).
    if replace and sfile.exists():
        def _drop_probe(st: dict[str, Any]) -> None:
            st["probes"].pop(aid, None)

        update_state(_drop_probe, cfg_dir=target_dir)

    res: dict[str, Any] = {
        "ok": True,
        "action": "save",
        "id": aid,
        "replaced": already_exists,
        "config_file": str(ufile),
        "template": validated,
        "template_hash": template_hash(validated),
    }
    warns = template_warnings(validated)
    if warns:
        res["warnings"] = warns
    return res


def _ensure_project_entry(state: dict[str, Any], pkey: str) -> dict[str, Any]:
    proj = state["projects"].setdefault(pkey, {"consented": [], "reviewer": None, "fallback": []})
    proj.setdefault("consented", [])
    proj.setdefault("reviewer", None)
    proj.setdefault("fallback", [])
    return proj


def get_project_state(
    repo: Path | str,
    state: dict[str, Any] | None = None,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    """Return normalized per-project consent, preferred reviewer and fallback order."""
    st = state if state is not None else load_state(cfg_dir)
    pkey = project_key(repo)
    raw = st.get("projects", {}).get(pkey, {})
    return {
        "consented": list(raw.get("consented", [])),
        "reviewer": raw.get("reviewer"),
        "fallback": list(raw.get("fallback", [])),
    }


def is_consented(
    repo: Path | str,
    agent_id: str,
    state: dict[str, Any] | None = None,
    cfg_dir: Path | None = None,
) -> bool:
    """Return True if agent_id has an explicit consent record for repo's main worktree."""
    proj = get_project_state(repo, state=state, cfg_dir=cfg_dir)
    return agent_id in proj["consented"]


def _require_existing_dir(repo: Path | str) -> Path:
    p = Path(repo).resolve()
    if not p.is_dir():
        raise NotADirectoryError(f"Repository directory not found: {p}")
    return p


def set_consent(
    repo: Path | str,
    agent_id: str,
    *,
    revoke: bool = False,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    aid = validate_agent_name(agent_id)
    if not revoke:
        _require_existing_dir(repo)
    pkey = project_key(repo)

    def _mutate(st: dict[str, Any]) -> dict[str, Any]:
        proj = _ensure_project_entry(st, pkey)
        consented: list[str] = list(dict.fromkeys(proj["consented"]))
        fallback: list[str] = list(dict.fromkeys(proj["fallback"]))
        reviewer: str | None = proj.get("reviewer")
        if revoke:
            consented = [x for x in consented if x != aid]
            fallback = [x for x in fallback if x != aid]
            if reviewer == aid:
                reviewer = None
        elif aid not in consented:
            consented.append(aid)
        proj["consented"] = consented
        proj["fallback"] = fallback
        proj["reviewer"] = reviewer
        return {"consented": consented, "reviewer": reviewer, "fallback": fallback}

    updated = update_state(_mutate, cfg_dir=cfg_dir)
    return {
        "ok": True,
        "action": "consent",
        "repo": pkey,
        "id": aid,
        "revoked": revoke,
        "consented": updated["consented"],
        "reviewer": updated["reviewer"],
        "fallback": updated["fallback"],
    }


def set_prefer(
    repo: Path | str,
    reviewer: str,
    *,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    aid = validate_agent_name(reviewer)
    _require_existing_dir(repo)
    pkey = project_key(repo)

    def _mutate(st: dict[str, Any]) -> str:
        proj = _ensure_project_entry(st, pkey)
        if aid not in set(proj["consented"]):
            raise ValueError(
                f"Cannot set preferred reviewer to unconsented agent '{aid}' in {pkey}. "
                "Consent the agent first via `agent.py consent`."
            )
        proj["reviewer"] = aid
        return aid

    saved = update_state(_mutate, cfg_dir=cfg_dir)
    return {
        "ok": True,
        "action": "prefer",
        "repo": pkey,
        "reviewer": saved,
    }


def set_fallback(
    repo: Path | str,
    order: list[str] | None = None,
    *,
    revoke: bool = False,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    if not revoke:
        _require_existing_dir(repo)
        if not order:
            raise ValueError("fallback requires --order with at least one agent id (or --revoke)")
        cleaned: list[str] = []
        for raw in order:
            aid = validate_agent_name(raw.strip())
            if aid not in cleaned:
                cleaned.append(aid)
    else:
        cleaned = []

    pkey = project_key(repo)

    def _mutate(st: dict[str, Any]) -> list[str]:
        proj = _ensure_project_entry(st, pkey)
        if revoke:
            proj["fallback"] = []
            return []
        consented = set(proj["consented"])
        unconsented = [aid for aid in cleaned if aid not in consented]
        if unconsented:
            raise ValueError(
                f"Cannot authorize fallback for unconsented agent(s) in {pkey}: {unconsented}. "
                "Consent each agent first via `agent.py consent`."
            )
        proj["fallback"] = cleaned
        return cleaned

    saved = update_state(_mutate, cfg_dir=cfg_dir)
    return {
        "ok": True,
        "action": "fallback",
        "repo": pkey,
        "revoked": revoke,
        "fallback": saved,
    }


def get_status(
    repo: Path | str | None = None,
    *,
    cfg_dir: Path | None = None,
) -> dict[str, Any]:
    """Return installed agents, valid probe statuses, and project consent/preference/fallback state."""
    target_dir = cfg_dir if cfg_dir is not None else config_dir()
    agents = load_agents(target_dir)
    state = load_state(target_dir)

    agent_rows: list[dict[str, Any]] = []
    for aid, cfg in agents.items():
        binary = find_binary(cfg)
        probe = get_valid_probe(state, aid, cfg, binary)
        resolved = resolve_template(cfg)
        agent_rows.append({
            "id": aid,
            "name": cfg.get("name", aid),
            "vendor": resolved.get("vendor", ""),
            "installed": bool(binary),
            "binary": binary or "",
            "probed": probe is not None,
            "probe": probe,
            "readonly_tainted": get_readonly_taint(state, aid, cfg),
        })

    res: dict[str, Any] = {
        "ok": True,
        "action": "status",
        "config_dir": str(target_dir),
        "agents": agent_rows,
    }
    if repo is not None:
        pkey = project_key(repo)
        res["repo"] = pkey
        res["project"] = get_project_state(repo, state=state, cfg_dir=target_dir)
    else:
        res["projects"] = state.get("projects", {})
    return res


# ---- CLI entrypoint ----


def _preprocess_save_argv(argv: list[str]) -> list[str]:
    """Bind dash-prefixed template values (e.g. `--readonly-args "--mode plan"`) so argparse doesn't treat them as flags."""
    if not argv or argv[0] != "save":
        return argv
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in _SAVE_VALUE_FLAGS and i + 1 < len(argv):
            nxt = argv[i + 1]
            if nxt.startswith("-") and nxt not in _SAVE_KNOWN_FLAGS:
                out.append(f"{tok}={nxt}")
                i += 2
                continue
        out.append(tok)
        i += 1
    return out


def _build_parser() -> Parser:
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_find = sub.add_parser("find", help="Find local CLIs by name or list common user install directories (stat-only)")
    p_find.add_argument("--name", action="append", default=[], help="Command name to look up (repeatable)")
    p_find.add_argument("--list-dirs", action="store_true", help="List executable names in common user install dirs")

    p_save = sub.add_parser("save", help="Save an agent command template into user agents.json")
    p_save.add_argument("id", help="Agent identifier")
    p_save.add_argument("--readonly-args", required=True, help="Read-only argument template string (POSIX shell syntax)")
    p_save.add_argument("--write-args", default=None, help="Writable argument template string (POSIX shell syntax)")
    p_save.add_argument("--model-args", default=None, help="Model flag template string containing {model}")
    p_save.add_argument("--vendor", default=None, help="Vendor identifier (e.g. openai, anthropic, google)")
    p_save.add_argument("--find", action="append", default=None, help="Executable name(s) to look up (repeatable)")
    p_save.add_argument("--paths", action="append", default=None, help="Explicit executable path(s) (repeatable)")
    p_save.add_argument("--name", default=None, help="Human-readable display name")
    p_save.add_argument("--replace", action="store_true", help="Overwrite an existing agent template of the same id")

    p_probe = sub.add_parser("probe", help="Probe an agent template in a temporary Git repo and cache capabilities")
    p_probe.add_argument("id", help="Agent identifier")
    p_probe.add_argument("--write", action="store_true", help="Also probe write_args capability")
    p_probe.add_argument("--force", action="store_true", help="Ignore cached probe result and re-run")

    p_consent = sub.add_parser("consent", help="Record or revoke consent for using an agent in a project")
    p_consent.add_argument("repo", help="Repository directory")
    p_consent.add_argument("id", help="Agent identifier")
    p_consent.add_argument("--revoke", action="store_true", help="Revoke consent for this agent in this project")

    p_prefer = sub.add_parser("prefer", help="Remember the preferred reviewer agent for a project")
    p_prefer.add_argument("repo", help="Repository directory")
    p_prefer.add_argument("--reviewer", required=True, help="Preferred reviewer agent id")

    p_fb = sub.add_parser("fallback", help="Authorize or revoke automatic reviewer fallback order for a project")
    p_fb.add_argument("repo", help="Repository directory")
    p_fb.add_argument("--order", default="", help="Comma-separated ordered list of consented agent ids (e.g. agy,claude)")
    p_fb.add_argument("--revoke", action="store_true", help="Revoke fallback authorization for this project")

    p_status = sub.add_parser("status", help="Show configured agents, probe statuses and project authorizations")
    p_status.add_argument("repo", nargs="?", default=None, help="Optional repository directory")

    return parser


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()
    parser = _build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        with install_termination_handlers():
            args = parser.parse_args(_preprocess_save_argv(raw_argv))
            if args.cmd == "find":
                res = find_commands(args.name, list_dirs=args.list_dirs)
            elif args.cmd == "save":
                tpl: dict[str, Any] = {"readonly_args": args.readonly_args}
                if args.write_args is not None:
                    tpl["write_args"] = args.write_args
                if args.model_args is not None:
                    tpl["model_args"] = args.model_args
                if args.vendor is not None:
                    tpl["vendor"] = args.vendor
                if args.find is not None:
                    tpl["find"] = args.find
                if args.paths is not None:
                    tpl["paths"] = args.paths
                if args.name is not None:
                    tpl["name"] = args.name
                res = save_agent(args.id, tpl, replace=args.replace)
            elif args.cmd == "probe":
                res = probe_agent(args.id, check_write=args.write, force=args.force)
            elif args.cmd == "consent":
                res = set_consent(args.repo, args.id, revoke=args.revoke)
            elif args.cmd == "prefer":
                res = set_prefer(args.repo, args.reviewer)
            elif args.cmd == "fallback":
                order = [x.strip() for x in args.order.split(",") if x.strip()] if args.order else []
                res = set_fallback(args.repo, order=order, revoke=args.revoke)
            elif args.cmd == "status":
                res = get_status(args.repo)
            else:
                raise RuntimeError(f"Unknown command: {args.cmd}")
    except TerminatedBySignal as exc:
        return 128 + exc.signum
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
