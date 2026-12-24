#!/usr/bin/env python3
"""Stage F · 工作台自身后端性能与 8GB 长稳：确定性前后对照测量。

在隔离临时数据目录中真实运行 backend/orca/snapshot_loop.py --once 若干轮（常驻循环每 30s 一轮的单轮），
用 Python 审计钩子（sitecustomize）统计每一轮：
- 重复进程启动：snapshot_loop 直接派生的子进程数、全部后代进程派生子进程总数、按命令归类；
- 常驻扫描：所有进程的 open / listdir / scandir 审计事件数；
- 日志开销：context-log.jsonl 每轮新增字节与行数、重复同类事件行数；
- 耗时与峰值 RSS（resource.getrusage RUSAGE_CHILDREN）。
用法：python3 scripts/stage-f-backend-perf-measure.py [--repo ROOT] [--cycles 5] [--out FILE]
只写临时目录，不触碰 backend/data 与生产路径，不联网。
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

SITECUSTOMIZE = r'''
import atexit, json, os, sys
_c = {"popen": 0, "open": 0, "listdir": 0, "scandir": 0, "cmds": []}
def _hook(ev, args):
    if ev == "subprocess.Popen":
        _c["popen"] += 1
        try:
            a = args[1]
            _c["cmds"].append(" ".join(map(str, a))[:200] if isinstance(a, (list, tuple)) else str(a)[:200])
        except Exception:
            pass
    elif ev == "open":
        _c["open"] += 1
    elif ev == "os.listdir":
        _c["listdir"] += 1
    elif ev == "os.scandir":
        _c["scandir"] += 1
sys.addaudithook(_hook)
def _dump():
    p = os.environ.get("SF_AUDIT_OUT")
    if p:
        with open(p, "a") as f:
            f.write(json.dumps({"pid": os.getpid(), "argv": [str(x) for x in sys.argv[:3]], **_c}) + "\n")
atexit.register(_dump)
'''


def _cmd_label(cmd: str) -> str:
    parts = cmd.split()
    for p in parts:
        if p.endswith(".py") or p.endswith("console-core"):
            return Path(p).name + (" " + parts[parts.index(p) + 1] if p.endswith("console-core") and len(parts) > parts.index(p) + 1 else "")
    return " ".join(parts[:2])


def measure(repo: Path, cycles: int) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="stage-f-perf-"))
    try:
        data, public, audit_dir = tmp / "data", tmp / "public", tmp / "audit"
        for d in (data, public, audit_dir):
            d.mkdir()
        (audit_dir / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
        env = {**os.environ, "CONSOLE_DATA_DIR": str(data), "SNAPSHOT_PUBLISH_OUT": str(public),
               "PYTHONPATH": str(audit_dir)}
        env.pop("SF_AUDIT_OUT", None)
        log = data / "context-log.jsonl"
        rows = []
        for i in range(cycles):
            audit = tmp / f"audit-{i}.jsonl"
            before_bytes = log.stat().st_size if log.exists() else 0
            before_lines = len(log.read_text(encoding="utf-8", errors="ignore").splitlines()) if log.exists() else 0
            ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
            t0 = time.perf_counter()
            p = subprocess.run([sys.executable, str(repo / "backend/orca/snapshot_loop.py"), "--once"],
                               cwd=str(repo), env={**env, "SF_AUDIT_OUT": str(audit)},
                               capture_output=True, text=True, timeout=300)
            wall = time.perf_counter() - t0
            ru1 = resource.getrusage(resource.RUSAGE_CHILDREN)
            procs = [json.loads(l) for l in audit.read_text().splitlines()] if audit.exists() else []
            mains = [r for r in procs if any(str(a).endswith("snapshot_loop.py") for a in r["argv"])]
            main = mains[0] if mains else {"popen": None, "cmds": []}
            after_bytes = log.stat().st_size if log.exists() else 0
            lines = log.read_text(encoding="utf-8", errors="ignore").splitlines() if log.exists() else []
            events = Counter()
            for ln in lines:
                try:
                    events[json.loads(ln).get("event")] += 1
                except ValueError:
                    pass
            try:
                ok = json.loads(p.stdout).get("ok")
            except ValueError:
                ok = None
            rows.append({
                "cycle": i + 1, "returncode": p.returncode, "cycleOk": ok,
                "directChildSpawns": main["popen"],
                "totalDescendantSpawns": sum(r["popen"] for r in procs),
                "pythonProcessesObserved": len(procs),
                "spawnsByCommand": dict(Counter(_cmd_label(c) for c in main["cmds"])),
                "opencodeProbeSpawns": sum(1 for r in procs for c in r["cmds"] if c.startswith("opencode ")),
                "openEvents": sum(r["open"] for r in procs),
                "listdirEvents": sum(r["listdir"] for r in procs),
                "scandirEvents": sum(r["scandir"] for r in procs),
                "contextLogBytesAdded": after_bytes - before_bytes,
                "contextLogLinesAdded": len(lines) - before_lines,
                "contextLogRepeatedEvents": {k: v for k, v in events.items() if v > 1},
                "wallSec": round(wall, 3),
                "maxChildRssKb": ru1.ru_maxrss if ru1.ru_maxrss >= ru0.ru_maxrss else ru1.ru_maxrss,
                "stderrTail": p.stderr[-300:] if p.returncode else "",
            })
        steady = rows[1:] or rows

        def avg(key):
            vals = [r[key] for r in steady if isinstance(r.get(key), (int, float))]
            return round(sum(vals) / len(vals), 3) if vals else None
        summary = {k: avg(k) for k in ("directChildSpawns", "totalDescendantSpawns", "opencodeProbeSpawns",
                                       "openEvents", "listdirEvents", "scandirEvents",
                                       "contextLogBytesAdded", "contextLogLinesAdded", "wallSec")}
        summary["note"] = "steady = cycles 2..N 平均（首轮含初始化）"
        summary["contextLogTotalBytes"] = log.stat().st_size if log.exists() else 0
        summary["maxChildRssKb"] = max((r["maxChildRssKb"] for r in rows), default=None)
        return {"repo": str(repo), "cycles": cycles, "rows": rows, "steadySummary": summary}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--cycles", type=int, default=5)
    ap.add_argument("--out")
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    res = measure(Path(a.repo).resolve(), a.cycles)
    res["label"] = a.label
    res["measuredAt"] = int(time.time())
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({"label": a.label, "steadySummary": res["steadySummary"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
