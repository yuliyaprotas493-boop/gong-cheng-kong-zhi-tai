"""channel_tasks 拆分：CLI（原样切片），入口仍经 channel_tasks shim。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import argparse
import json
import os
import sys

from channel_tasks_base import ATTENTION_TYPES, ChannelTaskError
from channel_tasks_store import ChannelTasks


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="channel_tasks",
        description="Channel lead/@ routing, task tree, needs-me queue.")
    parser.add_argument("--db",
                        default=os.environ.get("CHANNEL_TASKS_DB", "channel-tasks.json"),
                        help="JSON store path (env CHANNEL_TASKS_DB, default channel-tasks.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add-channel")
    p.add_argument("--id", dest="channel_id")
    p.add_argument("--name", required=True)
    p.add_argument("--lead", required=True)
    p.add_argument("--instructions", default="")
    p.add_argument("--member", action="append", default=[])

    sub.add_parser("list-channels")

    p = sub.add_parser("update-channel")
    p.add_argument("channel_id")
    p.add_argument("--lead")
    p.add_argument("--instructions")
    p.add_argument("--member", action="append", default=[])

    p = sub.add_parser("post", help="post a message; leading @ routes")
    p.add_argument("channel_id")
    p.add_argument("text")

    p = sub.add_parser("delegate")
    p.add_argument("task_id")
    p.add_argument("--owner", required=True)
    p.add_argument("instruction")

    for name in ("start", "pause", "wait", "resume", "cancel", "show"):
        p = sub.add_parser(name)
        p.add_argument("task_id")

    p = sub.add_parser("complete")
    p.add_argument("task_id")
    p.add_argument("--result")

    p = sub.add_parser("fail")
    p.add_argument("task_id")
    p.add_argument("error")

    p = sub.add_parser("reassign", help="hand the whole branch over")
    p.add_argument("task_id")
    p.add_argument("new_owner")

    sub.add_parser("list-tasks")

    p = sub.add_parser("attention-add")
    p.add_argument("type", choices=[t for t in ATTENTION_TYPES
                                    if t != "failed"])
    p.add_argument("--task")
    p.add_argument("--title", required=True)
    p.add_argument("--body", default="")
    p.add_argument("--item", action="append", default=[],
                   help="approval part (repeatable)")

    sub.add_parser("attention-list")

    p = sub.add_parser("attention-dismiss")
    p.add_argument("attention_id")

    p = sub.add_parser("attention-answer")
    p.add_argument("attention_id")
    p.add_argument("answer")

    p = sub.add_parser("attention-approve")
    p.add_argument("attention_id")
    p.add_argument("--item", action="append", default=None,
                   help="named part; must be all parts or omitted")

    p = sub.add_parser("attention-reject")
    p.add_argument("attention_id")

    p = sub.add_parser("attention-takeover")
    p.add_argument("attention_id")
    p.add_argument("new_owner")

    p = sub.add_parser("export", help="write console-attention.json")
    p.add_argument("--out", default=os.environ.get("CONSOLE_ATTENTION_OUT", "console-attention.json"))
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        store = ChannelTasks(args.db)
        cmd = args.command
        if cmd == "add-channel":
            _print(store.create_channel(
                args.name, args.lead, args.instructions,
                members=args.member, channel_id=args.channel_id))
        elif cmd == "list-channels":
            _print(store.list_channels())
        elif cmd == "update-channel":
            _print(store.update_channel(
                args.channel_id, lead=args.lead,
                instructions=args.instructions,
                add_members=args.member or None))
        elif cmd == "post":
            _print(store.post_message(args.channel_id, args.text))
        elif cmd == "delegate":
            _print(store.delegate(args.task_id, args.owner,
                                  args.instruction))
        elif cmd == "start":
            _print(store.start(args.task_id))
        elif cmd == "pause":
            _print(store.pause(args.task_id))
        elif cmd == "wait":
            _print(store.wait(args.task_id))
        elif cmd == "complete":
            _print(store.complete(args.task_id, result=args.result))
        elif cmd == "fail":
            _print(store.fail(args.task_id, args.error))
        elif cmd == "resume":
            _print(store.resume(args.task_id))
        elif cmd == "cancel":
            _print(store.cancel(args.task_id))
        elif cmd == "reassign":
            _print(store.reassign(args.task_id, args.new_owner))
        elif cmd == "show":
            task = store.get_task(args.task_id)
            task["children"] = [c["id"]
                                for c in store.children_of(args.task_id)]
            _print(task)
        elif cmd == "list-tasks":
            _print(store.list_tasks())
        elif cmd == "attention-add":
            _print(store.add_attention(
                args.type, args.title, task_id=args.task,
                body=args.body, items=args.item or None))
        elif cmd == "attention-list":
            counts, queue = store.attention_counts_and_queue()
            _print({"counts": counts, "queue": queue})
        elif cmd == "attention-dismiss":
            _print(store.dismiss_attention(args.attention_id))
        elif cmd == "attention-answer":
            _print(store.answer_question(args.attention_id, args.answer))
        elif cmd == "attention-approve":
            _print(store.decide_approval(args.attention_id, True,
                                         item_ids=args.item))
        elif cmd == "attention-reject":
            _print(store.decide_approval(args.attention_id, False))
        elif cmd == "attention-takeover":
            _print(store.resolve_takeover(args.attention_id,
                                          args.new_owner))
        elif cmd == "export":
            payload = store.write_console_export(args.out)
            _print({"written": args.out,
                    "needs_count": payload["needs_count"],
                    "reply_count": payload["reply_count"],
                    "total_open": payload["total_open"]})
        else:  # pragma: no cover - argparse enforces the set
            raise AssertionError(cmd)
    except ChannelTaskError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
