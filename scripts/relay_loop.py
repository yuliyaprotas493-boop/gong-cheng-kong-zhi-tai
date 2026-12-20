#!/usr/bin/env python3
"""relay_loop.py — 接力只读巡检（2026-12-19 焊账本：降格只读，永不发包）

账本唯一真相，execution_loop 是唯一派发入口。本程序只读巡检：
  - 读账本 + execution_loop.reconcile 对账 + 暂停/未知/领取/预检判定；
  - 写 relay-status.json 投影 + relay-alarms.jsonl 报警留痕（巡检输出）；
  - 永不写账本/state、不发唤醒包，
    重复 tick 不会重复派发；旧唤醒包只作投影不一致报警，裁定关闭时由
    execution_loop adjudicate 机制退役。
  - 暂停项目永不列入待派发（is_paused 唯一实现在 execution_loop，
    含空格/繁体/键名变体）；未知状态只报警待裁定，不重派；
    已被独占领取（租约未过期）的待派不报待派发；待批准不报。
  - 账本不存在=未启用明标 exit 0；账本/state 损坏报警 exit 1 不静默。

exit code 口径（15 分钟定时 cron 第 5 步兼容）：
  0 = 无报警（无待派发、无对账异常；账本未启用明标亦 0）；
  1 = 有报警需尚书/Muse 处置（待派发未领取、对账异常、未知待裁定、
      账本/state 损坏、kill switch、预检阻塞、投影不一致等）；
  2 = 用法错误。旧口径「有唤醒包待领取 exit 1」已废止：tick 不再发包，
  exit 1 只表示报警/待处置，处置入口是 execution_loop claim/裁定。

用法：
  python3 scripts/relay_loop.py tick [--target 4] [--json]   # 只读巡检
  python3 scripts/relay_loop.py ack --packet <旧包id> --by 尚书  # 退役旧包投影
  python3 scripts/relay_loop.py --selftest
全局参数：--ledger/--workers/--watchdog-status/--state-dir/--quota-live/--now(演练明标)
"""
import argparse, fcntl, hashlib, json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from execution_loop import (  # noqa: E402 唯一实现复用，不建第二套
    DEFAULT_SEAT_BINDINGS, _ledger_fingerprint, claim_active,
    family_quota_precheck, is_paused, reconcile as ledger_reconcile)
from seat_bindings import bindings_fingerprint  # noqa: E402 自测夹具焊指纹
TZ = timezone(timedelta(hours=8))
PENDING_STATES = ("待派", "封驳返工", "阻塞")
WAKEUP_BAD = {"disabled": "目标唤醒未启用",
              "configuration_unavailable": "目标唤醒配置不可用",
              "launch_error": "目标唤醒启动异常"}
WAKEUP_RUNNING = {"worker_running", "worker_spawned",
                  "worker_spawned_after_error"}
WAKEUP_KNOWN = set(WAKEUP_BAD) | WAKEUP_RUNNING

def now_of(args):
    if getattr(args, "now", None):
        dt = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=TZ)), True
    return datetime.now(TZ), False

def fmt(dt):
    return dt.astimezone(TZ).isoformat(timespec="seconds")

def parse_ts(s):
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ)
    except (ValueError, TypeError):
        return None


def atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def fingerprint(*parts):
    return hashlib.sha256(
        "\x1f".join(str(p) for p in parts).encode()).hexdigest()[:16]


def load_ledger(path):
    """账本三态：(enabled, items, corrupt_detail)。"""
    p = Path(path)
    if not p.exists():
        return False, [], None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        return False, [], f"账本存在但不可读：{e}"
    except ValueError as e:
        return False, [], f"账本存在但 JSON 不可解析：{e}"
    if not isinstance(doc, dict) or not isinstance(doc.get("commitments"), list):
        return False, [], "账本结构不对：须为含 commitments 列表的对象"
    bad = [i for i, c in enumerate(doc["commitments"])
           if not isinstance(c, dict)]
    if bad:
        return False, [], f"账本结构不对：commitments 第 {bad} 项不是对象"
    # 唯一真相指纹校验与 execution_loop 同口径：非空账本缺指纹/指纹不符
    # 按损坏报警，不把手改条目列待派发（焊账本刑部审条件2）。
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    try:
        version = int(meta.get("version", 0))
    except (TypeError, ValueError):
        return False, [], "账本 meta.version 不是整数"
    fp = meta.get("fingerprint")
    nonempty = bool(doc["commitments"]) or version > 0 \
        or bool(meta.get("daily_spawn"))
    if nonempty and not (isinstance(fp, str) and fp.strip()):
        return False, [], ("非空账本缺 meta.fingerprint（疑删指纹绕手改检出）："
                           "只读巡检报警不列待派发，真旧账本走 execution_loop "
                           "adopt-legacy 显式采纳留痕")
    if fp and fp != _ledger_fingerprint(doc):
        return False, [], "账本指纹不符（被绕机制改动）：只读巡检报警不列待派发"
    return True, doc["commitments"], None


