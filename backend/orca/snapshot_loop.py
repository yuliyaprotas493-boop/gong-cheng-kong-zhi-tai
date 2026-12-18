#!/usr/bin/env python3
"""snapshot_loop.py — 常驻快照重产+发布循环 (2026-12-18 工部)。

病点: collector --watch 每 30s 刷 sessions-live/feed, 但 console-snapshot.json
只在手动跑 refresh.py 时重产, publish_web 也只在 refresh 收尾跑。没人手动刷,
快照就停在旧时刻, 页面看到的「在干人数」随数据过期衰减归零。

本循环每 interval 秒做一轮:
  1. console-core snapshot <data>   重产 backend/data/console-snapshot.json
  2. publish_web.py --files console-snapshot.json  只发布快照到 public/ (其余文件归 refresh)
  3. 校验 public/console-snapshot.json 与 data 版逐字节一致且 generatedAt 新鲜
  4. 写心跳 backend/data/snapshot-loop-live.json (lastOk/lastError/cycles/pid)

红线:
  - 单实例 (flock 贯穿 watch 生命周期 + pidfile), 已在跑不重复起;
    --once 与 refresh 手动 snapshot/publish 步同锁互斥, 拿不到锁跳过明标不双写。
  - 快照步失败就不发布, 不拿旧快照冒充新一轮; 心跳如实标 stale 与错误。
  - 发布校验不过 (字节不一致/过期) 同样标失败, 下一轮重试, 失败退避上限 5 分钟。
  - 只写 data/public 供给文件, 不读凭据, 不推云端。

用法:
  python3 snapshot_loop.py --once            # 跑一轮, 打印 JSON, rc 0/1
  python3 snapshot_loop.py --watch 30        # 前台常驻循环 (默认 30s)
  python3 snapshot_loop.py --start           # 后台常驻 (单实例), 等首轮心跳
  python3 snapshot_loop.py --stop            # 停常驻
  python3 snapshot_loop.py --status          # 心跳+进程+快照年龄
  python3 snapshot_loop.py --selftest        # 隔离自测 (假 core/publish, 不动真数据)
环境变量: CONSOLE_DATA_DIR / CONSOLE_CORE_BIN / PUBLISH_WEB_PY / SNAPSHOT_PUBLISH_OUT
"""
import argparse, fcntl, hashlib, json, os, signal, subprocess, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
REPO = BACKEND.parent
def _env_path(name, default):
    return Path(os.environ.get(name, str(default))).expanduser().resolve()
