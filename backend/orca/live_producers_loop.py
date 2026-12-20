#!/usr/bin/env python3
"""dashboard/realtime/sansheng 周期生产常驻 (2026-12-18 绽令: 持续实时刷新机制)。

此前这三份 live 只在有人手动跑 refresh.py 时才更新 (停过 12-15/数十分钟),
watchdog 只盯 collector/quota/cost/context/orca/infra, 不盯这三份。
本 loop 补上周期生产, 产物仍写 backend/data/, 由 cron u05-console-daily-refresh
每 1 分钟 $file 直达空间 ingestHostFiles:
  realtime  collector/realtime_search.py   每周期 (实测 ~0.1s)
  sansheng  collector/sansheng.py          每周期 (实测 ~0.2s; 账本缺失时
            stages.count=null 明标未知, 不改 0 造假)
  skills    collector/skill_registry.py    每周期 (只读重放技能账本
            skills.jsonl 计数; 未登记/真空/损坏四态明标, 不编 0)
  tasks     不在本 loop 生产 (2026-12-19 加速前端12-A 返工: 本 loop
            无 --stop, 常驻旧进程不重启新生产步永不生效, 故任务真源
            生产收进 snapshot_loop 2e 每轮子进程跑 tasks_live.py +
            publish_web 同源双发; 本 loop 只保留心跳 generatedAt.tasks
            读数与旧路径镜像 tasks-live.json, 防双写者)
  dashboard refresh._dashboard_lane()      年龄 >25s 才跑 (高标准验收8 分片
            轮扫增量: 每周期真扫 1/16 片合并缓存, generatedAt 每周期推进,
            最旧片年龄 doc 明标; 旧全量扫描 >=120s 截断且闸900使年龄 max1121s)
  周期 INTERVAL=30s + 闸25s + 分片真扫(目标<40s) 使 dashboard 年龄持续 <120s。
  注意: 常驻旧进程内存仍是 INTERVAL=120/闸900, 本改动须重启常驻才生效。
  心跳步 ok/err 透传子进程 stdout 的 step 结果(高标准验收8返工条件1):
  dashboard 子进程 exit0 但 step ok=false(partial/failedShards)时心跳步
  ok=false 且 err 点名片号, 不只认 returncode 假绿; 本文件改动同样须
  重启常驻才生效(refresh.py 每周期子进程导入, 其改动不须重启)。
  quota     refresh._quota_lane()         独立线程, 不占主周期
            (高标准验收9 降龄: 此前 quota 靠旧链 watchdog 闸300 触发
            全量 refresh, generatedAt 年龄峰值348.8s、14/22超120判据;
            改仓库链本 loop 线程轮询5s, generatedAt 年龄>45s 触发
            quota-only 刷新, 8家串行读约20s(2家真HTTP只读额度接口+
            本机 agy+5家未注册不发请求), 成功峰值约45+5+20=70s<120,
            接口频率约每65-80s一家; 失败退避15s 重试, 失败写 stale
            明标 doc 不推进 generatedAt, 年龄超120由 freshness_probe
            如实 warn 不假绿; 旧 watchdog 300s 闸保留兜底)。
            线程结果进心跳 quota 步/generatedAt.quota, 主周期卡住
            时心跳 quota 信息可能滞后, 以 quota-live generatedAt 为准。
每轮写心跳 backend/data/live-producers-loop.json (pid/各源 generatedAt/最近错误)。
单实例 pidfile + cmdline 核对。用法:
  live_producers_loop.py --ensure   # 不在就拉起, 在就报 pid (watchdog 兜底 cron 每15分钟调)
  live_producers_loop.py --watch    # 常驻
  live_producers_loop.py --once     # 跑一轮 (dashboard 仍按年龄闸)
  live_producers_loop.py --status   # 只读心跳
"""
import argparse, json, os, shutil, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
PIDFILE = DATA / ".live-producers-loop.pid"
HEARTBEAT = DATA / "live-producers-loop.json"
LOGFILE = DATA / "live-producers-loop.log"
INTERVAL = 30
DASHBOARD_MAX_AGE = 25
QUOTA_MAX_AGE = 45       # generatedAt 年龄闸 (判据120, 留轮询+刷新耗时余量)
QUOTA_POLL_SEC = 5
QUOTA_FAIL_BACKOFF_SEC = 15


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write(path, doc):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def file_age(path):
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return None


def generated_at(path):
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("generatedAt", "")
    except Exception:
        return ""