def load_state(path):
    """relay-state 三态：不存在新骨架；损坏 (None, 说明)，不覆盖原文件。"""
    p = Path(path)
    if not p.exists():
        return {"packets": {}, "alarms": {}, "recovery": {}, "daily": {}}, None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        return None, f"relay-state 存在但不可读：{e}"
    except ValueError as e:
        return None, f"relay-state 存在但 JSON 不可解析：{e}"
    if not isinstance(doc, dict):
        return None, "relay-state 结构不对：须为对象"
    for k in ("packets", "alarms", "recovery", "daily"):
        if k in doc and not isinstance(doc[k], dict):
            return None, f"relay-state 结构不对：{k} 须为对象"
        doc.setdefault(k, {})
    return doc, None


def tick(args):
    now, rehearsal = now_of(args)
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_f = open(state_dir / "relay.lock", "a+")
    fcntl.flock(lock_f, fcntl.LOCK_EX)
    try:
        return _tick_locked(args, now, rehearsal, state_dir)
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()


def _tick_locked(args, now, rehearsal, state_dir):
    alarms = []

    def alarm(kind, detail, cid=None, stable=""):
        alarms.append({"kind": kind, "id": cid, "detail": detail, "level": 1,
                       "fingerprint": fingerprint(kind, cid or "", stable)})

    ledger_enabled, items, ledger_corrupt = load_ledger(args.ledger)
    state, state_corrupt = load_state(state_dir / "relay-state.json")
    kill_on = (Path(args.ledger).parent / "execution-loop.kill").exists()
    wd = load_json(args.watchdog_status, {}) or {}
    goal_wakeup = wd.get("goalWakeup") if isinstance(
        wd.get("goalWakeup"), str) and wd.get("goalWakeup") else "unknown"
    wd_at = parse_ts(wd.get("at"))
    wd_age_min = (now - wd_at).total_seconds() / 60 if wd_at else None

    pending, paused_excluded, unknown_ids, claimed_ids = [], [], [], []
    precheck_blocked = {}
    reconcile_alerts = []
    if state_corrupt:
        alarm("relay-state损坏",
              f"{state_corrupt}；只读巡检报警，不覆盖原 state、不发包",
              stable="state_corrupt")
    if ledger_corrupt:
        alarm("账本损坏", f"{ledger_corrupt}；以账本为准待人工修复，不发包",
              stable="ledger_corrupt")
    if ledger_enabled and not ledger_corrupt:
        for i in items:
            if i.get("状态") == "未知":
                unknown_ids.append(i.get("id"))
            if i.get("状态") in PENDING_STATES and is_paused(i):
                paused_excluded.append(i.get("id"))
            elif (i.get("状态") in PENDING_STATES and not i.get("待批准")):
                if claim_active(i, now):
                    claimed_ids.append(i.get("id"))
                else:
                    pending.append(i)
        # 对账（唯一真相投影不一致/未知/过期领取/心跳等）；relay-status
        # 投影陈旧本轮刷新即解，不重复报警（status 里明标已刷新）。
        try:
            rep = ledger_reconcile(Path(args.ledger), Path(args.workers), now)
            reconcile_alerts = rep.get("alerts", [])
        except Exception as e:
            alarm("对账程序异常", f"execution_loop reconcile 异常：{e}",
                  stable="reconcile_error")
            reconcile_alerts = []
        for a in reconcile_alerts:
            if a.get("type") == "投影不一致-relay-status":
                continue
            alarm(f"对账:{a.get('type')}", str(a.get("detail", ""))[:300],
                  a.get("id"), stable=str(a.get("type")))
        # claim 只收待派：阻塞/封驳返工须先迁待派，报警措辞分开（附带观察），
        # 不误导尚书拿阻塞项直接 claim（会被拒）。
        claimable = [i for i in pending if i.get("状态") == "待派"]
        needs_transition = [i for i in pending
                            if i.get("状态") in ("阻塞", "封驳返工")]
        for i in claimable:
            pq_ok, pq_reasons, _ = family_quota_precheck(
                i, getattr(args, "quota_live", None), now,
                seat_bindings=getattr(args, "seat_bindings", None)
                or DEFAULT_SEAT_BINDINGS)
            if not pq_ok:
                precheck_blocked[i.get("id")] = pq_reasons
                alarm("家族/额度预检阻塞",
                      f"承诺 {i.get('id')} 预检不过不派发：" + "；".join(pq_reasons),
                      i.get("id"), stable="precheck")
        dispatchable = [i for i in claimable
                        if i.get("id") not in precheck_blocked]
        if dispatchable:
            alarm("待派发未领取",
                  "已授权待派发 " + "、".join(
                      str(i.get("id")) for i in dispatchable)
                  + "：relay 只读不发包，尚书/Muse 走 execution_loop "
                    "claim 独占领取→dispatch-prepare 双过→登记派发",
                  stable="pending")
        if needs_transition:
            alarm("阻塞/封驳待迁待派",
                  "、".join(f"{i.get('id')}（{i.get('状态')}）"
                            for i in needs_transition)
                  + "：claim 只收待派，须先处置阻塞原因/返工后走 "
                    "execution_loop update-status 迁待派，再 claim 领取；"
                    "直接 claim 会被拒绝",
                  stable="needs_transition")
        if pending and goal_wakeup in WAKEUP_BAD:
            alarm("目标自动执行受阻",
                  f"{WAKEUP_BAD[goal_wakeup]}（goalWakeup={goal_wakeup}），"
                  f"待派发 {len(pending)} 条无法自动唤醒", stable=goal_wakeup)
        if pending and goal_wakeup not in WAKEUP_KNOWN:
            alarm("目标自动执行受阻",
                  f"目标唤醒状态未知（goalWakeup={goal_wakeup}），"
                  f"待派发 {len(pending)} 条无法确认能自动唤醒",
                  stable=f"unknown:{goal_wakeup}")
        if pending and wd_age_min is not None and wd_age_min > 30:
            alarm("巡检记录过期",
                  f"watchdog-status 已 {wd_age_min:.0f} 分钟未更新，"
                  f"待派发 {len(pending)} 条状态未知", stable="wd_stale")
        if kill_on and pending:
            alarm("kill switch 生效",
                  f"派发全停，待派发 {len(pending)} 条", stable="kill")

    unacked = []
    if state and not state_corrupt:
        for pid, pkt in (state.get("packets") or {}).items():
            if isinstance(pkt, dict) and not pkt.get("acked_at"):
                issued = parse_ts(pkt.get("issued_at"))
                age = (now - issued).total_seconds() / 60 if issued else 0
                unacked.append({"packet_id": pid,
                                "commitment_id": pkt.get("commitment_id"),
                                "age_min": round(age, 1)})

    status = {
        "schema": "relay-loop-status/v1", "at": fmt(now),
        "演练时刻": rehearsal, "mode": "read-only-patrol",
        "dispatch_entry": "execution_loop.py claim→dispatch-prepare（relay 永不发包）",
        "ledger_enabled": ledger_enabled,
        "ledger_corrupt": bool(ledger_corrupt),
        "state_corrupt": bool(state_corrupt),
        "ledger_note": None if ledger_enabled else (
            f"账本损坏（{ledger_corrupt}）：只读巡检报警 exit 1，不冒充未启用"
            if ledger_corrupt else
            "真账本未启用（commitments.json 不存在）：无待派发清单，"
            "不报停工也不冒充接力在转"),
        "goal_wakeup": goal_wakeup,
        "watchdog_age_min": round(wd_age_min, 1) if wd_age_min is not None else None,
        "kill_switch_on": kill_on,
        "pending_authorized": [i.get("id") for i in pending],
        "paused_excluded": paused_excluded,
        "unknown_ids": unknown_ids,
        "claimed_ids": claimed_ids,
        "precheck_blocked": [{"id": k, "reasons": v}
                             for k, v in precheck_blocked.items()],
        "running_count": None, "target_running": args.target,
        "packets_new": [], "packets_unacked": unacked,
        "alarms_new": alarms, "ok": not alarms,
        "note": "只读巡检：exit 0 无报警；exit 1 有报警/待派发需尚书走 "
                "execution_loop claim 处置；tick 永不发唤醒包、不写账本/state/outbox",
    }
    atomic_write(state_dir / "relay-status.json", status)
    if alarms:
        append_alarms(state_dir, alarms, now)
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=1))
    else:
        print(f"接力只读巡检 {status['at']}{'（演练）' if rehearsal else ''}："
              f"账本{'已启用' if ledger_enabled else '损坏' if ledger_corrupt else '未启用'}，"
              f"待派发 {status['pending_authorized'] or '无'}，"
              f"未知 {unknown_ids or '无'}，新报警 {len(alarms)}，发包 0（只读）")
        for a in alarms:
            print(f"  [报警] {a['kind']}：{a['detail']}")
        if status["ledger_note"]:
            print(f"  {status['ledger_note']}")
    return 0 if status["ok"] else 1


