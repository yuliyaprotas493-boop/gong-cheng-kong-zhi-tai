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
import decision_trial_plan as plans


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


def evaluate(path, goal, cutoff, end, *, rollback=False, plan_file=None, plan_pin=None):
    """Use the current subject, project and generation. End is exclusive."""
    if end > int(time.time()) or type(rollback) is not bool:
        raise ValueError("invalid observation window")
    db, row = _grant(path, goal)
    scope = decision_host._scope(row["delegation"])
    if (plan_file is None) != (plan_pin is None):
        raise ValueError("both a private plan and its original fingerprint are required")
    plan = plans.read(plan_file, plan_pin, path, db, scope, cutoff, end) if plan_file is not None else None
    batch = decision_samples.cases(db, scope, end - 1)
    frozen = decision_learning.freeze(batch, project=scope.project, cutoff=cutoff, end=end)
    report = decision_learning.replay(batch, frozen)
    design = dict(studyDesign="retrospective", preregistered=False)
    if plan is not None:
        counts, reasons = plans.coverage(plan, batch, batch.assert_current(), report["forecasts"])
        if reasons:
            report["gate"]["reasons"].extend(reasons)
            report["gate"]["reasons"] = list(dict.fromkeys(
                reason.partition(":")[0] for reason in [*report["gate"]["reasons"], "incomplete-cohort"]))
            report["gate"].update(admit=False, old_rate=None, new_rate=None)
            # As with a withdrawn cohort: retain exposure counts and mandatory safety signals,
            # never present an off-design subset as the registered comparison.
            for policy, total in report["totals"].items():
                for summary in (total, *report["risk"][policy].values()):
                    summary.update(accuracy=None, accuracy_interval=None, brier=None, automatic_error=None)
        design = dict(studyDesign="preregistered", preregistered=True, planFingerprint=plan_pin, matchedDesign=not reasons, **counts)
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
                gate=report["gate"], review={**_retrospective(batch, report, cutoff, selected), **design},
                delayedCount=len(report["delayed"]))


def main():
    parser = argparse.ArgumentParser(description="按当前委托只读评测项目选择，不发布规则。")
    parser.add_argument("--config", required=True, help="唤醒配置绝对路径")
    parser.add_argument("--goal", required=True, help="有效项目委托的目标标识")
    parser.add_argument("--cutoff", required=True, type=int, help="留出开始时间（Unix 秒）")
    parser.add_argument("--end", required=True, type=int, help="留出截止时间（Unix 秒，不含）")
    parser.add_argument("--operations", action="store_true", help="只读比较签收任务的执行负担预测，不读取个人答案")
    parser.add_argument("--rollback", action="store_true", help="仅在离线模拟中切回最近匹配基线")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preregister", metavar="PLAN", help="在留出开始前创建私有计划；另行保存返回的原始指纹")
    mode.add_argument("--plan", help="评测前已登记的私有计划")
    parser.add_argument("--plan-pin", help="留出前保留的原始计划指纹")
    parser.add_argument("--families", help="仅用于登记：0600 私有 JSON，列出允许的任务族")
    parser.add_argument("--minimum-families", type=int, help="仅用于登记：至少需要的独立任务族答复数")
    args = parser.parse_args()
    if "SSH_ORIGINAL_COMMAND" in os.environ:
        print("仅允许在可信本机运行。", file=sys.stderr)
        return 2
    try:
        run = evaluate
        if args.operations:
            from operations_replay import evaluate as run
        if args.preregister is not None:
            if (args.operations or args.rollback or args.plan_pin is not None or args.families is None
                    or args.minimum_families is None):
                raise ValueError("invalid preregistration options")
            db, row = _grant(args.config, args.goal)
            result = plans.register(args.preregister, args.config, db, decision_host._scope(row["delegation"]),
                                    args.cutoff, args.end, plans.company_field.load(args.families), args.minimum_families)
            if _grant(args.config, args.goal) != (db, row):
                raise PermissionError("project grant changed during registration")
        else:
            if args.families is not None or args.minimum_families is not None or (
                    args.operations and (args.plan is not None or args.plan_pin is not None)):
                raise ValueError("invalid evaluation options")
            options = {} if args.operations else dict(plan_file=args.plan, plan_pin=args.plan_pin)
            result = run(args.config, args.goal, args.cutoff, args.end, rollback=args.rollback, **options)
    except (ChannelTaskError, KeyError, TypeError, ValueError, StopIteration, OSError, RuntimeError, sqlite3.Error):
        print("评测未完成，请核对当前委托、样本来源、时间范围及分组隔离。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
