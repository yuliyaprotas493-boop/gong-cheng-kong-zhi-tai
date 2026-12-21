#!/usr/bin/env python3
"""ACP client small utilities (extracted from acp_client.py for size ratchet)."""
import shutil
from pathlib import Path


def _which(*cands):
    for c in cands:
        p = Path(c).expanduser()
        if p.is_absolute() and p.exists():
            return str(p)
        w = shutil.which(c)
        if w:
            return w
    return None


def _degraded_msg(exc):
    """落日志前脱敏 (刑部条件2): home 路径缩写 + 疑似令牌参数值打码。"""
    import re as _re
    msg = str(exc)[:400].replace(str(Path.home()), "~")
    msg = _re.sub(r"/home/[^/\s\"']+", "~", msg)
    msg = _re.sub(r"(?i)(bearer)([\"':= ]+)[^\s\"',}]+", r"\1\2***", msg)
    msg = _re.sub(r"(?i)(token|api[_-]?key|secret|password|passwd|"
                  r"authorization)([\"':= ]+)(?:bearer[\"':= ]+)?[^\s\"',}]+",
                  r"\1\2***", msg)
    return msg[:200]
