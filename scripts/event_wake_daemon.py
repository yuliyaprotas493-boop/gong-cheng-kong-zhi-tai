#!/usr/bin/env python3
"""event_wake_daemon.py — 事件唤醒接生产（蓝图第四阶段③）。

监听账本/回执/outbox 落盘（inotify，复用 event_wake.EventWake），去抖+冷却后
触发本地确定性命令：ensure_loops.py（幂等拉起三 loop）+
succession_probe.py --caller event-wake（只读账本判定，留痕）。

诚实边界：宿主 spawn 未直连——事件只能触发本地命令，不能唤醒 Muse 子代理/
常驻席位，不替代 15 分钟 cron 的唤醒职责；cron 兜底保留不动。本 daemon 只把
「账本变了→ensure/probe 判定」从最坏 15 分钟压到秒级（冷却窗口内合并）。

监听清单（亲核存在后定，2026-12-20）：
  backend/data/commitments.json   账本唯一真相落盘
  backend/data/receipts/          回执目录（新文件即信号）
  backend/data/relay-outbox.jsonl 中继出站队列
不监听：ensure-loops.jsonl / succession-probe.jsonl / event-wake.jsonl（触发
命令与本 daemon 自身产物，监听必自触发）；tasks-live.json 等 *-live 投影
（生产者高频刷新，无状态跃迁语义，只会把冷却窗口拉满空转）。

用法：
  python3 scripts/event_wake_daemon.py              # 真触发常驻
  python3 scripts/event_wake_daemon.py --ensure     # 幂等拉起（ensure_loops 纳管，
                                                    # 已在跑报 already-running）
  python3 scripts/event_wake_daemon.py --dry-run    # 只记录不执行触发命令
  python3 scripts/event_wake_daemon.py --selftest   # 临时文件隔离自测
停：kill $(cat backend/data/.event-wake-daemon.pid)

开机自启接线（2026-12-20 深夜分片B）：无 systemd user bus，不装 unit；
ensure_loops.py 第 4 步调本脚本 --ensure，cron 每 15 分钟跑 ensure_loops
即兜底拉回（重启后最坏空窗 = 一个 cron 周期），人工一条 ensure_loops
亦可。daemon 触发 ensure_loops 时带 --skip-wake-daemon --trigger
event-wake，断递归边且事件行不污染 ensure_watch 的 cron 恰+1 判定。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from event_wake import EventWake  # noqa: E402
import event_wake_recovery as recovery  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "backend" / "data"
DEFAULT_WATCH = [DATA / "commitments.json", DATA / "receipts",
                 DATA / "relay-outbox.jsonl"]
DEFAULT_LOG = DATA / "event-wake.jsonl"
DEFAULT_PIDFILE = DATA / ".event-wake-daemon.pid"
IGNORE_NAMES = {"ensure-loops.jsonl", "succession-probe.jsonl",
                "event-wake.jsonl", "idle-refill-shadow.jsonl"}
LOG_MAX_BYTES = 5 * 1024 * 1024


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class JsonlLog:
    def __init__(self, path: Path, max_bytes: int = LOG_MAX_BYTES):
        self.path, self.max_bytes = path, max_bytes
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, obj: dict) -> None:
        line = json.dumps({"at": now_iso(), **obj}, ensure_ascii=False)
        with self._lock:
            try:
                if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                    os.replace(self.path, str(self.path) + ".1")  # 只留一份轮转
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError as e:
                print(f"event-wake log write failed: {e}", file=sys.stderr)


class Daemon:
    def __init__(self, watch, commands, debounce_s, cooldown_s, dry_run, log):
        self.watch, self.commands = watch, commands
        self.debounce_s, self.cooldown_s = debounce_s, cooldown_s
        self.dry_run, self.log = dry_run, log
        self._cond = threading.Condition()
        self._pending: set[str] = set()
        self._last_trigger = 0.0  # monotonic；0 = 从未触发，首事件立即放行
        self._stop = threading.Event()
        self.trigger_count = 0
        self._seen = recovery.load_seen(log.path.parent)
        self._seen_lock = threading.Lock()

    def on_event(self, ev: dict) -> None:
        path = ev.get("path", "")
        if Path(path).name in IGNORE_NAMES:
            return  # 自触发防护：自身/触发命令产物永不入 pending
        if path in {str(w) for w in self.watch} and Path(path).is_dir():
            return  # 空目录创建/重建本身不是回执，不触发（防空转）
        with self._seen_lock:
            if recovery.mark_seen(self._seen, path):
                recovery.save_seen(self.log.path.parent, self._seen)
        with self._cond:
            self._pending.add(path)
            self._cond.notify_all()

    def _run_commands(self, reasons: list[str]) -> None:
        results = []
        for cmd in self.commands:
            if self.dry_run:
                results.append({"cmd": cmd, "dry_run": True})
                continue
            t0 = time.monotonic()
            try:
                r = subprocess.run(cmd, shell=True, capture_output=True,
                                   text=True, timeout=180, cwd=str(REPO))
                results.append({"cmd": cmd, "exit": r.returncode,
                                "seconds": round(time.monotonic() - t0, 2),
                                "stdout_tail": (r.stdout or "")[-300:],
                                "stderr_tail": (r.stderr or "")[-300:]})
            except Exception as e:  # 超时/启动失败如实记，不吞
                results.append({"cmd": cmd, "error": str(e),
                                "seconds": round(time.monotonic() - t0, 2)})
        self.log.write({"event": "triggered", "dry_run": self.dry_run,
                        "reasons": reasons, "results": results})

    def worker(self) -> None:
        while not self._stop.is_set():
            with self._cond:
                while not self._pending and not self._stop.is_set():
                    self._cond.wait(timeout=0.5)
                if self._stop.is_set():
                    return
                wait = self.cooldown_s - (time.monotonic() - self._last_trigger)
                if self._last_trigger and wait > 0:
                    # 冷却内：pending 合并等待，到期只触发一次（防风暴）
                    self._cond.wait(timeout=min(wait, 0.5))
                    continue
                reasons = sorted(self._pending)
                self._pending.clear()
                self._last_trigger = time.monotonic()
                self.trigger_count += 1
            self._run_commands(reasons)  # 锁外执行，期间事件继续合并进 pending

    def run(self, duration_s: float | None = None) -> int:
        # 缺失路径不跳过：父目录监听 + 周期补挂，后创建的回执目录/
        # outbox 文件照样触发（旧版过滤 existing，后创建永远漏报）。
        missing = [str(p) for p in self.watch if not p.exists()]
        if missing:
            self.log.write({"event": "alarm",
                            "kind": "missing_watch_paths",
                            "missing": missing,
                            "action": "父目录监听+周期补挂,后创建自动接上"})
            print(f"event-wake alarm: missing watch paths {missing}, "
                  "parent-watch + rewatch armed", file=sys.stderr)
        # 启动补扫停机期间回执：目录已存在时 inotify 不补报旧文件；
        # seen 持久化去重，同一回执重启只接力一次。
        with self._seen_lock:
            backlog = recovery.scan_unseen(self.watch, self._seen)
            if backlog:
                recovery.save_seen(self.log.path.parent, self._seen)
        if backlog:
            self.log.write({"event": "backlog_recovered",
                            "receipts": backlog,
                            "boundary": "只触发本地命令,不唤醒席位"})
            for path in backlog:
                self.on_event({"path": path})
        wake = EventWake(list(self.watch),
                         debounce_ms=int(self.debounce_s * 1000))
        self.log.write({"event": "started", "pid": os.getpid(),
                        "backend": wake.backend.name, "dry_run": self.dry_run,
                        "debounce_s": self.debounce_s,
                        "cooldown_s": self.cooldown_s,
                        "watch": [str(p) for p in self.watch],
                        "missing_pending_rewatch": missing,
                        "commands": self.commands,
                        "boundary": "宿主spawn未直连:只触发本地命令,不唤醒子代理,cron兜底保留"})
        th = threading.Thread(target=self.worker, daemon=True)
        th.start()
        try:
            wake.run(self.on_event, duration_s=duration_s, stop=self._stop)
        finally:
            self._stop.set()
            with self._cond:
                self._cond.notify_all()
            th.join(timeout=5)
            self.log.write({"event": "stopped", "pid": os.getpid(),
                            "triggers": self.trigger_count})
        return 0

    def stop(self) -> None:
        self._stop.set()


def acquire_single_instance(pidfile: Path):
    """flock 单实例。成功返回持锁 fd（须保持引用），已被占用返回 None。"""
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(pidfile) + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    pidfile.write_text(str(os.getpid()) + "\n")
    return fd


def default_commands() -> list[str]:
    py = sys.executable
    # --skip-wake-daemon 断递归边（daemon 不 ensure 自己）；
    # --trigger event-wake 使事件行与 cron 行可分（ensure_watch 只核 cron）。
    return [f"{py} {REPO}/scripts/ensure_loops.py"
            " --skip-wake-daemon --trigger event-wake",
            f"{py} {REPO}/scripts/succession_probe.py --caller event-wake"]


def _daemon_pid(pidfile: Path) -> int | None:
    """pidfile pid 且 /proc cmdline 是 daemon 主模式（非 --ensure）才算活。
    防 PID 复用误判（重启后残留 pidfile 旧 pid 被无关进程占用）。"""
    try:
        pid = int(pidfile.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes() \
            .replace(b"\0", b" ").decode("utf-8", "replace")
    except Exception:
        return None
    if "event_wake_daemon.py" in cmd and "--ensure" not in cmd:
        return pid
    return None


def cmd_ensure(args) -> int:
    """幂等拉起：flock 被占且 pidfile 核对通过 -> already-running；
    锁空闲 -> 脱离会话 spawn 主模式并等 pidfile 落盘核对。
    与三 loop 的 --ensure/--start 同构，ensure_loops 只需同构调用。"""
    pidfile = Path(args.pidfile)
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(pidfile) + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        pid = _daemon_pid(pidfile)
        if pid is not None:
            print(json.dumps({"event_wake_daemon": "already-running",
                              "pid": pid}))
            return 0
        print(json.dumps({"event_wake_daemon": "error",
                          "error": "flock held but pidfile/cmdline mismatch"}))
        return 1
    os.close(fd)  # 释放探测锁，spawn 的主模式自己抢（竞态由 flock 收口）
    argv = [sys.executable, str(Path(__file__).resolve()),
            "--pidfile", str(pidfile), "--log", args.log,
            "--debounce-sec", str(args.debounce_sec),
            "--cooldown-sec", str(args.cooldown_sec)]
    for w in args.watch or []:
        argv += ["--watch", w]
    for c in args.trigger_cmd or []:
        argv += ["--trigger-cmd", c]
    if args.dry_run:
        argv.append("--dry-run")
    out_path = pidfile.parent / "event-wake-daemon.out"
    with open(out_path, "ab") as out:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                 stdout=out, stderr=subprocess.STDOUT,
                                 start_new_session=True, close_fds=True,
                                 cwd=str(REPO))
    deadline = time.time() + 5
    while time.time() < deadline:
        pid = _daemon_pid(pidfile)
        if pid is not None:
            status = "started" if pid == child.pid else "already-running"
            print(json.dumps({"event_wake_daemon": status, "pid": pid}))
            return 0
        if child.poll() is not None:
            break
        time.sleep(0.1)
    print(json.dumps({"event_wake_daemon": "error",
                      "error": f"spawn 后 5s 内 pidfile 未核对通过"
                               f" child_rc={child.poll()}"}))
    return 1


def cmd_selftest() -> int:
    """临时副本隔离：触发真跑 / 冷却合并只补一次 / 单实例拒绝。不碰真实账本。"""
    checks = []
    with tempfile.TemporaryDirectory(prefix="event-wake-daemon-") as td:
        td = Path(td)
        watched = td / "commitments.json"
        watched.write_text("{}")
        count_file = td / "count.txt"
        mock = td / "mock_trigger.py"
        mock.write_text(
            "import sys\n"
            f"open({str(count_file)!r}, 'a').write('x\\n')\n")
        pidfile, log = td / ".daemon.pid", td / "event-wake.jsonl"
        cmd = [sys.executable, str(Path(__file__).resolve()),
               "--watch", str(watched), "--debounce-sec", "0.2",
               "--cooldown-sec", "2", "--pidfile", str(pidfile),
               "--log", str(log),
               "--trigger-cmd", f"{sys.executable} {mock}"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        try:
            time.sleep(1.0)
            checks.append(("daemon_started", proc.poll() is None
                           and pidfile.exists()))
            # 第二实例应被 flock 拒绝
            second = subprocess.run(cmd, capture_output=True, text=True,
                                    timeout=10)
            checks.append(("single_instance_rejected",
                           second.returncode == 3
                           and "already running" in
                           (second.stdout + second.stderr)))
            # 改文件 -> 触发命令真跑一次
            watched.write_text('{"i":1,"pad":"x"}')
            deadline = time.time() + 5
            while time.time() < deadline and not count_file.exists():
                time.sleep(0.1)
            n1 = len(count_file.read_text().splitlines()) \
                if count_file.exists() else 0
            checks.append(("trigger_ran_once", n1 == 1))
            # 冷却内连改 5 次 -> 不重复触发
            for i in range(5):
                watched.write_text(json.dumps({"i": 10 + i, "pad": "y" * i}))
                time.sleep(0.15)
            time.sleep(0.6)
            n2 = len(count_file.read_text().splitlines())
            checks.append(("cooldown_no_repeat", n2 == 1))
            # 冷却到期 -> pending 合并只补触发一次（不是 5 次）
            deadline = time.time() + 6
            while time.time() < deadline:
                if len(count_file.read_text().splitlines()) >= 2:
                    break
                time.sleep(0.1)
            time.sleep(0.8)
            n3 = len(count_file.read_text().splitlines())
            checks.append(("cooldown_pending_merged_once", n3 == 2))
            log_lines = [json.loads(x) for x in
                         log.read_text().splitlines() if x.strip()]
            checks.append(("log_started_and_triggered",
                           any(x["event"] == "started" for x in log_lines)
                           and sum(x["event"] == "triggered"
                                   for x in log_lines) == 2))
            # --ensure 已在跑 -> already-running 且 pid 不变
            ens = subprocess.run(cmd + ["--ensure"], capture_output=True,
                                 text=True, timeout=15)
            try:
                ens_doc = json.loads(ens.stdout.strip().splitlines()[-1])
            except Exception:
                ens_doc = {}
            checks.append(("ensure_already_running",
                           ens.returncode == 0
                           and ens_doc.get("event_wake_daemon")
                           == "already-running"
                           and ens_doc.get("pid") == proc.pid))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        # 后创建路径补挂：启动时回执目录与 outbox 都不存在，
        # 先启动 daemon 再创建，必须触发（旧版过滤缺失路径永远漏报）
        receipts = td / "receipts"
        outbox = td / "relay-outbox.jsonl"
        count2 = td / "count2.txt"
        mock2 = td / "mock2.py"
        mock2.write_text(f"open({str(count2)!r}, 'a').write('x\\n')\n")
        log2 = td / "event-wake2.jsonl"
        cmd2 = [sys.executable, str(Path(__file__).resolve()),
                "--watch", str(receipts), "--watch", str(outbox),
                "--debounce-sec", "0.2", "--cooldown-sec", "0.5",
                "--pidfile", str(td / ".daemon2.pid"),
                "--log", str(log2),
                "--trigger-cmd", f"{sys.executable} {mock2}"]
        proc2 = subprocess.Popen(cmd2, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
        try:
            time.sleep(1.0)
            checks.append(("late_daemon_started_despite_missing",
                           proc2.poll() is None))
            receipts.mkdir()
            time.sleep(1.0)  # 等周期补挂挂上目录本体
            (receipts / "r1.json").write_text("{}")
            deadline = time.time() + 5
            while time.time() < deadline and not count2.exists():
                time.sleep(0.1)
            log2_early = [json.loads(x) for x in
                          log2.read_text().splitlines() if x.strip()] \
                if log2.exists() else []
            checks.append(("late_created_receipt_triggers",
                           count2.exists()
                           and len(count2.read_text().splitlines()) >= 1
                           and any(str(receipts / "r1.json") in
                                   (x.get("reasons") or [])
                                   for x in log2_early
                                   if x["event"] == "triggered")))
            n_before = len(count2.read_text().splitlines()) \
                if count2.exists() else 0
            time.sleep(0.8)  # 过冷却
            outbox.write_text("{}\n")
            deadline = time.time() + 5
            while time.time() < deadline:
                if count2.exists() and \
                        len(count2.read_text().splitlines()) > n_before:
                    break
                time.sleep(0.1)
            checks.append(("late_created_outbox_triggers",
                           count2.exists()
                           and len(count2.read_text().splitlines())
                           > n_before))
            log2_lines = [json.loads(x) for x in
                          log2.read_text().splitlines() if x.strip()]
            checks.append(("missing_paths_alarmed",
                           any(x["event"] == "alarm"
                               and x.get("kind") == "missing_watch_paths"
                               for x in log2_lines)))
        finally:
            proc2.terminate()
            try:
                proc2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc2.kill()

        # 停机回执补扫+去重+目录重建重挂（P1）：回执在 daemon 启动前
        # 已落盘 -> 重启补扫只接力一次；再重启不重复；目录移走重建
        # 后新回执仍触发。触发原因须含回执路径，空目录不算过。
        receipts3 = td / "receipts3"
        receipts3.mkdir()
        (receipts3 / "r-old.json").write_text("{}")
        count3 = td / "count3.txt"
        mock3 = td / "mock3.py"
        mock3.write_text(f"open({str(count3)!r}, 'a').write('x\\n')\n")
        log3 = td / "event-wake3.jsonl"
        cmd3 = [sys.executable, str(Path(__file__).resolve()),
                "--watch", str(receipts3),
                "--debounce-sec", "0.2", "--cooldown-sec", "0.5",
                "--pidfile", str(td / ".daemon3.pid"),
                "--log", str(log3),
                "--trigger-cmd", f"{sys.executable} {mock3}"]

        def run_daemon3(seconds=2.5):
            pr = subprocess.Popen(cmd3, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True)
            try:
                time.sleep(seconds)
            finally:
                pr.terminate()
                try:
                    pr.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pr.kill()
            return len(count3.read_text().splitlines()) \
                if count3.exists() else 0

        n = run_daemon3()
        log3_lines = [json.loads(x) for x in
                      log3.read_text().splitlines() if x.strip()]
        checks.append(("backlog_receipt_recovered_once", n == 1 and any(
            str(receipts3 / "r-old.json") in (x.get("reasons") or [])
            for x in log3_lines if x["event"] == "triggered")))
        n = run_daemon3()
        checks.append(("backlog_restart_no_repeat", n == 1))
        # 目录移走重建：旧 watch 挂旧 inode，重挂后新回执须触发
        pr3 = subprocess.Popen(cmd3, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
        try:
            time.sleep(1.0)
            receipts3.rename(td / "receipts3-old")
            receipts3.mkdir()
            time.sleep(1.0)  # 等周期重挂识别 inode 变化
            (receipts3 / "r-new.json").write_text("{}")
            deadline = time.time() + 5
            while time.time() < deadline:
                if count3.exists() and \
                        len(count3.read_text().splitlines()) >= 2:
                    break
                time.sleep(0.1)
            time.sleep(0.8)
            n = len(count3.read_text().splitlines()) \
                if count3.exists() else 0
            log3_lines = [json.loads(x) for x in
                          log3.read_text().splitlines() if x.strip()]
            checks.append(("rebuilt_dir_new_receipt_triggers",
                           n == 2 and any(
                               str(receipts3 / "r-new.json") in
                               (x.get("reasons") or [])
                               for x in log3_lines
                               if x["event"] == "triggered")))
        finally:
            pr3.terminate()
            try:
                pr3.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pr3.kill()
        # --ensure 死后拉回：新 pid 存活，再 SIGTERM 收尾
        ens2 = subprocess.run(cmd + ["--ensure"], capture_output=True,
                              text=True, timeout=15)
        try:
            ens2_doc = json.loads(ens2.stdout.strip().splitlines()[-1])
        except Exception:
            ens2_doc = {}
        new_pid = ens2_doc.get("pid")
        checks.append(("ensure_started_after_kill",
                       ens2.returncode == 0
                       and ens2_doc.get("event_wake_daemon") == "started"
                       and isinstance(new_pid, int)
                       and new_pid != proc.pid
                       and _daemon_pid(pidfile) == new_pid))
        if isinstance(new_pid, int):
            try:
                os.kill(new_pid, signal.SIGTERM)
            except OSError:
                pass
    # 递归防护显式断言（DeepSeek 独审建议）：默认触发命令必带断边参数
    checks.append(("default_cmd_breaks_recursion",
                   any("--skip-wake-daemon" in c
                       and "--trigger event-wake" in c
                       for c in default_commands())))
    ok = True
    for name, passed in checks:
        print(f"  {name}: {'PASS' if passed else 'FAIL'}")
        ok = ok and passed
    print("selftest", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch", action="append", default=None,
                    help="监听路径（可重复；缺省账本+receipts+relay-outbox）")
    ap.add_argument("--debounce-sec", type=float, default=2.0)
    ap.add_argument("--cooldown-sec", type=float, default=60.0,
                    help="两次触发最小间隔（冷却内事件合并，到期补一次）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只记录触发，不执行触发命令")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--ensure", action="store_true",
                    help="幂等拉起：已在跑报 already-running，否则 spawn 主模式")
    ap.add_argument("--pidfile", default=str(DEFAULT_PIDFILE))
    ap.add_argument("--log", default=str(DEFAULT_LOG))
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--trigger-cmd", action="append", default=None,
                    help="触发命令（可重复；缺省 ensure_loops+succession_probe）")
    args = ap.parse_args()
    if args.selftest:
        return cmd_selftest()
    if args.ensure:
        return cmd_ensure(args)
    pidfile = Path(args.pidfile)
    lock_fd = acquire_single_instance(pidfile)
    if lock_fd is None:
        print("event_wake_daemon already running (flock held), refusing",
              file=sys.stderr)
        return 3
    watch = [Path(p) for p in args.watch] if args.watch else DEFAULT_WATCH
    daemon = Daemon(watch, args.trigger_cmd or default_commands(),
                    args.debounce_sec, args.cooldown_sec, args.dry_run,
                    JsonlLog(Path(args.log)))
    signal.signal(signal.SIGTERM, lambda *_: daemon.stop())
    signal.signal(signal.SIGINT, lambda *_: daemon.stop())
    try:
        return daemon.run(duration_s=args.duration)
    finally:
        try:
            if pidfile.read_text().strip() == str(os.getpid()):
                pidfile.unlink()
        except OSError:
            pass
        os.close(lock_fd)


if __name__ == "__main__":
    sys.exit(main())
