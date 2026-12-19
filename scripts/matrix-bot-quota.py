#!/usr/bin/env python3
"""bot_quota.evaluate Rust 单判定矩阵对照 (加速Rust3)。

三层对照, 判定语义以 Python 原判定 _evaluate_python 为准:
1. 合成事实层: 注入 freshness/route_evidence/binding_problem 事实
   (status/provider/problem/funding/stale/truth 全维度), 原判定对
   Rust 批量判定逐例比对 seats/alerts 全字段 repr (键序/类型/文案)
   与异常口径 (KeyError/TypeError)。
2. 真输入层: 真 quota/registry/index/truth 走 evaluate() 全输出对照。
3. 探针: 回滚降级明标、二进制缺失/畸形/超时 fail-closed unavailable。
--quick 抽样守卫, 无参全量。
"""
import copy
import datetime
import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "hud"))
import bot_quota  # noqa: E402

NOW = datetime.datetime(2026, 12, 19, 12, 0, 0, tzinfo=datetime.timezone.utc)
QUOTA_DUMMY = {"fetched_at": NOW.isoformat(), "providers": []}
fails = []


def check(label, py, rust):
    if py != rust:
        fails.append((label, py, rust))
        if len(fails) <= 20:
            print("MISMATCH", label, "\n py  ", py, "\n rust", rust)


# ---------- 合成事实注入 ----------
# 当前用例事实, 注入函数读这里; 原判定与薄壳提取共用同一事实。
FACT = {"stale": None, "evidence": {}, "problem": {}}
_real_freshness = bot_quota.qe.freshness
_real_route = bot_quota.qe.route_evidence
_real_problem = bot_quota.resource_config.binding_problem


def install_patches():
    bot_quota.qe.freshness = lambda quota, now=None: FACT["stale"]
    bot_quota.qe.route_evidence = (
        lambda quota, provider, model, now=None: copy.deepcopy(FACT["evidence"][model]))
    bot_quota.resource_config.binding_problem = (
        lambda binding, index: FACT["problem"][binding["sourceId"]])


def restore_patches():
    bot_quota.qe.freshness = _real_freshness
    bot_quota.qe.route_evidence = _real_route
    bot_quota.resource_config.binding_problem = _real_problem


def ev(status, week=56, limiting=None, windows=None, extra=None):
    doc = {"status": status, "weekRemainPct": week,
           "limitingRemainPct": week if limiting is None else limiting,
           "windows": [{"window": "weekly", "remainPct": week}] if windows is None else windows}
    if extra:
        doc.update(extra)
    return doc


MISSING = object()


def build_case(seats, stale, error, truth):
    """seats: [(sid, display, [route...])]; route=dict(provider, funding,
    problem, evidence[, platform]). 返回 (registry, index)。"""
    FACT["stale"] = stale
    FACT["evidence"] = {}
    FACT["problem"] = {}
    registry, index = {"seats": {}}, {}
    for sid, display, routes in seats:
        bindings = []
        for i, r in enumerate(routes):
            source_id = f"{sid}-src{i}"
            model = f"{sid}-m{i}"
            source = {}
            if r.get("provider", MISSING) is not MISSING:
                source["quotaProvider"] = r["provider"]
            if r.get("funding", MISSING) is not MISSING:
                source["funding"] = r["funding"]
            index[source_id] = source
            FACT["evidence"][model] = r["evidence"]
            FACT["problem"][source_id] = r.get("problem")
            bindings.append({"sourceId": source_id,
                             "platform": r.get("platform", f"plat{i}"),
                             "model": model})
        registry["seats"][sid] = {"displayName": display, "bindings": bindings}
    return registry, index


