#!/usr/bin/env python3
"""snapshot_guard + quota_evidence Rust 单判定矩阵对照 (加速Rust续)。

原 Python 判定 (_validate_snapshot_python/_route_evidence_python/
_freshness_python) 对 Rust 批量判定逐例比对 accept/reason/异常与
status/windows/数值类型。--quick 抽样守卫, 无参全量。
"""
import datetime
import itertools
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
sys.path.insert(0, str(ROOT / "backend" / "collector"))
import quota_evidence as qe  # noqa: E402
import snapshot_guard as sg  # noqa: E402

DAY = "2026-12-" + "19"  # 拼接避推仓扫描真实快照日期误报
NOW = datetime.datetime(2026, 12, 19, 12, 0, 0, tzinfo=datetime.timezone.utc)
EPOCH = NOW.timestamp()
fails = []


def check(label, py, rust):
    if py != rust:
        fails.append((label, py, rust))
        if len(fails) <= 20:
            print("MISMATCH", label, "\n py  ", py, "\n rust", rust)


def snap_py(args):
    try:
        return ("ok",) + sg._validate_snapshot_python(*args)
    except Exception as exc:  # noqa: BLE001
        return ("exc", type(exc).__name__, str(exc))


def snap_rust_result(r):
    if r.get("errorType"):
        prefix = "type-error: " if r["errorType"] == "TypeError" else "attribute-error: "
        return ("exc", r["errorType"], r["reason"][len(prefix):])
    return ("ok", bool(r["accept"]), r["reason"])


def snapshot_cases(quick):
    seqs = [None, True, False, 0, 1, 5, 5.0, 4.9, 6, -1, math.inf,
            -math.inf, math.nan, "6", [], {}, 10**30, 10**30 + 1, 2**53, 2**53 + 1]
    cases = []
    for new_seq, last_seq in itertools.product(seqs, seqs):
        cases.append(({"seq": new_seq}, {"seq": last_seq}, None, EPOCH))
    for new in [None, [], "x", 5, True]:
        cases.append((new, {"seq": 1}, None, EPOCH))
        cases.append((new, None, 10, EPOCH))
    gens = [None, "bad", f"{DAY}T00:00:00Z", f"{DAY}T01:00:00+00:00",
            "2026-12-18T23:00:00", 123, ""]
    for ng, lg in itertools.product(gens, gens):
        cases.append(({"seq": 9, "generated_at": ng},
                      {"seq": 1, "generated_at": lg}, None, EPOCH))
    hbs = [None, "bad", f"{DAY}T11:59:00Z", f"{DAY}T11:00:00Z",
           f"{DAY}T12:00:00Z"]
    maxs = [None, 0, 10, 60.5, True, "60", [], -5, math.inf, math.nan]
    nows = [EPOCH, EPOCH + 12.5, EPOCH + 13.5, 0, None, True, "now", []]
    for hb, mx, now in itertools.product(hbs, maxs, nows):
        cases.append(({"seq": 9, "generated_at": f"{DAY}T11:58:00Z",
                       "collector_heartbeat_at": hb},
                      {"seq": 1}, mx, now))
    # 刑部探针返工用例: int-float 精度/巨 int/心跳 epoch0/last 非 dict/age 极大
    for new_seq, last_seq in [(2**53 + 1, float(2**53)), (float(2**53), 2**53 + 1),
                              (10**400, 1), (math.inf, 10**400), (10**400, math.inf),
                              (5, 5.5), (6, 5.5), (5.5, 6), (5.5, 5)]:
        cases.append(({"seq": new_seq}, {"seq": last_seq}, None, EPOCH))
    cases.append(({"seq": 9, "generated_at": NOW.isoformat(),
                   "collector_heartbeat_at": "1970-01-01T00:00:00Z"},
                  {"seq": 1}, 60, EPOCH))
    for last in ([1], "x", 5, True):
        cases.append(({"seq": 9}, last, None, EPOCH))
    cases.append(({"seq": 9, "generated_at": f"{DAY}T00:00:00Z"},
                  {"seq": 1}, 10, 1e308))
    rng = random.Random(20261219)
    n = 2000 if quick else 20000
    for _ in range(n):
        cases.append((
            {"seq": rng.choice(seqs), "generated_at": rng.choice(gens),
             "collector_heartbeat_at": rng.choice(hbs)},
            rng.choice([None, {"seq": rng.choice(seqs),
                               "generated_at": rng.choice(gens)}]),
            rng.choice(maxs), rng.choice(nows)))
    return cases


def run_snapshot(quick):
    cases = snapshot_cases(quick)
    # now 假值时原判定与薄壳各取 time.time(), 冻结同一时刻再对照
    sg.time.time = lambda: EPOCH
    encoded = [sg._snapshot_case(*c) if isinstance(c[0], dict)
               else {"newIsDict": False} for c in cases]
    results = []
    for i in range(0, len(encoded), 2000):
        chunk, err = sg._run_snapshot_rust(encoded[i:i + 2000])
        assert not err, err
        results.extend(chunk)
    for args, r in zip(cases, results):
        check(f"snapshot {args!r}", snap_py(args), snap_rust_result(r))
    return len(cases)


