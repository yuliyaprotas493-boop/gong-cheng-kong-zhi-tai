#!/usr/bin/env python3
"""relay_loop.py — 目标自动唤醒/持续接力/空闲补位/异常恢复/停工报警（第二阶段④）

借 Hermes 运行机制（触发器+状态机+去重+熔断，程序管状态、模型管判断），
不装其代码。复用现有 execution_loop.py 的承诺账本 reconcile/refill-plan，
不新建第二套账本；复用 goal_wakeup 的 watchdog-status.goalWakeup 枚举。

边界（明标，不冒充）：
  - 本程序不真 spawn 宿主子代理、不调用模型、不花钱：它产出「唤醒包」
    (wakeup packet, 落 outbox 文件) 给尚书/Muse 宿主侧领取派发；宿主 spawn
    入口未接通前，唤醒包无人领取会在下一轮巡检升级为停工报警，不会静默。
  - 只处理已授权入账的承诺（账本 add 已强制授权来源）；待批准项不唤醒；
    暂停项目永不唤醒：结构化项目标识黑名单优先，其次查承诺全部文本字段
    （递归所有字符串值与 dict 键名）中裸词「种种」/second-chance/zhongzhong
    等变体（规范化：小写、去全部空白与 -/_、繁体「種」归一「种」，故
    「种 种」「種種」/键名含「种种」同拦，书名号写法不构成绕过）；kill switch
    生效时全停只报警。宁可误拦提及暂停项目的承诺，不可漏放（安全侧）。
  - 账本不存在=未启用（明标 exit 0，不冒充接力在转）；账本存在但不可
    解析/结构不对=损坏，报警 exit 1，绝不与未启用同路静默放行。
    relay-state.json 同口径：不存在才新状态；存在但不可解析/结构不对=
    损坏报警 exit 1 零发包且不覆盖原 state（ack/冷却/去重记录不静默丢）。
  - 发包前家族/额度预检（复用 execution_loop.family_quota_precheck）：
    负责/审查不同席、家族齐全且不同、通道 quota-live 真读 ok 且剩余额度
    >0 未过期；缺失/未知/Codex 明标「家族/额度预检阻塞」不发包不编数。
  - 异常恢复只补未完成部分：完成/待审(有证据) 不重派；同一承诺同一
    下一动作的恢复领取有 claim 去重窗，重复 tick 不重复发包；连续恢复
    失败达上限熔断，停自动恢复并升级报警（补 execution_loop 未补的熔断）。
  - 停工报警与基础健康分离：有已授权待推进承诺但目标唤醒未启用/配置
    不可用/开工未确认超时/唤醒包无人领取超时 -> 停工报警；goalWakeup
    白名单（bad 三值+running 三值，与 health.py 同口径）外枚举一律按
    未知报警；无待推进承诺不报故障。报警指纹只含 kind+承诺 id+稳定
    类别（计数/年龄等变数只进 detail 不进指纹），去重+60 分钟冷却+
    持续未解逐级升级，不刷屏。tick 与 ack 共用同一把 flock，防并发
    覆盖 state 丢 ack。
  - 状态/报警/唤醒包均为本地运行态（默认 backend/data/，gitignore 覆盖）。

用法：
  python3 scripts/relay_loop.py tick [--target 4] [--json]
      一轮巡检：对账+补满计划+唤醒包+恢复包+停工判定，写 relay-status.json。
      exit 0 无报警（账本不存在=未启用明标亦 0）；1 有停工/异常报警、
      有唤醒包待领取或账本存在但损坏。
  python3 scripts/relay_loop.py ack --packet <唤醒包id> --by 尚书
      领取确认：宿主侧真派发后回 ack，关掉「无人领取」升级计时。
  python3 scripts/relay_loop.py --selftest   # 隔离临时目录全真测
全局参数：--ledger/--workers/--watchdog-status/--state-dir/--quota-live/--now(演练明标)
"""
import argparse, fcntl, hashlib, json, os, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from execution_loop import family_quota_precheck  # noqa: E402  预检唯一实现
TZ = timezone(timedelta(hours=8))
PAUSED_KEYWORDS = ["种种"]  # 裸词：书名号/后缀写法不构成绕过（刑部 B-1）
# 暂停项目标识（规范化后匹配：小写、去 -/_/空格，故 second-chance /
# second_chance / Second Chance / secondchance 同拦）
PAUSED_PROJECT_IDS = {"secondchance", "zhongzhong"}
PAUSED_ID_FIELDS = ("项目", "项目id", "项目ID", "project", "project_id",
                    "projectId", "repo", "仓库")
PENDING_STATES = ("待派", "封驳返工", "阻塞")
UNFINISHED_STATES = ("待派", "在跑", "封驳返工", "阻塞")
WAKEUP_BAD = {"disabled": "目标唤醒未启用", "configuration_unavailable": "目标唤醒配置不可用",
              "launch_error": "目标唤醒启动异常"}
