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
import argparse, fcntl, json, os, sys, uuid
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import crewvela_adapter as adapter

DATA = os.environ.get("CONSOLE_DATA_DIR", os.path.join(os.path.dirname(BASE), "data"))
DEFAULT_QUEUE = os.environ.get("CONSOLE_MESSAGES", os.path.join(DATA, "messages.jsonl"))
LOG = os.environ.get("QUEUE_BRIDGE_LOG", os.path.join(DATA, "bridge-log.jsonl"))
FREE_MEMBERS = {"opencode-free", "gemini"}  # gemini 成员即 gemini-3.5-flash-lite 免费 Key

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


def commit(queue, orig_id, reply_msg):
    """持锁重读队列: append 回复(如未有) + 原消息标 delivered, 原子替换。"""
    lock_path = queue + ".lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = read_queue(queue)
        has_reply = any(isinstance(m, dict) and m.get("reply_to") == orig_id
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
    replied_ids = {m.get("reply_to") for _, m in rows if isinstance(m, dict)}
    pending = [m for _, m in rows
               if isinstance(m, dict) and not m.get("delivered")]
    log_event({"event": "scan", "queue": args.queue,
               "total": len(rows), "pending": len(pending), "dry_run": args.dry_run})

    processed = 0
    for msg in pending:
        mid = msg.get("id")
        if mid in replied_ids:  # 上次崩在 append 后/标 delivered 前: 只补标
            if not args.dry_run:
                r = commit(args.queue, mid, None)
                log_event({"event": "reconcile", "id": mid, **r})
            continue
        member, q = route(msg)
        if member is None:
            log_event({"event": "skip-unroutable", "id": mid, "reason": q})
            continue
        if member not in FREE_MEMBERS and not args.allow_paid:
            log_event({"event": "skip-not-free", "id": mid, "member": member,
                       "reason": "默认只放行免费成员, 需 --allow-paid"})
            continue
        if args.limit and processed >= args.limit:
            log_event({"event": "limit-reached", "id": mid, "member": member})
            break
        if args.dry_run:
            log_event({"event": "dry-run-would-ask", "id": mid, "member": member,
                       "question": q[:120]})
            processed += 1
            continue
        log_event({"event": "ask", "id": mid, "member": member, "question": q[:120]})
        rec = adapter.ask(member, q, kind="queue-bridge",
                          extra={"queue_id": mid, "queue_from": msg.get("from")})
        zh = adapter.MEMBERS[member][0]
        reply_text = rec["reply"] if rec["ok"] else f"[桥接失败] {rec['error']}"
        reply_msg = {"id": "bridge-" + uuid.uuid4().hex[:12],
                     "to": msg.get("from"), "from": zh, "text": reply_text,
                     "reply_to": mid, "ts": now_iso(), "delivered": True,
                     "member": member, "adapter_id": rec["id"],
                     "ok": rec["ok"], "duration_s": rec["duration_s"]}
        r = commit(args.queue, mid, reply_msg)
        log_event({"event": "replied", "id": mid, "member": member,
                   "ok": rec["ok"], "duration_s": rec["duration_s"],
                   "adapter_id": rec["id"], "reply_id": reply_msg["id"],
                   "reply_preview": reply_text[:120], **r})
        processed += 1

    log_event({"event": "done", "processed": processed})
    return 0


if __name__ == "__main__":
    sys.exit(main())
