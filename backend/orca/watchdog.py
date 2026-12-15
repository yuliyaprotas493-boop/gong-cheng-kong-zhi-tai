#!/usr/bin/env python3
"""控制台线路巡检自愈 (2026-12-14 用户令: 线路一直通畅, 断了自动重连)。

巡检线 (每 30s 一轮; 2026-12-15 触发线提前到半衰期, 数据年龄锯齿减半):
  collector  常驻进程活着 且 sessions-live.json 年龄 <90s; 死/僵 -> 重启常驻
  quota      quota-live.json 年龄 <300s (原 600); 过期 -> refresh.py 全刷(含 orca+接线清单)
  orca       orca-live.json 年龄 <150s (原 300); 过期 -> refresh_orca.py 只读直读
  infra      console-infra.json 年龄 <300s (原 600); 过期 -> toolkit/console_wire.py
  cost       cost-live.json 年龄 <300s (原 600); 过期 -> cost_refresh.py (含 token 真账采集)
  queue      messages.jsonl 无积压超 60s 的可路由免费成员消息; 有 -> queue_bridge.py
  context    context-live.json 年龄 <90s; 过期 -> context_guard.py --once
             (真上下文水位+过线自动压缩/审批卡/归档, 压缩派 worker 不阻塞巡检)
  backup     最新快照年龄 <3600s; 过期 -> backup.py --once (小时快照, 24h+7d 保留)
每轮顺带: 日志超上限轮转 (health.rotate_logs, copytruncate 不删近期) +
  health-live.json 聚合 (各线年龄/最近失败/一句话结论)。
自愈退避: 同线连续失败重试间隔 30->60->120->240->480->600s 封顶, 成功清零。
状态机 (2026-12-15 借 Supervisor 机制, BSD 许可, 只借状态机不复制代码): 每线 RUNNING/BACKOFF/HEALING/FATAL,
  状态落 watchdog-state.json 跨重启不丢; 连续自愈失败达重启预算 5 次进 FATAL,
  不再自动拉起, 写 pending-decisions.json 待我定; 外部修好 (检查转 ok) 自动
  回 RUNNING 并销待我定项; 手动清 FATAL: watchdog.py --reset-line <line>。
心跳判假活: collector 进程在但 sessions 心跳 (文件 mtime) 超 90s = 假活判异常,
  状态里带 heartbeatAt/heartbeatAgeSec/processAlive/processCpuTimeSec。
快照防过期: watchdog-status.json 盖 seq/generated_at/collector_heartbeat_at
  (snapshot_guard), 旧 seq 消费端拒收。
落盘: watchdog-status.json + health-live.json (每轮原子写) + watchdog-log.jsonl (只记事件)。
单实例: pidfile + cmdline 核对。只读凭据不碰; queue 只放行免费成员(桥默认口径)。
用法:
  watchdog.py --once            # 巡检一轮+自愈, 打印状态 JSON, 全通退出 0
  watchdog.py --watch [秒]      # 常驻巡检(默认 30)
  watchdog.py --ensure          # 常驻不在就拉起, 在就报 pid
  watchdog.py --stop            # 停常驻
  watchdog.py --status          # 只读状态文件
"""
import argparse, json, os, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
REFRESH = HERE / "refresh.py"
REFRESH_ORCA = HERE / "refresh_orca.py"
REFRESH_COST = HERE / "cost_refresh.py"
CONTEXT_GUARD = HERE / "context_guard.py"
BACKUP_PY = HERE / "backup.py"
BACKUP_STATUS = DATA / "backup-status.json"
sys.path.insert(0, str(HERE))
import health as health_mod  # noqa: E402  日志轮转 + health-live 聚合
import snapshot_guard  # noqa: E402  快照 seq/心跳盖章 + 旧 seq 拒收校验
CONSOLE_WIRE = Path(os.environ.get("CONSOLE_WIRE_PY", BACKEND / "toolkit/console_wire.py"))
QUEUE_BRIDGE = Path(os.environ.get("QUEUE_BRIDGE_PY", BACKEND / "crewvela/queue_bridge.py"))
SESSIONS = DATA / "sessions-live.json"
QUOTA = DATA / "quota-live.json"
ORCA = DATA / "orca-live.json"
INFRA = DATA / "console-infra.json"
COST = DATA / "cost-live.json"
CONTEXT = DATA / "context-live.json"
QUEUE = DATA / "messages.jsonl"
STATUS = DATA / "watchdog-status.json"
STATE_FILE = DATA / "watchdog-state.json"
PENDING_FILE = DATA / "pending-decisions.json"
MAX_RESTARTS = 5  # 重启预算: 连续自愈失败达此数进 FATAL (Supervisor startretries)
LOG = DATA / "watchdog-log.jsonl"
PIDFILE = DATA / ".watchdog.pid"
COLLECTOR_PIDFILE = DATA / ".collector-watch.pid"