WAKEUP_RUNNING = {"worker_running", "worker_spawned", "worker_spawned_after_error"}
WAKEUP_KNOWN = set(WAKEUP_BAD) | WAKEUP_RUNNING  # 与 health.py 白名单同口径
CLAIM_TTL_MIN = 30          # 唤醒/恢复包领取去重窗
ACK_ESCALATE_MIN = 30       # 唤醒包无人 ack 超时升级停工报警
ALARM_COOLDOWN_MIN = 60     # 同指纹报警冷却
MAX_RECOVERY_ATTEMPTS = 3   # 连续恢复熔断上限
DAILY_PACKET_LIMIT = 50     # 单日唤醒包硬顶（与 execution_loop 单日上限同口径）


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
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _norm_text(s):
    # 去全部空白（含全角/零宽）与 -/_，繁体「種」归一「种」：
    # 「种 种」「種種」「second chance」规范化后同形（刑部复审 B 条件1）
    return "".join(ch for ch in str(s).lower().replace("種", "种")
                   if not ch.isspace() and ch not in "-_\u200b\ufeff")


def _all_strings(obj):
    """递归收集全部文本字段的字符串值与 dict 键名（嵌套亦查）。
    键名含暂停词同样排除（刑部复审 B 条件1：只查值可绕过）。"""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _all_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _all_strings(v)


def is_paused(item):
    if not isinstance(item, dict):
        return True  # 结构异常承诺不唤醒（安全侧）
    # 结构化项目标识黑名单优先于文本匹配
    for f in PAUSED_ID_FIELDS:
        v = item.get(f)
        if isinstance(v, str) and _norm_text(v) in PAUSED_PROJECT_IDS:
            return True
    # 全部文本字段（含键名）：规范化后裸「种种」/繁体/空格分隔或
    # 项目标识变体任一命中即排除
    for s in _all_strings(item):
        norm = _norm_text(s)
        if any(_norm_text(k) in norm for k in PAUSED_KEYWORDS):
            return True
        if any(pid in norm for pid in PAUSED_PROJECT_IDS):
            return True
    return False


def load_ledger(path):
    """账本三态：(enabled, items, corrupt_detail)。
    不存在 -> (False, [], None) 未启用明标；存在但不可读/不可解析/
    结构不对 -> (False, [], 损坏说明) 必须报警，不得静默当未启用。"""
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
    bad = [i for i, c in enumerate(doc["commitments"]) if not isinstance(c, dict)]
    if bad:
        return False, [], f"账本结构不对：commitments 第 {bad} 项不是对象"
    return True, doc["commitments"], None


def load_state(path):
    """relay-state 三态：(state, corrupt_detail)。
    不存在 -> (新状态骨架, None)；存在但不可读/不可解析/结构不对
    （非 dict，或 packets/alarms/recovery/daily 非 dict）-> (None, 说明)，
    调用方必须报警 exit 1 零发包且不覆盖原文件，不得静默重置重发。"""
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


