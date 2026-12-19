#!/usr/bin/env python3
"""test_idle_refill_replay.py — 影子日志回放核对器单测。

真行由 idle_refill_shadow.assess/append_log 真产（不手捏好行冒充
生产口径），坏行逐项变异断言点名 code；CLI 真跑 exit 0/1/2 且
日志字节前后不变（只读）。"""
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402
import idle_refill_replay as irr  # noqa: E402
import idle_refill_shadow as irs  # noqa: E402

ok = True
count = [0]


def check(name, cond, extra=""):
    global ok
    count[0] += 1
    print(f"{'PASS' if cond else 'FAIL'} {name}"
          + (f" {extra}" if extra and not cond else ""))
    ok = ok and bool(cond)


now = el.parse_time("2026-12-20T01:00:00+08:00")
plan_idle = {"target_running": 4, "running_count": 1, "gap": 3,
             "recommend": [
                 {"id": "A-1", "负责席": "工部一席", "审查席": "刑部",
                  "下一动作": "先跑 dispatch-prepare"},
                 {"id": "A-2", "负责席": "兵部一席", "审查席": "门下",
                  "下一动作": "先跑 dispatch-prepare"}],
             "alerts": [], "warning": "", "engine": "rust",
             "degraded": False}
plan_full = {**plan_idle, "running_count": 4, "gap": 0, "recommend": []}
plan_gap0_rec = {**plan_idle, "running_count": 4, "gap": 0}
ACC_OK = {"ok": True, "path": "/tmp/acc.json", "conclusion": "pass",
          "reason": "验收回执存在且结论 pass", "sha256": "a" * 64}
ACC_BAD = {"ok": False, "path": "/tmp/acc.json", "conclusion": None,
           "reason": "验收回执不存在", "sha256": None}


def logged_row(*a, **kw):
    """assess 真产 + append_log 落盘行口径（logged/deduped 回填）。"""
    return {**irs.assess(*a, **kw), "logged": True, "deduped": False}


def verify(rows_or_raw):
    if isinstance(rows_or_raw, bytes):
        return irr.verify_bytes(rows_or_raw)
    raw = "".join(json.dumps(r, ensure_ascii=False) + "\n"
                  for r in rows_or_raw).encode("utf-8")
    return irr.verify_bytes(raw)


def codes(report):
    return {v["code"] for v in report["violations"]}


# ---- 真行全过（真/假 idle、gap0有推荐、live放行/被挡、旧行无两参）
r_idle = logged_row(plan_idle, [], "", "shadow", None, now)
r_full = logged_row(plan_full, [], "", "shadow", None, now)
r_gap0 = logged_row(plan_gap0_rec, [], "", "shadow", None, now)
r_live = logged_row(plan_idle, [], "", "live", ACC_OK, now)
r_blocked = logged_row(plan_idle, [], "", "live", ACC_BAD, now)
r_old = {k: v for k, v in r_full.items()
         if k not in ("review_capacity", "daily_spawn_limit")}
# 存量旧行真口径：无两参 + 旧指纹（不含 recommend_count）
r_old["fingerprint"] = irr.recompute_fingerprint(
    r_old, include_recommend_count=False)
# 存量旧行（带两参、旧指纹）与 gap0 有推荐旧行：双口径都认不误报
r_legacy = {**r_full, "fingerprint": irr.recompute_fingerprint(
    r_full, include_recommend_count=False)}
r_legacy_gap0 = {**r_gap0, "fingerprint": irr.recompute_fingerprint(
    r_gap0, include_recommend_count=False)}
check("存量旧指纹行双口径认不误报（带参/无参/gap0有推荐）",
      verify([r_legacy])["ok"] and verify([r_old])["ok"]
      and verify([r_legacy_gap0])["ok"]
      and r_legacy["fingerprint"] != r_full["fingerprint"])
