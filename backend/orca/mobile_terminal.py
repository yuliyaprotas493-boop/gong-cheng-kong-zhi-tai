"""Interactive client for a host-approved terminal menu over SSH."""
import argparse
import json
import re
import subprocess

import terminal_context


def remote(profile, command):
    raw = subprocess.check_output(["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=10", profile, command], timeout=20)
    return json.loads(raw)


def _safe_text(value):
    return "".join(c for c in value if c.isprintable() or c in "\n\t")


def _read_context(prompt):
    print("输入要交给宿主菜单程序的上下文；单独输入 . 结束，\\. 表示字面量 .。")
    lines = []
    size = 0
    while True:
        try:
            line = prompt("上下文> ")
        except EOFError:
            return None
        if line == ".":
            break
        if line == "\\.":
            line = "."
        try:
            size += len((line + "\n").encode("utf-8", "strict"))
        except UnicodeError:
            print("内容不是有效 UTF-8，已取消。")
            return None
        if size > terminal_context.MAX_TEXT_BYTES:
            print("上下文超过 16 KiB，已取消。")
            return None
        lines.append(line)
    text = "\n".join(lines)
    try:
        terminal_context.validate_text(text)
    except ValueError:
        print("上下文为空或包含不允许的控制字符，已取消。")
        return None
    return text


def interact(profile, call=remote, prompt=input):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", profile):
        raise ValueError("expected SSH alias")
    seen_reply = None
    while True:
        view = call(profile, "terminal")
        if not re.fullmatch("[0-9a-f]{32}", view["token"]):
            raise ValueError("invalid terminal snapshot")
        options = view["actions"]
        if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) for key in options):
            raise ValueError("invalid action list")
        print("最近输出（已截断）" if view["truncated"] else "当前输出")
        print(_safe_text(view["text"]))
        reply = view.get("contextReply")
        if isinstance(reply, dict):
            try:
                sequence = reply["sequence"]
                text = reply["text"]
                if type(sequence) is not int or sequence < 1:
                    raise ValueError
                terminal_context.validate_text(text)
            except (KeyError, ValueError, TypeError):
                print("收到格式无效的上下文回复，未显示。")
            else:
                if sequence != seen_reply:
                    print("宿主程序上下文回复：")
                    print(_safe_text(text))
                    seen_reply = sequence
        for i, name in enumerate(options, 1):
            print(i, name)
        choice = prompt("输入序号操作，c 发送上下文，回车刷新，q 退出：").strip()
        if choice == "q":
            return
        if choice == "c":
            text = _read_context(prompt)
            if text is None:
                continue
            try:
                result = call(profile, "terminal-context " + view["token"] + " " + text)
                if (result.get("contextSent") is not True
                        or type(result.get("sequence")) is not int
                        or result.get("bytes") != len(text.encode("utf-8"))):
                    raise ValueError
                print("上下文已送入本机私有收件文件；是否处理由宿主程序自行决定。")
            except (ValueError, subprocess.SubprocessError, OSError):
                print("未确认是否写入；已刷新状态，不会自动重发。")
            continue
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