DATA = _env_path("CONSOLE_DATA_DIR", BACKEND / "data")
CORE_BIN = _env_path("CONSOLE_CORE_BIN", BACKEND / "core-rust/target/release/console-core")
PUBLISH_WEB = _env_path("PUBLISH_WEB_PY", BACKEND / "hud/publish_web.py")
PUBLISH_OUT = _env_path("SNAPSHOT_PUBLISH_OUT", REPO / "public")
SNAPSHOT = DATA / "console-snapshot.json"
PUBLISHED = PUBLISH_OUT / "console-snapshot.json"
HEARTBEAT = DATA / "snapshot-loop-live.json"
PIDFILE = DATA / ".snapshot-loop.pid"
LOCKFILE = DATA / ".snapshot-loop.lock"
LOGFILE = DATA / "snapshot-loop.log"
DEFAULT_INTERVAL = 30
FRESH_SEC = 120          # 发布后 generatedAt 年龄上限, 超了算没真更新
MAX_BACKOFF = 300


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def atomic_write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def snapshot_generated_at(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8")).get("generatedAt")
    except Exception:
        return None


def age_sec(iso):
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return round((datetime.now(timezone.utc) - dt).total_seconds(), 1)
    except Exception:
        return None


_current = {"proc": None}
def run(cmd, timeout):
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        _current["proc"] = proc
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill(); out, err = proc.communicate()
            return {"ok": False, "rc": None, "sec": round(time.time() - t0, 2),
                    "err": f"超时 {timeout}s 已杀"}
        return {"ok": proc.returncode == 0, "rc": proc.returncode,
                "sec": round(time.time() - t0, 2),
                "err": "" if proc.returncode == 0 else (err or out or "").strip()[-400:]}
    except Exception as e:
        return {"ok": False, "rc": None, "sec": round(time.time() - t0, 2), "err": str(e)[:400]}
    finally:
        _current["proc"] = None


def cycle(state):
    """一轮重产+发布+校验。state 跨轮累计 cycles/failures, 返回本轮结果。"""
    state["cycles"] += 1
    result = {"cycle": state["cycles"], "at": now_iso(), "ok": False}
    prev_gen = snapshot_generated_at(SNAPSHOT) if SNAPSHOT.exists() else None
    if not CORE_BIN.exists():
        result["error"] = f"console-core 未构建: {CORE_BIN} (backend/core-rust 里 cargo build --release)"
    else:
        snap = run([str(CORE_BIN), "snapshot", str(DATA)], timeout=30)
        result["snapshotStep"] = snap
        if not snap["ok"] or not SNAPSHOT.exists():
            result["error"] = "快照重产失败, 本轮不发布旧快照: " + (snap["err"] or "产物缺失")
        elif not PUBLISH_WEB.exists():
            result["error"] = f"publish_web.py 不在: {PUBLISH_WEB}"
        else:
            pub = run([sys.executable, str(PUBLISH_WEB), "--out", str(PUBLISH_OUT),
                       "--files", "console-snapshot.json"], timeout=60)
            result["publishStep"] = pub
            if not pub["ok"]:
                result["error"] = "发布失败: " + pub["err"]
            elif not PUBLISHED.exists() or sha256(PUBLISHED) != sha256(SNAPSHOT):
                result["error"] = "发布校验失败: public 版与 data 版字节不一致"
            else:
                gen = snapshot_generated_at(PUBLISHED)
                age = age_sec(gen)
                result["generatedAt"] = gen
                result["snapshotAgeSec"] = age
                if age is None or age > FRESH_SEC or age < -5:
                    result["error"] = f"发布校验失败: generatedAt={gen} 年龄={age}s 不在 [-5,{FRESH_SEC}]s, 不是新快照"
                elif prev_gen and not (str(gen) > str(prev_gen)):
                    result["error"] = f"发布校验失败: generatedAt={gen} 未比上轮 {prev_gen} 前进, core 空转冒充"
                else:
                    result["ok"] = True
    if result["ok"]:
        state["failures"] = 0
        state["lastOkAt"] = result["at"]
        state["lastGeneratedAt"] = result.get("generatedAt")
        state["lastError"] = None
    else:
        state["failures"] += 1
        state["lastError"] = result["error"]
        state["lastErrorAt"] = result["at"]
    atomic_write_json(HEARTBEAT, {
        "schema": "snapshot-loop/v1", "pid": os.getpid(),
        "intervalSec": state.get("intervalSec", DEFAULT_INTERVAL),
        "cycles": state["cycles"], "consecutiveFailures": state["failures"],
        "lastCycleAt": result["at"], "lastOkAt": state.get("lastOkAt"),
        "lastGeneratedAt": state.get("lastGeneratedAt"),
        "lastError": state.get("lastError"), "lastErrorAt": state.get("lastErrorAt"),
        "stale": not result["ok"],
        "snapshot": str(SNAPSHOT), "published": str(PUBLISHED),
    })
    return result


_lock_fd = None
def acquire_lock():
    """flock 贯穿 watch 生命周期: 拿到才算本实例, 拿不到已有常驻在跑。"""
    global _lock_fd
    DATA.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCKFILE, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _lock_fd = fd
    return True

def daemon_pid():
    try:
        pid = int(PIDFILE.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        if "snapshot_loop.py" in cmd and "--watch" in cmd:
            return pid
    except Exception:
        pass
    return None


def start(interval):
    pid = daemon_pid()
    if pid:
        actual = interval
        try:
            actual = json.loads(HEARTBEAT.read_text()).get("intervalSec", interval)
        except Exception:
            pass
        return {"loop": "already-running", "pid": pid, "intervalSec": actual}
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(LOGFILE, "ab")
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--watch", str(interval)],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    # 等首轮心跳落盘且 pid 对上, 最多 90s
    first = None
    for _ in range(90):
        if p.poll() is not None:
            break
        try:
            hb = json.loads(HEARTBEAT.read_text())
            if hb.get("pid") == p.pid and hb.get("cycles", 0) >= 1:
                first = hb
                break
        except Exception:
            pass
        time.sleep(1)
    if first is None and p.poll() is not None:
        existing = daemon_pid()
        if existing and existing != p.pid:
            return {"loop": "already-running", "pid": existing,
                    "err": "并发 start 时 flock 被先到者占, 本实例已退出不双写"}
        return {"loop": "start-failed", "pid": p.pid, "alive": False,
                "firstHeartbeatOk": False, "log": str(LOGFILE)}
    return {"loop": "started", "pid": p.pid, "alive": p.poll() is None,
            "intervalSec": interval, "firstHeartbeat": first,
            "firstHeartbeatOk": bool(first and not first.get("stale")), "log": str(LOGFILE)}


def stop():
    pid = daemon_pid()
    if not pid:
        return {"loop": "not-running"}
    os.kill(pid, signal.SIGTERM)
    for _ in range(200):  # 最多等 20s 真退出, 不确认死亡不删 pidfile 不报停
        if not Path(f"/proc/{pid}").exists():
            PIDFILE.unlink(missing_ok=True)
            return {"loop": "stopped", "pid": pid, "confirmedDead": True}
        time.sleep(0.1)
    return {"loop": "stop-timeout", "pid": pid, "confirmedDead": False,
            "err": "SIGTERM 后 20s 进程仍在, pidfile 保留, 不要再 start 双写"}


def status():
    hb = None
    try:
        hb = json.loads(HEARTBEAT.read_text())
    except Exception:
        pass
    gen = snapshot_generated_at(PUBLISHED) if PUBLISHED.exists() else None
    pid = daemon_pid()
    hb_age = age_sec((hb or {}).get("lastCycleAt"))
    interval = (hb or {}).get("intervalSec", DEFAULT_INTERVAL)
    stale = bool(not pid or hb_age is None or hb_age > 2 * interval or (hb or {}).get("stale"))
    return {"daemonPid": pid, "heartbeat": hb, "heartbeatAgeSec": hb_age, "stale": stale,
            "publishedGeneratedAt": gen, "publishedAgeSec": age_sec(gen),
            "publishedMatchesData": bool(PUBLISHED.exists() and SNAPSHOT.exists()
                                         and sha256(PUBLISHED) == sha256(SNAPSHOT))}


def watch(interval):
    if not acquire_lock():
        print(json.dumps({"loop": "already-running", "pid": daemon_pid(),
                          "err": "flock 被占, 已有常驻在跑, 本实例退出不双写"}, ensure_ascii=False), flush=True)
        return 1
    PIDFILE.write_text(str(os.getpid()))
    state = {"cycles": 0, "failures": 0, "intervalSec": interval,
             "lastOkAt": None, "lastGeneratedAt": None, "lastError": None, "lastErrorAt": None}
    stop_flag = {"stop": False}
    def _on_signal(*_):
        stop_flag["stop"] = True
        proc = _current.get("proc")
        if proc and proc.poll() is None:
            proc.terminate()
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    while not stop_flag["stop"]:
        result = cycle(state)
        if not result["ok"] or state["cycles"] % 120 == 0:  # 日志只记失败+每小时摘要, 防无限涨
            print(json.dumps(result, ensure_ascii=False), flush=True)
        if stop_flag["stop"]:
            break
        delay = interval if result["ok"] else min(interval * (2 ** min(state["failures"], 4)), MAX_BACKOFF)
        # 分段睡, SIGTERM 能及时停
        end = time.time() + delay
        while not stop_flag["stop"] and time.time() < end:
            time.sleep(min(1, end - time.time()))
    PIDFILE.unlink(missing_ok=True)
    return 0


def selftest():
    """隔离自测: 假 core 写新快照/失败两种, 假 publish 拷贝, 全在临时目录。"""
    global DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE
    checks = []
    def check(name, cond):
        checks.append({"name": name, "ok": bool(cond)})
    saved = (DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        DATA, PUBLISH_OUT = td / "data", td / "public"
        DATA.mkdir(); PUBLISH_OUT.mkdir()
        SNAPSHOT, PUBLISHED = DATA / "console-snapshot.json", PUBLISH_OUT / "console-snapshot.json"
        HEARTBEAT = DATA / "snapshot-loop-live.json"
        LOCKFILE, PIDFILE = DATA / ".snapshot-loop.lock", DATA / ".snapshot-loop.pid"
        fake_core = td / "fake-core"
        fake_core.write_text("#!/usr/bin/env python3\nimport json,sys\nfrom datetime import datetime,timezone\n"
                             "from pathlib import Path\n"
                             "Path(sys.argv[2],'console-snapshot.json').write_text(json.dumps("
                             "{'generatedAt':datetime.now(timezone.utc).isoformat(),'working':{'activeWorking':3}}))\n")
        fake_core.chmod(0o755)
        fake_pub = td / "fake-publish.py"
        fake_pub.write_text("import shutil,sys,pathlib\n"
                            "if '--files' not in sys.argv: sys.exit(1)  # 模拟默认6份缺文件连坐\n"
                            "out=pathlib.Path(sys.argv[sys.argv.index('--out')+1])\n"
                            f"shutil.copy({str(DATA)!r}+'/console-snapshot.json', out/'console-snapshot.json')\n")
        CORE_BIN, PUBLISH_WEB = fake_core, fake_pub
        state = {"cycles": 0, "failures": 0, "intervalSec": 30}
        r1 = cycle(state)
        check("正常轮 ok 且发布字节一致(缺其它文件不连坐)", r1["ok"] and sha256(PUBLISHED) == sha256(SNAPSHOT))
        check("心跳 lastOk 落盘", json.loads(HEARTBEAT.read_text())["lastOkAt"] is not None)
        # core 失败: 不发布, 旧 published 不被冒充新轮, 心跳 stale
        before = sha256(PUBLISHED)
        bad_core = td / "bad-core"
        bad_core.write_text("#!/bin/sh\nexit 3\n"); bad_core.chmod(0o755)
        CORE_BIN = bad_core
        r2 = cycle(state)
        hb = json.loads(HEARTBEAT.read_text())
        check("core 失败轮不 ok 且不发布", not r2["ok"] and sha256(PUBLISHED) == before)
        check("失败心跳 stale+错误留痕", hb["stale"] and hb["consecutiveFailures"] == 1 and hb["lastError"])
        # core 缺失: 明标未构建
        CORE_BIN = td / "nope"
        r3 = cycle(state)
        check("core 缺失明标", not r3["ok"] and "未构建" in r3["error"])
        # 过期快照: core 写旧 generatedAt, 校验拦下
        stale_core = td / "stale-core"
        stale_core.write_text("#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n"
                              "Path(sys.argv[2],'console-snapshot.json').write_text("
                              "json.dumps({'generatedAt':'1970-01-01T00:00:00+00:00'}))\n")
        stale_core.chmod(0o755)
        CORE_BIN = stale_core
        r4 = cycle(state)
        check("过期快照被校验拦下", not r4["ok"] and "不是新快照" in r4["error"])
        # core 空转 rc=0 不写: generatedAt 不前进判失败
        idle_core = td / "idle-core"
        idle_core.write_text("#!/bin/sh\nexit 0\n"); idle_core.chmod(0o755)
        CORE_BIN = idle_core
        # 先恢复一份新鲜快照作上轮
        import datetime as _dt
        SNAPSHOT.write_text(json.dumps({"generatedAt": _dt.datetime.now(_dt.timezone.utc).isoformat()}))
        r5 = cycle(state)
        check("core 空转不前进判失败", not r5["ok"] and "未比上轮" in r5["error"])
        # 未来时间戳判失败
        future_core = td / "future-core"
        future_core.write_text("#!/usr/bin/env python3\nimport datetime,json,sys\nfrom pathlib import Path\n"
                               "Path(sys.argv[2],'console-snapshot.json').write_text("
                               "json.dumps({'generatedAt':(datetime.datetime.now(datetime.timezone.utc)"
                               "+datetime.timedelta(days=3650)).isoformat()}))\n")
        future_core.chmod(0o755)
        CORE_BIN = future_core
        r6 = cycle(state)
        check("未来时间戳判失败", not r6["ok"] and "不是新快照" in r6["error"])
        # flock 单实例: 已持锁时第二把拿不到
        check("flock 首把拿到", acquire_lock())
        check("flock 第二把被拒(重复 watch 不双写)", not acquire_lock())
    DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE = saved
    ok = all(c["ok"] for c in checks)
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="常驻快照重产+发布循环")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--watch", type=int, nargs="?", const=DEFAULT_INTERVAL, metavar="SEC")
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.stop:
        print(json.dumps(stop(), ensure_ascii=False)); return 0
    if a.status:
        print(json.dumps(status(), ensure_ascii=False, indent=1)); return 0
    if a.start:
        print(json.dumps(start(a.interval), ensure_ascii=False, indent=1)); return 0
    if a.watch is not None:
        if a.watch < 5:
            print(json.dumps({"ok": False, "err": f"--watch 间隔至少 5s, 收到 {a.watch}"}, ensure_ascii=False))
            return 2
        return watch(a.watch)
    if not acquire_lock():
        print(json.dumps({"ok": False, "loop": "already-running", "pid": daemon_pid(),
                          "err": "常驻循环在跑, --once 不双写不写心跳"}, ensure_ascii=False))
        return 1
    state = {"cycles": 0, "failures": 0, "intervalSec": a.interval}
    result = cycle(state)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