def run_execution_loop(args, sub, extra):
    """复用 execution_loop 对账/补满；返回 (exit, json|None)。"""
    cmd = [sys.executable, str(ROOT / "scripts" / "execution_loop.py"),
           "--ledger", str(args.ledger), "--workers", str(args.workers),
           "--quota-live", str(getattr(args, "quota_live", None)
                               or ROOT / "backend/data/quota-live.json")]
    if args.now:
        cmd += ["--now", args.now]
    cmd += [sub] + extra + ["--json"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return 2, None
    try:
        return p.returncode, json.loads(p.stdout)
    except ValueError:
        return p.returncode or 2, None


def tick(args):
    now, rehearsal = now_of(args)
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_f = open(state_dir / "relay.lock", "a+")
    fcntl.flock(lock_f, fcntl.LOCK_EX)  # 单实例：并发 tick 串行，防双发包
    try:
        return _tick_locked(args, now, rehearsal, state_dir)
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()


def _tick_locked(args, now, rehearsal, state_dir):
    state_path = state_dir / "relay-state.json"
    state, state_corrupt = load_state(state_path)
    if state_corrupt:
        # 损坏报警 exit 1 零发包，不覆盖原 state 留证（同账本损坏口径）。
        # 账本口径照实读（刑部审第二阶段收口条件6）：state 损坏不等于
        # 账本未启用——账本在且完好须报 ledger_enabled=true，靠
        # state_corrupt+报警区分；账本亦损坏/不存在分别如实明标。
        ledger_enabled, _items, ledger_corrupt = load_ledger(args.ledger)
        if ledger_enabled:
            ledger_note = ("真账本已启用，但 relay-state 损坏：接力全停"
                           "已报警 exit 1，待人工修复 state；"
                           "不误报账本未启用")
        elif ledger_corrupt:
            ledger_note = (f"账本亦损坏（{ledger_corrupt}），且 relay-state "
                           "损坏：接力全停已报警 exit 1，待人工修复；"
                           "不冒充未启用")
        else:
            ledger_note = ("真账本未启用（commitments.json 不存在），且 "
                           "relay-state 损坏：已报警 exit 1，待人工修复 state")
        alarms_new = [{"kind": "relay-state损坏", "id": None,
                       "detail": f"{state_corrupt}；接力全停待人工修复，"
                                 "不发唤醒包、不静默重置、不覆盖原 state",
                       "level": 1,
                       "fingerprint": fingerprint("relay-state损坏")}]
        if ledger_corrupt:
            alarms_new.append(
                {"kind": "账本损坏", "id": None,
                 "detail": f"{ledger_corrupt}；与 relay-state 损坏叠加，"
                           "接力全停待人工修复",
                 "level": 1, "fingerprint": fingerprint("账本损坏")})
        status = {
            "schema": "relay-loop-status/v1", "at": fmt(now),
            "演练时刻": rehearsal, "ledger_enabled": ledger_enabled,
            "ledger_corrupt": bool(ledger_corrupt), "state_corrupt": True,
            "ledger_note": ledger_note,
            "goal_wakeup": "unknown", "watchdog_age_min": None,
            "kill_switch_on": False, "pending_authorized": [],
            "paused_excluded": [], "precheck_blocked": [],
            "running_count": None, "target_running": args.target,
            "packets_new": [], "packets_unacked": [],
            "alarms_new": alarms_new,
            "ok": False,
            "note": "relay-state 损坏报警 exit 1；修复/移走损坏文件后下一轮"
                    "才按新状态运行，ack/冷却/去重记录以原文件留证为准",
        }
        atomic_write(state_dir / "relay-status.json", status)
        with open(state_dir / "relay-alarms.jsonl", "a", encoding="utf-8") as f:
            for a in status["alarms_new"]:
                f.write(json.dumps({"at": fmt(now), **a}, ensure_ascii=False) + "\n")
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=1))
        else:
            print(f"[报警] relay-state损坏：{state_corrupt}；零发包 exit 1")
        return 1
    today = now.strftime("%Y-%m-%d")
    kill_on = (Path(args.ledger).parent / "execution-loop.kill").exists()

    ledger_enabled, items, ledger_corrupt = load_ledger(args.ledger)
    pending = [i for i in items if i.get("状态") in PENDING_STATES
               and not i.get("待批准") and not is_paused(i)]
    paused_pending = [i.get("id") for i in items
                      if i.get("状态") in PENDING_STATES and is_paused(i)]

    wd = load_json(args.watchdog_status, {}) or {}
    goal_wakeup = wd.get("goalWakeup") if isinstance(wd.get("goalWakeup"), str) \
        and wd.get("goalWakeup") else "unknown"
    wd_at = parse_ts(wd.get("at"))
    wd_age_min = (now - wd_at).total_seconds() / 60 if wd_at else None

    alarms, packets_new = [], []
    precheck_blocked = {}  # 承诺id -> 预检阻塞原因列表（明标，不发包）

    def alarm(kind, detail, cid=None, stable=""):
        # 指纹只含 kind+承诺 id+稳定类别；detail 里的计数/年龄等变数
        # 不进指纹，否则同报警每轮指纹不同、冷却失效（刑部 B-4）
        fp = fingerprint(kind, cid or "", stable)
        rec = state["alarms"].get(fp)
        level = 1
        if rec:
            level = min(3, rec.get("level", 1) + (1 if rec.get("count", 0) >= 2 else 0))
            last = parse_ts(rec.get("last"))
            if last and (now - last) < timedelta(minutes=ALARM_COOLDOWN_MIN) \
                    and level == rec.get("level", 1):
                rec["count"] = rec.get("count", 0) + 1
                return  # 冷却内同级不重报（防刷屏），计数留痕
        state["alarms"][fp] = {"kind": kind, "id": cid, "detail": detail,
                               "first": rec["first"] if rec else fmt(now),
                               "last": fmt(now), "count": (rec.get("count", 0) + 1) if rec else 1,
                               "level": level}
        alarms.append({"kind": kind, "id": cid, "detail": detail, "level": level,
                       "fingerprint": fp})

    def emit_packet(kind, item, reason):
        """唤醒/恢复包：claim 去重+单日硬顶+kill/暂停/待批准三拦。"""
        if kill_on or is_paused(item) or item.get("待批准"):
            return None
        pq_ok, pq_reasons, _pq = family_quota_precheck(
            item, getattr(args, "quota_live", None), now)
        if not pq_ok:
            precheck_blocked[item.get("id")] = pq_reasons
            alarm("家族/额度预检阻塞",
                  f"承诺 {item.get('id')} 预检不过不发包：" + "；".join(pq_reasons),
                  item.get("id"), stable="precheck")
            return None
        if state["daily"].get(today, 0) >= DAILY_PACKET_LIMIT:
            alarm("单日唤醒包达上限", f"{today} 已发 {DAILY_PACKET_LIMIT} 包，停发待尚书核")
            return None
        fp = fingerprint(kind, item.get("id"), item.get("状态"), item.get("下一动作"))
        for pid, pkt in state["packets"].items():
            # 按承诺去重（补位包与恢复包同承诺不双发，种类不同也算重复）
            if pkt.get("commitment_id") == item.get("id") and not pkt.get("acked_at"):
                issued = parse_ts(pkt.get("issued_at"))
                if issued and (now - issued) < timedelta(minutes=CLAIM_TTL_MIN):
                    return None  # 去重窗内已有未领取包，不重复发
        pid = f"relay-{fp}-{int(now.timestamp())}"
        pkt = {"packet_id": pid, "kind": kind, "commitment_id": item.get("id"),
               "目标": item.get("目标"), "负责席": item.get("负责席"),
               "审查席": item.get("审查席"), "下一动作": item.get("下一动作"),
               "reason": reason, "fingerprint": fp, "issued_at": fmt(now),
               "acked_at": None,
               "领取说明": "宿主/尚书领取后须走 execution_loop dispatch-prepare "
                           "注入+闸门双过才许 spawn，派后 relay_loop ack 回执；"
                           "本包本身不构成已派/已开工证据"}
        state["packets"][pid] = pkt
        state["daily"][today] = state["daily"].get(today, 0) + 1
        packets_new.append(pkt)
        return pkt

    if ledger_corrupt:
        alarm("账本损坏", f"{ledger_corrupt}；接力全停待人工修复账本，"
                          f"不发唤醒包、不冒充未启用", stable="ledger_corrupt")

    reconcile = refill = None
    if ledger_enabled:
        _, reconcile = run_execution_loop(args, "reconcile", [])
        _, refill = run_execution_loop(args, "refill-plan",
                                       ["--target", str(args.target)])
        if reconcile is None or refill is None:
            alarm("对账程序异常", "execution_loop reconcile/refill-plan 无可解析输出")
            reconcile, refill = reconcile or {}, refill or {}
    else:
        reconcile, refill = {}, {}

    # refill 预检跳过项同步明标（emit 前已被 refill 拦下也要报警留痕）
    for sk in refill.get("skipped", []):
        reason = str(sk.get("reason", ""))
        if reason.startswith("家族/额度预检阻塞"):
            precheck_blocked.setdefault(
                sk.get("id"), [reason.split("：", 1)[-1]])
            alarm("家族/额度预检阻塞",
                  f"承诺 {sk.get('id')} 预检不过不发包：{reason}",
                  sk.get("id"), stable="precheck")

    # 1) 停工判定：有待推进但唤醒链断（与基础健康分离；无待推进不报）
    if pending and goal_wakeup in WAKEUP_BAD:
        alarm("目标自动执行受阻",
              f"{WAKEUP_BAD[goal_wakeup]}（goalWakeup={goal_wakeup}），"
              f"已授权待推进 {len(pending)} 条无法自动唤醒",
              stable=goal_wakeup)
    if pending and goal_wakeup not in WAKEUP_KNOWN:
        # 白名单外枚举（含字段缺失 unknown、未来新枚举）一律按未知报警，
        # 与 health.py「未知枚举=blocked」同口径（刑部 B-5）
        alarm("目标自动执行受阻",
              f"目标唤醒状态未知（goalWakeup={goal_wakeup}，不在已知枚举"
              f"白名单内或字段缺失/不可读），已授权待推进 {len(pending)} "
              f"条无法确认能自动唤醒",
              stable=f"unknown:{goal_wakeup}")
    if pending and wd_age_min is not None and wd_age_min > 30:
        alarm("巡检记录过期", f"watchdog-status 已 {wd_age_min:.0f} 分钟未更新，"
                              f"待推进 {len(pending)} 条状态未知")
    if kill_on and pending:
        alarm("kill switch 生效", f"自动唤醒全停，待推进 {len(pending)} 条")

    # 2) 对账异常 -> 恢复包（只补未完成）/ 熔断
    by_id = {i.get("id"): i for i in items}
    for a in reconcile.get("alerts", []):
        item = by_id.get(a.get("id"))
        alarm(f"对账:{a.get('type')}", str(a.get("detail", ""))[:300], a.get("id"))
        if not item or item.get("状态") not in UNFINISHED_STATES:
            continue  # 完成/待审不重派，只补未完成部分
        rec = state["recovery"].setdefault(item["id"], {"attempts": 0})
        fp = fingerprint(item.get("状态"), item.get("下一动作"))
        if rec.get("last_fingerprint") != fp:
            rec.update(attempts=0, last_fingerprint=fp)  # 有新进展重置熔断计数
        if rec["attempts"] >= MAX_RECOVERY_ATTEMPTS:
            alarm("恢复熔断", f"承诺 {item['id']} 连续恢复 {rec['attempts']} 次未解，"
                              f"停自动恢复待尚书/Muse 人工处置", item["id"])
            continue
        if emit_packet("recovery", item, f"对账异常 {a.get('type')}，只补未完成部分"):
            rec["attempts"] += 1

    # 3) 空闲补位：refill 推荐 -> 唤醒包（推荐项仍须过包装器，包内明标）
    for rec_item in refill.get("recommend", []):
        item = by_id.get(rec_item.get("id"))
        if item and item.get("状态") in PENDING_STATES:
            emit_packet("refill", item,
                        f"空闲补位：真在跑 {refill.get('running_count')}/"
                        f"约定 {refill.get('target_running')}")

    # 4) 唤醒包无人领取超时 -> 停工升级（包发了不等于开工）
    unacked = []
    for pid, pkt in state["packets"].items():
        if pkt.get("acked_at"):
            continue
        issued = parse_ts(pkt.get("issued_at"))
        age = (now - issued).total_seconds() / 60 if issued else 0
        unacked.append({"packet_id": pid, "commitment_id": pkt.get("commitment_id"),
                        "age_min": round(age, 1)})
        if age > ACK_ESCALATE_MIN:
            alarm("唤醒包无人领取", f"包 {pid} 已 {age:.0f} 分钟无 ack，"
                                    f"宿主 spawn 未接通或尚书未领取，接力停工",
                  pkt.get("commitment_id"))

    # 清理：已 ack 且超 7 天的包、超 7 天报警记录（只归档计数不删账本）
    cutoff = now - timedelta(days=7)
    state["packets"] = {k: v for k, v in state["packets"].items()
                        if not (v.get("acked_at") and parse_ts(v["acked_at"])
                                and parse_ts(v["acked_at"]) < cutoff)}
    state["last_tick"] = fmt(now)
    atomic_write(state_path, state)

    status = {
        "schema": "relay-loop-status/v1", "at": fmt(now),
        "演练时刻": rehearsal,
        "ledger_enabled": ledger_enabled,
        "ledger_corrupt": bool(ledger_corrupt),
        "ledger_note": None if ledger_enabled else
            (f"账本损坏（{ledger_corrupt}）：接力全停已报警 exit 1，"
             f"待人工修复；不冒充未启用" if ledger_corrupt else
             "真账本未启用（commitments.json 不存在）：无已授权待推进清单，"
             "不报停工也不冒充接力在转；启用须统筹定版唯一真相源后迁移入账"),
        "goal_wakeup": goal_wakeup, "watchdog_age_min":
            round(wd_age_min, 1) if wd_age_min is not None else None,
        "kill_switch_on": kill_on,
        "pending_authorized": [i.get("id") for i in pending],
        "paused_excluded": paused_pending,
        "state_corrupt": False,
        "precheck_blocked": [{"id": k, "reasons": v}
                             for k, v in precheck_blocked.items()],
        "running_count": refill.get("running_count"),
        "target_running": args.target,
        "packets_new": [p["packet_id"] for p in packets_new],
        "packets_unacked": unacked,
        "alarms_new": alarms,
        "ok": not alarms and not packets_new,
        "note": "唤醒包待领取 exit 1 供 cron 唤醒尚书/Muse；包≠已派，ack≠开工，"
                "开工只认 workers-live 心跳+账本在跑（execution_loop 口径）",
    }
    atomic_write(state_dir / "relay-status.json", status)
    if alarms:
        with open(state_dir / "relay-alarms.jsonl", "a", encoding="utf-8") as f:
            for a in alarms:
                f.write(json.dumps({"at": fmt(now), **a}, ensure_ascii=False) + "\n")
    if packets_new:
        with open(state_dir / "relay-outbox.jsonl", "a", encoding="utf-8") as f:
            for p in packets_new:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=1))
    else:
        print(f"接力巡检 {status['at']}{'（演练）' if rehearsal else ''}："
              f"账本{'已启用' if ledger_enabled else '损坏' if ledger_corrupt else '未启用'}，待推进 "
              f"{status['pending_authorized'] or '无'}，新唤醒包 "
              f"{len(packets_new)}，未领取 {len(unacked)}，新报警 {len(alarms)}")
        for a in alarms:
            print(f"  [报警 L{a['level']}] {a['kind']}：{a['detail']}")
        if status["ledger_note"]:
            print(f"  {status['ledger_note']}")
    return 0 if status["ok"] else 1


