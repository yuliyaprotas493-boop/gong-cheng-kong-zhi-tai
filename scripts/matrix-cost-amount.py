#!/usr/bin/env python3
"""cost 金额口径判定矩阵: Rust cost-amount-check 单判定 vs
Python oracle (加速Rust18-A, 工部施工; MiniMax/GLM 额度 0
零调用明标降级, DeepSeek 真派用例核后集成, 证据见前端
证据文件)。

背景: backend/orca/cost_amount.py 纯判定 (_matches/
channel_for 渠道匹配、_list_price_estimate 牌价估算、每
渠道金额/status/missing/perTokenRate/isEstimate/unknown)
迁 Rust (backend/core-rust/src/cost_amount.rs), 薄壳只提
取事实 (agent/model/pattern/status 原文不入 stdin, 匹配
只送布尔、status 只送类别码、model 只送排序名次, 数值
保类型编码, env 仅 PATH); 原判定留 *_python 作 oracle/
回滚 (COST_AMOUNT_RUST_CHECK=0 纯 Python 降级非等价明标)。
本矩阵验:
1. 等价: matches 网格 (agents/pats 形态×agent/model 形态,
   含短路异常/大小写/空串 pattern) + channel 场景 (配置序
   首命中/异常渠道前后) + list_price 池 (无价/缺键/非数值
   费率/排序异常/round6 半偶) + channel_amount 网格
   (四 billingType×缺配置/零用量/非数值/bool/inf/nan/
   负数/round6 精确二进制半值) 公共名 (Rust) 与 oracle
   结果 (浮点按 bits) /异常类型/文案一致; summary 夹具
   Rust 与回滚 oracle 全等 (除 generatedAt)。
2. 回滚: env=0 与 oracle 一致 (纯 Python 降级非等价明标)。
3. fail-closed: 二进制缺失/假二进制畸形/假 verdict 造绿
   造红全事实 expected 严格比对必拒且 LAST_RUST_ERROR
   非空, 收敛 False/None/usd=null/金额 null+unknown;
   summary 缺二进制渠道全未匹配+金额明标未知不编。
4. capture: 子进程 env 仅 PATH; stdin 无 marker (agent/
   model/pattern/status/model 名原文)。
5. 畸形 stdin 直连子命令 exit 2。
--quick 确定性子集; CI 在 cargo build 后跑 --quick; 二进制
缺失/未接通 SKIP 明标非零退出, 不造绿。
编码残余明标: int 超 i128/运算溢出 i128 护栏拒绝收敛
fail-closed (不入等价池); dict 子类副作用/自定义相等
非 JSON 配置域不入池。
"""
import itertools
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import cost_amount as ca

fails = []
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


