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


def _retrospective(batch, report, cutoff, selected):
    """Only paired, independently attributable outcomes can establish a gain."""
    gate = report["gate"]
    paired = dict(gains=0, regressions=0, unchanged=0)
    abstentions = dict(baselineOnly=0, candidateOnly=0, both=0)
    if "incomplete-cohort" in gate["reasons"]:
        paired = abstentions = None
    else:
        forecasts = report["forecasts"]
        for case in batch:
            if case.at < cutoff or not case.attributed:
                continue
            old, new = (forecasts[key][case.event][0] for key in ("recent", "candidate"))
            if old is None or new is None:
                abstentions["both" if old is new else "baselineOnly" if old is None else "candidateOnly"] += 1
                continue
            baseline, candidate = old == case.choice, new == case.choice
            paired["unchanged" if baseline == candidate else "gains" if candidate else "regressions"] += 1
    return dict(scope="personal", active=False, paired=paired, abstentions=abstentions,
                decision={"recent": "rolled_back", "candidate": "admitted_offline", None: "rejected"}[selected],
                baseline="最近一次同类选择", candidate="按情境与时间加权，证据不足时不预测",
                baselineVersion=report["versions"]["recent"], candidateVersion=report["versions"]["context"],
                guard="只读回放，不改变项目授权、正式规则或执行策略。")


def evaluate(path, goal, cutoff, end, *, rollback=False):
    """Use the current subject, project and generation. End is exclusive."""
    if end > int(time.time()) or type(rollback) is not bool:
        raise ValueError("invalid observation window")
    db, row = _grant(path, goal)
    scope = decision_host._scope(row["delegation"])
    batch = decision_samples.cases(db, scope, end - 1)
    frozen = decision_learning.freeze(batch, project=scope.project, cutoff=cutoff, end=end)
    report = decision_learning.replay(batch, frozen)
    review = _retrospective(batch, report, cutoff, None)
    abstentions = review["abstentions"]
    if abstentions and (abstentions["baselineOnly"] or abstentions["candidateOnly"]):
        report["gate"]["admit"] = False
        if "coverage-mismatch" not in report["gate"]["reasons"]:
            report["gate"]["reasons"].append("coverage-mismatch")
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
                gate=report["gate"], review=_retrospective(batch, report, cutoff, selected),
                delayedCount=len(report["delayed"]))


def main():
    parser = argparse.ArgumentParser(description="按当前委托只读评测项目选择，不发布规则。")
    parser.add_argument("--config", required=True, help="唤醒配置绝对路径")
    parser.add_argument("--goal", required=True, help="有效项目委托的目标标识")
    parser.add_argument("--cutoff", required=True, type=int, help="留出开始时间（Unix 秒）")
    parser.add_argument("--end", required=True, type=int, help="留出截止时间（Unix 秒，不含）")
    parser.add_argument("--operations", action="store_true", help="只读比较签收任务的执行负担预测，不读取个人答案")
    parser.add_argument("--rollback", action="store_true", help="仅在离线模拟中切回最近匹配基线")
    args = parser.parse_args()
    if "SSH_ORIGINAL_COMMAND" in os.environ:
        print("仅允许在可信本机运行。", file=sys.stderr)
        return 2
    try:
        run = evaluate
        if args.operations:
            from operations_replay import evaluate as run
        result = run(args.config, args.goal, args.cutoff, args.end, rollback=args.rollback)
    except (ChannelTaskError, KeyError, TypeError, ValueError, StopIteration, OSError, RuntimeError, sqlite3.Error):
        print("评测未完成，请核对当前委托、样本来源、时间范围及分组隔离。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