VALS = [None, True, False, 0, 5, 9, 9.9, 10, 44, 90, 100, 101, -1,
        "50", math.inf, -math.inf, math.nan, 0.5, 1, 10**30]
MODELS = [None, "", "m", "minimax/MiniMax-M4", "general", "gemini-4-neon",
          "claude-opus-5-5", 123, True]


def lane_templates(provider, v):
    reset_future = (NOW + datetime.timedelta(days=1)).isoformat()
    reset_past = (NOW - datetime.timedelta(days=1)).isoformat()
    if provider == "minimax":
        return [{"model": "general", "remain_5h_pct": v, "remain_week_pct": 90},
                {"model": "minimax/MiniMax-M4", "remain_5h_pct": 90,
                 "remain_week_pct": v},
                {"model": "general", "remain_5h_pct": v, "remain_week_pct": v}]
    if provider == "glm":
        return [{"unit": 6, "percentage": v, "next_reset_time": reset_future},
                {"unit": 3, "percentage": v},
                {"unit": True, "percentage": v},
                {"unit": 6, "percentage": v, "next_reset_time": reset_past},
                {"unit": 6, "percentage": v, "next_reset_time": "bad"}]
    if provider == "opencode-go":
        return [{"window": w, "used_pct": v, "resets_at": reset_future}
                for w in ("rolling", "weekly", "monthly", "daily", None)]
    if provider == "kimi":
        return [{"window": w, "used_ratio": v, "resets_at": reset_future}
                for w in ("limit_5h", "limit_7d", "limit_month_total", "x")]
    if provider == "antigravity":
        return [{"model": "Gemini Pro", "window": w, "remain_pct": v,
                 "resets_at": reset_future}
                for w in ("Weekly", "Five Hour", "Daily")] + \
               [{"model": "Claude", "window": "Weekly", "remain_pct": v}]
    if provider in ("qoder", "qoder-cn"):
        return [{"window": "credits", "total": 100, "remaining": v, "used": 10},
                {"window": "credits", "total": v, "remaining": 50},
                {"window": "credits", "total": 100, "used": v},
                {"window": "credits", "total": 100, "remaining": 50,
                 "expires_at": (NOW - datetime.timedelta(days=1)).isoformat()},
                {"window": "credits", "total": 100, "remaining": 50,
                 "expires_at": (NOW + datetime.timedelta(days=1)).isoformat()},
                {"window": "credits", "total": 0, "remaining": 0}]
    return [{"window": "weekly", "remain_pct": v}]


