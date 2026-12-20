#!/usr/bin/env python3
"""实时搜查状态读取器：读 realtime_watch 的账本，产出控制台可读快照。

realtime_watch.py（workspace/realtime-search-20261215/landing）落在状态目录里的文件，
本脚本只读、不改它：
  sources.json        源清单：名字/地址/类型/间隔
  state.json          每源最后查时间、状态(ok/304)、条目数、失败、退避
  events.jsonl        变化事件（新条目/页面变化/推送），只追加
  pending.json        hook 插件还没取走的事件与 seq
  realtime-watch.pid  常驻搜查进程号（校验 /proc/<pid>/cmdline 才算在跑）

输出 realtime-search-live.json（schema console-realtime-search/v1），
前端「谁在干」卡片与「更多 → 实时搜查」面板读它。
出口脱敏 (整改2): 默认输出是白名单公开投影——状态目录、daemon
启动参数/pid、源原始链接、hub、错误原文、事件标题/链接/diff
内容片段一律不出；完整明细只经 --detail-out 落本地文件
(拒绝写进 public/dist 同源根)，供需鉴权的本地读取方使用。

用法:
  python3 realtime_search.py                    # 读默认目录，写数据目录快照
  python3 realtime_search.py --dir PATH         # 指定 realtime_watch 状态目录
  python3 realtime_search.py --out PATH         # 指定输出文件
  python3 realtime_search.py --events 100       # 事件最多带多少条（默认 50）
  python3 realtime_search.py --stdout           # 只打印，不写文件
环境变量:
  REALTIME_SEARCH_DIR  状态目录，默认 ~/workspace/realtime-search-20261215/landing
  CONSOLE_DATA_DIR     输出目录，默认 backend/data
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
DEFAULT_STATE_DIR = Path(os.environ.get("REALTIME_SEARCH_DIR", Path.home() / "workspace/realtime-search-20261215/landing"))
OUT = DATA / "realtime-search-live.json"
SCHEMA = "console-realtime-search/v1"
try:
    from realtime_public import public_projection  # noqa: F401
except ImportError:  # 包导入 (backend.collector.realtime_search)
    from backend.collector.realtime_public import public_projection  # noqa: F401
EVENT_TAIL_BYTES = 2_000_000


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_ms(ms: int | None) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def iso_epoch(sec: float | int | None) -> str:
    if not sec:
        return ""
    return iso_ms(int(float(sec) * 1000))


def parse_iso(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return None


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def read_events(path: Path, limit: int) -> tuple[list[dict], int, bool]:
    """只读文件尾部，容错半截行；返回 (最近 limit 条, 文件总行数, 是否截断)。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > EVENT_TAIL_BYTES:
                f.seek(size - EVENT_TAIL_BYTES)
                f.readline()
            raw = f.read()
    except OSError:
        return [], 0, False
    rows = []
    total = 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
            total += 1
    truncated = total > limit
    return rows[-limit:], total, truncated


def daemon_status(state_dir: Path) -> dict:
    pidfile = state_dir / "realtime-watch.pid"
    info = {"running": False, "pid": None, "startedAt": "", "cmd": ""}
    try:
        pid = int(pidfile.read_text(encoding="utf-8").strip())
    except Exception:
        return info
    info["pid"] = pid
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        info["cmd"] = cmd
        if "realtime_watch.py" in cmd and "--watch" in cmd:
            info["running"] = True
            info["startedAt"] = iso_ms(int(pidfile.stat().st_mtime * 1000))
    except Exception:
        # pid 文件在、进程不在：陈旧 pid，不算在跑。
        pass
    return info


def classify(raw: dict) -> str:
    if int(raw.get("fails") or 0) > 0 or raw.get("last_error"):
        return "error"
    status = raw.get("status")
    if status == "304":
        return "nochange"
    if status == "ok":
        return "ok"
    return "never"