def run_synthetic(cases):
    """cases: [(label, seats, stale, error, truth)] 批量对照。"""
    install_patches()
    pending = []  # (label, py_result, rust_case or exc)
    try:
        for label, seats, stale, error, truth in cases:
            registry, index = build_case(seats, stale, error, truth)
            try:
                py = bot_quota._evaluate_python(
                    QUOTA_DUMMY, registry, index, now=NOW, error=error, truth=truth)
                py_result = ("ok", repr(py["seats"]), repr(py["alerts"]),
                             repr(py["stale"]), repr(py["staleReason"]))
                for row in py["seats"]:
                    if row["boundProvider"] is not None:
                        check(label + " boundProvider升级", None, row["boundProvider"])
            except Exception as exc:  # noqa: BLE001
                py_result = ("exc", type(exc).__name__, str(exc))
            # 提取与原判定共用注入事实, 须在同一 FACT 下紧接着跑
            registry2, index2 = build_case(seats, stale, error, truth)
            try:
                case, stale_reason, _ = bot_quota._extract_case(
                    QUOTA_DUMMY, registry2, index2, NOW, error, truth)
                pending.append((label, py_result, (case, stale_reason)))
            except Exception as exc:  # noqa: BLE001
                pending.append((label, py_result,
                                ("exc", type(exc).__name__, str(exc))))
    finally:
        restore_patches()
    encoded = [p[2][0] for p in pending if p[2][0] != "exc"]
    results = []
    for i in range(0, len(encoded), 500):
        chunk, err = bot_quota._run_bot_quota_rust(encoded[i:i + 500])
        assert not err, err
        results.extend(chunk)
    result_iter = iter(results)
    for label, py_result, rust_side in pending:
        if rust_side[0] == "exc":
            check(label, py_result, rust_side)
            continue
        case, stale_reason = rust_side
        try:
            # 合成层不传 seat_facts: status/problem 非 str 是等价对照域;
            # 生产结构护栏 (传事实) 由 probes 伪造二进制经 evaluate 覆盖。
            seats, alerts = bot_quota._decode_result(next(result_iter))
            rust_result = ("ok", repr(seats), repr(alerts),
                           repr(bool(stale_reason)), repr(stale_reason))
        except Exception as exc:  # noqa: BLE001
            rust_result = ("exc", type(exc).__name__, str(exc))
        check(label, py_result, rust_result)
    return len(cases)


STATUSES = ["quota_ok", "quota_unmapped", "low_quota", "quota_unknown",
            "provider_missing", "pending_registration", "read_failed",
            "stale", "", "weird-status", "fallback_candidate",
            "unavailable", "configured"]
PROBLEMS = [None, "", "source_missing_or_changed", "model_not_authorized",
            "invalid_effort_bounds", "agy_effort_above_high", "configured",
            0, False, 123, True]
PROVIDERS = [None, "", "glm", "minimax", 0, False, True, 1, 1.0, "0",
             ["glm"], {"p": 1}, ("glm",), 10**30, float("nan"), MISSING]
FUNDINGS = [None, "metered", "subscription", "Metered", "", 1, True,
            ["metered"], MISSING]
WEEKS = [None, 0, 5, 9.9, 10, 56, 56.0, 100, True, "56", [56], {"w": 1}]
STALE_VARIANTS = [(None, None), ("", None), (None, "roster_unreadable"),
                  ("quota_stale_or_invalid_time", None),
                  ("quota_refresh_failed", "ignored-error"),
                  (0, None), (False, "err-x"), (123, None)]


def route(provider="glm", status="quota_ok", problem=None, funding="subscription",
          week=56, evidence=None):
    return {"provider": provider, "funding": funding, "problem": problem,
            "evidence": ev(status, week) if evidence is None else evidence}


