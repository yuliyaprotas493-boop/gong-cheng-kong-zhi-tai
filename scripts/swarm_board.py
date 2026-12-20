#!/usr/bin/env python3
"""小弟层轻量 swarm 原型（借 Antigravity /swarm，2026-12-20 汲取亲审）。

14 席常驻不变（强模型协调+刑部 verifier）；小弟层:
- 文件属主声明: claim 时声明 owns(归你改)/forbidden(禁碰), 与在跑小弟
  owns 重叠即拒, 防并发冲突;
- 共享公开留言板: 进度只写 board jsonl, 不私聊传话;
- 静默 monitor: 平时零输出零 token, 仅全员心跳停滞超阈值才报死锁;
- 完工即销毁: finish 后小弟从活跃集移除入归档板, 不复用不累积。
状态文件 backend/data/swarm-board.json (活跃) + swarm-archive.jsonl。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backend" / "data"
BOARD = lambda: DATA / "swarm-board.json"          # noqa: E731
ARCHIVE = lambda: DATA / "swarm-archive.jsonl"     # noqa: E731
STALL_SEC = 1800
LEASE_TTL_SEC = 7200  # 租约 TTL: 无心跳超期自动 expired 释放锁 (取优吸收)
ALERT_WINDOW_SEC = 600


def _load():
    try:
        return json.loads(BOARD().read_text(encoding="utf-8"))
    except Exception:
        return {"workers": {}, "posts": []}


def _save(doc):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = BOARD().with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    tmp.replace(BOARD())


def _overlap(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _reap(doc, now):
    dead = [w for w, v in doc["workers"].items()
            if now - float(v.get("heartbeatAt") or 0) > LEASE_TTL_SEC]
    for w in dead:
        doc["workers"].pop(w)
        doc["posts"].append({"at": now, "from": w, "kind": "expired"})
    # 状态防膨胀: posts/alerts 只留近窗
    doc["posts"] = [x for x in doc.get("posts", [])
                    if now - float(x.get("at") or 0) <= 86400][-500:]
    doc["alerts"] = {k: v for k, v in doc.get("alerts", {}).items()
                     if now - float(v.get("first_seen") or 0) <= ALERT_WINDOW_SEC}
    return dead


def record_alert(key, message, now=None):
    """相同告警固定窗折叠计数 (窗从 first_seen 起, 不滑动永续)。"""
    doc, now = _load(), now or time.time()
    _reap(doc, now)
    alerts = doc.setdefault("alerts", {})
    if key in alerts:
        alerts[key]["count"] += 1
        alerts[key]["last_seen"] = now
    else:
        alerts[key] = {"message": message[:240], "count": 1,
                       "first_seen": now, "last_seen": now}
    _save(doc)
    return alerts[key]


def claim(wid, owns, forbidden=(), now=None):
    doc, now = _load(), now or time.time()
    _reap(doc, now)
    if wid in doc["workers"]:
        return {"ok": False, "reason": "worker-id-in-use"}
    owns = set(owns)
    for other, w in doc["workers"].items():
        clash = {a for a in owns for b in w.get("owns", [])
                 if _overlap(a, b)}
        if clash:
            return {"ok": False, "reason": "file-owner-clash",
                    "with": other, "files": sorted(clash)}
        if owns & set(w.get("forbidden", [])):
            return {"ok": False, "reason": "forbidden-by-peer",
                    "with": other}
    if owns & set(forbidden):
        return {"ok": False, "reason": "owns-intersects-forbidden"}
    doc["workers"][wid] = {"owns": sorted(owns),
                           "forbidden": sorted(forbidden),
                           "heartbeatAt": now, "startedAt": now}
    doc["posts"].append({"at": now, "from": wid, "kind": "claim",
                         "owns": sorted(owns)})
    _save(doc)
    return {"ok": True, "worker": wid}


def post(wid, text, now=None):
    doc, now = _load(), now or time.time()
    if wid not in doc["workers"]:
        return {"ok": False, "reason": "unknown-worker"}
    doc["workers"][wid]["heartbeatAt"] = now
    doc["posts"].append({"at": now, "from": wid, "kind": "progress",
                         "text": text})
    _save(doc)
    return {"ok": True}


def finish(wid, result="", now=None):
    """完工即销毁: 移出活跃集, 归档一行, 不复用。"""
    doc, now = _load(), now or time.time()
    w = doc["workers"].pop(wid, None)
    if w is None:
        return {"ok": False, "reason": "unknown-worker"}
    DATA.mkdir(parents=True, exist_ok=True)
    with open(ARCHIVE(), "a", encoding="utf-8") as f:
        f.write(json.dumps({"worker": wid, **w, "finishedAt": now,
                            "result": result}, ensure_ascii=False) + "\n")
    doc["posts"].append({"at": now, "from": wid, "kind": "finish"})
    _save(doc)
    return {"ok": True, "destroyed": wid,
            "active": len(doc["workers"])}


def monitor(now=None, stall_sec=STALL_SEC):
    """静默 monitor: 无全员停滞返回 None(零输出); 全员停滞才报。"""
    doc, now = _load(), now or time.time()
    workers = doc["workers"]
    if not workers:
        return None
    stalled = [wid for wid, w in workers.items()
               if now - float(w.get("heartbeatAt") or 0) > stall_sec]
    # 全员停滞报死锁; 单个持锁停滞超2倍阈值也报(防旁路空转永不告警)
    severe = [wid for wid, w in workers.items()
              if now - float(w.get("heartbeatAt") or 0) > stall_sec * 2]
    if len(stalled) < len(workers) and not severe:
        return None
    return {"alarm": "swarm-deadlock", "workers": stalled,
            "severe": severe, "stall_sec": stall_sec}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("claim"); c.add_argument("id")
    c.add_argument("--owns", nargs="+", required=True)
    c.add_argument("--forbidden", nargs="*", default=[])
    p = sub.add_parser("post"); p.add_argument("id"); p.add_argument("text")
    f = sub.add_parser("finish"); f.add_argument("id")
    f.add_argument("--result", default="")
    sub.add_parser("monitor")
    sub.add_parser("board")
    a = ap.parse_args(argv)
    if a.cmd == "claim":
        out = claim(a.id, a.owns, a.forbidden)
    elif a.cmd == "post":
        out = post(a.id, a.text)
    elif a.cmd == "finish":
        out = finish(a.id, a.result)
    elif a.cmd == "monitor":
        out = monitor()
        if out is None:
            return 0          # 静默: 无输出
    else:
        out = _load()
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
