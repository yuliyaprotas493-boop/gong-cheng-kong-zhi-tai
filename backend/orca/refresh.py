#!/usr/bin/env python3
"""控制台数据一键刷新: quota + collector + orca + console_wire。

落盘(控制台数据同级, 本目录):
  quota-live.json    <- ../hud/quota.py 产出 quota.json 原子同步
  quota-history.jsonl<- quota 同步+镜像成功后自动登记一行 (指南落地25,
                        scripts/quota_history.py, 幂等 skipped, 登记失败
                        fail-soft 明标在 quota 步 quotaHistory 不阻断刷新;
                        指南落地26: 失败 status 白名单收紧, 早期 quota
                        失败而终局 all quota 段独成功且落盘对账成立时
                        在 quota-rust-all 步补登记; 指南落地29: 登记
                        失败另经 learning_alarms emit 主动报警留痕
                        (默认 store, alarm_schedule 汇总/巡检可读);
                        指南落地31: 登记成功自动 resolve 本 probe 旧
                        告警, resolve 失败 fail-soft 明标不阻断;
                        指南落地32: resolve 带快照 CAS 条件锁内
                        比对, 快照后新失败 changed=CAS比对不符
                        未关不误关; 指南39 双真单计消歧)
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
# 指南落地25: quota 同步成功后自动登记 quota-history (scripts/quota_history.py,
# 指南落地23 写侧)。登记目录恒 backend/data (guide_metrics 读侧默认同目录;
# DATA 指别处时 _mirror_quota_to_backend 已把同快照镜像到 backend/data,
# 只登记这一份唯一 history, 不在 DATA 另起第二份读侧读不到的)。
QUOTA_HISTORY_PY = Path(os.environ.get(
    "QUOTA_HISTORY_PY", BACKEND.parent / "scripts/quota_history.py"))
# 指南落地29: 登记失败主动报警走既有 learning_alarms emit (不新建
# 第二套告警系统、不改 alarm_schedule): 默认 store 即
# backend/data/learning/alarms.jsonl, alarm_schedule summary/deliver
# 与巡检读同一份。QUOTA_HISTORY_ALARM_STORE 仅隔离/测试指向临时
# store; 生产不设走 learning_alarms 自身默认, 防读侧读不到。
LEARNING_ALARMS_PY = Path(os.environ.get(
    "LEARNING_ALARMS_PY", BACKEND.parent / "scripts/learning_alarms.py"))
QUOTA_HISTORY_ALARM_STORE = os.environ.get("QUOTA_HISTORY_ALARM_STORE")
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

def _collector_cmd(watch=False):
    """collector 命令: SESSIONS 与 SPACE_SESSIONS 同路径时不传 --mirror-out。
    CONSOLE_DATA_DIR 被钉到空间目录 (watchdog env) 时两路径重合,
    传同路径 mirror 会被 collector 拒启整线停摆 (2026-12-21 00:46 实证);
    同路径时主写即镜像, 省略不丢数据。"""
    cmd = [sys.executable, str(COLLECTOR)]
    if watch:
        cmd += ["--watch", str(WATCH_SEC)]
    cmd += ["--out", str(SPACE_SESSIONS)]
    if os.path.realpath(SESSIONS) != os.path.realpath(SPACE_SESSIONS):
        cmd += ["--mirror-out", str(SESSIONS)]
    cmd += ["--feed-out", str(SPACE_FEED)]
    return cmd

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
                _collector_cmd(watch=True),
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

# 指南落地26: 登记失败 status 白名单。真 quota_history.py 失败只出
# rejected (exit2 拒绝) / error (exit1 IO 错); failed 是本函数自造的
# 归一失败态。假脚本/版本错位自报 appended/skipped 却 rc!=0、未知
# status、非字符串 status 一律归 failed, 不透传假成功态。
_QUOTA_HISTORY_FAIL_RC = {"rejected": 2, "error": 1, "failed": None}
# 指南落地26返工 (刑部封驳): 键两侧可选引号 (JSON/字典 repr 形
# {"token": "…"}、{'token': '…'}、"api_key" = …、'api_key' = …、
# 键带空格/引号混排 " token " : …、转义引号 {\"token\": \"…\"}
# 全族打码); cookie 值吃分号链 (cookie: a=…; b=… 第二对不漏);
# Bearer 短值 (<16 字符 SECRET_RES 不覆盖) 单独打码。
# 返工2 (刑部复审窄封同族三形): ①敏感键干后允许后缀段
# (secret_key/token_value/password_hash/api_key_value/
# auth_token_value 等后缀复合键, [_-] 分隔段任意、紧贴后缀只认
# key/value/hash 等词表+复数 s/数字, 不吃中文诊断词如
# token 计数不一致 的后半 fetched_at 仍保留); ②cookie 复数键
# cookies (KV 表/cookie 专用式/词表同步, set-cookie(s) 同理);
# ③cookie 链段允许空格等号 (b = … / b= … / b =…), 链分隔
# 分号/逗号, 空格分隔的后续 k=v 对也吃。顺手同族: 反引号/弯
# 引号键与值、=>/->/:= 分隔、credential/session/pwd/auth/key
# 等敏感干 (author/secretary/keyboard 等词尾不合后缀表不误伤)。
_SENSITIVE_SUFFIX = (
    r"(?:[_-][A-Za-z0-9]+|key|value|hash|id|text|header|data|"
    r"url|uri|name|code|info|es|s|[0-9]+)*")
_SENSITIVE_KEY = (
    r"(endpoint|raw[\s_-]?keys?|detail|needs|authorization|cookies?|"
    r"access[\s_-]?token|api[\s_-]?key|access[\s_-]?key|"
    r"private[\s_-]?key|session|pwd|"
    r"\w*token|\w*secret|\w*password|\w*passwd|\w*credential|"
    r"\w*auth|\w*key)" + _SENSITIVE_SUFFIX)
_SENSITIVE_QUOTE = r"[\"'`“”‘’]"
_SENSITIVE_VALUE = (
    r"(\\?\"[^\"]*\\?\"|\\?'[^']*\\?'|`[^`]*`|“[^”]*”|‘[^’]*’|\S+)")
_SENSITIVE_KV_RE = re.compile(
    r"(?i)(?:\\?" + _SENSITIVE_QUOTE + r"\s*){0,2}\b" + _SENSITIVE_KEY +
    r"\b(?:\s*\\?" + _SENSITIVE_QUOTE + r"){0,2}"
    r"(\s*(?:=>|->|:=|[:=])\s*|\s+)" + _SENSITIVE_VALUE)
# cookie 链段: k=v 对等号两侧可有空格 (b = …/b= …/b =…), 裸段
# (无等号) 也吃 (夹带值安全优先, 与返工分号链取舍同口径)。
_COOKIE_SEGMENT = r"(?:[^;,\s=]+(?:\s*=\s*[^;,\s]+)?)"
_SENSITIVE_COOKIE_RE = re.compile(
    r"(?i)(?:\\?" + _SENSITIVE_QUOTE + r"\s*){0,2}"
    r"\b(?:set[_-])?cookies?" + _SENSITIVE_SUFFIX +
    r"\b(?:\s*\\?" + _SENSITIVE_QUOTE + r"){0,2}"
    r"(\s*(?:=>|->|:=|[:=])\s*|\s+)"
    r"(?:\\?\"[^\"]*\\?\"|\\?'[^']*\\?'|`[^`]*`|“[^”]*”|‘[^’]*’|"
    + _COOKIE_SEGMENT + r")"
    r"(?:\s*[;,]\s*(?:\\?\"[^\"]*\\?\"|\\?'[^']*\\?'|`[^`]*`|"
    r"“[^”]*”|‘[^’]*’|" + _COOKIE_SEGMENT + r")"
    r"|\s+[^;,\s=]+\s*=\s*[^;,\s]+)*[;,]?")
_BEARER_RE = re.compile(r"(?i)\bBearer\b\s*[:=]?\s*\S+")
_SENSITIVE_WORD_RE = re.compile(
    r"(?i)\b(endpoint|raw[_-]?keys?|detail|needs|authorization|"
    r"cookies?)(?:[_-][A-Za-z0-9]+)*\b")
_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://\S+")
_ABS_PATH_RE = re.compile(r"(?:/[A-Za-z0-9._~+-]+){2,}/?")
_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\[^\s\"']*")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")

def _sanitize_history_reason(value):
    """登记 reason 脱敏 (指南落地26): 只收字符串 (非字符串丢弃,
    防 dict/list 整包带 endpoint/raw_keys 泄漏); 剥控制符/换行;
    密钥形状/敏感键值/URL/本机绝对路径打码, 保留可诊断的其余文本
    (如 fetched_at 不可解析、quota-live 读不到)。返回 '' 表无可用。"""
    if not isinstance(value, str) or not value.strip():
        return ""
    s = _CONTROL_RE.sub(" ", value)
    for rx in SECRET_RES:
        s = rx.sub("[redacted]", s)
    s = _BEARER_RE.sub("[redacted]", s)
    s = _SENSITIVE_COOKIE_RE.sub("[redacted]", s)
    s = _SENSITIVE_KV_RE.sub("[redacted]", s)
    s = _SENSITIVE_WORD_RE.sub("[redacted]", s)
    s = _URL_RE.sub("[redacted]", s)
    s = _WIN_PATH_RE.sub("[path]", s)
    s = _ABS_PATH_RE.sub("[path]", s)
    return s.strip()[:300]

def register_quota_history(data_dir=None, script=None, timeout=15):
    """指南落地25: quota-live 同步成功后登记一行 quota-history。

    子进程跑 scripts/quota_history.py --data-dir <backend/data>
    (白名单/幂等 skipped 全靠它自身, 本函数不改口径、不回填)。
    fail-soft: 任何失败 (脚本不在/拒绝 exit2/IO 错/超时/输出不可解析)
    都只返回 {ok: False, status, reason, rc} 明标, 绝不抛错、
    不改 quota 步 ok、不阻断刷新主链, 也不假绿报 appended。
    成功返回 {ok: True, status: appended|skipped, fetched_at, 计数}。
    指南落地26: 成功须 rc0 且 status appended/skipped; 失败 status
    只许白名单真失败态且与 rc 配对 (rejected=2/error=1), 其余
    (appended/skipped 却 rc!=0、未知、非字符串、rc 不配对) 一律
    归 failed 且不回显原 status; reason 过脱敏才透传。"""
    script = Path(script) if script is not None else QUOTA_HISTORY_PY
    data_dir = Path(data_dir) if data_dir is not None else BACKEND / "data"
    try:
        if not script.exists():
            return {"ok": False, "status": "failed", "rc": None,
                    "reason": "quota_history.py 不在"}
        r = run_step("quota-history",
                     [sys.executable, str(script),
                      "--data-dir", str(data_dir)], timeout=timeout)
        try:
            doc = json.loads(r.get("out_full") or "")
        except Exception:
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        status = doc.get("status")
        rc = r.get("rc")
        if rc == 0 and status in ("appended", "skipped"):
            out = {"ok": True, "status": status, "rc": rc}
            fetched = doc.get("fetched_at")
            if isinstance(fetched, str):
                try:
                    datetime.fromisoformat(fetched.replace("Z", "+00:00"))
                    out["fetched_at"] = fetched
                except Exception:
                    pass  # 非 ISO 时间戳不透传 (防夹带敏感串)
            for k in ("providers_kept", "dropped_providers",
                      "dropped_lanes"):
                v = doc.get(k)
                if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                    out[k] = v
            reason = _sanitize_history_reason(doc.get("reason"))
            if reason:
                out["reason"] = reason
            return out
        if (isinstance(status, str) and status in _QUOTA_HISTORY_FAIL_RC
                and status != "failed"
                and _QUOTA_HISTORY_FAIL_RC[status] == rc):
            fail_status = status
            note = ""
        else:
            fail_status = "failed"
            note = (f"quota_history rc={rc} 自报状态不在失败白名单"
                    f"或与退出码不配对, 已归 failed")
        reason = (_sanitize_history_reason(doc.get("reason"))
                  or _sanitize_history_reason(r.get("err"))
                  or note
                  or f"quota_history rc={rc} 输出不可解析")
        if note and note not in reason:
            reason = f"{note}; {reason}"[:300]
        return {"ok": False, "status": fail_status,
                "rc": rc, "reason": reason}
    except Exception as e:  # fail-soft 兜底: 登记失败不拖垮刷新
        return {"ok": False, "status": "failed", "rc": None,
                "reason": f"登记异常: {type(e).__name__}"[:300]}

def _alarm_quota_history_failure(result, fetched_at=None, script=None,
                                 store=None, timeout=15):
    """指南落地29: quota-history 登记失败主动报警留痕 (fail-soft)。

    子进程跑 scripts/learning_alarms.py emit, 落既有告警 store
    (默认 backend/data/learning/alarms.jsonl; alarm_schedule 的
    summary/deliver 与巡检读同一份, 不新建第二套、不改其代码)。
    去重口径: probe=quota-history-register, reading=
    "status=<白名单status> fetched_at=<ISO|unknown>", learning_alarms
    指纹=probe+reading, 故同 fetched_at+status 只更新 count/last_seen
    不重复建条刷屏; 不同快照 fetched_at 不同各建一条 (每份未登记
    快照是独立事实); fetched_at 缺失/非 ISO 归 unknown 桶同 status
    合并一条防刷屏, 不回显原值。reason 过既有脱敏才进 needs,
    status 只认白名单其余归 failed, 不回显密钥/路径原文 (emit 输出
    含 store 路径只解析 ok/duplicate 不透传)。
    成功 (ok=True) 不写报警直接返回 None; 报警本身失败 (脚本不在/
    emit 非0/输出不可解析/异常) 只把 alarm={ok:False,reason} 明标
    回 result 并打 stderr, 绝不抛错、不翻步 ok、不阻断刷新。"""
    if not isinstance(result, dict) or result.get("ok"):
        return None
    status = result.get("status")
    if status not in ("failed", "rejected", "error"):
        status = "failed"
    fetched = "unknown"
    if isinstance(fetched_at, str) and fetched_at:
        try:
            datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
            fetched = fetched_at
        except Exception:
            pass  # 非 ISO 不透传 (防夹带敏感串), 归 unknown 桶
    reason = _sanitize_history_reason(result.get("reason")) \
        or "quota-history 登记失败 (无可用 reason)"
    script = Path(script) if script is not None else LEARNING_ALARMS_PY
    store = store if store is not None else QUOTA_HISTORY_ALARM_STORE
    try:
        if not script.exists():
            raise FileNotFoundError("learning_alarms.py 不在")
        cmd = [sys.executable, str(script), "emit",
               "--probe", "quota-history-register",
               "--reading", f"status={status} fetched_at={fetched}",
               "--threshold", "appended|skipped",
               "--category", "额度", "--severity", "warning",
               "--auto-handled",
               "refresh fail-soft 明标 quotaHistory+stderr, 未阻断刷新",
               "--needs",
               f"户部核 quota-history 登记失败 status={status} "
               f"fetched_at={fetched}: {reason}"[:300]]
        if store:
            cmd += ["--store", str(store)]
        r = run_step("quota-history-alarm", cmd, timeout=timeout)
        try:
            doc = json.loads(r.get("out_full") or "")
        except Exception:
            doc = {}
        if r.get("rc") == 0 and isinstance(doc, dict) and doc.get("ok"):
            result["alarm"] = {"ok": True,
                               "probe": "quota-history-register",
                               "duplicate": bool(doc.get("duplicate"))}
        else:
            note = (_sanitize_history_reason(r.get("err"))
                    or f"learning_alarms emit rc={r.get('rc')} "
                       f"输出不可解析")
            result["alarm"] = {"ok": False, "reason": note}
            print(f"quota-history 登记失败报警写失败 (fail-soft "
                  f"不阻断刷新): {note}", file=sys.stderr)
    except Exception as e:  # 报警写失败本身 fail-soft 明标不崩
        note = ("learning_alarms.py 不在"
                if isinstance(e, FileNotFoundError)
                else f"报警异常: {type(e).__name__}")
        result["alarm"] = {"ok": False, "reason": note}
        print(f"quota-history 登记失败报警写失败 (fail-soft "
              f"不阻断刷新): {note}", file=sys.stderr)
    return result["alarm"]


def _resolve_quota_history_alarms(result, script=None, store=None,
                                  timeout=15):
    """指南落地31: 登记成功后自动 resolve 本 probe 旧告警 (fail-soft)。

    复用既有机制不新建第二套账: 子进程跑 scripts/learning_alarms.py
    list 取快照, 只挑 probe=quota-history-register 且未处置
    (open/acked) 的 id 逐条 resolve --by/--resolution, 与
    alarm_schedule 只关 owned probe 旧条同口径。快照 id 之外
    (list 后新发的人工/其他 probe 告警) 绝不关; list 输出含他人
    告警详情只解析 id/probe/status 与 CAS 快照字段不透传。仅登记
    成功 (ok 且 status=appended/skipped) 才动; store 文件不存在即
    从未报警、无旧条可关, 直接返回 None 不调用 list (不建
    lock/目录垃圾); 无匹配旧条同样返回 None 不写任何条目、不加
    字段。真关了才明标 alarmResolve={ok,probe,resolved};
    list/resolve 失败 (脚本不在/非0/输出不可解析/异常) fail-soft
    明标 alarmResolve={ok:False,resolved,reason}+stderr, 已关的
    照实计, 绝不抛错、不翻 quota 步 ok、不阻断刷新 (下轮成功再
    重试)。
    指南落地32 原子条件关闭: 快照带 count/last_seen/reopen_count
    传 resolve --expect-*, learning_alarms 在 store 锁内比对,
    list 后同指纹新失败 (duplicate/reopen) changed=true 不关、
    不计 resolved, 明标 skippedChanged; changed 语义是 CAS
    比对不符=快照后记录被改动、本轮未关闭 (指南39 澄清,
    skippedCasMismatch 为同值别名字段, 旧 skippedChanged
    保留兼容), 是新失败真实发生的预期保护结果非故障,
    alarmResolve.ok 仍 True (resolved 照实计、计数>0 时才加
    字段, 全 changed 时 resolved=0 不报已关), 下轮登记成功
    以新快照重试。changed 与 already_resolved 双真 (比对不符
    且现已他人关闭) 单计 skippedChangedAlreadyResolved
    (别名 skippedCasMismatchAlreadyResolved), 不混入
    skippedChanged 误示仍 open 待重试, 也不计 resolved 冒充
    本轮关; 仅 already_resolved 单计 skippedAlreadyResolved
    同理明标。快照字段
    缺失/畸形 fail-closed 绝不无条件关, 按失败明标
    ok=False+skippedInvalid+reason (与 changed 区分: 那是数据/
    版本问题不是新失败)。
    指南落地37: skippedInvalid>0 另 emit 一条同 probe
    reading=invalid-snapshot 的 critical/immediate 升级告警
    (指纹去重只更新 count 不刷屏, 结果明标 invalidEscalation,
    emit 失败 fail-soft 不翻登记 ok); invalid 消失的下轮成功
    resolve 一并 CAS 关该升级条, invalid 持续时绝不关它。
    指南落地40: 升级条自身快照畸形 (count 0/负/字符串/布尔、
    reopen_count 负/字符串/布尔、id 空等) 单独计
    skippedInvalidEscalation, 不 emit 原升级条 (防 duplicate
    崩/隐藏), 改 emit 同 probe reading=invalid-snapshot-meta
    二级 meta critical/immediate (去重, 明标
    invalidEscalationMeta, emit 失败 fail-soft 脱敏 reason 不翻
    登记 ok), alarmResolve ok=False 不 return None 假绿;
    skippedInvalid 并存时 invalidEscalation 明标未 emit 原因。
    meta 健康条在升级条畸形消失后随 invalid 消失一并 CAS 关,
    invalid 持续而畸形消失时也关 (条件已消失), 畸形持续时绝
    不关 meta。meta 自身畸形单计 skippedInvalidEscalationMeta
    明标 ok=False, 不计 skippedInvalid、不三级升级、不无条件
    关。计数为 0 不加字段, 正常形状不变。"""
    if (not isinstance(result, dict) or not result.get("ok")
            or result.get("status") not in ("appended", "skipped")):
        return None
    script = Path(script) if script is not None else LEARNING_ALARMS_PY
    store = store if store is not None else QUOTA_HISTORY_ALARM_STORE
    # 有效 store 路径镜像 learning_alarms resolve_store: 给 .jsonl
    # 文件用文件、给目录取其下 alarms.jsonl、不给走其默认
    # backend/data/learning/alarms.jsonl。仅作存在性预检防无旧条
    # 时 list 建 lock/目录; 真读写真相源仍是 learning_alarms。
    if store:
        store_path = Path(store).expanduser()
        if store_path.suffix != ".jsonl":
            store_path = store_path / "alarms.jsonl"
    else:
        store_path = BACKEND / "data/learning/alarms.jsonl"
    if not store_path.exists():
        return None
    resolved = 0
    skipped_changed = 0
    skipped_changed_already = 0  # 指南39: 双真单计, 不混 changed
    skipped_already = 0          # 指南39: 仅 already 明标
    skipped_invalid = 0
    # 指南落地40: 升级条/meta 自身畸形单独计数, 不混 skippedInvalid
    skipped_invalid_escalation = 0
    skipped_invalid_meta = 0
    invalid_escalation = None  # 指南落地37: invalid 升级告警结果
    invalid_escalation_meta = None  # 指南落地40: meta 升级结果

    def _skip_fields():
        # 指南39: changed=CAS 比对不符 (快照后被改动、未关),
        # skippedCasMismatch 同值别名消歧, 旧字段保留兼容;
        # 双真/仅 already 各自单计, 计数为 0 不加字段形状不变。
        return {
            **({"skippedChanged": skipped_changed,
                "skippedCasMismatch": skipped_changed}
               if skipped_changed else {}),
            **({"skippedChangedAlreadyResolved":
                skipped_changed_already,
                "skippedCasMismatchAlreadyResolved":
                skipped_changed_already}
               if skipped_changed_already else {}),
            **({"skippedAlreadyResolved": skipped_already}
               if skipped_already else {})}
    try:
        if not script.exists():
            raise FileNotFoundError("learning_alarms.py 不在")
        # list/resolve 的 --store 是子命令参数, 须跟在子命令后
        def _cmd(sub, *extra):
            cmd = [sys.executable, str(script), sub, *extra]
            if store:
                cmd += ["--store", str(store)]
            return cmd
        r = run_step("quota-history-alarm-list", _cmd("list"),
                     timeout=timeout)
        try:
            doc = json.loads(r.get("out_full") or "")
        except Exception:
            doc = {}
        if (r.get("rc") != 0 or not isinstance(doc, dict)
                or not doc.get("ok")
                or not isinstance(doc.get("alarms"), list)):
            note = (_sanitize_history_reason(r.get("err"))
                    or f"learning_alarms list rc={r.get('rc')} "
                       f"输出不可解析")
            raise RuntimeError(note)
        # 指南落地32: 快照须带 CAS 三字段且形状合法才准关;
        # 本 probe 未处置条字段缺失/畸形 fail-closed 不无条件
        # 关、计 skippedInvalid 明标 (不透传详情原文)。
        entries = []
        escalation_entries = []  # 指南落地37: 升级条自身单独收集
        meta_entries = []  # 指南落地40: meta 条单独收集
        for a in doc["alarms"]:
            if not (isinstance(a, dict)
                    and a.get("probe") == "quota-history-register"
                    and a.get("status") in ("open", "acked")):
                continue
            count, reopen = a.get("count"), a.get("reopen_count")
            last_seen = a.get("last_seen")
            try:
                datetime.fromisoformat(
                    str(last_seen).strip().replace("Z", "+00:00"))
                last_ok = isinstance(last_seen, str) \
                    and bool(last_seen.strip())
            except ValueError:
                last_ok = False
            if (isinstance(a.get("id"), str) and a["id"]
                    and isinstance(count, int)
                    and not isinstance(count, bool) and count >= 1
                    and isinstance(reopen, int)
                    and not isinstance(reopen, bool) and reopen >= 0
                    and last_ok):
                entry = (a["id"], count, last_seen.strip(), reopen)
                if a.get("reading") == "invalid-snapshot":
                    escalation_entries.append(entry)
                elif a.get("reading") == "invalid-snapshot-meta":
                    meta_entries.append(entry)
                else:
                    entries.append(entry)
            elif a.get("reading") == "invalid-snapshot":
                # 指南落地40: 升级条自身畸形单独计数 (旧口径不计
                # invalid 又靠 emit duplicate 更新, count 字符串
                # 会崩、reopen 畸形会被隐藏, invalid 消失后更永
                # 不关无浮现假绿), 下方改发 meta 浮现
                skipped_invalid_escalation += 1
            elif a.get("reading") == "invalid-snapshot-meta":
                # meta 自身畸形: 不计 skippedInvalid、不三级升级,
                # 明标计数 ok=False, 不无条件关
                skipped_invalid_meta += 1
            else:
                skipped_invalid += 1
        if not skipped_invalid and not skipped_invalid_escalation:
            # invalid 与升级条畸形均已消失: 升级条一并 CAS 关闭
            entries += escalation_entries
        if not skipped_invalid_escalation:
            # 升级条畸形已消失: meta 健康条一并 CAS 关闭 (invalid
            # 持续也关, meta 条件已消失); 畸形持续时绝不关 meta
            entries += meta_entries
        if (not entries and not skipped_invalid
                and not skipped_invalid_escalation
                and not skipped_invalid_meta):
            return None  # 成功无旧条: 不写垃圾、不加字段
        failures = []
        for alarm_id, count, last_seen, reopen in entries:
            rr = run_step(
                "quota-history-alarm-resolve",
                _cmd("resolve", "--id", alarm_id,
                     "--by", "refresh-quota-history",
                     "--resolution",
                     f"quota-history 登记已恢复 "
                     f"(status={result['status']}), 自动关闭旧告警",
                     "--expect-count", str(count),
                     "--expect-last-seen", last_seen,
                     "--expect-reopen-count", str(reopen)),
                timeout=timeout)
            try:
                rdoc = json.loads(rr.get("out_full") or "")
            except Exception:
                rdoc = {}
            if (rr.get("rc") == 0 and isinstance(rdoc, dict)
                    and rdoc.get("ok")
                    and isinstance(rdoc.get("changed", False), bool)):
                if rdoc.get("changed") and rdoc.get("already_resolved"):
                    # 双真 (指南39): CAS 比对不符且现已他人关闭,
                    # 非本轮关、无需下轮重试; 单计不混入
                    # skippedChanged (那表示仍 open 待重试),
                    # 也不计 resolved 冒充本轮关。
                    skipped_changed_already += 1
                elif rdoc.get("changed"):
                    # changed=CAS 比对不符 (快照后被改动): 没关、
                    # 不计 resolved, 明标计数, 下轮新快照重试
                    skipped_changed += 1
                elif rdoc.get("already_resolved"):
                    # 仅已被他人关: 非本轮关, 明标不冒充 resolved
                    skipped_already += 1
                else:
                    resolved += 1
            else:
                failures.append(
                    _sanitize_history_reason(rr.get("err"))
                    or f"learning_alarms resolve rc={rr.get('rc')} "
                       f"输出不可解析")
        def _emit_escalation(reading, auto_handled, needs):
            # 指南落地37/40: 升级/meta 告警 emit (稳定指纹去重);
            # 失败 fail-soft 明标脱敏 reason, 不翻登记 ok。
            # auto_handled/needs 只写计数与处置, 不回显畸形原文。
            er = run_step(
                "quota-history-alarm-invalid-escalation",
                _cmd("emit", "--probe", "quota-history-register",
                     "--reading", reading,
                     "--threshold", "invalid=0",
                     "--category", "其他", "--severity", "critical",
                     "--immediate", "--auto-handled", auto_handled,
                     "--needs", needs),
                timeout=timeout)
            try:
                edoc = json.loads(er.get("out_full") or "")
            except Exception:
                edoc = {}
            if (er.get("rc") == 0 and isinstance(edoc, dict)
                    and edoc.get("ok")):
                return {"ok": True, "probe": "quota-history-register",
                        "reading": reading,
                        "duplicate": bool(edoc.get("duplicate"))}
            return {"ok": False,
                    "reason": (_sanitize_history_reason(er.get("err"))
                               or f"learning_alarms emit "
                                  f"rc={er.get('rc')} 输出不可解析")}

        if skipped_invalid:
            failures.append(
                f"list 快照 {skipped_invalid} 条本 probe 告警 "
                "count、last_seen、reopen_count 缺失或畸形, "
                "fail-closed 未关闭")
            if skipped_invalid_escalation:
                # 升级条自身畸形: 不 emit 原条 (防 duplicate 崩/
                # 隐藏), 明标未 emit 原因, 改由下方 meta 浮现
                invalid_escalation = {
                    "ok": False,
                    "reason": "升级条自身快照畸形, 未 emit 原升级条 "
                              "(防 duplicate 崩/隐藏), 改发 meta "
                              "升级条浮现"}
            else:
                invalid_escalation = _emit_escalation(
                    "invalid-snapshot",
                    f"refresh 本轮 {skipped_invalid} 条快照 invalid "
                    "fail-closed 未关闭, alarmResolve ok=False 明标",
                    "刑部/户部核告警 store 快照字段为何畸形 "
                    "(count、last_seen、reopen_count 缺失或畸形致"
                    "旧告警关不掉)")
        if skipped_invalid_escalation:
            failures.append(
                f"list 快照 {skipped_invalid_escalation} 条 invalid "
                "升级条自身 count、last_seen、reopen_count 缺失或"
                "畸形, fail-closed 未关闭, 改发 meta 升级浮现")
            invalid_escalation_meta = _emit_escalation(
                "invalid-snapshot-meta",
                f"refresh 本轮 {skipped_invalid_escalation} 条升级条"
                "自身快照畸形 fail-closed 未关闭, 未 emit 原升级条, "
                "alarmResolve ok=False 明标",
                "刑部/户部核 invalid 升级条自身快照字段为何畸形 "
                "(升级条 count、reopen_count、id 畸形致其关不掉且"
                "原升级路径可能崩/被隐藏)")
        if skipped_invalid_meta:
            failures.append(
                f"list 快照 {skipped_invalid_meta} 条 invalid meta "
                "升级条自身 count、last_seen、reopen_count 缺失或"
                "畸形, fail-closed 未关闭 (不三级升级)")
        if failures:
            raise RuntimeError(failures[0])
        result["alarmResolve"] = {
            "ok": True, "probe": "quota-history-register",
            "resolved": resolved, **_skip_fields()}
    except Exception as e:  # resolve 失败本身 fail-soft 明标不崩
        note = ("learning_alarms.py 不在"
                if isinstance(e, FileNotFoundError)
                else _sanitize_history_reason(str(e))
                or f"旧告警关闭异常: {type(e).__name__}")
        result["alarmResolve"] = {
            "ok": False, "resolved": resolved, **_skip_fields(),
            **({"skippedInvalid": skipped_invalid}
               if skipped_invalid else {}),
            **({"skippedInvalidEscalation":
                skipped_invalid_escalation}
               if skipped_invalid_escalation else {}),
            **({"skippedInvalidEscalationMeta": skipped_invalid_meta}
               if skipped_invalid_meta else {}),
            **({"invalidEscalation": invalid_escalation}
               if invalid_escalation is not None else {}),
            **({"invalidEscalationMeta": invalid_escalation_meta}
               if invalid_escalation_meta is not None else {}),
            "reason": note}
        print(f"quota-history 旧告警自动关闭失败 (fail-soft "
              f"不阻断刷新): {note}", file=sys.stderr)
    return result["alarmResolve"]


def _quota_step(before_fetched):
    """quota 单步: 跑 quota.py -> 原子同步 quota-live.json -> 镜像/history。
    成功才推进 generatedAt(=fetched_at); 失败写 stale 明标 doc
    (generatedAt=None), 旧值不冒充新鲜。高标准验收9 从 _quota_chain
    抽出供 quota-only 车道复用, 行为与原链内一致。"""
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
        else:
            # 指南落地25: 原子同步+镜像成功后自动登记 quota-history 一行。
            # 结果嵌 quota 步 quotaHistory 字段 (不另起 step: 独立步 ok=False
            # 会翻 refresh 总 exit 违 fail-soft, ok=True 又假绿); 登记失败
            # 只明标 status/reason+stderr 日志, 不改 r["ok"] 不阻断主链。
            # 终局 all quota 段是同源同 fetched_at 复验, 已在此登记不重复。
            r["quotaHistory"] = register_quota_history()
            if not r["quotaHistory"]["ok"]:
                print(f"quota-history 登记失败 (fail-soft 不阻断刷新): "
                      f"{r['quotaHistory'].get('reason')}", file=sys.stderr)
                _alarm_quota_history_failure(r["quotaHistory"],
                                             r.get("fetched_at"))
            else:
                # 指南落地31: 登记恢复自动关本 probe 旧告警
                _resolve_quota_history_alarms(r["quotaHistory"])
    # Always invalidate the old live decision on refresh failure. Keep the
    # private source file unchanged; consumers must not act on stale readings.
    if not r["ok"]:
        atomic_write_json(QUOTA_LIVE, {"fetched_at": None, "generatedAt": None, "stale": True, "providers": [],
                                      "pending": {}, "refreshFailed": True})
    return r


def _quota_lane(before_fetched=None):
    """quota-only 车道 (高标准验收9 降龄): 只刷 quota 一步, 不跑全量
    refresh (dashboard/orca/cost 等车道)。live_producers_loop quota
    线程年龄闸触发、watchdog quota 线自愈共用。成功后把同一份
    quota-live 镜像到旧链 orca-trial/quota-live.json (旧 watchdog
    quota 线盯该文件, 镜像只在真刷新成功时写, 其 mtime 年龄与
    generatedAt 同步, 不掩盖停更; 旧 watchdog 300s 闸保留作本车道
    死亡时的兜底自愈)。镜像失败明标 oldChainMirror=false 不翻 ok
    (backend/data 才是真相源), 旧链将按其闸自愈。"""
    if before_fetched is None and QUOTA_SRC.exists():
        try:
            before_fetched = json.loads(QUOTA_SRC.read_text()).get("fetched_at")
        except Exception:
            before_fetched = None
    r = _quota_step(before_fetched)
    if r["ok"]:
        dst = (Path.home() / "workspace/goals/second-chance/work"
               / "orca-trial/quota-live.json")
        if dst.parent.is_dir() and dst.resolve() != QUOTA_LIVE.resolve():
            try:
                doc = json.loads(QUOTA_LIVE.read_text(encoding="utf-8"))
                ok, err = quota_overwrite_guard(dst, doc)
                if ok:
                    atomic_copy(QUOTA_LIVE, dst)
                r["oldChainMirror"] = bool(ok)
                if not ok:
                    r["oldChainMirrorErr"] = err
            except Exception as e:
                r["oldChainMirror"] = False
                r["oldChainMirrorErr"] = f"{type(e).__name__}: {e}"[:200]
    return r


def _quota_chain(before_fetched):
    """有真实依赖的一条链, 内部串行: quota -> bot_quota -> collector -> context -> rollover。
    collector 嵌 quota/bot-quota 摘要, context 读本轮 sessions, rollover 读 context+台账。"""
    steps = [_quota_step(before_fetched)]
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
        steps.append(run_step("collector", _collector_cmd()))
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
    早期 quota 已成功时尝试单独重跑 quota-sync 恢复 quota-live 并明标。
    指南落地26: 早期 quota 失败而终局 quota 段独成功且落盘对账成立
    (子文档 syncIdentical、quota-live 落盘 fetched_at 一致非失效态、
    镜像 backend/data 后回读一致) 时补登记 quota-history, 结果挂
    quota-rust-all 步 quotaHistory fail-soft 明标, 不翻步 ok/不阻断;
    早期已成功 (已登记) 时不重复登记, 幂等 skipped 亦防双写。"""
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
        _mok = _mirror_quota_to_backend()[0]
        _step = {"step": "quota-rust-all", "ok": bool(qr["ok"]),
                 "rc": qr["rc"], "sec": qr["sec"],
                 "engine": "console-core-rust",
                 "err": "" if qr["ok"] else
                 "终局 all quota 段复验失败且单独恢复 quota-sync 亦失败, "
                 "quota-live 为失效态: " + (quota_doc.get("error") or qr.get("err", ""))[:200],
                 "backendMirror": _mok,
                 "note": "早期 quota 成功但终局 all quota 段失败"
                         + ("; 已单独重跑 quota-sync 恢复 quota-live" if qr["ok"] else "")}
        if qr["ok"] and _mok:
            # 指南落地25: restore 同步成功后登记 (早期已登记则幂等 skipped,
            # 早期登记 fail-soft 失败则在此补登); 失败只明标不翻步 ok。
            _step["quotaHistory"] = register_quota_history()
            if not _step["quotaHistory"]["ok"]:
                print(f"quota-history 登记失败 (fail-soft 不阻断刷新): "
                      f"{_step['quotaHistory'].get('reason')}", file=sys.stderr)
                _alarm_quota_history_failure(
                    _step["quotaHistory"], quota_doc.get("fetched_at"))
            else:
                _resolve_quota_history_alarms(_step["quotaHistory"])
        steps.append(_step)
    elif not early_quota_ok and quota_seg_ok:
        # 指南落地26: 早期 quota 失败 (未登记) 而终局 all quota 段独
        # 成功: 落盘对账成立才补登记当时真快照, 不回填。早期已成功
        # 登记的轮次走不到这里 (early_quota_ok=True), 不重复登记;
        # quota_history 自身幂等 skipped 再防双写。登记/对账失败只
        # 明标 quotaHistory, 登记失败不翻步 ok、不阻断其余步。
        fetched = quota_doc.get("fetched_at")
        reconcile_err = ""
        if quota_doc.get("syncIdentical") is not True:
            reconcile_err = "终局 quota 子文档 syncIdentical 非 true"
        elif quota_doc.get("secretHits"):
            reconcile_err = "终局 quota 子文档 secretHits 非空"
        elif not isinstance(fetched, str) or not fetched:
            reconcile_err = "终局 quota 子文档缺 fetched_at"
        else:
            try:
                live = json.loads(QUOTA_LIVE.read_text(encoding="utf-8"))
            except Exception:
                live = None
            if not isinstance(live, dict):
                reconcile_err = "quota-live 落盘不可读/非对象"
            elif live.get("fetched_at") != fetched:
                reconcile_err = "quota-live 落盘 fetched_at 与子文档不一致"
            elif live.get("stale") or live.get("refreshFailed"):
                reconcile_err = "quota-live 落盘为失效态"
            elif not (isinstance(live.get("providers"), list)
                      and live["providers"]):
                reconcile_err = "quota-live 落盘 providers 为空/非列表"
        mirror_ok = False
        if not reconcile_err:
            mirror_ok, mirror_err = _mirror_quota_to_backend()
            if not mirror_ok:
                reconcile_err = f"quota 镜像 backend/data 失败: {mirror_err}"
            else:
                # 登记读 backend/data/quota-live.json: 回读核对镜像
                # 落盘确为本轮快照, 不登记陈旧/异轮文件。
                try:
                    mirrored = json.loads(
                        (BACKEND / "data" / "quota-live.json")
                        .read_text(encoding="utf-8"))
                except Exception:
                    mirrored = None
                if not (isinstance(mirrored, dict)
                        and mirrored.get("fetched_at") == fetched
                        and not mirrored.get("stale")
                        and not mirrored.get("refreshFailed")):
                    reconcile_err = "backend/data quota-live 回读与本轮快照不一致"
        _step = {"step": "quota-rust-all", "ok": not reconcile_err,
                 "rc": r["rc"], "sec": r["sec"],
                 "engine": "console-core-rust",
                 "err": _sanitize_history_reason(reconcile_err),
                 "backendMirror": mirror_ok,
                 "fetched_at": fetched if isinstance(fetched, str) else None,
                 "note": "早期 quota 失败但终局 all quota 段成功"
                         + ("; 落盘对账成立已补登记 quota-history"
                            if not reconcile_err else
                            "; 落盘对账不成立未登记")}
        if reconcile_err:
            _step["quotaHistory"] = {
                "ok": False, "status": "failed", "rc": None,
                "reason": _sanitize_history_reason(reconcile_err)
                          or "落盘对账不成立未登记"}
            # 对账不成立未登记同属登记失败面, 同 helper 报警不漏报
            _alarm_quota_history_failure(_step["quotaHistory"], fetched)
        else:
            _step["quotaHistory"] = register_quota_history()
            if not _step["quotaHistory"]["ok"]:
                print(f"quota-history 登记失败 (fail-soft 不阻断刷新): "
                      f"{_step['quotaHistory'].get('reason')}", file=sys.stderr)
                _alarm_quota_history_failure(_step["quotaHistory"], fetched)
            else:
                _resolve_quota_history_alarms(_step["quotaHistory"])
        steps.append(_step)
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

