#!/usr/bin/env python3
"""Local owner only. This command creates no provider permissions or charges."""
import argparse
import json
import sqlite3
import sys

import model_resources  # Load the project's collector and selected pure Rust core.
import spend_account as account


def _unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("duplicate policy key")
    return dict(pairs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    read = sub.add_parser("status")
    read.add_argument("--pending", type=int, default=0)
    write = sub.add_parser("configure", help="read the complete policy from stdin")
    write.add_argument("--expected-revision", type=int, required=True)
    settle = sub.add_parser("settle", help="reconcile an independently verified invoice line")
    settle.add_argument("--invocation", required=True)
    settle.add_argument("--actual-micros", type=int, required=True)
    settle.add_argument("--evidence-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            result = account.status(args.data_dir, pending=args.pending)
        elif args.command == "configure":
            payload = sys.stdin.buffer.read(2**20 + 1)
            if len(payload) > 2**20:
                raise account.BudgetError("policy exceeds 1 MiB")
            policy = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique)
            result = account.configure(args.data_dir, policy, expected_revision=args.expected_revision)
        else:
            result = account.settle(args.data_dir, args.invocation, args.actual_micros, args.evidence_sha256)
    except account.BudgetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (ValueError, RecursionError, OSError, sqlite3.Error):
        print("budget unavailable, busy or input invalid", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
