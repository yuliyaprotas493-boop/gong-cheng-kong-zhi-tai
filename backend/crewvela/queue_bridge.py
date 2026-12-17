#!/usr/bin/env python3
"""控制台队列 <-> CrewVela 适配器桥 (2026-12-14)
读消息队列 messages.jsonl 里 delivered=false 的消息:
  路由 = 正文 @成员 (adapter.parse_mentions) 优先; 无 @ 时看 to 字段是否成员名/中文名。
  无路由 (如 to=自测) -> 跳过, 不动原消息。
调 crewvela_adapter.ask() 真问一答, 回复 append 回同一队列
  {id, to=原from, from=成员中文名, text=回复, reply_to=原id, ts, delivered=true, member, adapter_id, ok}
并把原消息 delivered 标 true (原子重写, 其余行原样保留)。
钱的规矩: 默认只放行免费成员 opencode-free / gemini(lite); 其他成员需 --allow-paid 显式放行。
幂等: 队列里已有 reply_to=原id 的回复则只补标 delivered, 不重复调用模型。
用法:
  queue_bridge.py [--queue 路径] [--limit N] [--dry-run] [--allow-paid]
落盘日志: 数据目录 bridge-log.jsonl
"""
import contextlib
import argparse, fcntl, json, os, sys, uuid
from pathlib import Path
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import crewvela_adapter as adapter
sys.path.insert(0, os.path.join(os.path.dirname(BASE), "orca"))
import send_outbox as sendq
import dispatch_routes as routes

DATA = os.environ.get("CONSOLE_DATA_DIR", os.path.join(os.path.dirname(BASE), "data"))
DEFAULT_QUEUE = os.environ.get("CONSOLE_MESSAGES", os.path.join(DATA, "messages.jsonl"))
LOG = os.environ.get("QUEUE_BRIDGE_LOG", os.path.join(DATA, "bridge-log.jsonl"))
FREE_MEMBERS = set(routes.FREE)


def free_routes():
    return {member for member in FREE_MEMBERS if routes.candidates(Path(DATA), member)}


def dispatch_member(member, question, extra):
    def ask(**kwargs):
        return adapter.ask(member, question, kind="queue-bridge", extra=extra, **kwargs)
    if member not in FREE_MEMBERS:
        return ask()
    for choice in routes.candidates(Path(DATA), member):
        model, pool, source = choice
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(routes.resources.lock(pool.with_suffix(".lock"), nonblocking=True))
            except BlockingIOError:
                continue
            if choice not in routes.candidates(Path(DATA), member):
                continue
            extra = {**extra, "sourceId": source, "model": model}
            return ask(free_model=model)
    raise sendq.SendFailed("no verified free route")


# 成员名 -> adapter key: key / 别名 / 中文名 全认
NAME2KEY = {}
for _k, (_zh, *_rest) in adapter.MEMBERS.items():
    NAME2KEY[_k] = _k
    NAME2KEY[_zh.lower()] = _k
for _a, _k in adapter.ALIASES.items():
    NAME2KEY[_a] = _k


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def log_event(ev):
    ev = {"ts": now_iso(), **ev}
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    print(json.dumps(ev, ensure_ascii=False), flush=True)


def read_queue(path):
    """返回 [(raw_line, dict|None)] 保序, 坏行 dict=None 原样保留。"""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            try:
                out.append((line, json.loads(line)))
            except Exception:
                out.append((line, None))
    return out


def route(msg):
    """-> (member_key, question) 或 (None, 原因)"""
    text = (msg.get("text") or "").strip()
    mentions = adapter.parse_mentions(text)
    if mentions:
        member, q = mentions[0]
        return member, (q or text)
    to = str(msg.get("to") or "").strip().lower()
    if to in NAME2KEY:
        return NAME2KEY[to], text
    return None, f"无@成员且 to={msg.get('to')!r} 不是成员"


def is_reply(m):
    return (isinstance(m, dict) and m.get("ok") is True
            and m.get("delivered") is True and bool(m.get("adapter_id"))
            and isinstance(m.get("reply_to"), str))