def norm(v):
    if isinstance(v, float):
        return ("float", "nan" if v != v else
                struct.unpack("<Q", struct.pack("<d", v))[0])
    if isinstance(v, dict):
        return {k: norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [norm(x) for x in v]
    return v


def check(label, expected, got):
    if norm(expected) != norm(got):
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def outcome(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as e:  # noqa: BLE001 - 矩阵比对异常类别
        return ("exc", type(e).__name__, str(e))


def matches_cases():
    channels = [
        {}, {"match": None}, {"match": {}}, {"match": "x"},
        {"match": {"agents": ["codex", "claude"]}},
        {"match": {"agents": []}},
        {"match": {"agents": "codex"}},
        {"match": {"agents": {"codex": 1}}},
        {"match": {"agents": 5}},
        {"match": {"modelContainsAny": ["-free", "GLM"]}},
        {"match": {"modelContainsAny": []}},
        {"match": {"modelContainsAny": [""]}},
        {"match": {"modelContainsAny": "glm"}},
        {"match": {"modelContainsAny": [5]}},
        {"match": {"modelContainsAny": [b"glm"]}},
        {"match": {"agents": ["codex"],
                   "modelContainsAny": ["gpt"]}},
        {"match": {"agents": ["other"],
                   "modelContainsAny": [5]}},
        None, "x", [],
    ]
    agents = ["codex", "Codex", "other", None, "", ["codex"], 5]
    models = ["gpt-x", "model-FREE", "glm-5", None, "", 123, ["gpt"]]
    cases = []
    for ch, agent, model in itertools.product(channels, agents, models):
        cases.append((f"matches-{ch!r}-{agent!r}-{model!r}",
                      ch, agent, model))
    return cases


def channel_cases():
    def ch(cid, match):
        return {"id": cid, "match": match}
    pools = [
        [],
        [ch("a", {"agents": ["codex"]})],
        [ch("a", {"modelContainsAny": ["free"]}),
         ch("b", {"agents": ["opencode"]})],
        [ch("a", {"agents": ["opencode"]}),
         ch("b", {"modelContainsAny": ["free"]})],
        [{"id": "bad", "match": "x"},
         ch("b", {"agents": ["codex"]})],
        [ch("a", {"agents": ["codex"]}),
         {"id": "bad", "match": "x"}],
        [ch("a", {}), ch("b", {})],
        [ch("a", {"agents": ["x"]}), ch("a", {"agents": ["codex"]})],
    ]
    cases = []
    for pool in pools:
        for agent, model in (("codex", "gpt"), ("opencode", "m-free"),
                             ("other", "m"), (None, None)):
            cases.append((f"channel-{pool!r}-{agent}-{model}",
                          pool, agent, model))
    cases.append(("channel-noniter", 5, "codex", "gpt"))
    cases.append(("channel-tuple",
                  (ch("a", {"agents": ["codex"]}),), "codex", "gpt"))
    return cases


def list_price_cases():
    def tok(**kw):
        base = {"input": 1000000, "output": 500000, "cacheRead": 100,
                "cacheWrite": 10, "reasoning": 5, "total": 1500115}
        base.update(kw)
        return base
    price = {"models": {
        "m1": {"inputPer1M": 2, "outputPer1M": 10,
               "cacheReadPer1M": 0.2, "cacheWritePer1M": 2.5},
        "half": {"inputPer1M": 7812.5},
        "half2": {"inputPer1M": 23437.5},
        "zero": {"inputPer1M": 0, "outputPer1M": None},
        "str": {"inputPer1M": "x"},
        "bool": {"inputPer1M": True},
        "inf": {"inputPer1M": float("inf")},
        "nan": {"inputPer1M": float("nan")},
        "neg": {"inputPer1M": -2},
        "bad": "x",
        "empty": {},
        "null": None,
    }}
    pools = [
        ({}, price), ({"m1": tok()}, price),
        ({"m1": tok(), "unknown": tok(), "aaa": tok()}, price),
        ({"half": tok(input=1, output=0, cacheRead=0, cacheWrite=0)},
         price),
        ({"half2": tok(input=1, output=0, cacheRead=0, cacheWrite=0)},
         price),
        ({"zero": tok()}, price), ({"str": tok(input=2)}, price),
        ({"bool": tok()}, price), ({"inf": tok()}, price),
        ({"nan": tok()}, price), ({"neg": tok()}, price),
        ({"bad": tok()}, price), ({"empty": tok()}, price),
        ({"null": tok()}, price),
        ({"m1": {"input": 1}}, price),
        ({"m1": tok(input="x")}, price),
        ({"m1": tok(input=1.5)}, price),
        ({"m1": tok(input=True)}, price),
        ({"m1": None}, price),
        ({"m1": tok()}, None), ({"m1": tok()}, {}),
        ({"m1": tok()}, {"models": None}),
        ({"m1": tok()}, {"models": "x"}),
        ({"m1": tok()}, "x"), ({"m1": tok()}, []),
        ({1: tok(), "a": tok()}, price),
        ({"b": tok(), "a": tok()}, price),
        ({"m1": tok(input=0, output=0, cacheRead=0, cacheWrite=0)},
         price),
    ]
    return [(f"listprice-{i}", rows, pm)
            for i, (rows, pm) in enumerate(pools)]


def channel_amount_cases():
    def tok(**kw):
        base = {"input": 100, "output": 10, "cacheRead": 5,
                "cacheWrite": 2, "reasoning": 1, "total": 118}
        base.update(kw)
        return base
    cases = []
    # free / other / 未知 billingType
    for bt in ("free", "other", None, "", "FREE", 5, True):
        for rows, cs in ((0, 0), (3, 0), (0, 2)):
            cases.append((f"amt-{bt!r}-{rows}-{cs}",
                          {"billingType": bt, "status": "orig-status"},
                          tok(), rows, 1.5, cs))
    # metered
    rate_pools = [
        {"input": 2, "output": 10, "cacheRead": 0.2,
         "cacheWrite": 2.5, "reasoning": 0},
        {"input": None}, {}, {"input": 2},
        {"input": "x", "output": 1, "cacheRead": 1,
         "cacheWrite": 1, "reasoning": 1},
        {"input": True, "output": False, "cacheRead": 1,
         "cacheWrite": 1, "reasoning": 1},
        {"input": float("inf"), "output": 1, "cacheRead": 1,
         "cacheWrite": 1, "reasoning": 1},
        {"input": float("nan"), "output": 1, "cacheRead": 1,
         "cacheWrite": 1, "reasoning": 1},
        {"input": -2, "output": 1, "cacheRead": 1,
         "cacheWrite": 1, "reasoning": 1},
        {"input": 7812.5, "output": 0, "cacheRead": 0,
         "cacheWrite": 0, "reasoning": 0},
        "x", [], None, 5,
    ]
    token_pools = [tok(), tok(input=0, output=0, cacheRead=0,
                               cacheWrite=0, reasoning=0, total=0),
                   tok(input=1, output=0, cacheRead=0, cacheWrite=0,
                       reasoning=0, total=1),
                   tok(input=-5), tok(input=1000000000)]
    for rates, tokens, rows in itertools.product(
            rate_pools, token_pools, (0, 2)):
        cases.append((f"amt-metered-{rates!r}-{tokens}-{rows}",
                      {"billingType": "metered", "status": "orig",
                       "ratesPer1M": rates},
                      tokens, rows, 0.0, 0))
    # subscription
    for fee, alloc, total, rows in itertools.product(
            (None, 20, 20.5, 0, -5, True, "x", [], float("inf"),
             float("nan"), 10 ** 18),
            (None, 0, 1000, "x", True),
            (118, 0, -3),
            (0, 2)):
        cases.append((f"amt-sub-{fee!r}-{alloc!r}-{total}-{rows}",
                      {"billingType": "subscription", "status": "orig",
                       "monthlyFee": fee,
                       "allocationPeriodTokens": alloc},
                      tok(total=total), rows, 0.0, 0))
    # credits
    for fee, allow, credits, rows, cs in itertools.product(
            (None, 59, 0, "x", True),
            (None, 1000, 0, "x"),
            (10.0, 0.0, -2.5, 0.0078125),
            (0, 1), (0, 2)):
        cases.append((f"amt-cred-{fee!r}-{allow!r}-{credits}-{rows}-{cs}",
                      {"billingType": "credits", "status": "orig",
                       "monthlyFee": fee,
                       "monthlyCreditsAllowance": allow},
                      tok(), rows, credits, cs))
    return cases


def summary_check():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "cost_config.json").write_text(json.dumps({
            "schema": "cost-config/v1", "effectiveFrom": "2026-12-15",
            "basis": "test", "channels": [
                {"id": "free", "billingType": "free", "currency": "USD",
                 "match": {"agents": ["opencode"],
                           "modelContainsAny": ["-free"]},
                 "status": "免费"},
                {"id": "sub", "billingType": "subscription",
                 "currency": "USD", "match": {"agents": ["codex"]},
                 "monthlyFee": 20, "status": "orig"},
                {"id": "met", "billingType": "metered", "currency": "USD",
                 "match": {"agents": ["claude-code"]},
                 "ratesPer1M": {"input": 2, "output": 10,
                                "cacheRead": 0.2, "cacheWrite": 2.5,
                                "reasoning": 0}, "status": "orig"},
                {"id": "cred", "billingType": "credits", "currency": "CNY",
                 "match": {"agents": ["qoder-cn"]}, "monthlyFee": 59,
                 "monthlyCreditsAllowance": 1000, "status": "orig"},
                {"id": "missing", "billingType": "subscription",
                 "currency": "USD", "match": {"agents": ["kimi"]},
                 "monthlyFee": None, "status": "待填"},
            ]}), encoding="utf-8")
        rows = [
            {"countInTotals": True, "agent": "opencode",
             "model": "m-free", "tokens": {"input": 10, "total": 10}},
            {"countInTotals": True, "agent": "codex", "model": "gpt-x",
             "tokens": {"input": 100, "output": 10, "total": 110}},
            {"countInTotals": True, "agent": "claude-code",
             "model": "claude-sonnet-5",
             "tokens": {"input": 1000000, "total": 1000000}},
            {"countInTotals": True, "agent": "kimi", "model": "k",
             "tokens": {"input": 5, "total": 5}},
            {"countInTotals": True, "agent": "nobody", "model": "x",
             "tokens": {"input": 7, "total": 7}},
            {"countInTotals": False, "agent": "codex", "model": "gpt-x",
             "tokens": {"total": 999}},
        ]
        (base / "cost-ledger.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        (base / "sessions-live.json").write_text(json.dumps({"sessions": [
            {"agent": "qoder-cn", "model": "auto",
             "tokens": {"total": 0, "credits": 10}}]}), encoding="utf-8")
        (base / "price_map.json").write_text(json.dumps({"models": {
            "claude-sonnet-5": {"inputPer1M": 3, "outputPer1M": 15,
                                "cacheReadPer1M": 0.3,
                                "cacheWritePer1M": 3.75}}}),
            encoding="utf-8")
        got = ca.summary(base)
        saved = os.environ.get("COST_AMOUNT_RUST_CHECK")
        os.environ["COST_AMOUNT_RUST_CHECK"] = "0"
        try:
            expected = ca.summary(base)
        finally:
            if saved is None:
                os.environ.pop("COST_AMOUNT_RUST_CHECK", None)
            else:
                os.environ["COST_AMOUNT_RUST_CHECK"] = saved
        for doc in (got, expected):
            doc.pop("generatedAt", None)
        check("summary-rust-vs-oracle", expected, got)
        check("summary-last-empty", None, ca.LAST_RUST_ERROR)
    return 1