# ---- dashboard 分片轮扫增量扫描 (高标准验收8) ----
# 背景: 全量 workspace-scan 逐文件 stat 是瓶颈(实测 tools 158k 文件纯遍历 3.9s、
# stat 后 63-102s), 全量 >=120s 预算截断 scanComplete=false, 且闸900+周期120 使
# generatedAt 年龄锯齿 max1121s。改法: workspace 切单元(大顶按已知文件数递归拆
# 子目录, 单元目标 <=15000 文件), 单元按 hash 分 16 片; 每周期只真扫 1 片
# (Rust workspace-scan --units-file), 其余片用缓存聚合合并写 dashboard-live。
# generatedAt=合并时刻每周期推进; 数据滞后有界(轮扫周期)且明标:
# doc.scanMode/oldestShardAgeSec/shardCount, step 同步透传, 不拿合并时间冒充全量真扫。
# 覆盖校验: 片指纹=单元清单 hash, 单元增删/拆分使受影响片失效优先重扫;
# 覆盖不全(bootstrap 未完)不写 doc 不给假 0; 真扫未完整(scanComplete=false)
# 保留旧片缓存合并, doc partial=true/failedShards 点名且 scanComplete=false,
# 失败片下周期优先补扫; 真扫输出无效(scan=None: 旧二进制名字对不上/run 失败/
# 解析无效)不论缓存有无一律回退全量, 不用旧片刷新 generatedAt 假绿(刑部条件2)。
# 单片数据年龄: 16 片×写间隔约50-55s, 正常峰值约13-15分钟(实测749.9s 仍增长),
# oldestShardAgeSec 明标, 探针 >1200s warn。等价性: 静态树分片合并与全量一致。
# REFRESH_DASHBOARD_INCREMENTAL=0 回退全量 Rust 路径。

