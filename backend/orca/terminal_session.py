"""Share one host-started, menu-driven terminal with an enrolled goal owner."""
import argparse
import errno
import json
import os
from pathlib import Path
import pty
import re
import secrets
import select
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mobile_goal import ChannelTasks, runner, wake


def endpoint(config, digest):
    folder = Path(config["dataDir"]) / ".terminals"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError("private socket directory required")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid enrollment")
    return folder / digest[:32]


def request(config, digest, command):
    if len(command.encode()) > 256:
        raise ValueError("oversized action")
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(3)
        client.connect(str(endpoint(config, digest)))
        client.sendall(command.encode())
        result = json.loads(client.recv(131072))
        if "error" in result:
            raise ValueError(result["error"])
        return result


def active(path, config, row, plan):
    if not wake.enrollment_matches(wake.read_config(path), config, row):
        return False
    root = ChannelTasks(config["db"]).get_task(row["id"])
    goal = root["goalContract"]
    return (root["state"] in ("queued", "waiting") and goal["digest"] == plan
            and runner.gc.digest(goal["contract"]) == plan and goal["contract"]["expiresAt"] > time.time()
            and wake.authorization_digest(config["db"], root) == row["authorizationDigest"])


class Screen:
    def __init__(self, actions):
        if (not isinstance(actions, dict) or not 1 <= len(actions) <= 32
                or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", k)
                       or not isinstance(v, str) or not v.isprintable() or len(v.encode()) > 512
                       for k,v in actions.items())):
            raise ValueError("expected named single-line actions")
        self.actions = actions
        self.tail = b""
        self.count = 0
        self.token = secrets.token_hex(16)

    def append(self, data):
        self.tail = (self.tail + data)[-8192:]
        self.count += len(data)
        self.token = secrets.token_hex(16)

    def handle(self, command, master):
        if command == "terminal":
            text = self.tail.decode("utf-8", "replace")
            return dict(token=self.token, actions=list(self.actions), bytes=self.count,
                        truncated=self.count > len(self.tail),
                        text="".join(c for c in text if c.isprintable() or c in "\n\t"))
        verb, proof, key = command.split(" ")
        if verb != "terminal-send" or proof != self.token or key not in self.actions:
            raise ValueError("refresh terminal")
        data = self.actions[key].encode() + b"\n"
        self.token = secrets.token_hex(16)
        if os.write(master, data) != len(data):
            raise ValueError("partial input")
        return {"inputWritten": key}


def serve(path, goal_id, actions, argv, *, local=True):
    config = wake.read_config(path)
    row = next(r for r in config["goals"] if r["id"] == goal_id)
    plan = ChannelTasks(config["db"]).get_task(goal_id)["goalContract"]["digest"]
    screen = Screen(actions)
    address = endpoint(config, row["authorizationDigest"])
    with runner.mr.lock(address.with_suffix(".lock"), nonblocking=True), socket.socket(
            socket.AF_UNIX, socket.SOCK_SEQPACKET) as server:
        if not active(path, config, row, plan):
            raise ValueError("inactive enrollment")
        if address.is_socket():
            address.unlink()
        server.bind(str(address))
        server.listen(4)
        master, slave = pty.openpty()
        child = None
        try:
            child = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            os.close(slave)
            slave = None
            os.set_blocking(master, False)
            readers = [master, server] + ([sys.stdin] if local else [])
            check_at = 0
            while child.poll() is None:
                if time.monotonic() >= check_at:
                    if not active(path, config, row, plan):
                        break
                    check_at = time.monotonic() + 1
                ready, _, _ = select.select(readers, [], [], 0.25)
                if master in ready:
                    try:
                        part = os.read(master, 8192)
                    except OSError as exc:
                        if exc.errno == errno.EIO:
                            break
                        raise
                    if not part:
                        break
                    screen.append(part)
                    if local:
                        sys.stdout.buffer.write(part)
                        sys.stdout.buffer.flush()
                if sys.stdin in ready:
                    data = os.read(sys.stdin.fileno(), 1024)
                    if not data:
                        break
                    screen.token = secrets.token_hex(16)
                    if os.write(master, data) != len(data):
                        raise OSError("partial local input")
                if server in ready:
                    conn, _ = server.accept()
                    with conn:
                        conn.settimeout(0.5)
                        try:
                            raw = conn.recv(257)
                            if not active(path, config, row, plan):
                                break
                            try:
                                if len(raw) > 256:
                                    raise ValueError("oversized action")
                                if raw.startswith(b"terminal-send ") and select.select([master], [], [], 0)[0]:
                                    raise ValueError("unread output")
                                result = screen.handle(raw.decode(), master)
                            except (ValueError, BlockingIOError):
                                result = {"error": "refresh_terminal"}
                            conn.sendall(json.dumps(result).encode())
                        except (TimeoutError, ConnectionError):
                            pass
        finally:
            address.unlink(missing_ok=True)
            if slave is not None:
                os.close(slave)
            os.close(master)
            if child is not None and child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("goal")
    parser.add_argument("actions", type=Path)
    parser.add_argument("program", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.program:
        parser.error("host program required")
    serve(args.config, args.goal, json.loads(args.actions.read_text()), args.program)