# 补派4返工（刑部唯一条件）：迁移截止按行 at——截止前存量双认、
# at>=截止只认新口径，旧指纹（含 M3b 篡改 recommend_count 靠旧
# 口径蒙混）截止后必点名 fingerprint_recompute
CUTOFF = irr.FINGERPRINT_MIGRATION_CUTOFF
check("迁移截止=补派4落地2026-12-20T02:12+08:00",
      CUTOFF.isoformat() == "2026-12-20T02:12:00+08:00")
check("截止前一刻旧指纹存量行仍过",
      verify([{**r_legacy,
               "at": "2026-12-20T02:11:59+08:00"}])["ok"]
      and verify([{**r_old,
                   "at": "2026-12-20T00:21:50+08:00"}])["ok"])
rep = verify([{**r_legacy, "at": "2026-12-20T02:12:00+08:00"}])
check("at恰等于截止旧指纹点名（>=截止只认新）",
      not rep["ok"] and "fingerprint_recompute" in codes(rep),
      str(rep["violations"]))
rep = verify([{**r_legacy, "at": "2026-12-20T03:00:00+08:00"}])
check("截止后旧指纹行点名", not rep["ok"]
      and "fingerprint_recompute" in codes(rep),
      str(rep["violations"]))
check("截止后新指纹行照过不误伤",
      verify([{**r_full, "at": "2026-12-20T03:00:00+08:00"}])["ok"])
# M3b 原样：gap0 旧指纹行 recommend_count 篡改（2→3，would 恒空）
m3b = {**r_legacy_gap0, "recommend_count": 3}
rep = verify([{**m3b, "at": "2026-12-20T03:00:00+08:00"}])
check("M3b截止后旧指纹篡改recommend_count点名",
      not rep["ok"] and "fingerprint_recompute" in codes(rep),
      str(rep["violations"]))
check("M3b同行截止前属存量双认窗口（盲区仅限存量）",
      verify([{**m3b, "at": "2026-12-20T02:11:59+08:00"}])["ok"])
rep = verify([{**r_legacy, "at": "2026-12-20T01:00:00"}])
check("at无时区旧指纹不享双认fail-closed点名",
      not rep["ok"] and "fingerprint_recompute" in codes(rep),
      str(rep["violations"]))
check("截止按时刻比不按字符串（UTC换算边界）",
      verify([{**r_legacy,
               "at": "2026-12-19T18:11:59+00:00"}])["ok"]
      and not verify([{**r_legacy,
                       "at": "2026-12-19T18:12:00+00:00"}])["ok"])
check("回放报告明标迁移截止",
      verify([r_full])["fingerprint_migration_cutoff"]
      == "2026-12-20T02:12:00+08:00")
# 补派4：assess 指纹含 recommend_count，gap=0 推荐 0 与 n 指纹必异
check("gap0推荐0与n新指纹相异",
      r_full["recommend_count"] == 0 and r_gap0["recommend_count"] == 2
      and r_full["would_dispatch"] == r_gap0["would_dispatch"] == []
      and r_full["fingerprint"] != r_gap0["fingerprint"])
rep = verify([r_idle, r_gap0, r_live, r_blocked, r_old, r_full, r_idle])
check("真行七行全过（含非相邻指纹复发允许）", rep["ok"] and rep["rows"] == 7,
      str(rep["violations"]))
check("计数 idle/would/live", rep["idle_stuck_rows"] == 4
      and rep["would_dispatch_total"] == 8
      and rep["live_allowed_rows"] == 1)
check("gap0有推荐非卡死 would空不误报",
      r_gap0["idle_stuck"] is False and r_gap0["would_dispatch"] == []
      and verify([r_gap0])["ok"])