def commit(queue, orig_id, reply_msg):
    """持锁重读队列: append 回复(如未有) + 原消息标 delivered, 原子替换。"""
    lock_path = queue + ".lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = read_queue(queue)
        if not any(isinstance(m, dict) and m.get("id") == orig_id for _, m in rows):
            raise RuntimeError("original message disappeared; refusing to commit")
        has_reply = any(is_reply(m) and m.get("reply_to") == orig_id
                        for _, m in rows)
        lines = []
        marked = False
        for raw, m in rows:
            if isinstance(m, dict) and m.get("id") == orig_id and not m.get("delivered"):
                m = {**m, "delivered": True}
                lines.append(json.dumps(m, ensure_ascii=False))
                marked = True
            else:
                lines.append(raw)
        appended = False
        if reply_msg is not None and not has_reply:
            lines.append(json.dumps(reply_msg, ensure_ascii=False))
            appended = True
        tmp = queue + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, queue)
        return {"marked_delivered": marked, "reply_appended": appended,
                "reply_already_existed": has_reply}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--queue", default=DEFAULT_QUEUE)
    ap.add_argument("--limit", type=int, default=0, help="最多处理几条可路由消息, 0=全部")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-paid", action="store_true",
                    help="放行非免费成员(订阅/付费), 默认拒绝")
    args = ap.parse_args()

    rows = read_queue(args.queue)
    replied_ids = {m.get("reply_to") for _, m in rows if is_reply(m)}
    pending = [m for _, m in rows
               if isinstance(m, dict) and not m.get("delivered")]
    log_event({"event": "scan", "queue": args.queue,
               "total": len(rows), "pending": len(pending), "dry_run": args.dry_run})

    processed = 0
    # A custom queue uses its own DB/live snapshot unless explicitly configured.
    custom = os.path.abspath(args.queue) != os.path.abspath(DEFAULT_QUEUE)
    db_path = args.queue + ".outbox.db" if custom and not os.getenv("OUTBOX_DB") else None
    live_path = args.queue + ".outbox-live.json" if custom and not os.getenv("OUTBOX_LIVE") else None
    allowed = set(adapter.MEMBERS) if args.allow_paid else set()
    allowed = (allowed - FREE_MEMBERS) | free_routes()
    eligible = []
    for msg in pending:
        mid = msg.get("id")
        if not isinstance(mid, str) or not mid.strip():
            log_event({"event": "skip-missing-id"})
            continue
        if mid in replied_ids:
            if not args.dry_run:
                r = commit(args.queue, mid, None)
                log_event({"event": "reconcile", "id": mid, **r})
            continue
        member, q = route(msg)
        if member is None or member not in allowed:
            log_event({"event": "skip-unroutable" if member is None else "skip-not-free", "id": mid, "member": member})
            continue
        eligible.append((msg, member, q))
    if args.dry_run:
        for msg, member, q in (eligible[:args.limit] if args.limit > 0 else eligible):
            log_event({"event": "dry-run-would-ask", "id": msg["id"], "member": member, "questionLength": len(q)})
        return 0

    def handler(payload):
        mid, member = payload.get("queue_id"), payload.get("member")
        current = [m for _, m in read_queue(args.queue) if isinstance(m, dict)]
        original = next((m for m in current if m.get("id") == mid), None)
        if original is None:
            raise sendq.SendFailed("original message missing")
        if any(is_reply(m) and m.get("reply_to") == mid for m in current):
            return commit(args.queue, mid, None)
        if original.get("delivered"):
            raise sendq.SendFailed("message marked delivered without a verified reply; manual review required")
        if member not in allowed:
            raise sendq.SendFailed("member not authorized in this run")
        current_member, current_question = route(original)
        if current_member != member or current_question != payload.get("question"):
            raise sendq.SendFailed("queued message changed after enqueue; manual review required")
        rec = dispatch_member(member, current_question, {"queue_id": mid, "queue_from": original.get("from")})
        if not rec.get("ok") or not rec.get("reply"):
            err = str(rec.get("error") or "empty reply")[:300]
            if rec.get("dispatchStarted") is False:
                raise sendq.SendFailed(err)
            raise RuntimeError(err)  # possible external execution: never blindly repeat
        reply = {"id": "bridge-" + uuid.uuid4().hex[:12], "to": original.get("from"),
                 "from": adapter.MEMBERS[member][0], "text": rec["reply"], "reply_to": mid,
                 "ts": now_iso(), "delivered": True, "member": member,
                 "model": rec.get("model"), "adapter_id": rec["id"], "ok": True, "duration_s": rec["duration_s"]}
        return commit(args.queue, mid, reply)

    ob = sendq.open_outbox(db_path)
    try:
        for msg, member, q in eligible:
            ob.enqueue({"queue_id": msg["id"], "member": member, "question": q, "orig": msg},
                       topic=f"crewvela:{member}", idempotency_key=sendq.idempotency_key(msg["id"]))
        topics = [f"crewvela:{m}" for m in sorted(allowed)]
        while topics and (not args.limit or processed < args.limit):
            result = sendq.dispatch_one(ob, handler, live_path=live_path, topics=topics)
            if result is None:
                break
            processed += 1
            log_event({"event": "outbox-result", **result})
        sendq.write_live(ob, live_path)
    finally:
        ob.close()
    log_event({"event": "done", "processed": processed})
    return 0


if __name__ == "__main__":
    sys.exit(main())
