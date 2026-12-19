#!/usr/bin/env python3
"""日志轮转 + health 聚合 (2026-12-15 低风险升级)。

轮转: collector-watch.log / watchdog-daemon.log / context-worker.log /
watchdog-log.jsonl / context-log.jsonl 超上限才轮转 (copytruncate:
先复制到 .1 并顺移 .2/.3, 再原地截断; 常驻进程持有的 append fd 不断,
不删近期——截断前内容完整保存在 .1)。messages.jsonl / cost-ledger.jsonl
是数据账本, 永不轮转。
聚合: health-live.json 一份看全——各线年龄/触发线/最近失败/一句话结论。
用法: health.py [--rotate] [--show]  (聚合写入由 watchdog 每轮调用 write_health)
"""
import argparse, json, math, os, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import snapshot_guard  # noqa: E402

HERE = Path(__file__).resolve().parent
HEALTH = HERE / "health-live.json"
# 日志 -> 上限字节 (超了才轮转, 保留 3 代)
LOG_CAPS = {"collector-watch.log": 512 * 1024,
            "watchdog-daemon.log": 512 * 1024,
            "context-worker.log": 512 * 1024,
            "watchdog-log.jsonl": 1024 * 1024,
            "context-log.jsonl": 512 * 1024,
            "sse-server.log": 512 * 1024}
KEEP_GENS = 3
LINE_FILES = {"collector": "sessions-live.json", "quota": "quota-live.json",
              "orca": "orca-live.json", "infra": "console-infra.json",
              "cost": "cost-live.json", "context": "context-live.json",
              "queue": "messages.jsonl", "backup": "backup-status.json"}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def rotate_one(path, cap, keep=KEEP_GENS):
    """超 cap 才 copytruncate 轮转。返回动作 dict (未超返回 rotated=False)。"""
    path = Path(path)
    try:
        size = path.stat().st_size
    except Exception:
        return {"log": path.name, "rotated": False, "bytes": None}
    if size <= cap:
        return {"log": path.name, "rotated": False, "bytes": size, "capBytes": cap}
    # 顺移旧代: .2->.3, .1->.2 (最老一代 .3 被覆盖, 那已是三代前的内容)
    for gen in range(keep - 1, 0, -1):
        src = Path(f"{path}.{gen}")
        if src.exists():
            os.replace(src, Path(f"{path}.{gen + 1}"))
    shutil.copyfile(path, Path(f"{path}.1"))  # 先完整复制, 成功后才截断
    with open(path, "r+") as f:  # 原地截断, 不换 inode, 常驻 append fd 继续可用
        f.truncate(0)
    return {"log": path.name, "rotated": True, "bytesBefore": size,
            "capBytes": cap, "keptGenerations": keep,
            "note": "copytruncate: 截断前内容在 .1, 近期不删"}


def rotate_logs(base=HERE, caps=None):
    base = Path(base)
    return [rotate_one(base / name, cap) for name, cap in (caps or LOG_CAPS).items()]


def log_sizes(base=HERE):
    out = {}
    for name, cap in LOG_CAPS.items():
        p = Path(base) / name
        out[name] = {"bytes": p.stat().st_size if p.exists() else None, "capBytes": cap}
    return out


def last_failures(base=HERE, tail=400):
    """从 watchdog-log.jsonl 尾部读各线最近一次失败 (daemon 重启也不丢)。"""
    p = Path(base) / "watchdog-log.jsonl"
    out = {}
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-tail:]
    except Exception:
        return out
    for ln in lines:
        try:
            ev = json.loads(ln)
        except Exception:
            continue
        line = ev.get("line")
        if not line:
            continue
        if ev.get("event") == "heal" and ev.get("ok") is False:
            out[line] = {"at": ev.get("ts"), "err": (ev.get("err") or "")[:200]}
        elif ev.get("event") in ("recovered",) or (ev.get("event") == "heal" and ev.get("ok")):
            out.pop(line, None)  # 已恢复的旧失败不再报
    return out


