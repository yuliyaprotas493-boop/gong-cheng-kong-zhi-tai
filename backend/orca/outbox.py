#!/usr/bin/env python3
"""outbox.py — 五态发件箱（纯标准库 sqlite3）。

机制借鉴（只借机制、不引依赖）：
  - pg-boss (MIT)：job 状态机 + retry/backoff + dead-letter 概念。
  - NATS JetStream (Apache-2.0)：ack-wait 租约、超时未 ack 自动重投、
    max-deliver 后进死信。
不引 Redis/Kafka/Postgres；单机控制台用 sqlite3 足够，且 claim 是原子 UPDATE。

五态流转（唯一合法路径）：
    queued  --claim-->            sending
    failed  --claim(退避到期)-->  sending
    sending --ack-->              delivered   （终态）
    sending --nack(未达上限)-->   failed      （next_attempt_at = now + 退避）
    sending --nack(达上限)-->     dead
    sending --租约过期回收-->     failed（未达上限）/ dead（达上限）
    dead    --requeue_dead-->     queued      （死信重投，attempts 清零）

防重复：
  - idempotency_key UNIQUE：同键重复 enqueue 返回既有行、不新建、不重发
    （含已 delivered/dead 的键——重投死信请走 requeue_dead，不要换键重发）。
  - 租约 fencing：每次 claim 发新 lease_token，ack/nack/extend 必须带
    当前 token；租约被回收后旧 worker 的迟到 ack 会被拒绝，
    不会把新 worker 正在发的那条误标 delivered。
"""
from __future__ import annotations

import json
import random
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

STATES = ("queued", "sending", "delivered", "failed", "dead")


@dataclass
class Message:
    id: int
    topic: str
    payload: Any
    state: str
    attempts: int
    max_attempts: int
    idempotency_key: Optional[str] = None
    lease_owner: Optional[str] = None
    lease_token: Optional[str] = None
    lease_expires_at: Optional[float] = None
    next_attempt_at: Optional[float] = None
    last_error: Optional[str] = None
    created_at: float = 0.0
    updated_at: float = 0.0
    delivered_at: Optional[float] = None
    history: list = field(default_factory=list)