# append_log 真落盘再回放（生产同路）
with tempfile.TemporaryDirectory() as td:
    log = Path(td) / "shadow.jsonl"
    irs.append_log(log, irs.assess(plan_idle, [], "", "shadow", None, now))
    irs.append_log(log, irs.assess(plan_full, [], "", "shadow", None, now))
    check("append_log真落盘回放通过",
          irr.verify_bytes(log.read_bytes())["ok"])
    # 变异（空闲补派3 刑部条件）：gap=0 推荐 0→n 不被去重吞，
    # 两行真落盘且回放全过；同状态复跑仍去重
    log2 = Path(td) / "gap0.jsonl"
    first = irs.append_log(
        log2, irs.assess(plan_full, [], "", "shadow", None, now))
    second = irs.append_log(
        log2, irs.assess(plan_gap0_rec, [], "", "shadow", None, now))
    third = irs.append_log(
        log2, irs.assess(plan_gap0_rec, [], "", "shadow", None, now))
    check("gap0推荐0→n append落新行不被吞且回放过",
          first is True and second is True and third is False
          and len(log2.read_text(encoding="utf-8").splitlines()) == 2
          and irr.verify_bytes(log2.read_bytes())["ok"])

# ---- 逐项变异点名
def mutated(name, base, fn, expect_code):
    row = copy.deepcopy(base)
    fn(row)
    rep = verify([row])
    check(name, not rep["ok"] and expect_code in codes(rep)
          and all(v["line"] == 1 for v in rep["violations"]),
          str(rep["violations"]))


mutated("schema错点名", r_idle,
        lambda r: r.update(schema="other/v9"), "schema")
mutated("缺字段不默认通过", r_idle,
        lambda r: r.pop("gap"), "missing_fields")
mutated("idle_stuck翻转与gap/recommend不一致", r_idle,
        lambda r: r.update(idle_stuck=False), "idle_stuck")
mutated("gap=0却判卡死", r_full,
        lambda r: r.update(idle_stuck=True), "idle_stuck")
mutated("would条数≠recommend_count", r_idle,
        lambda r: r.update(would_dispatch=r["would_dispatch"][:1]),
        "would_count")
mutated("would id重复", r_idle,
        lambda r: r["would_dispatch"][1].update(id="A-1"),
        "would_id_dup")
mutated("would id空", r_idle,
        lambda r: r["would_dispatch"][0].update(id=" "), "would_id")
mutated("非卡死would非空", r_gap0,
        lambda r: r.update(would_dispatch=r_idle["would_dispatch"]),
        "would_not_stuck")
mutated("shadow_only dispatch非空", r_idle,
        lambda r: r.update(dispatch_list=r_idle["would_dispatch"]),
        "shadow_dispatch")
mutated("shadow带acceptance", r_idle,
        lambda r: r.update(acceptance=ACC_OK), "shadow_acceptance")
mutated("live_allowed无acceptance", r_live,
        lambda r: r.update(acceptance=None), "live_acceptance")
mutated("live_allowed acceptance.ok假", r_live,
        lambda r: r["acceptance"].update(ok=False), "live_acceptance")
mutated("live_allowed sha坏", r_live,
        lambda r: r["acceptance"].update(sha256="xyz"), "live_acceptance")
mutated("live_allowed结论非pass", r_live,
        lambda r: r["acceptance"].update(conclusion="conditional_pass"),
        "live_acceptance")
mutated("live被挡无live_blocked", r_blocked,
        lambda r: r.update(live_blocked=""), "live_blocked_missing")
mutated("live放行dispatch id错序", r_live,
        lambda r: r.update(dispatch_list=list(
            reversed(r["dispatch_list"]))), "dispatch_ids")
mutated("live放行dispatch缺入口", r_live,
        lambda r: r["dispatch_list"][0].update(派发入口="直接派"),
        "dispatch_entry")
mutated("shadow_only与live_allowed同值", r_idle,
        lambda r: r.update(shadow_only=False), "shadow_only")
mutated("bool冒充int gap=true", r_idle,
        lambda r: r.update(gap=True), "field_type")
