"""Local notification client for an enrolled owner SSH profile."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time


PHASES = {"waiting_user_acceptance": "成果等待验收", "blocked": "任务受阻",
          "deadline_reached": "目标已到期", "user_accepted": "已验收",
          "failed": "任务失败", "paused": "目标已暂停", "cancelled": "目标已取消"}


def update(snapshot, previous, send):
    items = snapshot["inbox"]["items"]
    phase = snapshot["status"]["phase"]
    # Keep only an opaque hash on disk and a count on the lock screen.
    mark = hashlib.sha256(json.dumps([phase if phase in PHASES else None, items],
                                      sort_keys=True).encode()).hexdigest()
    if mark != previous:
        summary = PHASES.get(phase, "")
        if items:
            summary = f"有 {len(items)} 项待处理" + ("，" + summary if summary else "")
        if summary:
            send(summary)
    return mark


def monitor(profile, backend):
    import fcntl
    cache = Path.home() / ".cache" / "console-mobile"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = hashlib.sha256(profile.encode()).hexdigest()
    state = cache / identity

    def send(message):
        args = (["termux-notification", "--id", str(int(identity[:7], 16)), "--title", "工程控制台",
                 "--content", message] if backend == "termux" else ["notify-send", "工程控制台", message])
        subprocess.run(args, check=True, timeout=15)

    with state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = state.read_text() if state.exists() else ""
        delay = 5
        while True:
            args = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                    "-oConnectTimeout=15", "-oServerAliveInterval=15", "-oServerAliveCountMax=2",
                    profile, "watch-sync"]
            with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as proc:
                try:
                    for line in proc.stdout:
                        snapshot = json.loads(line)
                        if "error" in snapshot:
                            raise RuntimeError("远端未确认权限或目标，请核对登记")
                        mark = update(snapshot, previous, send)
                        if mark != previous:
                            tmp = state.with_suffix(".tmp")
                            tmp.write_text(mark)
                            tmp.replace(state)
                            previous = mark
                        delay = 5
                finally:
                    if proc.poll() is None and sys.exc_info()[0] is not None:
                        proc.terminate()
            if proc.returncode == 0:
                continue
            if proc.returncode != 255:
                raise RuntimeError("远端监听失败")
            print(f"连接中断，{delay} 秒后重连", file=sys.stderr)
            time.sleep(delay)
            delay = min(delay * 2, 300)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile")
    parser.add_argument("--backend", choices=["termux", "desktop"], default="termux")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.profile):
        parser.error("expected SSH alias")
    monitor(args.profile, args.backend)
