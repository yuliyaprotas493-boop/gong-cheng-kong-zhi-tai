#!/usr/bin/env python3
"""控制台数据一键刷新: quota + collector + orca + console_wire。

落盘(控制台数据同级, 本目录):
  quota-live.json    <- ../hud/quota.py 产出 quota.json 原子同步
  sessions-live.json <- ../collector/collector.py --out 数据目录
  orca-live.json     <- refresh_orca.py 只读直读 ORCA_DB
  cost-live.json     <- cost_refresh.py 跑 ../scripts/cost_by_person.py
  context-live.json  <- context_guard.py --once (真上下文水位+自动压缩巡检)
  realtime-search-live.json <- ../collector/realtime_search.py (读 realtime_watch 账本)
  bot-quota-live.json <- ../hud/bot_quota.py BOT额度只读对照与候选
  quota-hit-live.json <- collector 实时溢出台账
  rollover-live.json  <- rollover.py 会话迁移提案
  score-ledger.json   <- ../collector/score_ledger.py 回执落盘自动记分（奖惩榜源）
  ledger-live.json    <- Rust ledger 双账本对账（console_wire+快照摘要读取）
  file-index-live.json<- Rust file-index 仓库索引（同上读取）
  console-wire.json <- 接线清单
数据目录: 环境变量 CONSOLE_DATA_DIR, 默认 backend/data/。

依赖链 quota->bot_quota->collector->context->rollover 内部串行(collector 嵌 quota 摘要,
context 读本轮 sessions); 其余步互不依赖本轮产物, 并行跑。REFRESH_SERIAL=1 退回全串行。
Rust 步接线(刑部审Rust4后): 各 lane 跑完后终局一次单进程 console-core all
四段齐全(quota 复验+ledger+file-index 并行, snapshot 摘要用本轮内存结果
回填不旧一轮), file-index 带持久增量缓存 backend/data/.file-index.cache
(命中逐文件校验 size+mtime, 原地改文件不 stale)。quota-sync 另在 quota
链前置单跑一次: bot_quota/collector 必须在本轮 quota-live 落盘后才读,
终局 all 的 quota 段是同源复验(逐字节相同跳写, 时间戳未更新同判失败)。
dashboard 的 workspace-scan 不在 all 覆盖内, 单跑。snapshot_loop 持锁时
终局 all 用 --only quota,ledger,file-index 跳过 snapshot 段不双写。
REFRESH_RUST_ALL=0 退回旧分段拓扑; all 子文档与落盘对不上自动回退分段,
缺二进制明标跳过不断链。
常驻模式下 collector --watch 每 30s 自刷,
refresh 的 collector 步只验新鲜度(>90s 才补跑一次, 避免与 daemon 抢同一 .tmp)。

不改任何全局 hook 配置; 不读凭据; quota 只走连接器代理(见 quota.py)。
用法:
  python3 refresh.py               # 一键全刷 + 校验, 打印实测 JSON
  python3 refresh.py --start-watch # 起 collector --watch 30 常驻(单实例)
  python3 refresh.py --stop-watch  # 停常驻
  python3 refresh.py --status      # 只报各份 live 文件新鲜度/counts/daemon 状态
退出码: 0 全过; 1 有步失败或校验不过(细节在打印 JSON 里)。
"""
import argparse, fcntl, hashlib, json, os, re, signal, subprocess, sys, time, tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
COLLECTOR = Path(os.environ.get("COLLECTOR_PY", BACKEND / "collector/collector.py"))
QUOTA_PY = Path(os.environ.get("QUOTA_PY", BACKEND / "hud/quota.py"))
QUOTA_SRC = Path(os.environ.get("QUOTA_SRC", BACKEND / "hud/quota.json"))
REFRESH_ORCA = HERE / "refresh_orca.py"
REFRESH_COST = HERE / "cost_refresh.py"
CONTEXT_GUARD = HERE / "context_guard.py"
REALTIME_SEARCH = BACKEND / "collector/realtime_search.py"
SANSHENG = BACKEND / "collector/sansheng.py"
SCORE_LEDGER = BACKEND / "collector/score_ledger.py"
ROLLOVER = HERE / "rollover.py"
CONTEXT_LIVE = DATA / "context-live.json"
COST_LIVE = DATA / "cost-live.json"
SESSIONS = DATA / "sessions-live.json"
QUOTA_LIVE = DATA / "quota-live.json"
ORCA_LIVE = DATA / "orca-live.json"
REALTIME_LIVE = DATA / "realtime-search-live.json"
BOT_QUOTA_LIVE = DATA / "bot-quota-live.json"
QUOTA_HIT_LIVE = DATA / "quota-hit-live.json"
ROLLOVER_LIVE = DATA / "rollover-live.json"
SCORE_LEDGER_LIVE = DATA / "score-ledger.json"
LEDGER_LIVE = DATA / "ledger-live.json"
FILE_INDEX_LIVE = DATA / "file-index-live.json"
DASHBOARD_LIVE = DATA / "dashboard-live.json"
DASHBOARD_PIDFILE = DATA / ".dashboard-bg.pid"
CORE_BIN = BACKEND / "core-rust/target/release/console-core"
WIRE = DATA / "console-wire.json"
# 单链 (b): 新 collector 常驻直接写空间现读文件 + 持续生成 feed 名册,
# 同时镜像一份到 backend/data 供 Rust 快照。路径可用环境变量覆盖。
SPACE_WORK = Path(os.environ.get("CONSOLE_SPACE_WORK",
    str(Path.home() / "workspace/goals/second-chance/work")))
SPACE_SESSIONS = Path(os.environ.get("CONSOLE_SPACE_SESSIONS", SPACE_WORK / "orca-trial/sessions-live.json"))
SPACE_FEED = Path(os.environ.get("CONSOLE_SPACE_FEED", SPACE_WORK / "u05-space-feed.json"))
PUBLISH_WEB = BACKEND / "hud/publish_web.py"
PIDFILE = DATA / ".collector-watch.pid"
# collector 单写者锁 (collector.py acquire_single_writer 同路径, 锁文件内容=持有者 pid);
# start/stop 串行锁: 防并发 --start-watch 双起后败者覆盖 pidfile (2026-12-19 根治)
COLLECTOR_LOCK = Path(os.environ.get("CONSOLE_COLLECTOR_LOCK", DATA / ".collector-single.lock"))
START_LOCK = DATA / ".collector-watch-start.lock"
LOGFILE = DATA / "collector-watch.log"
WATCH_SEC = 30
STALE_SEC = 90

SECRET_RES = [
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{16,}"),
    re.compile(r"enc:v2:"),
    re.compile(r"(?i)(api[_-]?key|secret|password|access[_-]?token)\s*[:=]\s*[\"'][^\"']{8,}[\"']"),
]

def now_iso():
    return datetime.now(timezone.utc).isoformat()

_sha_cache = {}
def sha256(p):
    p = Path(p)
    try:
        st = p.stat(); key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    if key not in _sha_cache:
        _sha_cache[key] = hashlib.sha256(p.read_bytes()).hexdigest()
    return _sha_cache[key]

def atomic_write(path, data):
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def atomic_copy(src, dst):
    atomic_write(Path(dst), Path(src).read_bytes())

def atomic_write_json(path, doc):
    atomic_write(path, json.dumps(doc, ensure_ascii=False).encode("utf-8"))

def run_step(name, cmd, timeout=180, env=None):
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return {"step": name, "ok": r.returncode == 0, "rc": r.returncode,
                "sec": round(time.time() - t0, 2),
                "out": (r.stdout or "").strip()[-600:],
                "out_full": (r.stdout or "").strip(),
                "err": (r.stderr or "").strip()[-600:]}
    except Exception as e:
        return {"step": name, "ok": False, "rc": None,
                "sec": round(time.time() - t0, 2), "out": "", "err": str(e)[:600]}

