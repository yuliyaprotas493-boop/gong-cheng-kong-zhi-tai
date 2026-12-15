#!/usr/bin/env python3
"""控制台线路巡检自愈 (2026-12-14 用户令: 线路一直通畅, 断了自动重连)。

巡检线 (每 30s 一轮):
  collector  常驻进程活着 且 sessions-live.json 年龄 <90s; 死/僵 -> 重启常驻
  quota      quota-live.json 年龄 <600s; 过期 -> refresh.py 全刷(含 orca+接线清单)
  orca       orca-live.json 年龄 <300s; 过期 -> refresh_orca.py 只读直读
  infra      console-infra.json 年龄 <600s; 过期 -> toolkit/console_wire.py
  queue      messages.jsonl 无积压超 60s 的可路由免费成员消息; 有 -> queue_bridge.py
  context    context-live.json 年龄 <90s; 过期 -> context_guard.py --once
             (真上下文水位+过线自动压缩/审批卡/归档, 压缩派 worker 不阻塞巡检)
自愈退避: 同线连续失败重试间隔 30->60->120->240->480->600s 封顶, 成功清零。
落盘: watchdog-status.json (每轮原子写, 控制台/人可读) + watchdog-log.jsonl (只记事件)。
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
REFRESH_ORCA = DATA / "refresh_orca.py"
REFRESH_COST = DATA / "cost_refresh.py"
CONTEXT_GUARD = HERE / "context_guard.py"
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
LOG = DATA / "watchdog-log.jsonl"
PIDFILE = DATA / ".watchdog.pid"
COLLECTOR_PIDFILE = DATA / ".collector-watch.pid"

# 线 -> (文件, 新鲜上限秒)
FILE_LINES = {"quota": (QUOTA, 600), "orca": (ORCA, 300), "infra": (INFRA, 600), "cost": (COST, 600),
              "context": (CONTEXT, 90)}
FREE_ROUTABLE = {"opencode-free", "gemini", "gemini-lite"}

state = {}  # line -> {fails, nextRetryAt, lastHealAt, lastHealOk, lastError}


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
    return False, 0, "unknown line"


def check():
    """返回 {line: {ok, detail...}} 当前健康度(不自愈)。"""
    out = {}
    pid, age = collector_pid(), age_sec(SESSIONS)
    out["collector"] = {"ok": bool(pid) and age is not None and age < 90,
                        "pid": pid, "fileAgeSec": age, "limitSec": 90}
    for line, (p, limit) in FILE_LINES.items():
        age = age_sec(p)
        out[line] = {"ok": age is not None and age < limit,
                     "fileAgeSec": age, "limitSec": limit}
    n, oldest = queue_backlog()
    out["queue"] = {"ok": n == 0, "backlog": n, "oldestAgeSec": oldest}
    return out


def cycle():
    health = check()
    healed = []
    for line, h in health.items():
        st = state.setdefault(line, {"fails": 0, "nextRetryAt": 0})
        if h["ok"]:
            if st["fails"]:
                log_event({"event": "recovered", "line": line, "afterFails": st["fails"]})
            st.update(fails=0, nextRetryAt=0)
            continue
        if time.time() < st["nextRetryAt"]:
            h["heal"] = f"backoff until {datetime.fromtimestamp(st['nextRetryAt'], timezone.utc).isoformat()}"
            continue
        ok, sec, err = heal(line)
        st["lastHealAt"], st["lastHealOk"], st["lastHealSec"] = now_iso(), ok, sec
        if ok:
            st.update(fails=0, nextRetryAt=0)
        else:
            st["fails"] += 1
            st["lastError"] = err
            st["nextRetryAt"] = time.time() + min(30 * 2 ** (st["fails"] - 1), 600)
        healed.append(line)
        log_event({"event": "heal", "line": line, "ok": ok, "sec": sec,
                   "fails": st["fails"], "err": err if not ok else ""})
    after = check()
    lines = {}
    for line, h in after.items():
        st = state.get(line, {})
        lines[line] = {**h, "fails": st.get("fails", 0),
                       "lastHealAt": st.get("lastHealAt"),
                       "lastHealOk": st.get("lastHealOk"),
                       "lastError": st.get("lastError") if st.get("fails") else None}
    status = {"schema": "console-watchdog/v1", "at": now_iso(),
              "ok": all(h["ok"] for h in after.values()),
              "healedThisCycle": healed, "lines": lines,
              "note": "collector 30s 自刷; quota/orca/infra/cost 过期自动重刷; "
                      "queue 积压自动桥投免费成员; context 真水位+自动压缩每90s一轮; "
                      "失败退避封顶 600s。"}
    tmp = Path(str(STATUS) + ".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATUS)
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
    log = open(HERE / "watchdog-daemon.log", "ab")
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
    a = ap.parse_args()
    if a.stop:
        pid = watchdog_pid()
        if pid:
            os.kill(pid, signal.SIGTERM)
            PIDFILE.unlink(missing_ok=True)
        print(json.dumps({"watchdog": "stopped" if pid else "not-running", "pid": pid}))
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