GOAL_RECORD_STALE_SEC = 180  # 巡检 30s 一轮; 超 6 轮未更新按未知, 不装活
GOAL_UNCONFIRMED_LIMIT_SEC = 300  # 发起启动后 5 分钟仍无真实回执, 升级受阻
# 只有真实开工/成果回执计开工; dispatched/selected/inspected 等
# 「被选中/查过状态」不算开工 (刑部封驳 1)。
GOAL_RECEIPT_STARTED_KINDS = frozenset({"started", "result"})
_GOAL_ERROR_LABELS = {"disabled": "目标自动执行未启用",
                      "configuration_unavailable": "目标自动执行配置不可用",
                      "launch_error": "目标自动执行启动异常"}
_GOAL_RUNNING_STATES = frozenset({"worker_running", "worker_spawned",
                                  "worker_spawned_after_error"})


def _is_nonneg_number(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and v >= 0)


def _unconfirmed_sec(detail):
    """开工未确认时长: (秒数或 None, 供给是否异常)。

    detail 可带 unconfirmedSec (秒) 或 unconfirmedSince (epoch 秒)。
    都缺失 -> (None, False) 时长未知, 明标不装; 带了但不可读/为负/
    在未来 -> (None, True) 供给异常。
    """
    if "unconfirmedSec" in detail:
        v = detail.get("unconfirmedSec")
        return (v, False) if _is_nonneg_number(v) else (None, True)
    if "unconfirmedSince" in detail:
        v = detail.get("unconfirmedSince")
        if not _is_nonneg_number(v):
            return None, True
        dur = time.time() - v
        return (dur, False) if dur >= 0 else (None, True)
    return None, False


def collect_goal_autorun_supply(ledger_path=None, config_path=None):
    """detail 真供给采集 (第二阶段条件2): 每轮实读承诺账本与唤醒配置,
    不造数。返回 (wakeup枚举或None, detail dict)。
    - 唤醒配置 env 未设 -> wakeup="disabled"、configuredGoals=0 (未登记,
      如实受阻, 不冒充已启用); 配置设了但读不了/形状不对 ->
      "configuration_unavailable" 且 configuredGoals 缺失(未知不编数);
      配置可读 -> wakeup=None 交调用方(真 worker 状态只有 watchdog 的
      wake_from_watchdog 知道, 本函数不冒充 worker_running)。
    - hasApprovedTask: 账本可读时, 有非终态、带授权来源、非待批准的
      承诺为 True, 无为 False; 账本缺失/不可读 -> 缺失(未知, 三态)。
    - awaitingApproval: 账本有待批准项为 True。
    - recordAgeSec: 本轮刚实读生成, 记实际采集耗时(≈0), 不是账本年龄。
    - 无真实开工回执就不带 taskId/attemptId/receipt, 开工未确认如实。
    """
    t0 = time.time()
    cfg = config_path if config_path is not None else os.environ.get(
        "CONSOLE_GOAL_AUTORUN_CONFIG")
    wakeup, configured = None, None
    if not cfg:
        wakeup, configured = "disabled", 0
    else:
        try:
            doc = json.loads(Path(cfg).read_text(encoding="utf-8"))
            goals = doc.get("goals") if isinstance(doc, dict) else None
            if not isinstance(goals, list):
                raise ValueError("goals 非列表")
            configured = len(goals)
        except Exception:
            wakeup = "configuration_unavailable"
    detail = {}
    if configured is not None:
        detail["configuredGoals"] = configured
    candidates = []
    if ledger_path:
        candidates.append(Path(ledger_path))
    elif os.environ.get("CONSOLE_COMMITMENTS"):
        candidates.append(Path(os.environ["CONSOLE_COMMITMENTS"]))
    else:
        candidates.append(HERE.parent / "data" / "commitments.json")
        candidates.append(Path.home() / "workspace" / "console-cloud-latest"
                          / "backend" / "data" / "commitments.json")
    items = None
    for cand in candidates:
        try:
            doc = json.loads(cand.read_text(encoding="utf-8"))
            rows = doc.get("commitments") if isinstance(doc, dict) else doc
            if isinstance(rows, list):
                items = rows
                break
        except Exception:
            continue
    if items is not None:
        active = {"待派", "在跑", "待审", "封驳返工", "阻塞"}
        detail["hasApprovedTask"] = any(
            isinstance(r, dict) and r.get("状态") in active
            and str(r.get("授权来源") or "").strip()
            and r.get("待批准") is not True for r in items)
        detail["awaitingApproval"] = any(
            isinstance(r, dict) and r.get("待批准") is True for r in items)
    detail["recordAgeSec"] = round(max(0.0, time.time() - t0), 3)
    return wakeup, detail


