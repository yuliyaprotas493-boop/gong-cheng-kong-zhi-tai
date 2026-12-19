#!/usr/bin/env python3
"""dashboard/realtime/sansheng 周期生产常驻 (2026-12-18 绽令: 持续实时刷新机制)。

此前这三份 live 只在有人手动跑 refresh.py 时才更新 (停过 12-15/数十分钟),
watchdog 只盯 collector/quota/cost/context/orca/infra, 不盯这三份。
本 loop 补上周期生产, 产物仍写 backend/data/, 由 cron u05-console-daily-refresh
每 1 分钟 $file 直达空间 ingestHostFiles:
  realtime  collector/realtime_search.py   每 120s (实测 ~0.1s)
  sansheng  collector/sansheng.py          每 120s (实测 ~0.2s; 账本缺失时
            stages.count=null 明标未知, 不改 0 造假)
  skills    collector/skill_registry.py    每 120s (只读重放技能账本
            skills.jsonl 计数; 未登记/真空/损坏四态明标, 不编 0)
  tasks     不在本 loop 生产 (2026-12-19 加速前端12-A 返工: 本 loop
            无 --stop, 常驻旧进程不重启新生产步永不生效, 故任务真源
            生产收进 snapshot_loop 2e 每轮子进程跑 tasks_live.py +
            publish_web 同源双发; 本 loop 只保留心跳 generatedAt.tasks
            读数与旧路径镜像 tasks-live.json, 防双写者)
  dashboard refresh._dashboard_lane()      年龄 >900s 才跑 (workspace 全量
            扫描预算 120s, 是最重一步; 页面按 generatedAt 显示年龄/过期)
每轮写心跳 backend/data/live-producers-loop.json (pid/各源 generatedAt/最近错误)。
单实例 pidfile + cmdline 核对。用法:
  live_producers_loop.py --ensure   # 不在就拉起, 在就报 pid (watchdog 兜底 cron 每15分钟调)
  live_producers_loop.py --watch    # 常驻
  live_producers_loop.py --once     # 跑一轮 (dashboard 仍按年龄闸)
  live_producers_loop.py --status   # 只读心跳
"""
import argparse, json, os, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
PIDFILE = DATA / ".live-producers-loop.pid"
HEARTBEAT = DATA / "live-producers-loop.json"
LOGFILE = DATA / "live-producers-loop.log"
INTERVAL = 120
DASHBOARD_MAX_AGE = 900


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


def run_step(name, cmd, timeout=300):
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(HERE))
        return {"step": name, "ok": r.returncode == 0, "sec": round(time.time() - t0, 2),
                "err": (r.stderr or "").strip()[-300:] if r.returncode else ""}
    except Exception as e:
        return {"step": name, "ok": False, "sec": round(time.time() - t0, 2), "err": str(e)[:300]}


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
    hb = {"schema": "console-live-producers-loop/v1", "pid": os.getpid(), "at": now_iso(),
          "intervalSec": INTERVAL, "dashboardMaxAgeSec": DASHBOARD_MAX_AGE, "steps": steps,
          "generatedAt": {n: generated_at(DATA / f)
                          for n, f in [("realtime", "realtime-search-live.json"),
                                       ("sansheng", "sansheng-live.json"),
                                       ("skills", "skill-registry-live.json"),
                                       ("tasks", "tasks-live.json"),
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
    a = ap.parse_args()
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