def run_pool():
    pool = 0
    groups = [
        (matches_cases(), ca._matches, ca._matches_python),
        (channel_cases(),
         lambda pool_, a, m: (ca.channel_for(pool_, a, m) or {}).get("id")
         if not isinstance(pool_, int) else ca.channel_for(pool_, a, m),
         lambda pool_, a, m: (ca.channel_for_python(pool_, a, m) or {}
                              ).get("id")
         if not isinstance(pool_, int)
         else ca.channel_for_python(pool_, a, m)),
        (list_price_cases(), ca._list_price_estimate,
         ca._list_price_estimate_python),
        (channel_amount_cases(), ca._channel_amount,
         ca._channel_amount_python),
    ]
    for cases, rust_fn, oracle_fn in groups:
        stride = 7 if QUICK else 1
        for i, case in enumerate(cases):
            if i % stride:
                continue
            label, args = case[0], case[1:]
            check(label, outcome(oracle_fn, *args),
                  outcome(rust_fn, *args))
            pool += 1
    pool += summary_check()
    return pool


def fake_binary(tmp, body):
    path = Path(tmp) / "fake-core"
    path.write_text("#!/usr/bin/env python3\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def fail_closed_checks():
    saved = os.environ.get("CONSOLE_CORE_BIN")
    tok = {"input": 100, "output": 10, "cacheRead": 5,
           "cacheWrite": 2, "reasoning": 1, "total": 118}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["CONSOLE_CORE_BIN"] = str(Path(tmp) / "missing")
            check("fc-missing-matches", False, ca._matches(
                {"match": {"agents": ["codex"]}}, "codex", "gpt"))
            check("fc-missing-last", True, bool(ca.LAST_RUST_ERROR))
            check("fc-missing-channel", None, ca.channel_for(
                [{"id": "a", "match": {"agents": ["codex"]}}],
                "codex", "gpt"))
            check("fc-missing-listprice", None, ca._list_price_estimate(
                {"m1": tok}, {"models": {"m1": {"inputPer1M": 2}}})["usd"])
            judged = ca._channel_amount(
                {"billingType": "free", "status": "orig"}, tok, 1, 0.0, 0)
            check("fc-missing-amount", None, judged["amount"])
            check("fc-missing-unknown", True, judged["unknown"])
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(
                tmp, "print('not json')\n")
            check("fc-malformed-matches", False, ca._matches(
                {"match": {"agents": ["codex"]}}, "codex", "gpt"))
            check("fc-malformed-last", True, bool(ca.LAST_RUST_ERROR))
            # 假 verdict 全造绿: 全事实 expected 必拒
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, (
                "import json,sys\n"
                "cases=json.load(sys.stdin)['cases']\n"
                "v={'matches':'{\"matched\":true}',"
                "'channel':'{\"index\":0}',"
                "'list_price':'{\"usd\":\"0000000000000000\","
                "\"priced\":1,\"unpricedIndices\":[]}',"
                "'channel_amount':'{\"amount\":\"0000000000000000\","
                "\"statusKind\":\"free\",\"missing\":[],"
                "\"perTokenRate\":null,\"isEstimate\":false,"
                "\"unknown\":false}'} \n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v[c['kind']]} "
                "for c in cases]}))\n"))
            check("fc-fake-matches", False, ca._matches(
                {"match": {"agents": ["other"]}}, "codex", "gpt"))
            check("fc-fake-channel", None, ca.channel_for(
                [{"id": "a", "match": {"agents": ["other"]}}],
                "codex", "gpt"))
            check("fc-fake-listprice", None, ca._list_price_estimate(
                {"unknown": tok}, {"models": {}})["usd"])
            judged = ca._channel_amount(
                {"billingType": "metered", "status": "orig",
                 "ratesPer1M": {"input": None}}, tok, 1, 0.0, 0)
            check("fc-fake-amount", None, judged["amount"])
            check("fc-fake-last", True, bool(ca.LAST_RUST_ERROR))
            # 假 verdict 全造红: 合法输入亦必拒
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, (
                "import json,sys\n"
                "cases=json.load(sys.stdin)['cases']\n"
                "v={'matches':'{\"matched\":false}',"
                "'channel':'{\"index\":null}',"
                "'list_price':'{\"usd\":null,\"priced\":0,"
                "\"unpricedIndices\":[0]}',"
                "'channel_amount':'{\"amount\":null,"
                "\"statusKind\":\"orig\",\"missing\":[],"
                "\"perTokenRate\":null,\"isEstimate\":true,"
                "\"unknown\":true}'} \n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v[c['kind']]} "
                "for c in cases]}))\n"))
            check("fc-fake-red-matches", False, ca._matches(
                {"match": {"agents": ["codex"]}}, "codex", "gpt"))
            check("fc-fake-red-channel", None, ca.channel_for(
                [{"id": "a", "match": {"agents": ["codex"]}}],
                "codex", "gpt"))
            check("fc-fake-red-listprice", None,
                  ca._list_price_estimate(
                      {"m1": tok},
                      {"models": {"m1": {"inputPer1M": 2}}})["usd"])
            judged = ca._channel_amount(
                {"billingType": "free", "status": "orig"}, tok, 1, 0.0, 0)
            check("fc-fake-red-amount", None, judged["amount"])
            check("fc-fake-red-last", True, bool(ca.LAST_RUST_ERROR))
    finally:
        if saved is None:
            os.environ.pop("CONSOLE_CORE_BIN", None)
        else:
            os.environ["CONSOLE_CORE_BIN"] = saved
    check("fc-real-ok", True, ca._matches(
        {"match": {"agents": ["codex"]}}, "codex", "gpt"))
    check("fc-real-last-empty", None, ca.LAST_RUST_ERROR)