def _dash_env_int(name, default):
    try:
        v = int(os.environ.get(name, ""))
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default

def _dash_cache_path():
    return DASHBOARD_LIVE.with_name("dashboard-scan-cache.json")

def _dash_load_cache(ws_root):
    try:
        c = json.loads(_dash_cache_path().read_text(encoding="utf-8"))
        if isinstance(c, dict) and c.get("schema") == "console-dashboard-scan-cache/v1" \
                and c.get("root") == str(ws_root) and isinstance(c.get("shards"), dict):
            c.setdefault("splitHints", {})
            return c
    except Exception:
        pass
    return {"schema": "console-dashboard-scan-cache/v1", "root": str(ws_root),
            "shards": {}, "splitHints": {}, "pointer": 0}

def _dash_seed_top_files():
    """上一份 dashboard-live 的一级目录文件数, 仅作首次拆分估计, 不作数据。"""
    try:
        d = json.loads(DASHBOARD_LIVE.read_text(encoding="utf-8"))
        return {w["name"]: w.get("files", 0) for w in d.get("workspaces", [])
                if isinstance(w, dict) and isinstance(w.get("name"), str)}
    except Exception:
        return {}

def _dash_discover_units(ws_root, cache):
    """切单元: 已知文件数>阈值的目录递归拆子项; 符号链接/特殊文件跳过(同全量口径)。
    返回 (units, skipped_top_symlinks, known_files_by_unit)。"""
    split_files = _dash_env_int("REFRESH_DASHBOARD_SPLIT_FILES", 15000)
    known = {}
    for sh in cache.get("shards", {}).values():
        for rec in sh.get("units", []):
            if isinstance(rec, dict) and isinstance(rec.get("name"), str):
                known[rec["name"]] = rec.get("files", 0)
    for unit, files in (cache.get("splitHints") or {}).items():
        known[unit] = max(known.get(unit, 0), files or 0)
    # 父目录已知文件数=缓存子单元求和, 否则拆分后父目录变未知、单元集振荡
    _anc_sum = {}
    for unit, files in list(known.items()):
        parts = unit.split("/")
        for i in range(1, len(parts)):
            anc = "/".join(parts[:i])
            _anc_sum[anc] = _anc_sum.get(anc, 0) + (files or 0)
    for anc, files in _anc_sum.items():
        known[anc] = max(known.get(anc, 0), files)
    seed = _dash_seed_top_files()
    units = []
    skipped = 0
    def expand(rel, depth):
        path = ws_root / rel
        try:
            st = os.lstat(path)
        except OSError:
            units.append(rel)  # 消失竞态: 交 Rust 明标 complete=false, 不静默丢
            return
        import stat as _stat
        if _stat.S_ISLNK(st.st_mode) or not (_stat.S_ISDIR(st.st_mode) or _stat.S_ISREG(st.st_mode)):
            return  # 子级符号链接/特殊文件: 全量口径同样不计
        if _stat.S_ISDIR(st.st_mode) and depth < 8:
            files = known.get(rel, seed.get(rel) if "/" not in rel else None)
            if files is not None and files > split_files:
                try:
                    children = sorted(os.scandir(path), key=lambda e: e.name)
                except OSError:
                    units.append(rel)
                    return
                if children:
                    for ch in children:
                        if "\n" in ch.name:
                            units.append(rel)  # 名字含换行无法走 units-file, 整单元回退
                            return
                        expand(f"{rel}/{ch.name}", depth + 1)
                    return
        units.append(rel)
    for entry in sorted(os.scandir(ws_root), key=lambda e: e.name):
        if entry.is_symlink():
            skipped += 1
            continue
        if "\n" in entry.name:
            return None, skipped, known  # 无法分片, 调用方回退全量
        expand(entry.name, 0)
    return units, skipped, known