def _assess_goal_autorun_python(status):
    """目标自动执行能力 (Python 原判定, 仅 HEALTH_RUST=0 回滚用;
    生产判定归 Rust 单判定), 与基础 lines 健康独立。

    输入: status["goalWakeup"] 枚举 + status["goalAutorunDetail"]
    {hasApprovedTask, awaitingApproval, configuredGoals, recordAgeSec,
     taskId, attemptId, unconfirmedSec|unconfirmedSince,
     receipt{taskId,attemptId,kind}}。
    进程存在/被选中/查过状态都不算开工; 只有绑定同一任务同一尝试、
    kind 在白名单内的真实回执才 startedConfirmed=True, 且回执只在
    worker_running/spawned 类状态下计 result_received, 不掩盖
    未启用/配置不可用/启动异常。hasApprovedTask 三态: True/False/未知
    (None), 供给缺失不得默认无任务。记录年龄不可读/为负/过期一律
    未知, 不装新鲜。真无获准任务/正常等审批不报故障; 等审批与
    启动/配置异常并列。开工未确认带时长, 超阈值升级 blocked。
    """
    wakeup = status.get("goalWakeup")
    detail = status.get("goalAutorunDetail")
    detail = detail if isinstance(detail, dict) else {}
    raw_task = detail.get("hasApprovedTask")
    has_task = raw_task if isinstance(raw_task, bool) else None  # 三态
    awaiting = detail.get("awaitingApproval") is True
    age = detail.get("recordAgeSec")
    unconfirmed_sec, unconfirmed_bad = _unconfirmed_sec(detail)
    receipt = detail.get("receipt")
    receipt = receipt if isinstance(receipt, dict) else {}
    receipt_kind = receipt.get("kind") if isinstance(receipt.get("kind"), str) else None
    ids_match = bool(receipt.get("taskId")) and receipt.get("taskId") == detail.get("taskId") \
        and bool(receipt.get("attemptId")) and receipt.get("attemptId") == detail.get("attemptId")
    receipt_started = ids_match and receipt_kind in GOAL_RECEIPT_STARTED_KINDS
    out = {"wakeup": wakeup if isinstance(wakeup, str) else None,
           "hasApprovedTask": has_task, "blocked": False,
           "startedConfirmed": False, "recordAgeSec": age,
           "receiptKind": receipt_kind,
           "unconfirmedSec": unconfirmed_sec,
           "unconfirmedOverdue": bool(unconfirmed_sec is not None
                                      and unconfirmed_sec > GOAL_UNCONFIRMED_LIMIT_SEC)}
    task_word = {True: "有获准任务", False: "无获准任务",
                 None: "是否有获准任务未知"}[has_task]
    # 受阻口径: 有任务或任务未知都不得装通畅; 明确无任务才不报故障。
    blocked_unless_no_task = has_task is not False

    def receipt_note():
        if receipt_started:
            return "曾收到同一任务同一尝试的真实回执"
        if ids_match:
            return "任务已被选中/查过状态, 开工未确认"
        if receipt:
            return "回执与当前任务/尝试不匹配, 开工未确认"
        return None

    def finish(state, label, blocked, started=False):
        note = receipt_note()
        notes = [note] if note and "真实回执" not in label else []
        if awaiting and "等审批" not in label:
            notes.append("另有事项等审批")
        if notes:
            label = label + " (" + "; ".join(notes) + ")"
        out.update(state=state, label=label, blocked=blocked,
                   startedConfirmed=started)
        return out

    # 缺记录: 枚举缺失/非字符串
    if not isinstance(wakeup, str) or not wakeup:
        return finish("unknown",
                      f"目标唤醒缺记录, {task_word}, 目标自动执行状态未知",
                      blocked_unless_no_task)
    # 记录年龄不可读/异常/过期: 未知, 不装新鲜 (封驳 4); 唤醒枚举信息并列不丢
    wakeup_word = _GOAL_ERROR_LABELS.get(
        wakeup, "目标唤醒进程存在" if wakeup in _GOAL_RUNNING_STATES
        else f"目标唤醒状态未知({wakeup})")
    if not _is_nonneg_number(age):
        return finish("unknown",
                      f"{wakeup_word}, 但记录年龄未知/异常, {task_word}, "
                      f"目标自动执行状态未知",
                      blocked_unless_no_task)
    if age > GOAL_RECORD_STALE_SEC:
        return finish("unknown",
                      f"{wakeup_word}, 但记录过期({int(age)}s), {task_word}, 状态未知",
                      blocked_unless_no_task)

    configured = detail.get("configuredGoals")
    configured_valid = type(configured) is int and configured >= 0
    unregistered = has_task is True and configured_valid and configured == 0
    # 刑部部署前条件3: 配置内目标数缺失/异常不得静默按已登记处理
    configured_bad = has_task is True and not configured_valid

    # 未启用/配置不可用/启动异常: 回执与等审批只并列, 不掩盖 (条件 5/8)
    if wakeup in _GOAL_ERROR_LABELS:
        base = _GOAL_ERROR_LABELS[wakeup]
        if has_task is None:
            return finish("unknown",
                          f"{base}, 是否有获准任务未知, 目标自动执行状态未知",
                          True)
        if has_task is False and awaiting:
            return finish("unknown",
                          f"{base}, 供给矛盾: 称无获准任务却在等审批, 状态未知",
                          True)
        if has_task is False:
            return finish("no_approved_task", f"{base}, 且无获准任务", False)
        extra = (", 且有获准任务但未登记/配置内无目标" if unregistered
                 else ", 且配置内目标数未知/异常" if configured_bad else "")
        return finish(wakeup, f"{base}{extra}, 有获准任务无法推进", True)

    # 进程存在/已发起启动类
    if wakeup in _GOAL_RUNNING_STATES:
        if receipt_started:
            contra = []
            if has_task is False:
                contra.append("称无获准任务却有回执")
            if unregistered:
                contra.append("配置内无目标")
            if configured_bad:
                contra.append("配置内目标数未知/异常")
            if receipt_kind == "started":
                state, head = "started_confirmed", "已确认开工 (同一任务同一尝试真实回执)"
            else:
                state, head = "result_received", "已收到同一任务同一尝试的真实回执"
            if contra:
                return finish(state, head + ", 但供给矛盾待核: " + "; ".join(contra),
                              True, started=True)
            return finish(state, head, False, started=True)
        if has_task is False and awaiting:
            return finish("unknown",
                          "供给矛盾: 称无获准任务却在等审批, 状态未知", True)
        if has_task is False:
            return finish("no_approved_task", "目标唤醒进程存在, 无获准任务", False)
        if unregistered:
            return finish("goal_not_configured",
                          "有获准任务但未登记/配置内无目标, 无法推进", True)
        if configured_bad:
            head = "等审批, 但" if awaiting else ""
            return finish("unknown",
                          f"{head}有获准任务但配置内目标数未知/异常, 状态未知", True)
        if awaiting:
            if unconfirmed_bad:
                return finish("unknown",
                              "等审批, 但开工未确认时长供给异常, 状态未知", True)
            if unconfirmed_sec is not None and unconfirmed_sec > GOAL_UNCONFIRMED_LIMIT_SEC:
                return finish("awaiting_approval",
                              f"等审批, 但开工未确认已超阈值({int(unconfirmed_sec)}s"
                              f">{GOAL_UNCONFIRMED_LIMIT_SEC}s), 疑似停工", True)
            label = "等审批, 正常等待"
            if has_task is None:
                label += " (是否有获准任务未知)"
            return finish("awaiting_approval", label, False)
        if has_task is None:
            return finish("unknown",
                          "是否有获准任务未知, 目标自动执行状态未知", True)
        # 有获准任务, 进程在但开工未确认: 带时长, 超阈值升级 (条件 7)
        spawned = wakeup != "worker_running"
        head = "已发起启动" if spawned else "目标唤醒进程存在"
        if wakeup == "worker_spawned_after_error":
            head = "出错后再次发起启动"
        if unconfirmed_bad:
            return finish("unknown",
                          f"{head}, 开工未确认且未确认时长供给异常, 状态未知", True)
        if unconfirmed_sec is None:
            return finish("spawned_unconfirmed" if spawned else "running_unconfirmed",
                          f"{head}, 开工未确认 (未确认时长未知)", False)
        if unconfirmed_sec > GOAL_UNCONFIRMED_LIMIT_SEC:
            return finish("spawned_unconfirmed" if spawned else "running_unconfirmed",
                          f"{head}, 开工未确认已超阈值({int(unconfirmed_sec)}s"
                          f">{GOAL_UNCONFIRMED_LIMIT_SEC}s), 疑似停工", True)
        return finish("spawned_unconfirmed" if spawned else "running_unconfirmed",
                      f"{head}, 开工未确认 ({int(unconfirmed_sec)}s)", False)

    # 未知枚举: 未知, 不装通畅
    return finish("unknown",
                  f"目标唤醒状态未知({wakeup}), {task_word}",
                  blocked_unless_no_task)


