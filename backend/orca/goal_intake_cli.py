"""Bounded stdin for the existing forced command and explicit local commissioning."""
import json
import os
from pathlib import Path
import sys


def main(process):
    try:
        args = sys.argv[1:]
        remote = "SSH_ORIGINAL_COMMAND" in os.environ
        commission = not remote and args[:1] == ["--commission"]
        path, = args[1:] if commission else args
        policy = json.loads(Path(path).read_text())
        source = policy["source"]
        if remote and source != "mobile":
            raise ValueError
        command = os.environ.get("SSH_ORIGINAL_COMMAND", "commission" if commission else "plan")
        if command == "commission" and (remote or source not in ("mobile", "local") or "decision" not in policy):
            raise ValueError
        text = "" if source == "schedule" else sys.stdin.buffer.read(262145 if source == "mobile" else 65537).decode()
        if len(text.encode()) > 262144:
            raise ValueError("packet too large")
        result = process(path, command, text)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception:
        print('{"error":"intake_unconfirmed"}')
        return 1