def _dash_shard_of(unit, n_shards):
    return int(hashlib.sha1(unit.encode("utf-8")).hexdigest()[:8], 16) % n_shards

def _dash_fingerprint(units):
    return hashlib.sha1("\n".join(sorted(units)).encode("utf-8")).hexdigest()

def _dash_scan_shard(ws_root, units, known, budget):
    """真扫一片: 大/未知单元先行。返回 scan dict 或 None(输出无效)。"""
    ordered = sorted(units, key=lambda u: (0, 0, u) if u not in known
                       else (1, -known[u], u))
    units_file = DASHBOARD_LIVE.with_name(".dashboard-units.txt")
    units_file.write_text("\n".join(ordered) + "\n", encoding="utf-8")
    r = run_step("dashboard", [str(CORE_BIN), "workspace-scan", str(ws_root),
                               "--budget", str(budget),
                               "--units-file", str(units_file)],
                 timeout=budget + 60)
    if not r["ok"] or not r.get("out_full"):
        return None
    try:
        scan = json.loads(r["out_full"])
    except Exception:
        return None
    if not _valid_workspace_scan(scan):
        return None
    names = [w.get("name") for w in scan["workspaces"]]
    if sorted(names) != sorted(units):
        return None  # 旧二进制不认 --units-file 时回全量表, 名字对不上即判无效回退
    return scan

