#!/usr/bin/env python3
"""控制台线路巡检自愈 (2026-12-14 用户令: 线路一直通畅, 断了自动重连)。

巡检线 (每 30s 一轮; 2026-12-15 触发线提前到半衰期, 数据年龄锯齿减半):
  collector  常驻进程活着 且 sessions-live.json 年龄 <90s; 死/僵 -> 重启常驻
  quota      quota-live.json 年龄 <60s (高标准验收9: 判据120, 原300
             锯齿峰值348.8s; 日常生产归 live_producers_loop quota
             线程闸45, 本线只作兜底); 过期 -> refresh.py --quota-only
  orca       orca-live.json 年龄 <150s (原 300); 过期 -> refresh_orca.py 只读直读
  infra      console-infra.json 年龄 <300s (原 600); 过期 -> toolkit/console_wire.py
  cost       cost-live.json 年龄 <300s (原 600); 过期 -> cost_refresh.py (含 token 真账采集)
  queue      messages.jsonl 无积压超 60s 的可路由免费成员消息; 有 -> queue_bridge.py
  context    context-live.json 年龄 <90s; 过期 -> context_guard.py --once
             (真上下文水位+过线自动压缩/审批卡/归档, 压缩派 worker 不阻塞巡检)
  backup     最新快照年龄 <3600s; 过期 -> backup.py --once (小时快照, 24h+7d 保留)
  sse        sse_server.py 进程活着 且 /healthz 通 且不假活; 死/僵 -> 杀旧拉新
             (127.0.0.1:8765, heartbeat 5s 拉起)。假活三判: 进程在但 healthz 不通;
             seq 停涨 >120s 且源文件在此期间变过 (盯文件线程死了); /events 流
             在 heartbeat 窗口内既无 heartbeat 注释也无事件 (流线程死了);
             另 healthz 自报 lastScanAt 停滞 >10s 亦判假活。seq 单独不涨不判
             (无文件变化时本就不涨)。熔断同其他线: 连续自愈失败 5 次进 FATAL
             写 pending-decisions.json 待我定, 不再自动拉起。
每轮顺带: 日志超上限轮转 (health.rotate_logs, copytruncate 不删近期) +
  health-live.json 聚合 (各线年龄/最近失败/一句话结论)。
自愈退避: 同线连续失败重试间隔 30->60->120->240->480->600s 封顶, 成功清零。
状态机 (2026-12-15 借 Supervisor): 每线 RUNNING/BACKOFF/HEALING/FATAL,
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
import argparse, json, os, signal, socket, subprocess, sys, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

# --- 结构化降级日志 (外审修复4, 2026-12-19): 静默吞错改计数+限流日志 ---
# 固定键 site:ExcType 防膨胀; 首次与每 100 次落一行 stderr JSON, 其余只计数;
# 日志自身失败只计数不连坐主流程。计数读取面: stderr 降级行 +
# cycle() status (watchdog-status.json) 顶层 degradedCounts (外审修复6 状态面接线);
# 键 site:ExcType 无路径/原文/pid; 进程内计数, 重启清零不假装持久。
_DEGRADED_COUNTS = {}
def _degraded(site, exc):
    key = site + ":" + type(exc).__name__
    n = _DEGRADED_COUNTS.get(key, 0) + 1
    _DEGRADED_COUNTS[key] = n
    if n == 1 or n % 100 == 0:
        try:
            print(json.dumps({"degraded": True, "module": __name__,
                              "site": site, "error": type(exc).__name__,
                              "message": _degraded_msg(exc), "count": n,
                              "at": int(time.time())}, ensure_ascii=False),
                  file=sys.stderr, flush=True)
        except Exception:
            _DEGRADED_COUNTS[key + ":logfail"] = \
                _DEGRADED_COUNTS.get(key + ":logfail", 0) + 1

def _degraded_msg(exc):
    """落日志前脱敏 (刑部条件2): home 路径缩写 + 疑似令牌参数值打码。"""
    import re as _re
    msg = str(exc)[:400].replace(str(Path.home()), "~")
    msg = _re.sub(r"/home/[^/\s\"']+", "~", msg)
    msg = _re.sub(r"(?i)(bearer)([\"':= ]+)[^\s\"',}]+", r"\1\2***", msg)
    msg = _re.sub(r"(?i)(token|api[_-]?key|secret|password|passwd|"
                  r"authorization)([\"':= ]+)(?:bearer[\"':= ]+)?[^\s\"',}]+",
                  r"\1\2***", msg)
    return msg[:200]
def degraded_counts():
    return dict(_DEGRADED_COUNTS)


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
REFRESH = HERE / "refresh.py"
REFRESH_ORCA = HERE / "refresh_orca.py"
REFRESH_COST = HERE / "cost_refresh.py"
CONTEXT_GUARD = HERE / "context_guard.py"
BACKUP_PY = HERE / "backup.py"
BACKUP_STATUS = HERE / "backup-status.json"
sys.path.insert(0, str(HERE))
import health as health_mod  # noqa: E402  日志轮转 + health-live 聚合
import snapshot_guard  # noqa: E402  快照 seq/心跳盖章 + 旧 seq 拒收校验
CONSOLE_WIRE = Path.home() / "workspace/agent-infra-upgrade-20261214/toolkit/console_wire.py"
QUEUE_BRIDGE = WORK / "crewvela/queue_bridge.py"
# 目录对齐 (P1): live 数据与 pidfile 统一在 backend/data (refresh/collector 落盘处),
# 不再盯 backend/orca 旧目录。CONSOLE_DATA_DIR 可覆盖。
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", WORK / "data"))
SESSIONS = DATA / "sessions-live.json"
QUOTA = DATA / "quota-live.json"
ORCA = DATA / "orca-live.json"
INFRA = DATA / "console-infra.json"
COST = DATA / "cost-live.json"
CONTEXT = DATA / "context-live.json"
QUEUE = Path(os.environ.get("CONSOLE_MESSAGES", Path(os.environ.get("CONSOLE_DATA_DIR", WORK / "data")) / "messages.jsonl"))
OUTBOX_LIVE = Path(os.environ.get("OUTBOX_LIVE") or HERE / "outbox-live.json")  # 发送五态 (send_outbox.py 落盘)
STATUS = DATA / "watchdog-status.json"
STATE_FILE = DATA / "watchdog-state.json"
PENDING_FILE = HERE / "pending-decisions.json"
MAX_RESTARTS = 5  # 重启预算: 连续自愈失败达此数进 FATAL (Supervisor startretries)
LOG = DATA / "watchdog-log.jsonl"
PIDFILE = DATA / ".watchdog.pid"
COLLECTOR_PIDFILE = DATA / ".collector-watch.pid"
SSE_PY = HERE / "sse_server.py"
SSE_PIDFILE = DATA / ".sse.pid"
SSE_LOG = HERE / "sse-server.log"


def log_tail(path, chars=300, max_bytes=4096):
    """定长读日志尾（邮箱意见 B5 本地等价面）：只 seek 读末尾
    max_bytes，不整文件进内存再 slice；切在多字节字符中间由
    errors=replace 兜底。读不到回空串（调用方原口径）。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            raw = f.read(max_bytes)
    except OSError:
        return ""
    return raw.decode("utf-8", errors="replace")[-chars:]