def capture_checks():
    saved = os.environ.get("CONSOLE_CORE_BIN")
    tok = {"input": 1, "output": 0, "cacheRead": 0, "cacheWrite": 0,
           "reasoning": 0, "total": 1}
    calls = [
        lambda: ca._matches(
            {"match": {"agents": [MARKER],
                       "modelContainsAny": [MARKER]}},
            MARKER, MARKER),
        lambda: ca.channel_for(
            [{"id": MARKER, "match": {"agents": [MARKER]}}],
            MARKER, MARKER),
        lambda: ca._list_price_estimate(
            {MARKER: tok}, {"models": {MARKER: {"inputPer1M": 2}}}),
        lambda: ca._channel_amount(
            {"billingType": "subscription", "status": MARKER,
             "label": MARKER, "monthlyFee": 20}, tok, 1, 0.0, 0),
    ]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp) / "capture.json"
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, (
                "import json,os,sys\n"
                f"open({str(capture)!r},'w').write(json.dumps("
                "{'env':sorted(os.environ),'stdin':sys.stdin.read()}))\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':'{}'}]}))\n"))
            for i, call in enumerate(calls):
                call()
                doc = json.loads(capture.read_text())
                check(f"capture-env-only-path-{i}", True,
                      set(doc["env"]) <= {"PATH", "LC_CTYPE"})
                check(f"capture-no-marker-{i}", False,
                      MARKER in doc["stdin"])
    finally:
        if saved is None:
            os.environ.pop("CONSOLE_CORE_BIN", None)
        else:
            os.environ["CONSOLE_CORE_BIN"] = saved