def append_alarms(state_dir, alarms, now):
    p=Path(state_dir)/"relay-alarms.jsonl"; p.parent.mkdir(parents=True,exist_ok=True)
    with open(str(p)+".gov-lock","a+") as g:
        fcntl.flock(g,fcntl.LOCK_EX)
        with open(p,"a",encoding="utf-8") as f: f.writelines(json.dumps({"at":fmt(now),**a})+"\n" for a in alarms); f.flush(); os.fsync(f.fileno())


def ack(args):
    """退役旧唤醒包投影（不再有新包；ack 只关投影报警，不构成派发）。"""
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_f = open(state_dir / "relay.lock", "a+")
    fcntl.flock(lock_f, fcntl.LOCK_EX)
    try:
        state_path = state_dir / "relay-state.json"
        state, state_corrupt = load_state(state_path)
        if state_corrupt:
            print(f"[报警] relay-state损坏：{state_corrupt}；ack 拒绝，"
                  "不覆盖原 state", file=sys.stderr)
            return 1
        if args.packet not in state.get("packets", {}):
            print(f"ack 失败：包 {args.packet} 不存在", file=sys.stderr)
            return 2
        now, _ = now_of(args)
        pkt = state["packets"][args.packet]
        if pkt.get("acked_at"):
            print(f"包 {args.packet} 已于 {pkt['acked_at']} ack（幂等）")
            return 0
        pkt.update(acked_at=fmt(now), acked_by=args.by)
        atomic_write(state_path, state)
        print(f"旧包 {args.packet} 投影已 ack 退役（{args.by}）；"
              "派发只走 execution_loop claim")
        return 0
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()


