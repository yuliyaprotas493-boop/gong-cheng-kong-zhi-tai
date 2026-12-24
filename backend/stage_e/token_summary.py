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
            "usageKnown": known, "costKnown": None, "src": "modelCalls"}


def _from_receipt(r: dict) -> dict:
    p, q = _int(r.get("promptTokens")), _int(r.get("completionTokens"))
    return {"id": r.get("invocationId") or r.get("spanId"), "prompt": p, "completion": q,
            "usageKnown": p is not None and q is not None, "costKnown": bool(r.get("costKnown")), "src": "receipts"}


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
            rows = conn.execute("SELECT span_id, input_tokens, output_tokens, meta_json FROM spans"
                                " WHERE task_id=? AND seat='stage-e'", (goal_id,)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    out = []
    for sid, i, o, meta in rows:
        try:
            mj = json.loads(meta or "{}")
        except ValueError:
            mj = {}
        known = bool(mj.get("usageKnown"))
        out.append({"id": sid, "prompt": _int(i) if known else None, "completion": _int(o) if known else None,
                    "usageKnown": known, "costKnown": bool(mj.get("costKnown")), "src": "spans"})
    return out


def call_summary(m: dict, gdir=None) -> dict:
    calls = [_from_model_call(c) for c in (m.get("modelCalls") or []) if isinstance(c, dict)]
    receipts = [_from_receipt(r) for r in _read_receipts(gdir)]
    spans = _read_spans(str(m.get("goalId") or ""))
    # Environment calls are written twice to genai_spans: once by the model bridge (random span id) and once as the
    # unified receipt (span id = invocationId). When unified receipts exist, only spans matching a receipt id are
    # receipt records; the bridge duplicates are dropped, and unmatched spans beyond that count are kept as extra calls.
    receipt_ids = {r.get("invocationId") or r.get("spanId") for r in _read_receipts(gdir)} - {None}
    if receipt_ids:
        matched = [sp for sp in spans if sp["id"] in receipt_ids]
        unmatched = [sp for sp in spans if sp["id"] not in receipt_ids]
        spans = matched + unmatched[len(receipt_ids):]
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
    # modelCalls entries without an id that duplicate identified per-call records are not counted twice
    if identified and anonymous and len(anonymous) <= len(identified) and all(a["src"] == "modelCalls" for a in anonymous):
        anon_ids = {a["id"] for a in calls if a["id"]}
        if not anon_ids:
            anonymous = []
    final = identified + anonymous
    n = len(final)
    known = n > 0 and all(c["usageKnown"] for c in final)
    return {"modelCalls": n,
            "promptTokens": sum(c["prompt"] for c in final) if known else None,
            "completionTokens": sum(c["completion"] for c in final) if known else None,
            "usageKnown": known,
            "anyUnknownCost": any(c["costKnown"] is False for c in final),
            "sources": sorted({c["src"] for c in final})}