class Outbox:
    def __init__(self, path: str = ":memory:", *, max_attempts: int = 5,
                 lease_seconds: float = 30.0, backoff_base: float = 1.0,
                 backoff_cap: float = 60.0, jitter: float = 0.0,
                 now_fn: Callable[[], float] = time.time,
                 rng: Optional[random.Random] = None):
        self.path = path
        self.max_attempts = max_attempts
        self.lease_seconds = lease_seconds
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self.jitter = jitter
        self._now = now_fn
        self._rng = rng or random.Random()
        self._lock = threading.RLock()
        # check_same_thread=False + 自有锁：多 worker 线程可共用一个 Outbox；
        # 跨进程时靠 sqlite 事务 + 条件 UPDATE 保证 claim 原子。
        self._db = sqlite3.connect(path, check_same_thread=False,
                                   isolation_level=None)  # autocommit, 手动 BEGIN
        self._db.row_factory = sqlite3.Row
        with self._lock:
            if path != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL DEFAULT '',
                    payload TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued'
                        CHECK (state IN ('queued','sending','delivered','failed','dead')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL,
                    idempotency_key TEXT UNIQUE,
                    lease_owner TEXT, lease_token TEXT, lease_expires_at REAL,
                    next_attempt_at REAL, last_error TEXT,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    delivered_at REAL, history TEXT NOT NULL DEFAULT '[]'
                )""")
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS idx_outbox_claim "
                "ON outbox(state, next_attempt_at, lease_expires_at)")

    # ---------- 内部 ----------
    def _row(self, row: sqlite3.Row) -> Message:
        return Message(
            id=row["id"], topic=row["topic"],
            payload=json.loads(row["payload"]), state=row["state"],
            attempts=row["attempts"], max_attempts=row["max_attempts"],
            idempotency_key=row["idempotency_key"],
            lease_owner=row["lease_owner"], lease_token=row["lease_token"],
            lease_expires_at=row["lease_expires_at"],
            next_attempt_at=row["next_attempt_at"],
            last_error=row["last_error"], created_at=row["created_at"],
            updated_at=row["updated_at"], delivered_at=row["delivered_at"],
            history=json.loads(row["history"] or "[]"))

    def _fetch(self, mid: int) -> Optional[Message]:
        row = self._db.execute("SELECT * FROM outbox WHERE id=?", (mid,)).fetchone()
        return self._row(row) if row else None

    @staticmethod
    def _hist(msg_hist: list, now: float, event: str, detail: str = "") -> str:
        msg_hist = (msg_hist + [{"at": now, "event": event, "detail": detail}])[-50:]
        return json.dumps(msg_hist, ensure_ascii=False)

    def backoff_for(self, attempts: int) -> float:
        """第 attempts 次失败后的退避秒数：base*2^(n-1)，封顶 cap，可选抖动。"""
        delay = min(self.backoff_cap, self.backoff_base * (2 ** max(0, attempts - 1)))
        if self.jitter:
            delay *= 1.0 + self._rng.uniform(-self.jitter, self.jitter)
        return max(0.0, delay)

    # ---------- 入队（幂等） ----------
    def enqueue(self, payload: Any, *, topic: str = "",
                idempotency_key: Optional[str] = None,
                max_attempts: Optional[int] = None,
                delay: float = 0.0) -> tuple[Message, bool]:
        """返回 (message, created)。同 idempotency_key 重复调用 created=False。"""
        now = self._now()
        with self._lock:
            if idempotency_key is not None:
                row = self._db.execute(
                    "SELECT * FROM outbox WHERE idempotency_key=?",
                    (idempotency_key,)).fetchone()
                if row:
                    return self._row(row), False
            try:
                cur = self._db.execute(
                    "INSERT INTO outbox(topic,payload,state,attempts,max_attempts,"
                    "idempotency_key,next_attempt_at,created_at,updated_at,history) "
                    "VALUES(?,?, 'queued',0,?,?,?,?,?,?)",
                    (topic, json.dumps(payload, ensure_ascii=False),
                     max_attempts or self.max_attempts, idempotency_key,
                     now + delay, now, now,
                     self._hist([], now, "queued", topic)))
            except sqlite3.IntegrityError:
                # 并发同键竞态：UNIQUE 兜底，返回胜者那行。
                row = self._db.execute(
                    "SELECT * FROM outbox WHERE idempotency_key=?",
                    (idempotency_key,)).fetchone()
                return self._row(row), False
            return self._fetch(cur.lastrowid), True

    # ---------- 租约回收 ----------
    def reclaim_expired(self) -> dict:
        """sending 且租约过期 -> failed（退避后可再 claim）或 dead（达上限）。

        这是 worker 崩了/卡死不 ack 时的自愈路径，对应 NATS ack-wait 重投。
        """
        now = self._now()
        out = {"reclaimed": 0, "to_failed": 0, "to_dead": 0}
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM outbox WHERE state='sending' "
                "AND lease_expires_at IS NOT NULL AND lease_expires_at<=?",
                (now,)).fetchall()
            for row in rows:
                msg = self._row(row)
                uncertain = bool(msg.history and msg.history[-1].get("event") == "dispatch_started")
                if uncertain or msg.attempts >= msg.max_attempts:
                    state, nxt = "dead", None
                    out["to_dead"] += 1
                else:
                    state = "failed"
                    nxt = now + self.backoff_for(msg.attempts)
                    out["to_failed"] += 1
                cur = self._db.execute(
                    "UPDATE outbox SET state=?, next_attempt_at=?, lease_owner=NULL,"
                    "lease_token=NULL, lease_expires_at=NULL, "
                    "last_error=?, updated_at=?, "
                    "history=? WHERE id=? AND state='sending' AND lease_token IS ? AND lease_expires_at<=? AND history=?",
                    (state, nxt, "outcome_unknown: lease expired after dispatch" if uncertain
                     else "lease expired (worker did not ack)", now,
                     self._hist(msg.history, now, state, "outcome_unknown" if uncertain else "lease expired"),
                     msg.id, msg.lease_token, now, row["history"]))
                if cur.rowcount == 1:
                    out["reclaimed"] += 1
                else:
                    out["to_dead" if state == "dead" else "to_failed"] -= 1
        return out

    # ---------- 领取 ----------
    def claim(self, worker_id: str, *, limit: int = 1,
              lease_seconds: Optional[float] = None,
              topics: Optional[list] = None) -> list[Message]:
        """原子领取到期 queued/failed。先回收过期租约，再逐条条件 UPDATE。

        attempts 在 claim 时 +1（一次领取 = 一次投递尝试）。
        """
        now = self._now()
        lease = self.lease_seconds if lease_seconds is None else lease_seconds
        self.reclaim_expired()
        claimed: list[Message] = []
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                sql = ("SELECT id FROM outbox WHERE state IN ('queued','failed') "
                       "AND (next_attempt_at IS NULL OR next_attempt_at<=?)")
                params: list = [now]
                if topics:
                    sql += f" AND topic IN ({','.join('?' * len(topics))})"
                    params += list(topics)
                sql += " ORDER BY COALESCE(next_attempt_at,created_at), id LIMIT ?"
                params.append(limit)
                ids = [r[0] for r in self._db.execute(sql, params).fetchall()]
                for mid in ids:
                    token = uuid.uuid4().hex
                    cur = self._db.execute(
                        "UPDATE outbox SET state='sending', attempts=attempts+1, "
                        "lease_owner=?, lease_token=?, lease_expires_at=?, "
                        "updated_at=? WHERE id=? AND state IN ('queued','failed')",
                        (worker_id, token, now + lease, now, mid))
                    if cur.rowcount == 1:
                        msg = self._fetch(mid)
                        self._db.execute(
                            "UPDATE outbox SET history=? WHERE id=?",
                            (self._hist(msg.history, now, "sending",
                                        f"{worker_id} attempt {msg.attempts}"), mid))
                        claimed.append(self._fetch(mid))
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return claimed

    # ---------- ack / nack / 续租（fencing：必须带当前 lease_token） ----------
    def ack(self, mid: int, lease_token: str) -> bool:
        now = self._now()
        with self._lock:
            msg = self._fetch(mid)
            if not msg or msg.state != "sending" or msg.lease_token != lease_token:
                return False
            cur = self._db.execute(
                "UPDATE outbox SET state='delivered', delivered_at=?, updated_at=?, "
                "lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL, "
                "last_error=NULL, history=? WHERE id=? AND lease_token=?",
                (now, now, self._hist(msg.history, now, "delivered"), mid, lease_token))
            return cur.rowcount == 1

    def begin_dispatch(self, mid: int, lease_token: str) -> bool:
        """Durable fence before entering a potentially side-effecting handler."""
        now = self._now()
        with self._lock:
            msg = self._fetch(mid)
            if (not msg or msg.state != "sending" or msg.lease_token != lease_token
                    or msg.lease_expires_at is None or msg.lease_expires_at <= now
                    or (msg.history and msg.history[-1].get("event") == "dispatch_started")):
                return False
            cur = self._db.execute(
                "UPDATE outbox SET history=?, updated_at=? WHERE id=? AND state='sending' "
                "AND lease_token=? AND lease_expires_at>?",
                (self._hist(msg.history, now, "dispatch_started"), now, mid, lease_token, now))
            return cur.rowcount == 1

    def nack(self, mid: int, lease_token: str, error: str = "", *, uncertain=False) -> Optional[str]:
        """失败回执。返回新状态 'failed'/'dead'，token 不符返回 None。"""
        now = self._now()
        with self._lock:
            msg = self._fetch(mid)
            if not msg or msg.state != "sending" or msg.lease_token != lease_token:
                return None
            if uncertain or msg.attempts >= msg.max_attempts:
                state, nxt = "dead", None
            else:
                state, nxt = "failed", now + self.backoff_for(msg.attempts)
            if uncertain:
                error = "outcome_unknown: " + error
            cur = self._db.execute(
                "UPDATE outbox SET state=?, next_attempt_at=?, last_error=?, "
                "updated_at=?, lease_owner=NULL, lease_token=NULL, "
                "lease_expires_at=NULL, history=? WHERE id=? AND lease_token=?",
                (state, nxt, error or None, now,
                 self._hist(msg.history, now, state, error), mid, lease_token))
            return state if cur.rowcount == 1 else None

    def extend_lease(self, mid: int, lease_token: str,
                     seconds: Optional[float] = None) -> bool:
        """长任务续租（对应 NATS in-progress 心跳），防被误回收重投。"""
        now = self._now()
        with self._lock:
            cur = self._db.execute(
                "UPDATE outbox SET lease_expires_at=?, updated_at=? "
                "WHERE id=? AND state='sending' AND lease_token=?",
                (now + (self.lease_seconds if seconds is None else seconds),
                 now, mid, lease_token))
            return cur.rowcount == 1

    # ---------- 死信重投 ----------
    def requeue_dead(self, mid: Optional[int] = None, *, ack_uncertain=False) -> int:
        """dead -> queued（attempts 清零、立即可领）。mid=None 重投全部死信。"""
        now = self._now()
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM outbox WHERE state='dead'" +
                (" AND id=?" if mid is not None else ""),
                (mid,) if mid is not None else ()).fetchall()
            n = 0
            for row in rows:
                msg = self._row(row)
                if (msg.last_error or "").startswith("outcome_unknown:") and not (mid is not None and ack_uncertain):
                    continue
                cur = self._db.execute(
                    "UPDATE outbox SET state='queued', attempts=0, "
                    "next_attempt_at=?, last_error=NULL, updated_at=?, history=? "
                    "WHERE id=? AND state='dead'",
                    (now, now, self._hist(msg.history, now, "requeued", "dead-letter redrive"),
                     msg.id))
                n += cur.rowcount
            return n

    # ---------- 查询 / 运维 ----------
    def get(self, mid: int) -> Optional[Message]:
        with self._lock:
            return self._fetch(mid)

    def list(self, state: Optional[str] = None, limit: int = 100) -> list[Message]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM outbox" + (" WHERE state=?" if state else "") +
                " ORDER BY id LIMIT ?",
                ((state, limit) if state else (limit,))).fetchall()
            return [self._row(r) for r in rows]

    def live_snapshot(self, limit: int = 50) -> tuple[dict, list[Message]]:
        """Consistent counts and bounded newest rows in one read transaction."""
        if limit < 0:
            raise ValueError("limit must be nonnegative")
        with self._lock:
            self._db.execute("BEGIN")
            try:
                counts = self.stats()
                rows = self._db.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return counts, [self._row(r) for r in rows]

    def stats(self) -> dict:
        with self._lock:
            counts = {s: 0 for s in STATES}
            for state, n in self._db.execute(
                    "SELECT state, COUNT(*) FROM outbox GROUP BY state"):
                counts[state] = n
            return counts

    def purge_delivered(self, older_than_seconds: float) -> int:
        cutoff = self._now() - older_than_seconds
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM outbox WHERE state='delivered' AND delivered_at<?",
                (cutoff,))
            return cur.rowcount

    def deliver_once(self, handler: Callable[[Message], Any],
                     worker_id: str = "worker-1") -> bool:
        """领一条 -> handler(msg) 不抛错 ack、抛错 nack。没可领的返回 False。"""
        msgs = self.claim(worker_id, limit=1)
        if not msgs:
            return False
        msg = msgs[0]
        try:
            handler(msg)
        except Exception as e:  # noqa: BLE001 - 失败进 failed/dead，不吞
            self.nack(msg.id, msg.lease_token, f"{type(e).__name__}: {e}")
        else:
            self.ack(msg.id, msg.lease_token)
        return True

    def close(self):
        with self._lock:
            self._db.close()