def synthetic_cases(quick):
    cases = []
    # 1. 单路由: status x problem x funding x stale x provider
    n = 0
    for status, problem, funding, (stale, error), provider in itertools.product(
            STATUSES, PROBLEMS, [None, "metered", "subscription"],
            [(None, None), ("quota_stale_or_invalid_time", None)],
            ["glm", None]):
        cases.append((f"single {status} {problem} {funding} {stale} {provider}",
                      [("a", "甲", [route(provider, status, problem, funding,
                                          WEEKS[n % len(WEEKS)])])],
                      stale, error, None))
        n += 1
    # 2. 双路由 fallback: 主状态/routeStatus x 次状态/routeStatus x provider 对
    pairs = [("glm", "glm"), ("glm", "minimax"), (None, "glm"), ("glm", None),
             (1, True), (1, 1.0), ("glm", ""), (float("nan"), float("nan"))]
    two = []
    for (ps, pp, pf, ss, sp, sf, pair) in itertools.product(
            ["low_quota", "quota_unknown", "quota_ok", "quota_unmapped",
             "provider_missing", "pending_registration", "read_failed", ""],
            [None, "model_not_authorized", "configured"],
            [None, "metered"],
            ["quota_ok", "low_quota", "quota_unknown", "quota_unmapped"],
            [None, "invalid_effort_bounds"],
            [None, "metered"], pairs):
        two.append((f"two {ps} {pp} {pf} {ss} {sp} {sf} {pair}",
                    [("a", "甲", [route(pair[0], ps, pp, pf, 5),
                                  route(pair[1], ss, sp, sf, 90)])],
                    None, None, None))
    cases += two[::4] if quick else two
    # 3. 三/四路由: 同 provider 跳过后继续找、次序优先
    for ps, r2, r3, stale in itertools.product(
            ["low_quota", "quota_unknown"],
            [route("glm", "quota_ok"), route("glm", "low_quota"),
             route("minimax", "quota_ok", "invalid_effort_bounds"),
             route("minimax", "quota_ok", None, "metered")],
            [route("kimi", "quota_ok"), route("kimi", "quota_unknown"),
             route("glm", "quota_ok")],
            [None, "quota_stale_or_invalid_time"]):
        cases.append((f"three {ps} {r2['provider']} {r3['provider']} {stale}",
                      [("a", "甲", [route("glm", ps, week=5), r2, r3,
                                    route("qoder", "quota_ok")])],
                      stale, None, None))
    # 4. 类型扫描: provider/problem/funding/week/evidence 额外键
    for provider, problem in itertools.product(PROVIDERS, PROBLEMS):
        cases.append((f"provtype {provider!r} {problem!r}",
                      [("a", "甲", [route(provider, "low_quota", problem, week=5),
                                    route("minimax", "quota_ok")])],
                      None, None, None))
    for funding, problem in itertools.product(FUNDINGS, PROBLEMS):
        cases.append((f"fundtype {funding!r} {problem!r}",
                      [("a", "甲", [route("glm", "quota_ok", problem, funding)])],
                      None, None, None))
    for week, status in itertools.product(WEEKS, ["quota_ok", "low_quota"]):
        cases.append((f"week {week!r} {status}",
                      [("a", "甲", [route("glm", status, week=week)])],
                      None, None, None))
    extras = [{"provider": "evil"}, {"platform": "evil"}, {"model": "evil"},
              {"routeStatus": "configured"}, {"extraKey": [1, {"x": 2}]},
              {1: "int-key"}, {("t",): "tuple-key"},
              {"provider": "evil", "routeStatus": "configured"}]
    for extra, status in itertools.product(extras, ["quota_ok", "low_quota"]):
        cases.append((f"extra {extra} {status}",
                      [("a", "甲", [route("glm", status, week=5,
                                          evidence=ev(status, 5, extra=extra)),
                                    route("minimax", "quota_ok")])],
                      None, None, None))
    # status 非字符串 (route_evidence 生产恒 str, 判定仍须对齐)
    for status in [123, None, True, ["quota_ok"], {"s": 1}]:
        cases.append((f"status-type {status!r}",
                      [("a", "甲", [route("glm", evidence=ev(status, 5)),
                                    route("minimax", "quota_ok")])],
                      None, None, None))
    # 5. evidence 形状错误与 stale 覆盖
    bad_evidence = [{}, {"status": "low_quota"}, {"weekRemainPct": 5},
                    None, [], "x", 5, True]
    for bad, stale in itertools.product(
            bad_evidence, [None, "quota_stale_or_invalid_time"]):
        cases.append((f"badev {bad!r} {stale}",
                      [("a", "甲", [route("glm", evidence=bad),
                                    route("minimax", "quota_ok")])],
                      stale, None, None))
    for ps in ["low_quota", "quota_ok", "quota_unmapped"]:
        cases.append((f"second-missing-status {ps}",
                      [("a", "甲", [route("glm", ps, week=5),
                                    route("minimax", evidence={"weekRemainPct": 90})])],
                      None, None, None))
    # 无绑定/空席位/stale 变体
    for stale, error in STALE_VARIANTS:
        cases.append((f"unbound {stale!r} {error!r}",
                      [("a", "甲", []), ("b", "乙", [route("glm", "low_quota", week=5)])],
                      stale, error, None))
    cases.append(("no-seats", [], None, None, None))
    cases.append(("no-seats-stale", [], "quota_refresh_failed", None, None))
    # 6. truth 透传不升级
    truth_seat = {"orgSeatId": "a", "truthChannel": "glm",
                  "verificationStatus": "verified", "routeState": "bound"}
    truths = [None, {}, {"seats": []},
              {"generatedAt": "g", "summary": {"x": 1}, "seats": [truth_seat]},
              {"seats": [{**truth_seat, "extra": 1}]},
              {"seats": [{"orgSeatId": "zzz", "truthChannel": "glm",
                          "verificationStatus": "v", "routeState": "r"}]},
              {"seats": [{"orgSeatId": "a", "truthChannel": "glm"}]},
              {"seats": [{"orgSeatId": "a", "verificationStatus": "v",
                          "routeState": "r"}]},
              {"seats": [{**truth_seat, "truthChannel": 123,
                          "verificationStatus": None, "routeState": ["bound"]}]},
              {"seats": ["not-a-dict"]},
              {"seats": None}]
    seat_shapes = [[("a", "甲", [])],
                   [("a", "甲", [route("glm", "quota_ok")])],
                   [("a", "甲", [route("glm", "low_quota", week=5),
                                 route("minimax", "quota_ok")])]]
    for truth, seats, stale in itertools.product(
            truths, seat_shapes, [None, "quota_stale_or_invalid_time"]):
        cases.append((f"truth {truth!r} {len(seats[0][2])} {stale}",
                      seats, stale, None, truth))
    # 7. 随机多席/多路由
    rng = random.Random(20261219)
    n_random = 4000 if quick else 40000
    for i in range(n_random):
        seats = []
        for s in range(rng.randrange(0, 6)):
            routes = [route(rng.choice(PROVIDERS[:-1]), rng.choice(STATUSES),
                            rng.choice(PROBLEMS), rng.choice(FUNDINGS[:-1]),
                            rng.choice(WEEKS))
                      for _ in range(rng.randrange(0, 5))]
            seats.append((f"s{s}", f"席{s}", routes))
        stale, error = rng.choice(STALE_VARIANTS)
        truth = None
        if rng.random() < 0.4:
            truth = {"generatedAt": "g", "summary": {},
                     "seats": [{"orgSeatId": f"s{rng.randrange(0, 6)}",
                                "truthChannel": rng.choice(["glm", "minimax", None]),
                                "verificationStatus": "verified",
                                "routeState": "bound"}]}
        cases.append((f"random {i}", seats, stale, error, truth))
    return cases


