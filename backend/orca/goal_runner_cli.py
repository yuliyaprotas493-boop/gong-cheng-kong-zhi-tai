"""Argument parser for the existing goal-runner CLI."""
import argparse
import json
import os

import elastic_schedule
import model_resources as mr


def parse(argv, description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--db", required=True)
    p.add_argument("--data-dir", default=os.environ.get("CONSOLE_DATA_DIR", str(mr.ROOT / "data")))
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("create")
    c.add_argument("--channel", required=True)
    c.add_argument("--input", required=True)
    for name in ("status", "tick", "watch", "accept"):
        a = sub.add_parser(name)
        a.add_argument("goal_id")
        if name in ("tick", "watch"):
            a.add_argument("--limit", type=int, default=4)
            a.add_argument("--parallelism", type=int, default=1, help="explicit construction lanes (1–4)")
            a.add_argument("--elastic", type=lambda v: elastic_schedule.validate(json.loads(v)), help="JSON object with perSeat, reserveMiB, workerMiB and optional maxWorkers")
            a.add_argument("--auto-review", action="store_true", help="explicitly authorize independent text review within the goal funding policy")
            a.add_argument("--repair-limit", type=int, default=0, help="explicit automatic repairs per step (0–3)")
            a.add_argument("--manual-repair-dispatch", action="store_true", help="explicitly dispatch owner-requested repairs in this sweep")
        if name == "watch":
            a.add_argument("--interval", type=int, default=30)
        if name == "accept":
            a.add_argument("--expected-revision", type=int, required=True)
            a.add_argument("--user-evidence", required=True)
    return p.parse_args(argv)