# 只绑 127.0.0.1 口径唯一（刑部条件 6）：env 传 ::1/localhost
# 也不采纳，防 watchdog 拉起 sse 时绕过 --host 收紧。
SSE_HOST = "127.0.0.1"
SSE_PORT = int(os.environ.get("WATCHDOG_SSE_PORT", "8765"))
SSE_HEARTBEAT_SEC = float(os.environ.get("WATCHDOG_SSE_HEARTBEAT_SEC", "5"))
SSE_SEQ_STUCK_SEC = float(os.environ.get("WATCHDOG_SSE_SEQ_STUCK_SEC", "120"))
SSE_SCAN_STUCK_SEC = 10.0  # healthz lastScanAt 停滞超此 = 盯文件线程死 (poll 0.5s)
SSE_WATCH_FILES = [SESSIONS, QUOTA, HERE / "health-live.json", CONTEXT]
FRESHNESS_PROBE = HERE / "freshness_probe.py"
BACKEND_DATA = WORK / "data"

# 线 -> (文件, 触发秒): 2026-12-15 半衰期触发 (600->300, 300->150), 年龄锯齿减半
FILE_LINES = {"quota": (QUOTA, 60), "orca": (ORCA, 150), "infra": (INFRA, 300), "cost": (COST, 300),
              "context": (CONTEXT, 90)}