def ack(args):
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    # 与 tick 共用同一把 flock：并发 ack/tick 串行，防互相覆盖 state 丢 ack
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
            print(f"包 {args.packet} 已于 {pkt['acked_at']} 由 {pkt.get('acked_by')} ack（幂等）")
            return 0
        pkt.update(acked_at=fmt(now), acked_by=args.by)
        atomic_write(state_path, state)
        print(f"包 {args.packet} 已 ack（{args.by}）；ack 只证明领取，"
              f"开工仍认心跳+账本在跑")
        return 0
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()


# ---------------------------------------------------------------- 自测
def selftest():
    checks = []
    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"{'PASS' if cond else 'FAIL'} {name}")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ledger, workers, wd = td / "commitments.json", td / "workers-live.json", td / "watchdog-status.json"
        quota_live = td / "quota-live.json"
        quota_live.write_text(json.dumps({
            "fetched_at": "2026-12-19T04:00:00+08:00", "stale": False,
            "providers": [
                {"provider": "glm", "ok": True,
                 "raw": {"data": {"limits": [{"remaining": 1100}]}}},
                {"provider": "minimax", "ok": True,
                 "lanes": [{"remain_5h_pct": 99, "remain_week_pct": 99}]},
                {"provider": "kimi", "ok": False},
            ]}), encoding="utf-8")
        def item(cid, status, goal="工程台接力", **kw):
            base = {"id": cid, "目标": goal, "授权来源": "自测授权", "根目标及版本": "v1",
                    "范围": "x", "保留项": "x", "预算": "订阅内", "验收": "x",
                    "负责席": "工部", "审查席": "刑部", "状态": status,
                    "负责家族": "GLM", "审查家族": "MiniMax",
                    "负责通道": "glm", "审查通道": "minimax",
                    "下一动作": "继续施工", "巡检时间": "2026-12-19T04:00:00+08:00",
                    "证据路径": "", "优先级": 1, "依赖": [], "写锁": [],
                    "待批准": False, "可派": False, "曾在跑": status == "在跑"}
            base.update(kw); return base
        def write_ledger(items):
            ledger.write_text(json.dumps({"commitments": items, "meta": {}},
                                         ensure_ascii=False), encoding="utf-8")
        workers.write_text(json.dumps({"workers": []}), encoding="utf-8")
        def run(now, wakeup="worker_running", target=2, state="state"):
            wd.write_text(json.dumps({"at": now, "ok": True, "goalWakeup": wakeup}),
                          encoding="utf-8")
            a = argparse.Namespace(ledger=str(ledger), workers=str(workers),
                                   watchdog_status=str(wd), state_dir=str(td / state),
                                   quota_live=str(quota_live),
                                   now=now, target=target, json=True)
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = tick(a)
            return code, json.loads(buf.getvalue())

        T = "2026-12-19T04:00:00+08:00"
        # 1 空闲补位：待派1+约定2+真跑0 -> 发唤醒包；重复 tick 去重不双发
        write_ledger([item("A", "待派")])
        code, st = run(T)
        check("空闲补位发唤醒包", code == 1 and len(st["packets_new"]) == 1)
        code, st2 = run("2026-12-19T04:05:00+08:00")
        check("重复tick去重不双发", len(st2["packets_new"]) == 0
              and len(st2["packets_unacked"]) == 1)
        # 2 无人领取超时升级停工报警
        code, st3 = run("2026-12-19T04:40:00+08:00")
        check("无人领取超时停工报警", any(a["kind"] == "唤醒包无人领取"
              for a in st3["alarms_new"]))
        # 3 ack 后不再升级（幂等）
        pid = st["packets_new"][0]
        a = argparse.Namespace(state_dir=str(td / "state"), packet=pid, by="尚书",
                               now="2026-12-19T04:41:00+08:00")
        check("ack领取", ack(a) == 0 and ack(a) == 0)
        # 4 停工：唤醒未启用+有待推进 -> 报警；无待推进 -> 不报
        write_ledger([item("B", "待派", 待批准=True), item("C", "待派")])
        code, st4 = run("2026-12-19T05:00:00+08:00", wakeup="disabled")
        check("唤醒未启用+待推进报停工", any(a["kind"] == "目标自动执行受阻"
              for a in st4["alarms_new"]))
        check("待批准不唤醒", "B" not in st4["pending_authorized"])
        write_ledger([item("D", "完成")])
        code, st5 = run("2026-12-19T06:30:00+08:00", wakeup="disabled")
        check("无待推进不报停工", not any(a["kind"] == "目标自动执行受阻"
              for a in st5["alarms_new"]))
        # 5 暂停项目永不唤醒
        write_ledger([item("E", "待派", goal="《种种》新功能")])
        code, st6 = run("2026-12-19T07:00:00+08:00")
        check("暂停项目排除唤醒", st6["paused_excluded"] == ["E"]
              and not st6["packets_new"])
        # 6 异常恢复只补未完成+熔断：账本在跑无心跳登记 -> 恢复包；连发3次熔断
        write_ledger([item("F", "在跑")])
        got = []
        for hh in ("08:00", "08:40", "09:20", "10:00"):
            code, stx = run(f"2026-12-19T{hh}:00+08:00")
            got.append(stx)
        check("说了没派发恢复包", any(p for s in got[:3] for p in s["packets_new"]))
        check("连续恢复熔断报警", any(a["kind"] == "恢复熔断"
              for a in got[3]["alarms_new"]))
        # 7 kill switch 全停
        (td / "execution-loop.kill").write_text("stop", encoding="utf-8")
        write_ledger([item("G", "待派")])
        code, st7 = run("2026-12-19T11:00:00+08:00")
        check("kill switch停发包并报警", not st7["packets_new"]
              and any(a["kind"] == "kill switch 生效" for a in st7["alarms_new"]))
        (td / "execution-loop.kill").unlink()
        # 8 账本未启用明标不冒充
        ledger.unlink()
        code, st8 = run("2026-12-19T12:00:00+08:00")
        check("账本未启用明标", st8["ledger_enabled"] is False
              and "未启用" in st8["ledger_note"])
        # 9 报警落盘+状态落盘
        check("报警/状态落盘", (td / "state" / "relay-alarms.jsonl").exists()
              and (td / "state" / "relay-status.json").exists()
              and (td / "state" / "relay-outbox.jsonl").exists())
        # 10 刑部 B-1 探针：裸「种种」/second-chance/下一动作含种种/标识变体全排除
        write_ledger([
            item("E1", "待派", goal="种种新功能"),
            item("E2", "待派", 根目标及版本="second-chance"),
            item("E3", "待派", 下一动作="推进种种下一章"),
            item("E4", "待派", 范围="Second_Chance 仓库", project_id="zhongzhong"),
        ])
        code, st10 = run("2026-12-19T12:10:00+08:00", state="state-b1")
        check("B-1暂停变体全排除不发包",
              st10["paused_excluded"] == ["E1", "E2", "E3", "E4"]
              and not st10["packets_new"] and not st10["pending_authorized"])
        # 11 刑部 B-2 探针：坏账本报警 exit 1；结构不对同样；无账本 exit 0 明标
        ledger.write_text("{bad json", encoding="utf-8")
        code, st11 = run("2026-12-19T12:20:00+08:00", state="state-b2a")
        check("B-2坏账本报警exit1", code == 1 and st11["ledger_corrupt"] is True
              and any(a["kind"] == "账本损坏" for a in st11["alarms_new"])
              and not st11["packets_new"])
        ledger.write_text(json.dumps({"commitments": "x"}), encoding="utf-8")
        code, st11b = run("2026-12-19T12:25:00+08:00", state="state-b2b")
        check("B-2账本结构不对报警exit1", code == 1
              and any(a["kind"] == "账本损坏" for a in st11b["alarms_new"]))
        ledger.unlink()
        code, st11c = run("2026-12-19T12:30:00+08:00", state="state-b2c")
        check("B-2无账本exit0明标未启用", code == 0
              and st11c["ledger_corrupt"] is False
              and "未启用" in st11c["ledger_note"] and not st11c["alarms_new"])
        # 12 刑部 B-5 探针：未知唤醒枚举+待推进停工报警；无待推进不报
        write_ledger([item("H", "待派", 巡检时间="2026-12-19T12:40:00+08:00")])
        code, st12 = run("2026-12-19T12:40:00+08:00", wakeup="some_future",
                         state="state-b5a")
        check("B-5未知枚举报停工", any(a["kind"] == "目标自动执行受阻"
              for a in st12["alarms_new"]))
        write_ledger([item("H2", "完成")])
        code, st12b = run("2026-12-19T12:45:00+08:00", wakeup="some_future",
                          state="state-b5b")
        check("B-5未知枚举无待推进不报", not any(
              a["kind"] == "目标自动执行受阻" for a in st12b["alarms_new"]))
        # 13 刑部 B-4 指纹探针：同报警仅计数变数变化，两轮只报一次
        write_ledger([item("I", "待派", 巡检时间="2026-12-19T13:00:00+08:00")])
        code, st13 = run("2026-12-19T13:00:00+08:00", wakeup="disabled",
                         state="state-b4fp")
        write_ledger([item("I", "待派", 巡检时间="2026-12-19T13:15:00+08:00"),
                      item("J", "待派", 巡检时间="2026-12-19T13:15:00+08:00")])
        code, st13b = run("2026-12-19T13:15:00+08:00", wakeup="disabled",
                          state="state-b4fp")
        fp_state = load_json(td / "state-b4fp" / "relay-state.json", {})
        blocked_recs = [r for r in fp_state.get("alarms", {}).values()
                        if r.get("kind") == "目标自动执行受阻"]
        check("B-4指纹去变数两轮只报一次",
              any(a["kind"] == "目标自动执行受阻" for a in st13["alarms_new"])
              and not any(a["kind"] == "目标自动执行受阻"
                          for a in st13b["alarms_new"])
              and len(blocked_recs) == 1)
        # 14 刑部 B-4 ack 锁探针：锁被占时 ack 阻塞等待，释放后 ack 不丢
        import threading, time
        write_ledger([item("K", "待派", 巡检时间="2026-12-19T13:30:00+08:00")])
        code, st14 = run("2026-12-19T13:30:00+08:00", state="state-b4lock")
        pid14 = st14["packets_new"][0]
        lock_f = open(td / "state-b4lock" / "relay.lock", "a+")
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        ack_result = []
        ack_args = argparse.Namespace(state_dir=str(td / "state-b4lock"),
                                      packet=pid14, by="尚书",
                                      now="2026-12-19T13:31:00+08:00")
        th = threading.Thread(target=lambda: ack_result.append(ack(ack_args)))
        th.start(); time.sleep(0.4)
        blocked_on_lock = th.is_alive() and not ack_result
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()
        th.join(timeout=5)
        lock_state = load_json(td / "state-b4lock" / "relay-state.json", {})
        check("B-4ack与tick共锁不丢ack", blocked_on_lock
              and ack_result == [0]
              and bool(lock_state["packets"][pid14].get("acked_at")))
        # 15 刑部复审 B 条件1 三变体：空格分隔/繁体/键名含暂停词全排除
        write_ledger([
            item("E5", "待派", goal="种 种新功能"),
            item("E6", "待派", goal="種種新功能"),
            item("E7", "待派", **{"种种标记": "x"}),
        ])
        code, st15 = run("2026-12-19T14:00:00+08:00", state="state-b1x")
        check("复审B三变体全排除零发包",
              st15["paused_excluded"] == ["E5", "E6", "E7"]
              and not st15["packets_new"] and not st15["pending_authorized"])
        # 16 relay-state 损坏报警 exit1 零发包不覆盖；结构不对同样
        write_ledger([item("S1", "待派",
                           巡检时间="2026-12-19T14:10:00+08:00")])
        (td / "state-corrupt").mkdir()
        (td / "state-corrupt" / "relay-state.json").write_text(
            "{bad state", encoding="utf-8")
        code, st16 = run("2026-12-19T14:10:00+08:00", state="state-corrupt")
        check("relay-state损坏报警exit1零发包不覆盖",
              code == 1 and st16["state_corrupt"] is True
              and any(a["kind"] == "relay-state损坏"
                      for a in st16["alarms_new"])
              and not st16["packets_new"]
              and (td / "state-corrupt" / "relay-state.json").read_text(
                  encoding="utf-8") == "{bad state")
        # 16b 条件6小修：state 损坏时账本口径照实——账本完好报已启用，
        # 不误报未启用；无账本报未启用；账本亦坏报 ledger_corrupt
        check("state损坏但账本已启用不误报未启用",
              st16["ledger_enabled"] is True
              and st16["ledger_corrupt"] is False
              and "已启用" in st16["ledger_note"]
              and "relay-state 损坏" in st16["ledger_note"]
              and "未启用" not in st16["ledger_note"].replace(
                  "不误报账本未启用", ""))
        ledger.unlink()
        (td / "state-corrupt3").mkdir()
        (td / "state-corrupt3" / "relay-state.json").write_text(
            "{bad state", encoding="utf-8")
        code, st16c = run("2026-12-19T14:13:00+08:00", state="state-corrupt3")
        check("state损坏且无账本如实报未启用",
              code == 1 and st16c["state_corrupt"] is True
              and st16c["ledger_enabled"] is False
              and st16c["ledger_corrupt"] is False
              and "未启用" in st16c["ledger_note"])
        ledger.write_text("{bad ledger", encoding="utf-8")
        (td / "state-corrupt4").mkdir()
        (td / "state-corrupt4" / "relay-state.json").write_text(
            "{bad state", encoding="utf-8")
        code, st16d = run("2026-12-19T14:14:00+08:00", state="state-corrupt4")
        check("state与账本双损坏双明标",
              code == 1 and st16d["state_corrupt"] is True
              and st16d["ledger_enabled"] is False
              and st16d["ledger_corrupt"] is True
              and {a["kind"] for a in st16d["alarms_new"]}
                  == {"relay-state损坏", "账本损坏"})
        (td / "state-corrupt2").mkdir()
        (td / "state-corrupt2" / "relay-state.json").write_text(
            json.dumps({"packets": []}), encoding="utf-8")
        code, st16b = run("2026-12-19T14:12:00+08:00", state="state-corrupt2")
        check("relay-state结构不对报警exit1",
              code == 1 and st16b["state_corrupt"] is True
              and not st16b["packets_new"])
        # 17 家族/额度预检：家族缺失/额度未知不发包明标阻塞
        # (16b 后账本为坏夹具, 本节 write_ledger 覆盖恢复)
        write_ledger([item("P1", "待派", 负责家族="", 审查家族="",
                           巡检时间="2026-12-19T14:20:00+08:00")])
        code, st17 = run("2026-12-19T14:20:00+08:00", state="state-pq1")
        check("预检家族缺失不发包明标阻塞",
              not st17["packets_new"]
              and [b["id"] for b in st17["precheck_blocked"]] == ["P1"]
              and any(a["kind"] == "家族/额度预检阻塞"
                      for a in st17["alarms_new"]))
        write_ledger([item("P2", "待派", 审查通道="kimi",
                           巡检时间="2026-12-19T14:25:00+08:00")])
        code, st17b = run("2026-12-19T14:25:00+08:00", state="state-pq2")
        check("预检额度未知不发包明标阻塞",
              not st17b["packets_new"]
              and [b["id"] for b in st17b["precheck_blocked"]] == ["P2"])
        write_ledger([item("P3", "待派", 审查席="工部",
                           巡检时间="2026-12-19T14:30:00+08:00")])
        code, st17c = run("2026-12-19T14:30:00+08:00", state="state-pq3")
        check("预检同席不发包明标阻塞",
              not st17c["packets_new"]
              and [b["id"] for b in st17c["precheck_blocked"]] == ["P3"])
    failed = [n for n, ok in checks if not ok]
    print(f"selftest {len(checks) - len(failed)}/{len(checks)} PASS")
    return 1 if failed else 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger", default=str(ROOT / "backend/data/commitments.json"))
    p.add_argument("--workers", default=str(ROOT / "backend/data/workers-live.json"))
    p.add_argument("--watchdog-status",
                   default=str(ROOT / "backend/data/watchdog-status.json"))
    p.add_argument("--state-dir", default=str(ROOT / "backend/data"))
    p.add_argument("--quota-live",
                   default=str(ROOT / "backend/data/quota-live.json"))
    p.add_argument("--now", help="演练时刻 ISO（输出明标）")
    p.add_argument("--selftest", action="store_true")
    common = argparse.ArgumentParser(add_help=False)
    for flag in ("--ledger", "--workers", "--watchdog-status", "--state-dir",
                 "--quota-live", "--now"):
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