def _dashboard_doc(scan, source, extra=None):
    from datetime import timedelta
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
        "source": source,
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
    if extra:
        doc.update(extra)
    return doc

def _dashboard_incremental(ws_root):
    """分片轮扫一周期。返回 step dict; None=增量路不可用, 调用方回退全量。"""
    if os.environ.get("REFRESH_DASHBOARD_INCREMENTAL") == "0":
        return None
    n_shards = _dash_env_int("REFRESH_DASHBOARD_SHARDS", 16)
    shard_budget = _dash_env_int("REFRESH_DASHBOARD_SHARD_BUDGET", 30)
    bootstrap_budget = _dash_env_int("REFRESH_DASHBOARD_BOOTSTRAP_BUDGET", 420)
    lock_path = DASHBOARD_LIVE.with_name(".dashboard-scan.lock")
    lock_f = open(lock_path, "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return {"step": "dashboard", "ok": True, "deferred": True,
                "engine": "console-core-rust-incremental",
                "note": "另一轮分片扫描持锁进行中, 本轮不重复扫, 用上一份"}
    t0 = time.time()
    try:
        cache = _dash_load_cache(ws_root)
        scanned_shards = []
        failed_shards = []
        attempted = set()  # (片号, 指纹): 同指纹失败本轮不重试, 拆分后指纹变才重试
        while True:
            units, skipped, known = _dash_discover_units(ws_root, cache)
            if units is None or not units:
                return None
            by_shard = {}
            for u in units:
                by_shard.setdefault(_dash_shard_of(u, n_shards), []).append(u)
            valid = {}
            invalid = []
            for idx, shard_units in by_shard.items():
                ent = cache["shards"].get(str(idx))
                if ent and ent.get("fingerprint") == _dash_fingerprint(shard_units) \
                        and ent.get("scanComplete"):
                    valid[idx] = ent
                else:
                    invalid.append(idx)
            if invalid:
                # 覆盖修复/bootstrap: 本轮内多片补齐(受 bootstrap 预算界),
                # 否则覆盖不全 doc 不更新, 年龄只会更差
                targets = [i for i in sorted(invalid)
                           if (i, _dash_fingerprint(by_shard[i])) not in attempted]
            elif not scanned_shards and not failed_shards:
                # 正常轮扫: 只真扫最旧一片
                targets = [min(valid, key=lambda i: valid[i].get("scannedAt", 0))]
            else:
                targets = []
            if not targets:
                break
            for idx in targets:
                if scanned_shards and time.time() - t0 > bootstrap_budget:
                    break
                attempted.add((idx, _dash_fingerprint(by_shard[idx])))
                scan = _dash_scan_shard(ws_root, by_shard[idx], known, shard_budget)
                if scan is None:
                    # 输出无效类(旧二进制名字对不上/run失败/解析无效): 不论
                    # 缓存有无一律回退全量。有缓存时保留旧片每周期刷新
                    # generatedAt 会使数据无限期停滞而探针假绿(刑部条件2);
                    # 未完整类(scanComplete=false)才走下方 partial 明标。
                    return None
                scanned_shards.append(idx)
                # 未完整单元记拆分提示, 下轮拆细再扫; 本片不入缓存冒充完整
                for w in scan["workspaces"]:
                    if not w.get("complete") and not w.get("notScanned") \
                            and w.get("files", 0) > 0:
                        cache["splitHints"][w["name"]] = max(
                            cache["splitHints"].get(w["name"], 0), w["files"])
                if scan["scanComplete"]:
                    cache["shards"][str(idx)] = {
                        "fingerprint": _dash_fingerprint(by_shard[idx]),
                        "scannedAt": time.time(),
                        "scanSeconds": scan["scanSeconds"],
                        "scanComplete": True,
                        "units": scan["workspaces"],
                        "weights": scan["weights"],
                        "cleanableItems": scan["cleanableItems"],
                        "workspaceTotalBytes": scan["workspaceTotalBytes"],
                    }
                    for u in by_shard[idx]:
                        cache["splitHints"].pop(u, None)
                    if idx in failed_shards:
                        failed_shards.remove(idx)
                elif idx not in failed_shards:
                    failed_shards.append(idx)
                atomic_write_json(_dash_cache_path(), cache)  # 每片落盘, bootstrap 中途可观测/可续
            if not invalid:
                break  # 正常轮扫一周期一片
            if time.time() - t0 > bootstrap_budget:
                break
            # 拆分/增删后单元集可能变化: 重新发现继续补齐, attempted 防同指纹死循环
        # 合并: 覆盖须完整, 否则不写 doc(不给假 0), 明标失败待下轮补齐
        units, skipped, known = _dash_discover_units(ws_root, cache)
        if units is None:
            return None
        by_shard = {}
        for u in units:
            by_shard.setdefault(_dash_shard_of(u, n_shards), []).append(u)
        missing = [idx for idx, su in by_shard.items()
                   if not (cache["shards"].get(str(idx), {}).get("fingerprint")
                           == _dash_fingerprint(su)
                           and cache["shards"][str(idx)].get("scanComplete"))]
        if missing:
            return {"step": "dashboard", "ok": False, "partial": True,
                    "engine": "console-core-rust-incremental",
                    "sec": round(time.time() - t0, 2),
                    "scannedShards": scanned_shards,
                    "failedShards": sorted(failed_shards),
                    "err": f"分片覆盖未齐(缺片{sorted(missing)}/{len(by_shard)}), "
                           "未覆盖上一份 dashboard-live.json, 下轮继续补齐"}
        now = time.time()
        top_map = {}
        weights = {k: {"bytes": 0, "count": 0}
                   for k in ("privacy", "important", "cleanable")}
        clean_items = []
        total = 0
        oldest_age = 0.0
        for idx in by_shard:
            ent = cache["shards"][str(idx)]
            oldest_age = max(oldest_age, now - ent.get("scannedAt", now))
            total += ent["workspaceTotalBytes"]
            for k in weights:
                weights[k]["bytes"] += ent["weights"][k]["bytes"]
                weights[k]["count"] += ent["weights"][k]["count"]
            clean_items.extend(ent["cleanableItems"])
            for rec in ent["units"]:
                top = rec["name"].split("/")[0]
                agg = top_map.setdefault(top, {"name": top, "bytes": 0, "files": 0,
                                               "nodeModulesBytes": 0, "complete": True})
                agg["bytes"] += rec["bytes"]
                agg["files"] += rec["files"]
                agg["nodeModulesBytes"] += rec.get("nodeModulesBytes", 0)
                agg["complete"] = agg["complete"] and bool(rec.get("complete"))
        clean_items.sort(key=lambda x: (-x["bytes"], x["path"]))
        tops = sorted(top_map.values(), key=lambda w: (-w["bytes"], w["name"]))
        # 本轮真扫未完整片存在时 scanComplete=false + partial 明标到 doc,
        # 不恒 true 假绿(刑部条件1); 正常轮扫 failed_shards 空才 true。
        scan = {"scanSeconds": round(time.time() - t0, 1),
                "scanComplete": not failed_shards,
                "skippedTopSymlinks": skipped, "workspaceTotalBytes": total,
                "workspaces": tops, "weights": weights,
                "cleanableItems": clean_items[:50]}
        extra = {"scanMode": "incremental-shard", "shardCount": len(by_shard),
                 "unitCount": len(units),
                 "partial": bool(failed_shards),
                 "failedShards": sorted(failed_shards),
                 "oldestShardAgeSec": round(oldest_age, 1),
                 "scannedShardsThisCycle": scanned_shards}
        doc = _dashboard_doc(
            scan,
            "console-core-rust workspace-scan 分片轮扫增量合并(每周期真扫1片, "
            "其余片缓存聚合; generatedAt 为合并时刻, 最旧片年龄见 oldestShardAgeSec, "
            "本轮真扫未完整见 partial/failedShards 且 scanComplete=false; "
            "口径同全量扫描, cleanable 清单各片 Top50 合并取 Top50)",
            extra)
        atomic_write_json(DASHBOARD_LIVE, doc)
        step = {"step": "dashboard", "ok": not failed_shards,
                "engine": "console-core-rust-incremental",
                "sec": round(time.time() - t0, 2),
                "scanComplete": not failed_shards,
                "partial": bool(failed_shards),
                "scanMode": "incremental-shard",
                "shardCount": len(by_shard), "unitCount": len(units),
                "scannedShards": scanned_shards,
                "failedShards": sorted(failed_shards),
                "oldestShardAgeSec": round(oldest_age, 1),
                "workspaceTotalBytes": total, "out": str(DASHBOARD_LIVE)}
        if failed_shards:
            step["err"] = (f"本轮真扫片{failed_shards}未完整, 已保留旧片缓存合并并明标, "
                           "下周期优先补扫; 数据滞后见 oldestShardAgeSec")
        return step
    finally:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_UN)
        except Exception:
            pass
        lock_f.close()

