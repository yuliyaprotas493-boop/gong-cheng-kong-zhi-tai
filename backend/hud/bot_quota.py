#!/usr/bin/env python3
"""Project observed quota against the authoritative configured BOT roster.

This is a read-only projection, not an execution receipt. The existing
model_resources runtime performs pre-prompt fallback; this module never
writes a new binding or claims a provider has been switched.
"""
import datetime
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "orca"), str(HERE.parent / "collector")]
import model_resources as runtime
import resource_config
import quota_evidence as qe
import bots_map

DATA = pathlib.Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
QUOTA = pathlib.Path(os.environ.get("QUOTA_SRC", DATA / "quota-live.json"))
OUT = DATA / "bot-quota-live.json"


def build_channels(quota, stale_reason=None):
    channels = []
    for c in bots_map.CHANNEL_LEDGER:
        # Static descriptions are historical metadata, never a current login test.
        action = {k: str(v).replace("席位换绑由 bot_quota 自动", "备用来源需核对执行回执")
                  for k, v in c.get("action", {}).items()}
        channels.append({"provider": c["provider"], "label": c["label"],
                         "channelType": c["channelType"], "connector": c.get("connector"),
                         "channelTypeLabel": bots_map.CHANNEL_TYPE_LABELS.get(c["channelType"]),
                         "status": "unchecked", "statusLabel": "未核验", "verifiedAt": None,
                         "statusBasis": "historical_metadata", "action": action})
    return channels


def evaluate(quota, registry, index, *, now=None, error=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stale_reason = qe.freshness(quota, now) or error
    seats, alerts = [], []
    for sid, record in registry["seats"].items():
        routes = []
        for binding in record["bindings"]:
            source = index.get(binding["sourceId"], {})
            provider = source.get("quotaProvider")
            problem = resource_config.binding_problem(binding, index)
            evidence = qe.route_evidence(quota, provider, binding["model"], now)
            if stale_reason:
                evidence = {"status": "stale", "weekRemainPct": None,
                            "limitingRemainPct": None, "windows": []}
            routes.append({"provider": provider, "platform": binding["platform"],
                           "model": binding["model"],
                           **evidence, "routeStatus": problem or (
                               "metered_disabled" if source.get("funding") == "metered" else "configured")})
        primary = routes[0] if routes else None
        status = "stale" if stale_reason else (primary["status"] if primary else "unbound")
        if primary and primary["routeStatus"] != "configured" and not stale_reason:
            status = primary["routeStatus"]
        row = {"seatId": sid, "seat": record["displayName"],
               "configuredProvider": primary["provider"] if primary else None,
               "boundProvider": None,  # no execution receipt in a quota snapshot
               "candidates": [r["provider"] for r in routes if r["provider"]],
               "weekRemainPct": primary["weekRemainPct"] if primary else None,
               "status": status, "routes": routes}
        if not stale_reason and primary and status not in ("quota_ok", "quota_unmapped"):
            nxt = next((r for r in routes[1:] if r["status"] == "quota_ok"
                        and r["routeStatus"] == "configured"
                        and r["provider"] != primary["provider"]), None)
            if nxt:
                row["recommendedProvider"] = nxt["provider"]
                row["status"] = "fallback_candidate"
            alerts.append({"seat": row["seat"], "from": primary["provider"],
                           "to": nxt["provider"] if nxt else None,
                           "reason": f"主通道额度状态：{status}；" +
                           ("已发现额度候选，待原路由核验与发送回执，尚未换绑"
                            if nxt else "无已核实额度候选，需核对"),
                           "status": row["status"]})
        seats.append(row)
    channels = build_channels(quota, stale_reason)
    return {"channelTypeLabels": dict(bots_map.CHANNEL_TYPE_LABELS),
            "channelTypeNotes": dict(bots_map.CHANNEL_TYPE_NOTES),
            "channelStatusLabels": dict(bots_map.CHANNEL_STATUS_LABELS), "channels": channels,
            "schema": "bot-quota/v2", "checkedAt": now.isoformat(),
            "quotaFetchedAt": quota.get("fetched_at"),
            "lowWeekPct": qe.LOW_PCT, "stale": bool(stale_reason),
            "staleReason": stale_reason, "maxQuotaAgeSec": qe.max_age(),
            "quotaAgeSec": qe.age_seconds(quota.get("fetched_at"), now),
            "bindingVerified": False, "seats": seats, "alerts": alerts}


def main():
    quota = qe.read_json(QUOTA)
    error = None
    try:
        _, registry, index, _ = resource_config.snapshot(DATA, runtime)
    except (OSError, ValueError, TypeError, KeyError):
        registry, index, error = {"seats": {}}, {}, "roster_unreadable"
    result = evaluate(quota, registry, index, error=error)
    runtime.atomic_json(OUT, result)
    print(f"wrote {OUT} seats={len(result['seats'])} alerts={len(result['alerts'])} stale={result['stale']}")
    return int(result["stale"])


if __name__ == "__main__":
    sys.exit(main())
