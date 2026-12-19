#!/usr/bin/env python3
"""idle_refill_shadow.py — 空闲补派影子模式（工部 2026-12-19，只读+留痕）。

规格：空闲（有账在跑 < target，即 gap>0）且队列有真可派活
（refill_plan recommend 非空）判 idle_stuck 卡死——有活可派、有
空位、却没人派，这正是 2026-12-19 15:26 交批后断档的形态。

唯一判定源不双判：gap / running_count / recommend 全部只读
execution_loop.refill_plan 的输出（与接班探针 queue、refill-plan
同一 Rust refill-check 单判定，含家族/额度预检、依赖、写锁、
审查容量、claim、暂停、待批准、kill switch、单日上限护栏）。
本模块不自己数在跑、不自己筛可派、不另设阈值；refill 判不可派
的活 recommend 里没有，本模块绝不捞回来凑 would_dispatch。

两种模式：
  shadow（默认，影子未正式开）：只记录本会派什么
    （would_dispatch 逐条 id/负责席/审查席/下一动作），
    不真启动、不 claim、不迁状态、不写账本。
  live：须验收回执文件存在、feature/subject 必备字符串锚定
    点名空闲补派且结论 pass 才许输出正式派发清单
    （dispatch_list）；验收缺失/subject 缺失或非字符串或不锚定/
    结论非 pass 一律只输出影子记录并明标 live_blocked 原因。
    live_allowed=(mode=live 且验收 ok)，shadow_only=not
    live_allowed；无验收任何情况下 note 不得称已放行，验收已过
    但无空闲卡死明标无清单。即使 live 放行也仍不真 spawn，
    清单逐条明标须走 claim→dispatch-prepare 注入+闸门双过，
    派活方照清单逐条执行原入口，本程序永不代替。

监督侧只读并入：supervisor_liveness.assess_batch_members 判出的
疑似卡死成员（suspected_stuck，进行中批次口径）并入记录
suspected_stuck_members，供判读「空闲」是否源于在跑路假活；
只读不处置、不改监督判定。登记表读不到时该栏明标 unknown，
不冒充无人卡死。

影子日志默认 backend/data/idle-refill-shadow.jsonl（运行态不入
仓）：append 留痕（flock 单写者），与上一条同指纹（target/gap/
running/recommend_count/recommend 逐条/模式/live_allowed/
live_blocked/验收 sha256/疑似卡死成员 id 集全等；recommend_count
必入指纹——gap=0 时 would_dispatch 恒空，只含逐条会让推荐
0→n 同指纹被去重吞行）不重复落盘防刷屏，输出
deduped=true；状态或验收变化（指纹变）照常落新条，断档复发
不被历史同指纹吞掉。落盘行是 logged=true/deduped=false 的
真实副本（行在盘上即已落盘）；stdout 记录的 logged/deduped
由 append_log 返回值回填，去重时 stdout logged=false 且日志
无新行。--no-log 纯只读不落盘。

用法：
  python3 scripts/idle_refill_shadow.py --selftest
  python3 scripts/idle_refill_shadow.py [--target 4]
      [--mode shadow|live] [--acceptance 回执路径] [--json]
      [--ledger 路径] [--workers 路径] [--quota-live 路径]
      [--seat-bindings 路径] [--log 路径] [--no-log] [--now ISO]
      [--review-capacity N] [--daily-spawn-limit N]
      （两预检参数与探针 queue/refill-plan 同参，默认 3/50）
退出码：0 无空闲卡死；1 有 idle_stuck（含 live 被验收挡下，
仍是卡死事实）；2 用法/读文件错误。
"""
import argparse
import fcntl
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402
import supervisor_liveness as sl  # noqa: E402

DEFAULT_LOG = REPO / "backend" / "data" / "idle-refill-shadow.jsonl"
DEFAULT_ACCEPTANCE = REPO / "receipts" / "idle-refill-acceptance.json"
# subject 锚定（刑部条件2）：必备字符串、从头匹配，子串命中
# （如 no-idle-refill）/list/缺失一律挡，不拿别项 pass 回执冒充
ACCEPTANCE_SUBJECT_RE = re.compile(
    r"^(idle[-_]refill(?=$|[\s:：\-—])|空闲补派)")
CONCLUSION_FIELDS = ("result", "verdict", "conclusion", "结论")


