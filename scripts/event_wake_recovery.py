#!/usr/bin/env python3
"""event_wake_recovery — 停机回执补扫与去重（P1 漏报修复）。

daemon 停机期间落入 receipts/ 的回执，重启时目录已存在、inotify
不会补报旧文件，必须启动补扫；seen 登记持久化保证同一回执只接力
一次（重启不重复触发）。seen 文件与 daemon 日志同目录。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

SEEN_NAME = ".event-wake-seen.json"


def _fingerprint(p: Path) -> list:
    try:
        st = p.stat()
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return [-1, -1]


def load_seen(state_dir: Path) -> dict:
    try:
        doc = json.loads((Path(state_dir) / SEEN_NAME).read_text())
        return doc if isinstance(doc, dict) else {}
    except Exception:
        return {}


def save_seen(state_dir: Path, seen: dict) -> None:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / (SEEN_NAME + ".tmp")
    tmp.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, state_dir / SEEN_NAME)


def scan_unseen(watch, seen: dict) -> list[str]:
    """扫监听目录存量文件，返回未见过（或已变化）的回执路径并登记。"""
    out = []
    for w in watch:
        w = Path(w)
        if not w.is_dir():
            continue
        try:
            children = sorted(w.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_file():
                continue
            fp = _fingerprint(child)
            if seen.get(str(child)) != fp:
                seen[str(child)] = fp
                out.append(str(child))
    return out


def mark_seen(seen: dict, path: str) -> bool:
    """运行期事件登记；已见同版本返回 False（去重）。"""
    fp = _fingerprint(Path(path))
    if fp == [-1, -1] or seen.get(path) == fp:
        return False
    seen[path] = fp
    return True
