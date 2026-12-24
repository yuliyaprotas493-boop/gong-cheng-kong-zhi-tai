"""生成式组织 · 提案准入：把模型/内核生成的工位提案校验为工位（职责、授权信封、属主范围、协作关系），结构由提案决定。"""
from __future__ import annotations


import re
import sys
import os
import time

try:
    from .org_base import (  # noqa: F401
        OrgError,
        RELATIONS,
        REVIEW_ACTIONS,
        TERMINAL_STATES,
        _contains_secret,
        _digest,
        _emit,
        _id,
        _norm_path,
        _overlap,
        formal_permits,
        formal_seat_ids,
    )
except ImportError:  # 以顶层模块方式加载（runner / 测试把 genorg 目录加入 sys.path）
    from org_base import (  # noqa: F401
        OrgError,
        RELATIONS,
        REVIEW_ACTIONS,
        TERMINAL_STATES,
        _contains_secret,
        _digest,
        _emit,
        _id,
        _norm_path,
        _overlap,
        formal_permits,
        formal_seat_ids,
    )


class ProposalMixin:
    def apply_proposal(self, goal_id, proposal, proposer="kernel"):
        def op(doc, events, now):
            g = self._goal(doc, goal_id)
            if not isinstance(proposal, dict):
                raise OrgError("invalid-proposal")
            if proposal.get("intentGeneration", g["intentGeneration"]) != g["intentGeneration"]:
                raise OrgError("stale-intent-generation", current=g["intentGeneration"])
            if _contains_secret(proposal):
                raise OrgError("proposal-contains-secret-shape")
            pid = proposal.get("proposalId") or ("p-" + _digest(proposal)[:12])
            if pid in g["proposals"]:
                return {"ok": True, "proposalId": pid, "duplicate": True,
                        "stations": {s["key"]: sid for sid, s in doc["stations"].items()
                                     if s.get("proposalId") == pid and s["goalId"] == goal_id}}
            stations = proposal.get("stations", [])
            if not isinstance(stations, list):
                raise OrgError("invalid-proposal-stations")
            env = g["envelope"]
            existing_keys = {s["key"]: sid for sid, s in doc["stations"].items()
                             if s["goalId"] == goal_id and s["state"] not in TERMINAL_STATES}
            total = sum(1 for s in doc["stations"].values() if s["goalId"] == goal_id)
            cap = min(doc["limits"]["maxStationsPerGoal"], env["maxStations"] or 10**9)
            if total + len(stations) > cap:
                raise OrgError("station-count-exceeds-envelope", cap=cap, existing=total)

            # 先整体校验，任一不合格则整份提案拒绝（不留半成品组织）
            checked, keys = [], set()
            for spec in stations:
                c = self._check_station_spec(doc, g, spec, existing_keys, pending=stations)
                if c["key"] in keys:
                    raise OrgError("duplicate-station-key", key=c["key"])
                keys.add(c["key"])
                checked.append(c)
            # 同提案内部属主冲突
            for i, a in enumerate(checked):
                for b in checked[i + 1:]:
                    clash = sorted({x for x in a["owns"] for y in b["owns"] if _overlap(x, y)})
                    if clash:
                        raise OrgError("proposal-internal-owner-clash", a=a["key"], b=b["key"], files=clash)
            rels = self._check_relations(proposal.get("relations", []), keys | set(existing_keys))

            created = {}
            for c in checked:
                sid = f"st-{goal_id}-{c['key']}-{len(doc['stations']) + 1}"
                if not sid.isascii():
                    sid = re.sub(r"[^A-Za-z0-9._:-]", "", sid).rstrip("-") + "-" + _digest(c["key"])[:8]
                sid = sid[:80]
                while sid in doc["stations"]:
                    sid += "x"
                doc["stations"][sid] = {
                    "id": sid, "goalId": goal_id, "key": c["key"], "proposalId": pid,
                    "intentGeneration": g["intentGeneration"], "responsibility": c["responsibility"],
                    "authoritySeat": c["authoritySeat"], "actions": c["actions"],
                    "owns": c["owns"], "reads": c["reads"], "capabilities": c["capabilities"],
                    "memoryMb": c["memoryMb"], "reviewOf": c["reviewOf"],
                    "needs": c["needs"], "deliverable": c["deliverable"],
                    "state": "proposed", "createdAt": now, "heartbeatAt": now,
                    "resource": None, "pid": None, "pidStart": None, "generation": 1,
                    "history": [], "artifacts": [], "staleIntent": False,
                }
                created[c["key"]] = sid
            keymap = {**existing_keys, **created}
            for r in rels:
                doc["relations"].append({"goalId": goal_id, "from": keymap[r["from"]],
                                         "to": keymap[r["to"]], "kind": r["kind"],
                                         "note": r.get("note", ""), "at": now})
            g["proposals"].append(pid)
            _emit(doc, events, "proposal_applied", now, goalId=goal_id, proposalId=pid,
                  proposer=proposer, created=created, relations=len(rels),
                  rationale=str(proposal.get("rationale", ""))[:400])
            return {"ok": True, "proposalId": pid, "stations": created}
        return self._tx(op)

    def _check_station_spec(self, doc, g, spec, existing_keys, pending=()):
        if not isinstance(spec, dict):
            raise OrgError("invalid-station-spec")
        env = g["envelope"]
        key = spec.get("key")
        if not _id(key):
            raise OrgError("invalid-station-key", key=key)
        if key in existing_keys:
            raise OrgError("station-key-in-use", key=key)
        if key in formal_seat_ids() or spec.get("formalSeat"):
            raise OrgError("temporary-station-cannot-claim-formal-seat", key=key)
        seat = spec.get("authoritySeat")
        if seat not in env["authoritySeats"]:
            raise OrgError("authority-seat-outside-envelope", key=key, seat=seat)
        actions = spec.get("actions") or []
        if not isinstance(actions, list) or not actions:
            raise OrgError("station-needs-actions", key=key)
        review_of = spec.get("reviewOf")
        for a in actions:
            if a not in env["allowedActions"]:
                raise OrgError("action-outside-envelope", key=key, action=a)
            author = None
            if a in REVIEW_ACTIONS:
                if not review_of:
                    raise OrgError("review-needs-author", key=key, action=a)
                author_station = self._find_key(doc, g["goalId"], review_of)
                author = author_station["authoritySeat"] if author_station else None
                if author is None:
                    for q in pending:
                        if isinstance(q, dict) and q.get("key") == review_of:
                            author = q.get("authoritySeat")
                            author_station = {"owns": [_norm_path(x) for x in q.get("owns", [])]}
                if review_of == key or author is None:
                    raise OrgError("review-author-unknown", key=key, reviewOf=review_of)
            if not formal_permits(seat, a, author_seat=author):
                raise OrgError("formal-seat-does-not-permit", key=key, seat=seat, action=a)
        owns = sorted({_norm_path(p) for p in spec.get("owns", [])})
        reads = sorted({_norm_path(p) for p in spec.get("reads", [])})
        for p in owns:
            if env["writeScopes"] and not any(_overlap(p, s) and (p == s or p.startswith(s + "/"))
                                              for s in env["writeScopes"]):
                raise OrgError("owns-outside-write-scope", key=key, path=p)
            if any(_overlap(p, f) for f in env["forbiddenPaths"]):
                raise OrgError("owns-forbidden-path", key=key, path=p)
            for other in doc["stations"].values():
                if other["state"] in TERMINAL_STATES:
                    continue
                clash = [y for y in other["owns"] if _overlap(p, y)]
                if clash:
                    raise OrgError("file-owner-clash", key=key, withStation=other["id"], files=clash)
        for p in owns:
            if any(a in REVIEW_ACTIONS for a in actions) and review_of:
                author_station = self._find_key(doc, g["goalId"], review_of)
                if author_station and any(_overlap(p, y) for y in author_station["owns"]):
                    raise OrgError("reviewer-cannot-own-author-files", key=key, path=p)
        mem = spec.get("memoryMb", 64)
        if not isinstance(mem, int) or isinstance(mem, bool) or mem <= 0:
            raise OrgError("invalid-memory", key=key)
        needs = spec.get("needs", [])
        if not isinstance(needs, list) or not all(_id(n) for n in needs):
            raise OrgError("invalid-needs", key=key)
        return {"key": key, "responsibility": str(spec.get("responsibility", ""))[:600],
                "authoritySeat": seat, "actions": sorted(set(actions)), "owns": owns,
                "reads": reads, "capabilities": sorted(set(spec.get("capabilities", []))),
                "memoryMb": mem, "reviewOf": review_of, "needs": needs,
                "deliverable": str(spec.get("deliverable", ""))[:300]}

    def _check_relations(self, rels, known):
        if not isinstance(rels, list):
            raise OrgError("invalid-relations")
        out = []
        for r in rels:
            if not isinstance(r, dict) or r.get("kind") not in RELATIONS:
                raise OrgError("invalid-relation", relation=r)
            if r.get("from") not in known or r.get("to") not in known or r["from"] == r["to"]:
                raise OrgError("relation-unknown-station", relation=r)
            out.append(r)
        # depends_on 不得成环
        edges = {}
        for r in out:
            if r["kind"] == "depends_on":
                edges.setdefault(r["from"], set()).add(r["to"])
        def cyc(n, seen):
            for m in edges.get(n, ()):
                if m in seen or cyc(m, seen | {m}):
                    return True
            return False
        for n in edges:
            if cyc(n, {n}):
                raise OrgError("dependency-cycle")
        return out

    # ---- lookups
    def _goal(self, doc, goal_id):
        g = doc["goals"].get(goal_id)
        if not g:
            raise OrgError("unknown-goal", goalId=goal_id)
        return g

    def _station(self, doc, sid):
        s = doc["stations"].get(sid)
        if not s:
            raise OrgError("unknown-station", station=sid)
        return s

    def _find_key(self, doc, goal_id, key):
        for s in doc["stations"].values():
            if s["goalId"] == goal_id and s["key"] == key and s["state"] not in ("rejected",):
                if s["state"] not in TERMINAL_STATES:
                    return s
        for s in doc["stations"].values():
            if s["goalId"] == goal_id and s["key"] == key:
                return s
        return None

    def _deps(self, doc, sid):
        return [r["to"] for r in doc["relations"]
                if r["from"] == sid and r["kind"] == "depends_on"]

    def _unmet(self, doc, sid):
        unmet = []
        for dep in self._deps(doc, sid):
            d = doc["stations"].get(dep)
            if not d or d["state"] != "done":
                # 依赖工位被交接：看接替者是否完成
                succ = [h for h in doc["handoffs"].values()
                        if h["from"] == dep and h["state"] == "accepted"]
                if succ and doc["stations"].get(succ[-1]["to"], {}).get("state") == "done":
                    continue
                unmet.append(dep)
        s = doc["stations"][sid]
        for n in s.get("needs", []):
            if not any(p.get("artifactId") == n and p["goalId"] == s["goalId"] for p in doc["board"]):
                unmet.append("artifact:" + n)
        return unmet

    # ---- activation + resource selection
