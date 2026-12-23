"""Argument parsing for the trusted local planner."""
import argparse
import os

import model_resources as mr


def parse(argv, description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--db", required=True)
    p.add_argument("--data-dir", default=os.environ.get("CONSOLE_DATA_DIR", str(mr.ROOT / "data")))
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--channel", required=True)
    a.add_argument("--input", required=True)
    a = sub.add_parser("apply")
    a.add_argument("request_id")
    a.add_argument("--proposal-digest", required=True)
    a = sub.add_parser("replan")
    a.add_argument("goal_id")
    a.add_argument("--reason", required=True)
    a = sub.add_parser("replan-status")
    a.add_argument("goal_id")
    a = sub.add_parser("apply-replan")
    a.add_argument("goal_id")
    a.add_argument("--plan-revision", required=True, type=int)
    a.add_argument("--proposal-digest", required=True)
    return p.parse_args(argv)
