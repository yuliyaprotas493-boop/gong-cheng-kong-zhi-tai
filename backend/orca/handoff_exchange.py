#!/usr/bin/env python3
"""可信本机的两个独立组织只读协作，双方分别核对工作范围和建议。

先用 scope 配置目标端单次请求限额。在各自 0700 数据根内独立登记 0600
handoff-identity.json，含 version=1、owner、project、ledger 和正整数 epoch。
offer、permit、target-review、source-review 仅提供待核对模板。由对应所有者
明确同意后另行把 approval 对象保存为 file 指定的 0600 原件，依次归源端、
目标端、目标端、源端。request 是唯一可调用本地模型的命令。release 只发布
当前建议，accept 只记录源端采纳。均不写入任务，不等同于用户验收。
"""
import argparse
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import handoff_session as session


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scope", "offer", "permit", "request", "status",
                                           "target-review", "release", "source-review", "accept"))
    parser.add_argument("control", type=Path)
    parser.add_argument("--channel")
    parser.add_argument("--seat")
    args = parser.parse_args(argv)
    if os.environ.get("SSH_ORIGINAL_COMMAND") is not None:
        raise PermissionError("local host only")
    if args.action == "scope":
        return {"scope": session.target.scope(session.read_grant(args.control))[1]}
    if not args.channel or not args.seat:
        parser.error("--channel and --seat required")
    return session.run(args.control, args.channel, args.seat, exchange_action=args.action)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except Exception:
        print('{"error":"handoff_not_confirmed"}', file=sys.stderr)
        sys.exit(1)
