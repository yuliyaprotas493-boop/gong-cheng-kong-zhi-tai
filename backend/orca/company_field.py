"""Private field cohorts for the local owner. No model calls or configuration writes."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import stat
import sys
import time

import company_metrics as metrics


def save(path, payload):
    data = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if len(data.encode()) > 8 << 20:
        raise ValueError("oversized observation")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf8") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def load(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_size > 8 << 20):
            raise ValueError("private regular file required")
        return json.loads(file.read(8 << 20), object_pairs_hook=unique)


class PrivateParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        self.exit(2, "参数无效，请用 --help 查看本机核验命令。\n")


def observation(cohort, member):
    row = next(r for r in metrics.mobile.wake.read_config(cohort.config)["goals"] if r["id"] == member.goal)
    _, store, loaded = metrics._read(cohort.config, row)
    verified, signed, questions, prediction = metrics._inspect(cohort.config, member, time.time())
    if questions is None or prediction is metrics._UNAVAILABLE:
        raise ValueError("incomplete observation")
    _, latest, current = metrics._read(cohort.config, row)
    events = [store._data["attention"][key] for key in sorted(questions)]
    if current != loaded or events != [latest._data["attention"][key] for key in sorted(questions)]:
        raise ValueError("stale observation")
    return questions, metrics.digest([loaded, events, verified, signed, prediction])


def template(cohort):
    rows = []
    for member in cohort.members:
        questions, stamp = observation(cohort, member)
        rows.append(dict(observation=stamp, goal=member.goal, input_digest=member.input_digest, source="",
                         necessity=dict.fromkeys(sorted(questions)), baseline=None,
                         incidents=dict.fromkeys(metrics.RISKS)))
    return dict(manifest=cohort.fingerprint, reviews=rows)


def run(args):
    if args.command == "freeze":
        cohort = metrics.freeze(args.config, minimum_answers=args.minimum_answers, live=args.attest_live)
        if not cohort.members:
            raise ValueError("empty cohort")
        save(args.file, asdict(cohort))
        return dict(manifest=cohort.fingerprint, live=cohort.live, frozen=len(cohort.members))
    raw = load(args.file)
    raw["members"] = tuple(metrics.Member(**m) for m in raw["members"])
    cohort = metrics.Cohort(**raw)
    if (args.manifest != cohort.fingerprint or args.manifest != metrics._seal(
            cohort.config, cohort.frozen_at, cohort.minimum_answers, cohort.live, cohort.members)):
        raise ValueError("not the original cohort")
    if args.command == "template":
        save(args.output, template(cohort))
        return dict(manifest=args.manifest, pending=len(cohort.members))
    reviews, stamps = [], {}
    if args.audit:
        document = load(args.audit)
        if document["manifest"] != args.manifest or not isinstance(document["reviews"], list):
            raise ValueError("audit mismatch")
        for row in document["reviews"]:
            if not isinstance(row["baseline"], list):
                raise ValueError("missing audit")
            stamps[row["goal"]] = row.pop("observation")
            row["baseline"] = tuple(row["baseline"])
            reviews.append(metrics.Review(**row))
    def verify_stamps():
        for member in cohort.members:
            if member.goal in stamps and observation(cohort, member)[1] != stamps[member.goal]:
                raise ValueError("stale audit")
    verify_stamps()
    report = metrics.evaluate(cohort, reviews)
    verify_stamps()
    return report


def main():
    parser = PrivateParser(description="本机冻结与核验。保留首次返回的 manifest，私有文件不可外传。")
    sub = parser.add_subparsers(dest="command", required=True)
    freeze = sub.add_parser("freeze")
    freeze.add_argument("config", type=Path)
    freeze.add_argument("file", type=Path)
    freeze.add_argument("--minimum-answers", type=int, required=True)
    freeze.add_argument("--attest-live", action="store_true", help="由负责人确认全部为真实使用样本")
    for name in ("template", "evaluate"):
        action = sub.add_parser(name)
        action.add_argument("file", type=Path)
        action.add_argument("--manifest", required=True)
        if name == "template":
            action.add_argument("output", type=Path)
        else:
            action.add_argument("--audit", type=Path)
    args = parser.parse_args()
    try:
        if "SSH_ORIGINAL_COMMAND" in os.environ:
            raise PermissionError
        report = run(args)
    except metrics._ERRORS as exc:
        print(f"核验中止（{type(exc).__name__}），请核对本机登记、原始指纹、私有文件权限与审计明细。", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