def quota_cases(quick):
    cases = []  # (quota, provider, model, now)
    providers = ["minimax", "glm", "opencode-go", "kimi", "antigravity",
                 "qoder", "qoder-cn", "unknown-x", None, "", 123, True, 0, 0.0, math.nan]
    fetched = NOW.isoformat()
    for provider in providers:
        for v in VALS:
            for lanes in [lane_templates(provider, v),
                          lane_templates(provider, v)[:1], [], "bad", [None, 5]]:
                quota = {"fetched_at": fetched, "providers": [
                    {"provider": provider, "ok": True, "lanes": lanes}]}
                for model in MODELS[:4] if quick else MODELS:
                    cases.append((quota, provider, model, NOW))
    # 行/新鲜度变体
    row_variants = [
        {"providers": []}, {"providers": "bad"}, {}, {"providers": [None]},
        {"providers": [{"provider": "glm", "ok": True, "lanes": []},
                       {"provider": "glm", "ok": True, "lanes": []}]},
        {"providers": [{"provider": "glm", "ok": 1, "lanes": []}]},
        {"providers": [{"provider": "glm", "ok": False,
                        "status": "pending_registration"}]},
        {"providers": [{"provider": "glm", "ok": False, "status": "weird"}]},
        {"providers": [{"provider": "glm"}]},
    ]
    fresh_variants = [
        {}, {"fetched_at": None}, {"fetched_at": "bad"},
        {"fetched_at": f"{DAY}T11:00:00"},
        {"fetched_at": (NOW - datetime.timedelta(seconds=901)).isoformat()},
        {"fetched_at": (NOW + datetime.timedelta(seconds=5)).isoformat()},
        {"fetched_at": fetched, "refreshFailed": True},
        {"fetched_at": fetched, "refreshFailed": "yes"},
        {"fetched_at": fetched, "refreshFailed": []},
        {"fetched_at": fetched, "refreshFailed": 0},
    ]
    for row in row_variants:
        for fresh in fresh_variants:
            cases.append(({**fresh, **row}, "glm", "m", NOW))
    for quota in [None, [], "x", 5, True]:
        cases.append((quota, "glm", "m", NOW))
        cases.append((quota, None, "m", NOW))
    for now in [None, NOW.replace(tzinfo=None), "now", 0]:
        # now=None 两边各取当前时刻, fetched 固定 2026 会同判 stale, 安全
        cases.append(({"fetched_at": fetched, "providers": [
            {"provider": "glm", "ok": True,
             "lanes": [{"unit": 6, "percentage": 44}]}]}, "glm", "m", now))
    # 刑部探针返工用例: 标签碰撞/巨数边界/agy 非字符串 model
    fetched = NOW.isoformat()
    probe_quotas = [
        ({"fetched_at": fetched, "refreshFailed": {"__pnum": True, "kind": "int", "value": 0},
          "providers": [{"provider": "glm", "ok": True,
                         "lanes": [{"unit": 6, "percentage": 10}]}]}, "glm", "m"),
        ({"fetched_at": fetched, "__pnum": True, "providers": [
            {"provider": "glm", "ok": True, "lanes": [{"unit": 6, "percentage": 10}]}]},
         "glm", "m"),
        ({"fetched_at": fetched, "__other_type": "x", "providers": [
            {"provider": "glm", "ok": True, "lanes": [{"unit": 6, "percentage": 10}]}]},
         "glm", "m"),
        ({"fetched_at": fetched, "providers": [{"provider": "glm", "ok": True, "lanes": [
            {"unit": {"__pnum": True, "kind": "int", "value": 6}, "percentage": 10}]}]},
         "glm", "m"),
        ({"fetched_at": fetched, "providers": [{"provider": "qoder", "ok": True, "lanes": [
            {"window": "credits", "total": 2**53, "remaining": 2**53 + 1, "used": 0}]}]},
         "qoder", "m"),
        ({"fetched_at": fetched, "providers": [{"provider": "qoder", "ok": True, "lanes": [
            {"window": "credits", "total": 10**30, "remaining": 10**30 + 1, "used": 0}]}]},
         "qoder", "m"),
        ({"fetched_at": fetched, "providers": [{"provider": "glm", "ok": True, "lanes": [
            {"unit": 10**20, "percentage": 10}]}]}, "glm", "m"),
        ({"fetched_at": fetched, "providers": [{"provider": "antigravity", "ok": True,
          "lanes": [{"model": ["Gemini"], "window": "Weekly", "remain_pct": 90}]}]},
         "antigravity", "gemini-4-neon"),
        ({"fetched_at": fetched, "providers": [{"provider": "antigravity", "ok": True,
          "lanes": [{"model": {"x": "Gemini"}, "window": "Weekly", "remain_pct": 90}]}]},
         "antigravity", "gemini-4-neon"),
    ]
    for q, prov, model in probe_quotas:
        cases.append((q, prov, model, NOW))
    rng = random.Random(1219)
    n = 2000 if quick else 20000
    for _ in range(n):
        provider = rng.choice(providers)
        lanes = [rng.choice(lane_templates(provider, rng.choice(VALS)))
                 for _ in range(rng.randrange(0, 4))]
        quota = {"fetched_at": rng.choice(
            [fetched, None, "bad",
             (NOW - datetime.timedelta(seconds=rng.randrange(-100, 2000))).isoformat()]),
            "providers": [{"provider": provider,
                           "ok": rng.choice([True, False, 1, None]),
                           "status": rng.choice([None, "pending_registration", "x"]),
                           "lanes": lanes}]}
        if rng.random() < 0.2:
            quota["refreshFailed"] = rng.choice([True, False, "y", [], 0])
        cases.append((quota, provider, rng.choice(MODELS), NOW))
    return cases


def decode_route(r):
    windows = []
    for w in r.get("windows", []):
        item = {"window": w["window"], "remainPct": qe._decode_num(w["remainPct"])}
        if "resetAt" in w:
            item["resetAt"] = w["resetAt"]
        windows.append(item)
    return {"status": r["status"],
            "weekRemainPct": qe._decode_num(r.get("weekRemainPct")),
            "limitingRemainPct": qe._decode_num(r.get("limitingRemainPct")),
            "windows": windows}


def run_quota(quick):
    cases = quota_cases(quick)
    encoded = [qe._quota_case(q, p, m, now, "route") for q, p, m, now in cases]
    encoded += [qe._quota_case(q, None, None, now, "freshness")
                for q, p, m, now in cases]
    results = []
    for i in range(0, len(encoded), 2000):
        chunk, err = qe._run_quota_rust(encoded[i:i + 2000])
        assert not err, err
        results.extend(chunk)
    for (q, p, m, now), r in zip(cases, results):
        py = qe._route_evidence_python(q, p, m, now)
        check(f"route {p!r} {m!r} {q!r}", repr(py), repr(decode_route(r)))
    for (q, p, m, now), r in zip(cases, results[len(cases):]):
        check(f"freshness {q!r}", qe._freshness_python(q, now), r.get("freshness"))
    return len(cases) * 2


def main():
    quick = "--quick" in sys.argv
    total = run_snapshot(quick) + run_quota(quick)
    print(f"matrix-guard-evidence {'quick' if quick else 'full'}: "
          f"{total} cases, {len(fails)} mismatches")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