def _stdout_steps(stdout):
    """子进程 stdout 的 step 结果: JSON list[dict(ok/err)] 或单个 dict。
    解析不出/形状不对返回 [], 调用方退回只认 returncode 的旧口径。"""
    try:
        doc = json.loads((stdout or "").strip())
    except Exception:
        return []
    if isinstance(doc, dict) and "ok" in doc:
        return [doc]
    if isinstance(doc, list) and doc and all(
            isinstance(x, dict) and "ok" in x for x in doc):
        return doc
    return []


def run_step(name, cmd, timeout=300):
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(HERE))
        steps = _stdout_steps(r.stdout)
        # rc 与 stdout step 双认: 子进程 exit0 但 step ok=false(如 dashboard
        # partial)心跳必须 ok=false, 只认 returncode 是假绿(验收8条件1)
        ok = r.returncode == 0 and all(bool(x.get("ok")) for x in steps)
        errs = [str(x.get("err")) for x in steps
                if not x.get("ok") and x.get("err")]
        err = "; ".join(errs) or ((r.stderr or "").strip()[-300:]
                                  if r.returncode else "")
        out = {"step": name, "ok": ok, "sec": round(time.time() - t0, 2),
               "err": err[:600]}
        for x in steps:  # partial 明标透传心跳, 不只藏在 err 文本里
            if x.get("partial") or x.get("failedShards"):
                out["partial"] = bool(x.get("partial"))
                out["failedShards"] = x.get("failedShards") or []
            if x.get("providers") is not None:  # quota 单家 ok 明标透传
                out["providers"] = x["providers"]
            if x.get("oldChainMirror") is not None:
                out["oldChainMirror"] = x["oldChainMirror"]
        return out
    except Exception as e:
        return {"step": name, "ok": False, "sec": round(time.time() - t0, 2), "err": str(e)[:300]}


# --- quota 线程 (高标准验收9): 与主周期解耦, dashboard 分片真扫
# 变慢不拖 quota 年龄。状态 dict 供心跳读取, 锁保护。
_quota_state = {"step": {"step": "quota", "ok": False,
                         "err": "quota 线程未启动 (本进程非 --watch 或刚启动)"},
                "lastFailAt": 0.0, "runs": 0}
_quota_lock = threading.Lock()


def _quota_age_sec(now=None):
    """quota-live generatedAt 年龄秒; 缺失/不可解析/未来时刻返回 None
    (视为到期须刷新, 不回退 mtime 假新鲜)。"""
    try:
        doc = json.loads((DATA / "quota-live.json").read_text(encoding="utf-8"))
        dt = datetime.fromisoformat(str(doc.get("generatedAt")))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (now or time.time()) - dt.timestamp()
        return age if age >= 0 else None
    except Exception:
        return None


def _quota_due(age, last_fail_at, now):
    if now - last_fail_at < QUOTA_FAIL_BACKOFF_SEC:
        return False
    return age is None or age > QUOTA_MAX_AGE


def _quota_thread():
    while True:
        try:
            now = time.time()
            with _quota_lock:
                last_fail = _quota_state["lastFailAt"]
            if _quota_due(_quota_age_sec(now), last_fail, now):
                step = run_step(
                    "quota",
                    [sys.executable, "-c",
                     "import refresh,json;"
                     "print(json.dumps(refresh._quota_lane(),ensure_ascii=False))"],
                    150)
                # providers 明标透传: 单家读失败靠 providers[].ok 可见,
                # generatedAt 推进不掩盖单家失败 (探针只查整面年龄)。
                with _quota_lock:
                    _quota_state["step"] = step
                    _quota_state["runs"] += 1
                    if not step.get("ok"):
                        _quota_state["lastFailAt"] = time.time()
        except Exception as e:  # 线程永不死, 失败明标进心跳
            with _quota_lock:
                _quota_state["step"] = {"step": "quota", "ok": False,
                                        "err": f"quota 线程异常: {e}"[:300]}
                _quota_state["lastFailAt"] = time.time()
        time.sleep(QUOTA_POLL_SEC)


def _quota_heartbeat():
    with _quota_lock:
        return dict(_quota_state["step"]), _quota_state["runs"]


def _selftest_quota():
    checks = []
    def check(name, cond):
        checks.append({"name": name, "ok": bool(cond)})
    now = 1_000_000.0
    check("fresh-not-due", not _quota_due(10, 0, now))
    check("over-gate-due", _quota_due(QUOTA_MAX_AGE + 1, 0, now))
    check("missing-due", _quota_due(None, 0, now))
    check("backoff-holds", not _quota_due(None, now - 1, now))
    check("backoff-expires", _quota_due(None, now - QUOTA_FAIL_BACKOFF_SEC - 1, now))
    ok = all(c["ok"] for c in checks)
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False))
    return 0 if ok else 1