# ---- Rust health 单判定 (2026-12-19 下一批D: 双判定过渡结束) ----
# 生产判定唯一来源 = Rust health 子命令 (assess_full)。Python 只做
# 薄壳: 事实提取 (三态/回执绑定/未确认时长归一, 见 _goal_facts) +
# 组装参数 + 拼输出字段, 不再算第二份判定、不再保守合并。
# health-json 子命令仍不挂生产 (仅对照/候选)。
# HEALTH_RUST=0 回滚为纯 Python 原判定 (_assess_goal_autorun_python
# 仅供回滚), 是降级运行非等价状态, 只许限时应急并明标
# engine=python + degraded, 不得报等价, 恢复后切回。
# 默认开时组装扩展参调
# console-core health <w:<wakeup>|none> <age|none> [yes|no|unknown]
# [started0|1] [unconfirmed|none] [awaiting0|1] [configured|-1]
# [receipt_kind|none] [unconfirmed_bad0|1] [receipt_note0..3]
# (wakeup 带 w: 前缀与缺失哨兵 none 区分, 字面 "none" 枚举不碰撞;
# age/unconfirmed 支持浮点; receipt_note 0无 1真实回执 2已选中查过
# 3不匹配), 超时 2s。Rust 不可用 (二进制缺失/超时/畸形/rc 异常)
# 一律 fail-closed: state=unknown、blocked=True、
# startedConfirmed=False、engine=rust-fail-closed + rustError 明标,
# 绝不回落 Python 造绿 (回滚只许显式 HEALTH_RUST=0 并明标降级)。
HEALTH_RUST_TIMEOUT_SEC = 2


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (HERE.parent / "core-rust" / "target" / "release"
            / "console-core")


