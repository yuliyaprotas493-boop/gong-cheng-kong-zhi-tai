#!/usr/bin/env python3
"""send_outbox.py — 工程控制台真实发送走 outbox 五态的接线层 (2026-12-15)。

发送链: messages.jsonl (delivered=false)
  -> queue_bridge.py 路由/免费成员过滤
  -> 本层 enqueue (幂等键 queue:<消息id>, 同键不新建不重发)
  -> claim (租约 300s, 盖住 CrewVela adapter 最长 240s 超时)
  -> handler 真发送 (crewvela_adapter.ask + 回复 append + 原消息标 delivered)
  -> 成功 ack -> delivered; 已证实未发的失败退避; 未知结果进 dead 待核对。
  -> dead 手动 requeue-dead; 未知结果仅允许指定 id 并明确 --ack-uncertain。

handler 真拿到回复并 commit 成功才 ack; 不伪造送达。发送前持久化 fence；
发送或回执不明时不自动重试，避免重复请求或扣费。

状态可查: 每次状态迁移后原子写 outbox-live.json (同目录, 供前端读;
*-live.json 已在 backup.py 白名单内)。DB 为同目录 outbox.db (sqlite WAL)。
环境覆盖 (测试用): OUTBOX_DB / OUTBOX_LIVE / OUTBOX_MAX_ATTEMPTS /
OUTBOX_BACKOFF_BASE / OUTBOX_BACKOFF_CAP / OUTBOX_LEASE_SEC。
用法:
  send_outbox.py status                 # 刷 outbox-live.json 并打印五态计数
  send_outbox.py list [--state dead]    # 列条目
  send_outbox.py requeue-dead [--id N]  # 死信重投 (不给 id 重投全部)
"""
import argparse, json, os, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from outbox import STATES, Outbox  # noqa: E402

DB_PATH = Path(os.environ.get("OUTBOX_DB") or HERE / "outbox.db")
LIVE_PATH = Path(os.environ.get("OUTBOX_LIVE") or HERE / "outbox-live.json")
MAX_ATTEMPTS = int(os.environ.get("OUTBOX_MAX_ATTEMPTS") or 5)
BACKOFF_BASE = float(os.environ.get("OUTBOX_BACKOFF_BASE") or 15.0)
BACKOFF_CAP = float(os.environ.get("OUTBOX_BACKOFF_CAP") or 300.0)
LEASE_SEC = float(os.environ.get("OUTBOX_LEASE_SEC") or 300.0)
LIVE_LIMIT = 50


def now_iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc) \
        .isoformat(timespec="milliseconds").replace("+00:00", "Z")


def open_outbox(db_path=None):
    return Outbox(str(db_path or DB_PATH), max_attempts=MAX_ATTEMPTS,
                  lease_seconds=LEASE_SEC, backoff_base=BACKOFF_BASE,
                  backoff_cap=BACKOFF_CAP, jitter=0.2)


def idempotency_key(queue_id):
    return f"queue:{queue_id}"


def _item(msg):
    p = msg.payload if isinstance(msg.payload, dict) else {}
    orig = p.get("orig") or {}
    return {
        "outboxId": msg.id, "queueId": p.get("queue_id"),
        "idempotencyKey": msg.idempotency_key, "topic": msg.topic,
        "member": p.get("member"), "state": msg.state,
        "attempts": msg.attempts, "maxAttempts": msg.max_attempts,
        "to": orig.get("to"), "from": orig.get("from"),
        "textPreview": str(orig.get("text") or "")[:120],
        "lastError": (msg.last_error or "")[:300] or None,
        "nextAttemptAt": now_iso(msg.next_attempt_at) if msg.next_attempt_at else None,
        "leaseOwner": msg.lease_owner,
        "leaseExpiresAt": now_iso(msg.lease_expires_at) if msg.lease_expires_at else None,
        "createdAt": now_iso(msg.created_at), "updatedAt": now_iso(msg.updated_at),
        "deliveredAt": now_iso(msg.delivered_at) if msg.delivered_at else None,
        "history": [{"at": now_iso(h.get("at")), "event": h.get("event"),
                     "detail": str(h.get("detail") or "")[:200]}
                    for h in (msg.history or [])[-10:]],
    }


