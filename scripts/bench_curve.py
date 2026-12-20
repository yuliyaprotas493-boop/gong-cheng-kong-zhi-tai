#!/usr/bin/env python3
"""bench_curve.py — 16/32 路吞吐曲线严格基准（蓝图第四阶段任务②）。

同一任务同一提示词，n 个任务，parallel 多档同轮实测（串行基线同轮测，
不引用旧数）；每档报墙钟、ok/n、落盘有效数、单路延迟中位/p95、tokens
合计、倍数 vs 串行、并行效率。失败/限流如实记录，不剔除、不重跑凑数。
热 worktree 复用，冷建成本单列。结果 JSON 增量落盘（每档完成即写）。

严格口径（Gemini gemini-4-hydrogen 设计 + 亲核采纳，2026-12-20）：
- p95 = nearest-rank（排序第 ceil(0.95*n) 位），同时报 max 与最慢 2 条原值；
  n=32 时 p95 由最慢 1-2 条决定，噪声大，须与 max 一起看。
- 延迟双口径：ok 样本延迟（绑 n_ok）与全量尝试延迟（含失败真实耗时，
  超时记 censored）。失败不从墙钟/goodput 中剔除。
- 主倍数用 goodput 比值 (valid_p/wall_p)/(valid_1/wall_1)，防「快败提速
  幻觉」（大量 429 秒退使原始墙钟比虚高）；原始墙钟比并列报。
- 并行效率 E(p) = goodput 倍数 / p。
- 错误分类 error_class + http_status 原样记录：429=rate_limit，
  502/503/504/529=overloaded，401/403=auth，402=quota，
  subprocess 超时=client_timeout(censored)，其余=other。
- 档间固定冷却（默认 60s）防上一档滑动窗口限流污染下一档；第二轮逆序
  跑档位，对称检验顺序效应。两轮都报，不挑轮次。
- 不做预热请求：额外请求污染限流窗口，且与第三刀口径不一致；串行档
  本身即热身。同提示词的服务端 prefix cache 不对称无法消除，记录
  cached_tokens 合计供核查，明标于报告。
- 本曲线含每任务子进程冷启（Python import + DNS/TLS）固定开销，不等同
  常驻连接池吞吐；短提示词下该开销占比不可忽略。

用法：
  python3 scripts/bench_curve.py [--n 32] [--parallel 1,8,16,32]
      [--rounds 2] [--cooldown 60] [--out path.json]
      [--model deepseek-v4.1-flash]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HELPER = Path.home() / "workspace/custom-connectors/custom.openai-next/bin/chat.py"
PROMPT = "只回数字，不要解释：17+25 等于几？"
TASK_TIMEOUT_S = 150  # chat.py 内部 HTTP timeout=120，外层留余量


def classify(http: int | None, timed_out: bool, proc_ok: bool) -> str:
    if timed_out:
        return "client_timeout"
    if http == 200 and proc_ok:
        return "ok"
    if http == 429:
        return "rate_limit"
    if http in (502, 503, 504, 529):
        return "overloaded"
    if http in (401, 403):
        return "auth"
    if http == 402:
        return "quota"
    if http is None:
        return "no_http_status"
    return f"http_{http}"


def model_task(idx: int, workdir: Path, model: str, tag: str) -> dict:
    t0 = time.monotonic()
    timed_out = False
    out, err, rc = "", "", None
    try:
        proc = subprocess.run(
            [sys.executable, str(HELPER), "chat", model, PROMPT],
            capture_output=True, text=True, timeout=TASK_TIMEOUT_S, cwd=workdir)
        out, err, rc = proc.stdout or "", proc.stderr or "", proc.returncode
    except subprocess.TimeoutExpired as e:
        timed_out = True
        out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
    dt = time.monotonic() - t0
    m_http = re.match(r"\((\d+),", out.strip())
    http = int(m_http.group(1)) if m_http else None
    ok = (rc == 0 and http == 200)
    def grab(key):
        m = re.search(rf"'{key}': (\d+)", out)
        return int(m.group(1)) if m else None
    row = {
        "idx": idx, "ok": ok, "seconds": round(dt, 3),
        "http_status": http, "returncode": rc,
        "error_class": classify(http, timed_out, rc == 0),
        "censored": timed_out,
        "prompt_tokens": grab("prompt_tokens"),
        "completion_tokens": grab("completion_tokens"),
        "total_tokens": grab("total_tokens"),
        "cached_tokens": grab("cached_tokens"),
        "raw_truncated": (out[:400] if not ok else ""),
        "stderr_truncated": err[:200],
    }
    f = workdir / f"result-{tag}-{idx}.txt"
    f.write_text(f"ok={ok} seconds={dt:.3f} http={http}\n{out[:500]}\n")
    row["disk_valid"] = f.exists() and f.stat().st_size > 0 and ok
    return row


def make_hot_worktrees(n: int):
    root = Path(tempfile.mkdtemp(prefix="bench-curve-"))
    repo = root / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "b@b",
           "GIT_COMMITTER_NAME": "bench", "GIT_COMMITTER_EMAIL": "b@b"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=env)
    (repo / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "seed"], check=True, env=env)
    t0 = time.monotonic()
    trees = []
    for i in range(n):
        wt = root / f"wt-{i}"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q",
                        "-b", f"bench-{i}", str(wt)], check=True, env=env)
        trees.append(wt)
    return root, trees, time.monotonic() - t0


def pct_nearest_rank(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    k = max(1, math.ceil(q * len(sorted_vals)))
    return sorted_vals[k - 1]


def summarize(rows: list[dict], wall: float, n: int) -> dict:
    ok_rows = [r for r in rows if r["ok"]]
    valid = sum(1 for r in rows if r["disk_valid"])
    ok_lat = sorted(r["seconds"] for r in ok_rows)
    all_lat = sorted(r["seconds"] for r in rows)
    err_counts: dict[str, int] = {}
    for r in rows:
        if not r["ok"]:
            err_counts[r["error_class"]] = err_counts.get(r["error_class"], 0) + 1
    def tok(key):
        vals = [r[key] for r in rows if r[key] is not None]
        return sum(vals) if vals else None
    return {
        "wall_s": round(wall, 3),
        "ok": len(ok_rows), "n": n, "disk_valid": valid,
        "goodput_per_s": round(valid / wall, 4) if wall else None,
        "ok_latency_s": {
            "n_ok": len(ok_rows),
            "median": round(statistics.median(ok_lat), 3) if ok_lat else None,
            "p95_nearest_rank": pct_nearest_rank(ok_lat, 0.95),
            "max": ok_lat[-1] if ok_lat else None,
            "slowest2": ok_lat[-2:] if ok_lat else [],
        },
        "all_attempts_latency_s": {
            "median": round(statistics.median(all_lat), 3) if all_lat else None,
            "p95_nearest_rank": pct_nearest_rank(all_lat, 0.95),
            "max": all_lat[-1] if all_lat else None,
            "censored_count": sum(1 for r in rows if r["censored"]),
        },
        "tokens": {k: tok(k) for k in
                   ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens")},
        "avg_completion_tokens_ok": (
            round(statistics.mean([r["completion_tokens"] for r in ok_rows
                                   if r["completion_tokens"] is not None]), 1)
            if any(r["completion_tokens"] is not None for r in ok_rows) else None),
        "error_counts": err_counts,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=32)
    ap.add_argument("--parallel", default="1,8,16,32")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--cooldown", type=float, default=60.0)
    ap.add_argument("--model", default="deepseek-v4.1-flash")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    levels = [int(x) for x in args.parallel.split(",")]
    n = args.n
    root, trees, cold_s = make_hot_worktrees(n)
    result = {
        "meta": {
            "started_at": datetime.now(timezone.utc).isoformat(),
            "model": args.model, "helper": str(HELPER), "prompt": PROMPT,
            "n": n, "levels": levels, "rounds_planned": args.rounds,
            "cooldown_s": args.cooldown, "task_timeout_s": TASK_TIMEOUT_S,
            "worktree_cold_setup_s": round(cold_s, 3),
            "worktree_cold_per_tree_ms": round(cold_s / n * 1000, 1),
            "p95_method": "nearest-rank ceil(0.95*n)",
            "speedup_method": "goodput ratio (valid/wall) vs same-round parallel=1; raw wall ratio also reported",
            "warmup": "none (extra requests would pollute rate-limit window; serial level warms up)",
            "note": "per-task subprocess cold start included; not a persistent connection pool",
        },
        "rounds": [],
    }
    print(f"bench_curve n={n} levels={levels} rounds={args.rounds} "
          f"cooldown={args.cooldown}s model={args.model}", flush=True)
    print(f"  冷建 {n} worktree: {cold_s:.2f}s ({cold_s/n*1000:.0f}ms/个) 单列不计入档位墙钟", flush=True)

    def dump():
        if args.out:
            Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1))

    try:
        for rnd in range(1, args.rounds + 1):
            order = levels if rnd % 2 == 1 else list(reversed(levels))
            rnd_rec = {"round": rnd, "order": order, "levels": {}}
            result["rounds"].append(rnd_rec)
            for li, par in enumerate(order):
                if not (rnd == 1 and li == 0) and args.cooldown > 0:
                    print(f"  冷却 {args.cooldown:.0f}s …", flush=True)
                    time.sleep(args.cooldown)
                tag = f"r{rnd}-p{par}"
                started = datetime.now(timezone.utc).isoformat()
                load0 = os.getloadavg()
                t0 = time.monotonic()
                with ThreadPoolExecutor(max_workers=par) as pool:
                    rows = list(pool.map(
                        lambda i: model_task(i, trees[i], args.model, tag), range(n)))
                wall = time.monotonic() - t0
                summ = summarize(rows, wall, n)
                summ.update({"parallel": par, "started_at": started,
                             "ended_at": datetime.now(timezone.utc).isoformat(),
                             "loadavg_start": [round(x, 2) for x in load0],
                             "loadavg_end": [round(x, 2) for x in os.getloadavg()],
                             "rows": rows})
                rnd_rec["levels"][str(par)] = summ
                # 同轮倍数（串行档跑完后回填；逆序轮串行在最后，回填全部）
                base = rnd_rec["levels"].get("1")
                if base:
                    for p_str, s in rnd_rec["levels"].items():
                        p = int(p_str)
                        s["speedup_goodput_vs_serial"] = round(
                            s["goodput_per_s"] / base["goodput_per_s"], 3) if base["goodput_per_s"] else None
                        s["speedup_raw_wall_vs_serial"] = round(
                            base["wall_s"] / s["wall_s"], 3) if s["wall_s"] else None
                        s["parallel_efficiency"] = round(
                            s["speedup_goodput_vs_serial"] / p, 4) if s["speedup_goodput_vs_serial"] else None
                dump()
                print(f"  round{rnd} parallel={par}: wall={wall:.2f}s ok={summ['ok']}/{n} "
                      f"落盘={summ['disk_valid']}/{n} 中位={summ['ok_latency_s']['median']}s "
                      f"p95={summ['ok_latency_s']['p95_nearest_rank']}s max={summ['ok_latency_s']['max']}s "
                      f"tokens={summ['tokens']['total_tokens']} err={summ['error_counts']}"
                      + (f" 倍数(goodput)={summ.get('speedup_goodput_vs_serial')}x "
                         f"效率={summ.get('parallel_efficiency')}" if "speedup_goodput_vs_serial" in summ else ""),
                      flush=True)
    finally:
        result["meta"]["ended_at"] = datetime.now(timezone.utc).isoformat()
        dump()
        subprocess.run(["rm", "-rf", str(root)], check=False)
    print("done", args.out or "(no --out)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