def selftest():
    checks = []
    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"{'PASS' if cond else 'FAIL'} {name}")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ledger = td / "commitments.json"
        workers, wd = td / "workers-live.json", td / "watchdog-status.json"
        quota_live = td / "quota-live.json"
        quota_live.write_text(json.dumps({
            "fetched_at": "2026-12-19T04:00:00+08:00", "stale": False,
            "providers": [
                {"provider": "glm", "ok": True,
                 "raw": {"data": {"limits": [{"remaining": 1100}]}}},
                {"provider": "minimax", "ok": True,
                 "lanes": [{"remain_5h_pct": 99, "remain_week_pct": 99}]},
            ]}), encoding="utf-8")
        workers.write_text(json.dumps({"workers": []}), encoding="utf-8")
        # 绑定真相源夹具（临时副本，示例数据）：工部二席=glm、刑部=minimax
        seat_bindings = td / "seat-bindings.json"
        _sb_doc = {
            "schema": "seat-bindings/v1",
            "generatedAt": "2026-12-19T04:00:00+08:00",
            "seats": [
                {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                 "channel": "glm", "claimedProvider": "glm",
                 "verificationStatus": "未核实", "bindingVerified": False},
                {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
                 "channel": "minimax", "claimedProvider": "minimax",
                 "verificationStatus": "未核实", "bindingVerified": False},
            ]}
        _sb_doc["fingerprint"] = bindings_fingerprint(_sb_doc)
        seat_bindings.write_text(json.dumps(_sb_doc, ensure_ascii=False),
                                 encoding="utf-8")

        def item(cid, status, goal="工程台接力", **kw):
            base = {"id": cid, "目标": goal, "授权来源": "自测授权",
                    "根目标及版本": "v1", "范围/保留项": "x", "预算": "订阅内",
                    "验收": "x", "负责席": "工部", "审查席": "刑部",
                    "状态": status, "负责家族": "GLM", "审查家族": "MiniMax",
                    "负责通道": "glm", "审查通道": "minimax",
                    "下一动作": "继续施工",
                    "巡检时间": "2026-12-19T23:00:00+08:00",
                    "证据路径": "x", "待批准": False, "可派": False,
                    "曾在跑": status == "在跑", "领取": ""}
            base.update(kw); return base

        def write_ledger(items):
            doc = {"schema": "console-commitments/v1",
                   "meta": {"daily_spawn": {}, "version": 1},
                   "commitments": items}
            doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
            ledger.write_text(json.dumps(doc, ensure_ascii=False),
                              encoding="utf-8")

        def run(now, wakeup="worker_running", state="state"):
            wd.write_text(json.dumps(
                {"at": now, "ok": True, "goalWakeup": wakeup}),
                encoding="utf-8")
            a = argparse.Namespace(
                ledger=str(ledger), workers=str(workers),
                watchdog_status=str(wd), state_dir=str(td / state),
                quota_live=str(quota_live), seat_bindings=str(seat_bindings),
                now=now, target=2, json=True)
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = tick(a)
            return code, json.loads(buf.getvalue())

        T = "2026-12-19T04:00:00+08:00"
        write_ledger([item("A", "待派")])
        code, st = run(T)
        check("只读巡检待派发报警exit1零发包",
              code == 1 and st["packets_new"] == []
              and st["pending_authorized"] == ["A"]
              and any(a["kind"] == "待派发未领取" for a in st["alarms_new"])
              and not (td / "state" / "relay-outbox.jsonl").exists()
              and not (td / "state" / "relay-state.json").exists())
        code, st2 = run("2026-12-19T04:05:00+08:00")
        check("重复tick仍零发包不双派", st2["packets_new"] == []
              and not (td / "state" / "relay-outbox.jsonl").exists())
        # 已独占领取不报待派发
        write_ledger([item("A", "待派", 领取={
            "holder": "工部路", "token_hash": "x",
            "expires_at": "2026-12-19T05:00:00+08:00"})])
        code, st3 = run("2026-12-19T04:10:00+08:00", state="state-claimed")
        check("已领取不报待派发", st3["claimed_ids"] == ["A"]
              and not any(a["kind"] == "待派发未领取"
                          for a in st3["alarms_new"]))
        # 暂停变体排除
        write_ledger([item("E1", "待派", goal="种 种新功能"),
                      item("E2", "待派", goal="種種新功能"),
                      item("E3", "待派", **{"种种标记": "x"})])
        code, st4 = run(T, state="state-paused")
        check("暂停变体全排除不待派发",
              st4["paused_excluded"] == ["E1", "E2", "E3"]
              and not st4["pending_authorized"] and st4["packets_new"] == [])
        # 未知只报警不重派
        write_ledger([item("U", "未知")])
        code, st5 = run(T, state="state-unknown")
        check("未知报警待裁定不待派发", code == 1
              and st5["unknown_ids"] == ["U"]
              and not st5["pending_authorized"]
              and any("未知" in a["kind"] or "未知" in a["detail"]
                      for a in st5["alarms_new"]))
        # 完成无报警 exit0
        write_ledger([item("D", "完成")])
        code, st6 = run(T, state="state-done")
        check("完成无待派发exit0", code == 0 and st6["ok"]
              and st6["packets_new"] == [])
        # 坏账本 / 无账本 / state 损坏
        ledger.write_text("{bad", encoding="utf-8")
        code, st7 = run(T, state="state-bad")
        check("坏账本报警exit1零发包", code == 1 and st7["ledger_corrupt"]
              and st7["packets_new"] == [])
        ledger.unlink()
        code, st8 = run(T, state="state-none")
        check("无账本exit0明标未启用", code == 0
              and "未启用" in st8["ledger_note"])
        write_ledger([item("S", "完成")])
        (td / "state-corrupt").mkdir()
        (td / "state-corrupt" / "relay-state.json").write_text(
            "{bad state", encoding="utf-8")
        code, st9 = run(T, state="state-corrupt")
        check("state损坏报警不覆盖零发包", code == 1 and st9["state_corrupt"]
              and (td / "state-corrupt" / "relay-state.json").read_text(
                  encoding="utf-8") == "{bad state")
        # 预检阻塞明标
        write_ledger([item("P", "待派", 负责家族="", 审查家族="")])
        code, st10 = run(T, state="state-pq")
        check("预检阻塞报警不待派发派发",
              [b["id"] for b in st10["precheck_blocked"]] == ["P"]
              and st10["packets_new"] == [])
        # 阻塞/封驳措辞区分：不报待派发未领取，须先迁待派
        write_ledger([item("B1", "阻塞"), item("B2", "封驳返工")])
        code, st11 = run(T, state="state-blocked")
        check("阻塞/封驳报警须先迁待派不误导claim",
              code == 1
              and any(a["kind"] == "阻塞/封驳待迁待派"
                      and "先处置" in a["detail"]
                      and "直接 claim 会被拒绝" in a["detail"]
                      for a in st11["alarms_new"])
              and not any(a["kind"] == "待派发未领取"
                          for a in st11["alarms_new"])
              and st11["packets_new"] == [])
        # 删指纹账本：损坏报警，不列待派发（条件2 relay 同口径）
        write_ledger([item("F", "待派")])
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        del raw["meta"]["fingerprint"]
        ledger.write_text(json.dumps(raw, ensure_ascii=False),
                          encoding="utf-8")
        code, st12 = run(T, state="state-nofp")
        check("删指纹账本报警exit1不列待派发零发包",
              code == 1 and st12["ledger_corrupt"]
              and not st12["pending_authorized"]
              and st12["packets_new"] == [])
        # ack 退役旧包
        (td / "state-ack").mkdir()
        (td / "state-ack" / "relay-state.json").write_text(json.dumps(
            {"packets": {"old-1": {"commitment_id": "D", "acked_at": None}},
             "alarms": {}, "recovery": {}, "daily": {}}), encoding="utf-8")
        a = argparse.Namespace(state_dir=str(td / "state-ack"),
                               packet="old-1", by="尚书", now=T)
        check("ack退役旧包幂等", ack(a) == 0 and ack(a) == 0)
    failed = [n for n, ok in checks if not ok]
    print(f"selftest {len(checks) - len(failed)}/{len(checks)} PASS")
    return 1 if failed else 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger",
                   default=str(ROOT / "backend/data/commitments.json"))
    p.add_argument("--workers",
                   default=str(ROOT / "backend/data/workers-live.json"))
    p.add_argument("--watchdog-status",
                   default=str(ROOT / "backend/data/watchdog-status.json"))
    p.add_argument("--state-dir", default=str(ROOT / "backend/data"))
    p.add_argument("--quota-live",
                   default=str(ROOT / "backend/data/quota-live.json"))
    p.add_argument("--seat-bindings", default=str(DEFAULT_SEAT_BINDINGS),
                   help="席位绑定真相源（预检真读验绑定）")
    p.add_argument("--now", help="演练时刻 ISO（输出明标）")
    p.add_argument("--selftest", action="store_true")
    common = argparse.ArgumentParser(add_help=False)
    for flag in ("--ledger", "--workers", "--watchdog-status", "--state-dir",
                 "--quota-live", "--seat-bindings", "--now"):
        common.add_argument(flag, default=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")
    t = sub.add_parser("tick", parents=[common])
    t.add_argument("--target", type=int, default=4)
    t.add_argument("--json", action="store_true")
    k = sub.add_parser("ack", parents=[common])
    k.add_argument("--packet", required=True)
    k.add_argument("--by", required=True)
    args = p.parse_args()
    if args.selftest:
        return selftest()
    if args.cmd == "tick":
        return tick(args)
    if args.cmd == "ack":
        return ack(args)
    p.print_help(); return 2


if __name__ == "__main__":
    sys.exit(main())
