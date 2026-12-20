#!/usr/bin/env python3
"""拆公开出口守卫 (2026-12-21): 真实数据禁写仓内 public/dist,
合成样例只写 *.example.json 明标演示。"""
import json, pathlib
REPO = pathlib.Path(__file__).resolve().parent.parent.parent
REPO_OUT_DIRS = (REPO / "public", REPO / "dist")


def is_repo_out(out):
    r = pathlib.Path(out).resolve()
    return any(r == d.resolve() or d.resolve() in r.parents
               for d in REPO_OUT_DIRS)


def write_samples(out, names, atomic_bytes):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        ex = name.replace(".json", ".example.json")
        atomic_bytes(out / ex, (json.dumps(
            {"schema": "console-sample/v1", "demo": True,
             "note": "合成样例, 非真实数据", "for": name},
            ensure_ascii=False) + "\n").encode("utf-8"))
    return len(names)