def malformed_stdin_checks():
    for label, payload in (("empty", ""), ("not-json", "x"),
                           ("no-cases", "{}"),
                           ("bad-kind", '{"cases":[{"kind":"nope"}]}'),
                           ("bad-fact", '{"cases":[{"kind":"matches"}]}'),
                           ("bad-bt", '{"cases":[{"kind":"channel_amount",'
                            '"btKind":"nope","rowsTruthy":false,'
                            '"creditsSessionsTruthy":false}]}')):
        proc = subprocess.run([str(BIN), "cost-amount-check",
                               "--stdin"], input=payload,
                              capture_output=True, text=True, timeout=10)
        check(f"malformed-{label}", 2, proc.returncode)


def rollback_checks():
    saved = os.environ.get("COST_AMOUNT_RUST_CHECK")
    os.environ["COST_AMOUNT_RUST_CHECK"] = "0"
    tok = {"input": 100, "output": 10, "cacheRead": 5,
           "cacheWrite": 2, "reasoning": 1, "total": 118}
    try:
        check("rollback-matches", True, ca._matches(
            {"match": {"agents": ["codex"]}}, "codex", "gpt"))
        check("rollback-channel", "a", ca.channel_for(
            [{"id": "a", "match": {"agents": ["codex"]}}],
            "codex", "gpt")["id"])
        check("rollback-listprice", 0.2, ca._list_price_estimate(
            {"m1": {"input": 100000, "output": 0, "cacheRead": 0,
                    "cacheWrite": 0}},
            {"models": {"m1": {"inputPer1M": 2}}})["usd"])
        check("rollback-amount", 0.0, ca._channel_amount(
            {"billingType": "free", "status": "orig"},
            tok, 1, 0.0, 0)["amount"])
    finally:
        if saved is None:
            os.environ.pop("COST_AMOUNT_RUST_CHECK", None)
        else:
            os.environ["COST_AMOUNT_RUST_CHECK"] = saved


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP cost-amount matrix: binary missing {BIN} "
              "(cargo build --release first); not green")
        return 1
    probe = subprocess.run(
        [str(BIN), "cost-amount-check", "--stdin"],
        input='{"cases":[{"kind":"matches","fact":'
              '{"agentsTruthy":true,"agentInAgents":true,'
              '"patsTruthy":false,"anyPatMatch":null}}]}',
        capture_output=True, text=True, timeout=10)
    if probe.returncode != 0 or "matched" not in probe.stdout:
        print("SKIP cost-amount matrix: subcommand not wired "
              f"rc={probe.returncode} out={probe.stdout[:200]} "
              f"err={probe.stderr[:200]}; not green")
        return 1
    pool = run_pool()
    fail_closed_checks()
    capture_checks()
    malformed_stdin_checks()
    rollback_checks()
    mode = "quick" if QUICK else "full"
    print(f"matrix-cost-amount {mode} pool={pool} "
          f"mismatches={len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
