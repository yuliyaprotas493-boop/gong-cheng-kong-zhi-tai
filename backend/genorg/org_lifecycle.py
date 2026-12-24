"""生成式组织 · 共享板与生命周期：发布事实、最小上下文编译、完成/失败/人工核对、撤销、解散、终止与回收进程、唤醒等待者。"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sys
import time
from pathlib import Path
import os
import signal
import time

try:
    from .org_base import (  # noqa: F401
        BOARD_KINDS,
        CONTRACT,
        LIVE_STATES,
        OrgError,
        TERMINAL_STATES,
        _contains_secret,
        _digest,
        _emit,
        _id,
        _norm_path,
        _str,
        pid_alive,
    )
except ImportError:  # 以顶层模块方式加载（runner / 测试把 genorg 目录加入 sys.path）
    from org_base import (  # noqa: F401
        BOARD_KINDS,
        CONTRACT,
        LIVE_STATES,
        OrgError,
        TERMINAL_STATES,
        _contains_secret,
        _digest,
        _emit,
        _id,
        _norm_path,
        _str,
        pid_alive,
    )


class LifecycleMixin:
    def post(self, sid, kind, text, *, artifact_id=None, path=None, audience=None, refs=None):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] not in LIVE_STATES:
                raise OrgError("station-not-live", state=s["state"])
            if kind not in BOARD_KINDS:
                raise OrgError("invalid-board-kind", kind=kind)
            if not _str(text, 4000):
                raise OrgError("invalid-board-text")
            if _contains_secret({"t": text}):
                raise OrgError("board-contains-secret-shape")
            entry = {"id": f"b{len(doc['board']) + 1}-{doc['seq'] + 1}", "goalId": s["goalId"],
                     "from": sid, "fromKey": s["key"], "kind": kind, "text": text, "at": now,
                     "intentGeneration": s["intentGeneration"]}
            if artifact_id:
                if not _id(artifact_id):
                    raise OrgError("invalid-artifact-id")
                entry["artifactId"] = artifact_id
            if path:
                p = _norm_path(path)
                if kind == "artifact" and not any(p == o or p.startswith(o + "/") for o in s["owns"]):
                    raise OrgError("artifact-outside-ownership", path=p)
                entry["path"] = p
                fp = Path(doc.get("workspaceRoot", ".")) / p
                if fp.is_file():
                    entry["sha256"] = hashlib.sha256(fp.read_bytes()).hexdigest()
            if audience:
                entry["audience"] = list(audience)
            if refs:
                entry["refs"] = list(refs)
            doc["board"].append(entry)
            s["heartbeatAt"] = now
            _emit(doc, events, "board_posted", now, station=sid, boardId=entry["id"], boardKind=kind)
            return {"ok": True, "boardId": entry["id"], "sha256": entry.get("sha256")}
        return self._tx(op)

    def set_workspace_root(self, root):
        def op(doc, events, now):
            doc["workspaceRoot"] = str(Path(root).resolve())
            return {"ok": True}
        return self._tx(op)

    def compile_context(self, sid, budget_bytes=None):
        """为工位编译最小充分上下文：目标信封、本工位职责与属主、直接依赖的
        交付物、指向自己或公开的共享板条目、待接交接包。按字节预算裁剪，
        优先保留交接包、依赖产物、决定与事实。"""
        with self.store.locked():
            doc = self.store.load()
            s = self._station(doc, sid)
            g = doc["goals"][s["goalId"]]
            budget = budget_bytes or doc["limits"]["contextBudgetBytes"]
            deps = set(self._deps(doc, sid))
            related = {r["from"] for r in doc["relations"] if r["to"] == sid} | \
                      {r["to"] for r in doc["relations"] if r["from"] == sid}
            base = {
                "contract": CONTRACT, "station": sid, "key": s["key"], "goalId": s["goalId"],
                "intentGeneration": g["intentGeneration"], "responsibility": s["responsibility"],
                "deliverable": s["deliverable"], "owns": s["owns"], "reads": s["reads"],
                "authoritySeat": s["authoritySeat"], "actions": s["actions"],
                "generation": s["generation"],
                "envelope": {"writeScopes": g["envelope"]["writeScopes"],
                             "forbiddenPaths": g["envelope"]["forbiddenPaths"], "allowPaid": False},
            }
            handoff = [h for h in doc["handoffs"].values() if h["to"] == sid]
            items = []
            for h in handoff:
                items.append((0, {"type": "handoff", "handoffId": h["id"], "from": h["from"],
                                  "completed": h["packet"]["completed"], "remaining": h["packet"]["remaining"],
                                  "unknownCalls": h["packet"]["unknownCalls"], "notes": h["packet"]["notes"]}))
            prio = {"decision": 2, "artifact": 1, "fact": 2, "warning": 2, "question": 3, "progress": 4}
            for p in doc["board"]:
                if p["goalId"] != s["goalId"] or p["from"] == sid:
                    continue
                aud = p.get("audience")
                addressed = aud is None or s["key"] in aud or sid in aud
                if not addressed:
                    continue
                rank = prio.get(p["kind"], 5)
                if p["from"] in deps and p["kind"] == "artifact":
                    rank = 0
                elif p["from"] in related:
                    rank = min(rank, 3)
                items.append((rank, {"type": "board", **{k: p[k] for k in p if k != "goalId"}}))
            items.sort(key=lambda x: (x[0], -x[1].get("at", 0)))
            out = {**base, "items": [], "omitted": 0}
            size = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))
            for _, it in items:
                n = len(json.dumps(it, ensure_ascii=False).encode("utf-8")) + 1
                if size + n > budget:
                    out["omitted"] += 1
                    continue
                out["items"].append(it)
                size += n
            out["bytes"] = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))
            out["digest"] = _digest({k: v for k, v in out.items() if k != "digest"})
            return out

    # ---- completion / failure / retirement
    def complete(self, sid, result=None, artifacts=None):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] != "active":
                raise OrgError("station-not-active", state=s["state"])
            for a in artifacts or []:
                p = _norm_path(a["path"] if isinstance(a, dict) else a)
                if not any(p == o or p.startswith(o + "/") for o in s["owns"]):
                    raise OrgError("artifact-outside-ownership", path=p)
                rec = {"path": p}
                fp = Path(doc.get("workspaceRoot", ".")) / p
                if not fp.is_file():
                    raise OrgError("artifact-missing-on-disk", path=p)
                rec["sha256"] = hashlib.sha256(fp.read_bytes()).hexdigest()
                if isinstance(a, dict) and a.get("artifactId"):
                    rec["artifactId"] = a["artifactId"]
                    doc["board"].append({"id": f"b{len(doc['board']) + 1}-{doc['seq'] + 1}",
                                         "goalId": s["goalId"], "from": sid, "fromKey": s["key"],
                                         "kind": "artifact", "text": str(a.get("summary", p))[:500],
                                         "path": p, "sha256": rec["sha256"], "artifactId": a["artifactId"],
                                         "at": now, "intentGeneration": s["intentGeneration"]})
                s["artifacts"].append(rec)
            self._terminate(doc, events, s, "done", now, "completed")
            s["result"] = str(result or "")[:1000]
            ready = self._wake_waiters(doc, events, now)
            return {"ok": True, "station": sid, "state": "done", "artifacts": s["artifacts"],
                    "releasedOwns": s["owns"], "nowUnblocked": ready}
        return self._tx(op)

    def fail(self, sid, reason, result_known=True):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] not in LIVE_STATES:
                raise OrgError("station-not-live", state=s["state"])
            if not result_known:
                s["state"] = "needs_reconcile"
                s["failure"] = str(reason)[:300]
                _emit(doc, events, "station_needs_reconcile", now, station=sid, reason=str(reason)[:300])
                return {"ok": True, "station": sid, "state": "needs_reconcile"}
            self._terminate(doc, events, s, "failed", now, str(reason)[:300])
            return {"ok": True, "station": sid, "state": "failed", "releasedOwns": s["owns"]}
        return self._tx(op)

    def reconcile(self, sid, outcome, evidence):
        """结果不明工位的人工/宿主核对：outcome ∈ done|failed|retry。
        retry 只在核对证明未产生副作用后允许，回到 proposed 重新激活。"""
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] != "needs_reconcile":
                raise OrgError("station-not-awaiting-reconcile", state=s["state"])
            if not _str(evidence, 500):
                raise OrgError("reconcile-needs-evidence")
            if outcome == "retry":
                s["state"] = "proposed"
                s["pid"] = None
            elif outcome in ("done", "failed"):
                self._terminate(doc, events, s, outcome, now, "reconciled")
            else:
                raise OrgError("invalid-reconcile-outcome")
            _emit(doc, events, "station_reconciled", now, station=sid, outcome=outcome, evidence=evidence[:500])
            self._wake_waiters(doc, events, now)
            return {"ok": True, "station": sid, "state": s["state"]}
        return self._tx(op)

    def retire(self, sid, state="revoked", reason=""):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if state not in ("revoked", "rejected"):
                raise OrgError("invalid-retire-state")
            if s["state"] in TERMINAL_STATES:
                return {"ok": True, "station": sid, "state": s["state"], "unchanged": True}
            killed = self._stop_process(s)
            self._terminate(doc, events, s, state, now, str(reason)[:300], killed=killed)
            return {"ok": True, "station": sid, "state": state, "releasedOwns": s["owns"],
                    "processStopped": killed}
        return self._tx(op)

    def dissolve(self, goal_id, reason="goal-closed"):
        """目标结束：撤销全部未终结工位，组织自然解散，零常驻。"""
        ids = []
        with self.store.locked():
            doc = self.store.load()
            ids = [s["id"] for s in doc["stations"].values()
                   if s["goalId"] == goal_id and s["state"] not in TERMINAL_STATES]
        out = {sid: self.retire(sid, "revoked", reason) for sid in ids}
        return {"ok": all(v.get("ok") for v in out.values()), "retired": sorted(out)}

    def _terminate(self, doc, events, s, state, now, reason, killed=None):
        s["state"] = state
        s["endedAt"] = now
        s["endReason"] = reason
        s["pid"] = None
        _emit(doc, events, "station_" + state, now, station=s["id"], reason=reason,
              releasedOwns=s["owns"], **({"processStopped": killed} if killed is not None else {}))

    def _stop_process(self, s):
        pid = s.get("pid")
        if not pid or not pid_alive(pid, s.get("pidStart")):
            return False
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                return False
        for _ in range(50):
            if not pid_alive(pid, s.get("pidStart")):
                return True
            time.sleep(0.02)
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:
            pass
        return True

    def _wake_waiters(self, doc, events, now):
        ready = []
        for s in doc["stations"].values():
            if s["state"] == "waiting" and not s.get("staleIntent") and not self._unmet(doc, s["id"]):
                choice = self._select_resource(doc, s)
                if choice["ok"]:
                    s["state"] = "proposed"
                    s.pop("waitingFor", None)
                    ready.append(s["id"])
                    _emit(doc, events, "station_unblocked", now, station=s["id"])
        return ready

    # ---- handoff (任务接力)