BACKUP_LIMIT_SEC = 3600
sys.path.insert(0, str(WORK / "crewvela"))

state = {}  # line -> 状态机记录 (落 watchdog-state.json, 跨重启不丢)
_state_loaded = False


def backoff_for(fails):
    return min(30 * 2 ** max(0, fails - 1), 600)


def new_line_state():
    return {"state": "RUNNING", "fails": 0, "nextRetryAt": 0, "backoffSec": 0,
            "restartBudget": MAX_RESTARTS, "lastHealAt": None, "lastHealOk": None,
            "lastHealSec": None, "lastFailAt": None, "lastError": None,
            "fatalAt": None, "heartbeatAt": None,
            # sse 线假活跟踪 (跨巡检轮/跨 watchdog 重启不丢; 其他线不用)
            "ssePid": None, "sseLastSeq": None, "sseSeqSince": None,
            "sseLastHeartbeatAt": None}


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
    except Exception as _degraded_exc:
        _degraded("watchdog.load_state:125", _degraded_exc)
    return state


def save_state():
    try:
        tmp = Path(str(STATE_FILE) + ".tmp")
        tmp.write_text(json.dumps({"schema": "console-watchdog-state/v1",
                                   "at": now_iso(), "lines": state},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception as _degraded_exc:
        _degraded("watchdog.save_state:137", _degraded_exc)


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


def outbox_by_queue_id():
    """outbox-live.json -> {queueId: item}; 读不到返回 {} (不拖垮巡检)。"""
    try:
        d = json.loads(OUTBOX_LIVE.read_text(encoding="utf-8"))
        return {i["queueId"]: i for i in d.get("items") or [] if i.get("queueId")}, d.get("counts") or {}
    except Exception:
        return {}, {}


def queue_backlog(blocked=None):
    """积压>60s 且可路由到免费成员的未投递消息数; 自测/无路由行不算断线。
    outbox 已判 dead (等手动 requeue-dead) 或 failed 退避未到期的不算积压:
    桥跑了也发不了, 反复自愈只会空转; 状态在 outbox-live.json 可查。"""
    n, oldest = 0, None
    try:
        lines = QUEUE.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None, None
    replied = set()
    msgs = []
    for ln in lines:
        try:
            m = json.loads(ln)
        except Exception as _degraded_exc:
            _degraded("watchdog.queue_backlog:289", _degraded_exc)
            continue
        if not isinstance(m, dict):
            continue
        msgs.append(m)
        if (isinstance(m.get("reply_to"), str) and m.get("ok") is True
                and m.get("delivered") is True and m.get("adapter_id")):
            replied.add(m["reply_to"])
    import queue_bridge
    allowed = queue_bridge.free_routes()
    ob_items, _ = outbox_by_queue_id()
    for m in msgs:
        if m.get("delivered") or m.get("id") in replied:
            continue
        ob = ob_items.get(m.get("id")) or {}
        if ob.get("state") == "dead":
            continue
        if ob.get("state") == "failed" and ob.get("nextAttemptAt"):
            try:
                nxt = datetime.fromisoformat(
                    ob["nextAttemptAt"].replace("Z", "+00:00")).timestamp()
                if nxt > time.time():
                    continue
            except Exception as _degraded_exc:
                _degraded("watchdog.queue_backlog:312", _degraded_exc)
        if not isinstance(m.get("text"), str) or not isinstance(m.get("id"), str):
            continue
        member, _ = queue_bridge.route(m)
        if member not in allowed:
            if blocked is not None and member in queue_bridge.FREE_MEMBERS:
                blocked.append(member)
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


# ---------- sse 线: 进程保活 + /healthz 探活 + 假活判定 ----------
_sse_hb_cache = {"pid": None, "at": 0.0, "result": None}  # 同轮 check 两次只探一次流


def sse_pid():
    """pidfile 优先; pidfile 丢了就扫 /proc 认领外部拉起的 sse (防重复拉起撞端口)。"""
    try:
        pid = int(SSE_PIDFILE.read_text().strip())
        if pid_alive(pid, "sse_server.py"):
            return pid
    except Exception as _degraded_exc:
        _degraded("watchdog.sse_pid:342", _degraded_exc)
    try:
        for p in Path("/proc").iterdir():
            if p.name.isdigit() and pid_alive(int(p.name), "sse_server.py",
                                              "--port", str(SSE_PORT)):
                return int(p.name)
    except Exception as _degraded_exc:
        _degraded("watchdog.sse_pid:349", _degraded_exc)
    return None


def sse_healthz(timeout=2.0):
    """探 /healthz, 返回 (ok, payload|None, err, latencySec)。"""
    t0 = time.time()
    try:
        req = urllib.request.Request(f"http://{SSE_HOST}:{SSE_PORT}/healthz")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.loads(r.read().decode("utf-8"))
        ok = r.status == 200 and payload.get("ok") is True \
            and isinstance(payload.get("seq"), int)
        err = "" if ok else f"healthz payload abnormal: {payload!r:.200}"
        return ok, payload, err, round(time.time() - t0, 2)
    except Exception as e:
        return False, None, f"{type(e).__name__}: {e}"[:200], round(time.time() - t0, 2)


def sse_heartbeat_probe(pid, heartbeat_sec):
    """连 /events 等 heartbeat/事件, 判流线程死活。

    初始 retry+快照不算数 (那只证明连接能建); 快照之后 heartbeat 窗口内
    收到 `: heartbeat` 注释或任一事件才算流活着。外部以大 heartbeat
    (如默认 15s) 拉起时窗口封顶 8s, 没等到只记 inconclusive 不判假活,
    避免巡检被拖住/误杀; watchdog 自己拉起用 5s, 判定是确凿的。
    返回 {heartbeatOk: True/False/None, waitSec, saw}。
    """
    now = time.time()
    if _sse_hb_cache["pid"] == pid and now - _sse_hb_cache["at"] < 12:
        return _sse_hb_cache["result"]
    window = float(heartbeat_sec or SSE_HEARTBEAT_SEC) + 3
    conclusive = window <= 11
    deadline = now + min(window, 8)
    result = {"heartbeatOk": None, "waitSec": None, "saw": None}
    try:
        with socket.create_connection((SSE_HOST, SSE_PORT), timeout=2) as s:
            # /events 已加宿主私有令牌（刑部审 E2 条件 2）：watchdog
            # 是唯一保留调用方，读宿主私有令牌文件带头；读不到就
            # 不带头，探活失败会明标，不假装通。
            _tok = ""
            for _cand in (os.environ.get("CONSOLE_HOST_TOKEN_FILE"),
                          str(HERE / ".sse-host-token"),
                          str(HERE.parent / "data" / ".sse-host-token")):
                try:
                    if _cand:
                        _tok = Path(_cand).read_text(encoding="utf-8").strip()
                    if _tok:
                        break
                except OSError as _degraded_exc:
                    _degraded("watchdog.sse_heartbeat_probe:399", _degraded_exc)
                    continue
            _auth = f"X-Console-Token: {_tok}\r\n" if _tok else ""
            s.sendall(f"GET /events?channels=health HTTP/1.1\r\n"
                      f"Host: {SSE_HOST}:{SSE_PORT}\r\n"
                      f"Accept: text/event-stream\r\n{_auth}Connection: close\r\n\r\n".encode())
            buf, past_snapshot = b"", False
            while time.time() < deadline:
                s.settimeout(max(0.1, deadline - time.time()))
                try:
                    chunk = s.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                buf += chunk
                text = buf.decode("utf-8", "replace")
                if ": heartbeat" in text:
                    result = {"heartbeatOk": True, "saw": "heartbeat",
                              "waitSec": round(time.time() - now, 2)}
                    break
                # 快照帧之后再出现的事件帧 = 流在推进 (初始快照本身不算)
                frames = [f for f in text.split("\n\n") if "event:" in f]
                if past_snapshot and frames:
                    result = {"heartbeatOk": True, "saw": "event",
                              "waitSec": round(time.time() - now, 2)}
                    break
                if frames:
                    past_snapshot = True
                    buf = b""  # 初始帧清掉, 后续帧才是新证据
            else:
                pass
            if result["heartbeatOk"] is None:
                result = {"heartbeatOk": False if conclusive else None,
                          "saw": "nothing" if conclusive else "inconclusive",
                          "waitSec": round(time.time() - now, 2)}
    except Exception as e:
        result = {"heartbeatOk": False, "saw": f"connect-fail: {e}"[:120],
                  "waitSec": round(time.time() - now, 2)}
    _sse_hb_cache.update(pid=pid, at=time.time(), result=result)
    return result


def check_sse(now=None):
    """sse 线健康度: 进程 + healthz + 假活 (seq 停涨/heartbeat 停/scan 停)。"""
    now = now or time.time()
    load_state()
    st = state.setdefault("sse", new_line_state())
    pid = sse_pid()
    hz_ok, hz, hz_err, hz_sec = sse_healthz()
    if hz_ok and hz.get("pid") and pid_alive(hz["pid"], "sse_server.py"):
        pid = hz["pid"]  # healthz 自报 pid 最可信, 顺带认领
        try:
            SSE_PIDFILE.write_text(str(pid))
        except Exception as _degraded_exc:
            _degraded("watchdog.check_sse:453", _degraded_exc)
    seq = hz.get("seq") if hz_ok else None
    # seq 跟踪: 换 pid / seq 回退 = 新进程, 重新起算; seq 涨了刷新 seqSince
    if seq is not None:
        if st.get("ssePid") != pid or st.get("sseLastSeq") is None \
                or seq != st["sseLastSeq"]:
            if st.get("ssePid") != pid or st.get("sseLastSeq") is None \
                    or seq < (st.get("sseLastSeq") or 0):
                st["sseSeqSince"] = now
            elif seq > st["sseLastSeq"]:
                st["sseSeqSince"] = now
        st["ssePid"], st["sseLastSeq"] = pid, seq
    seq_since = st.get("sseSeqSince")
    seq_stuck_sec = round(now - seq_since, 1) if (seq is not None and seq_since) else None
    newest_src = None
    for p in SSE_WATCH_FILES:
        try:
            newest_src = max(newest_src or 0, p.stat().st_mtime)
        except Exception as _degraded_exc:
            _degraded("watchdog.check_sse:472", _degraded_exc)
    # seq 停涨且源文件在停涨期间变过 = 盯文件线程死了; 单纯没变化不判
    seq_fake = bool(seq_stuck_sec is not None
                    and seq_stuck_sec > SSE_SEQ_STUCK_SEC
                    and newest_src and seq_since and newest_src > seq_since + 5)
    scan_age = None
    if hz_ok and hz.get("lastScanAt"):
        scan_age = round(now - float(hz["lastScanAt"]), 1)
    scan_fake = scan_age is not None and scan_age > SSE_SCAN_STUCK_SEC
    hb = {"heartbeatOk": None, "waitSec": None, "saw": None}
    if hz_ok:
        hb = sse_heartbeat_probe(pid, hz.get("heartbeatSec"))
        if hb["heartbeatOk"]:
            st["sseLastHeartbeatAt"] = now
    hb_fake = hb["heartbeatOk"] is False
    last_hb = st.get("sseLastHeartbeatAt")
    hb_age = round(now - last_hb, 1) if last_hb else None
    fake = bool(pid or hz_ok) and (not hz_ok or seq_fake or scan_fake or hb_fake)
    reasons = [r for r, on in (("healthz-down", bool(pid) and not hz_ok),
                               ("seq-stuck", seq_fake), ("scan-stuck", scan_fake),
                               ("heartbeat-stopped", hb_fake)) if on]
    return {"ok": bool(pid) and hz_ok and not fake,
            "pid": pid, "processAlive": bool(pid),
            "processCpuTimeSec": process_cpu_sec(pid) if pid else None,
            "url": f"http://{SSE_HOST}:{SSE_PORT}",
            "healthzOk": hz_ok, "healthzErr": hz_err or None,
            "healthzLatencySec": hz_sec,
            "seq": seq, "channels": hz.get("channels") if hz_ok else None,
            "uptimeSec": hz.get("uptimeSec") if hz_ok else None,
            "seqStuckSec": seq_stuck_sec, "seqStuckLimitSec": SSE_SEQ_STUCK_SEC,
            "scanAgeSec": scan_age,
            "heartbeatOk": hb["heartbeatOk"], "heartbeatSaw": hb["saw"],
            "heartbeatWaitSec": hb["waitSec"],
            "heartbeatAt": (datetime.fromtimestamp(last_hb, timezone.utc)
                            .isoformat(timespec="seconds").replace("+00:00", "Z")
                            if last_hb else None),
            "heartbeatAgeSec": hb_age,
            "fileAgeSec": hb_age, "limitSec": SSE_HEARTBEAT_SEC + 3,
            "fakeAlive": fake, "fakeReasons": reasons}


def sse_stop(pid=None):
    pid = pid or sse_pid()
    if not pid:
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception as _degraded_exc:
        _degraded("watchdog.sse_stop:520", _degraded_exc)
    for _ in range(30):
        if not pid_alive(pid, "sse_server.py"):
            break
        time.sleep(0.1)
    if pid_alive(pid, "sse_server.py"):
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception as _degraded_exc:
            _degraded("watchdog.sse_stop:529", _degraded_exc)
        time.sleep(0.5)
    SSE_PIDFILE.unlink(missing_ok=True)
    _sse_hb_cache.update(pid=None, at=0.0, result=None)
    return not pid_alive(pid, "sse_server.py")


def heal_sse():
    """杀旧 (死/僵/假活) 拉新, 等 healthz 通才算自愈成功。"""
    t0 = time.time()
    pid = sse_pid()
    hz_ok, hz, _, _ = sse_healthz(timeout=1.0)
    if hz_ok and not pid:
        # healthz 通但认不出进程: 可能是别人占的端口, 不乱杀, 报失败进退避/熔断
        return False, round(time.time() - t0, 2), \
            f"port {SSE_PORT} healthz ok but process unidentified, refuse to kill"
    if pid and not sse_stop(pid):
        return False, round(time.time() - t0, 2), f"old sse pid {pid} would not die"
    log = open(SSE_LOG, "ab")
    try:
        p = subprocess.Popen(
            [sys.executable, str(SSE_PY), "--host", SSE_HOST,
             "--port", str(SSE_PORT), "--heartbeat", str(SSE_HEARTBEAT_SEC)],
            stdout=log, stderr=log, stdin=subprocess.DEVNULL,
            start_new_session=True, cwd=str(HERE))
    except Exception as e:
        return False, round(time.time() - t0, 2), f"spawn failed: {e}"[:300]
    finally:
        log.close()  # 子进程已继承 fd, 父进程这份关掉
    SSE_PIDFILE.write_text(str(p.pid))
    _sse_hb_cache.update(pid=None, at=0.0, result=None)
    err = "healthz not up in 10s"
    while time.time() - t0 < 10:
        if p.poll() is not None:
            err = f"sse exited rc={p.returncode}"
            break
        ok, hz, hz_err, _ = sse_healthz(timeout=1.0)
        if ok and hz.get("pid") == p.pid:
            return True, round(time.time() - t0, 2), ""
        err = hz_err or err
        time.sleep(0.25)
    tail = log_tail(SSE_LOG)
    return False, round(time.time() - t0, 2), f"{err}; log tail: {tail.strip()}"[:300]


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
        # 验收9: 只刷 quota 一步, 不再全量 refresh 拖锯齿/负载
        return run([sys.executable, str(REFRESH), "--quota-only"], timeout=180)
    if line == "orca":
        return run([sys.executable, str(REFRESH_ORCA)], timeout=120)
    if line == "infra":
        return run([sys.executable, str(CONSOLE_WIRE)], timeout=120)
    if line == "cost":
        return run([sys.executable, str(REFRESH_COST)], timeout=120)
    if line == "queue":
        return run([sys.executable, str(QUEUE_BRIDGE), "--queue", str(QUEUE)], timeout=300)
    if line == "context":
        return run([sys.executable, str(CONTEXT_GUARD), "--once"], timeout=180)
    if line == "backup":
        return run([sys.executable, str(BACKUP_PY), "--once"], timeout=180)
    if line == "sse":
        return heal_sse()
    if line == "freshness":
        return heal_freshness()
    return False, 0, "unknown line"


# --- freshness 线 (2026-12-18 送达修复): 真相链探针纳入巡检 ---
# 每轮跑 freshness_probe (CONSOLE_DATA_DIR 钉 backend/data, 查的才是
# 探针/仓库版/空间送达那条链, 不是本 watchdog 的数据目录)。
# line ok = 无 alarm (warn 如 workers 心跳过期/quota 停更记录在
# warnChecks 里可见, 不触发自愈/FATAL); alarm 时 heal 按点名线自愈:
# collector 类 -> 重启常驻, quota/context -> 对应线; spaceDb alarm
# 本地无 ingest 通道, 明标 err 走退避/FATAL 待我定, 不假装能修。
_freshness_cache = {"at": 0.0, "result": None}

def run_freshness(force=False):
    now = time.time()
    if not force and _freshness_cache["result"] is not None \
            and now - _freshness_cache["at"] < 20:
        return _freshness_cache["result"]
    env = {**os.environ, "CONSOLE_DATA_DIR": str(BACKEND_DATA)}
    try:
        r = subprocess.run([sys.executable, str(FRESHNESS_PROBE)],
                           capture_output=True, text=True, timeout=30, env=env)
        result = json.loads(r.stdout)
        result["exit"] = r.returncode
    except Exception as e:
        result = {"level": "alarm", "at": now_iso(), "exit": None,
                  "checks": [{"name": "freshnessProbe", "level": "alarm",
                              "detail": f"探针跑不起来: {e}"[:300]}]}
    _freshness_cache.update(at=now, result=result)
    return result

def check_freshness():
    result = run_freshness()
    checks = result.get("checks") or []
    alarms = [c["name"] for c in checks if c.get("level") == "alarm"]
    warns = [c["name"] for c in checks if c.get("level") == "warn"]
    return {"ok": not alarms, "level": result.get("level"),
            "probeExit": result.get("exit"),
            "alarmChecks": alarms, "warnChecks": warns,
            "heartbeatAt": result.get("at"),
            "heartbeatAgeSec": 0.0, "fileAgeSec": 0.0, "limitSec": 120}

def heal_freshness():
    t0 = time.time()
    result = run_freshness(force=True)
    bad = {c["name"] for c in result.get("checks") or []
           if c.get("level") in ("alarm", "warn")}
    actions = []
    if bad & {"sessions", "feed", "mirror", "snapshot", "published",
              "snapshotLoop", "singleWriter", "sessionsFormat",
              "runningConsistency"}:
        actions.append(("collector", heal("collector")))
    if "quota" in bad:
        actions.append(("quota", heal("quota")))
    if "context" in bad:
        actions.append(("context", heal("context")))
    after = run_freshness(force=True)
    alarms = [c for c in after.get("checks") or [] if c.get("level") == "alarm"]
    sec = round(time.time() - t0, 2)
    if not alarms:
        return True, sec, ""
    err = "; ".join(f"{c['name']}: {c.get('detail', '')}" for c in alarms)[:600]
    if any(c["name"].startswith("spaceDb") for c in alarms):
        err += " (spaceDb 送达本地无 ingest 通道, 靠 cron spawn/父级送达)"
    return False, sec, err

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
    blocked = []
    n, oldest = queue_backlog(blocked)
    _, ob_counts = outbox_by_queue_id()
    out["queue"] = {"resourceWaiting": len(blocked), "ok": not blocked and n == 0 and not ob_counts.get("dead"), "backlog": n, "oldestAgeSec": oldest,
                    "sourceReadable": n is not None,
                    "heartbeatAt": mtime_iso(QUEUE),
                    "outboxCounts": ob_counts,
                    "outboxDead": ob_counts.get("dead", 0)}
    snap_age, snap_name = None, None
    try:
        bs = json.loads(BACKUP_STATUS.read_text(encoding="utf-8"))
        snap_age = round(time.time() - float(bs["lastSnapshotEpoch"]), 1)
        snap_name = bs.get("lastSnapshot")
    except Exception as _degraded_exc:
        _degraded("watchdog.check:717", _degraded_exc)
    out["backup"] = {"ok": snap_age is not None and snap_age < BACKUP_LIMIT_SEC,
                     "fileAgeSec": snap_age, "snapshotAgeSec": snap_age,
                     "limitSec": BACKUP_LIMIT_SEC, "snapshot": snap_name,
                     "heartbeatAt": mtime_iso(BACKUP_STATUS),
                     "heartbeatAgeSec": snap_age}
    out["sse"] = check_sse()
    out["freshness"] = check_freshness()
    return out


def cycle():
    load_state()
    try:
        from goal_wakeup import wake_from_watchdog
        goal_wakeup = wake_from_watchdog()
    except Exception:
        goal_wakeup = "launch_error"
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
        if line == "queue" and not h.get("backlog"):
            # A missing queue or manually parked unknown outcome cannot be
            # repaired by blindly invoking the bridge over and over.
            h["heal"] = "queue source missing/unreadable or dead letters need manual review"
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
              "goalWakeup": goal_wakeup,
              "degradedCounts": degraded_counts(),
              "goalAutorunDetail": health_mod.collect_goal_autorun_supply()[1],
              "note": "collector 30s 自刷; quota 60s(验收9, 日常归 live_producers quota 线程闸45)、infra/cost 300s、orca 150s 触发重刷; "
                      "queue 积压自动桥投免费成员; context 真水位+自动压缩每90s一轮; "
                      "backup 每小时快照; sse 进程保活+/healthz 探活+假活判定"
                      "(seq 停涨且源文件变过/heartbeat 停/scan 停) 崩了自动拉起; "
                      "日志超上限轮转; health-live.json 聚合; "
                      "状态机 RUNNING/BACKOFF/HEALING/FATAL, 退避封顶 600s, "
                      "连续失败 5 次进 FATAL 写待我定不再自动拉起。"}
    snapshot_guard.stamp(status, "watchdog-status", HERE,
                         heartbeat_at=after.get("collector", {}).get("heartbeatAt"))
    save_state()
    status["degradedCounts"] = degraded_counts()  # 写盘前刷新: goalAutorunDetail/stamp/save_state 段降级进本轮 (外审修复6返工)
    tmp = Path(str(STATUS) + ".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATUS)
    try:  # 轮转+health 聚合失败不许拖垮巡检主线
        rotation = health_mod.rotate_logs(HERE)
        status["health"] = health_mod.write_health(status, HERE, rotation)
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
    ap.add_argument("--reset-line", metavar="LINE",
                    help="手动清某线 FATAL/失败计数, 恢复自动自愈")
    ap.add_argument("--sse-status", action="store_true", help="只查 sse 线 (不自愈)")
    ap.add_argument("--start-sse", action="store_true", help="手动拉起/重启 sse")
    ap.add_argument("--stop-sse", action="store_true",
                    help="手动停 sse (注意: 常驻巡检下一轮会按保活再拉起)")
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
    if a.sse_status:
        print(json.dumps(check_sse(), ensure_ascii=False, indent=1))
        return 0
    if a.start_sse:
        ok, sec, err = heal_sse()
        print(json.dumps({"sse": "started" if ok else "failed", "pid": sse_pid(),
                          "sec": sec, "err": err}, ensure_ascii=False))
        return 0 if ok else 1
    if a.stop_sse:
        pid = sse_pid()
        print(json.dumps({"sse": "stopped" if sse_stop(pid) else "stop-failed",
                          "pid": pid}, ensure_ascii=False))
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
