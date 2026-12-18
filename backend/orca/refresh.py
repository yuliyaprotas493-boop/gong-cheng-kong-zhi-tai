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
  console-wire.json <- 接线清单
数据目录: 环境变量 CONSOLE_DATA_DIR, 默认 backend/data/。

顺序 quota 先于 collector: collector 会把 quota.json 摘要嵌进 sessions-live.json,
先刷 quota 才不嵌上一轮的旧值。常驻模式下 collector --watch 每 30s 自刷,
refresh 的 collector 步只验新鲜度(>90s 才补跑一次, 避免与 daemon 抢同一 .tmp)。

不改任何全局 hook 配置; 不读凭据; quota 只走连接器代理(见 quota.py)。
用法:
  python3 refresh.py               # 一键全刷 + 校验, 打印实测 JSON
  python3 refresh.py --start-watch # 起 collector --watch 30 常驻(单实例)
  python3 refresh.py --stop-watch  # 停常驻
  python3 refresh.py --status      # 只报各份 live 文件新鲜度/counts/daemon 状态
退出码: 0 全过; 1 有步失败或校验不过(细节在打印 JSON 里)。
"""
import argparse, hashlib, json, os, re, signal, subprocess, sys, time, tempfile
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
WIRE = DATA / "console-wire.json"
PIDFILE = DATA / ".collector-watch.pid"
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

def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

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
                "err": (r.stderr or "").strip()[-600:]}
    except Exception as e:
        return {"step": name, "ok": False, "rc": None,
                "sec": round(time.time() - t0, 2), "out": "", "err": str(e)[:600]}

def daemon_pid():
    """pidfile 指向且 cmdline 确为 collector --watch 才算常驻在跑。"""
    try:
        pid = int(PIDFILE.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        if "collector.py" in cmd and "--watch" in cmd:
            return pid
    except Exception:
        pass
    return None

def start_watch():
    pid = daemon_pid()
    if pid:
        return {"watch": "already-running", "pid": pid, "out": str(SESSIONS)}
    log = open(LOGFILE, "ab")
    p = subprocess.Popen(
        [sys.executable, str(COLLECTOR), "--watch", str(WATCH_SEC), "--out", str(SESSIONS)],
        stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    PIDFILE.write_text(str(p.pid))
    # 等首轮落盘(collector 单轮实测秒级), 最多 60s
    for _ in range(60):
        if SESSIONS.exists() and time.time() - SESSIONS.stat().st_mtime < STALE_SEC:
            break
        if p.poll() is not None:
            break
        time.sleep(1)
    return {"watch": "started", "pid": p.pid, "alive": p.poll() is None,
            "out": str(SESSIONS), "log": str(LOGFILE), "intervalSec": WATCH_SEC}

def stop_watch():
    pid = daemon_pid()
    if not pid:
        return {"watch": "not-running"}
    os.kill(pid, signal.SIGTERM)
    PIDFILE.unlink(missing_ok=True)
    return {"watch": "stopped", "pid": pid}

def file_info(p, time_key=None):
    if not p.exists():
        return {"path": str(p), "exists": False}, None
    info = {"path": str(p), "exists": True, "bytes": p.stat().st_size,
            "mtimeAgeSec": round(time.time() - p.stat().st_mtime, 1),
            "sha256": sha256(p)[:16]}
    try:
        d = json.loads(p.read_text())
        info["parseOk"] = True
        if time_key and d.get(time_key):
            info[time_key] = d[time_key]
        return info, d
    except Exception as e:
        info["parseOk"] = False
        info["parseErr"] = str(e)[:200]
        return info, None

def secret_scan(p):
    text = Path(p).read_text(errors="ignore")
    return sum(len(rx.findall(text)) for rx in SECRET_RES)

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
    files = {"sessions-live.json": s_info, "quota-live.json": q_info,
             "orca-live.json": o_info, "cost-live.json": c_info,
             "context-live.json": x_info, "realtime-search-live.json": rt_info,
             "bot-quota-live.json": bq_info, "quota-hit-live.json": qh_info,
             "rollover-live.json": rv_info, "score-ledger.json": sc_info}
    for name, info in files.items():
        fresh = info.get("exists") and info.get("parseOk") and info.get("mtimeAgeSec", 1e9) < 600
        info["fresh"] = bool(fresh)
        ok = ok and bool(fresh)
    if q:
        ok = ok and q_info["secretHits"] == 0 and q_info["syncIdentical"]
    manifest = {"schema": "console-wire/v1", "wiredAt": now_iso(), "ok": ok,
                "collectorWatchPid": daemon_pid(), "files": files,
                "note": "控制台读数据目录 sessions-live/quota-live/orca-live/cost-live/context-live/"
                        "realtime-search-live/bot-quota-live/quota-hit-live/rollover-live/score-ledger; "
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
    return {"at": now_iso(), "collectorWatchPid": daemon_pid(),
            "sessions": s_info, "quota": q_info, "orca": o_info, "cost": c_info,
            "context": x_info, "realtimeSearch": rt_info, "botQuota": bq_info,
            "quotaHit": qh_info, "rollover": rv_info, "scoreLedger": sc_info}

def refresh():
    steps = []
    before_fetched = None
    if QUOTA_SRC.exists():
        try:
            before_fetched = json.loads(QUOTA_SRC.read_text()).get("fetched_at")
        except Exception:
            pass
    # 1) quota: 跑 quota.py -> 原子同步到 quota-live.json
    r = run_step("quota", [sys.executable, str(QUOTA_PY)])
    if r["ok"]:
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
                              [sys.executable, str(COLLECTOR), "--out", str(SESSIONS)]))
    # 3) orca
    steps.append(run_step("orca", [sys.executable, str(REFRESH_ORCA)]))
    # 4) cost (按人费用真数据, 之前断更 12h 的线)
    steps.append(run_step("cost", [sys.executable, str(REFRESH_COST)]))
    # 5) context: 真上下文水位+过线自动处置 (压缩派 worker, 本步只等快照)
    steps.append(run_step("context", [sys.executable, str(CONTEXT_GUARD), "--once"], timeout=180))
    # 5b) rollover: 带交接说明的会话迁移提案账 (只扫触发源出提案, 批准/执行由人;
    #     依赖本轮 sessions-live + context-live + bot-quota/quota-hit 台账)
    if ROLLOVER.exists():
        steps.append(run_step("rollover", [sys.executable, str(ROLLOVER), "--cycle"]))
    else:
        steps.append({"step": "rollover", "ok": True, "skipped": "rollover.py 不在",
                      "out": "", "err": ""})
    # 6) realtime: 读 realtime_watch 账本 -> realtime-search-live.json (谁在干/更多页上屏)
    if REALTIME_SEARCH.exists():
        steps.append(run_step("realtime", [sys.executable, str(REALTIME_SEARCH)]))
    else:
        steps.append({"step": "realtime", "ok": True, "skipped": "realtime_search.py 不在",
                      "out": "", "err": ""})
    # 7) sansheng: 三省六部流转+管家巡检 -> sansheng-live.json (更多页看板)
    if SANSHENG.exists():
        steps.append(run_step("sansheng", [sys.executable, str(SANSHENG)]))
    else:
        steps.append({"step": "sansheng", "ok": True, "skipped": "sansheng.py 不在",
                      "out": "", "err": ""})
    # 7b) score: 执行者回执落盘 -> 自动记分账本 score-ledger.json (奖惩榜真数据源,
    #     含 gate-dispatch 拦截的 gate_violation 扣分; 无回执也写空账本, 供前端明标口径)
    if SCORE_LEDGER.exists():
        steps.append(run_step("score", [sys.executable, str(SCORE_LEDGER)]))
    else:
        steps.append({"step": "score", "ok": True, "skipped": "score_ledger.py 不在",
                      "out": "", "err": ""})
    # 7c) dashboard: 仪表盘真采集 -> dashboard-live.json (此前不在管线, 数据陈旧)
    dash = BACKEND / "collector/dashboard.py"
    if dash.exists():
        steps.append(run_step("dashboard", [sys.executable, str(dash)]))
    else:
        steps.append({"step": "dashboard", "ok": True, "skipped": "dashboard.py 不在",
                      "out": "", "err": ""})
    # 8) console_wire
    steps.append(console_wire(all(s["ok"] for s in steps)))
    # 9) Rust 核心快照: 校验全部 *-live.json 并原子写一份紧凑总快照,
    #    前端一次读取。没有二进制明标跳过, 不冒充已用 Rust。
    core = BACKEND / "core-rust/target/release/console-core"
    if core.exists():
        steps.append(run_step("core-rust-snapshot",
                              [str(core), "snapshot", str(DATA)], timeout=30))
    else:
        steps.append({"step": "core-rust-snapshot", "ok": True,
                      "skipped": "console-core 未构建(backend/core-rust 里 cargo build --release)"})
    ok = all(s["ok"] for s in steps)
    print(json.dumps({"ok": ok, "at": now_iso(), "steps": steps,
                      "status": status()}, ensure_ascii=False, indent=1))
    return 0 if ok else 1

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-watch", action="store_true")
    ap.add_argument("--stop-watch", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.start_watch:
        print(json.dumps(start_watch(), ensure_ascii=False))
        return 0
    if a.stop_watch:
        print(json.dumps(stop_watch(), ensure_ascii=False))
        return 0
    if a.status:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    return refresh()

if __name__ == "__main__":
    sys.exit(main())