def collect(state_dir: Path, event_limit: int = 50) -> dict:
    read_at = now_ms()
    cfg = read_json(state_dir / "sources.json", {}) or {}
    state = read_json(state_dir / "state.json", {}) or {}
    pending = read_json(state_dir / "pending.json", {}) or {}
    events, event_lines, events_truncated = read_events(state_dir / "events.jsonl", event_limit)

    declared = []
    seen_urls = set()
    for src in cfg.get("sources") or []:
        if not isinstance(src, dict) or not src.get("url"):
            continue
        url = src["url"]
        seen_urls.add(url)
        declared.append({"name": src.get("name") or url, "url": url,
                         "type": src.get("type") or "feed",
                         "interval": int(src.get("interval") or 0)})
    # state 里有、sources.json 里没有的（例如 WebSub topic）也如实列出。
    for url in state:
        if url.startswith("_") or url in seen_urls:
            continue
        declared.append({"name": url, "url": url, "type": "unknown",
                         "interval": int((state.get(url) or {}).get("interval") or 0)})

    latest_by_source: dict[str, dict] = {}
    for ev in events:
        key = ev.get("source_url") or ev.get("source") or ""
        latest_by_source[key] = ev

    sources = []
    for src in declared:
        raw = state.get(src["url"]) or {}
        checked_at = raw.get("checked") or ""
        checked_ms = parse_iso(checked_at)
        age = max(0, (read_at - checked_ms) // 1000) if checked_ms else None
        interval = src["interval"] or int(raw.get("interval") or 0)
        stale_after = max(interval * 3, 1800) if interval else 3600
        latest = latest_by_source.get(src["url"]) or latest_by_source.get(src["name"]) or {}
        sources.append({
            **src,
            "status": classify(raw),
            "rawStatus": raw.get("status") or "",
            "lastCheckedAt": checked_at,
            "lastCheckedAgeSec": age,
            "items": int(raw.get("items") or 0),
            "fails": int(raw.get("fails") or 0),
            "lastError": raw.get("last_error") or "",
            "hub": raw.get("hub") or "",
            "nextCheckAt": iso_epoch(raw.get("next_check_at")),
            "baseline": bool(raw.get("baseline")),
            "stale": bool(age is not None and age > stale_after),
            "latestEventAt": latest.get("at") or "",
            "latestEventTitle": latest.get("title") or "",
        })

    counts = {"sources": len(sources), "ok": 0, "noChange": 0, "errors": 0,
              "newEntries": 0, "pageChanges": 0, "hubPushes": 0}
    for s in sources:
        if s["status"] == "error":
            counts["errors"] += 1
        elif s["status"] == "nochange":
            counts["noChange"] += 1
        elif s["status"] == "ok":
            counts["ok"] += 1
    for ev in events:
        kind = ev.get("kind") or ""
        if kind == "page_changed":
            counts["pageChanges"] += 1
        elif kind == "hub_push":
            counts["hubPushes"] += 1
        elif kind == "new_entry":
            counts["newEntries"] += 1

    checked_times = [s["lastCheckedAt"] for s in sources if s["lastCheckedAt"]]
    last_checked = max(checked_times) if checked_times else ""
    last_checked_ms = parse_iso(last_checked)

    seq = int(state.get("_seq") or pending.get("seq") or 0)
    if not seq and events:
        seq = max(int(ev.get("seq") or 0) for ev in events)
    errors = [{"source": s["name"], "error": s["lastError"]}
              for s in sources if s["status"] == "error"]

    daemon = daemon_status(state_dir)
    log = state_dir / "realtime-watch.log"
    try:
        log_bytes = log.stat().st_size
        log_age = max(0, int(time.time() - log.stat().st_mtime))
    except OSError:
        log_bytes, log_age = 0, None

    norm_events = []
    for ev in events:
        norm_events.append({
            "seq": int(ev.get("seq") or 0),
            "at": ev.get("at") or "",
            "source": ev.get("source") or ev.get("source_url") or "",
            "sourceUrl": ev.get("source_url") or "",
            "kind": ev.get("kind") or "",
            "title": ev.get("title") or "",
            "link": ev.get("link") or "",
            "updated": ev.get("updated") or "",
            "summaryLen": int(ev.get("summary_len") or 0),
            "diff": (ev.get("diff") or "")[:4000],
        })

    return {
        "schema": SCHEMA,
        "generatedAt": iso_ms(read_at),
        "readAt": iso_ms(read_at),
        "stateDir": str(state_dir),
        "daemon": {**daemon, "logBytes": log_bytes, "logAgeSec": log_age},
        "seq": seq,
        "pending": len(pending.get("events") or []),
        "counts": counts,
        "eventsTotal": max(seq, event_lines),
        "eventsShown": len(norm_events),
        "eventsTruncated": events_truncated,
        "lastCheckedAt": last_checked,
        "lastCheckedAgeSec": max(0, (read_at - last_checked_ms) // 1000) if last_checked_ms else None,
        "stale": (not daemon.get("running")) or (not last_checked_ms) or ((read_at - last_checked_ms) > 3 * 3600 * 1000),
        "staleNote": "数据已过期" if ((not daemon.get("running")) or (not last_checked_ms) or ((read_at - last_checked_ms) > 3 * 3600 * 1000)) else "",
        "sources": sources,
        "events": norm_events,
        "errors": errors,
    }


def _write_atomic(out: Path, text: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(out) + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(tmp, out)


def main() -> int:
    ap = argparse.ArgumentParser(description="读 realtime_watch 状态，产出控制台实时搜查快照")
    ap.add_argument("--dir", default=str(DEFAULT_STATE_DIR), help="realtime_watch 状态目录")
    ap.add_argument("--out", default=str(OUT),
                    help="公开投影输出文件 (白名单脱敏, 可同源发布)")
    ap.add_argument("--detail-out", default="",
                    help="完整明细本地文件 (含链接/内容片段, 拒绝写进 public/dist)")
    ap.add_argument("--events", type=int, default=50, help="事件最多带多少条")
    ap.add_argument("--stdout", action="store_true",
                    help="只打印公开投影，不写文件")
    args = ap.parse_args()

    detail_out = None
    if args.detail_out:
        detail_out = Path(os.path.expanduser(args.detail_out))
        if any(part.lower().startswith(("public", "dist"))
               for part in detail_out.parts):
            ap.error("--detail-out 不许写进 public/dist 同源根 (明细不出站)")
    state_dir = Path(os.path.expanduser(args.dir))
    data = collect(state_dir, max(0, args.events))
    if detail_out is not None:
        _write_atomic(detail_out,
                      json.dumps(data, ensure_ascii=False, indent=1))
    public = public_projection(data)
    text = json.dumps(public, ensure_ascii=False, indent=1)
    if args.stdout:
        print(text)
        return 0
    out = Path(os.path.expanduser(args.out))
    _write_atomic(out, text)
    c = data["counts"]
    print(json.dumps({"ok": True, "out": str(out), "sources": c["sources"],
                      "errors": c["errors"], "events": data["eventsShown"],
                      "daemonRunning": data["daemon"]["running"],
                      "lastCheckedAt": data["lastCheckedAt"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
