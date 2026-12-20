#!/usr/bin/env python3
"""三常驻 loop + 事件唤醒 daemon 确定性自恢复探针 (零模型 token)。

背景: VM 重启后 watchdog / snapshot_loop / live_producers_loop 不会自起,
现有兜底是宿主 cron `console-watchdog-backup` 每 15 分钟以 agent 模式
依次跑三条 ensure 命令 (最坏延迟 = 15 分钟调度 + agent 启动 + ensure 本身,
且每轮烧模型 token)。本脚本把三条 ensure 收成一条确定性命令, 供:
  - cron 第 1-3 步替换为单命令 (接线须另行审查, 本脚本不改 cron);
  - 将来若有开机自启 / 更短周期确定性调度, 直接挂本命令;
  - 人工恢复时一条命令拉齐并留痕。

顺序与现 cron 一致: watchdog --ensure -> snapshot_loop --start ->
live_producers_loop --ensure -> event_wake_daemon --ensure (2026-12-20
深夜分片B 纳管: 无 systemd user bus, 本命令即开机自启/兜底拉回路,
cron 每 15 分钟跑本命令, 重启后 daemon 最坏空窗一个 cron 周期)。
四者各自单实例幂等 (pidfile+cmdline 核对, snapshot/daemon 另有 flock),
已在跑报 already-running, 不是故障; pidfile 残留旧 pid (VM 重启后)
因 /proc cmdline 核对不过会被判不在跑并重新拉起。daemon 无心跳文件
(事件驱动静默期不写日志), check-only 对其只判存活 (livenessOnly,
heartbeatFresh=alive), 已知盲区: 进程活但 inotify 卡死判不出。
daemon 触发本命令时带 --skip-wake-daemon --trigger event-wake:
断递归边, 且事件行与 cron 行可分 (ensure_watch 只核非 event-wake 行
恰+1, 事件行另计风暴上限)。ok/exit 含 daemon (拉起失败不静默)。

用法:
  python3 scripts/ensure_loops.py            # ensure 三 loop, 留痕 jsonl
  python3 scripts/ensure_loops.py --check-only  # 只探活/心跳年龄, 不拉起
  python3 scripts/ensure_loops.py --selftest    # 离线自测, 不动真进程

exit: 0=三 loop 均存活 (check-only 时另要求心跳未超阈); 1=有 loop 未恢复/
心跳过期; 2=用法错误。留痕: backend/data/ensure-loops.jsonl (运行态,
.gitignore 已忽略 backend/data/*), 每行一轮结果含各步耗时与 pid 前后。

边界: watchdog 本体默认仓内 backend/orca/watchdog.py, pidfile/status
在 backend/data (与仓内 watchdog 落盘口径一致); env CONSOLE_WATCHDOG_PY
覆盖时 pidfile/status/数据目录随覆盖文件父目录 (旧仓外口径兼容)。
本脚本只拉起不改其口径。

波6分片D: ensure 模式末尾顺带跑 data_governance.py patrol (组织防
膨胀治理每日轮转+水位, 脚本内部节流, 多数轮次只 stat)。治理结果记
result.governance, 失败记 governanceError; 不改三 loop 的 ok/exit
口径 (ensure_watch 只认 ok), 水位报警面走 alarm_schedule governance
源进告警卡。env CONSOLE_GOVERNANCE=0 可关 (测试/急停)。check-only
只读不跑治理。本脚本留痕 append 持 ensure-loops.jsonl.gov-lock
哨兵锁 (与治理轮转共锁, 锁内开文件防落旧 inode)。
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "backend" / "data"
_WATCHDOG_OVERRIDE = os.environ.get("CONSOLE_WATCHDOG_PY")
WATCHDOG_PY = Path(_WATCHDOG_OVERRIDE) if _WATCHDOG_OVERRIDE else \
    REPO / "backend" / "orca" / "watchdog.py"
# 仓内 watchdog 的 pidfile/status 落 backend/data; env 覆盖仓外本体时
# 随覆盖文件父目录 (旧口径), 不把两套落盘混读。
WATCHDOG_DATA = WATCHDOG_PY.parent if _WATCHDOG_OVERRIDE else DATA
LOG = DATA / "ensure-loops.jsonl"

# name, ensure 命令, pidfile, cmdline 须含, 心跳文件, 心跳时间字段, 心跳阈秒
LOOPS = [
    ("watchdog", [str(WATCHDOG_PY), "--ensure"],
     WATCHDOG_DATA / ".watchdog.pid", ("watchdog.py", "--watch"),
     WATCHDOG_DATA / "watchdog-status.json", "at", 180),
    ("snapshot_loop", [str(REPO / "backend/orca/snapshot_loop.py"), "--start"],
     DATA / ".snapshot-loop.pid", ("snapshot_loop.py", "--watch"),
     DATA / "snapshot-loop-live.json", "lastCycleAt", 120),
    ("live_producers", [str(REPO / "backend/orca/live_producers_loop.py"), "--ensure"],
     DATA / ".live-producers-loop.pid", ("live_producers_loop.py", "--watch"),
     DATA / "live-producers-loop.json", "at", 300),
    ("event_wake_daemon", [str(REPO / "scripts/event_wake_daemon.py"), "--ensure"],
     DATA / ".event-wake-daemon.pid", ("event_wake_daemon.py",),
     None, None, None),  # 无心跳: liveness-only, 见 probe
]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pid_alive(pid, needles):
    try:
        cmd = Path(f"/proc/{int(pid)}/cmdline").read_bytes() \
            .replace(b"\0", b" ").decode("utf-8", "replace")
    except Exception:
        return False
    return all(n in cmd for n in needles)


def daemon_pid(pidfile, needles):
    try:
        pid = int(Path(pidfile).read_text().strip())
    except Exception:
        return None
    return pid if pid_alive(pid, needles) else None


def heartbeat_age(path, field):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        at = datetime.fromisoformat(str(doc[field]).replace("Z", "+00:00"))
        return round((datetime.now(timezone.utc) - at).total_seconds(), 1)
    except Exception:
        return None


def probe(loop):
    name, _cmd, pidfile, needles, hb, field, limit = loop
    pid = daemon_pid(pidfile, needles)
    if hb is None:  # liveness-only (event_wake_daemon): 不伪造心跳
        return {"name": name, "pid": pid, "alive": pid is not None,
                "heartbeatAgeSec": None, "heartbeatLimitSec": None,
                "heartbeatFresh": pid is not None, "livenessOnly": True}
    age = heartbeat_age(hb, field)
    return {"name": name, "pid": pid, "alive": pid is not None,
            "heartbeatAgeSec": age, "heartbeatLimitSec": limit,
            "heartbeatFresh": age is not None and age <= limit}


def run_ensure(loop, timeout=150):
    name, cmd = loop[0], loop[1]
    before = probe(loop)
    t0 = time.time()
    try:
        env = dict(os.environ)
        if name == "watchdog":
            # env 持久化 (2026-12-20 自主唤醒同步): 数据目录钉死生产目录,
            # 不靠调用方 shell; autorun config 在此注入绝对路径。
            env["CONSOLE_DATA_DIR"] = str(WATCHDOG_DATA)
            env["CONSOLE_GOAL_AUTORUN_CONFIG"] = str(DATA / "goal-autorun.json")  # 2026-12-20 绽批准启用单目标灰度; 急停=删此注入+删config+重启watchdog
        r = subprocess.run([sys.executable] + cmd, capture_output=True,
                           text=True, timeout=timeout, env=env)
        out, rc = r.stdout.strip(), r.returncode
        err = r.stderr.strip()[-300:]
    except subprocess.TimeoutExpired:
        out, rc, err = "", None, f"timeout {timeout}s"
    parsed = None
    try:
        parsed = json.loads(out)  # snapshot --start 输出多行 indent JSON
    except Exception:
        for line in reversed(out.splitlines()):
            try:
                parsed = json.loads(line)
                break
            except Exception:
                continue
    after = probe(loop)
    return {"name": name, "before": before, "after": after,
            "ensureRc": rc, "ensureOut": parsed, "ensureErr": err or None,
            "durationSec": round(time.time() - t0, 2),
            "recovered": (not before["alive"]) and after["alive"],
            "ok": after["alive"]}


def run_governance(timeout=120):
    """治理 patrol 子进程 (节流在治理脚本内)。返回紧凑摘要 dict;
    任何失败抛异常由调用方记 governanceError, 不拖垮 loop ensure。
    波8分片A P0-1: 独立进程组, 超时 killpg 整组清理 (不留孤儿
    持锁); stdout 非 JSON 时带 stderr 尾巴抛错明标。"""
    import signal
    script = REPO / "scripts" / "data_governance.py"
    p = subprocess.Popen([sys.executable, str(script), "patrol"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException as exc:  # 超时/自身被信号: 整组清理不留孤儿
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        try:
            p.wait(timeout=5)
        except Exception:
            pass
        for pipe in (p.stdout, p.stderr):
            try:
                if pipe:
                    pipe.close()
            except Exception:
                pass
        if isinstance(exc, subprocess.TimeoutExpired):
            raise TimeoutError(
                f"governance patrol timeout {timeout}s")
        raise
    try:
        doc = json.loads(out)
    except Exception:
        raise RuntimeError(
            f"governance stdout 非JSON exit={p.returncode} "
            f"stderr尾:{(err or '')[-200:]}")
    return {"exit": p.returncode, "applied": doc.get("applied"),
            "alarms": doc.get("alarms"),
            "cooldownBlocked": doc.get("cooldown_blocked"),
            "dataBytes": doc.get("data_bytes_excl_archive"),
            "archiveBytes": doc.get("archive_bytes")}


def selftest():
    checks = []
    def check(label, cond):
        checks.append({"check": label, "ok": bool(cond)})
    check("pid_alive 本进程", pid_alive(os.getpid(), ("ensure_loops.py",)))
    check("pid_alive cmdline 不符判死", not pid_alive(os.getpid(), ("watchdog.py",)))
    check("pid_alive 不存在 pid 判死", not pid_alive(99999999, ("x",)))
    check("daemon_pid 缺文件判 None", daemon_pid("/nonexistent/x.pid", ("x",)) is None)
    check("heartbeat_age 缺文件判 None", heartbeat_age("/nonexistent/x.json", "at") is None)
    check("三 loop 顺序与 cron 一致+daemon殿后",
          [l[0] for l in LOOPS] == ["watchdog", "snapshot_loop",
                                    "live_producers", "event_wake_daemon"])
    _p = probe(LOOPS[-1])
    check("daemon liveness-only 不伪造心跳",
          _p["livenessOnly"] and _p["heartbeatAgeSec"] is None
          and _p["heartbeatFresh"] == _p["alive"])
    check("治理脚本存在", (REPO / "scripts" / "data_governance.py").is_file())
    check("watchdog 默认仓内路径存在",
          (WATCHDOG_PY.is_file() and WATCHDOG_DATA == WATCHDOG_PY.parent)
          if _WATCHDOG_OVERRIDE else
          (WATCHDOG_PY == REPO / "backend/orca/watchdog.py"
           and WATCHDOG_PY.is_file() and WATCHDOG_DATA == DATA))
    ok = all(c["ok"] for c in checks)
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true", help="只探活, 不拉起")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-log", action="store_true", help="不写 jsonl 留痕")
    ap.add_argument("--skip-wake-daemon", action="store_true",
                    help="跳过 event_wake_daemon 步 (daemon 自触发时断递归边)")
    ap.add_argument("--trigger", choices=["manual", "cron", "event-wake"],
                    default="manual", help="留痕 trigger 字段 (ensure_watch 分口径)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    t0 = time.time()
    loops = [l for l in LOOPS
             if not (a.skip_wake_daemon and l[0] == "event_wake_daemon")]
    skipped = (["event_wake_daemon"] if a.skip_wake_daemon else [])
    if a.check_only:
        steps = [probe(l) for l in loops]
        ok = all(s["alive"] and s["heartbeatFresh"] for s in steps)
        result = {"schema": "ensure-loops/v1", "mode": "check-only",
                  "trigger": a.trigger, "skipped": skipped,
                  "at": now_iso(), "ok": ok, "steps": steps,
                  "durationSec": round(time.time() - t0, 2)}
    else:
        steps = [run_ensure(l) for l in loops]
        ok = all(s["ok"] for s in steps)
        result = {"schema": "ensure-loops/v1", "mode": "ensure",
                  "trigger": a.trigger, "skipped": skipped,
                  "at": now_iso(), "ok": ok, "steps": steps,
                  "recovered": [s["name"] for s in steps if s["recovered"]],
                  "durationSec": round(time.time() - t0, 2)}
        if os.environ.get("CONSOLE_GOVERNANCE") != "0":
            try:
                result["governance"] = run_governance()
            except Exception as e:  # 治理失败明标, 不改 loop ok/exit
                result["governanceError"] = str(e)[:200]
        else:
            # 波8分片A P0-3: 急停明标, alarm 探针据此抑制 stale
            result["governanceSkipped"] = True
    if not a.no_log:
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            # 哨兵锁内开文件 append: 与治理轮转互斥, 不落旧 inode
            # 波8分片A P0-1: 锁等待带超时, 超时 logError 明标不死等
            with open(str(LOG) + ".gov-lock", "a+") as lock_f:
                _deadline = time.monotonic() + 30
                while True:
                    try:
                        fcntl.flock(lock_f,
                                    fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= _deadline:
                            raise TimeoutError("ensure留痕锁超时30s")
                        time.sleep(0.05)
                with open(LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps(result, ensure_ascii=False) + "\n")
        except Exception as e:  # 留痕失败明标, 不掩盖恢复结果
            result["logError"] = str(e)[:200]
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