# ---------- 真输入层 ----------
def real_cases(quick):
    def source(provider, platform, models, funding="subscription", adapter="x"):
        return {"quotaProvider": provider, "platform": platform,
                "funding": funding, "adapter": adapter,
                "models": {m: {"effortOrder": ["low", "high", "max"]} for m in models}}

    index = {
        "glm-src": source("glm", "p1", ["glm-m"]),
        "mm-src": source("minimax", "p2", ["minimax/M4"]),
        "oc-src": source("opencode-go", "p3", ["oc-m"]),
        "qd-src": source("qoder", "p4", ["qd-m"]),
        "none-src": source(None, "p5", ["free-m"]),
        "metered-src": source("glm", "p6", ["glm-m2"], funding="metered"),
        "agy-src": source("antigravity", "p7", ["gemini-4-neon"], adapter="agy"),
    }

    def binding(src, platform, model, lo="low", hi="high"):
        return {"sourceId": src, "platform": platform, "model": model,
                "minEffort": lo, "maxEffort": hi}

    registry = {"seats": {
        "a": {"displayName": "甲", "bindings": [
            binding("glm-src", "p1", "glm-m"), binding("mm-src", "p2", "minimax/M4")]},
        "b": {"displayName": "乙", "bindings": [
            binding("oc-src", "p3", "oc-m"), binding("qd-src", "p4", "qd-m")]},
        "c": {"displayName": "丙", "bindings": [binding("none-src", "p5", "free-m")]},
        "d": {"displayName": "丁", "bindings": [binding("metered-src", "p6", "glm-m2")]},
        "e": {"displayName": "戊", "bindings": [
            binding("ghost-src", "p9", "x-m")]},
        "f": {"displayName": "己", "bindings": [binding("glm-src", "wrong", "glm-m")]},
        "g": {"displayName": "庚", "bindings": [binding("glm-src", "p1", "no-m")]},
        "h": {"displayName": "辛", "bindings": [
            binding("glm-src", "p1", "glm-m", "max", "low")]},
        "i": {"displayName": "壬", "bindings": [
            binding("agy-src", "p7", "gemini-4-neon", "low", "max")]},
        "j": {"displayName": "癸", "bindings": []},
    }}
    fresh = NOW.isoformat()
    stale = (NOW - datetime.timedelta(seconds=2000)).isoformat()

    def row(provider, lanes, **kw):
        return {"provider": provider, "ok": True, "lanes": lanes, **kw}

    quotas = [
        {"fetched_at": fresh, "providers": [
            row("glm", [{"unit": 6, "percentage": 44}]),
            row("minimax", [{"model": "general", "remain_5h_pct": 90,
                             "remain_week_pct": 80}]),
            row("opencode-go", [{"window": "weekly", "used_pct": 5}]),
            row("qoder", [{"window": "credits", "remaining": 80, "total": 100,
                           "used": 20}]),
            row("antigravity", [{"model": "Gemini Pro", "window": "Weekly",
                                 "remain_pct": 70}])]},
        {"fetched_at": fresh, "providers": [
            row("glm", [{"unit": 6, "percentage": 97}]),
            row("minimax", [{"model": "general", "remain_5h_pct": 3,
                             "remain_week_pct": 2}]),
            row("opencode-go", [{"window": "weekly", "used_pct": 99}]),
            {"provider": "qoder", "ok": False, "status": "pending_registration"}]},
        {"fetched_at": stale, "providers": [row("glm", [{"unit": 6, "percentage": 1}])]},
        {"fetched_at": fresh, "refreshFailed": True, "providers": []},
        {"providers": []},
        {},
        {"fetched_at": fresh, "providers": [
            row("glm", [{"unit": 6, "percentage": 10}]),
            row("glm", [{"unit": 6, "percentage": 10}])]},
        {"fetched_at": (NOW + datetime.timedelta(seconds=60)).isoformat(),
         "providers": [row("glm", [{"unit": 6, "percentage": 10}])]},
    ]
    if quick:
        quotas = quotas[:4]
    truth = {"generatedAt": "g", "summary": {"verified": 1},
             "seats": [{"orgSeatId": "j", "truthChannel": "glm",
                        "verificationStatus": "verified", "routeState": "bound"}]}
    total = 0
    for quota in quotas:
        for truth_arg, error in [(None, None), (truth, None),
                                 (None, "roster_unreadable")]:
            py = bot_quota._evaluate_python(quota, registry, index, now=NOW,
                                            error=error, truth=truth_arg)
            rust = bot_quota.evaluate(quota, registry, index, now=NOW,
                                      error=error, truth=truth_arg)
            check(f"real {quota.get('fetched_at')} {bool(truth_arg)} {error}",
                  repr(py), repr(rust))
            total += 1
    return total