def _goal_facts(status):
    """薄壳事实提取: 只归一供给事实, 不做判定 (判定归 Rust 单判定;
    回滚 Python 原判定自带同口径推导, 矩阵对照保证两路事实一致)。"""
    wakeup = status.get("goalWakeup")
    detail = status.get("goalAutorunDetail")
    detail = detail if isinstance(detail, dict) else {}
    raw_task = detail.get("hasApprovedTask")
    has_task = raw_task if isinstance(raw_task, bool) else None
    unconfirmed_sec, unconfirmed_bad = _unconfirmed_sec(detail)
    receipt = detail.get("receipt")
    receipt = receipt if isinstance(receipt, dict) else {}
    receipt_kind = receipt.get("kind") if isinstance(receipt.get("kind"), str) else None
    ids_match = bool(receipt.get("taskId")) and receipt.get("taskId") == detail.get("taskId") \
        and bool(receipt.get("attemptId")) and receipt.get("attemptId") == detail.get("attemptId")
    receipt_started = ids_match and receipt_kind in GOAL_RECEIPT_STARTED_KINDS
    if receipt_started:
        receipt_note = 1
    elif ids_match:
        receipt_note = 2
    elif receipt:
        receipt_note = 3
    else:
        receipt_note = 0
    configured = detail.get("configuredGoals")
    return {
        "wakeup": wakeup if isinstance(wakeup, str) and wakeup else None,
        "has_task": has_task,
        "awaiting": detail.get("awaitingApproval") is True,
        "age": detail.get("recordAgeSec"),
        "unconfirmed_sec": unconfirmed_sec,
        "unconfirmed_bad": unconfirmed_bad,
        "receipt_kind": receipt_kind,
        "receipt_started": receipt_started,
        "receipt_note": receipt_note,
        # 判定只用 0 / >0 / 未知三态; 钳上限防超 i64 时 Rust rc=2
        # fail-closed 误伤 (configuredGoals=10**30 矩阵实测)。
        "configured_arg": (min(configured, 1000000)
                           if type(configured) is int and configured >= 0
                           else -1),
    }