# 线 -> (文件, 触发秒): 2026-12-15 半衰期触发 (600->300, 300->150), 年龄锯齿减半
FILE_LINES = {"quota": (QUOTA, 300), "orca": (ORCA, 150), "infra": (INFRA, 300), "cost": (COST, 300),
              "context": (CONTEXT, 90)}
BACKUP_LIMIT_SEC = 3600
FREE_ROUTABLE = {"opencode-free", "gemini", "gemini-lite"}

state = {}  # line -> 状态机记录 (落 watchdog-state.json, 跨重启不丢)
_state_loaded = False


def backoff_for(fails):
    return min(30 * 2 ** max(0, fails - 1), 600)


def new_line_state():
    return {"state": "RUNNING", "fails": 0, "nextRetryAt": 0, "backoffSec": 0,
            "restartBudget": MAX_RESTARTS, "lastHealAt": None, "lastHealOk": None,
            "lastHealSec": None, "lastFailAt": None, "lastError": None,
            "fatalAt": None, "heartbeatAt": None}


def load_state():
    global _state_loaded
    if _state_loaded:
        return state
    _state_loaded = True
    try:
        saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        for line, st in (saved.get("lines") or {}).items():
            merged = new_line_state()
            merged.update({k: v for k, v in st.items() if k in merged})
            state[line] = merged
    except Exception:
        pass
    return state