def write_live(ob, live_path=None):
    """五态计数 + 最近条目原子落 outbox-live.json; 返回该 dict。"""
    live_path = Path(live_path or LIVE_PATH)
    counts, recent = ob.live_snapshot(LIVE_LIMIT)
    items = [_item(m) for m in recent]
    doc = {"schema": "outbox-live/v1", "generatedAt": now_iso(),
           "states": list(STATES), "counts": counts,
           "total": sum(counts.values()), "items": items,
           "note": "控制台发送五态: queued/sending/delivered/failed/dead; "
                   "已证实未发送的 failed 才自动重试；回执不明进 dead，核对后显式确认重投。"}
    live_path.parent.mkdir(parents=True, exist_ok=True)
    # Unique temporary file avoids collisions between concurrent writers.
    fd, name = tempfile.mkstemp(prefix=live_path.name + ".", suffix=".tmp", dir=live_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        if live_path.exists():
            os.chmod(name, live_path.stat().st_mode & 0o777)
        os.replace(name, live_path)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass
    # SQLite WAL automatic checkpointing; do not truncate WAL on each UI refresh.
    return doc


def enqueue_message(ob, msg, member, question, live_path=None):
    """队列消息入 outbox。返回 (outbox_msg, created); 同 queue id 重复入队
    返回既有行 created=False, 不新建、不重发 (含 delivered/dead)。"""
    payload = {"queue_id": msg.get("id"), "member": member,
               "question": question, "orig": msg}
    m, created = ob.enqueue(payload, topic=f"crewvela:{member}",
                            idempotency_key=idempotency_key(msg.get("id")))
    write_live(ob, live_path)
    return m, created


class SendFailed(Exception):
    """Known pre-dispatch failure: safe to retry (no external send)."""


def dispatch_one(ob, handler, worker_id="queue-bridge", live_path=None, topics=None):
    """claim 一条到期消息 -> handler(payload)->dict 结果; 成功 ack, 抛错 nack。

    无到期可领返回 None。返回 {outboxId, queueId, member, state, attempts,
    maxAttempts, nextAttemptAt, error, result}。
    """
    claimed = ob.claim(worker_id, limit=1, topics=topics)
    if not claimed:
        write_live(ob, live_path)
        return None
    msg = claimed[0]
    write_live(ob, live_path)  # sending 态先上屏, 长发送期间状态可查
    p = msg.payload if isinstance(msg.payload, dict) else {}
    base = {"outboxId": msg.id, "queueId": p.get("queue_id"),
            "member": p.get("member"), "attempts": msg.attempts,
            "maxAttempts": msg.max_attempts}
    try:
        if not ob.begin_dispatch(msg.id, msg.lease_token):
            raise SendFailed("lease expired before dispatch")
        result = handler(p)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:300]
        state = ob.nack(msg.id, msg.lease_token, err, uncertain=not isinstance(e, SendFailed))
        after = ob.get(msg.id)
        write_live(ob, live_path)
        return {**base, "state": state or (after.state if after else "unknown"),
                "nextAttemptAt": now_iso(after.next_attempt_at)
                if after and after.next_attempt_at else None,
                "error": err, "result": None}
    acked = ob.ack(msg.id, msg.lease_token)
    after = ob.get(msg.id)
    write_live(ob, live_path)
    return {**base, "state": after.state if after else "unknown",
            "acked": acked, "nextAttemptAt": None, "error": None,
            "result": result}


def requeue_dead(ob, mid=None, live_path=None, *, ack_uncertain=False):
    n = ob.requeue_dead(mid, ack_uncertain=ack_uncertain)
    write_live(ob, live_path)
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    lp = sub.add_parser("list"); lp.add_argument("--state", choices=STATES)
    rp = sub.add_parser("requeue-dead"); rp.add_argument("--id", type=int)
    rp.add_argument("--ack-uncertain", action="store_true",
                    help="核对供应商与回复后明确同意重发单条未知结果")
    args = ap.parse_args(argv)
    ob = open_outbox()
    try:
        if args.cmd == "status":
            doc = write_live(ob)
            print(json.dumps({"ok": True, "counts": doc["counts"],
                              "total": doc["total"], "live": str(LIVE_PATH),
                              "db": str(DB_PATH)}, ensure_ascii=False))
        elif args.cmd == "list":
            write_live(ob)
            print(json.dumps([_item(m) for m in ob.list(state=args.state)],
                             ensure_ascii=False, indent=1))
        elif args.cmd == "requeue-dead":
            if args.ack_uncertain and args.id is None:
                ap.error("--ack-uncertain requires --id")
            n = requeue_dead(ob, args.id, ack_uncertain=args.ack_uncertain)
            print(json.dumps({"ok": True, "requeued": n, "id": args.id,
                              "counts": ob.stats()}, ensure_ascii=False))
    finally:
        ob.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
