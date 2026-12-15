#!/usr/bin/env python3
"""Feishu one-way notify entry (console/backend shared).
Credentials only from env (secure-storage injected):
FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_CHAT_ID.
Unbound: check says bound=false; send fails exit 2, never fakes a send.
Usage: feishu_notify.py check | send "text" | notify-approval "summary"
notify-approval: fixed one-way approval reminder (send only)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feishu_bot  # noqa: E402


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    cfg = feishu_bot.config()
    bound = cfg["FEISHU_APP_ID"] and cfg["FEISHU_APP_SECRET"] and cfg["FEISHU_CHAT_ID"]
    if cmd == "check":
        print(json.dumps({"bound": bound, "configPresent": cfg}, ensure_ascii=False))
        return 0
    if cmd in ("send", "notify-approval"):
        text = sys.argv[2] if len(sys.argv) > 2 else ""
        if cmd == "notify-approval":
            text = "[工程控制台·待我定] " + text + "\n去控制台「待我定」批, 飞书里回不算数。"
        if not bound:
            print(json.dumps({"ok": False, "bound": False,
                              "message": "飞书未绑定, 没发。凭据存安全保管注入后再发。"},
                             ensure_ascii=False))
            return 2
        print(json.dumps({"ok": True, **feishu_bot.send_text(text)}, ensure_ascii=False))
        return 0
    print("usage: feishu_notify.py check|send <text>|notify-approval <summary>",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