def _goal_rust_args(status):
    """按扩展协议组装参数 (事实来自 _goal_facts)。"""
    f = _goal_facts(status)
    wakeup, has_task, awaiting, age = f["wakeup"], f["has_task"], f["awaiting"], f["age"]
    unconfirmed_sec, unconfirmed_bad = f["unconfirmed_sec"], f["unconfirmed_bad"]
    receipt_kind, receipt_started = f["receipt_kind"], f["receipt_started"]
    receipt_note, configured_arg = f["receipt_note"], f["configured_arg"]

    def num(v):
        return repr(v) if isinstance(v, float) else str(v)

    return [
        # w: 前缀区分字面枚举 "none" 与缺失哨兵 none (矩阵实测碰撞)
        f"w:{wakeup}" if wakeup else "none",
        num(age) if _is_nonneg_number(age) else "none",
        {True: "yes", False: "no", None: "unknown"}[has_task],
        "1" if receipt_started else "0",
        num(unconfirmed_sec) if unconfirmed_sec is not None else "none",
        "1" if awaiting else "0",
        str(configured_arg),
        receipt_kind if receipt_kind else "none",
        "1" if unconfirmed_bad else "0",
        str(receipt_note),
    ]


def _run_rust_health(status):
    """返回 (判定dict, None) 或 (None, rustError明标)。"""
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary_missing_or_not_executable: {binp}"
    try:
        proc = subprocess.run([str(binp), "health", *_goal_rust_args(status)],
                              capture_output=True, text=True,
                              timeout=HEALTH_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return None, f"timeout_{HEALTH_RUST_TIMEOUT_SEC}s"
    except OSError as e:
        return None, f"spawn_error: {e}"
    if proc.returncode not in (0, 1):  # 0 未受阻 / 1 受阻; 2 用法等皆不可用
        return None, f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]}"
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return None, f"malformed_output: {(proc.stdout or '').strip()[:200]}"
    if not isinstance(doc, dict) \
            or not isinstance(doc.get("state"), str) or not doc.get("state") \
            or type(doc.get("blocked")) is not bool \
            or not isinstance(doc.get("label"), str) \
            or type(doc.get("startedConfirmed")) is not bool:
        return None, f"malformed_output: {str(doc)[:200]}"
    return doc, None