def _cap(text, limit=500):
    text = str(text or "")
    return text if len(text) <= limit else \
        text[:limit] + "…（影子记录截断，全文见 refill-plan）"


def check_acceptance(path):
    """验收回执核验（只读）：文件存在、JSON 对象、结论恰为 pass
    （conditional_pass/有条件通过等一律不放行）；feature/subject
    必备且在场者须全为字符串并锚定匹配空闲补派（缺失/非字符串/
    no-idle-refill 子串/别项一律挡并点名），防拿别项或通用 pass
    回执冒充。返回 {ok, path, conclusion, reason, sha256}，
    不抛异常。"""
    p = Path(path).expanduser()
    out = {"ok": False, "path": str(p), "conclusion": None, "reason": "",
           "sha256": None}
    if not p.exists():
        out["reason"] = f"验收回执不存在：{p}（影子验收未过，不许正式开）"
        return out
    try:
        raw = p.read_bytes()
        out["sha256"] = hashlib.sha256(raw).hexdigest()
        doc = json.loads(raw.decode("utf-8"))
    except Exception as e:
        out["reason"] = f"验收回执读不了/非 JSON（{type(e).__name__}）：{p}"
        return out
    if not isinstance(doc, dict):
        out["reason"] = f"验收回执非 JSON 对象：{p}"
        return out
    subjects = {f: doc[f] for f in ("feature", "subject")
                if doc.get(f) is not None}
    if not subjects:
        out["reason"] = ("验收回执缺 feature/subject，未点名空闲补派，"
                         "通用 pass 回执不放行")
        return out
    for field, value in subjects.items():
        if not isinstance(value, str):
            out["reason"] = (f"验收回执 {field}={value!r} 非字符串，"
                             "subject 须为字符串锚定点名空闲补派，不放行")
            return out
        if not ACCEPTANCE_SUBJECT_RE.match(value.strip()):
            out["reason"] = (f"验收回执 {field}={value!r} 未锚定点名"
                             "空闲补派，疑别项回执，不放行")
            return out
    # 在场结论字段须全为 pass：result=pass 而 verdict=fail 冲突
    # fail-closed，不取首字段放行（外审采纳）
    present = {f: str(doc[f]).strip() for f in CONCLUSION_FIELDS
               if doc.get(f) is not None}
    conclusion = next(iter(present.values()), None)
    out["conclusion"] = conclusion
    if not present:
        out["reason"] = "验收回执缺结论字段（result/verdict/conclusion/结论）"
    elif any(v.lower() != "pass" for v in present.values()):
        bad = "、".join(f"{f}={v!r}" for f, v in present.items()
                        if v.lower() != "pass")
        out["reason"] = f"验收结论非 pass/字段冲突（{bad}），不放行正式派发清单"
    elif conclusion.lower() != "pass":
        out["reason"] = f"验收结论={conclusion!r} 非 pass，不放行正式派发清单"
    else:
        out["ok"] = True
        out["reason"] = "验收回执存在且结论 pass，许输出正式派发清单（仍不真 spawn）"
    return out


def suspected_stuck_members(ledger_path, workers_path, now):
    """监督侧疑似卡死成员（只读）：supervisor_liveness 唯一判定，
    本模块不重判。返回 (members, note)；读不到明标 unknown。"""
    try:
        doc = el.read_ledger(ledger_path)
    except Exception as e:
        return [], f"账本读不了，监督疑似卡死未知：{e}"
    workers, werr = el.load_workers(workers_path)
    if werr:
        return [], f"登记表读不了，监督疑似卡死未知（不冒充无人卡死）：{werr}"
    by_id = {w.get("id"): w for w in workers if isinstance(w, dict)}
    rows = sl.assess_batch_members(doc, by_id, now)
    members = [{
        "member_id": r.get("member_id"), "batch_id": r.get("batch_id"),
        "quiet_sec": r.get("quiet_sec"),
        "threshold_sec": r.get("threshold_sec"),
        "last_action": r.get("last_action"),
    } for r in rows if r.get("verdict") == "suspected_stuck"]
    return members, ""