# ---------- 探针 ----------
def probes(quick):
    total = 0
    seats = [("a", "甲", [route("glm", "low_quota", week=5),
                          route("minimax", "quota_ok")])]
    registry, index = build_case(seats, None, None, None)
    install_patches()
    try:
        py = bot_quota._evaluate_python(QUOTA_DUMMY, registry, index, now=NOW)
        # 回滚降级明标
        bot_quota.DEGRADED = True
        try:
            degraded = bot_quota.evaluate(QUOTA_DUMMY, registry, index, now=NOW)
        finally:
            bot_quota.DEGRADED = False
        check("degraded engine", "python-degraded", degraded.get("engine"))
        check("degraded seats", repr(py["seats"]), repr(degraded["seats"]))
        total += 1
        # fail-closed: 缺失/畸形/非零退出/畸形结果/超时
        with tempfile.TemporaryDirectory() as tmp:
            garbage = Path(tmp) / "garbage"
            garbage.write_text("#!/bin/sh\necho not-json\n")
            garbage.chmod(0o755)
            bad_shape = Path(tmp) / "badshape"
            bad_shape.write_text(
                "#!/bin/sh\necho '{\"ok\":true,\"results\":[{\"seats\":\"x\",\"alerts\":[]}]}'\n")
            bad_shape.chmod(0o755)
            bins = ["/nonexistent/console-core", str(garbage), "/bin/false",
                    str(bad_shape)]
            if not quick:
                slow = Path(tmp) / "slow"
                slow.write_text("#!/bin/sh\nsleep 10\n")
                slow.chmod(0o755)
                bins.append(str(slow))
            for binp in bins:
                os.environ["CONSOLE_CORE_BIN"] = binp
                started = time.time()
                out = bot_quota.evaluate(QUOTA_DUMMY, registry, index, now=NOW)
                elapsed = time.time() - started
                check(f"unavailable {binp} engine", "rust-unavailable",
                      out.get("engine"))
                check(f"unavailable {binp} stale", True, out["stale"])
                check(f"unavailable {binp} status", "unavailable",
                      out["seats"][0]["status"])
                check(f"unavailable {binp} routeStatus", "unavailable",
                      out["seats"][0]["routes"][0]["routeStatus"])
                check(f"unavailable {binp} alerts", [], out["alerts"])
                check(f"unavailable {binp} bound", None,
                      out["seats"][0]["boundProvider"])
                check(f"unavailable {binp} reason", True,
                      str(out["staleReason"]).startswith(
                          "bot_quota_rust_unavailable:"))
                if "slow" in binp:
                    check("timeout elapsed<5s", True, elapsed < 5)
                total += 1
            # 伪造结果护栏 (刑部条件1): 结构合法但语义伪造的 Rust 结果
            # 须 fail-closed unavailable, 不得席位消失/boundProvider 升级/
            # quota_ok 造绿。前三例为刑部指定 (空 seats、boundProvider=p9、
            # status=quota_ok 伪造类), 其余自查补齐护栏各分支。
            forged_registry, forged_index = build_case(
                [("a", "甲", [route("glm", "low_quota", week=5),
                              route("minimax", "quota_ok")]),
                 ("b", "乙", [route("minimax", "quota_ok")])],
                None, None, None)

            def forged_seat(sid, n_routes, **over):
                row = {"seatId": sid, "seat": "甲",
                       "configuredProvider": "glm", "boundProvider": None,
                       "candidates": ["glm"], "weekRemainPct": 90,
                       "status": "quota_ok",
                       "routes": [{"__route": [["provider", "glm"],
                                                ["status", "quota_ok"],
                                                ["routeStatus", "configured"]]}
                                  for _ in range(n_routes)]}
                row.update(over)
                return row

            valid_a, valid_b = forged_seat("a", 2), forged_seat("b", 1)
            missing_key = {k: v for k, v in valid_a.items()
                           if k != "weekRemainPct"}
            forged_cases = [
                ("forged-empty-seats", {"seats": [], "alerts": []}),
                ("forged-bound-provider-p9",
                 {"seats": [forged_seat("a", 2, boundProvider="p9"), valid_b],
                  "alerts": []}),
                ("forged-quota-ok-routes-mismatch",
                 {"seats": [forged_seat("a", 0), valid_b], "alerts": []}),
                ("forged-one-seat-short",
                 {"seats": [valid_a], "alerts": []}),
                ("forged-seat-id-order",
                 {"seats": [forged_seat("b", 2), forged_seat("a", 1)],
                  "alerts": []}),
                ("forged-missing-key",
                 {"seats": [missing_key, valid_b], "alerts": []}),
                ("forged-status-not-str",
                 {"seats": [forged_seat("a", 2, status=123), valid_b],
                  "alerts": []}),
                ("forged-reason-not-str",
                 {"seats": [valid_a, valid_b],
                  "alerts": [{"seat": "甲", "from": "glm", "to": None,
                              "reason": 123, "status": "quota_ok"}]}),
            ]
            for label, result in forged_cases:
                fake = Path(tmp) / label
                payload = json.dumps({"ok": True, "results": [result]},
                                     ensure_ascii=False)
                fake.write_text(f"#!/bin/sh\ncat <<'EOF'\n{payload}\nEOF\n")
                fake.chmod(0o755)
                os.environ["CONSOLE_CORE_BIN"] = str(fake)
                out = bot_quota.evaluate(QUOTA_DUMMY, forged_registry,
                                         forged_index, now=NOW)
                check(f"{label} engine", "rust-unavailable", out.get("engine"))
                check(f"{label} stale", True, out["stale"])
                check(f"{label} seat-count", 2, len(out["seats"]))
                check(f"{label} status", ["unavailable", "unavailable"],
                      [s["status"] for s in out["seats"]])
                check(f"{label} alerts", [], out["alerts"])
                check(f"{label} bound", [None, None],
                      [s["boundProvider"] for s in out["seats"]])
                check(f"{label} reason", True,
                      str(out["staleReason"]).startswith(
                          "bot_quota_rust_unavailable: malformed_result:"))
                total += 1
            os.environ.pop("CONSOLE_CORE_BIN", None)
    finally:
        restore_patches()
        os.environ.pop("CONSOLE_CORE_BIN", None)
    # 回滚开关环境口径
    for env_value, expected in [("0", "python True"), (None, "rust False")]:
        env = dict(os.environ)
        if env_value is None:
            env.pop("BOT_QUOTA_RUST_CHECK", None)
        else:
            env["BOT_QUOTA_RUST_CHECK"] = env_value
        proc = subprocess.run(
            [sys.executable, "-c",
             "import bot_quota; print(bot_quota.ENGINE, bot_quota.DEGRADED)"],
            cwd=ROOT / "backend" / "hud", env=env,
            capture_output=True, text=True)
        check(f"rollback env {env_value}", expected, proc.stdout.strip())
        total += 1
    return total


def main():
    quick = "--quick" in sys.argv
    total = run_synthetic(synthetic_cases(quick))
    total += real_cases(quick)
    total += probes(quick)
    print(f"matrix-bot-quota {'quick' if quick else 'full'}: "
          f"{total} cases, {len(fails)} mismatches")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
