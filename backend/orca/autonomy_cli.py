"""Offline demonstration by default. 'run' uses actual authorized providers."""
import argparse
import json
import signal
from threading import Event

from autonomy import run
import goal_wakeup as wake
from autonomy_view import project


def demo():
    from unittest.mock import patch
    import goal_runner
    from test_goal_review import GoalReviewTests
    host = GoalReviewTests()
    try:
        host.setUp()
        store = goal_runner.ChannelTasks(host.db)
        roots = [store.get_task(host.id), store.create_goal("work", dict(host.contract, requestId="second"))]
        rows = [dict(id=t["id"], authorizationDigest=wake.authorization_digest(host.db, t),
                     autoReview=True, repairLimit=0, projectId="offline") for t in roots]
        rows[1]["afterGoal"] = rows[0]["id"]
        config = dict(version=1, db=str(host.db), dataDir=str(host.root), goals=rows)
        path = host.root / "offline.json"
        path.write_text(json.dumps(config))
        tick = goal_runner.tick
        with patch.object(goal_runner, "tick", lambda *a, **kw: tick(*a, factory=host.factory, **kw)):
            first = run(path, limit=2)
            second = run(path)
            replay = run(path)
        return dict(offline=True, first=first, resumed=second, replay=replay,
                    simulatedPrompts=len(host.prompts()), goals=[project(config, row) for row in rows])
    finally:
        host.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("demo")
    sub.add_parser("status").add_argument("config")
    live = sub.add_parser("run", help="advance enrolled goals using configured providers")
    live.add_argument("config")
    live.add_argument("--limit", type=int, default=128)
    live.add_argument("--seconds", type=int, default=3600,
                      help="stop scheduling new cycles after this many seconds, drain active work")
    args = parser.parse_args()
    if args.action == "demo":
        report = demo()
    elif args.action == "status":
        config = wake.read_config(args.config)
        report = {row["id"]: project(config, row) for row in config["goals"]}
    else:
        stop = Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        report = run(args.config, limit=args.limit, stop=stop, seconds=args.seconds)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
