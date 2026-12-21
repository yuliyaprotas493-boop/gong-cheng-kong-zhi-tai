#!/usr/bin/env python3
"""Production prompt compilation & session-pinning hook for dispatch.py (Cutover 2).

Bridges backend/dispatch/dispatch.py -> backend/context_compiler/{symbol_map,prefix_freezer}:
- Backwards-compatible pass-through when a task supplies neither repo_root nor prefix blocks.
- Fail-closed on PrefixCacheViolationError / ModelDriftError / SeatMismatchError so broken
  prefixes or mid-session model switches never silently bust prompt caches.
- Zero-code rollback switch: set `CONTEXT_COMPILER_DISABLE=1` to pass raw prompts through.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .prefix_freezer import assemble_prompt_blocks, pin_session_model
from .symbol_map import SMALL_FILE_BYTES, compile_repo_map

HERE = Path(__file__).resolve().parent
_MISSING = object()
_ALLOWED_POLICIES = ("report", "reject", "rebuild")


def _default_db(filename: str) -> Path:
    state_home = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(state_home) if state_home else Path.home() / ".local" / "state"
    return base / "context_compiler" / filename


def _parse_pos_int(raw: Any, default: int, name: str) -> int:
    if raw is _MISSING:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ValueError(f"{name} must be a positive int, got {raw!r}")
    return raw


def _parse_bool(raw: Any, default: bool, name: str) -> bool:
    if raw is _MISSING:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("1", "true", "yes", "0", "false", "no"):
        return raw.strip().lower() in ("1", "true", "yes")
    raise ValueError(f"{name} must be bool or 'true'/'false', got {raw!r}")


def _parse_str_list(raw: Any, name: str) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or not all(isinstance(x, str) for x in raw):
        raise ValueError(f"{name} must be a list/tuple of str")
    return list(raw)


def _disabled() -> bool:
    return os.environ.get("CONTEXT_COMPILER_DISABLE", "").strip().lower() in ("1", "true", "yes")


def _resolve_db(explicit: str | Path | None, env_var: str, filename: str) -> Path:
    if explicit is not None:
        if not str(explicit).strip():
            raise ValueError(f"{env_var} db path must not be empty")
        return Path(str(explicit).strip())
    env_val = os.environ.get(env_var, "").strip()
    return Path(env_val) if env_val else _default_db(filename)


def _should_compile(task: dict[str, Any], repo_root: str | Path | None) -> bool:
    if str(repo_root or "").strip() or str(task.get("repo_root") or "").strip() or os.environ.get("CONTEXT_COMPILER_REPO_ROOT", "").strip():
        return True
    return any(
        bool(str(task.get(k) or "").strip()) if isinstance(task.get(k), str) else bool(task.get(k))
        for k in ("tools_spec", "system_prompt", "static_repo_map", "focus_files", "include_subdirs", "session_id")
    )


def compile_dispatch_prompt(
    task: dict[str, Any],
    model: str,
    *,
    repo_root: str | Path | None = None,
    cache_db: str | Path | None = None,
    pin_db: str | Path | None = None,
    strict_prefix: bool = True,
) -> dict[str, Any]:
    """Compile a task into a Prefix-Cache-safe prompt and optionally pin session model."""
    raw_prompt = str(task.get("prompt") or "")
    if _disabled() or not _should_compile(task, repo_root):
        return {
            "compiled": False,
            "prompt_text": raw_prompt,
            "prefix_sha256": None,
            "map_tokens": 0,
            "savings_ratio": 0.0,
            "pin_status": None,
        }

    resolved_root = repo_root or task.get("repo_root") or os.environ.get("CONTEXT_COMPILER_REPO_ROOT", "").strip()
    static_map = str(task.get("static_repo_map") or "")
    map_tokens = 0
    savings_ratio = 0.0

    if not static_map and resolved_root:
        cdb = _resolve_db(cache_db if cache_db is not None else task.get("cache_db"), "CONTEXT_COMPILER_CACHE_DB", "symbol-cache.sqlite3")
        focus = _parse_str_list(task.get("focus_files"), "focus_files")
        subdirs = _parse_str_list(task.get("include_subdirs"), "include_subdirs")
        budget = _parse_pos_int(task.get("token_budget", _MISSING), 2048, "token_budget")
        small_b = _parse_pos_int(task.get("small_file_bytes", _MISSING), SMALL_FILE_BYTES, "small_file_bytes")
        compiled_map = compile_repo_map(
            resolved_root,
            focus_files=focus,
            token_budget=budget,
            small_file_bytes=small_b,
            cache_db=cdb,
            include_subdirs=subdirs,
        )
        static_map = compiled_map["map_text"]
        map_tokens = int(compiled_map["map_tokens"])
        savings_ratio = float(compiled_map["savings_ratio"])

    strict_flag = _parse_bool(task.get("strict_prefix", _MISSING), strict_prefix, "strict_prefix")
    assembled = assemble_prompt_blocks(
        tools_spec=str(task.get("tools_spec") or ""),
        system_prompt=str(task.get("system_prompt") or ""),
        static_repo_map=static_map,
        dynamic_task_tail=raw_prompt,
        strict=strict_flag,
    )

    pin_status = None
    session_id = str(task.get("session_id") or "").strip()
    if session_id:
        pdb = _resolve_db(pin_db if pin_db is not None else task.get("pin_db"), "CONTEXT_COMPILER_PIN_DB", "session-pins.sqlite3")
        seat = str(task.get("seat") or "dispatch").strip() or "dispatch"
        policy = str(task.get("prefix_change_policy") or "report")
        if policy not in _ALLOWED_POLICIES:
            raise ValueError(f"unknown prefix_change_policy: {policy!r}")
        pin_res = pin_session_model(
            pdb,
            session_id=session_id,
            seat=seat,
            model=str(model or ""),
            prefix_sha256=assembled["prefix_sha256"],
            allow_override=_parse_bool(task.get("allow_model_override", _MISSING), False, "allow_model_override"),
            prefix_change_policy=policy,
        )
        pin_status = pin_res["status"]

    frozen = assembled["frozen_prefix"]
    tail = assembled["dynamic_tail"]
    combined = f"{frozen}\n\n---\n\n{tail}" if frozen else tail

    return {
        "compiled": True,
        "prompt_text": combined,
        "prefix_sha256": assembled["prefix_sha256"],
        "map_tokens": map_tokens,
        "savings_ratio": savings_ratio,
        "pin_status": pin_status,
    }


def prepare_prompt(task: dict[str, Any], model: str) -> str:
    """Thin 1-line adapter for backend/dispatch/dispatch.py::run_one."""
    return str(compile_dispatch_prompt(task, model)["prompt_text"])
