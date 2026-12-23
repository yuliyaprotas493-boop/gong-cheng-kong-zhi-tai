"""CLI parser for the optional wakeup worker."""
import argparse


def parse(description):
    parser = argparse.ArgumentParser(description=description)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("cycle")
    c.add_argument("config")
    w = sub.add_parser("serve")
    w.add_argument("config")
    w.add_argument("--parent", type=int)
    e = sub.add_parser("activate")
    e.add_argument("config")
    e.add_argument("request_id")
    e.add_argument("--proposal-digest", required=True)
    e.add_argument("--auto-review", action="store_true")
    e.add_argument("--repair-limit", type=int, default=0)
    e.add_argument("--replan-limit", type=int, default=0)
    d = sub.add_parser("digest")
    d.add_argument("db")
    d.add_argument("goal_id")
    return parser.parse_args()
