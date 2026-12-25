"""Durable crash-safe budget ledger (SQLite WAL) for the mini-swe budget proxy.

Before any upstream request is forwarded, the proxy commits a lease (pre-call reservation) here.
When the response settles, actual usage is added to cumulative spent tokens and the lease is cleared,
in one transaction. After SIGKILL/interrupt + restart, spent tokens are reloaded and every lease still
marked active is charged fail-closed at its reserved amount (the crashed call may have been billed),
so restarting never resets or leaks budget. Settling is idempotent per lease, so completed calls are
never double-counted.
"""
from __future__ import annotations

import os
import sqlite3
import time
import uuid
from pathlib import Path

DB_NAME = "budget-ledger.sqlite3"


class BudgetLedger:
    def __init__(self, run_dir: str | Path, seed_spent: int = 0):
        self.path = Path(run_dir) / DB_NAME
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not self.path.exists()
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE IF NOT EXISTS totals (id INTEGER PRIMARY KEY CHECK (id=1), spent INTEGER NOT NULL,"
                      " prompt INTEGER NOT NULL, completion INTEGER NOT NULL, unknown_usage INTEGER NOT NULL,"
                      " settled INTEGER NOT NULL, charged_leases INTEGER NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS leases (lease_id TEXT PRIMARY KEY, reserved INTEGER NOT NULL,"
                      " status TEXT NOT NULL, charged INTEGER, pid INTEGER, created REAL)")
            if c.execute("SELECT COUNT(*) FROM totals").fetchone()[0] == 0:
                c.execute("INSERT INTO totals VALUES (1, ?, 0, 0, 0, 0, 0)", (int(seed_spent or 0) if fresh else 0,))

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        c.execute("PRAGMA synchronous=FULL")
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def recover(self) -> dict:
        """Charge leases left active by a crashed process at their reserved amount (fail closed)."""
        c = self._conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute("SELECT lease_id, reserved FROM leases WHERE status='active'").fetchall()
            for lid, reserved in rows:
                c.execute("UPDATE totals SET spent=spent+?, charged_leases=charged_leases+1 WHERE id=1", (reserved,))
                c.execute("UPDATE leases SET status='charged_after_crash', charged=? WHERE lease_id=?", (reserved, lid))
            c.execute("COMMIT")
        finally:
            c.close()
        return {"chargedLeases": len(rows), "chargedTokens": sum(r[1] for r in rows)}

    def snapshot(self) -> dict:
        c = self._conn()
        try:
            spent, prompt, completion, unknown, settled, charged = c.execute(
                "SELECT spent, prompt, completion, unknown_usage, settled, charged_leases FROM totals WHERE id=1").fetchone()
            active = c.execute("SELECT COALESCE(SUM(reserved),0), COUNT(*) FROM leases WHERE status='active'").fetchone()
        finally:
            c.close()
        return {"spent": spent, "prompt": prompt, "completion": completion, "unknownUsage": unknown,
                "settled": settled, "chargedLeases": charged, "activeReserved": active[0], "activeLeases": active[1]}

    def reserve(self, need: int, cap: int) -> tuple[bool, dict]:
        c = self._conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            spent = c.execute("SELECT spent FROM totals WHERE id=1").fetchone()[0]
            active = c.execute("SELECT COALESCE(SUM(reserved),0) FROM leases WHERE status='active'").fetchone()[0]
            if spent + active + need > cap:
                c.execute("ROLLBACK")
                return False, {"reason": "pre_call_token_reservation_exceeds_budget", "usedTokens": spent,
                               "alreadyReserved": active, "reservedTokens": need, "maxTotalTokens": cap}
            lid = uuid.uuid4().hex
            c.execute("INSERT INTO leases VALUES (?, ?, 'active', NULL, ?, ?)", (lid, int(need), os.getpid(), time.time()))
            c.execute("COMMIT")  # durable before the caller forwards upstream
            return True, {"leaseId": lid, "reservedTokens": int(need)}
        finally:
            c.close()

    def settle(self, lease_id: str, usage: dict | None, forwarded_ok: bool) -> dict:
        """Settle once. Known usage is added; unknown usage after a forwarded call charges the reservation."""
        c = self._conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT reserved, status FROM leases WHERE lease_id=?", (lease_id,)).fetchone()
            if row is None or row[1] != "active":
                c.execute("ROLLBACK")
                return {"settled": False, "reason": "lease_not_active"}
            reserved = row[0]
            total = (usage or {}).get("total_tokens")
            if isinstance(total, int) and not isinstance(total, bool):
                c.execute("UPDATE totals SET spent=spent+?, prompt=prompt+?, completion=completion+?, settled=settled+1"
                          " WHERE id=1", (total, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)))
                charged = total
            elif forwarded_ok:
                c.execute("UPDATE totals SET spent=spent+?, unknown_usage=unknown_usage+1, settled=settled+1 WHERE id=1",
                          (reserved,))
                charged = reserved
            else:
                # upstream rejected/errored without usage: nothing generated, release the lease
                c.execute("UPDATE totals SET settled=settled+1 WHERE id=1")
                charged = 0
            c.execute("UPDATE leases SET status='settled', charged=? WHERE lease_id=?", (charged, lease_id))
            c.execute("COMMIT")
            return {"settled": True, "charged": charged}
        finally:
            c.close()
