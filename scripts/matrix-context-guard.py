#!/usr/bin/env python3
"""context_guard 水位判定矩阵: Rust context-guard-check 单判定
vs Python oracle (加速Rust19, 工部施工; MiniMax/GLM 额度 0
零调用明标降级, DeepSeek 真派用例核后集成, 证据见前端
证据文件)。

背景: backend/orca/context_guard.py 纯判定 (window_for/
seat_unknown_reason 分类/est_after/claude_est_usd/collect
行水位 usedPct/overLine/idleHours/decide 处置 plan) 迁
Rust (backend/core-rust/src/context_guard.rs), 薄壳只提取
事实 (agent/sessionId/title/cwd/model/channel/lastError/
decision 原文不入 stdin, 分类送布尔、字符串比较送结果
布尔/异常、note 送类别码, 数值保类型编码, env 仅 PATH);
原判定留 *_python 作 oracle/回滚
(CONTEXT_GUARD_RUST_CHECK=0 纯 Python 降级非等价明标)。
本矩阵验:
1. 等价: window/seat_reason/est_after/claude_est 网格 +
   collect 夹具 (claude/qoder-cn/codex/unsupported 会话×
   policy 形态) + decide 场景 (归档/过线/最近压缩/skip/
   approve/running/不支持/冷却/Claude 费用闸/autoCompact
   关/名额/多行顺序/异常部分变更/畸形类型) 公共名 (Rust)
   与 oracle 结果 (浮点按 bits)/异常类型/文案/状态变更/
   log 一致。时间冻结, log_event 捕获。
2. 回滚: env=0 与 oracle 一致 (纯 Python 降级非等价明标)。
3. fail-closed: 二进制缺失/假二进制畸形/假 verdict fake_green
   全事实 expected 严格比对必拒且 LAST_RUST_ERROR 非空,
   收敛 window=null/席位 judge-unavailable/est_after=null/
   claude_est=inf/collect overLine=False/decide 无 job 无
   approval 逐行 none+判定不可用 note, 不误压不fake_green。
4. capture: 子进程 env 仅 PATH; stdin 无 marker (agent/
   sessionId/title/cwd/model/channel/lastError 原文)。
5. 畸形 stdin 直连子命令 exit 2。
--quick 确定性子集; CI 在 cargo build 后跑 --quick; 二进制
缺失/未接通 SKIP 明标非零退出, 不fake_green。
编码残余明标: int 超 i128/运算溢出 i128 护栏拒绝收敛
fail-closed (不入等价池); dict 子类副作用/自定义相等
非 JSON 域不入池。
"""
import copy
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import context_guard as cg

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
NOW = 1766000000.0
TODAY = datetime.now().strftime("%Y-%m-%d")


class FakeTime:
    def time(self):
        return NOW

    def sleep(self, _sec):
        pass


