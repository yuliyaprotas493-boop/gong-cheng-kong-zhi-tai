"""Goal-level model-call / token summary rebuilt from existing per-call receipts.

Sources, de-duplicated by call id (invocationId or spanId):
- meta.json modelCalls: flat (promptTokens/completionTokens/usageKnown) or nested (usage: {prompt_tokens, ...})
- <goal dir>/unified-receipts.jsonl per-call records (d_receipts)
- genai_spans rows for the goal (task_id = goalId, seat = stage-e), read-only
Token totals are None (unknown) when any counted call lacks known usage; they are never guessed as 0.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

RECEIPTS = "unified-receipts.jsonl"
NOT_REAL_OUTCOMES = {"rejected", "blocked", "refused", "denied", "budget_exceeded_pre_call",
                     "pre_call_rejected", "authority_blocked"}
NON_MODEL_KINDS = {"miniswe_sandbox_run", "sandbox_run"}


def _not_real(rec: dict) -> bool:
    """True for records of calls rejected/blocked before or without an upstream model invocation."""
    outcome = str(rec.get("outcome") or "").lower()
    if outcome in NOT_REAL_OUTCOMES or outcome.startswith(("rejected", "blocked", "denied", "refused")):
        return True
    if str(rec.get("kind") or "") in NON_MODEL_KINDS:
        return True
    if rec.get("modelCallMade") is False or rec.get("authorization") == "denied":
        return True
    if str(rec.get("invocationId") or rec.get("spanId") or "").endswith("-denied"):
        return True
    status = rec.get("status") or rec.get("httpStatus")
    return status in (403, "403") and not rec.get("usage")


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _from_model_call(c: dict) -> dict:
    usage = c.get("usage") if isinstance(c.get("usage"), dict) else None
    if "promptTokens" in c or "completionTokens" in c or "usageKnown" in c:
        known = bool(c.get("usageKnown", True))
        p, q = _int(c.get("promptTokens")), _int(c.get("completionTokens"))
    elif usage is not None:
        p, q = _int(usage.get("prompt_tokens")), _int(usage.get("completion_tokens"))
        known = True
    else:
        p = q = None
        known = False
    known = known and p is not None and q is not None
    ledger = c.get("ledger") if isinstance(c.get("ledger"), dict) else {}
    return {"id": c.get("invocationId") or c.get("spanId") or ledger.get("spanId"), "prompt": p, "completion": q,
            "usageKnown": known, "costKnown": None, "src": "modelCalls", "rejected": _not_real(c)}


def _from_receipt(r: dict) -> dict:
    p, q = _int(r.get("promptTokens")), _int(r.get("completionTokens"))
    return {"id": r.get("invocationId") or r.get("spanId"), "prompt": p, "completion": q,
            "usageKnown": p is not None and q is not None, "costKnown": bool(r.get("costKnown")), "src": "receipts",
            "rejected": _not_real(r), "at": r.get("at")}


def _read_receipts(gdir) -> list[dict]:
    if not gdir:
        return []
    out = []
    try:
        for line in (Path(gdir) / RECEIPTS).read_text("utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and not r.get("_corrupt"):
                out.append(r)
    except OSError:
        pass
    return out


def _read_spans(goal_id: str) -> list[dict]:
    from .ledger import db_path
    db = db_path()
    if not goal_id or not db.is_file():
        return []  # never create the ledger DB from a read
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("SELECT span_id, input_tokens, output_tokens, meta_json, outcome, created_at_utc FROM spans"
                                " WHERE task_id=? AND seat='stage-e'", (goal_id,)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    out = []
    for sid, i, o, meta, outcome, created in rows:
        try:
            mj = json.loads(meta or "{}")
        except ValueError:
            mj = {}
        known = bool(mj.get("usageKnown"))
        rejected = _not_real({**mj, "outcome": outcome, "spanId": sid})
        # bridge/env_llm span: written by ledger.record_model_call (has "attempt", not a unified receipt)
        bridge = "attempt" in mj and not mj.get("unifiedReceipt")
        out.append({"id": sid, "prompt": _int(i) if known else None, "completion": _int(o) if known else None,
                    "usageKnown": known, "costKnown": bool(mj.get("costKnown")), "src": "spans",
                    "rejected": rejected, "bridge": bridge, "kind": mj.get("kind"), "created": created})
    return out


def call_summary(m: dict, gdir=None) -> dict:
    calls = [_from_model_call(c) for c in (m.get("modelCalls") or []) if isinstance(c, dict)]
    receipts = [_from_receipt(r) for r in _read_receipts(gdir)]
    spans = _read_spans(str(m.get("goalId") or ""))
    receipt_ids_real = {r["id"] for r in receipts if r["id"] and not r["rejected"]}
    spans = _drop_bridge_mirrors(spans, receipts)
    merged: dict[str, dict] = {}
    anonymous: list[dict] = []
    for rec in calls + receipts + spans:
        if rec["id"]:
            cur = merged.get(rec["id"])
            if cur is None:
                merged[rec["id"]] = dict(rec)
            else:  # fill unknown usage from another record of the same call
                if not cur["usageKnown"] and rec["usageKnown"]:
                    cur.update(prompt=rec["prompt"], completion=rec["completion"], usageKnown=True)
                if rec["costKnown"] is not None:
                    cur["costKnown"] = rec["costKnown"] if cur["costKnown"] is None else (cur["costKnown"] and rec["costKnown"])
        else:
            anonymous.append(rec)
    identified = list(merged.values())
    # Anonymous records (no id) carry no evidence of being a mirror, so they are never dropped.
    final = [c for c in identified + anonymous if not c.get("rejected")]
    rejected = len(identified) + len(anonymous) - len(final)
    n = len(final)
    known = n > 0 and all(c["usageKnown"] for c in final)
    return {"modelCalls": n,
            "promptTokens": sum(c["prompt"] for c in final) if known else None,
            "completionTokens": sum(c["completion"] for c in final) if known else None,
            "usageKnown": known,
            "anyUnknownCost": any(c["costKnown"] is False for c in final),
            "sources": sorted({c["src"] for c in final}), "rejectedExcluded": rejected}


def _ts(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def _drop_bridge_mirrors(spans: list[dict], receipts: list[dict]) -> list[dict]:
    """Environment calls are written twice to genai_spans: a bridge span (meta.attempt, random id) and the unified
    receipt span (id = invocationId). A bridge span is dropped only when it pairs one-to-one with a receipt span of the
    same kind and tokens within 2 seconds. Unpaired bridge spans are distinct real calls and are kept."""
    receipt_ids = {r["id"] for r in receipts if r["id"]}
    receipt_spans = [sp for sp in spans if sp["id"] in receipt_ids]
    if not receipt_spans:
        return spans
    used = set()
    keep = []
    for sp in spans:
        if sp["id"] in receipt_ids or not sp.get("bridge") or sp.get("rejected"):
            keep.append(sp)
            continue
        t = _ts(sp.get("created"))
        best = None
        for i, rs in enumerate(receipt_spans):
            if i in used or rs.get("kind") != sp.get("kind"):
                continue
            if (rs["prompt"], rs["completion"]) != (sp["prompt"], sp["completion"]):
                continue
            rt = _ts(rs.get("created"))
            if t is None or rt is None or abs(rt - t) > 2.0:
                continue
            if best is None or abs(rt - t) < best[0]:
                best = (abs(rt - t), i)
        if best is None:
            keep.append(sp)
        else:
            used.add(best[1])
    return keep
