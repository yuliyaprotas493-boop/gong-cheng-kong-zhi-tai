#!/usr/bin/env python3
"""实时搜查公开投影 (整改2 出口脱敏): 白名单摘要, 明细默认不出。

realtime_search.collect() 的完整明细含状态目录、daemon 启动
参数/pid、源原始链接、hub、错误原文、事件标题/链接/diff
内容片段, 只许落本地鉴权文件; 同源发布走本投影。未知新
字段默认不带 (白名单), 防上游加字段时自动外泄。
"""
from __future__ import annotations

import re

SCHEMA = "console-realtime-search/v1"

_URL_OR_PATH = re.compile(
    r"://|^[a-zA-Z]:[\\/]|^[/~]|\\|@|[?&=]"
    r"|^[a-z0-9-]+(\.[a-z0-9-]+)+(/|$)")


def _safe_name(value, fallback: str) -> str:
    """公开名: 名字本身是链接/路径时换占位, 不把原始地址带出去。"""
    name = str(value or "").strip()
    if not name or _URL_OR_PATH.search(name):
        return fallback
    return name[:80]


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def public_projection(doc: dict) -> dict:
    """白名单公开投影: 只留状态/计数/时间, 明细字段默认不出。

    不出: stateDir、daemon pid/cmd/logBytes、源 url/rawStatus/
    lastError/hub/latestEventTitle、事件 title/link/diff/sourceUrl、
    errors 原文。名字若本身是链接/路径换占位名。未知新字段
    默认不带 (白名单), 防上游加字段时自动外泄。
    """
    if not isinstance(doc, dict):
        doc = {}
    sources = []
    safe_names = set()
    for i, s in enumerate(doc.get("sources") or []):
        if not isinstance(s, dict):
            continue
        name = _safe_name(s.get("name"), f"监控源{i + 1}")
        safe_names.add(name)
        status = s.get("status") if s.get("status") in (
            "ok", "nochange", "error", "never") else "never"
        sources.append({
            "name": name,
            "type": s.get("type") if s.get("type") in (
                "feed", "page", "unknown") else "unknown",
            "interval": _int(s.get("interval")),
            "status": status,
            "lastCheckedAt": str(s.get("lastCheckedAt") or ""),
            "lastCheckedAgeSec": s.get("lastCheckedAgeSec")
                if isinstance(s.get("lastCheckedAgeSec"), int) else None,
            "items": _int(s.get("items")),
            "fails": _int(s.get("fails")),
            "nextCheckAt": str(s.get("nextCheckAt") or ""),
            "baseline": bool(s.get("baseline")),
            "stale": bool(s.get("stale")),
            "latestEventAt": str(s.get("latestEventAt") or ""),
        })
    events = []
    for ev in doc.get("events") or []:
        if not isinstance(ev, dict):
            continue
        src = _safe_name(ev.get("source"), "")
        events.append({
            "seq": _int(ev.get("seq")),
            "at": str(ev.get("at") or ""),
            "source": src if src in safe_names else "",
            "kind": ev.get("kind") if ev.get("kind") in (
                "new_entry", "page_changed", "hub_push") else "",
            "updated": str(ev.get("updated") or ""),
            "summaryLen": _int(ev.get("summaryLen")),
        })
    counts_in = doc.get("counts") if isinstance(doc.get("counts"), dict) else {}
    daemon_in = doc.get("daemon") if isinstance(doc.get("daemon"), dict) else {}
    return {
        "schema": SCHEMA,
        "redacted": True,
        "generatedAt": str(doc.get("generatedAt") or ""),
        "readAt": str(doc.get("readAt") or ""),
        "daemon": {
            "running": bool(daemon_in.get("running")),
            "startedAt": str(daemon_in.get("startedAt") or ""),
            "logAgeSec": daemon_in.get("logAgeSec")
                if isinstance(daemon_in.get("logAgeSec"), int) else None,
        },
        "seq": _int(doc.get("seq")),
        "pending": _int(doc.get("pending")),
        "counts": {k: _int(counts_in.get(k)) for k in (
            "sources", "ok", "noChange", "errors",
            "newEntries", "pageChanges", "hubPushes")},
        "eventsTotal": _int(doc.get("eventsTotal")),
        "eventsShown": len(events),
        "eventsTruncated": bool(doc.get("eventsTruncated")),
        "lastCheckedAt": str(doc.get("lastCheckedAt") or ""),
        "lastCheckedAgeSec": doc.get("lastCheckedAgeSec")
            if isinstance(doc.get("lastCheckedAgeSec"), int) else None,
        "stale": bool(doc.get("stale")),
        "staleNote": "数据已过期" if doc.get("stale") else "",
        "sources": sources,
        "events": events,
        "errors": [{"source": _safe_name(e.get("source"), "监控源")}
                   for e in (doc.get("errors") or [])
                   if isinstance(e, dict)],
    }