def norm(v):
    if isinstance(v, float):
        return ("float", "nan" if v != v else
                struct.unpack("<Q", struct.pack("<d", v))[0])
    if isinstance(v, dict):
        return {k: norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [norm(x) for x in v]
    return v


def check(label, expected, got, count_pool=True):
    global pool
    if count_pool:
        pool += 1
    if norm(expected) != norm(got):
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def outcome(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as e:  # noqa: BLE001
        return ("exc", type(e).__name__, str(e))


def pick(items, quick_n):
    return items[:quick_n] if QUICK else items


# ---- window / seat_reason / est 网格 ----
def window_cases():
    models = [None, "", "claude-sonnet-5", "claude-sonnet-5-x",
              "my-claude-model", "gemini-2.5-pro", "gpt-5",
              "CLAUDE", "Claude-Sonnet-5", "claude+gemini",
              "gemini-claude", 123, 0, True, ["claude"], "sonnet-5"]
    for i, m in enumerate(pick(models, 6)):
        check(f"window-{i}-{m!r}", outcome(cg.window_for_python, m),
              outcome(cg.window_for, m))


def seat_cases():
    channels = ["Muse本体", "x Muse本体 y", "agy主号", "反重力",
                "Gemini CLI", "GLM-5.3连接", "MiniMax-M4",
                "glm+minimax", "agy+GLM备用", "opencode-go",
                "", None, "Muse本体+GLM", "gemini+minimax"]
    for i, ch in enumerate(pick(channels, 6)):
        seat = {"channel": ch}
        check(f"seat-{i}-{ch!r}",
              outcome(cg.seat_unknown_reason_python, seat),
              outcome(cg.seat_unknown_reason, seat))


def est_cases():
    ctxs = [None, 0, 1, 10, 30, 50, 1000, 53333, 100000, 250000,
            -100, 100.5, 0.0, True, False, "100", [1], {"a": 1},
            float("inf"), float("-inf"), float("nan"), 10 ** 30,
            1e308, -1e308, 123456789]
    for i, ctx in enumerate(pick(ctxs, 10)):
        check(f"est-after-{i}-{ctx!r}",
              outcome(cg.est_after_python, ctx),
              outcome(cg.est_after, ctx))
    pols = [{"claudeEstUsdPerMTok": 4.5},
            {"claudeEstUsdPerMTok": 0},
            {"claudeEstUsdPerMTok": None},
            {"claudeEstUsdPerMTok": "4.5"},
            {"claudeEstUsdPerMTok": True},
            {}]
    ctxs2 = [None, 0, 100000, 250000, -50000, "x", 33333, 1e9]
    n = 0
    for pol in pols:
        for ctx in ctxs2:
            n += 1
            if QUICK and n % 3:
                continue
            check(f"claude-est-{n}",
                  outcome(cg.claude_est_usd_python, ctx, pol),
                  outcome(cg.claude_est_usd, ctx, pol))


# ---- collect 夹具 ----
def write_jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                    encoding="utf-8")
    return str(path)


def collect_cases():
    saved = (cg.SESSIONS, cg.opencode_models, cg.load_seats,
             cg.claude_running_ids, cg.time)
    try:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            claude_big = write_jsonl(tmp / "big.jsonl", [
                {"type": "assistant", "timestamp": "2026-12-15T00:00:00Z",
                 "message": {"content": "ok", "usage": {
                     "input_tokens": 150000,
                     "cache_read_input_tokens": 60000,
                     "cache_creation_input_tokens": 10000}}}])
            claude_small = write_jsonl(tmp / "small.jsonl", [
                {"type": "assistant", "timestamp": "2026-12-15T00:00:00Z",
                 "message": {"content": "ok", "usage": {
                     "input_tokens": 1000}}}])
            qoder_ratio = write_jsonl(tmp / "q.jsonl", [
                {"type": "runtime-config", "model": "auto",
                 "contextWindow": None},
                {"type": "assistant", "timestamp": "2026-12-15T00:00:00Z",
                 "message": {"content": "ok", "usage": {
                     "input_tokens": 0, "context_usage_ratio": 0.85}}}])
            codex_roll = write_jsonl(tmp / "c.jsonl", [
                {"type": "event_msg", "payload": {
                    "type": "task_started",
                    "model_context_window": 258400}},
                {"type": "event_msg", "payload": {
                    "type": "token_count", "info": {
                        "last_token_usage": {"input_tokens": 240000},
                        "total_token_usage": {"total_tokens": 999999},
                        "model_context_window": 258400}}}])
            sessions = [
                {"agent": "claude-code", "sessionId": "a1",
                 "model": "claude-sonnet-5", "sourceFile": claude_big,
                 "state": "idle", "cwd": "/tmp/x", "title": "big",
                 "lastActivityMs": int((NOW - 3600) * 1000),
                 "lastActivityAt": "2026-12-19T00:00:00Z",
                 "tokens": {"total": 500000}},
                {"agent": "claude-code", "sessionId": "a2",
                 "model": "claude-haiku", "sourceFile": claude_small,
                 "state": "idle", "cwd": "/tmp/y", "title": "small",
                 "lastActivityMs": int((NOW - 100 * 3600) * 1000),
                 "lastActivityAt": "2026-12-15T00:00:00Z",
                 "tokens": {"total": 2000}},
                {"agent": "qoder-cn", "sessionId": "q1", "model": "auto",
                 "sourceFile": qoder_ratio, "state": "idle",
                 "cwd": "/tmp/z", "title": "ratio",
                 "lastActivityMs": int((NOW - 600) * 1000),
                 "lastActivityAt": "2026-12-19T01:00:00Z",
                 "tokens": {"total": 0}},
                {"agent": "codex", "sessionId": "c1", "model": "gpt-x",
                 "sourceFile": codex_roll, "state": "running",
                 "cwd": "/tmp/w", "title": "codex",
                 "lastActivityMs": int(NOW * 1000),
                 "lastActivityAt": "2026-12-19T02:00:00Z",
                 "tokens": {"total": 999999}},
                {"agent": "gemini", "sessionId": "g1", "model": "gemini",
                 "state": "idle", "cwd": "/tmp/v", "title": "gem",
                 "lastActivityMs": 0, "lastActivityAt": None,
                 "tokens": {"total": 10}},
            ]
            (tmp / "sessions-live.json").write_text(
                json.dumps({"sessions": sessions}), encoding="utf-8")
            cg.SESSIONS = tmp / "sessions-live.json"
            cg.opencode_models = lambda: {}
            cg.load_seats = lambda *a: []
            cg.claude_running_ids = lambda: set()
            cg.time = FakeTime()
            pols = [dict(cg.DEFAULT_POLICY),
                    {**cg.DEFAULT_POLICY, "thresholdPct": 10},
                    {**cg.DEFAULT_POLICY, "thresholdTokens": 1000},
                    {**cg.DEFAULT_POLICY, "thresholdTokens": "x"},
                    {k: v for k, v in cg.DEFAULT_POLICY.items()
                     if k != "thresholdPct"}]
            for i, pol in enumerate(pick(pols, 2)):
                def run(rollback):
                    saved_env = os.environ.get(
                        "CONTEXT_GUARD_RUST_CHECK")
                    if rollback:
                        os.environ["CONTEXT_GUARD_RUST_CHECK"] = "0"
                    try:
                        return outcome(
                            cg.collect, copy.deepcopy(pol),
                            {"sessions": {}, "claudeSpend": {},
                             "decisionsSeen": {}})
                    finally:
                        if saved_env is None:
                            os.environ.pop(
                                "CONTEXT_GUARD_RUST_CHECK", None)
                        else:
                            os.environ["CONTEXT_GUARD_RUST_CHECK"] = \
                                saved_env
                check(f"collect-{i}", run(True), run(False))
    finally:
        (cg.SESSIONS, cg.opencode_models, cg.load_seats,
         cg.claude_running_ids, cg.time) = saved


# ---- decide 场景 ----
def make_row(**over):
    row = {"agent": "opencode", "sessionId": "s1", "title": "t",
           "model": "m", "state": "idle", "cwd": "/tmp/x",
           "lastActivityAt": "2026-12-19T00:00:00Z",
           "idleHours": 1.0, "contextTokens": 250000,
           "windowTokens": 1000000, "usedPct": 25.0,
           "overLine": True, "action": "none", "actionNote": "orig",
           "_key": "opencode:s1", "_st": {}}
    row.update(over)
    if "_key" not in over:
        row["_key"] = f"{row['agent']}:{row['sessionId']}"
    return row


def decide_run(spec, oracle):
    rows, pol, state, decisions = copy.deepcopy(spec)
    logs = []
    saved_log, saved_time = cg.log_event, cg.time
    cg.log_event = lambda ev: logs.append(ev) or ev
    cg.time = FakeTime()
    try:
        fn = cg.decide_python if oracle else cg.decide
        try:
            approvals, jobs = fn(rows, pol, state, decisions)
            result = ("ok", approvals, jobs)
        except Exception as e:  # noqa: BLE001
            result = ("exc", type(e).__name__, str(e))
        return result, rows, state, logs
    finally:
        cg.log_event, cg.time = saved_log, saved_time


def decide_spec(rows, pol_over=None, spend=0.0, decisions=None):
    pol = dict(cg.DEFAULT_POLICY)
    if pol_over:
        pol.update(pol_over)
    state = {"sessions": {r["_key"]: r["_st"] for r in rows
                          if isinstance(r, dict) and "_key" in r},
             "claudeSpend": {TODAY: spend}, "decisionsSeen": {}}
    return rows, pol, state, decisions or {}


def decide_cases():
    specs = []
    # 基础分支
    specs.append(("auto", decide_spec([make_row()])))
    specs.append(("not-over", decide_spec([make_row(overLine=False)])))
    specs.append(("running", decide_spec([make_row(state="running")])))
    specs.append(("just-active", decide_spec([make_row(idleHours=0.1)])))
    specs.append(("idle-edge", decide_spec([make_row(idleHours=0.17)])))
    specs.append(("archive", decide_spec([make_row(idleHours=100.0)])))
    specs.append(("archive-not-over",
                  decide_spec([make_row(idleHours=100.0, overLine=False)])))
    specs.append(("unsupported",
                  decide_spec([make_row(agent="gemini")])))
    specs.append(("unsupported-zcode",
                  decide_spec([make_row(agent="zcode")])))
    specs.append(("auto-off", decide_spec(
        [make_row()], pol_over={"autoCompact": False})))
    specs.append(("max-auto-0", decide_spec(
        [make_row()], pol_over={"maxAutoPerCycle": 0})))
    specs.append(("ctx-none-over-pct",
                  decide_spec([make_row(contextTokens=None)])))
    specs.append(("ctx-float",
                  decide_spec([make_row(contextTokens=250000.5)])))
    specs.append(("ctx-str", decide_spec([make_row(contextTokens="x")])))
    specs.append(("idle-none", decide_spec([make_row(idleHours=None)])))
    specs.append(("idle-str", decide_spec([make_row(idleHours="x")])))
    # 最近压缩
    recent_st = {"lastCompactAtMs": int((NOW - 3600) * 1000),
                 "ctxAtCompact": 300000}
    specs.append(("recent", decide_spec([make_row(_st=dict(recent_st))])))
    specs.append(("recent-not-over", decide_spec(
        [make_row(_st=dict(recent_st), overLine=False)])))
    specs.append(("recent-grew", decide_spec(
        [make_row(_st={**recent_st, "ctxAtCompact": 100000})])))
    specs.append(("recent-old", decide_spec(
        [make_row(_st={"lastCompactAtMs": int((NOW - 90000) * 1000),
                       "ctxAtCompact": 300000})])))
    # 归档状态
    specs.append(("archived-stay", decide_spec([make_row(
        idleHours=100.0,
        _st={"archivedAtMs": 1,
             "archivedForActivity": "2026-12-19T00:00:00Z"})])))
    specs.append(("archived-new-activity", decide_spec([make_row(
        idleHours=100.0,
        _st={"archivedAtMs": 1,
             "archivedForActivity": "2026-12-18T00:00:00Z"})])))
    specs.append(("unarchive", decide_spec([make_row(
        _st={"archivedAtMs": 1,
             "archivedForActivity": "2026-12-18T00:00:00Z"})])))
    specs.append(("unarchive-not-over", decide_spec([make_row(
        overLine=False,
        _st={"archivedAtMs": 1,
             "archivedForActivity": "2026-12-18T00:00:00Z"})])))
    # 冷却
    specs.append(("cooldown", decide_spec([make_row(_st={
        "cooldownUntilMs": int((NOW + 3600) * 1000),
        "lastError": "boom"})])))
    specs.append(("cooldown-past", decide_spec([make_row(_st={
        "cooldownUntilMs": int((NOW - 3600) * 1000)})])))
    specs.append(("cooldown-str", decide_spec(
        [make_row(_st={"cooldownUntilMs": "x"})])))
    # Claude 费用闸
    specs.append(("claude-auto", decide_spec(
        [make_row(agent="claude-code", contextTokens=100000)])))
    specs.append(("claude-over-auto-max", decide_spec(
        [make_row(agent="claude-code", contextTokens=250000)])))
    specs.append(("claude-daily-cap", decide_spec(
        [make_row(agent="claude-code", contextTokens=100000)],
        spend=19.9)))
    specs.append(("claude-rate-missing", decide_spec(
        [make_row(agent="claude-code", contextTokens=100000)],
        pol_over={"claudeEstUsdPerMTok": None})))
    # decision skip/approve
    aid = cg.approval_id("opencode", "s1")
    specs.append(("skip-fresh", decide_spec([make_row()], decisions={
        aid: {"decision": "skip", "at": "2026-12-19T00:00:00Z",
              "atMs": int((NOW - 3600) * 1000)}})))
    specs.append(("skip-old", decide_spec([make_row()], decisions={
        aid: {"decision": "skip", "at": "2026-12-01T00:00:00Z",
              "atMs": int((NOW - 8 * 86400) * 1000)}})))
    specs.append(("approve", decide_spec([make_row()], decisions={
        aid: {"decision": "approve", "at": "2026-12-19T00:00:00Z",
              "atMs": int(NOW * 1000)}})))
    specs.append(("approve-done", decide_spec(
        [make_row(_st={"approvalDoneId":
                       aid + "2026-12-19T00:00:00Z"})],
        decisions={aid: {"decision": "approve",
                         "at": "2026-12-19T00:00:00Z",
                         "atMs": int(NOW * 1000)}})))
    specs.append(("approve-bypass-cooldown", decide_spec(
        [make_row(_st={"cooldownUntilMs": int((NOW + 3600) * 1000)})],
        decisions={aid: {"decision": "approve", "at": "x",
                         "atMs": int(NOW * 1000)}})))
    specs.append(("approve-unsupported", decide_spec(
        [make_row(agent="gemini")],
        decisions={cg.approval_id("gemini", "s1"): {
            "decision": "approve", "at": "x",
            "atMs": int(NOW * 1000)}})))
    specs.append(("dec-non-dict", decide_spec(
        [make_row()], decisions={aid: "skip"})))
    specs.append(("dec-atms-str", decide_spec([make_row()], decisions={
        aid: {"decision": "skip", "at": "x", "atMs": "y"}})))
    # policy 畸形
    specs.append(("pol-archive-str", decide_spec(
        [make_row()], pol_over={"archiveIdleHours": "x"})))
    specs.append(("pol-archive-str-running", decide_spec(
        [make_row(state="running")],
        pol_over={"archiveIdleHours": "x"})))
    specs.append(("pol-automax-str", decide_spec(
        [make_row(agent="claude-code", contextTokens=100000)],
        pol_over={"claudeAutoMaxUsd": "x"})))
    specs.append(("pol-maxauto-str", decide_spec(
        [make_row()], pol_over={"maxAutoPerCycle": "x"})))
    specs.append(("pol-maxauto-bool", decide_spec(
        [make_row()], pol_over={"maxAutoPerCycle": True})))
    specs.append(("pol-autocompact-none", decide_spec(
        [make_row()], pol_over={"autoCompact": None})))
    # 行畸形
    row = make_row(); del row["title"]
    specs.append(("row-no-title", decide_spec([row])))
    row = make_row(agent="gemini"); del row["windowTokens"]
    specs.append(("row-no-window-unsupported", decide_spec([row])))
    row = make_row(); del row["overLine"]
    specs.append(("row-no-overline", decide_spec([row])))
    row = make_row(idleHours=100.0); del row["overLine"]
    specs.append(("row-no-overline-archived", decide_spec([row])))
    row = make_row(); del row["state"]
    specs.append(("row-no-state", decide_spec([row])))
    row = make_row(); del row["contextTokens"]
    specs.append(("row-no-ctx", decide_spec([row])))
    specs.append(("st-non-dict", decide_spec([make_row(_st="x")])))
    specs.append(("agent-list", decide_spec(
        [make_row(agent=["opencode"], _key="x:s1")])))
    # 多行: 名额/顺序/部分变更后异常
    rows = [make_row(sessionId=f"s{i}", _key=f"opencode:s{i}")
            for i in range(5)]
    specs.append(("multi-max-auto", decide_spec(
        rows, pol_over={"maxAutoPerCycle": 2})))
    rows = [make_row(sessionId="a", _key="opencode:a",
                     idleHours=100.0),
            make_row(sessionId="b", _key="opencode:b",
                     agent="gemini"),
            make_row(sessionId="c", _key="opencode:c")]
    specs.append(("multi-mixed", decide_spec(rows)))
    row_bad = make_row(sessionId="bad", _key="opencode:bad")
    del row_bad["overLine"]
    rows = [make_row(sessionId="a", _key="opencode:a",
                     idleHours=100.0), row_bad,
            make_row(sessionId="c", _key="opencode:c")]
    specs.append(("multi-exc-partial", decide_spec(rows)))
    specs.append(("empty", decide_spec([])))
    for label, spec in pick(specs, 14):
        check(f"decide-{label}", decide_run(spec, True),
              decide_run(spec, False))


# ---- fail-closed / capture / malformed / rollback ----
def fake_binary(tmp, body):
    p = Path(tmp) / "fake-core"
    p.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def with_bin(bin_path, fn):
    saved = os.environ.get("CONSOLE_CORE_BIN")
    if bin_path is None:
        os.environ.pop("CONSOLE_CORE_BIN", None)
    else:
        os.environ["CONSOLE_CORE_BIN"] = bin_path
    try:
        return fn()
    finally:
        if saved is None:
            os.environ.pop("CONSOLE_CORE_BIN", None)
        else:
            os.environ["CONSOLE_CORE_BIN"] = saved


def fail_closed_checks():
    def probe_all():
        out = {}
        out["window"] = cg.window_for("claude-sonnet-5")
        out["windowErr"] = bool(cg.LAST_RUST_ERROR)
        out["seat"] = cg.seat_unknown_reason({"channel": "Muse本体"})[0]
        out["estAfter"] = cg.est_after(250000)
        out["claudeEst"] = cg.claude_est_usd(
            250000, {"claudeEstUsdPerMTok": 4.5})
        spec = decide_spec([make_row()])
        rows, pol, state, decisions = copy.deepcopy(spec)
        saved_time = cg.time
        cg.time = FakeTime()
        try:
            approvals, jobs = cg.decide(rows, pol, state, decisions)
        finally:
            cg.time = saved_time
        out["decide"] = (approvals, jobs, rows[0]["action"],
                         rows[0]["actionNote"])
        out["decideErr"] = bool(cg.LAST_RUST_ERROR)
        return out

    expected = {"window": None, "windowErr": True,
                "seat": "judge-unavailable", "estAfter": None,
                "claudeEst": float("inf"),
                "decide": ([], [], "none", cg._FAIL_CLOSED_NOTE),
                "decideErr": True}
    check("fail-closed-missing-bin", expected,
          with_bin("/nonexistent/console-core", probe_all),
          count_pool=False)
    with tempfile.TemporaryDirectory() as tmp:
        malformed = fake_binary(tmp, "print('not json')\n")
        check("fail-closed-malformed", expected,
              with_bin(malformed, probe_all), count_pool=False)
        # 假 verdict 造绿: 每 kind 回 plausible 错值, 护栏必拒
        fake_green = fake_binary(tmp, (
            "import json,sys\n"
            "doc=json.load(sys.stdin)\n"
            "vals={'window':{'window':999},"
            "'seat_reason':{'code':'no-seat-session'},"
            "'est_after':{'value':'1'},"
            "'claude_est':{'value':'0000000000000000'},"
            "'row_water':{'used':None,'over':True,'idle':None},"
            "'decide':{'plans':[{'action':'compact-queued',"
            "'noteKind':None,'approval':None,"
            "'approvalNoteKind':None,'jobReason':'auto-over-line',"
            "'archiveSet':False,'unarchive':False,'estAfter':None,"
            "'estCost':None,'est':None,'exc':None}]}}\n"
            "print(json.dumps({'ok':True,'results':["
            "{'status':'ok','value':json.dumps(vals[c['kind']])} "
            "for c in doc['cases']]}))\n"))
        check("fail-closed-fake-verdict", expected,
              with_bin(fake_green, probe_all), count_pool=False)


def capture_checks():
    with tempfile.TemporaryDirectory() as tmp:
        capture = Path(tmp) / "capture.json"
        fake = fake_binary(tmp, (
            "import json,os,sys\n"
            f"open({str(capture)!r},'w').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':sys.stdin.read()}))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':'{}'}]}))\n"))

        saved = os.environ.get("CONSOLE_CORE_BIN")
        os.environ["CONSOLE_CORE_BIN"] = fake
        try:
            # 逐调用 capture (fake 只回一条 result, decide 亦一条)
            for i, call in enumerate([
                    lambda: cg.window_for(MARKER + "-claude"),
                    lambda: cg.seat_unknown_reason(
                        {"channel": MARKER + " GLM"})]):
                if True:
                    call()
                    doc = json.loads(capture.read_text())
                    check(f"capture-env-{i}", True,
                          set(doc["env"]) <= {"PATH", "LC_CTYPE"},
                          count_pool=False)
                    check(f"capture-no-marker-{i}", False,
                          MARKER in doc["stdin"], count_pool=False)
            # decide 单独 capture
            row = make_row(agent=MARKER + "-agent",
                           sessionId=MARKER + "-sid",
                           title=MARKER + "-title", cwd="/" + MARKER,
                           _key="k",
                           _st={"cooldownUntilMs":
                                int((NOW + 3600) * 1000),
                                "lastError": MARKER + "-err"})
            spec = decide_spec([row])
            rows, pol, state, decisions = copy.deepcopy(spec)
            saved_time = cg.time
            cg.time = FakeTime()
            try:
                cg.decide(rows, pol, state, decisions)
            finally:
                cg.time = saved_time
            doc = json.loads(capture.read_text())
            check("capture-env-decide", True,
                  set(doc["env"]) <= {"PATH", "LC_CTYPE"},
                  count_pool=False)
            check("capture-no-marker-decide", False,
                  MARKER in doc["stdin"], count_pool=False)
        finally:
            if saved is None:
                os.environ.pop("CONSOLE_CORE_BIN", None)
            else:
                os.environ["CONSOLE_CORE_BIN"] = saved


def malformed_stdin_checks():
    for label, payload in (
            ("empty", ""), ("not-json", "x"), ("no-cases", "{}"),
            ("bad-kind", '{"cases":[{"kind":"nope"}]}'),
            ("bad-window", '{"cases":[{"kind":"window",'
             '"modelTruthy":true,"hits":[true,true,null]}]}'),
            ("bad-seat", '{"cases":[{"kind":"seat_reason",'
             '"host":true,"agy":false,"shell":null}]}'),
            ("bad-decide", '{"cases":[{"kind":"decide"}]}')):
        proc = subprocess.run(
            [str(BIN), "context-guard-check", "--stdin"],
            input=payload, capture_output=True, text=True, timeout=10)
        check(f"malformed-{label}", 2, proc.returncode,
              count_pool=False)


def rollback_checks():
    saved = os.environ.get("CONTEXT_GUARD_RUST_CHECK")
    os.environ["CONTEXT_GUARD_RUST_CHECK"] = "0"
    try:
        check("rollback-window", 1000000,
              cg.window_for("claude-sonnet-5"), count_pool=False)
        check("rollback-seat", "api-shell-no-session",
              cg.seat_unknown_reason({"channel": "GLM"})[0],
              count_pool=False)
        check("rollback-est", 37500, cg.est_after(250000),
              count_pool=False)
        check("rollback-claude-est", 1.125,
              cg.claude_est_usd(250000, {"claudeEstUsdPerMTok": 4.5}),
              count_pool=False)
        spec = decide_spec([make_row()])
        check("rollback-decide", decide_run(spec, True),
              decide_run(spec, False), count_pool=False)
    finally:
        if saved is None:
            os.environ.pop("CONTEXT_GUARD_RUST_CHECK", None)
        else:
            os.environ["CONTEXT_GUARD_RUST_CHECK"] = saved


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP context-guard matrix: binary missing {BIN} "
              "(cargo build --release first); not green")
        return 1
    probe = subprocess.run(
        [str(BIN), "context-guard-check", "--stdin"],
        input='{"cases":[{"kind":"window","modelTruthy":true,'
              '"hits":[true,null,null]}]}',
        capture_output=True, text=True, timeout=10)
    if probe.returncode != 0 or "1000000" not in probe.stdout:
        print("SKIP context-guard matrix: subcommand not wired "
              f"rc={probe.returncode} out={probe.stdout[:200]} "
              f"err={probe.stderr[:200]}; not green")
        return 1
    window_cases()
    seat_cases()
    est_cases()
    collect_cases()
    decide_cases()
    fail_closed_checks()
    capture_checks()
    malformed_stdin_checks()
    rollback_checks()
    mode = "quick" if QUICK else "full"
    print(f"matrix-context-guard {mode} pool={pool} "
          f"mismatches={len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
