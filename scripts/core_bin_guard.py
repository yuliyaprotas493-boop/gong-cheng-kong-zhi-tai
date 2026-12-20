#!/usr/bin/env python3
"""Fail-fast guard for tests that require the compiled console-core binary."""
import os
from pathlib import Path


def require_console_core_bin(repo_root: Path) -> Path:
    env_bin = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    core_bin = Path(env_bin) if env_bin else (
        Path(repo_root) / "backend" / "core-rust" / "target" / "release" / "console-core"
    )
    if not (core_bin.is_file() and os.access(core_bin, os.X_OK)):
        raise AssertionError(
            f"console-core binary missing or not executable: {core_bin} "
            "(set CONSOLE_CORE_BIN or run: "
            "cargo build --release --manifest-path backend/core-rust/Cargo.toml)"
        )
    return core_bin
