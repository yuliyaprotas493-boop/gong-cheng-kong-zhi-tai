"""Trusted local, read-only replay. Never accept caller-provided cases or identity."""
import argparse
import json
import os
import sqlite3
import sys
import time

import mobile_goal
from channel_tasks import ChannelTaskError
import decision_host
import decision_samples
import decision_learning


def _grant(path, goal):
    wake = mobile_goal.wake
    row = next(r for r in wake.read_config(path)["goals"] if r["id"] == goal)
    config, enrolled, _, _ = mobile_goal._access(path, goal, row["authorizationDigest"], readonly=True, observe_only=True)
    if row != enrolled or "delegation" not in row or not decision_host._binding(config["db"], row):
        raise PermissionError("active project decision enrollment required")
    return config["db"], row


def evaluate(path, goal, cutoff, end, *, rollback=False):
    """Use the current subject, project and generation. End is exclusive."""
    if end > int(time.time()) or type(rollback) is not bool:
        raise ValueError("invalid observation window")
    db, row = _grant(path, goal)
    scope = decision_host._scope(row["delegation"])
    batch = decision_samples.cases(db, scope, end - 1)
    frozen = decision_learning.freeze(batch, project=scope.project, cutoff=cutoff, end=end)
    report = decision_learning.replay(batch, frozen)
    selected = None
    if rollback or report["gate"]["admit"]:
        predictions = decision_learning.simulate(batch, frozen, authorized=True, rollback=rollback)
        selected = "recent" if rollback else "candidate"
        if predictions != report["forecasts"][selected]:
            raise ValueError("offline selection changed")
    if _grant(path, goal) != (db, row):
        raise PermissionError("project grant changed")
    batch.assert_current()
    # Omit answers, domains, source references, event IDs and individual predictions.
    return dict(status=report["status"], selected=selected, manifest=frozen.fingerprint,
                trial=report["trial"], metrics=report["totals"], risk=report["risk"],
                gate=report["gate"], delayedCount=len(report["delayed"]))


def main():
    parser = argparse.ArgumentParser(description="按当前委托只读评测项目选择，不发布规则。")
    parser.add_argument("--config", required=True, help="唤醒配置绝对路径")
    parser.add_argument("--goal", required=True, help="有效项目委托的目标标识")
    parser.add_argument("--cutoff", required=True, type=int, help="留出开始时间（Unix 秒）")
    parser.add_argument("--end", required=True, type=int, help="留出截止时间（Unix 秒，不含）")
    parser.add_argument("--rollback", action="store_true", help="仅在离线模拟中切回最近匹配基线")
    args = parser.parse_args()
    if "SSH_ORIGINAL_COMMAND" in os.environ:
        print("仅允许在可信本机运行。", file=sys.stderr)
        return 2
    try:
        result = evaluate(args.config, args.goal, args.cutoff, args.end, rollback=args.rollback)
    except (ChannelTaskError, KeyError, TypeError, ValueError, StopIteration, OSError, RuntimeError, sqlite3.Error):
        print("评测未完成，请核对当前委托、样本来源、时间范围及分组隔离。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