def _pid_is_collector_watch(pid):
    try:
        cmd = Path(f"/proc/{int(pid)}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except Exception:
        return False
    return "collector.py" in cmd and "--watch" in cmd

def _read_pidfile():
    try:
        return int(PIDFILE.read_text().strip())
    except Exception:
        return None

def _lock_holder_pid():
    """单写者锁的真持有者: 锁文件记的 pid 须 cmdline 为 collector --watch,
    且该进程 /proc/<pid>/fd 里确有指向锁文件同一 inode 的 fd。
    只读核对, 不试拿锁 (试拿会误拒正启动的 collector)。"""
    try:
        pid = int(COLLECTOR_LOCK.read_text().strip())
        _lst = COLLECTOR_LOCK.stat(); lock_ino, lock_dev = _lst.st_ino, _lst.st_dev
    except Exception:
        return None
    if not _pid_is_collector_watch(pid):
        return None
    try:
        for fd in Path(f"/proc/{pid}/fd").iterdir():
            try:
                _fst = fd.stat()
                if _fst.st_ino == lock_ino and _fst.st_dev == lock_dev:
                    return pid
            except OSError:
                continue
    except OSError:
        return None
    return None

def daemon_pid():
    """常驻 collector pid: 单写者锁真持有者优先 (本数据目录单写者的最强证据,
    pidfile 指向活着的异实例 collector 时不得盖过它, 否则 start 误认/stop 误杀);
    无持有者时回退认 pidfile (fd 无权限/锁文件陈旧等场景 pidfile 仍可用)。"""
    holder = _lock_holder_pid()
    if holder:
        return holder
    pid = _read_pidfile()
    if not (pid and _pid_is_collector_watch(pid)):
        return None
    # 回退收紧: 锁文件可读且记录 pid 与 pidfile 不一致时, pidfile 指的是异实例
    # (本目录写者已死/不存在), 不认——否则 stop 后残留异实例 pid 会让 start
    # 误报 already-running 永不拉起。锁记录正是 pidfile pid 时 (fd 无权限场景)
    # 回退仍可用; 锁文件缺失/不可读/内容坏时也保留回退。
    try:
        recorded = int(COLLECTOR_LOCK.read_text().strip())
    except Exception:
        recorded = None
    if recorded is not None and recorded != pid:
        return None
    return pid

def _write_pidfile(pid):
    atomic_write(PIDFILE, f"{int(pid)}\n".encode("utf-8"))

def _heal_pidfile(pid):
    if _read_pidfile() != pid:
        _write_pidfile(pid)

def _clear_stale_pidfile(expect):
    """只删仍等于 expect 的陈旧 pidfile, 不误删别人刚写的新 pid。"""
    if expect is not None and _read_pidfile() == expect and not _pid_is_collector_watch(expect):
        PIDFILE.unlink(missing_ok=True)
        return True
    return False

class _start_lock:
    """--start-watch/--stop-watch 全程串行: 查活->拉起->写 pidfile 不可交错。
    两个并发 start 时后到者等前者完事再查, 只会看到 already-running。"""
    def __enter__(self):
        DATA.mkdir(parents=True, exist_ok=True)
        self._fd = open(START_LOCK, "a+")
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self
    def __exit__(self, *exc):
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            self._fd.close()
        return False

def _snapshot_loop(action):
    """快照重产+发布常驻循环与 collector 同起同停, 结果如实带回不吞。"""
    script = HERE / "snapshot_loop.py"
    if not script.exists():
        return {"loop": "missing", "err": str(script)}
    r = run_step("snapshot-loop-" + action,
                 [sys.executable, str(script), "--" + action], timeout=120)
    try:
        return json.loads(r["out_full"] or r["out"])
    except Exception:
        return {"loop": action, "ok": r["ok"], "err": r["err"]}

def start_watch():
    with _start_lock():
        pid = daemon_pid()
        if pid:
            _heal_pidfile(pid)  # pidfile 被覆盖/丢失时按锁持有者修复, 不再拉第二个
            return {"watch": "already-running", "pid": pid, "out": str(SESSIONS),
                    "snapshotLoop": _snapshot_loop("start")}
        stale = _read_pidfile()
        log = open(LOGFILE, "ab")
        try:
            p = subprocess.Popen(
                [sys.executable, str(COLLECTOR), "--watch", str(WATCH_SEC), "--out", str(SPACE_SESSIONS),
                 "--mirror-out", str(SESSIONS), "--feed-out", str(SPACE_FEED)],
                stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        finally:
            log.close()
        # 只认拿到单写者锁的子进程才写 pidfile: 被 flock 拒退出的败者 (rc=3)
        # 绝不覆盖 pidfile; 首轮落盘最多等 60s (collector 单轮实测秒级)。
        confirmed = False
        first_fresh = False
        deadline = time.time() + 60
        while time.time() < deadline:
            if p.poll() is not None:
                break
            if not confirmed and _lock_holder_pid() == p.pid:
                confirmed = True
                _write_pidfile(p.pid)
            if SESSIONS.exists() and time.time() - SESSIONS.stat().st_mtime < STALE_SEC:
                first_fresh = True
                if confirmed:
                    break
            time.sleep(0.2)
        if confirmed and p.poll() is None:
            return {"watch": "started", "pid": p.pid, "alive": True,
                    "firstWriteFresh": first_fresh,
                    "out": str(SESSIONS), "log": str(LOGFILE), "intervalSec": WATCH_SEC,
                    "snapshotLoop": _snapshot_loop("start")}
        if p.poll() is None:
            # 活着却始终没拿到单写者锁: 身份不明不留孤儿, 停掉再报失败
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill(); p.wait(timeout=5)
            _clear_stale_pidfile(stale); _clear_stale_pidfile(p.pid)
            return {"watch": "start-failed", "pid": p.pid, "alive": False,
                    "reason": "子进程未拿到单写者锁已停掉, pidfile 未覆盖",
                    "out": str(SESSIONS), "log": str(LOGFILE)}
        # 子进程已退出 (多为单写者锁被占 rc=3): pidfile 不许写死 pid;
        # 真持有者在就认领修复, 没有就清陈旧 pidfile 如实报失败。
        holder = daemon_pid()
        if holder and holder != p.pid:
            _heal_pidfile(holder)
            return {"watch": "already-running", "pid": holder, "out": str(SESSIONS),
                    "spawnedPid": p.pid, "spawnedRc": p.returncode,
                    "snapshotLoop": _snapshot_loop("start")}
        _clear_stale_pidfile(stale); _clear_stale_pidfile(p.pid)
        return {"watch": "start-failed", "pid": p.pid, "alive": False,
                "rc": p.returncode, "reason": "collector 子进程退出, pidfile 不留死 pid",
                "out": str(SESSIONS), "log": str(LOGFILE)}

def stop_watch():
    with _start_lock():
        loop = _snapshot_loop("stop")
        pid = daemon_pid()
        if not pid:
            _clear_stale_pidfile(_read_pidfile())
            return {"watch": "not-running", "snapshotLoop": loop}
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            return {"watch": "stop-failed", "pid": pid, "confirmedDead": False,
                    "reason": "无权限发 SIGTERM (异用户进程), pidfile 保留",
                    "snapshotLoop": loop}
        # 等真退出才删 pidfile 报停; 没死保留 pidfile 明标, 不与新 start 交错双写
        deadline = time.time() + 20
        while time.time() < deadline and _pid_is_collector_watch(pid):
            time.sleep(0.2)
        if _pid_is_collector_watch(pid):
            return {"watch": "stop-failed", "pid": pid, "confirmedDead": False,
                    "reason": "SIGTERM 后 20s 仍在, pidfile 保留, 不要再 start 双写",
                    "snapshotLoop": loop}
        # 持有者已确认死且全程在串行锁内: pidfile 无条件清 (含残留异实例 pid,
        # 否则下次 start 回退误认异实例); 串行锁保证无并发 start 刚写的新 pid 被误删
        PIDFILE.unlink(missing_ok=True)
        return {"watch": "stopped", "pid": pid, "confirmedDead": True,
                "snapshotLoop": loop}

_info_cache = {}
def file_info(p, time_key=None):
    if not p.exists():
        return {"path": str(p), "exists": False}, None
    st = p.stat()
    key = (str(p), st.st_mtime_ns, st.st_size, time_key)
    hit = _info_cache.get(key)
    if hit is not None:
        info, d = hit
        info = dict(info)  # 调用方会往 info 里加字段, 不能污染缓存
        info["mtimeAgeSec"] = round(time.time() - st.st_mtime, 1)
        return info, d
    info = {"path": str(p), "exists": True, "bytes": st.st_size,
            "mtimeAgeSec": round(time.time() - st.st_mtime, 1),
            "sha256": sha256(p)[:16]}
    try:
        d = json.loads(p.read_text())
        info["parseOk"] = True
        if time_key and d.get(time_key):
            info[time_key] = d[time_key]
        _info_cache[key] = (dict(info), d)
        return info, d
    except Exception as e:
        info["parseOk"] = False
        info["parseErr"] = str(e)[:200]
        _info_cache[key] = (dict(info), None)
        return info, None

_secret_cache = {}
def secret_scan(p):
    p = Path(p)
    try:
        st = p.stat(); key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key is not None and key in _secret_cache:
        return _secret_cache[key]
    text = p.read_text(errors="ignore")
    n = sum(len(rx.findall(text)) for rx in SECRET_RES)
    if key is not None:
        _secret_cache[key] = n
    return n

def _dashboard_wire_ok(info, doc):
    """dashboard-live 接线闸: 必须存在/可解析/新鲜(<600s)/scanComplete=true/非空表。
    deferred 时本轮用上一份, 同样要求上一份在新鲜闸内且完整, 否则 wire ok=false。"""
    if not isinstance(doc, dict):
        return False
    ws = doc.get("workspaces")
    return bool(info.get("exists") and info.get("parseOk")
                and info.get("mtimeAgeSec", 1e9) < 600
                and doc.get("scanComplete") is True
                and isinstance(ws, list) and len(ws) > 0)

def console_wire(steps_ok):
    """接线步: 外部 console_wire.py 若已落地优先跑; 否则内置校验+清单。"""
    for cand in (Path(os.environ["CONSOLE_WIRE_PY"]),) if os.environ.get("CONSOLE_WIRE_PY") else ():
        if cand.exists():
            r = run_step("console_wire", [sys.executable, str(cand)])
            r["via"] = str(cand)
            return r
    files = {}
    ok = steps_ok
    s_info, s = file_info(SESSIONS, "generatedAt")
    q_info, q = file_info(QUOTA_LIVE, "fetched_at")
    o_info, o = file_info(ORCA_LIVE, "readAt")
    if s:
        s_info["counts"] = s.get("counts")
        s_info["waiting"] = len(s.get("waitingForYou") or [])
    if q:
        q_info["providers"] = {x["provider"]: x["ok"] for x in q.get("providers", [])}
        q_info["secretHits"] = secret_scan(QUOTA_LIVE)
        q_info["syncIdentical"] = QUOTA_SRC.exists() and sha256(QUOTA_SRC) == sha256(QUOTA_LIVE)
    if o:
        o_info["counts"] = {k: o.get(k) for k in
                            ("runCount", "messageCount", "terminalCount", "serverRunning")}
        o_info["sixLines"] = {x["line"]: x["status"] for x in o.get("sixLines", [])}
    c_info, c = file_info(COST_LIVE, "generatedAt")
    if c:
        c_info["ledgerRows"] = c.get("ledgerRows")
        c_info["activityMessages"] = (c.get("activity") or {}).get("totalMessages")
    x_info, x = file_info(CONTEXT_LIVE, "generatedAt")
    if x:
        x_info["counts"] = x.get("counts")
        x_info["approvalsPending"] = (x.get("counts") or {}).get("approvalsPending")
    rt_info, rt = file_info(REALTIME_LIVE, "generatedAt")
    if rt:
        rt_info["counts"] = rt.get("counts")
        rt_info["daemonRunning"] = (rt.get("daemon") or {}).get("running")
        rt_info["lastCheckedAt"] = rt.get("lastCheckedAt")
    bq_info, bq = file_info(BOT_QUOTA_LIVE, "checkedAt")
    if bq:
        bq_info["stale"] = bool(bq.get("stale"))
        bq_info["alerts"] = len(bq.get("alerts") or [])
        bq_info["fallbackCandidates"] = sum(1 for s in bq.get("seats", [])
                                            if s.get("status") == "fallback_candidate")
        ok = ok and not bq_info["stale"]  # stale 产出是事实, 但额度线本轮不可信要拉低接线 ok
    qh_info, qh = file_info(QUOTA_HIT_LIVE, "generatedAt")
    if qh:
        qh_info["hits"] = len(qh.get("hits") or [])
        qh_info["newThisScan"] = (qh.get("counts") or {}).get("newThisScan")
        qh_info["secretHits"] = secret_scan(QUOTA_HIT_LIVE)
        ok = ok and qh_info["secretHits"] == 0  # 溢出证据含转写本错误文本, 一样过密钥闸
    rv_info, rv = file_info(ROLLOVER_LIVE, "updatedAt")
    if rv:
        rv_info["counts"] = rv.get("counts")
        rv_info["pending"] = (rv.get("counts") or {}).get("pending")
        rv_info["injected"] = (rv.get("counts") or {}).get("injected")
        rv_info["secretHits"] = secret_scan(ROLLOVER_LIVE)  # 提案含会话标题/cwd/错误文本, 同过密钥闸
        ok = ok and rv_info["secretHits"] == 0
    sc_info, sc = file_info(SCORE_LEDGER_LIVE, "generatedAt")
    if sc:
        sc_info["counts"] = sc.get("counts")
        sc_info["entries"] = len(sc.get("entries") or [])
        sc_info["secretHits"] = secret_scan(SCORE_LEDGER_LIVE)  # 记分理由含错误文本, 同过密钥闸
        ok = ok and sc_info["secretHits"] == 0
    # Rust ledger/file-index 产物的真实读取方: 校验新鲜度+密钥闸, 摘要进接线清单。
    # 二进制未构建时两步明标跳过、文件可缺席(不拉低 ok); 文件在就必须新鲜且干净。
    ld_info, ld = file_info(LEDGER_LIVE, "generatedAt")
    if ld:
        rec = ld.get("reconcile") or {}
        ld_info["taskLedgerAvailable"] = bool(ld.get("taskLedgerAvailable"))
        ld_info["entriesCount"] = ld.get("entriesCount")
        ld_info["matched"] = rec.get("matched")
        ld_info["stateMismatch"] = rec.get("stateMismatch")
        ld_info["taskNotInLedger"] = rec.get("taskNotInLedger")
        ld_info["unreconciledCount"] = rec.get("unreconciledCount")
        ld_info["secretHits"] = secret_scan(LEDGER_LIVE)
    fi_info, fi = file_info(FILE_INDEX_LIVE, "generatedAt")
    if fi:
        fi_info["totalFiles"] = fi.get("totalFiles")
        fi_info["totalBytes"] = fi.get("totalBytes")
        fi_info["hash"] = fi.get("hash")
        fi_info["secretHits"] = secret_scan(FILE_INDEX_LIVE)
    db_info, db = file_info(DASHBOARD_LIVE, "generatedAt")
    if db:
        db_info["scanComplete"] = db.get("scanComplete")
        db_info["workspaces"] = len(db.get("workspaces") or [])
        db_info["workspaceTotalBytes"] = db.get("workspaceTotalBytes")
        # 不做 secret_scan: dashboard 只有目录名/大小, 目录名含 sk- 前缀会误报真密钥闸
    files = {"sessions-live.json": s_info, "quota-live.json": q_info,
             "orca-live.json": o_info, "cost-live.json": c_info,
             "context-live.json": x_info, "realtime-search-live.json": rt_info,
             "bot-quota-live.json": bq_info, "quota-hit-live.json": qh_info,
             "rollover-live.json": rv_info, "score-ledger.json": sc_info,
             "ledger-live.json": ld_info, "file-index-live.json": fi_info,
             "dashboard-live.json": db_info}
    for name, info in files.items():
        fresh = info.get("exists") and info.get("parseOk") and info.get("mtimeAgeSec", 1e9) < 600
        info["fresh"] = bool(fresh)
        if name in ("ledger-live.json", "file-index-live.json") and not info.get("exists"):
            continue  # console-core 未构建: 明标缺席, 不冒充也不误杀整轮
        ok = ok and bool(fresh)
        if name in ("ledger-live.json", "file-index-live.json"):
            ok = ok and info.get("secretHits", 0) == 0
    # dashboard 闸: 空表/过期/scanComplete=false/缺失都拉低 ok(deferred 用上一份同闸)
    db_info["dashboardGateOk"] = _dashboard_wire_ok(db_info, db)
    ok = ok and db_info["dashboardGateOk"]
    if q:
        ok = ok and q_info["secretHits"] == 0 and q_info["syncIdentical"]
    manifest = {"schema": "console-wire/v1", "wiredAt": now_iso(), "ok": ok,
                "collectorWatchPid": daemon_pid(), "files": files,
                "note": "控制台读数据目录 sessions-live/quota-live/orca-live/cost-live/context-live/"
                        "realtime-search-live/bot-quota-live/quota-hit-live/rollover-live/score-ledger/"
                        "ledger-live/file-index-live(Rust 产, 本清单+console-snapshot 摘要为读取方)/"
                        "dashboard-live(新鲜+scanComplete+非空才过闸); "
                        "collector --watch 常驻自刷 sessions (quota 节嵌 quota-live、bot-quota-live、"
                        "quota-hit-live 与 rollover-live), 记分随 refresh 刷, 其余靠 refresh.py 一键刷。"}
    tmp = Path(str(WIRE) + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    os.replace(tmp, WIRE)
    return {"step": "console_wire", "ok": ok, "via": "builtin-manifest",
            "out": str(WIRE), "files": files}

def status():
    s_info, s = file_info(SESSIONS, "generatedAt")
    if s:
        s_info["counts"] = s.get("counts")
    q_info, q = file_info(QUOTA_LIVE, "fetched_at")
    if q:
        q_info["providers"] = {x["provider"]: x["ok"] for x in q.get("providers", [])}
        q_info["secretHits"] = secret_scan(QUOTA_LIVE)
        q_info["syncIdentical"] = QUOTA_SRC.exists() and sha256(QUOTA_SRC) == sha256(QUOTA_LIVE)
    o_info, o = file_info(ORCA_LIVE, "readAt")
    if o:
        o_info["counts"] = {k: o.get(k) for k in
                            ("runCount", "messageCount", "terminalCount", "serverRunning")}
    c_info, c = file_info(COST_LIVE, "generatedAt")
    if c:
        c_info["ledgerRows"] = c.get("ledgerRows")
    x_info, x = file_info(CONTEXT_LIVE, "generatedAt")
    if x:
        x_info["counts"] = x.get("counts")
    rt_info, rt = file_info(REALTIME_LIVE, "generatedAt")
    if rt:
        rt_info["counts"] = rt.get("counts")
        rt_info["daemonRunning"] = (rt.get("daemon") or {}).get("running")
    bq_info, bq = file_info(BOT_QUOTA_LIVE, "checkedAt")
    if bq:
        bq_info["stale"] = bool(bq.get("stale"))
        bq_info["alerts"] = len(bq.get("alerts") or [])
    qh_info, qh = file_info(QUOTA_HIT_LIVE, "generatedAt")
    if qh:
        qh_info["hits"] = len(qh.get("hits") or [])
    rv_info, rv = file_info(ROLLOVER_LIVE, "updatedAt")
    if rv:
        rv_info["counts"] = rv.get("counts")
    sc_info, sc = file_info(SCORE_LEDGER_LIVE, "generatedAt")
    if sc:
        sc_info["counts"] = sc.get("counts")
    ld_info, ld = file_info(LEDGER_LIVE, "generatedAt")
    if ld:
        ld_info["taskLedgerAvailable"] = bool(ld.get("taskLedgerAvailable"))
        ld_info["entriesCount"] = ld.get("entriesCount")
        ld_info["unreconciledCount"] = (ld.get("reconcile") or {}).get("unreconciledCount")
    fi_info, fi = file_info(FILE_INDEX_LIVE, "generatedAt")
    if fi:
        fi_info["totalFiles"] = fi.get("totalFiles")
        fi_info["totalBytes"] = fi.get("totalBytes")
    db_info, db = file_info(DASHBOARD_LIVE, "generatedAt")
    if db:
        db_info["scanComplete"] = db.get("scanComplete")
        db_info["workspaces"] = len(db.get("workspaces") or [])
    sl_info, sl = file_info(DATA / "snapshot-loop-live.json", "lastCycleAt")
    if sl:
        _sl_pid = sl.get("pid")
        _sl_alive = False
        try:
            _cmd = Path(f"/proc/{int(_sl_pid)}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            _sl_alive = "snapshot_loop.py" in _cmd and "--watch" in _cmd
        except Exception:
            pass
        sl_info["daemonAlive"] = _sl_alive
        sl_info["stale"] = (not _sl_alive) or bool(sl.get("stale")) or sl_info.get("mtimeAgeSec", 999) > 2 * sl.get("intervalSec", 30)
        sl_info["cycles"] = sl.get("cycles")
        sl_info["lastError"] = sl.get("lastError")
    return {"at": now_iso(), "collectorWatchPid": daemon_pid(), "snapshotLoop": sl_info,
            "sessions": s_info, "quota": q_info, "orca": o_info, "cost": c_info,
            "context": x_info, "realtimeSearch": rt_info, "botQuota": bq_info,
            "quotaHit": qh_info, "rollover": rv_info, "scoreLedger": sc_info,
            "ledger": ld_info, "fileIndex": fi_info, "dashboard": db_info}

def _maybe_step(name, script, cmd=None, timeout=180):
    if script.exists():
        return run_step(name, cmd or [sys.executable, str(script)], timeout=timeout)
    return {"step": name, "ok": True, "skipped": f"{script.name} 不在", "out": "", "err": ""}

def _quota_provider_ids(doc):
    if not isinstance(doc, dict):
        return set()
    return {x.get("provider") for x in doc.get("providers") or []
            if isinstance(x, dict) and x.get("provider")}

def quota_overwrite_guard(dst, incoming):
    """quota-live 唯一写者守卫 (2026-12-19 条件1b): 旧链 (orca-trial
    refresh+旧 quota.py, 无 antigravity 读取器) 曾每轮镜像覆盖
    backend/data/quota-live.json, 把新链真读的 antigravity 行冲掉,
    seat_bindings check 恒点名 bingbu-1 额度未验。旧链 fetched_at
    更新鲜, 只比时间挡不住; 判据: incoming provider 集比 dst 现有
    少 (回退, 旧链签名) 或 fetched_at 更旧 -> 拒绝覆盖。失效态
    (stale/refreshFailed, 新链主动失效) 不走守卫。返回 (ok, err)。"""
    if not isinstance(incoming, dict):
        return False, "incoming 非 dict"
    if incoming.get("refreshFailed") or incoming.get("stale"):
        return True, ""
    try:
        cur = json.loads(Path(dst).read_text(encoding="utf-8"))
    except Exception:
        return True, ""  # dst 不存在/不可读: 无可保护的真读, 放行
    if not isinstance(cur, dict) or cur.get("refreshFailed") or cur.get("stale"):
        return True, ""
    missing = _quota_provider_ids(cur) - _quota_provider_ids(incoming)
    if missing:
        return False, ("provider 回退拒绝覆盖 (疑旧链镜像): 缺 "
                       + ",".join(sorted(missing)))
    def _ts(doc):
        v = doc.get("fetched_at") or doc.get("generatedAt")
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except Exception:
            return None
    ct, it = _ts(cur), _ts(incoming)
    if ct is not None and it is not None and it < ct:
        return False, f"fetched_at 更旧拒绝覆盖: {it.isoformat()} < {ct.isoformat()}"
    return True, ""

def _mirror_quota_to_backend():
    """2026-12-18 送达修复: DATA 被 CONSOLE_DATA_DIR 指到别处 (如旧 watchdog
    的 orca-trial) 时, quota-live 只落那一份, backend/data 那份无人刷停更
    (实测 14:14Z 起 5000+ 秒), freshness_probe/仓库版恒报 quota 停更。
    刷完镜像一份到 backend/data, generatedAt 用真 fetched_at 不造假。
    2026-12-19 条件1b: 镜像写入先过 quota_overwrite_guard, provider
    回退/时间更旧拒绝覆盖 (旧链镜像签名), 唯一写者口径见 AGENTS。
    返回 (ok, err); DATA 本就是 backend/data 时直接 ok。"""
    dst = BACKEND / "data" / "quota-live.json"
    if QUOTA_LIVE.resolve() == dst.resolve():
        return True, ""
    try:
        q = json.loads(QUOTA_LIVE.read_text(encoding="utf-8"))
        if not q.get("generatedAt"):
            q["generatedAt"] = q.get("fetched_at")
        q.setdefault("stale", False)
        ok, err = quota_overwrite_guard(dst, q)
        if not ok:
            return False, err
        atomic_write_json(dst, q)
        return True, ""
    except Exception as e:
        return False, str(e)[:300]

def _quota_chain(before_fetched):
    """有真实依赖的一条链, 内部串行: quota -> bot_quota -> collector -> context -> rollover。
    collector 嵌 quota/bot-quota 摘要, context 读本轮 sessions, rollover 读 context+台账。"""
    steps = []
    # 1) quota: 跑 quota.py -> 原子同步到 quota-live.json（优先走 Rust core quota-sync）
    core_bin = BACKEND / "core-rust/target/release/console-core"
    r = run_step("quota", [sys.executable, str(QUOTA_PY)])
    if r["ok"]:
        if core_bin.exists():
            cmd = [str(core_bin), "quota-sync", str(QUOTA_SRC), str(QUOTA_LIVE)]
            if isinstance(before_fetched, str) and before_fetched:
                cmd += ["--prev-fetched", before_fetched]
            qr = run_step("quota-sync-rust", cmd, timeout=15)
            try:
                qdoc = json.loads(qr["out"]) if qr["out"] else {}
            except Exception:
                qdoc = {}
            r["engine"] = "console-core-rust"
            r["fetched_at"] = qdoc.get("fetched_at")
            r["fetchedUpdated"] = bool(qdoc.get("fetchedUpdated"))
            r["secretHits"] = 1 if qdoc.get("secretHits") else 0
            r["syncIdentical"] = bool(qdoc.get("syncIdentical"))
            r["providers"] = qdoc.get("providers") or {}
            r["ok"] = bool(qr["ok"] and qdoc.get("ok"))
            if not r["ok"]:
                r["err"] = qdoc.get("error") or qr.get("err") or "quota-sync failed"
        else:
            try:
                q = json.loads(QUOTA_SRC.read_text())
                if not isinstance(q, dict) or not isinstance(q.get("providers"), list):
                    raise ValueError("invalid quota payload")
                fetched = q.get("fetched_at")
                r["fetched_at"] = fetched
                r["fetchedUpdated"] = isinstance(fetched, str) and fetched != before_fetched
                r["secretHits"] = secret_scan(QUOTA_SRC)
                if not r["fetchedUpdated"] or r["secretHits"]:
                    raise ValueError("unchanged quota timestamp or secret scan failed")
                # Reject future/old timestamps even if the source file just changed.
                dt = datetime.fromisoformat(fetched).astimezone()
                if not 0 <= (datetime.now(timezone.utc) - dt).total_seconds() <= 900:
                    raise ValueError("invalid quota timestamp")
                q["generatedAt"] = fetched; q["stale"] = False; atomic_write_json(QUOTA_LIVE, q)
                r["syncIdentical"] = json.loads(QUOTA_LIVE.read_text()).get("fetched_at") == fetched
                r["providers"] = {x["provider"]: x["ok"] for x in q["providers"]}
                r["ok"] = r["syncIdentical"]
            except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
                r["ok"] = False
                r["out"] = ""
                r["err"] = "quota output invalid: " + type(exc).__name__
    if r["ok"]:
        mok, merr = _mirror_quota_to_backend()
        r["backendMirror"] = mok
        if not mok:
            r["ok"] = False
            r["err"] = (r.get("err") or "") + f" quota 镜像 backend/data 失败: {merr}"
    steps.append(r)
    # Always invalidate the old live decision on refresh failure. Keep the
    # private source file unchanged; consumers must not act on stale readings.
    if not r["ok"]:
        atomic_write_json(QUOTA_LIVE, {"fetched_at": None, "generatedAt": None, "stale": True, "providers": [],
                                      "pending": {}, "refreshFailed": True})
    # Read only the synchronized live output, including explicit failure.
    steps.append(run_step("bot_quota", [sys.executable, str(BACKEND / "hud/bot_quota.py")],
                          env={**os.environ, "QUOTA_SRC": str(QUOTA_LIVE)}))
    # 2) collector: 常驻在跑且新鲜只验; 否则补跑一次
    pid = daemon_pid()
    age = time.time() - SESSIONS.stat().st_mtime if SESSIONS.exists() else None
    if pid and age is not None and age < STALE_SEC:
        steps.append({"step": "collector", "ok": True, "via": f"watch-daemon pid={pid}",
                      "ageSec": round(age, 1)})
    else:
        steps.append(run_step("collector",
                              [sys.executable, str(COLLECTOR), "--out", str(SPACE_SESSIONS),
                               "--mirror-out", str(SESSIONS), "--feed-out", str(SPACE_FEED)]))
    # 5) context: 真上下文水位+过线自动处置 (压缩派 worker, 本步只等快照)
    steps.append(run_step("context", [sys.executable, str(CONTEXT_GUARD), "--once"], timeout=180))
    # 5b) rollover: 带交接说明的会话迁移提案账 (只扫触发源出提案, 批准/执行由人;
    #     依赖本轮 sessions-live + context-live + bot-quota/quota-hit 台账)
    if ROLLOVER.exists():
        steps.append(run_step("rollover", [sys.executable, str(ROLLOVER), "--cycle"]))
    else:
        steps.append({"step": "rollover", "ok": True, "skipped": "rollover.py 不在",
                      "out": "", "err": ""})
    return steps

def _rust_all_enabled():
    return os.environ.get("REFRESH_RUST_ALL") != "0"

def _ledger_step_separate():
    tasks = os.environ.get("CHANNEL_TASKS_DB") or str(DATA / "channel-tasks.json")
    r = run_step("ledger-rust", [str(CORE_BIN), "ledger", tasks,
                                 str(SCORE_LEDGER_LIVE), str(LEDGER_LIVE)], timeout=30)
    r["engine"] = "console-core-rust"; r["outFile"] = str(LEDGER_LIVE)
    return r

def _index_cache_path():
    # 持久增量缓存: 放 data 目录(索引时 backend/data 被跳过, 缓存本身不进索引)
    return DATA / ".file-index.cache"

def _file_index_step_separate():
    r = run_step("file-index-rust", [str(CORE_BIN), "file-index", str(BACKEND.parent),
                                     str(FILE_INDEX_LIVE), "--limit", "500",
                                     "--cache", str(_index_cache_path())], timeout=30)
    r["engine"] = "console-core-rust"; r["outFile"] = str(FILE_INDEX_LIVE)
    return r

def _live_matches_subdoc(path, subdoc):
    """all 子文档无 ok 字段(ledger/file-index 失败只反映在落盘失败);
    以落盘文件与子文档 schema/generatedAt 一致为成功判据, 旧文件冒充不了。"""
    if not isinstance(subdoc, dict) or not subdoc.get("generatedAt"):
        return False
    try:
        doc = json.loads(Path(path).read_text())
    except Exception:
        return False
    return (isinstance(doc, dict)
            and doc.get("schema") == subdoc.get("schema")
            and doc.get("generatedAt") == subdoc.get("generatedAt"))

def _rust_all_final(before_fetched, include_snapshot, early_quota_ok):
    """终局单进程 console-core all 四段: quota 复验/ledger/file-index 并行,
    snapshot 段摘要由 Rust 用本轮内存结果回填(不旧一轮)。include_snapshot
    为 False(snapshot_loop 持锁)时 --only quota,ledger,file-index。
    子文档与落盘逐份对账; 对不上回退分段调用, 不断链。quota 段失败而
    早期 quota 已成功时尝试单独重跑 quota-sync 恢复 quota-live 并明标。"""
    tasks = os.environ.get("CHANNEL_TASKS_DB") or str(DATA / "channel-tasks.json")
    cmd = [str(CORE_BIN), "all", str(DATA),
           "--quota-src", str(QUOTA_SRC), "--quota-out", str(QUOTA_LIVE),
           "--tasks", tasks, "--score", str(SCORE_LEDGER_LIVE),
           "--ledger-out", str(LEDGER_LIVE),
           "--index-root", str(BACKEND.parent),
           "--index-out", str(FILE_INDEX_LIVE), "--limit", "500",
           "--index-cache", str(_index_cache_path())]
    if isinstance(before_fetched, str) and before_fetched:
        cmd += ["--prev-fetched", before_fetched]
    if not include_snapshot:
        cmd += ["--only", "quota,ledger,file-index"]
    r = run_step("rust-all-final", cmd, timeout=60)
    try:
        doc = json.loads(r.get("out_full") or "")
    except Exception:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    ledger_doc, index_doc = doc.get("ledger"), doc.get("fileIndex")
    snap_doc = doc.get("snapshot") if include_snapshot else None
    quota_doc = doc.get("quota") if isinstance(doc.get("quota"), dict) else {}
    quota_seg_ok = bool(quota_doc.get("ok"))
    snap_file_ok = True
    if include_snapshot:
        snap_file_ok = _live_matches_subdoc(DATA / "console-snapshot.json", snap_doc)
    steps = []
    if (_live_matches_subdoc(LEDGER_LIVE, ledger_doc)
            and _live_matches_subdoc(FILE_INDEX_LIVE, index_doc)
            and snap_file_ok):
        via = "console-core all(终局单进程四段)" if include_snapshot else \
            "console-core all(--only quota,ledger,file-index; snapshot_loop 持锁)"
        for name, sub, out in (("ledger-rust", ledger_doc, LEDGER_LIVE),
                               ("file-index-rust", index_doc, FILE_INDEX_LIVE)):
            steps.append({"step": name, "ok": True, "rc": r["rc"],
                          "sec": r["sec"], "secShared": True,
                          "engine": "console-core-rust", "via": via,
                          "allBuildMs": doc.get("buildMs"),
                          "buildMs": sub.get("buildMs"),
                          "generatedAt": sub.get("generatedAt"),
                          "outFile": str(out), "out": str(out), "err": ""})
        if include_snapshot:
            steps.append({"step": "core-rust-snapshot",
                          "ok": bool(snap_doc.get("ok")) if isinstance(snap_doc, dict) else False,
                          "rc": r["rc"], "sec": r["sec"], "secShared": True,
                          "engine": "console-core-rust", "via": via,
                          "allBuildMs": doc.get("buildMs"),
                          "quotaSegmentOk": quota_seg_ok,
                          "out": str(DATA / "console-snapshot.json"), "err": ""})
    else:
        steps = [_ledger_step_separate(), _file_index_step_separate()]
        if include_snapshot:
            steps.append(_snapshot_step())
        for st in steps:
            st["fallbackFromAll"] = (f"all rc={r['rc']} 子文档与落盘不一致或不可解析, "
                                     f"已回退分段调用; all err={r.get('err', '')[:200]}")
    if early_quota_ok and not quota_seg_ok:
        # 早期 quota 成功、终局复验失败: quota-live 可能已被写失效态, 单独恢复
        qr = run_step("quota-sync-restore",
                      [str(CORE_BIN), "quota-sync", str(QUOTA_SRC), str(QUOTA_LIVE)],
                      timeout=15)
        steps.append({"step": "quota-rust-all", "ok": bool(qr["ok"]),
                      "rc": qr["rc"], "sec": qr["sec"],
                      "engine": "console-core-rust",
                      "err": "" if qr["ok"] else
                      "终局 all quota 段复验失败且单独恢复 quota-sync 亦失败, "
                      "quota-live 为失效态: " + (quota_doc.get("error") or qr.get("err", ""))[:200],
                      "backendMirror": _mirror_quota_to_backend()[0],
                      "note": "早期 quota 成功但终局 all quota 段失败"
                              + ("; 已单独重跑 quota-sync 恢复 quota-live" if qr["ok"] else "")})
    return steps

def _score_ledger_lane():
    """score 写记分账本。all 开启时 ledger/file-index 不在本 lane 跑,
    由 refresh() 终局单进程 all 四段统一产出(等 quota/dashboard 等 lane
    齐了 snapshot 摘要才新鲜); REFRESH_RUST_ALL=0 时旧拓扑: 本 lane 产
    ledger, file-index 独立 lane, snapshot 终局单跑。"""
    steps = [_maybe_step("score", SCORE_LEDGER)]
    if _rust_all_enabled():
        return steps
    if not CORE_BIN.exists():
        steps.append({"step": "ledger-rust", "ok": True,
                      "skipped": "console-core 未构建(backend/core-rust 里 cargo build --release)"})
    else:
        steps.append(_ledger_step_separate())
    return steps

def _file_index_lane():
    """Rust file-index 索引仓库 -> file-index-live.json
    (读取方: console_wire 清单 + console-snapshot firstScreen.fileIndexLive 摘要)。
    仅 REFRESH_RUST_ALL=0 时单独成 lane; 默认已并入 score lane 的 all 单进程。"""
    if not CORE_BIN.exists():
        return [{"step": "file-index-rust", "ok": True,
                 "skipped": "console-core 未构建(backend/core-rust 里 cargo build --release)"}]
    return [_file_index_step_separate()]

# 与 backend/collector/dashboard.py 同口径(改一处改两处): 部门归类 + server 采样在
# refresh.py 组装, 重活 workspace 全量遍历走 Rust workspace-scan。
_DEPT_RULES = [
    ("尚书", ["scheduler", "cron", "agents-core"]),
    ("兵部", ["tools", "infra", "system"]),
    ("工部", ["console", "spaces", "avatars"]),
    ("中书", ["plans", "notes", "objectives"]),
    ("门下", ["inspect"]),
    ("刑部", ["audits"]),
    ("吏部", ["agents", "memory", "skills", "connectors"]),
    ("礼部", ["research", "docs", "user", "voice", "email"]),
    ("户部", ["cost", "budget", "quota"]),
]
_DEPT_ORDER = ["中书", "门下", "尚书", "工部", "兵部", "户部", "吏部", "礼部", "刑部", "未归类"]

def _dept_of(name):
    low = name.lower()
    for dept, keys in _DEPT_RULES:
        if any(k in low for k in keys):
            return dept
    return "未归类"

def _cpu_percent(sample=0.4):
    def read():
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
        return sum(parts), parts[3] + parts[4]
    t1, i1 = read(); time.sleep(sample); t2, i2 = read()
    dt, di = t2 - t1, i2 - i1
    return round(100 * (1 - di / dt), 1) if dt else 0.0

def _mem_info():
    d = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, _, v = line.partition(":")
            if v.split():
                d[k] = int(v.split()[0]) * 1024
    total, avail = d["MemTotal"], d.get("MemAvailable", d["MemFree"])
    return {"total": total, "used": total - avail, "available": avail,
            "swapTotal": d.get("SwapTotal", 0),
            "swapUsed": d.get("SwapTotal", 0) - d.get("SwapFree", 0)}

def _disk_info(path):
    st = os.statvfs(path)
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    return {"path": path, "total": total, "used": total - free, "free": free}

def _dashboard_budget():
    """REFRESH_DASHBOARD_BUDGET 容错: 非法/非正回退 120 并注明, 不抛错拖垮整路。"""
    raw = os.environ.get("REFRESH_DASHBOARD_BUDGET", "120")
    try:
        budget = int(raw)
        if budget <= 0:
            raise ValueError(raw)
        return budget, None
    except (TypeError, ValueError):
        return 120, f"REFRESH_DASHBOARD_BUDGET={raw!r} 非法, 回退 120"

def _valid_workspace_scan(scan):
    """Rust 输出形状校验: 缺键/类型错位(版本错位)一律判失败走 fallback, 不抛 KeyError。"""
    if not isinstance(scan, dict) or scan.get("ok") is False or scan.get("error"):
        return False
    if not isinstance(scan.get("scanComplete"), bool):
        return False
    if not isinstance(scan.get("scanSeconds"), (int, float)) or isinstance(scan.get("scanSeconds"), bool):
        return False
    if not isinstance(scan.get("workspaceTotalBytes"), (int, float)):
        return False
    tops = scan.get("workspaces")
    if not isinstance(tops, list) or not all(
            isinstance(w, dict) and isinstance(w.get("name"), str)
            and isinstance(w.get("bytes"), (int, float))
            and isinstance(w.get("files"), (int, float)) for w in tops):
        return False
    weights = scan.get("weights")
    if not isinstance(weights, dict) or not all(
            isinstance(weights.get(k), dict)
            and isinstance(weights[k].get("bytes"), (int, float))
            and isinstance(weights[k].get("count"), (int, float))
            for k in ("privacy", "important", "cleanable")):
        return False
    return isinstance(scan.get("cleanableItems"), list)

def _dashboard_rust():
    """Rust 并行全量扫描 + 本地组装 dashboard-live.json(与 dashboard.py collect() 同形状)。
    返回 step dict; 任何失败(异常/缺键/根不可读)返回 None 由调用方 fallback,
    且失败时绝不覆盖上一份 dashboard-live.json。"""
    try:
        from datetime import timedelta
        ws_root = Path(os.environ.get("CONSOLE_WORKSPACE_DIR", Path.home() / "workspace"))
        budget, budget_note = _dashboard_budget()
        t0 = time.time()
        r = run_step("dashboard", [str(CORE_BIN), "workspace-scan", str(ws_root),
                                   "--budget", str(budget)], timeout=budget + 60)
        if not r["ok"]:
            return None
        scan = json.loads(r["out_full"]) if r.get("out_full") else None
        if not _valid_workspace_scan(scan):
            return None
        tops = scan["workspaces"]
        for w in tops:
            w["dept"] = _dept_of(w["name"])
        depts = []
        for dept in _DEPT_ORDER:
            rows = [w for w in tops if w["dept"] == dept]
            depts.append({"dept": dept, "bytes": sum(w["bytes"] for w in rows),
                          "dirs": [w["name"] for w in rows]})
        cst = timezone(timedelta(hours=8))
        doc = {
            "schema": "console-dashboard/v1",
            "generatedAt": datetime.now(cst).isoformat(timespec="seconds"),
            "source": "console-core-rust workspace-scan 并行遍历 workspace + refresh.py 读 /proc/stat、/proc/meminfo、statvfs 组装(口径同 dashboard.py; cleanable 清单 Rust 全量排序取 Top50, dashboard.py 先截 500 再取, 清单口径不完全同)",
            "scanSeconds": round(scan["scanSeconds"], 1),
            "scanComplete": bool(scan["scanComplete"]),
            "skippedTopSymlinks": scan.get("skippedTopSymlinks", 0),
            "server": {
                "cpuPercent": _cpu_percent(), "cpuCores": os.cpu_count(),
                "loadAvg": [round(x, 2) for x in os.getloadavg()],
                "memory": _mem_info(),
                "diskHome": _disk_info(str(Path.home())), "diskRoot": _disk_info("/"),
            },
            "workspaceTotalBytes": scan["workspaceTotalBytes"],
            "workspaces": tops,
            "departments": depts,
            "deptRules": [{"dept": d, "keywords": k} for d, k in _DEPT_RULES],
            "weights": scan["weights"],
            "cleanable": {"items": scan["cleanableItems"],
                          "whitelist": "仅 __pycache__/.vite/.cache/tmp 目录内文件与超过 7 天的 .log/.tmp；隐私与重要类永不一键清"},
            "cleanChannel": "空间版不能直接删文件：界面发令只落账，由统筹跑 dashboard.py --clean-list 核对清单后 --clean --yes 执行并写日志",
        }
        atomic_write_json(DASHBOARD_LIVE, doc)
        step = {"step": "dashboard", "ok": doc["scanComplete"], "engine": "console-core-rust",
                "sec": round(time.time() - t0, 2), "scanSeconds": doc["scanSeconds"],
                "scanComplete": doc["scanComplete"],
                "workspaceTotalBytes": doc["workspaceTotalBytes"], "out": str(DASHBOARD_LIVE)}
        if budget_note:
            step["budgetNote"] = budget_note
        if not doc["scanComplete"]:
            step["err"] = "workspace-scan 未完整(超时或子目录不可读), scanComplete=false 明标失败"
        return step
    except Exception:
        return None

def _dashboard_py_fallback_ok(ws_root):
    """dashboard.py 硬编码扫 ~/workspace 并写 backend/data/dashboard-live.json;
    配置根/数据目录与之不一致时 fallback 会扫错根/写错处, 不许冒充成功。"""
    try:
        return (Path(ws_root).resolve() == (Path.home() / "workspace").resolve()
                and DASHBOARD_LIVE.resolve() == (BACKEND / "data" / "dashboard-live.json").resolve())
    except Exception:
        return False

def _dashboard_lane():
    """dashboard 全量遍历 ~/workspace(预算 120s)是 refresh 最重的一步, 且只是仪表盘页数据。
    上一份在新鲜闸(600s, 与 console_wire 同口径)内时后台跑、本轮明标 deferred 不冒充完成;
    缺失/过期或 REFRESH_DASHBOARD_SYNC=1 时同步跑完才返回。单实例: 上一轮后台还在跑不重复起。"""
    ws_root = Path(os.environ.get("CONSOLE_WORKSPACE_DIR", Path.home() / "workspace"))
    if not ws_root.is_dir():
        # 根不存在/配错: 明标失败, 不 fallback、不覆盖上一份 dashboard-live.json
        return [{"step": "dashboard", "ok": False, "engine": "none",
                 "err": f"workspace 根不存在或不是目录: {ws_root}; 未覆盖上一份 dashboard-live.json",
                 "out": str(DASHBOARD_LIVE)}]
    if CORE_BIN.exists() and os.environ.get("REFRESH_DASHBOARD_PY") != "1":
        r = _dashboard_rust()
        if r is not None:
            return [r]
    if not _dashboard_py_fallback_ok(ws_root):
        return [{"step": "dashboard", "ok": False, "engine": "none",
                 "err": "Rust workspace-scan 不可用/输出无效, 且 dashboard.py 硬编码根与数据目录"
                        "与当前配置不一致, fallback 会扫错根/写错处; 明标失败, 未覆盖上一份",
                 "out": str(DASHBOARD_LIVE)}]
    dash = BACKEND / "collector/dashboard.py"
    if not dash.exists():
        return [{"step": "dashboard", "ok": True, "skipped": "dashboard.py 不在", "out": "", "err": ""}]
    age = time.time() - DASHBOARD_LIVE.stat().st_mtime if DASHBOARD_LIVE.exists() else None
    if os.environ.get("REFRESH_DASHBOARD_SYNC") == "1" or age is None or age >= 600:
        return [run_step("dashboard", [sys.executable, str(dash)])]
    try:
        pid = int(DASHBOARD_PIDFILE.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        if "dashboard.py" in cmd:
            return [{"step": "dashboard", "ok": True, "deferred": True, "via": f"background pid={pid}",
                     "ageSec": round(age, 1), "note": "上一轮后台扫描未完, 本轮用上一份(新鲜闸内)"}]
    except Exception:
        pass
    log = open(DATA / "dashboard-bg.log", "ab")
    proc = subprocess.Popen([sys.executable, str(dash)], stdout=log, stderr=log,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    DASHBOARD_PIDFILE.write_text(str(proc.pid))
    return [{"step": "dashboard", "ok": True, "deferred": True, "via": f"background pid={proc.pid}",
             "ageSec": round(age, 1), "note": "全量扫描后台跑, 本轮用上一份(新鲜闸内), 扫完自动落盘"}]

def _snapshot_step():
    if CORE_BIN.exists():
        return run_step("core-rust-snapshot",
                        [str(CORE_BIN), "snapshot", str(DATA)], timeout=30)
    return {"step": "core-rust-snapshot", "ok": True,
            "skipped": "console-core 未构建(backend/core-rust 里 cargo build --release)"}

# 输出 steps 的固定顺序(与旧串行版一致, 新增两步插在 score/dashboard 后)
_STEP_ORDER = ["quota", "bot_quota", "collector", "orca", "cost", "context", "rollover",
               "realtime", "sansheng", "score", "ledger-rust", "dashboard",
               "file-index-rust", "console_wire", "core-rust-snapshot", "publish-web"]

def refresh():
    """并行管线: 只有 quota 链内部有依赖必须串行, 其余各步互不读对方本轮产物,
    并行跑子进程(多为等网络/扫盘, 线程等 subprocess 不占 GIL)。
    REFRESH_SERIAL=1 时退回全串行(排障/同口径对照)。"""
    t_start = time.time()
    before_fetched = None
    if QUOTA_SRC.exists():
        try:
            before_fetched = json.loads(QUOTA_SRC.read_text()).get("fetched_at")
        except Exception:
            pass
    lanes = [
        ("quota-chain", lambda: _quota_chain(before_fetched)),
        ("orca", lambda: [run_step("orca", [sys.executable, str(REFRESH_ORCA)])]),
        ("cost", lambda: [run_step("cost", [sys.executable, str(REFRESH_COST)])]),
        ("realtime", lambda: [_maybe_step("realtime", REALTIME_SEARCH)]),
        ("sansheng", lambda: [_maybe_step("sansheng", SANSHENG)]),
        ("score-ledger", _score_ledger_lane),
        ("dashboard", _dashboard_lane),
    ]
    if not _rust_all_enabled():
        # 默认 ledger+file-index 由终局单进程 all 产出, 不另起 lane
        lanes.append(("file-index", _file_index_lane))
    def run_lane(item):
        name, fn = item
        try:
            return fn()
        except Exception as e:  # 单路异常不拖垮整轮, 如实标失败
            return [{"step": name, "ok": False, "rc": None, "out": "", "err": str(e)[:600]}]
    serial = os.environ.get("REFRESH_SERIAL") == "1"
    if serial:
        lane_results = [run_lane(x) for x in lanes]
    else:
        with ThreadPoolExecutor(max_workers=len(lanes)) as ex:
            lane_results = list(ex.map(run_lane, lanes))
    by_step = {}
    for res in lane_results:
        for st in res:
            by_step[st["step"]] = st
    # 与常驻 snapshot_loop 同锁: 拿不到锁说明循环在保鲜 snapshot,
    # 终局 all 跳过 snapshot 段(--only)不双写, 其余三段照跑。
    _lock_fd = None
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        _lock_fd = os.open(DATA / ".snapshot-loop.lock", os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if _lock_fd is not None:
            os.close(_lock_fd)
        _lock_fd = None
    _skip = "常驻 snapshot_loop 在跑(flock 被占), 手动步跳过不双写, 快照由循环保鲜"
    try:
        if _rust_all_enabled():
            if CORE_BIN.exists():
                early_quota_ok = bool(by_step.get("quota", {}).get("ok"))
                for st in _rust_all_final(before_fetched, _lock_fd is not None,
                                          early_quota_ok):
                    by_step[st["step"]] = st
            else:
                _miss = "console-core 未构建(backend/core-rust 里 cargo build --release)"
                for _name in ("ledger-rust", "file-index-rust", "core-rust-snapshot"):
                    by_step[_name] = {"step": _name, "ok": True, "skipped": _miss}
            if _lock_fd is None:
                by_step["core-rust-snapshot"] = {
                    "step": "core-rust-snapshot", "ok": True, "skipped": _skip}
            # console_wire 读本轮 ledger/file-index/quota 新鲜度, 须在 all 后
            steps_ok = all(st["ok"] for st in by_step.values())
            by_step["console_wire"] = console_wire(steps_ok)
        elif _lock_fd is None:
            steps_ok = all(st["ok"] for st in by_step.values())
            by_step["console_wire"] = console_wire(steps_ok)
            by_step["core-rust-snapshot"] = {"step": "core-rust-snapshot", "ok": True, "skipped": _skip}
        else:
            steps_ok = all(st["ok"] for st in by_step.values())
            # console_wire 与 Rust snapshot 互不读对方产物, 并行收尾(旧拓扑)
            if serial:
                by_step["console_wire"] = console_wire(steps_ok)
                by_step["core-rust-snapshot"] = _snapshot_step()
            else:
                with ThreadPoolExecutor(max_workers=2) as ex:
                    f_wire = ex.submit(console_wire, steps_ok)
                    f_snap = ex.submit(_snapshot_step)
                    by_step["console_wire"] = f_wire.result()
                    by_step["core-rust-snapshot"] = f_snap.result()
        if _lock_fd is None:
            by_step["publish-web"] = {"step": "publish-web", "ok": True, "skipped": _skip}
        elif PUBLISH_WEB.exists():
            # publish 接 refresh 收尾 (P1): 快照产出后发布到页面同源根, 失败进 steps 留痕
            by_step["publish-web"] = run_step("publish-web", [sys.executable, str(PUBLISH_WEB)], timeout=60)
        else:
            by_step["publish-web"] = {"step": "publish-web", "ok": False, "rc": None,
                                      "out": "", "err": "publish_web.py 不在, 同源供给未发布"}
    finally:
        if _lock_fd is not None:
            os.close(_lock_fd)
    for st in by_step.values():
        st.pop("out_full", None)  # 完整 stdout 只供内部组装, 不进汇报 JSON
    steps = [by_step[n] for n in _STEP_ORDER if n in by_step]
    steps += [st for n, st in by_step.items() if n not in _STEP_ORDER]
    ok = all(s["ok"] for s in steps)
    # skipped 顶层显形: 缺二进制等明标跳过不许藏在 ok:true 里静默过。
    skipped = [s["step"] for s in steps if s.get("skipped")]
    print(json.dumps({"ok": ok, "skipped": skipped, "at": now_iso(), "wallSec": round(time.time() - t_start, 2),
                      "mode": "serial" if serial else "parallel",
                      "steps": steps, "status": status()}, ensure_ascii=False, indent=1))
    return 0 if ok else 1

def _selftest_dashboard():
    """回归自测(刑部审续3): 缺失根不覆盖/非法 budget/缺键 fallback/wire dashboard 闸。
    全在临时目录跑, 不动真实 data。用法: refresh.py --selftest-dashboard"""
    global CORE_BIN, BACKEND, DASHBOARD_LIVE, DASHBOARD_PIDFILE
    checks = []
    def check(name, cond):
        checks.append({"name": name, "ok": bool(cond)})
    saved = (CORE_BIN, BACKEND, DASHBOARD_LIVE, DASHBOARD_PIDFILE,
             os.environ.get("CONSOLE_WORKSPACE_DIR"),
             os.environ.get("REFRESH_DASHBOARD_BUDGET"),
             os.environ.get("REFRESH_DASHBOARD_SYNC"))
    orig_fallback_ok = globals()["_dashboard_py_fallback_ok"]
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            ws = td / "ws"; (ws / "proj").mkdir(parents=True)
            (ws / "proj" / "a.txt").write_text("12345")
            DASHBOARD_LIVE = td / "dashboard-live.json"
            DASHBOARD_PIDFILE = td / ".dashboard-bg.pid"
            os.environ["CONSOLE_WORKSPACE_DIR"] = str(ws)
            # 1) 非法 budget: 回退 120 并注明, Rust 路成功(真二进制在才测)
            os.environ["REFRESH_DASHBOARD_BUDGET"] = "abc"
            budget, note = _dashboard_budget()
            check("budget-abc-fallback-120", budget == 120 and note and "abc" in note)
            if CORE_BIN.exists():
                step = _dashboard_rust()
                check("budget-abc-rust-ok-with-note",
                      step and step["ok"] and step.get("budgetNote")
                      and json.loads(DASHBOARD_LIVE.read_text())["workspaceTotalBytes"] == 5)
            os.environ.pop("REFRESH_DASHBOARD_BUDGET", None)
            # 2) 缺失根: lane 明标失败且不覆盖上一份
            DASHBOARD_LIVE.write_text('{"sentinel": true}')
            os.environ["CONSOLE_WORKSPACE_DIR"] = str(td / "no-such-root")
            steps = _dashboard_lane()
            check("missing-root-fails-no-overwrite",
                  steps[0]["ok"] is False
                  and DASHBOARD_LIVE.read_text() == '{"sentinel": true}')
            os.environ["CONSOLE_WORKSPACE_DIR"] = str(ws)
            # 3) Rust 输出缺键: _dashboard_rust 返回 None, lane fallback 到 dashboard.py 成功
            fake_bin = td / "fake-core"
            fake_bin.write_text('#!/bin/sh\necho \'{"workspaces": []}\'\n')
            fake_bin.chmod(0o755)
            fake_backend = td / "backend"; (fake_backend / "collector").mkdir(parents=True)
            (fake_backend / "collector" / "dashboard.py").write_text(
                "import json, os\n"
                f"open({str(DASHBOARD_LIVE)!r}, 'w').write(json.dumps("
                "{'scanComplete': True, 'workspaces': [{'name': 'proj'}],"
                " 'workspaceTotalBytes': 5}))\n")
            CORE_BIN, BACKEND = fake_bin, fake_backend
            globals()["_dashboard_py_fallback_ok"] = lambda root: True
            os.environ["REFRESH_DASHBOARD_SYNC"] = "1"
            check("missing-keys-rust-returns-none", _dashboard_rust() is None)
            steps = _dashboard_lane()
            check("missing-keys-fallback-ok",
                  steps[0]["ok"] is True
                  and json.loads(DASHBOARD_LIVE.read_text())["scanComplete"] is True)
            # 4) wire dashboard 闸: 空表/过期/不完整不过, 新鲜完整过
            fresh = {"exists": True, "parseOk": True, "mtimeAgeSec": 10}
            stale = {"exists": True, "parseOk": True, "mtimeAgeSec": 9999}
            good = {"scanComplete": True, "workspaces": [{"name": "proj"}]}
            check("wire-dashboard-empty-fails",
                  not _dashboard_wire_ok(fresh, {"scanComplete": True, "workspaces": []}))
            check("wire-dashboard-stale-fails", not _dashboard_wire_ok(stale, good))
            check("wire-dashboard-incomplete-fails",
                  not _dashboard_wire_ok(fresh, {"scanComplete": False,
                                                  "workspaces": [{"name": "proj"}]}))
            check("wire-dashboard-good-passes", _dashboard_wire_ok(fresh, good))
            check("wire-dashboard-missing-fails",
                  not _dashboard_wire_ok({"exists": False}, None))
    finally:
        (CORE_BIN, BACKEND, DASHBOARD_LIVE, DASHBOARD_PIDFILE) = saved[:4]
        globals()["_dashboard_py_fallback_ok"] = orig_fallback_ok
        for key, val in zip(("CONSOLE_WORKSPACE_DIR", "REFRESH_DASHBOARD_BUDGET",
                             "REFRESH_DASHBOARD_SYNC"), saved[4:]):
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
    ok = all(c["ok"] for c in checks)
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=1))
    return 0 if ok else 1

def _selftest_rust_all():
    """回归自测: 终局 all 四段单进程/持久缓存/摘要新鲜/--only 跳 snapshot/
    缺二进制跳过/all 失败回退分段/REFRESH_RUST_ALL=0 旧拓扑。
    全在临时目录跑, 不动真实 data。用法: refresh.py --selftest-rust-all"""
    global CORE_BIN, BACKEND, DATA, LEDGER_LIVE, FILE_INDEX_LIVE, SCORE_LEDGER_LIVE, SCORE_LEDGER
    global QUOTA_SRC, QUOTA_LIVE
    checks = []
    def check(name, cond):
        checks.append({"name": name, "ok": bool(cond)})
    saved = (CORE_BIN, BACKEND, DATA, LEDGER_LIVE, FILE_INDEX_LIVE,
             SCORE_LEDGER_LIVE, SCORE_LEDGER, QUOTA_SRC, QUOTA_LIVE,
             os.environ.get("CHANNEL_TASKS_DB"), os.environ.get("REFRESH_RUST_ALL"))
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            BACKEND = td / "backend"; (BACKEND / "hud").mkdir(parents=True)
            DATA = BACKEND / "data"; DATA.mkdir()
            (td / "proj").mkdir(); (td / "proj" / "a.txt").write_text("12345")
            LEDGER_LIVE = DATA / "ledger-live.json"
            FILE_INDEX_LIVE = DATA / "file-index-live.json"
            SCORE_LEDGER_LIVE = DATA / "score-ledger.json"
            SCORE_LEDGER_LIVE.write_text(json.dumps(
                {"schema": "console-score-ledger/v1", "entries": [], "counts": {}}))
            SCORE_LEDGER = td / "no-score.py"  # score 步明标跳过, 不写真实账本
            QUOTA_SRC = BACKEND / "hud" / "quota.json"
            QUOTA_LIVE = DATA / "quota-live.json"
            # 生产形 quota 源: 无 generatedAt/stale, fetched_at 为当前
            QUOTA_SRC.write_text(json.dumps(
                {"fetched_at": datetime.now(timezone.utc).isoformat(),
                 "providers": [{"provider": "glm", "ok": True}]}))
            (DATA / "sessions-live.json").write_text(json.dumps(
                {"generatedAt": "2026-01-01T00:00:00Z", "sessions": [], "waitingForYou": []}))
            # 埋旧一轮 file-index, 验终局 all 的 snapshot 摘要不旧一轮
            FILE_INDEX_LIVE.write_text(json.dumps(
                {"schema": "console-file-index/v1", "generatedAt": "2026-01-01T00:00:00Z",
                 "totalFiles": 999, "totalBytes": 1, "hash": "stalehash", "byExt": {},
                 "recent": [], "largest": [], "files": []}))
            tasks = td / "channel-tasks.json"
            tasks.write_text(json.dumps({"tasks": {}}))
            os.environ["CHANNEL_TASKS_DB"] = str(tasks)
            os.environ.pop("REFRESH_RUST_ALL", None)
            # 1) 真二进制终局 all 四段: 落盘齐全+缓存持久+摘要新鲜
            if CORE_BIN.exists():
                check("score-lane-only-score-when-all",
                      {s["step"] for s in _score_ledger_lane()} == {"score"})
                steps = _rust_all_final(None, True, True)
                by = {s["step"]: s for s in steps}
                check("all-final-steps",
                      set(by) == {"ledger-rust", "file-index-rust", "core-rust-snapshot"})
                check("all-final-ok-via-all",
                      all(by[n]["ok"] and "all" in by[n].get("via", "") for n in by))
                ld = json.loads(LEDGER_LIVE.read_text())
                fi = json.loads(FILE_INDEX_LIVE.read_text())
                snap = json.loads((DATA / "console-snapshot.json").read_text())
                ql = json.loads(QUOTA_LIVE.read_text())
                check("all-final-files-match",
                      ld["generatedAt"] == by["ledger-rust"]["generatedAt"]
                      and fi["generatedAt"] == by["file-index-rust"]["generatedAt"]
                      and fi["totalFiles"] >= 1 and fi["totalFiles"] != 999)
                check("all-final-snapshot-summary-fresh",
                      snap["firstScreen"]["fileIndexLive"]["hash"] == fi["hash"]
                      and snap["firstScreen"]["fileIndexLive"]["totalFiles"] == fi["totalFiles"]
                      and snap["firstScreen"]["ledgerLive"]["generatedAt"] == ld["generatedAt"])
                check("all-final-quota-prodform",
                      ql.get("stale") is False and ql.get("generatedAt") == ql.get("fetched_at")
                      and by["core-rust-snapshot"].get("quotaSegmentOk") is True)
                check("all-final-cache-persisted", _index_cache_path().exists())
                # 2) --only 路径(include_snapshot=False): 不重写 snapshot
                snap_before = (DATA / "console-snapshot.json").read_text()
                steps = _rust_all_final(None, False, True)
                by = {s["step"]: s for s in steps}
                check("all-only-skips-snapshot",
                      set(by) == {"ledger-rust", "file-index-rust"}
                      and all(s["ok"] for s in steps)
                      and (DATA / "console-snapshot.json").read_text() == snap_before)
            # 3) 缺二进制: score lane 不产 ledger(终局 all 处明标跳过, 见 refresh())
            real_bin = CORE_BIN
            CORE_BIN = td / "no-console-core"
            check("missing-bin-score-lane-clean",
                  {s["step"] for s in _score_ledger_lane()} == {"score"})
            CORE_BIN = real_bin
            # 4) all 失败: 回退分段调用并注明(含 snapshot 分段)
            fake = td / "fake-core"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                "cmd = sys.argv[1]\n"
                "if cmd == 'all':\n"
                "    print('all boom', file=sys.stderr); sys.exit(1)\n"
                "if cmd == 'ledger':\n"
                "    open(sys.argv[4], 'w').write(json.dumps({'schema': 'console-task-ledger/v1', 'generatedAt': '2026-01-01T00:00:00Z'}))\n"
                "elif cmd == 'file-index':\n"
                "    open(sys.argv[3], 'w').write(json.dumps({'schema': 'console-file-index/v1', 'generatedAt': '2026-01-01T00:00:00Z', 'totalFiles': 1}))\n"
                "elif cmd == 'snapshot':\n"
                "    Path(sys.argv[2], 'console-snapshot.json').write_text(json.dumps({'schema': 'console-snapshot/v2', 'generatedAt': '2026-01-01T00:00:00Z', 'ok': True}))\n"
                "elif cmd == 'quota-sync':\n"
                "    open(sys.argv[3], 'w').write(json.dumps({'fetched_at': '2026-01-01T00:00:00Z', 'stale': False, 'providers': []}))\n"
                "print('{}')\n")
            fake.chmod(0o755)
            CORE_BIN = fake
            steps = _rust_all_final(None, True, False)
            by = {s["step"]: s for s in steps}
            check("all-fail-falls-back-separate",
                  by["ledger-rust"]["ok"] and by["file-index-rust"]["ok"]
                  and by["core-rust-snapshot"]["ok"]
                  and by["ledger-rust"].get("fallbackFromAll")
                  and json.loads(LEDGER_LIVE.read_text())["generatedAt"] == "2026-01-01T00:00:00Z")
            # 5) REFRESH_RUST_ALL=0: 旧拓扑 lane 只产 ledger, file-index 独立 lane
            os.environ["REFRESH_RUST_ALL"] = "0"
            steps = _score_ledger_lane()
            check("rust-all-off-old-lane",
                  {s["step"] for s in steps} == {"score", "ledger-rust"}
                  and _file_index_lane()[0]["ok"])
            os.environ.pop("REFRESH_RUST_ALL", None)
    finally:
        (CORE_BIN, BACKEND, DATA, LEDGER_LIVE, FILE_INDEX_LIVE,
         SCORE_LEDGER_LIVE, SCORE_LEDGER, QUOTA_SRC, QUOTA_LIVE) = saved[:9]
        for key, val in zip(("CHANNEL_TASKS_DB", "REFRESH_RUST_ALL"), saved[9:]):
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
    ok = all(c["ok"] for c in checks)
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=1))
    return 0 if ok else 1

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-watch", action="store_true")
    ap.add_argument("--stop-watch", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest-dashboard", action="store_true")
    ap.add_argument("--selftest-rust-all", action="store_true")
    a = ap.parse_args()
    if a.start_watch:
        print(json.dumps(start_watch(), ensure_ascii=False))
        return 0
    if a.stop_watch:
        print(json.dumps(stop_watch(), ensure_ascii=False))
        return 0
    if a.selftest_dashboard:
        return _selftest_dashboard()
    if a.selftest_rust_all:
        return _selftest_rust_all()
    if a.status:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    return refresh()

if __name__ == "__main__":
    sys.exit(main())