def assess(plan, stuck_members, stuck_note, mode, acceptance, now,
           review_capacity=3, daily_spawn_limit=50):
    """纯判定组装：只读 refill_plan 输出判 idle_stuck，不双判。
    plan 须为 refill_plan 返回 dict。"""
    gap = int(plan.get("gap") or 0)
    recommend = plan.get("recommend") or []
    idle_stuck = gap > 0 and bool(recommend)
    would_dispatch = [{
        "id": r.get("id"), "负责席": r.get("负责席"),
        "审查席": r.get("审查席") or "", "下一动作": r.get("下一动作"),
    } for r in recommend] if idle_stuck else []
    # live 放行语义拆开（刑部条件1）：live_allowed 只看 mode+验收，
    # 与有无空闲卡死无关；无验收时 shadow_only 恒 true、note 不得
    # 称已放行（旧版 live 非卡死误报已放行清单）
    live_allowed = mode == "live" and bool(acceptance and acceptance.get("ok"))
    live_blocked = ""
    dispatch_list = []
    if mode == "live" and not live_allowed:
        live_blocked = (acceptance or {}).get("reason") or \
            "验收回执未核，不放行正式派发清单"
    if live_allowed and idle_stuck:
        dispatch_list = [{
            **w,
            "派发入口": "逐条走 claim→dispatch-prepare（注入+闸门双过）"
                        "→登记→迁在跑，本程序不真 spawn",
        } for w in would_dispatch]
    if mode == "shadow":
        note = ("影子模式：只记录本会派什么，不真启动不 claim "
                "不迁状态不写账本；验收 pass 后 live 亦只出清单，"
                "逐条走 claim→dispatch-prepare")
    elif not live_allowed:
        note = ("live 验收未过被挡：只出影子记录，不输出正式派发"
                "清单；验收回执 pass 后才许 live 出清单")
    elif not idle_stuck:
        note = ("live 验收已过但无空闲卡死，无清单：gap/recommend "
                "未判 idle_stuck，不派发")
    else:
        note = ("live 已放行清单：仍不真 spawn，逐条走 "
                "claim→dispatch-prepare 注入+闸门双过才许派")
    fingerprint_src = {
        "target": plan.get("target_running"), "gap": gap,
        # 同参留痕（刑部条件1）：预检参数变化落新行，日志可核同参
        "review_capacity": review_capacity,
        "daily_spawn_limit": daily_spawn_limit,
        "running": plan.get("running_count"),
        # 刑部条件（空闲补派3）：recommend_count 必入指纹，gap=0
        # 时 would 恒空，推荐 0→n 不得同指纹被去重吞行
        "recommend_count": len(recommend),
        "recommend": would_dispatch, "mode": mode,
        "idle_stuck": idle_stuck,
        "live_allowed": live_allowed,
        # 刑部条件3：验收原因/sha 变化须落新行，不被同卡死状态去重吞
        "live_blocked": live_blocked,
        "acceptance_sha256": (acceptance or {}).get("sha256"),
        "stuck": sorted(str(m.get("member_id")) for m in stuck_members),
    }
    fingerprint = hashlib.sha256(json.dumps(
        fingerprint_src, ensure_ascii=False, sort_keys=True,
    ).encode("utf-8")).hexdigest()[:16]
    return {
        "schema": "idle-refill-shadow/v1",
        "at": el.fmt_time(now),
        "mode": mode,
        "live_allowed": live_allowed,
        "shadow_only": not live_allowed,
        "idle_stuck": idle_stuck,
        "target_running": plan.get("target_running"),
        "review_capacity": review_capacity,
        "daily_spawn_limit": daily_spawn_limit,
        "running_count": plan.get("running_count"),
        "gap": gap,
        "recommend_count": len(recommend),
        "would_dispatch": would_dispatch,
        "dispatch_list": dispatch_list,
        "live_blocked": live_blocked,
        "acceptance": acceptance,
        "suspected_stuck_members": stuck_members,
        "suspected_stuck_note": stuck_note,
        # alerts/warning 可能含整串未完成 id（生产实测数 KB），影子
        # 日志截断留痕防膨胀，全文以 refill-plan 输出为准
        "refill_alerts": [_cap(a) for a in plan.get("alerts") or []],
        "refill_warning": _cap(plan.get("warning") or ""),
        "refill_engine": plan.get("engine"),
        "refill_degraded": plan.get("degraded"),
        "fingerprint": fingerprint,
        "deduped": False,
        "logged": False,
        "note": note,
    }