def _dashboard_py_fallback_ok(ws_root):
    """dashboard.py 硬编码扫 ~/workspace 并写 backend/data/dashboard-live.json;
    配置根/数据目录与之不一致时 fallback 会扫错根/写错处, 不许冒充成功。"""
    try:
        return (Path(ws_root).resolve() == (Path.home() / "workspace").resolve()
                and DASHBOARD_LIVE.resolve() == (BACKEND / "data" / "dashboard-live.json").resolve())
    except Exception:
        return False

def _dashboard_lane():
    """dashboard 分片轮扫增量(高标准验收8, 每周期真扫1片合并缓存);
    增量不可用时回退全量遍历 ~/workspace(预算 120s)。
    上一份在新鲜闸(600s, 与 console_wire 同口径)内时后台跑、本轮明标 deferred 不冒充完成;
    缺失/过期或 REFRESH_DASHBOARD_SYNC=1 时同步跑完才返回。单实例: 上一轮后台还在跑不重复起。"""
    ws_root = Path(os.environ.get("CONSOLE_WORKSPACE_DIR", Path.home() / "workspace"))
    if not ws_root.is_dir():
        # 根不存在/配错: 明标失败, 不 fallback、不覆盖上一份 dashboard-live.json
        return [{"step": "dashboard", "ok": False, "engine": "none",
                 "err": f"workspace 根不存在或不是目录: {ws_root}; 未覆盖上一份 dashboard-live.json",
                 "out": str(DASHBOARD_LIVE)}]
    if CORE_BIN.exists() and os.environ.get("REFRESH_DASHBOARD_PY") != "1":
        # 分片轮扫增量优先(高标准验收8); None=增量不可用才回退全量
        r = _dashboard_incremental(ws_root)
        if r is not None:
            return [r]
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
            # 1b) 分片轮扫增量与全量等价(高标准验收8): 静态树逐字段一致,
            # 改文件后轮扫满一轮再与全量一致; generatedAt/scanSeconds/source/server 除外
            if CORE_BIN.exists():
                ws2 = td / "ws2"
                (ws2 / "memory").mkdir(parents=True)
                (ws2 / "memory" / "note.md").write_text("12345")
                (ws2 / "proj" / "node_modules" / "pkg").mkdir(parents=True)
                (ws2 / "proj" / "node_modules" / "pkg" / "i.js").write_text("1234567")
                (ws2 / "proj" / "__pycache__").mkdir()
                (ws2 / "proj" / "__pycache__" / "x.pyc").write_text("123")
                (ws2 / "proj" / "secret-token.txt").write_text("12")
                (ws2 / "proj" / "old.log").write_text("1234")
                _old = time.time() - 8 * 86400
                os.utime(ws2 / "proj" / "old.log", (_old, _old))
                (ws2 / "topfile.txt").write_text("99")
                try:
                    os.symlink(ws2 / "proj", ws2 / "linkdir")
                except OSError:
                    pass
                os.environ["CONSOLE_WORKSPACE_DIR"] = str(ws2)
                os.environ["REFRESH_DASHBOARD_SHARDS"] = "3"
                os.environ["REFRESH_DASHBOARD_SPLIT_FILES"] = "2"
                def _cmp_fields(doc):
                    return {k: doc.get(k) for k in
                            ("scanComplete", "skippedTopSymlinks",
                             "workspaceTotalBytes", "workspaces", "departments",
                             "weights", "cleanable")}
                _full_step = _dashboard_rust()
                _full_doc = json.loads(DASHBOARD_LIVE.read_text())
                for _f in (DASHBOARD_LIVE, _dash_cache_path()):
                    try:
                        _f.unlink()
                    except OSError:
                        pass
                _inc_step = _dashboard_incremental(ws2)
                _inc_doc = json.loads(DASHBOARD_LIVE.read_text()) \
                    if DASHBOARD_LIVE.exists() else {}
                check("incremental-bootstrap-equiv-full",
                      bool(_full_step and _full_step["ok"] and _inc_step
                           and _inc_step["ok"]
                           and _inc_doc.get("scanMode") == "incremental-shard"
                           and _cmp_fields(_inc_doc) == _cmp_fields(_full_doc)))
                (ws2 / "proj" / "node_modules" / "pkg" / "i.js").write_text("123456789")
                for _ in range(3):
                    _dashboard_incremental(ws2)
                _inc_doc2 = json.loads(DASHBOARD_LIVE.read_text())
                _dashboard_rust()
                _full_doc2 = json.loads(DASHBOARD_LIVE.read_text())
                check("incremental-after-rotation-equiv-full",
                      _cmp_fields(_inc_doc2) == _cmp_fields(_full_doc2)
                      and _inc_doc2["workspaceTotalBytes"]
                      == _full_doc["workspaceTotalBytes"] + 2)
                # 1c) 轮扫真扫未完整: 保留旧片合并但 doc/step 明标 partial
                # +failedShards 且 scanComplete=false, 不恒 true 假绿(条件1);
                # 恢复真扫后 partial 清除。注入未完整类(scanComplete=false),
                # 输出无效类(scan=None)走 1d 回退全量, 两类不混。
                _orig_scan_shard = globals()["_dash_scan_shard"]
                try:
                    globals()["_dash_scan_shard"] = lambda *a, **k: {
                        "scanComplete": False, "workspaces": [],
                        "weights": {k2: {"bytes": 0, "count": 0} for k2 in
                                    ("privacy", "important", "cleanable")},
                        "cleanableItems": [], "workspaceTotalBytes": 0,
                        "scanSeconds": 0}
                    _fail_step = _dashboard_incremental(ws2)
                    _fail_doc = json.loads(DASHBOARD_LIVE.read_text())
                finally:
                    globals()["_dash_scan_shard"] = _orig_scan_shard
                _rec_step = _dashboard_incremental(ws2)
                _rec_doc = json.loads(DASHBOARD_LIVE.read_text())
                check("rotation-failure-partial-marked",
                      bool(_fail_step and _fail_step["ok"] is False
                           and _fail_doc.get("partial") is True
                           and _fail_doc.get("failedShards")
                           and _fail_doc["failedShards"]
                           == _fail_step.get("failedShards")
                           and _fail_doc.get("scanComplete") is False
                           and _fail_step.get("scanComplete") is False
                           and str(_fail_doc["failedShards"][0])
                           in _fail_step.get("err", "")
                           and _rec_step and _rec_step["ok"]
                           and _rec_doc.get("partial") is False
                           and _rec_doc.get("failedShards") == []
                           and _rec_doc.get("scanComplete") is True))
                # 1d) 有缓存时旧二进制(scan=None 名字对不上): 一律回退全量,
                # 不用旧片刷新 generatedAt 假绿(条件2)。先验增量返回 None
                # 且 doc 原样未动, 再验 lane 真回退全量 Rust 路。
                _doc_before = DASHBOARD_LIVE.read_text()
                try:
                    globals()["_dash_scan_shard"] = lambda *a, **k: None
                    _none_ret = _dashboard_incremental(ws2)
                    _doc_untouched = DASHBOARD_LIVE.read_text() == _doc_before
                    _lane_steps = _dashboard_lane()
                finally:
                    globals()["_dash_scan_shard"] = _orig_scan_shard
                _lane_doc = json.loads(DASHBOARD_LIVE.read_text())
                check("cache-exists-old-binary-fallback-full",
                      bool(_none_ret is None and _doc_untouched
                           and _lane_steps and _lane_steps[0]["ok"]
                           and _lane_steps[0].get("engine")
                           == "console-core-rust"
                           and "scanMode" not in _lane_doc
                           and _lane_doc["workspaceTotalBytes"]
                           == _full_doc2["workspaceTotalBytes"]))
                os.environ.pop("REFRESH_DASHBOARD_SHARDS", None)
                os.environ.pop("REFRESH_DASHBOARD_SPLIT_FILES", None)
                os.environ["CONSOLE_WORKSPACE_DIR"] = str(ws)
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
    ap.add_argument("--quota-only", action="store_true",
                    help="只刷 quota 一步 (高标准验收9 降龄车道)")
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
    if a.quota_only:
        step = _quota_lane()
        step.pop("out_full", None)
        print(json.dumps(step, ensure_ascii=False))
        return 0 if step.get("ok") else 1
    return refresh()

if __name__ == "__main__":
    sys.exit(main())
