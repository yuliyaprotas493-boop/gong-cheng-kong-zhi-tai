#!/usr/bin/env python3
"""E 阶段第 2 路：生成式组织编排器（Generative Organization Orchestrator）。

设计见 docs/stage-e/track-2-org.md。核心立场：
- 组织不是枚举模板。工位（station）由内核/模型按目标提案生成，名字、职责、
  协作关系、是否需要组织都由提案决定；本模块只做确定性的事实与边界核验。
- 正式席位是授权身份（D 阶段 14 席），临时工位是执行者，必须挂在一个正式
  授权席位之下，动作不得超出该席位与用户授权信封；审查类动作不得自审。
- 空闲不养进程：没有常驻调度线程；过期/失联回收在每次操作时顺带执行，
  也可由宿主显式调用 reap()。完工/撤销/失败即回收工位、释放属主锁与容量槽。
- 账本唯一真相：状态文件 + 追加式事件日志，原子写 + flock，崩溃可恢复；
  结果不明的工位进入 needs_reconcile，不自动重放。

仅用 Python 标准库；不调用任何付费 API。
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import signal
import sys
import time
from pathlib import Path

SCHEMA = "genorg.organization.v1"
CONTRACT = "genorg.org.contract.v1"

_COLLECTOR = Path(__file__).resolve().parent.parent / "collector"
if str(_COLLECTOR) not in sys.path:
    sys.path.insert(0, str(_COLLECTOR))

STATION_STATES = ("proposed", "active", "waiting", "needs_reconcile",
                  "handed_off", "done", "failed", "revoked", "expired", "rejected")
LIVE_STATES = ("active", "waiting", "needs_reconcile")
TERMINAL_STATES = ("handed_off", "done", "failed", "revoked", "expired", "rejected")
REVIEW_ACTIONS = frozenset({"review", "reject", "verify", "compliance"})
RELATIONS = ("depends_on", "reviews", "shares_context", "relays_to")
BOARD_KINDS = ("fact", "artifact", "decision", "question", "progress", "warning")
USER_ONLY_SCOPES = frozenset({"pay", "publish", "external_send", "delete_irreversible",
                              "grant_authority", "deploy", "cross_project_share"})

DEFAULT_LIMITS = {
    "memoryBudgetMb": 6144,       # 8GB 单机：为系统/浏览器/宿主预留约 2GB
    "maxConcurrentStations": 8,   # 同时持有容量槽的工位数上限
    "maxStationsPerGoal": 32,     # 单目标累计工位上限（防制度膨胀）
    "leaseTtlSec": 1800,          # 无心跳超期回收
    "contextBudgetBytes": 3072,   # 与 Context Compiler ≤3KB 注入一致
    "allowPaid": False,           # 额外付费支出 $0
    "boardWindow": 2000,          # 共享板保留条数上限（防膨胀）
    "reportGraceSec": 30,         # 进程退出后留给宿主收取结果的宽限；超期才判结果不明
}

_ID = re.compile(r"^\w[\w.:-]{0,79}$")  # Unicode 字母数字（含中文）与 . _ : -；禁路径分隔符与空白
_SECRET = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{20,})")


class OrgError(Exception):
    """Rejected operation; carries a stable machine reason."""

    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail

    def as_dict(self):
        return {"ok": False, "reason": self.reason, **self.detail}


# ---------------------------------------------------------------- helpers

def _formal_seats():
    """D 阶段正式席位表与权限判定：唯一来源 backend/collector/organization.py。

    按文件路径加载，避免与本模块同名冲突。席位表只读；权限判定优先走其
    生产路径（Rust 单判定），判定核二进制不存在时退回同文件的 Python 原判定
    （矩阵 oracle），不自造权限规则。
    """
    global _FORMAL
    if _FORMAL is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("genorg_formal_organization", _COLLECTOR / "organization.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FORMAL = mod
    return _FORMAL


_FORMAL = None


def formal_permits(seat_id, action, author_seat=None):
    org = _formal_seats()
    if seat_id not in org.SEATS:
        return False
    if os.environ.get("ORG_RUST_CHECK", "").strip() == "0" or not org._console_core_bin().exists():
        return bool(org._permits_python(seat_id, action, author_seat=author_seat))
    return bool(org.permits(seat_id, action, author_seat=author_seat))


def formal_seat_ids():
    return tuple(_formal_seats().SEATS.keys())


def _str(v, limit=400):
    return isinstance(v, str) and bool(v.strip()) and len(v) <= limit


def _id(v):
    return isinstance(v, str) and bool(_ID.match(v))


def _norm_path(p):
    """工作区相对路径规范化；拒绝绝对路径、.. 逃逸、空段与符号特殊写法。"""
    if not _str(p, 300) or p.startswith(("/", "~")) or "\\" in p or "\0" in p:
        raise OrgError("unsafe-path", path=p)
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." for x in parts):
        raise OrgError("unsafe-path", path=p)
    return "/".join(parts)


def _overlap(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _contains_secret(obj):
    return bool(_SECRET.search(json.dumps(obj, ensure_ascii=False)))


def pid_alive(pid, start_token=None):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    if start_token is not None:
        return proc_start_token(pid) == start_token
    return True


def proc_start_token(pid):
    """/proc/<pid>/stat 第 22 字段 starttime：防止 PID 复用误判为存活。"""
    try:
        data = Path(f"/proc/{pid}/stat").read_text()
        return data.rsplit(")", 1)[1].split()[19]
    except Exception:
        return None


def host_memory():
    """返回 (MemTotal MB, MemAvailable MB)；读不到时 None。"""
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0]) // 1024
        return info.get("MemTotal"), info.get("MemAvailable")
    except Exception:
        return None, None


# ---------------------------------------------------------------- store

class _Store:
    def __init__(self, root):
        self.root = Path(root)
        self.state = self.root / "organization-state.json"
        self.events = self.root / "organization-events.jsonl"
        self.lock = self.root / ".organization.lock"

    @contextlib.contextmanager
    def locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def load(self):
        if self.state.is_symlink():
            raise OrgError("unsafe-state-path")
        if not self.state.exists():
            return {"schema": SCHEMA, "revision": 0, "goals": {}, "stations": {},
                    "relations": [], "board": [], "handoffs": {}, "resources": [],
                    "limits": dict(DEFAULT_LIMITS), "seq": 0}
        doc = json.loads(self.state.read_text(encoding="utf-8"))
        if doc.get("schema") != SCHEMA:
            raise OrgError("unsupported-schema", schema=doc.get("schema"))
        return doc

    def save(self, doc, new_events):
        doc["revision"] = int(doc.get("revision", 0)) + 1
        tmp = self.state.with_name(self.state.name + f".tmp{os.getpid()}")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state)
        if new_events:
            with open(self.events, "a", encoding="utf-8") as f:
                for e in new_events:
                    f.write(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())


def _emit(doc, events, kind, now, **fields):
    doc["seq"] = int(doc.get("seq", 0)) + 1
    events.append({"seq": doc["seq"], "at": round(now, 3), "kind": kind, **fields})


# ---------------------------------------------------------------- orchestrator

class GenerativeOrganization:
    """按需生成、调整、交接与回收工位的确定性编排器。

    所有写操作在同一把 flock 下读-改-原子写；返回值为 JSON 可序列化 dict。
    """

    def __init__(self, state_dir, clock=time.time):
        self.store = _Store(state_dir)
        self.clock = clock
        self._grace = None

    # ---- generic transaction
    def _tx(self, fn):
        with self.store.locked():
            doc = self.store.load()
            events = []
            now = self.clock()
            self._reap(doc, events, now)
            try:
                out = fn(doc, events, now)
            except OrgError as exc:
                # 拒绝也要保存顺带回收的结果，但不记录被拒操作本身为成功事件
                self.store.save(doc, events)
                return exc.as_dict()
            self.store.save(doc, events)
            return out

    # ---- limits / resources
    def configure(self, limits=None, resources=None, blocked_pools=None):
        def op(doc, events, now):
            if blocked_pools is not None:
                doc["blockedPools"] = list(blocked_pools)
            if limits:
                for k, v in limits.items():
                    if k not in DEFAULT_LIMITS:
                        raise OrgError("unknown-limit", key=k)
                    if k == "allowPaid":
                        if v is not False:
                            # 付费授权只能由所有者在既有预算机制中给出；本模块不放开
                            raise OrgError("paid-not-authorized-here")
                    elif not isinstance(v, int) or isinstance(v, bool) or v <= 0:
                        raise OrgError("invalid-limit", key=k)
                    doc["limits"][k] = v
            if resources is not None:
                if not isinstance(resources, list):
                    raise OrgError("invalid-resources")
                for r in resources:
                    if not isinstance(r, dict) or not _id(r.get("id")):
                        raise OrgError("invalid-resource")
                doc["resources"] = resources
            _emit(doc, events, "configured", now, limits=doc["limits"])
            return {"ok": True, "limits": doc["limits"], "resources": len(doc["resources"])}
        return self._tx(op)

    # ---- goal envelope (来自用户授权；组织提案不能扩大)
    def open_goal(self, goal_id, intent_generation, envelope):
        def op(doc, events, now):
            if not _id(goal_id) or not isinstance(intent_generation, int) or intent_generation < 1:
                raise OrgError("invalid-goal")
            env = self._check_envelope(envelope)
            g = doc["goals"].get(goal_id)
            if g:
                if intent_generation < g["intentGeneration"]:
                    raise OrgError("stale-intent-generation", current=g["intentGeneration"])
                if intent_generation == g["intentGeneration"]:
                    if g["envelope"] != env:
                        raise OrgError("envelope-change-needs-new-generation")
                    return {"ok": True, "goalId": goal_id, "unchanged": True}
                # 新意图代次：旧代次未终结工位标记 stale，由宿主决定交接或撤销
                for s in doc["stations"].values():
                    if s["goalId"] == goal_id and s["state"] in LIVE_STATES + ("proposed",):
                        s["staleIntent"] = True
                _emit(doc, events, "intent_generation_changed", now, goalId=goal_id,
                      **{"from": g["intentGeneration"], "to": intent_generation})
            doc["goals"][goal_id] = {"goalId": goal_id, "intentGeneration": intent_generation,
                                     "envelope": env, "openedAt": now,
                                     "proposals": (g or {}).get("proposals", [])}
            _emit(doc, events, "goal_opened", now, goalId=goal_id, intentGeneration=intent_generation)
            return {"ok": True, "goalId": goal_id, "intentGeneration": intent_generation}
        return self._tx(op)

    def _check_envelope(self, env):
        if not isinstance(env, dict):
            raise OrgError("invalid-envelope")
        seats = env.get("authoritySeats")
        actions = env.get("allowedActions")
        if not isinstance(seats, list) or not seats or not all(s in formal_seat_ids() for s in seats):
            raise OrgError("envelope-needs-formal-authority-seats")
        if not isinstance(actions, list) or not actions or not all(_str(a, 60) for a in actions):
            raise OrgError("envelope-needs-allowed-actions")
        scopes = env.get("writeScopes", [])
        if not isinstance(scopes, list):
            raise OrgError("invalid-write-scopes")
        out = {
            "authoritySeats": sorted(set(seats)),
            "allowedActions": sorted(set(actions)),
            "writeScopes": sorted({_norm_path(p) for p in scopes}),
            "forbiddenPaths": sorted({_norm_path(p) for p in env.get("forbiddenPaths", [])}),
            "allowedSources": sorted(set(env.get("allowedSources", []))) if env.get("allowedSources") else None,
            "maxStations": env.get("maxStations"),
            "memoryBudgetMb": env.get("memoryBudgetMb"),
            "allowPaid": False,
        }
        for k in ("maxStations", "memoryBudgetMb"):
            if out[k] is not None and (not isinstance(out[k], int) or out[k] <= 0):
                raise OrgError("invalid-envelope", key=k)
        if env.get("allowPaid"):
            raise OrgError("paid-not-authorized-here")
        return out

    # ---- proposal: 模型生成的组织结构（候选），宿主确定性核验后才落地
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
    def activate(self, sid, prefer=None):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] not in ("proposed", "waiting"):
                raise OrgError("station-not-activatable", state=s["state"])
            if s.get("staleIntent"):
                raise OrgError("station-from-stale-intent", station=sid)
            unmet = self._unmet(doc, sid)
            if unmet:
                s["state"] = "waiting"
                s["waitingFor"] = unmet
                _emit(doc, events, "station_waiting", now, station=sid, waitingFor=unmet)
                return {"ok": True, "station": sid, "state": "waiting", "waitingFor": unmet}
            choice = self._select_resource(doc, s, prefer)
            if not choice["ok"]:
                s["state"] = "waiting"
                s["waitingFor"] = [choice["reason"]]
                _emit(doc, events, "station_waiting", now, station=sid, waitingFor=s["waitingFor"])
                return {"ok": True, "station": sid, "state": "waiting", **choice}
            s["state"] = "active"
            s["resource"] = choice["resource"]
            s["startedAt"] = now
            s["heartbeatAt"] = now
            s.pop("waitingFor", None)
            _emit(doc, events, "station_activated", now, station=sid, resource=choice["resource"]["id"],
                  reason=choice["why"])
            return {"ok": True, "station": sid, "state": "active", "resource": choice["resource"],
                    "why": choice["why"]}
        return self._tx(op)

    def _live(self, doc):
        return [s for s in doc["stations"].values() if s["state"] in LIVE_STATES]

    def _select_resource(self, doc, s, prefer=None):
        """面向 8GB 单机与配额约束的资源/模型选择。

        顺序：容量槽 → 内存预算（配置预算与宿主实际可用取小）→ 授权来源、
        付费、配额池、能力匹配 → 代价最低（本地确定性能力优先于模型调用，
        免费优先，内存小优先）。不满足即等待，不降级越权。
        """
        lim = doc["limits"]
        g = doc["goals"][s["goalId"]]
        env = g["envelope"]
        live = [x for x in self._live(doc) if x["id"] != s["id"] and x["state"] != "waiting"]
        if len(live) >= lim["maxConcurrentStations"]:
            return {"ok": False, "reason": "capacity-slots-full", "live": len(live)}
        budget = min(lim["memoryBudgetMb"], env.get("memoryBudgetMb") or 10**9)
        used = sum(x.get("memoryMb", 0) for x in live)
        _, avail = host_memory()
        if used + s["memoryMb"] > budget:
            return {"ok": False, "reason": "memory-budget-exceeded", "usedMb": used, "budgetMb": budget}
        if avail is not None and s["memoryMb"] > max(0, avail - 512):
            return {"ok": False, "reason": "host-memory-low", "availableMb": avail}
        cands, rejected = [], []
        for r in doc["resources"]:
            why = None
            if r.get("status", "ready") != "ready":
                why = "not-ready"
            elif r.get("paid") is True and not (lim["allowPaid"] and env["allowPaid"]):
                why = "paid-not-allowed"
            elif r.get("paid") not in (True, False):
                why = "unknown-cost"
            elif env["allowedSources"] and r.get("sourceId") not in env["allowedSources"] \
                    and r.get("kind") not in ("local-function", "local-process"):
                why = "source-not-authorized"
            elif r.get("quotaPool") and r["quotaPool"] in (doc.get("blockedPools") or []):
                why = "quota-blocked"
            elif r.get("quotaRemaining") is not None and r["quotaRemaining"] <= 0:
                why = "quota-exhausted"
            elif not set(s.get("capabilities", [])) <= set(r.get("capabilities", [])):
                why = "capability-missing"
            elif int(r.get("memoryMb", 0)) > s["memoryMb"] * 4 and r.get("kind") not in ("local-function",):
                why = "resource-too-heavy"
            if why:
                rejected.append({"id": r.get("id"), "reason": why})
            else:
                cands.append(r)
        if not cands:
            return {"ok": False, "reason": "no-authorized-resource", "rejected": rejected}
        local = ("local-function", "local-process")
        def cost(r):
            return (0 if prefer and r["id"] == prefer else 1,
                    0 if r.get("kind") in local else 1,
                    0 if r.get("paid") is False else 1,
                    float(r.get("costMicros", 0)),
                    int(r.get("memoryMb", 0)),
                    r["id"])
        best = sorted(cands, key=cost)[0]
        why = ("local-deterministic" if best.get("kind") in local else "model-route") + \
              f"; candidates={len(cands)}; rejected={len(rejected)}"
        return {"ok": True, "resource": {k: best[k] for k in best if not k.startswith("_")}, "why": why}

    # ---- process binding (真实本地执行者)
    def bind_process(self, sid, pid):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] != "active":
                raise OrgError("station-not-active", state=s["state"])
            if not pid_alive(pid):
                raise OrgError("pid-not-alive", pid=pid)
            s["pid"], s["pidStart"] = pid, proc_start_token(pid)
            s["heartbeatAt"] = now
            _emit(doc, events, "process_bound", now, station=sid, pid=pid)
            return {"ok": True, "station": sid, "pid": pid}
        return self._tx(op)

    def heartbeat(self, sid):
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] not in LIVE_STATES:
                raise OrgError("station-not-live", state=s["state"])
            s["heartbeatAt"] = now
            return {"ok": True}
        return self._tx(op)

    # ---- ownership check used by executors before writing
    def check_write(self, sid, path):
        def op(doc, events, now):
            s = self._station(doc, sid)
            p = _norm_path(path)
            if s["state"] != "active":
                return {"ok": False, "reason": "station-not-active", "state": s["state"]}
            if not any(p == o or p.startswith(o + "/") for o in s["owns"]):
                return {"ok": False, "reason": "not-owner", "path": p, "owns": s["owns"]}
            return {"ok": True, "path": p}
        return self._tx(op)

    # ---- dynamic adjustment
    def adjust(self, sid, changes, reason=""):
        """调整职责、属主、依赖、授权席位；每次调整 generation+1 并留痕。"""
        def op(doc, events, now):
            s = self._station(doc, sid)
            if s["state"] in TERMINAL_STATES:
                raise OrgError("station-terminal", state=s["state"])
            if not isinstance(changes, dict):
                raise OrgError("invalid-changes")
            g = doc["goals"][s["goalId"]]
            before = {k: s.get(k) for k in ("responsibility", "owns", "authoritySeat", "actions",
                                             "capabilities", "memoryMb", "needs")}
            if "owns" in changes:
                new_owns = sorted({_norm_path(p) for p in changes["owns"]})
                env = g["envelope"]
                for p in new_owns:
                    if env["writeScopes"] and not any(p == x or p.startswith(x + "/") for x in env["writeScopes"]):
                        raise OrgError("owns-outside-write-scope", path=p)
                    if any(_overlap(p, f) for f in env["forbiddenPaths"]):
                        raise OrgError("owns-forbidden-path", path=p)
                    for o in doc["stations"].values():
                        if o["id"] == sid or o["state"] in TERMINAL_STATES:
                            continue
                        if any(_overlap(p, y) for y in o["owns"]):
                            raise OrgError("file-owner-clash", withStation=o["id"], path=p)
                s["owns"] = new_owns
            if "authoritySeat" in changes or "actions" in changes:
                seat = changes.get("authoritySeat", s["authoritySeat"])
                actions = changes.get("actions", s["actions"])
                if seat not in g["envelope"]["authoritySeats"]:
                    raise OrgError("authority-seat-outside-envelope", seat=seat)
                for a in actions:
                    if a not in g["envelope"]["allowedActions"]:
                        raise OrgError("action-outside-envelope", action=a)
                    author = None
                    if a in REVIEW_ACTIONS:
                        au = self._find_key(doc, s["goalId"], s.get("reviewOf"))
                        author = au["authoritySeat"] if au else None
                    if not formal_permits(seat, a, author_seat=author):
                        raise OrgError("formal-seat-does-not-permit", seat=seat, action=a)
                s["authoritySeat"], s["actions"] = seat, sorted(set(actions))
            for k in ("responsibility", "capabilities", "memoryMb", "needs"):
                if k in changes:
                    s[k] = changes[k]
            if "addDependsOn" in changes:
                for key in changes["addDependsOn"]:
                    dep = self._find_key(doc, s["goalId"], key)
                    if not dep or dep["id"] == sid:
                        raise OrgError("relation-unknown-station", key=key)
                    doc["relations"].append({"goalId": s["goalId"], "from": sid, "to": dep["id"],
                                             "kind": "depends_on", "note": "adjust", "at": now})
                rels = [{"from": r["from"], "to": r["to"], "kind": r["kind"]} for r in doc["relations"]]
                try:
                    self._check_relations([r for r in rels if r["kind"] in RELATIONS],
                                          set(doc["stations"]))
                except OrgError:
                    raise
            s["generation"] += 1
            s["history"].append({"at": now, "generation": s["generation"], "before": before,
                                 "reason": str(reason)[:300]})
            s["history"] = s["history"][-20:]
            _emit(doc, events, "station_adjusted", now, station=sid, generation=s["generation"],
                  changes=sorted(changes), reason=str(reason)[:300])
            return {"ok": True, "station": sid, "generation": s["generation"]}
        return self._tx(op)

    def resize(self, goal_id, add=None, remove=None, reason=""):
        """扩缩容：add 为新工位提案片段；remove 为工位 id 列表（撤销并回收）。"""
        added = {}
        if add:
            r = self.apply_proposal(goal_id, {"proposalId": "resize-" + _digest([add, time.time_ns()])[:10],
                                              "stations": add, "rationale": reason})
            if not r["ok"]:
                return r
            added = r["stations"]
        removed = {}
        for sid in remove or []:
            removed[sid] = self.retire(sid, "revoked", reason or "resize-down")
        return {"ok": all(v.get("ok") for v in removed.values()), "added": added, "removed": removed}

    # ---- shared board + context compilation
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
    def offer_handoff(self, from_sid, to_sid, packet):
        def op(doc, events, now):
            a, b = self._station(doc, from_sid), self._station(doc, to_sid)
            if a["goalId"] != b["goalId"]:
                raise OrgError("handoff-across-goals")
            if a["state"] not in LIVE_STATES:
                raise OrgError("handoff-source-not-live", state=a["state"])
            if b["state"] in TERMINAL_STATES:
                raise OrgError("handoff-target-terminal", state=b["state"])
            if not isinstance(packet, dict):
                raise OrgError("invalid-handoff-packet")
            if _contains_secret(packet):
                raise OrgError("handoff-contains-secret-shape")
            g = doc["goals"][a["goalId"]]
            if packet.get("intentGeneration", g["intentGeneration"]) != g["intentGeneration"]:
                raise OrgError("stale-intent-generation", current=g["intentGeneration"])
            completed = []
            for c in packet.get("completed", []):
                p = _norm_path(c["path"] if isinstance(c, dict) else c)
                rec = {"path": p}
                fp = Path(doc.get("workspaceRoot", ".")) / p
                if fp.is_file():
                    rec["sha256"] = hashlib.sha256(fp.read_bytes()).hexdigest()
                    if isinstance(c, dict) and c.get("sha256") and c["sha256"] != rec["sha256"]:
                        raise OrgError("handoff-artifact-digest-mismatch", path=p)
                elif isinstance(c, dict) and c.get("required", True):
                    raise OrgError("handoff-artifact-missing", path=p)
                completed.append(rec)
            # 接替者必须有权承担来源工位的动作（在同一信封内）
            for act in a["actions"]:
                if act not in b["actions"] and act not in g["envelope"]["allowedActions"]:
                    raise OrgError("successor-lacks-action", action=act)
            hid = f"h-{from_sid}-{to_sid}-{len(doc['handoffs']) + 1}"
            doc["handoffs"][hid] = {
                "id": hid, "goalId": a["goalId"], "from": from_sid, "to": to_sid, "state": "offered",
                "offeredAt": now,
                "packet": {"contract": "genorg.handoff.v1", "intentGeneration": g["intentGeneration"],
                           "completed": completed, "remaining": list(packet.get("remaining", [])),
                           "unknownCalls": list(packet.get("unknownCalls", [])),
                           "notes": str(packet.get("notes", ""))[:1000],
                           "transferOwns": bool(packet.get("transferOwns", True))},
            }
            a["pendingHandoff"] = hid
            _emit(doc, events, "handoff_offered", now, handoffId=hid, **{"from": from_sid, "to": to_sid})
            return {"ok": True, "handoffId": hid}
        return self._tx(op)

    def accept_handoff(self, hid, by_sid):
        """接替者确认接手：属主锁原子转移，来源工位终结为 handed_off。
        未知调用随包传递，接替者不得重放。"""
        def op(doc, events, now):
            h = doc["handoffs"].get(hid)
            if not h:
                raise OrgError("unknown-handoff")
            if h["state"] != "offered":
                raise OrgError("handoff-not-open", state=h["state"])
            if by_sid != h["to"]:
                raise OrgError("handoff-acceptor-mismatch")
            a, b = self._station(doc, h["from"]), self._station(doc, h["to"])
            if h["packet"]["transferOwns"]:
                for p in a["owns"]:
                    for o in doc["stations"].values():
                        if o["id"] in (a["id"], b["id"]) or o["state"] in TERMINAL_STATES \
:
                            continue
                        if any(_overlap(p, y) for y in o["owns"]):
                            raise OrgError("file-owner-clash", withStation=o["id"], path=p)
                b["owns"] = sorted(set(b["owns"]) | set(a["owns"]))
            # 依赖改接到接替者
            for r in doc["relations"]:
                if r["to"] == a["id"] and r["kind"] == "depends_on":
                    r["to"] = b["id"]
            killed = self._stop_process(a)
            self._terminate(doc, events, a, "handed_off", now, "handoff:" + hid, killed=killed)
            a["successor"] = b["id"]
            h["state"], h["acceptedAt"] = "accepted", now
            b["inheritedFrom"] = a["id"]
            _emit(doc, events, "handoff_accepted", now, handoffId=hid, **{"from": a["id"], "to": b["id"]},
                  transferredOwns=b["owns"])
            return {"ok": True, "handoffId": hid, "successor": b["id"], "owns": b["owns"],
                    "unknownCalls": h["packet"]["unknownCalls"], "state": b["state"]}
        return self._tx(op)

    # ---- reaping: 过期租约、进程死亡、空闲
    def reap(self, force_dead=False):
        """显式回收。force_dead=True 时，已退出且未报告的进程立即判为结果不明
        （宿主已确认不会再补交结果，例如驱动收取结果之后）。"""
        self._grace = 0 if force_dead else None
        try:
            return self._reap_tx()
        finally:
            self._grace = None

    def _reap_tx(self):
        def op(doc, events, now):
            return {"ok": True, "reaped": events and [e for e in events if e["kind"].startswith("station_")] or []}
        return self._tx(op)

    def _reap(self, doc, events, now):
        ttl = doc["limits"]["leaseTtlSec"]
        grace = doc["limits"].get("reportGraceSec", 30) if self._grace is None else self._grace
        for s in doc["stations"].values():
            if s["state"] not in ("active",):
                continue
            if s.get("pid") and not pid_alive(s["pid"], s.get("pidStart")):
                # 进程已退出但没有 complete/fail。宿主可能正在收取结果，先记
                # 退出时刻；超过宽限仍无报告才判结果不明，不重放、锁保留待核对。
                if s.get("exitedSeenAt") is None:
                    s["exitedSeenAt"] = now
                    if grace > 0:
                        continue
                if now - float(s["exitedSeenAt"]) < grace:
                    continue
                s["state"] = "needs_reconcile"
                s["pid"] = None
                _emit(doc, events, "station_needs_reconcile", now, station=s["id"], reason="process-exited-without-report")
                continue
            if now - float(s.get("heartbeatAt") or 0) > ttl:
                killed = self._stop_process(s)
                self._terminate(doc, events, s, "expired", now, "lease-expired", killed=killed)
        # 共享板防膨胀
        win = doc["limits"]["boardWindow"]
        if len(doc["board"]) > win:
            doc["board"] = doc["board"][-win:]

    # ---- projection for frontend / continuity (只读)
    def snapshot(self, goal_id=None):
        with self.store.locked():
            doc = self.store.load()
            stations = [s for s in doc["stations"].values() if goal_id is None or s["goalId"] == goal_id]
            live = [s for s in stations if s["state"] in LIVE_STATES]
            return {
                "contract": CONTRACT, "revision": doc["revision"],
                "goals": {k: {"intentGeneration": v["intentGeneration"], "envelope": v["envelope"]}
                          for k, v in doc["goals"].items() if goal_id is None or k == goal_id},
                "stations": [{k: s.get(k) for k in (
                    "id", "goalId", "key", "responsibility", "authoritySeat", "actions", "owns",
                    "state", "resource", "pid", "generation", "waitingFor", "successor",
                    "inheritedFrom", "staleIntent", "artifacts", "deliverable")} for s in stations],
                "relations": [r for r in doc["relations"] if goal_id is None or r["goalId"] == goal_id],
                "handoffs": list(doc["handoffs"].values()),
                "board": [p for p in doc["board"] if goal_id is None or p["goalId"] == goal_id][-200:],
                "resources": {"liveStations": len(live),
                              "liveProcesses": sum(1 for s in live if s.get("pid")),
                              "memoryReservedMb": sum(s.get("memoryMb", 0) for s in live
                                                      if s["state"] != "waiting"),
                              "limits": doc["limits"], "hostMemoryMb": dict(zip(("total", "available"), host_memory()))},
            }
