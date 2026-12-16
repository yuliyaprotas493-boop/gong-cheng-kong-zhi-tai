#!/usr/bin/env python3
"""Compatibility entry point; channel tasks have one canonical implementation."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from channels import channel_tasks as _canonical
from channels.channel_tasks import *  # re-export existing public API


def __getattr__(name):
    return getattr(_canonical, name)


if __name__ == "__main__":
    raise SystemExit(_canonical.main())