def assess_goal_autorun(status):
    """目标自动执行判定: Rust 单判定, Python 薄壳 (见上方口径)。
    返回 dict 含 engine 字段: rust / rust-fail-closed (+rustError,
    二进制缺失等一律受阻不造绿) / python+degraded (HEALTH_RUST=0
    回滚纯 Python, 降级非等价明标)。"""
    status = status if isinstance(status, dict) else {}
    if os.environ.get("HEALTH_RUST", "").strip() == "0":
        py = _assess_goal_autorun_python(status)
        py["engine"] = "python"
        py["degraded"] = True
        py["label"] += " (HEALTH_RUST=0 回滚纯Python判定, 降级运行非等价)"
        return py
    f = _goal_facts(status)
    out = {"wakeup": f["wakeup"], "hasApprovedTask": f["has_task"],
           "recordAgeSec": f["age"], "receiptKind": f["receipt_kind"],
           "unconfirmedSec": f["unconfirmed_sec"],
           "unconfirmedOverdue": bool(
               f["unconfirmed_sec"] is not None
               and f["unconfirmed_sec"] > GOAL_UNCONFIRMED_LIMIT_SEC)}
    rust, err = _run_rust_health(status)
    if err:
        out.update(
            state="unknown", blocked=True, startedConfirmed=False,
            label=("Rust health 单判定不可用, fail-closed 按受阻处理, "
                   "目标自动执行状态未知 (回滚法: HEALTH_RUST=0 纯Python"
                   "降级非等价, 只许限时应急)"),
            engine="rust-fail-closed", rustError=err)
        return out
    out.update(state=rust["state"], blocked=rust["blocked"],
               label=rust["label"],
               startedConfirmed=rust["startedConfirmed"], engine="rust")
    return out


