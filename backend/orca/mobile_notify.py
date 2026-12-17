"""Local notification client for an enrolled owner SSH profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


PHASES = {"waiting_user_acceptance": "成果等待验收", "blocked": "任务受阻",
          "deadline_reached": "目标已到期", "user_accepted": "已验收",
          "failed": "任务失败", "paused": "目标已暂停", "cancelled": "目标已取消"}


def update(snapshot, previous, send):
    if isinstance(previous, dict):
        previous_mark = previous.get("mark", "")
        previous_cursor = previous.get("cursor", 0)
    else:
        previous_mark = previous if isinstance(previous, str) else ""
        previous_cursor = None
    if previous_cursor is not None and (type(previous_cursor) is not int or previous_cursor < 0):
        previous_cursor = None
    items = snapshot.get("inbox", {}).get("items", [])
    phase = snapshot.get("status", {}).get("phase", "")
    # Keep only an opaque hash on disk and a count on the lock screen.
    mark = hashlib.sha256(json.dumps([phase if phase in PHASES else None, items],
                                      sort_keys=True).encode()).hexdigest()
    replay = snapshot.get("events", {})
    if not isinstance(replay, dict):
        replay = {}
    cursor = replay.get("cursor", previous_cursor)
    if type(cursor) is not int or cursor < 0:
        cursor = previous_cursor
    if mark != previous_mark or cursor != previous_cursor or replay.get("resetRequired"):
        parts = []
        if replay.get("resetRequired"):
            parts.append("部分离线事件已过保留期，已同步当前状态")
        elif replay.get("items"):
            parts.append(f"目标有 {len(replay['items'])} 项新变化")
        if items:
            parts.append(f"当前有 {len(items)} 项待处理")
        summary = PHASES.get(phase, "")
        if summary:
            parts.append(summary)
        if parts:
            send("；".join(parts))
    return {"mark": mark, "cursor": cursor}


def read_state(path):
    if not path.exists():
        return {"mark": "", "cursor": None}
    raw = path.read_text().strip()
    try:
        state = json.loads(raw)
    except json.JSONDecodeError:
        # Migrate the previous version, which persisted only the opaque hash.
        return {"mark": raw, "cursor": None}
    if (not isinstance(state, dict) or not isinstance(state.get("mark"), str)
            or (state.get("cursor") is not None
                and (type(state.get("cursor")) is not int or state["cursor"] < 0))):
        return {"mark": "", "cursor": None}
    return {"mark": state["mark"], "cursor": state["cursor"]}


def write_state(path, state):
    tmp = path.with_suffix(".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle, separators=(",", ":"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def monitor(profile, backend):
    import fcntl
    cache = Path.home() / ".cache" / "console-mobile"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    if cache.is_symlink() or not cache.is_dir():
        raise RuntimeError("notification cache must be a private directory")
    cache.chmod(0o700)
    identity = hashlib.sha256(profile.encode()).hexdigest()
    state = cache / identity

    def send(message):
        args = (["termux-notification", "--id", str(int(identity[:7], 16)), "--title", "工程控制台",
                 "--content", message] if backend == "termux" else ["notify-send", "工程控制台", message])
        subprocess.run(args, check=True, timeout=15)

    with state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = read_state(state)
        delay = 5
        while True:
            args = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                    "-oConnectTimeout=15", "-oServerAliveInterval=15", "-oServerAliveCountMax=2",
                    profile, "watch-sync" if previous["cursor"] is None else
                    f"watch-sync {previous['cursor']}"]
            with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as proc:
                try:
                    for line in proc.stdout:
                        snapshot = json.loads(line)
                        if "error" in snapshot:
                            raise RuntimeError("远端未确认权限或目标，请核对登记")
                        mark = update(snapshot, previous, send)
                        if mark != previous:
                            write_state(state, mark)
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