def save_state():
    try:
        tmp = Path(str(STATE_FILE) + ".tmp")
        tmp.write_text(json.dumps({"schema": "console-watchdog-state/v1",
                                   "at": now_iso(), "lines": state},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass  # 状态落盘失败不拖垮巡检


def _pending_items():
    try:
        d = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        return d.get("items") or []
    except Exception:
        return []


def _write_pending(items):
    tmp = Path(str(PENDING_FILE) + ".tmp")
    tmp.write_text(json.dumps({"schema": "pending-decisions/v1", "at": now_iso(),
                               "items": items}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, PENDING_FILE)


def pending_add_fatal(line, st):
    """进 FATAL 写待我定 (同线同 fatalAt 只写一条)。"""
    items = _pending_items()
    iid = f"watchdog-fatal-{line}-{st.get('fatalAt')}"
    if any(i.get("id") == iid for i in items):
        return
    items.append({"id": iid, "kind": "watchdog-fatal", "line": line,
                  "title": f"{line} 线自愈连续失败 {st['fails']} 次达重启预算, 已进 FATAL 停自动拉起",
                  "detail": f"最近错误: {st.get('lastError')}; 手动修好后跑 "
                            f"watchdog.py --reset-line {line} 恢复自愈, "
                            "或外部修好后检查转 ok 会自动销项。",
                  "created_at": now_iso(), "status": "pending"})
    _write_pending(items)


def pending_resolve_fatal(line, how):
    items = _pending_items()
    changed = False
    for i in items:
        if i.get("kind") == "watchdog-fatal" and i.get("line") == line \
                and i.get("status") == "pending":
            i["status"] = "resolved"
            i["resolved_at"] = now_iso()
            i["resolved_by"] = how
            changed = True
    if changed:
        _write_pending(items)


def apply_check(st, ok, heartbeat_at=None, now=None):
    """检查结果进状态机。返回是否刚从 FATAL/失败恢复。"""
    now = now or time.time()
    if heartbeat_at:
        st["heartbeatAt"] = heartbeat_at
    if ok:
        recovered = st["fails"] > 0 or st["state"] == "FATAL"
        st.update(state="RUNNING", fails=0, nextRetryAt=0, backoffSec=0,
                  fatalAt=None)
        return recovered
    if st["state"] == "FATAL":
        return False
    st["state"] = "BACKOFF" if now < st.get("nextRetryAt", 0) else "HEALING"
    return False


def apply_heal(st, ok, err="", sec=None, now=None):
    """自愈结果进状态机: 成功回 RUNNING; 失败退避递增, 达预算进 FATAL。"""
    now = now or time.time()
    st["lastHealAt"], st["lastHealOk"], st["lastHealSec"] = now_iso(), ok, sec
    if ok:
        st.update(state="RUNNING", fails=0, nextRetryAt=0, backoffSec=0,
                  fatalAt=None)
        return st["state"]
    st["fails"] += 1
    st["lastError"] = err
    st["lastFailAt"] = now_iso()
    st["backoffSec"] = backoff_for(st["fails"])
    st["nextRetryAt"] = now + st["backoffSec"]
    if st["fails"] >= st.get("restartBudget", MAX_RESTARTS):
        st["state"] = "FATAL"
        st["fatalAt"] = now_iso()
    else:
        st["state"] = "BACKOFF"
    return st["state"]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def log_event(ev):
    ev = {"ts": now_iso(), **ev}
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return ev


def age_sec(p):
    try:
        return round(time.time() - p.stat().st_mtime, 1)
    except Exception:
        return None


def pid_alive(pid, *needles):
    try:
        cmd = Path(f"/proc/{int(pid)}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        return all(n in cmd for n in needles)
    except Exception:
        return False


def collector_pid():
    try:
        pid = int(COLLECTOR_PIDFILE.read_text().strip())
        return pid if pid_alive(pid, "collector.py", "--watch") else None
    except Exception:
        return None


def run(cmd, timeout=240):
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, round(time.time() - t0, 2), (r.stderr or r.stdout or "").strip()[-300:]
    except Exception as e:
        return False, round(time.time() - t0, 2), str(e)[:300]


def queue_backlog():
    """积压>60s 且可路由到免费成员的未投递消息数; 自测/无路由行不算断线。"""
    n, oldest = 0, None
    try:
        lines = QUEUE.read_text(encoding="utf-8").splitlines()
    except Exception:
        return 0, None
    replied = set()
    msgs = []
    for ln in lines:
        try:
            m = json.loads(ln)
        except Exception:
            continue
        msgs.append(m)
        if m.get("reply_to"):
            replied.add(m["reply_to"])
    for m in msgs:
        if m.get("delivered") or m.get("id") in replied:
            continue
        text = (m.get("text") or "").lower()
        to = str(m.get("to") or "").lower()
        if not any(f"@{k}" in text or to == k for k in FREE_ROUTABLE):
            continue
        try:
            ts = datetime.fromisoformat(str(m.get("ts", "")).replace("Z", "+00:00")).timestamp()
            age = time.time() - ts
        except Exception:
            age = 9999
        if age > 60:
            n += 1
            oldest = max(oldest or 0, round(age))
    return n, oldest


def heal(line):
    """执行该线自愈动作, 返回 (ok, sec, err)。"""
    if line == "collector":
        pid = collector_pid()
        if pid:  # 活着但僵(文件过期): 先停再起
            run([sys.executable, str(REFRESH), "--stop-watch"], timeout=30)
            time.sleep(1)
        ok, sec, err = run([sys.executable, str(REFRESH), "--start-watch"], timeout=120)
        return ok and collector_pid() is not None, sec, err
    if line == "quota":
        return run([sys.executable, str(REFRESH)], timeout=300)
    if line == "orca":
        return run([sys.executable, str(REFRESH_ORCA)], timeout=120)
    if line == "infra":
        return run([sys.executable, str(CONSOLE_WIRE)], timeout=120)
    if line == "cost":
        return run([sys.executable, str(REFRESH_COST)], timeout=120)
    if line == "queue":
        return run([sys.executable, str(QUEUE_BRIDGE)], timeout=300)
    if line == "context":
        return run([sys.executable, str(CONTEXT_GUARD), "--once"], timeout=180)
    if line == "backup":
        return run([sys.executable, str(BACKUP_PY), "--once", "--data-dir", str(DATA)], timeout=180)
    return False, 0, "unknown line"


def mtime_iso(p):
    try:
        return datetime.fromtimestamp(p.stat().st_mtime, timezone.utc) \
            .isoformat(timespec="seconds").replace("+00:00", "Z")
    except Exception:
        return None


def process_cpu_sec(pid):
    """进程累计 CPU 秒 (/proc stat utime+stime); 假活时长期不动。"""
    try:
        fields = Path(f"/proc/{int(pid)}/stat").read_text().rsplit(") ", 1)[1].split()
        return round((int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), 2)
    except Exception:
        return None


def check():
    """返回 {line: {ok, detail...}} 当前健康度(不自愈)。"""
    out = {}
    pid, age = collector_pid(), age_sec(SESSIONS)
    # 心跳判假活: 进程在 != 活着, sessions mtime 是 collector 心跳
    fake_alive = bool(pid) and (age is None or age >= 90)
    out["collector"] = {"ok": bool(pid) and age is not None and age < 90,
                        "pid": pid, "fileAgeSec": age, "limitSec": 90,
                        "processAlive": bool(pid),
                        "processCpuTimeSec": process_cpu_sec(pid) if pid else None,
                        "heartbeatAt": mtime_iso(SESSIONS),
                        "heartbeatAgeSec": age, "fakeAlive": fake_alive}
    for line, (p, limit) in FILE_LINES.items():
        age = age_sec(p)
        out[line] = {"ok": age is not None and age < limit,
                     "fileAgeSec": age, "limitSec": limit,
                     "heartbeatAt": mtime_iso(p), "heartbeatAgeSec": age}
    n, oldest = queue_backlog()
    out["queue"] = {"ok": n == 0, "backlog": n, "oldestAgeSec": oldest,
                    "heartbeatAt": mtime_iso(QUEUE)}
    snap_age, snap_name = None, None
    try:
        bs = json.loads(BACKUP_STATUS.read_text(encoding="utf-8"))
        snap_age = round(time.time() - float(bs["lastSnapshotEpoch"]), 1)
        snap_name = bs.get("lastSnapshot")
    except Exception:
        pass
    out["backup"] = {"ok": snap_age is not None and snap_age < BACKUP_LIMIT_SEC,
                     "fileAgeSec": snap_age, "snapshotAgeSec": snap_age,
                     "limitSec": BACKUP_LIMIT_SEC, "snapshot": snap_name,
                     "heartbeatAt": mtime_iso(BACKUP_STATUS),
                     "heartbeatAgeSec": snap_age}
    return out


def cycle():
    load_state()
    health = check()
    healed = []
    for line, h in health.items():
        st = state.setdefault(line, new_line_state())
        was_fatal = st["state"] == "FATAL"
        if apply_check(st, h["ok"], heartbeat_at=h.get("heartbeatAt")):
            log_event({"event": "recovered", "line": line,
                       "fromFatal": was_fatal})
            if was_fatal:
                pending_resolve_fatal(line, "external-fix-check-ok")
        if h["ok"]:
            continue
        if st["state"] == "FATAL":  # 重启预算耗尽: 不再自动拉起, 等待我定
            h["heal"] = f"FATAL since {st.get('fatalAt')}, restart budget " \
                        f"{st.get('restartBudget')} exhausted, see pending-decisions.json"
            continue
        if time.time() < st["nextRetryAt"]:
            h["heal"] = f"backoff until {datetime.fromtimestamp(st['nextRetryAt'], timezone.utc).isoformat()}"
            continue
        st["state"] = "HEALING"
        ok, sec, err = heal(line)
        new_state = apply_heal(st, ok, err, sec)
        if new_state == "FATAL":
            pending_add_fatal(line, st)
            log_event({"event": "fatal", "line": line, "fails": st["fails"],
                       "err": err})
        healed.append(line)
        log_event({"event": "heal", "line": line, "ok": ok, "sec": sec,
                   "fails": st["fails"], "state": new_state,
                   "backoffSec": st["backoffSec"],
                   "err": err if not ok else ""})
    after = check()
    lines = {}
    for line, h in after.items():
        st = state.get(line, new_line_state())
        # 检查转 ok 但本轮刚自愈成功时 state 已 RUNNING; 仍异常且在退避窗标 BACKOFF
        disp_state = st["state"]
        if h["ok"]:
            disp_state = "RUNNING"
        elif disp_state == "HEALING":
            disp_state = "BACKOFF" if time.time() < st.get("nextRetryAt", 0) else "HEALING"
        lines[line] = {**h, "state": disp_state, "fails": st.get("fails", 0),
                       "backoffSec": st.get("backoffSec", 0),
                       "nextRetryAt": (datetime.fromtimestamp(st["nextRetryAt"], timezone.utc)
                                       .isoformat().replace("+00:00", "Z")
                                       if st.get("nextRetryAt") else None),
                       "restartBudget": st.get("restartBudget", MAX_RESTARTS),
                       "restartsUsed": st.get("fails", 0),
                       "fatalAt": st.get("fatalAt"),
                       "lastHealAt": st.get("lastHealAt"),
                       "lastHealOk": st.get("lastHealOk"),
                       "lastFailAt": st.get("lastFailAt"),
                       "lastError": st.get("lastError") if st.get("fails") else None}
    status = {"schema": "console-watchdog/v1", "at": now_iso(),
              "ok": all(h["ok"] for h in after.values()),
              "healedThisCycle": healed, "lines": lines,
              "note": "collector 30s 自刷; quota/infra/cost 300s、orca 150s 半衰期触发重刷; "
                      "queue 积压自动桥投免费成员; context 真水位+自动压缩每90s一轮; "
                      "backup 每小时快照; 日志超上限轮转; health-live.json 聚合; "
                      "状态机 RUNNING/BACKOFF/HEALING/FATAL, 退避封顶 600s, "
                      "连续失败 5 次进 FATAL 写待我定不再自动拉起。"}
    snapshot_guard.stamp(status, "watchdog-status", DATA,
                         heartbeat_at=after.get("collector", {}).get("heartbeatAt"))
    save_state()
    tmp = Path(str(STATUS) + ".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATUS)
    try:  # 轮转+health 聚合失败不许拖垮巡检主线
        rotation = health_mod.rotate_logs(DATA)
        status["health"] = health_mod.write_health(status, DATA, rotation)
    except Exception as e:
        log_event({"event": "health-error", "err": str(e)[:300]})
        status["health"] = {"ok": False, "err": str(e)[:300]}
    return status


def watchdog_pid():
    try:
        pid = int(PIDFILE.read_text().strip())
        return pid if pid_alive(pid, "watchdog.py", "--watch") else None
    except Exception:
        return None


def ensure(interval):
    pid = watchdog_pid()
    if pid:
        return {"watchdog": "already-running", "pid": pid}
    log = open(DATA / "watchdog-daemon.log", "ab")
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--watch", str(interval)],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                         start_new_session=True)
    PIDFILE.write_text(str(p.pid))
    time.sleep(2)
    return {"watchdog": "started", "pid": p.pid, "alive": p.poll() is None,
            "intervalSec": interval}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--watch", nargs="?", const=30, type=int)
    ap.add_argument("--ensure", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--reset-line", metavar="LINE",
                    help="手动清某线 FATAL/失败计数, 恢复自动自愈")
    a = ap.parse_args()
    if a.stop:
        pid = watchdog_pid()
        if pid:
            os.kill(pid, signal.SIGTERM)
            PIDFILE.unlink(missing_ok=True)
        print(json.dumps({"watchdog": "stopped" if pid else "not-running", "pid": pid}))
        return 0
    if a.reset_line:
        load_state()
        st = state.setdefault(a.reset_line, new_line_state())
        was = st["state"]
        st.update(state="RUNNING", fails=0, nextRetryAt=0, backoffSec=0,
                  fatalAt=None, lastError=None)
        save_state()
        pending_resolve_fatal(a.reset_line, "manual-reset-line")
        log_event({"event": "reset-line", "line": a.reset_line, "fromState": was})
        print(json.dumps({"line": a.reset_line, "fromState": was,
                          "state": "RUNNING"}, ensure_ascii=False))
        return 0
    if a.status:
        print(STATUS.read_text(encoding="utf-8") if STATUS.exists() else '{"ok":false,"note":"no status yet"}')
        return 0
    if a.ensure:
        print(json.dumps(ensure(30), ensure_ascii=False))
        return 0
    if a.watch:
        PIDFILE.write_text(str(os.getpid()))
        log_event({"event": "watch-start", "pid": os.getpid(), "intervalSec": a.watch})
        while True:
            try:
                s = cycle()
                print(f"{s['at']} ok={s['ok']} healed={s['healedThisCycle']}", flush=True)
            except Exception as e:  # 巡检自身永不死
                log_event({"event": "cycle-error", "err": str(e)[:300]})
            time.sleep(a.watch)
    s = cycle()
    print(json.dumps(s, ensure_ascii=False, indent=1))
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