def cycle():
    steps = [
        run_step("realtime", [sys.executable, str(BACKEND / "collector/realtime_search.py")], 60),
        run_step("sansheng", [sys.executable, str(BACKEND / "collector/sansheng.py")], 60),
        run_step("skills", [sys.executable, str(BACKEND / "collector/skill_registry.py")], 60),
    ]
    dash = DATA / "dashboard-live.json"
    age = file_age(dash)
    if age is None or age > DASHBOARD_MAX_AGE:
        steps.append(run_step("dashboard",
                              [sys.executable, "-c",
                               "import refresh,json;print(json.dumps(refresh._dashboard_lane(),ensure_ascii=False))"],
                              600))
    else:
        steps.append({"step": "dashboard", "ok": True, "skipped": f"年龄{int(age)}s<={DASHBOARD_MAX_AGE}s"})
    # 空间 refreshFromWorkspace/privileged 仍指旧路径 console-repo-sync/repo/backend/data
    # (dashboard 曾因此停在 12-15, realtime 被旧文件覆盖回退); artifact.edit 改新路径前,
    # 每轮把新鲜三份镜像过去, 旧路径送达/直读到的也是新鲜内容。改完可删本步。
    mirror_dir = Path.home() / "workspace/console-repo-sync/repo/backend/data"
    mirrored = []
    if mirror_dir.is_dir():
        for name in ("dashboard-live.json", "realtime-search-live.json", "sansheng-live.json",
                     "skill-registry-live.json", "tasks-live.json"):
            src = DATA / name
            if src.exists():
                tmp = mirror_dir / (name + ".tmp")
                shutil.copyfile(src, tmp)
                os.replace(tmp, mirror_dir / name)
                mirrored.append(name)
    steps.append({"step": "mirror-old-path", "ok": True, "files": mirrored})
    quota_step, quota_runs = _quota_heartbeat()
    quota_step["runs"] = quota_runs
    steps.append(quota_step)
    hb = {"schema": "console-live-producers-loop/v1", "pid": os.getpid(), "at": now_iso(),
          "intervalSec": INTERVAL, "dashboardMaxAgeSec": DASHBOARD_MAX_AGE,
          "quotaMaxAgeSec": QUOTA_MAX_AGE, "steps": steps,
          "generatedAt": {n: generated_at(DATA / f)
                          for n, f in [("realtime", "realtime-search-live.json"),
                                       ("sansheng", "sansheng-live.json"),
                                       ("skills", "skill-registry-live.json"),
                                       ("tasks", "tasks-live.json"),
                                       ("quota", "quota-live.json"),
                                       ("dashboard", "dashboard-live.json")]}}
    DATA.mkdir(parents=True, exist_ok=True)
    atomic_write(HEARTBEAT, hb)
    return hb


def daemon_pid():
    try:
        pid = int(PIDFILE.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        if "live_producers_loop.py" in cmd and "--watch" in cmd:
            return pid
    except Exception:
        pass
    return None


def ensure():
    pid = daemon_pid()
    if pid:
        return {"loop": "already-running", "pid": pid}
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(LOGFILE, "ab")
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--watch"],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(30):
        if p.poll() is not None:
            break
        if daemon_pid() == p.pid and HEARTBEAT.exists():
            return {"loop": "started", "pid": p.pid, "alive": True}
        time.sleep(1)
    return {"loop": "started-unverified" if p.poll() is None else "start-failed",
            "pid": p.pid, "alive": p.poll() is None, "log": str(LOGFILE)}


def watch():
    DATA.mkdir(parents=True, exist_ok=True)
    PIDFILE.write_text(str(os.getpid()))
    threading.Thread(target=_quota_thread, name="quota-lane",
                     daemon=True).start()
    while True:
        try:
            cycle()
        except Exception as e:  # 单轮失败不退出, 心跳明标
            try:
                atomic_write(HEARTBEAT, {"schema": "console-live-producers-loop/v1",
                                         "pid": os.getpid(), "at": now_iso(),
                                         "error": str(e)[:300]})
            except Exception:
                pass
        time.sleep(INTERVAL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ensure", action="store_true")
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest-quota", action="store_true")
    a = ap.parse_args()
    if a.selftest_quota:
        return _selftest_quota()
    if a.watch:
        watch()
        return 0
    if a.status:
        print(json.dumps({"pid": daemon_pid(),
                          "heartbeat": json.loads(HEARTBEAT.read_text()) if HEARTBEAT.exists() else None},
                         ensure_ascii=False))
        return 0
    print(json.dumps(ensure() if a.ensure else cycle(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