def append_log(log_path, record):
    """append 留痕（flock 单写者）；与上一条同指纹去重不刷屏。
    返回 True 已落盘 / False 去重跳过。落盘行写 logged=true/
    deduped=false 真实副本（行在盘上即已落盘，不自述未落盘）；
    调用方 stdout 记录另按返回值回填。日志损坏行不吞新记录：
    尾行不可解析视为无上一条，照常 append（旧行保留不删）。"""
    p = Path(log_path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a+", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        f.seek(0)
        lines = [ln for ln in f.read().splitlines() if ln.strip()]
        if lines:
            try:
                last = json.loads(lines[-1])
            except ValueError:
                last = None
            if isinstance(last, dict) and \
                    last.get("fingerprint") == record["fingerprint"]:
                return False
        f.seek(0, 2)
        f.write(json.dumps({**record, "logged": True,
                            "deduped": False},
                           ensure_ascii=False) + "\n")
        f.flush()
        return True


def run(args, now):
    # review_capacity/daily_spawn_limit 与探针 queue 预检同参
    # （刑部条件1）；旧调用方 namespace 缺字段时取 refill 默认 3/50
    review_capacity = getattr(args, "review_capacity", 3)
    daily_spawn_limit = getattr(args, "daily_spawn_limit", 50)
    plan = el.refill_plan(
        args.ledger, args.workers, args.target, now,
        review_capacity=review_capacity,
        daily_spawn_limit=daily_spawn_limit,
        quota_live=args.quota_live, seat_bindings=args.seat_bindings)
    stuck, stuck_note = suspected_stuck_members(
        args.ledger, args.workers, now)
    acceptance = check_acceptance(args.acceptance) \
        if args.mode == "live" else None
    record = assess(plan, stuck, stuck_note, args.mode, acceptance, now,
                    review_capacity=review_capacity,
                    daily_spawn_limit=daily_spawn_limit)
    if not args.no_log:
        record["logged"] = append_log(args.log, record)
        record["deduped"] = not record["logged"]
    return record


def print_record(record):
    state = "idle_stuck 空闲卡死" if record["idle_stuck"] else "无空闲卡死"
    print(f"空闲补派[{record['mode']}] {record['at']}：{state}；"
          f"约定在跑 {record['target_running']} 路、有账在跑 "
          f"{record['running_count']} 路、gap {record['gap']}、"
          f"refill 推荐 {record['recommend_count']} 路")
    for w in record["would_dispatch"]:
        print(f"  → 本会派 {w['id']} 负责 {w['负责席']} "
              f"审查 {w['审查席']}（{w['下一动作']}）")
    if record["dispatch_list"]:
        print("  正式派发清单已放行（仍不真 spawn，逐条走 "
              "claim→dispatch-prepare）")
    if record["live_blocked"]:
        print(f"  ✗ live 被挡：{record['live_blocked']}")
    for m in record["suspected_stuck_members"]:
        print(f"  · 监督疑似卡死成员 {m['member_id']}（批次 "
              f"{m['batch_id']}，静默 {m['quiet_sec']}s > 阈值 "
              f"{m['threshold_sec']}s）")
    if record["suspected_stuck_note"]:
        print(f"  · {record['suspected_stuck_note']}")
    for a in record["refill_alerts"]:
        print(f"  ✗ refill 告警：{a}")
    if record["refill_warning"]:
        print(f"  ⚠ refill 警告：{record['refill_warning']}")
    if record["deduped"]:
        print("  · 与上一条同指纹，影子日志去重未重复落盘")
    print(record["note"])


# ---------------------------------------------------------------- 自测
def _selftest():
    import tempfile
    ok = True
    count = [0]

    def check(name, cond, extra=""):
        nonlocal ok
        count[0] += 1
        print(f"{'PASS' if cond else 'FAIL'} {name}"
              + (f" {extra}" if extra and not cond else ""))
        ok = ok and bool(cond)

    now = el.parse_time("2026-12-19T23:00:00+08:00")
    plan_idle = {"target_running": 4, "running_count": 1, "gap": 3,
                 "recommend": [{"id": "A-1", "负责席": "工部一席",
                                "审查席": "刑部", "下一动作": "先跑 dispatch-prepare"}],
                 "alerts": [], "warning": "", "engine": "rust",
                 "degraded": False}
    plan_full = {**plan_idle, "running_count": 4, "gap": 0,
                 "recommend": []}
    plan_starved = {**plan_idle, "running_count": 0, "gap": 4,
                    "recommend": []}

    r = assess(plan_idle, [], "", "shadow", None, now)
    check("gap>0且recommend非空判idle_stuck", r["idle_stuck"] is True)
    check("影子would_dispatch逐条id/负责/审查/下一动作",
          r["would_dispatch"] == [{"id": "A-1", "负责席": "工部一席",
                                   "审查席": "刑部",
                                   "下一动作": "先跑 dispatch-prepare"}])
    check("影子不出正式清单", r["dispatch_list"] == []
          and r["shadow_only"] is True)
    r = assess(plan_full, [], "", "shadow", None, now)
    check("gap=0无空闲卡死", r["idle_stuck"] is False
          and r["would_dispatch"] == [])
    r = assess(plan_starved, [], "", "shadow", None, now)
    check("gap>0但无可派活不判idle_stuck（断档归reserve报警）",
          r["idle_stuck"] is False)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        acc = td / "acc.json"
        a = check_acceptance(acc)
        check("验收回执缺失不放行", a["ok"] is False and "不存在" in a["reason"])
        r = assess(plan_idle, [], "", "live", a, now)
        check("live无验收只出影子记录明标live_blocked",
              r["idle_stuck"] is True and r["dispatch_list"] == []
              and r["live_blocked"] and r["would_dispatch"])
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "conditional_pass"}),
                       encoding="utf-8")
        check("conditional_pass不放行", check_acceptance(acc)["ok"] is False)
        acc.write_text(json.dumps({"feature": "别的功能", "result": "pass"}),
                       encoding="utf-8")
        check("别项pass回执不放行", check_acceptance(acc)["ok"] is False)
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "pass", "verdict": "fail"}),
                       encoding="utf-8")
        check("结论字段冲突fail-closed不取首字段",
              check_acceptance(acc)["ok"] is False)
        acc.write_text(json.dumps({"result": "pass"}), encoding="utf-8")
        a = check_acceptance(acc)
        check("无subject通用pass回执挡并点名",
              a["ok"] is False and "feature/subject" in a["reason"])
        acc.write_text(json.dumps({"feature": ["idle-refill"],
                                   "result": "pass"}), encoding="utf-8")
        a = check_acceptance(acc)
        check("list型feature挡并点名非字符串",
              a["ok"] is False and "非字符串" in a["reason"])
        acc.write_text(json.dumps({"feature": "no-idle-refill",
                                   "result": "pass"}), encoding="utf-8")
        a = check_acceptance(acc)
        check("no-idle-refill子串不锚定挡",
              a["ok"] is False and "未锚定" in a["reason"])
        acc.write_text(json.dumps({"subject": "空闲补派验收",
                                   "result": "pass"}), encoding="utf-8")
        check("subject锚定空闲补派放行", check_acceptance(acc)["ok"] is True)
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "pass"}), encoding="utf-8")
        a = check_acceptance(acc)
        check("验收回执sha256留痕", bool(a["sha256"])
              and len(a["sha256"]) == 64)
        r = assess(plan_idle, [], "", "live", a, now)
        check("live验收pass出正式清单且逐条明标claim→dispatch-prepare",
              a["ok"] is True and len(r["dispatch_list"]) == 1
              and "claim→dispatch-prepare" in r["dispatch_list"][0]["派发入口"]
              and r["shadow_only"] is False and r["live_allowed"] is True
              and "已放行清单" in r["note"])
        a_missing = check_acceptance(td / "nope.json")
        r = assess(plan_full, [], "", "live", a_missing, now)
        check("live非卡死无验收shadow_only且note不称已放行",
              r["idle_stuck"] is False and r["dispatch_list"] == []
              and r["live_allowed"] is False and r["shadow_only"] is True
              and "已放行" not in r["note"] and r["live_blocked"])
        r = assess(plan_full, [], "", "live", a, now)
        check("live非卡死验收pass无清单note明标无卡死",
              r["dispatch_list"] == [] and r["live_allowed"] is True
              and r["shadow_only"] is False
              and "无空闲卡死" in r["note"] and "无清单" in r["note"])

        log = td / "sub" / "shadow.jsonl"
        rec = assess(plan_idle, [], "", "shadow", None, now)
        check("影子日志append落盘", append_log(log, rec) is True)
        check("同指纹去重不刷屏", append_log(log, rec) is False
              and len(log.read_text(encoding="utf-8").splitlines()) == 1)
        rec2 = assess(plan_full, [], "", "shadow", None, now)
        check("状态变化新指纹照常落盘", append_log(log, rec2) is True)
        check("断档复发不被历史同指纹吞", append_log(log, rec) is True
              and len(log.read_text(encoding="utf-8").splitlines()) == 3)
        rows = [json.loads(ln) for ln in
                log.read_text(encoding="utf-8").splitlines()]
        check("日志行logged=true真实副本不自述未落盘",
              all(row["logged"] is True and row["deduped"] is False
                  for row in rows))
        log2 = td / "acc-change.jsonl"
        rec_miss = assess(plan_idle, [], "", "live", a_missing, now)
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "conditional_pass"}),
                       encoding="utf-8")
        rec_cond = assess(plan_idle, [], "", "live",
                          check_acceptance(acc), now)
        check("同卡死状态验收原因变化指纹变落新行",
              rec_miss["fingerprint"] != rec_cond["fingerprint"]
              and append_log(log2, rec_miss) is True
              and append_log(log2, rec_cond) is True
              and len(log2.read_text(encoding="utf-8").splitlines()) == 2)
        check("同状态同验收仍去重", append_log(log2, rec_cond) is False
              and len(log2.read_text(encoding="utf-8").splitlines()) == 2)
        # 变异（空闲补派3 刑部条件）：gap=0 推荐 0→n，would 皆空
        # 亦须指纹变、落新行不被去重吞；同状态复跑仍去重
        plan_gap0_rec = {**plan_idle, "running_count": 4, "gap": 0}
        rec_gap0_none = assess(plan_full, [], "", "shadow", None, now)
        rec_gap0_rec = assess(plan_gap0_rec, [], "", "shadow", None, now)
        check("gap=0推荐0→n指纹变（recommend_count入指纹）",
              rec_gap0_none["recommend_count"] == 0
              and rec_gap0_rec["recommend_count"] == 1
              and rec_gap0_none["would_dispatch"]
              == rec_gap0_rec["would_dispatch"] == []
              and rec_gap0_none["fingerprint"]
              != rec_gap0_rec["fingerprint"])
        log3 = td / "gap0-rec.jsonl"
        check("gap=0推荐0→n落新行不被去重吞",
              append_log(log3, rec_gap0_none) is True
              and append_log(log3, rec_gap0_rec) is True
              and len(log3.read_text(encoding="utf-8").splitlines()) == 2)
        check("gap=0推荐n同状态复跑仍去重",
              append_log(log3, rec_gap0_rec) is False
              and len(log3.read_text(encoding="utf-8").splitlines()) == 2)
    print(f"selftest {'PASS' if ok else 'FAIL'} {count[0]} 例")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="空闲补派影子模式（只读+留痕）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--target", type=int, default=4,
                    help="约定有账在跑路数（默认 4）")
    ap.add_argument("--mode", choices=("shadow", "live"), default="shadow")
    ap.add_argument("--acceptance", default=str(DEFAULT_ACCEPTANCE),
                    help="live 验收回执路径（结论 pass 才放行清单）")
    ap.add_argument("--ledger", default=str(el.DEFAULT_LEDGER))
    ap.add_argument("--workers", default=str(el.DEFAULT_WORKERS))
    ap.add_argument("--quota-live", default=str(el.DEFAULT_QUOTA_LIVE))
    ap.add_argument("--seat-bindings", default=str(el.DEFAULT_SEAT_BINDINGS))
    ap.add_argument("--review-capacity", type=int, default=3,
                    help="refill 预检审查容量（与探针 queue 同参，默认 3）")
    ap.add_argument("--daily-spawn-limit", type=int, default=50,
                    help="refill 预检单日上限（与探针 queue 同参，默认 50）")
    ap.add_argument("--log", default=str(DEFAULT_LOG))
    ap.add_argument("--no-log", action="store_true", help="纯只读不落影子日志")
    ap.add_argument("--now", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if args.target < 1:
        print(f"--target 须 ≥1：{args.target}", file=sys.stderr)
        return 2
    now = el.parse_time(args.now) if args.now else datetime.now(el._tz())
    if now is None:
        print(f"--now 不是 ISO 时刻：{args.now!r}", file=sys.stderr)
        return 2
    try:
        record = run(args, now)
    except Exception as e:
        print(f"空闲补派影子判定读错：{type(e).__name__}: {e}",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(record, ensure_ascii=False, indent=1))
    else:
        print_record(record)
    return 1 if record["idle_stuck"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