def build_health(status, base=HERE, rotation=None):
    """status = watchdog cycle() 的 status dict。产出 health-live 聚合 dict。"""
    base = Path(base)
    status = status if isinstance(status, dict) else {}
    failures = last_failures(base)
    lines = {}
    raw_lines = status.get("lines")
    for name, h in (raw_lines.items() if isinstance(raw_lines, dict) else []):
        h = h if isinstance(h, dict) else {}
        fname = LINE_FILES.get(name)
        fpath = base / fname if fname else None
        fail = failures.get(name)
        if h.get("lastError"):
            fail = {"at": h.get("lastHealAt"), "err": str(h["lastError"])[:200]}
        lines[name] = {
            "ok": bool(h.get("ok")),
            "file": fname,
            "fileBytes": fpath.stat().st_size if fpath and fpath.exists() else None,
            "ageSec": h.get("fileAgeSec", h.get("snapshotAgeSec")),
            "triggerSec": h.get("limitSec"),
            "fails": h.get("fails", 0),
            "state": h.get("state"),
            "backoffSec": h.get("backoffSec"),
            "restartBudget": h.get("restartBudget"),
            "fatalAt": h.get("fatalAt"),
            "heartbeatAt": h.get("heartbeatAt"),
            "heartbeatAgeSec": h.get("heartbeatAgeSec"),
            "fakeAlive": h.get("fakeAlive"),
            "lastHealAt": h.get("lastHealAt"),
            "lastHealOk": h.get("lastHealOk"),
            "lastFailure": fail,
        }
        if name == "queue":
            lines[name]["backlog"] = h.get("backlog")
            lines[name]["oldestAgeSec"] = h.get("oldestAgeSec")
        if name == "backup":
            lines[name]["snapshot"] = h.get("snapshot")
        if name == "sse":  # 无数据文件, 年龄=heartbeat 年龄; 细节全带上
            lines[name].update({
                "pid": h.get("pid"), "processAlive": h.get("processAlive"),
                "url": h.get("url"), "healthzOk": h.get("healthzOk"),
                "healthzErr": h.get("healthzErr"),
                "healthzLatencySec": h.get("healthzLatencySec"),
                "seq": h.get("seq"), "seqStuckSec": h.get("seqStuckSec"),
                "seqStuckLimitSec": h.get("seqStuckLimitSec"),
                "scanAgeSec": h.get("scanAgeSec"),
                "heartbeatOk": h.get("heartbeatOk"),
                "heartbeatSaw": h.get("heartbeatSaw"),
                "channels": h.get("channels"), "uptimeSec": h.get("uptimeSec"),
                "fakeReasons": h.get("fakeReasons"),
            })
    bad = [n for n, v in lines.items() if not v["ok"]]
    ages = [(v["ageSec"], n) for n, v in lines.items() if isinstance(v.get("ageSec"), (int, float))]
    oldest = max(ages) if ages else (None, None)
    if not lines:  # 无数据线: 状态未知, 不崩也不装通畅 (刑部附带发现顺带修)
        conclusion = "基础服务无数据线记录, 状态未知。"
    elif bad:
        def _detail(n):
            v = lines[n]
            if n == "sse":
                why = ",".join(v.get("fakeReasons") or []) or \
                    ("healthz 不通" if not v.get("healthzOk") else "进程不在")
                s = f"sse 异常({why}, pid={v.get('pid')}, seq={v.get('seq')})"
            else:
                s = f"{n} 年龄 {v['ageSec']}s/触发 {v['triggerSec']}s"
            if v.get("lastFailure"):
                s += f", 最近失败 {v['lastFailure']['at']}"
            return s
        detail = "; ".join(_detail(n) for n in bad)
        conclusion = f"{len(bad)} 线异常: {detail}。watchdog 退避自愈中, 细节看 lines。"
    else:
        # 只说「基础 N 线」, 不说「全部通畅」: 目标自动执行是独立一项,
        # 截断/扫读不得误读成全通 (刑部条件 6 的措辞部分; 入口消费者
        # 是否呈现 goalAutorun 仍须部署前另行证明, 本副本未证)。
        conclusion = (f"基础 {len(lines)} 线通畅; 最旧数据 {oldest[1]} {oldest[0]}s"
                      f" (触发线 {lines[oldest[1]]['triggerSec']}s), 无积压。")
    # detail 真供给: status 未带 goalWakeup/goalAutorunDetail 时当场实读
    # 账本+配置补齐 (生产 watchdog 旧副本不带字段曾恒 unknown); status
    # 已带真值则不覆盖, 采集只补缺失项, 不造绿。
    if not isinstance(status.get("goalWakeup"), str) \
            or not isinstance(status.get("goalAutorunDetail"), dict):
        _wakeup, _detail = collect_goal_autorun_supply()
        status = dict(status)
        if not isinstance(status.get("goalWakeup"), str) and _wakeup:
            status["goalWakeup"] = _wakeup
        if not isinstance(status.get("goalAutorunDetail"), dict):
            status["goalAutorunDetail"] = _detail
    goal_autorun = assess_goal_autorun(status)
    if goal_autorun["blocked"]:
        conclusion = (f"基础服务{'通畅' if lines and not bad else '有异常/未知'}, "
                      f"但目标自动执行受阻: {goal_autorun['label']}。"
                      f"基础结论: {conclusion}")
    else:
        conclusion = f"{conclusion} 目标自动执行: {goal_autorun['label']}。"
    base_ok = bool(lines) and not bad
    health = {"schema": "console-health/v1", "at": now_iso(), "ok": base_ok,
            "baseOk": base_ok, "goalAutorun": goal_autorun,
            "conclusion": conclusion, "lines": lines,
            "logs": log_sizes(base),
            "rotation": [r for r in (rotation or []) if r.get("rotated")],
            "note": "ageSec=数据文件年龄, triggerSec=半衰期触发线 (超了 watchdog 立刻重刷); "
                    "日志超上限 copytruncate 轮转保留 3 代, messages/cost-ledger 不轮转。"}
    # 心跳: collector 线 heartbeatAt (watchdog 状态机带入) 优先, 无则生成时刻
    _raw = status.get("lines")
    _col = _raw.get("collector") if isinstance(_raw, dict) else None
    _hb = _col.get("heartbeatAt") if isinstance(_col, dict) else None
    snapshot_guard.stamp(health, "health-live", base, heartbeat_at=_hb)
    return health


def write_health(status, base=HERE, rotation=None):
    health = build_health(status, base, rotation)
    tmp = Path(base) / "health-live.json.tmp"
    tmp.write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, Path(base) / "health-live.json")
    return health


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rotate", action="store_true")
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    if a.rotate:
        print(json.dumps({"rotation": rotate_logs(), "logs": log_sizes()},
                         ensure_ascii=False, indent=1))
        return 0
    if HEALTH.exists():
        print(HEALTH.read_text(encoding="utf-8"))
        return 0
    print(json.dumps({"ok": False, "note": "health-live.json 尚未生成, watchdog 跑一轮即有"},
                     ensure_ascii=False))
    return 1


if __name__ == "__main__":
    sys.exit(main())
