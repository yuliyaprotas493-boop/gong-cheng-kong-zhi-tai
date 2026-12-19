#!/usr/bin/env python3
"""snapshot_loop.py — 常驻快照重产+发布循环 (2026-12-18 工部)。

病点: collector --watch 每 30s 刷 sessions-live/feed, 但 console-snapshot.json
只在手动跑 refresh.py 时重产, publish_web 也只在 refresh 收尾跑。没人手动刷,
快照就停在旧时刻, 页面看到的「在干人数」随数据过期衰减归零。

本循环每 interval 秒做一轮:
  0. context_guard.py --read-only   先刷 backend/data/context-live.json 真水位
     (2026-12-18 水位急修: 此前水位只靠手动 refresh, 快照每 30s 重产却
     一直打包旧水位; 只读模式不执行压缩处置, 处置仍归 refresh --once。
     本步失败不连坐快照发布, 但 contextError/年龄进心跳明标, 页面按
     generatedAt 显示过期。SNAPSHOT_CONTEXT_REFRESH=0 可关。)
  1. console-core snapshot <data>   重产 backend/data/console-snapshot.json
  2. publish_web.py --files console-snapshot.json  只发布快照到 public/ (其余文件归 refresh)
  2b. publish_web.py --files health-live.json  每轮把 watchdog health 一次调用
     同源双发到 public 与已存在的 dist (唯一写者 publish_web, 源见其头注;
     刑部审第二阶段收口条件1: dist 里 build 带入的只是构建时快照, 服务 dist
     时若不持续双发, at 停住横幅 5 分钟后转过期)。健康步失败不连坐快照,
     healthError/healthAgeSec/healthOuts (逐目录 at/年龄) 进心跳明标, 页面
     横幅按 at 年龄校验过期转 unknown, 不拿旧 health 冒充现状。
  3. 校验 public/console-snapshot.json 与 data 版逐字节一致且 generatedAt 新鲜
  4. 写心跳 backend/data/snapshot-loop-live.json (lastOk/lastError/cycles/pid
     + contextGeneratedAt/contextAgeSec/contextError)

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
         / SNAPSHOT_HEALTH_EXTRA_OUTS (冒号分隔的 health 额外同源根; 未设时
           PUBLISH_OUT 为仓内 public 且 dist 存在则自动双发 dist, 设空串关)
         / CONTEXT_GUARD_PY / SNAPSHOT_CONTEXT_REFRESH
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
# health 额外同源根: None=自动 (public+已存在的 dist), 列表=显式 (可空)
_health_extra_env = os.environ.get("SNAPSHOT_HEALTH_EXTRA_OUTS")
HEALTH_EXTRA_OUTS = (None if _health_extra_env is None else
                     [Path(x).expanduser().resolve()
                      for x in _health_extra_env.split(":") if x.strip()])


def health_outs():
    """本轮 health 同源根清单: 主发布目录 + 额外目录 (去重)。
    自动档每轮现查 dist 是否存在: build 后 dist 出现即开始双发,
    不必重启循环; dist 不存在不凭空造目录冒充部署。"""
    outs = [PUBLISH_OUT]
    extra = HEALTH_EXTRA_OUTS
    if extra is None:
        extra = [REPO / "dist"] if (PUBLISH_OUT == REPO / "public"
                                    and (REPO / "dist").is_dir()) else []
    for o in extra:
        if o not in outs:
            outs.append(o)
    return outs
CONTEXT_GUARD = _env_path("CONTEXT_GUARD_PY", HERE / "context_guard.py")
CONTEXT_REFRESH = os.environ.get("SNAPSHOT_CONTEXT_REFRESH", "1") != "0"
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
def run(cmd, timeout, env=None):
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env)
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
    # 0) 水位先刷再打包: context_guard 只读重算 context-live.json
    # (读 collector 镜像的 sessions-live, 逐家真上下文)。失败不连坐
    # 快照发布 (干活人数仍要新), 但明标 contextError + 年龄进心跳,
    # 页面水位行按 generatedAt 显示过期, 不拿旧水位冒充实时。
    context_live = DATA / "context-live.json"
    if not CONTEXT_REFRESH:
        result["contextStep"] = {"ok": False, "skipped": True,
                                 "err": "SNAPSHOT_CONTEXT_REFRESH=0 已关水位刷新"}
        result["contextError"] = result["contextStep"]["err"]
    elif not CONTEXT_GUARD.exists():
        result["contextStep"] = {"ok": False, "err": f"context_guard.py 不在: {CONTEXT_GUARD}"}
        result["contextError"] = result["contextStep"]["err"]
    else:
        ctx_env = {**os.environ, "CONSOLE_DATA_DIR": str(DATA)}
        ctx = run([sys.executable, str(CONTEXT_GUARD), "--read-only"],
                  timeout=60, env=ctx_env)
        result["contextStep"] = ctx
        if not ctx["ok"]:
            result["contextError"] = "水位刷新失败, 本轮打包的是旧水位: " + (ctx["err"] or f"rc={ctx['rc']}")
    ctx_gen = snapshot_generated_at(context_live) if context_live.exists() else None
    result["contextGeneratedAt"] = ctx_gen
    result["contextAgeSec"] = age_sec(ctx_gen)
    if ctx_gen is None and "contextError" not in result:
        result["contextError"] = "context-live.json 不存在或无 generatedAt, 水位读不到"
    # 2b) health-live 同源双发 (与快照独立, 失败明标不连坐):
    # 一次 publish_web 调用同时写 public 与 dist, 同一份字节唯一写者
    h_outs = health_outs()
    if not PUBLISH_WEB.exists():
        result["healthStep"] = {"ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
        result["healthError"] = result["healthStep"]["err"]
    else:
        h_env = {**os.environ, "CONSOLE_DATA_DIR": str(DATA)}
        h_cmd = [sys.executable, str(PUBLISH_WEB)]
        for o in h_outs:
            h_cmd += ["--out", str(o)]
        h_cmd += ["--files", "health-live.json"]
        hstep = run(h_cmd, timeout=60, env=h_env)
        result["healthStep"] = hstep
        if not hstep["ok"]:
            result["healthError"] = "health-live 发布失败: " + (hstep["err"] or f"rc={hstep['rc']}")
    health_rows = []
    for o in h_outs:
        at = None
        try:
            at = json.loads((o / "health-live.json").read_text(
                encoding="utf-8")).get("at")
        except Exception:
            pass
        health_rows.append({"out": str(o), "at": at, "ageSec": age_sec(at)})
    result["healthOuts"] = health_rows
    health_at = health_rows[0]["at"] if health_rows else None
    result["healthAt"] = health_at
    result["healthAgeSec"] = age_sec(health_at)
    if "healthError" not in result:
        bad = [r for r in health_rows if r["at"] is None]
        if bad:
            result["healthError"] = ("同源 health-live.json 不存在或无 at: "
                                     + ", ".join(r["out"] for r in bad)
                                     + ", 横幅将明标未接通/未知")
        elif len({r["at"] for r in health_rows}) > 1:
            result["healthError"] = ("health 同源双发 at 不一致: "
                                     + "; ".join(f"{r['out']} at={r['at']}"
                                                 for r in health_rows))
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
        "healthAt": result.get("healthAt"),
        "healthAgeSec": result.get("healthAgeSec"),
        "healthOuts": result.get("healthOuts"),
        "healthError": result.get("healthError"),
        "contextGeneratedAt": result.get("contextGeneratedAt"),
        "contextAgeSec": result.get("contextAgeSec"),
        "contextError": result.get("contextError"),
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
    h_rows = []
    for o in health_outs():
        at = None
        try:
            at = json.loads((o / "health-live.json").read_text(
                encoding="utf-8")).get("at")
        except Exception:
            pass
        h_rows.append({"out": str(o), "at": at, "ageSec": age_sec(at)})
    return {"daemonPid": pid, "heartbeat": hb, "heartbeatAgeSec": hb_age, "stale": stale,
            "healthOuts": h_rows,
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
    global DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE, CONTEXT_GUARD, CONTEXT_REFRESH, HEALTH_EXTRA_OUTS
    checks = []
    def check(name, cond):
        checks.append({"name": name, "ok": bool(cond)})
    saved = (DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE, CONTEXT_GUARD, CONTEXT_REFRESH, HEALTH_EXTRA_OUTS)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        DATA, PUBLISH_OUT = td / "data", td / "public"
        dist_out = td / "dist"
        DATA.mkdir(); PUBLISH_OUT.mkdir(); dist_out.mkdir()
        HEALTH_EXTRA_OUTS = [dist_out]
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
        (DATA / "health-live.json").write_text(json.dumps({
            "schema": "console-health/v1",
            "at": datetime.now(timezone.utc).isoformat(),
            "baseOk": True, "goalAutorun": {"blocked": True}}))
        fake_pub.write_text("import shutil,sys,pathlib\n"
                            "if '--files' not in sys.argv: sys.exit(1)  # 模拟默认多份缺文件连坐\n"
                            "outs=[pathlib.Path(sys.argv[i+1]) for i,a in enumerate(sys.argv) if a=='--out']\n"
                            "name=sys.argv[sys.argv.index('--files')+1]\n"
                            f"[shutil.copy({str(DATA)!r}+'/'+name, o/name) for o in outs]\n")
        CORE_BIN, PUBLISH_WEB = fake_core, fake_pub
        # 假水位刷新: 按 CONSOLE_DATA_DIR 写 context-live.json
        fake_guard = td / "fake-context-guard.py"
        fake_guard.write_text("import json,os,sys\n"
                              "from datetime import datetime,timezone\n"
                              "from pathlib import Path\n"
                              "assert '--read-only' in sys.argv\n"
                              "Path(os.environ['CONSOLE_DATA_DIR'],'context-live.json').write_text(json.dumps("
                              "{'generatedAt':datetime.now(timezone.utc).isoformat(),'sessions':[{'agent':'opencode','contextTokens':1}]}))\n")
        CONTEXT_GUARD, CONTEXT_REFRESH = fake_guard, True
        state = {"cycles": 0, "failures": 0, "intervalSec": 30}
        r1 = cycle(state)
        check("正常轮 ok 且发布字节一致(缺其它文件不连坐)", r1["ok"] and sha256(PUBLISHED) == sha256(SNAPSHOT))
        check("水位步先刷且年龄进心跳", r1["contextStep"]["ok"] and r1["contextGeneratedAt"]
              and r1["contextAgeSec"] is not None and r1["contextAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["contextGeneratedAt"] == r1["contextGeneratedAt"]
              and not r1.get("contextError"))
        check("心跳 lastOk 落盘", json.loads(HEARTBEAT.read_text())["lastOkAt"] is not None)
        check("health每轮发布同源且年龄进心跳",
              r1["healthStep"]["ok"] and (PUBLISH_OUT / "health-live.json").exists()
              and r1["healthAgeSec"] is not None and r1["healthAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["healthAt"] == r1["healthAt"]
              and not r1.get("healthError"))
        check("health每轮同源双发dist且心跳逐目录明标",
              (dist_out / "health-live.json").read_bytes()
              == (PUBLISH_OUT / "health-live.json").read_bytes()
              and [r["out"] for r in r1["healthOuts"]]
                  == [str(PUBLISH_OUT), str(dist_out)]
              and len({r["at"] for r in r1["healthOuts"]}) == 1
              and json.loads(HEARTBEAT.read_text())["healthOuts"]
                  == r1["healthOuts"])
        # 水位步失败: 快照照常发布, contextError 明标不连坐
        bad_guard = td / "bad-context-guard.py"
        bad_guard.write_text("import sys; print('boom', file=sys.stderr); sys.exit(3)\n")
        CONTEXT_GUARD = bad_guard
        r1b = cycle(state)
        check("水位失败不连坐且明标", r1b["ok"] and not r1b["contextStep"]["ok"]
              and "水位刷新失败" in (r1b.get("contextError") or "")
              and json.loads(HEARTBEAT.read_text())["contextError"])
        CONTEXT_GUARD = fake_guard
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
    DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE, CONTEXT_GUARD, CONTEXT_REFRESH, HEALTH_EXTRA_OUTS = saved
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
