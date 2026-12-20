#!/usr/bin/env python3
"""event_wake.py — 编译型蜂群第三刀：事件唤醒最小可行原型 + 热 worktree 并行吞吐基准。

做什么
------
1) watch: 监听文件/目录变化（账本落盘、回执到达、队列文件变更），变化即产出
   一条 JSON 事件（stdout 一行一条），可选 --exec 跑一条本地命令。
   这是替代「15 分钟 cron 轮询巡检」的本地原型：cron 最坏延迟 15 分钟，
   事件唤醒延迟实测见 selftest（ms 级）。
2) selftest: 实测「写文件 -> 事件被检出」的延迟（inotify 与轮询两种后端）。
3) bench: 热 worktree 便宜模型并行吞吐严格基准：同一小任务串行 vs 并行 N 路，
   报实测墙钟与倍数。模型路走 DeepSeek helper 真调用；local 路为本地确定性
   CPU 任务（明标模拟，CPU 受限不代表模型 I/O 并行收益）。

诚实边界（重要）
----------------
- 本原型只做到「本地进程感知文件事件 + 可选本地命令」。宿主 spawn（唤醒
  Muse 子代理 / 常驻席位）未直连：没有宿主提供的 spawn 接口时，事件只能
  落到本地命令或被上层进程读走，不能声称已替代 cron 的唤醒职责。
- inotify 后端用 ctypes 直调 libc（无 watchdog 依赖）；不可用时自动降级
  为 mtime 轮询（默认 50ms），降级会在事件里标 backend=poll，不假装。
- bench 的模型倍数只对「同任务、同模型、同时段」成立；API 限流/排队会
  压低并行收益，报告须带成功数与单路延迟一起看，不外推 ×50。

用法
----
  python3 scripts/event_wake.py watch <path>... [--exec CMD] [--debounce-ms 50]
  python3 scripts/event_wake.py selftest [--trials 20]
  python3 scripts/event_wake.py bench [--n 8] [--parallel 1,4,8] [--mode model|local]
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import select
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# ---------------------------------------------------------------- inotify 后端
_IN_NONBLOCK = 0o4000
_IN_CLOEXEC = 0o2000000
_IN_MODIFY = 0x00000002
_IN_CLOSE_WRITE = 0x00000008
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
_IN_DELETE = 0x00000200
_IN_DELETE_SELF = 0x00000400
_IN_MOVE_SELF = 0x00000800
_IN_IGNORED = 0x00008000
_IN_MASK = (_IN_MODIFY | _IN_CLOSE_WRITE | _IN_MOVED_TO | _IN_CREATE
            | _IN_DELETE | _IN_DELETE_SELF | _IN_MOVE_SELF)


class InotifyBackend:
    """ctypes 直调 libc inotify。init 失败抛 OSError，由调用方降级轮询。"""

    name = "inotify"

    def __init__(self, paths: list[Path]):
        self._libc = ctypes.CDLL("libc.so.6", use_errno=True)
        fd = self._libc.inotify_init1(_IN_NONBLOCK | _IN_CLOEXEC)
        if fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1 failed")
        self.fd = fd
        self._wd_to_path: dict[int, Path] = {}
        self._active_targets: dict[str, tuple[int, int]] = {}
        self._paths = list(paths)
        self._last_rewatch = 0.0
        for p in paths:
            # 缺失路径也挂父目录：文件/目录后创建时父目录事件能报出；
            # 目录本体后创建再由 maybe_rewatch 补挂（见下）。
            target = p if p.is_dir() else p.parent
            if not self._add_watch(target) and target.exists():
                raise OSError(ctypes.get_errno(),
                              f"inotify_add_watch {target}")
        self._watched = {str(p) for p in paths}

    def _add_watch(self, target: Path) -> bool:
        if str(target) in self._active_targets:
            return True
        if not target.is_dir():
            return False  # 父目录尚不存在，等补挂周期再试
        wd = self._libc.inotify_add_watch(
            self.fd, os.fsencode(str(target)), _IN_MASK)
        if wd < 0:
            return False
        self._wd_to_path[wd] = target
        self._active_targets[str(target)] = (wd, target.stat().st_ino)
        return True

    def _drop_watch(self, target: Path) -> None:
        cur = self._active_targets.pop(str(target), None)
        if cur is not None:
            self._libc.inotify_rm_watch(self.fd, cur[0])
            self._wd_to_path.pop(cur[0], None)

    def maybe_rewatch(self) -> list[str]:
        """周期补挂：启动时不存在、后来创建的监听目录补挂本体，
        否则目录内新文件永远漏报。返回本次新补挂的目录。"""
        now = time.monotonic()
        if now - self._last_rewatch < 0.5:
            return []
        self._last_rewatch = now
        added = []
        for p in self._paths:
            for target in (p, p.parent):
                if not target.is_dir():
                    continue
                cur = self._active_targets.get(str(target))
                if cur is not None and cur[1] != target.stat().st_ino:
                    # 目录移走重建：旧 watch 挂旧 inode，必须摘除重挂，
                    # 否则新目录回执永远漏报
                    self._drop_watch(target)
                    cur = None
                if cur is None and self._add_watch(target):
                    added.append(str(target))
        return added

    def poll_events(self, timeout_s: float) -> list[str]:
        """等 timeout_s，返回变化的路径列表（可能为空）。"""
        r, _, _ = select.select([self.fd], [], [], timeout_s)
        if not r:
            return []
        data = os.read(self.fd, 65536)
        out: list[str] = []
        i = 0
        while i + 16 <= len(data):
            wd, _mask, _cookie, name_len = (
                int.from_bytes(data[i:i + 4], "little", signed=True),
                int.from_bytes(data[i + 4:i + 8], "little"),
                int.from_bytes(data[i + 8:i + 12], "little"),
                int.from_bytes(data[i + 12:i + 16], "little"),
            )
            name = data[i + 16:i + 16 + name_len].split(b"\0")[0].decode(
                "utf-8", "replace")
            base = self._wd_to_path.get(wd)
            if _mask & _IN_IGNORED and base is not None:
                # 目录被删/移走，watch 已失效：摘除登记，待重建后补挂
                del self._wd_to_path[wd]
                self._active_targets.pop(str(base), None)
            if base is not None:
                out.append(str(base / name) if name else str(base))
            i += 16 + name_len
        # 监听的是具体文件时，只报该文件；监听目录时全报。
        return [p for p in out
                if p in self._watched
                or any(p.startswith(w + os.sep) for w in self._watched)]

    def close(self) -> None:
        os.close(self.fd)


class PollBackend:
    """mtime_ns+size 快照轮询。无 inotify 时的诚实降级。"""

    name = "poll"

    def __init__(self, paths: list[Path], interval_s: float = 0.05):
        self.paths = paths
        self.interval_s = interval_s
        self._snap = self._take()

    def _take(self) -> dict[str, tuple[int, int]]:
        snap: dict[str, tuple[int, int]] = {}
        for p in self.paths:
            targets = [p] if not p.is_dir() else list(p.iterdir())
            for t in targets:
                try:
                    st = t.stat()
                    snap[str(t)] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    snap[str(t)] = (-1, -1)
        return snap

    def poll_events(self, timeout_s: float) -> list[str]:
        time.sleep(min(self.interval_s, timeout_s))
        new = self._take()
        changed = [k for k, v in new.items() if self._snap.get(k) != v]
        self._snap = new
        return changed

    def close(self) -> None:
        pass


def make_backend(paths: list[Path], force_poll: bool = False):
    if not force_poll:
        try:
            return InotifyBackend(paths)
        except OSError:
            pass
    return PollBackend(paths)


# ---------------------------------------------------------------- 事件总线
class EventWake:
    """去抖 + 去重：同一路径在 debounce 窗口内的多次变化合并为一条事件。"""

    def __init__(self, paths: list[Path], debounce_ms: int = 50,
                 force_poll: bool = False):
        self.paths = paths
        self.debounce_s = debounce_ms / 1000.0
        self.backend = make_backend(paths, force_poll)
        self._last_emit: dict[str, tuple[int, int]] = {}

    def _fingerprint(self, path: str) -> tuple[int, int]:
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (-1, -1)

    def run(self, on_event, duration_s: float | None = None,
            stop: threading.Event | None = None) -> int:
        """阻塞运行，事件回调 on_event(dict)。返回发出事件数。"""
        deadline = None if duration_s is None else time.monotonic() + duration_s
        pending: dict[str, float] = {}  # path -> 首次检出 monotonic
        emitted = 0
        try:
            while True:
                if stop is not None and stop.is_set():
                    break
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    break
                wait = 0.05  # inotify select 有事件即返回；轮询后端按此节奏查
                if pending:
                    wait = min(wait, max(0.0, self.debounce_s -
                                         (now - min(pending.values()))))
                rewatch = getattr(self.backend, "maybe_rewatch", None)
                if rewatch is not None:
                    # 后创建的监听目录补挂本体；挂载时扫存量补发，
                    # 堵目录创建到 watch 挂上之间写入文件的竞态窗口
                    for added in rewatch():
                        if added in {str(p) for p in self.paths}:
                            pending.setdefault(added, time.monotonic())
                            try:
                                for child in Path(added).iterdir():
                                    pending.setdefault(str(child),
                                                       time.monotonic())
                            except OSError:
                                pass
                for path in self.backend.poll_events(wait):
                    pending.setdefault(path, time.monotonic())
                now = time.monotonic()
                ready = [p for p, t in pending.items()
                         if now - t >= self.debounce_s]
                for path in ready:
                    del pending[path]
                    fp = self._fingerprint(path)
                    if self._last_emit.get(path) == fp and fp != (-1, -1):
                        continue  # 同一版本重复检出，去重
                    self._last_emit[path] = fp
                    emitted += 1
                    on_event({
                        "event": "file_changed",
                        "path": path,
                        "backend": self.backend.name,
                        "mtime_ns": fp[0],
                        "size": fp[1],
                        "detected_at": time.time(),
                    })
        finally:
            self.backend.close()
        return emitted


# ---------------------------------------------------------------- selftest
def _latency_trials(force_poll: bool, trials: int) -> list[float]:
    latencies: list[float] = []
    with tempfile.TemporaryDirectory(prefix="event-wake-") as td:
        target = Path(td) / "ledger.json"
        target.write_text("{}")
        wake = EventWake([target], debounce_ms=0, force_poll=force_poll)
        got = threading.Event()
        detect_t: list[float] = []

        def on_event(_ev):
            detect_t.append(time.monotonic())
            got.set()

        stop = threading.Event()
        th = threading.Thread(
            target=wake.run, args=(on_event,),
            kwargs={"stop": stop}, daemon=True)
        th.start()
        time.sleep(0.2)  # 等后端就绪
        for i in range(trials):
            got.clear()
            detect_t.clear()
            t0 = time.monotonic()
            target.write_text(json.dumps({"i": i, "pad": "x" * i}))
            if got.wait(timeout=5):
                latencies.append((detect_t[0] - t0) * 1000.0)
            # 随机间隔，避免与轮询周期锁相把延迟测虚低
            time.sleep(0.03 + (i * 37 % 60) / 1000.0)
        stop.set()
        th.join(timeout=2)
    return latencies


def cmd_selftest(args) -> int:
    print(f"selftest trials={args.trials} (debounce=0, 写文件->事件检出)")
    ok = True
    for label, force_poll in (("inotify", False), ("poll(50ms)", True)):
        lat = _latency_trials(force_poll, args.trials)
        if len(lat) < args.trials:
            ok = False
            print(f"  {label}: 只检出 {len(lat)}/{args.trials} 次事件 FAIL")
            continue
        lat_sorted = sorted(lat)
        p95 = lat_sorted[min(len(lat) - 1, int(len(lat) * 0.95))]
        print(f"  {label}: n={len(lat)} median={statistics.median(lat):.2f}ms "
              f"p95={p95:.2f}ms max={max(lat):.2f}ms")
    print("  对照: 15 分钟 cron 最坏延迟 900000ms，平均 450000ms")
    print("selftest", "PASS" if ok else "FAIL")
    return 0 if ok else 1


# ---------------------------------------------------------------- bench
DEEPSEEK_HELPER = Path.home() / (
    "workspace/custom-connectors/custom.openai-next/bin/chat.py")
BENCH_PROMPT = "只回数字，不要解释：17+25 等于几？"


def _model_task(idx: int, workdir: Path) -> dict:
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(DEEPSEEK_HELPER), "chat",
         "deepseek-v4.1-flash", BENCH_PROMPT],
        capture_output=True, text=True, timeout=180, cwd=workdir)
    dt = time.monotonic() - t0
    out = proc.stdout or ""
    ok = proc.returncode == 0 and "(200," in out
    m = re.search(r"'total_tokens': (\d+)", out)
    (workdir / f"result-{idx}.txt").write_text(
        f"ok={ok} seconds={dt:.3f}\n{out[:500]}\n")
    return {"idx": idx, "ok": ok, "seconds": dt,
            "tokens": int(m.group(1)) if m else None}


def _local_task(idx: int, workdir: Path) -> dict:
    """本地确定性 CPU 任务（明标模拟）：sha256 链。CPU 受限，并行收益有上限。"""
    import hashlib
    t0 = time.monotonic()
    h = b"seed"
    for _ in range(300_000):
        h = hashlib.sha256(h).digest()
    dt = time.monotonic() - t0
    (workdir / f"result-{idx}.txt").write_text(f"{h.hex()}\n")
    return {"idx": idx, "ok": True, "seconds": dt, "tokens": None}


def _make_hot_worktrees(n: int) -> tuple[Path, list[Path], float]:
    """临时仓库预建 n 个 worktree（热池）。返回 (根目录, worktree 列表, 冷建耗时s)。"""
    root = Path(tempfile.mkdtemp(prefix="hot-worktree-"))
    repo = root / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "b@b",
           "GIT_COMMITTER_NAME": "bench", "GIT_COMMITTER_EMAIL": "b@b"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)],
                   check=True, env=env)
    (repo / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "seed"],
                   check=True, env=env)
    t0 = time.monotonic()
    trees = []
    for i in range(n):
        wt = root / f"wt-{i}"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q",
                        "-b", f"bench-{i}", str(wt)],
                       check=True, env=env)
        trees.append(wt)
    return root, trees, time.monotonic() - t0


def cmd_bench(args) -> int:
    n = args.n
    levels = [int(x) for x in args.parallel.split(",")]
    task = _model_task if args.mode == "model" else _local_task
    root, trees, cold_s = _make_hot_worktrees(n)
    print(f"bench mode={args.mode} n={n} levels={levels}")
    print(f"  冷建 {n} 个 worktree: {cold_s:.2f}s "
          f"({cold_s / n * 1000:.0f}ms/个)；热池复用后每轮建池成本 0")
    if args.mode == "model":
        print(f"  模型 deepseek-v4.1-flash via {DEEPSEEK_HELPER}")
        print(f"  同一提示词: {BENCH_PROMPT!r}")
    else:
        print("  明标: 本地确定性 CPU 模拟，非模型调用")
    results: dict[int, dict] = {}
    try:
        for par in levels:
            for wt in trees:  # 清上一轮结果，worktree 本身热复用
                for f in wt.glob("result-*.txt"):
                    f.unlink()
            t0 = time.monotonic()
            with ThreadPoolExecutor(max_workers=par) as pool:
                rows = list(pool.map(
                    lambda i: task(i, trees[i]), range(n)))
            wall = time.monotonic() - t0
            ok_n = sum(1 for r in rows if r["ok"])
            files = sum(1 for wt in trees
                        for _ in wt.glob("result-*.txt"))
            tokens = [r["tokens"] for r in rows if r["tokens"]]
            results[par] = {"wall": wall, "ok": ok_n}
            print(f"  parallel={par}: wall={wall:.2f}s ok={ok_n}/{n} "
                  f"落盘={files}/{n} 单路中位="
                  f"{statistics.median([r['seconds'] for r in rows]):.2f}s"
                  + (f" tokens合计={sum(tokens)}" if tokens else ""))
    finally:
        subprocess.run(["rm", "-rf", str(root)], check=False)
    base = results[levels[0]]["wall"]
    for par in levels[1:]:
        print(f"  倍数 parallel={par} vs {levels[0]}: "
              f"{base / results[par]['wall']:.2f}x（实测，不外推）")
    all_ok = all(r["ok"] == n for r in results.values())
    print("bench", "PASS" if all_ok else "FAIL(有任务失败，倍数仅供参考)")
    return 0 if all_ok else 1


# ---------------------------------------------------------------- watch
def cmd_watch(args) -> int:
    paths = [Path(p) for p in args.paths]
    wake = EventWake(paths, debounce_ms=args.debounce_ms,
                     force_poll=args.poll)
    print(json.dumps({"event": "watching", "backend": wake.backend.name,
                      "paths": [str(p) for p in paths],
                      "note": "本地原型: 宿主 spawn 未直连，事件只到本地"},
                     ensure_ascii=False), flush=True)

    def on_event(ev):
        print(json.dumps(ev, ensure_ascii=False), flush=True)
        if args.exec:
            subprocess.Popen(args.exec, shell=True,
                             env={**os.environ,
                                  "EVENT_WAKE_PATH": ev["path"]})

    try:
        wake.run(on_event, duration_s=args.duration)
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch", help="监听文件变化，JSON 事件逐行输出")
    w.add_argument("paths", nargs="+")
    w.add_argument("--exec", help="事件时跑的本地命令（$EVENT_WAKE_PATH）")
    w.add_argument("--debounce-ms", type=int, default=50)
    w.add_argument("--poll", action="store_true", help="强制轮询后端")
    w.add_argument("--duration", type=float, default=None,
                   help="运行秒数（默认常驻）")
    w.set_defaults(fn=cmd_watch)
    s = sub.add_parser("selftest", help="实测事件检出延迟")
    s.add_argument("--trials", type=int, default=20)
    s.set_defaults(fn=cmd_selftest)
    b = sub.add_parser("bench", help="热 worktree 并行吞吐基准")
    b.add_argument("--n", type=int, default=8)
    b.add_argument("--parallel", default="1,4,8")
    b.add_argument("--mode", choices=["model", "local"], default="model")
    b.set_defaults(fn=cmd_bench)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
