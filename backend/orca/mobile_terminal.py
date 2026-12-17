"""Interactive client for a host-approved terminal menu over SSH."""
import argparse
import json
import re
import subprocess


def remote(profile, command):
    raw = subprocess.check_output(["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=10", profile, command], timeout=20)
    return json.loads(raw)


def interact(profile, call=remote, prompt=input):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", profile):
        raise ValueError("expected SSH alias")
    while True:
        view = call(profile, "terminal")
        if not re.fullmatch("[0-9a-f]{32}", view["token"]):
            raise ValueError("invalid terminal snapshot")
        options = view["actions"]
        if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) for key in options):
            raise ValueError("invalid action list")
        print("最近输出（已截断）" if view["truncated"] else "当前输出")
        print("".join(c for c in view["text"] if c.isprintable() or c in "\n\t"))
        for i, name in enumerate(options, 1):
            print(i, name)
        choice = prompt("输入序号操作，回车刷新，q 退出：").strip()
        if choice == "q":
            return
        if choice not in {str(i) for i in range(1, len(options)+1)}:
            continue
        key = options[int(choice)-1]
        try:
            reply = call(profile, "terminal-send " + view["token"] + " " + key)
            if reply.get("inputWritten") != key:
                raise ValueError
            print("已写入，请核对程序输出。")
        except (ValueError, subprocess.SubprocessError, OSError):
            print("未确认写入，正在重新读取。请核对后再决定是否操作。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile")
    args = parser.parse_args()
    interact(args.profile)