mutated("落盘行logged=false", r_idle,
        lambda r: r.update(logged=False), "logged")
mutated("指纹篡改复算不一致", r_idle,
        lambda r: r.update(fingerprint="0" * 16),
        "fingerprint_recompute")
mutated("gap0 recommend_count篡改0→2双口径皆不符点名", r_full,
        lambda r: r.update(recommend_count=2), "fingerprint_recompute")
mutated("gap0 recommend_count篡改2→3双口径皆不符点名", r_gap0,
        lambda r: r.update(recommend_count=3), "fingerprint_recompute")
mutated("两预检参只缺一", r_idle,
        lambda r: r.pop("daily_spawn_limit"), "params_pair")
mutated("at非ISO", r_idle, lambda r: r.update(at="昨天"), "at")

# 相邻指纹重复 / 坏行不崩后续照核
rep = verify([r_idle, r_idle])
check("相邻指纹重复点名第2行", not rep["ok"]
      and any(v["code"] == "adjacent_fingerprint_dup" and v["line"] == 2
              for v in rep["violations"]))
good = json.dumps(r_full, ensure_ascii=False).encode()
raw = b"{not json\n" + good + b"\n[1,2]\n\xff\xfe\n\n" + \
    json.dumps(r_idle, ensure_ascii=False).encode() + b"\n"
rep = verify(raw)
check("坏JSON/非对象/坏UTF8/空行逐行点名不崩且好行照核",
      rep["rows"] == 2 and rep["bad_lines"] == 4
      and {v["line"] for v in rep["violations"]} == {1, 3, 4, 5}
      and {"bad_json", "not_object", "bad_utf8", "blank_line"}
      <= codes(rep), str(rep["violations"]))
check("空日志不假绿", not verify(b"")["ok"]
      and "empty_log" in codes(verify(b"")))
rep = verify([{**r_full, "at": "2026-12-20T02:00:00+08:00",
               "fingerprint": irr.recompute_fingerprint(r_full)},
              r_idle])
check("at倒退只警告不判坏", rep["ok"] and rep["warnings"]
      and rep["warnings"][0]["code"] == "at_out_of_order",
      str(rep))

# ---- CLI exit 0/1/2 + 只读
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    log = td / "shadow.jsonl"
    log.write_bytes("".join(
        json.dumps(r, ensure_ascii=False) + "\n"
        for r in (r_idle, r_full)).encode())
    before = hashlib.sha256(log.read_bytes()).hexdigest()
    p = subprocess.run([sys.executable, str(HERE / "idle_refill_replay.py"),
                        "--log", str(log), "--json"],
                       capture_output=True, text=True)
    check("CLI好日志exit0且json ok", p.returncode == 0
          and json.loads(p.stdout)["ok"] is True, p.stdout + p.stderr)
    check("CLI只读日志字节不变",
          hashlib.sha256(log.read_bytes()).hexdigest() == before)
    log.write_bytes(b"{bad\n")
    p = subprocess.run([sys.executable, str(HERE / "idle_refill_replay.py"),
                        "--log", str(log)], capture_output=True, text=True)
    check("CLI坏行exit1点名第1行", p.returncode == 1
          and "第1行" in p.stdout, p.stdout + p.stderr)
    p = subprocess.run([sys.executable, str(HERE / "idle_refill_replay.py"),
                        "--log", str(td / "nope.jsonl")],
                       capture_output=True, text=True)
    check("CLI日志不存在exit2", p.returncode == 2, p.stdout + p.stderr)
    p = subprocess.run([sys.executable, str(HERE / "idle_refill_replay.py"),
                        "--bogus"], capture_output=True, text=True)
    check("CLI用法错exit2", p.returncode == 2, p.stdout + p.stderr)

print(f"test_idle_refill_replay {'PASS' if ok else 'FAIL'} {count[0]} 例")
raise SystemExit(0 if ok else 1)
