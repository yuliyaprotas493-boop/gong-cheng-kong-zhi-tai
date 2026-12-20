#!/usr/bin/env python3
"""增量补丁：L1误红逃生口 / 规则静默丢失检测 / 黑板事件唤醒 / 减法闸门噪声界。"""
from __future__ import annotations

import collections
import contextlib
import dataclasses
import fnmatch
import hashlib
import json
import math
import os
import pathlib
import re
import select
import socket
import sys
import tempfile
import threading
import time
import unittest
from typing import Any

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canon(obj: dict[str, Any]) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@contextlib.contextmanager
def _file_lock(lock_path: pathlib.Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lf:
        if fcntl is not None:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


# ---------------- 1. L1 误红逃生口（跨席/限时/绑diff/哈希链防篡改） ----------------
NON_WAIVABLE = frozenset({
    "syntax", "root_cap", "sha_integrity", "rule_coverage", "waiver_audit"
})


@dataclasses.dataclass
class Waiver:
    waiver_id: str
    check_id: str
    scope_path: str
    diff_sha: str
    reason: str
    requested_by: str
    approved_by: str
    ticket: str
    created_at: float
    expires_at: float
    status: str = "active"


class WaiverManager:
    MAX_TTL_SEC = 86400
    MAX_ACTIVE = 3

    def __init__(self, ledger_path: pathlib.Path):
        self.ledger_path = pathlib.Path(ledger_path)
        self.lock_path = self.ledger_path.with_suffix(".lock")

    def _load_locked(self) -> tuple[dict[str, Waiver], str, bool]:
        if not self.ledger_path.exists():
            return {}, "0" * 64, False
        waivers: dict[str, Waiver] = {}
        prev = "0" * 64
        try:
            for line in self.ledger_path.read_text("utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                entry_sha = rec.pop("entry_sha", None)
                if rec.get("prev_sha") != prev or entry_sha != _sha256(_canon(rec)):
                    return {}, prev, True
                prev = entry_sha
                act = rec.get("action")
                if act == "grant":
                    w = rec["waiver"]
                    waivers[w["waiver_id"]] = Waiver(**w)
                elif act == "revoke" and rec.get("waiver_id") in waivers:
                    waivers[rec["waiver_id"]].status = "revoked"
                else:
                    return {}, prev, True
        except Exception:
            return {}, prev, True
        return waivers, prev, False

    def _append_locked(self, body: dict[str, Any], prev: str) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {**body, "prev_sha": prev}
        rec = {**payload, "entry_sha": _sha256(_canon(payload))}
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def grant(
        self,
        *,
        waiver_id: str,
        check_id: str,
        scope_path: str,
        diff_sha: str,
        reason: str,
        requested_by: str,
        approved_by: str,
        ticket: str,
        ttl_sec: int,
        now: float | None = None,
    ) -> Waiver:
        ts = time.time() if now is None else now
        if check_id in NON_WAIVABLE or check_id.startswith("integrity."):
            raise ValueError(f"non-waivable check: {check_id}")
        if requested_by == approved_by:
            raise ValueError("self-waive forbidden")
        if not (0 < ttl_sec <= self.MAX_TTL_SEC):
            raise ValueError("ttl_sec must be in (0, 86400]")
        if not all(s.strip() for s in (reason, ticket, scope_path)) or len(diff_sha) < 8:
            raise ValueError("missing reason/ticket/scope_path/diff_sha")
        with _file_lock(self.lock_path):
            waivers, prev, corrupt = self._load_locked()
            if corrupt:
                raise RuntimeError("waiver_audit_corrupt")
            if waiver_id in waivers:
                raise ValueError(f"duplicate waiver_id: {waiver_id}")
            active = [w for w in waivers.values() if w.status == "active" and ts < w.expires_at]
            if len(active) >= self.MAX_ACTIVE:
                raise ValueError(f"active waiver cap reached ({self.MAX_ACTIVE})")
            w = Waiver(waiver_id, check_id, scope_path, diff_sha, reason.strip(),
                       requested_by, approved_by, ticket.strip(), ts, ts + ttl_sec, "active")
            self._append_locked({"action": "grant", "waiver": dataclasses.asdict(w)}, prev)
            return w

    def revoke(self, waiver_id: str, by: str, reason: str, now: float | None = None) -> None:
        ts = time.time() if now is None else now
        with _file_lock(self.lock_path):
            waivers, prev, corrupt = self._load_locked()
            if corrupt:
                raise RuntimeError("waiver_audit_corrupt")
            if waiver_id not in waivers:
                raise KeyError(waiver_id)
            self._append_locked({"action": "revoke", "waiver_id": waiver_id,
                                 "by": by, "reason": reason, "ts": ts}, prev)

    def evaluate_gate(
        self, checks: list[dict[str, Any]], diff_sha: str, now: float | None = None
    ) -> dict[str, Any]:
        ts = time.time() if now is None else now
        with _file_lock(self.lock_path):
            waivers, _, corrupt = self._load_locked()
        if corrupt:
            return {"status": "RED", "allow_next": False,
                    "blocked": [{"check_id": "waiver_audit", "msg": "ledger tampered"}],
                    "waived": [], "expired_waivers": []}
        expired = [w.waiver_id for w in waivers.values() if w.status == "active" and ts >= w.expires_at]
        blocked, waived = [], []
        for c in checks:
            if c.get("ok"):
                continue
            cid, path = c["check_id"], c.get("path", "")
            if cid in NON_WAIVABLE or cid.startswith("integrity."):
                blocked.append(c)
                continue
            hit = next(
                (w for w in waivers.values()
                 if w.status == "active" and ts < w.expires_at and w.check_id == cid
                 and w.diff_sha == diff_sha and fnmatch.fnmatch(path, w.scope_path)),
                None,
            )
            if hit:
                waived.append({**c, "waiver_id": hit.waiver_id})
            else:
                blocked.append(c)
        status = "RED" if blocked else ("PASS_WITH_WAIVER" if waived else "GREEN")
        return {"status": status, "allow_next": not blocked,
                "blocked": blocked, "waived": waived, "expired_waivers": expired}


# ---------------- 2. 规则静默丢失检测（编译期全覆盖 + 注入期显式清单） ----------------
def _norm_lines(text: str, ignore_prefixes: tuple[str, ...] = ()) -> list[str]:
    out = []
    for ln in text.splitlines():
        s = re.sub(r"\s+", " ", ln.strip())
        if not s or re.fullmatch(r"-{3,}", s):
            continue
        if ignore_prefixes and s.startswith(ignore_prefixes):
            continue
        out.append(s)
    return out


def verify_rule_coverage(
    archive_text: str,
    rules: list[dict[str, Any]],
    *,
    expected_p0_ids: set[str] | None = None,
    ignore_prefixes: tuple[str, ...] = (),
) -> dict[str, Any]:
    raw_lines = archive_text.splitlines()
    arch_cnt = collections.Counter(_norm_lines(archive_text, ignore_prefixes))
    rule_lines: list[str] = []
    seen_ids: set[str] = set()
    dup_ids, bad_sha, bad_span = [], [], []
    p0_ids: set[str] = set()
    for r in rules:
        rid, txt = r["id"], r["text"]
        if rid in seen_ids:
            dup_ids.append(rid)
        seen_ids.add(rid)
        if r.get("priority") == "P0":
            p0_ids.add(rid)
        if "sha256" in r and r["sha256"] != _sha256(txt):
            bad_sha.append(rid)
        if "span" in r:
            s, e = r["span"]
            if not (1 <= s <= e <= len(raw_lines)):
                bad_span.append(rid)
            else:
                slice_txt = "\n".join(raw_lines[s - 1:e]).strip()
                if slice_txt != txt.strip():
                    bad_span.append(rid)
        rule_lines.extend(_norm_lines(txt, ignore_prefixes))
    missing = arch_cnt - collections.Counter(rule_lines)
    miss_n = sum(missing.values())
    total = sum(arch_cnt.values())
    missing_p0 = sorted((expected_p0_ids or set()) - p0_ids)
    ok = (miss_n == 0 and not dup_ids and not bad_sha and not bad_span and not missing_p0)
    return {
        "ok": ok,
        "coverage": 1.0 if total == 0 else round((total - miss_n) / total, 6),
        "missing_count": miss_n,
        "missing_sample": list(missing.keys())[:10],
        "dup_ids": dup_ids,
        "bad_sha": bad_sha,
        "bad_span": bad_span,
        "missing_p0": missing_p0,
        "rule_count": len(rules),
    }


def audit_injection(
    rules: list[dict[str, Any]], seat: str, target_file: str, budget_bytes: int = 3072
) -> dict[str, Any]:
    def _match(r: dict[str, Any]) -> tuple[bool, bool]:
        sh = seat in r.get("seats", [])
        fh = any(
            fnmatch.fnmatch(target_file, p) or (p.endswith("/") and target_file.startswith(p))
            for p in r.get("files", [])
        )
        return sh, fh

    ranked = []
    any_hit = False
    for r in rules:
        sh, fh = _match(r)
        any_hit = any_hit or sh or fh
        is_p0 = r.get("priority") == "P0"
        score = (2 if sh else 0) + (1 if fh else 0)
        if is_p0 or score > 0:
            ranked.append((0 if is_p0 else 1, -score, r["id"], r))
    ranked.sort()

    chunks: list[str] = []
    inc, om_p0, om_other = [], [], []
    used = 0
    for _, _, rid, r in ranked:
        txt = r["text"].strip()
        extra = len(txt.encode("utf-8")) + (2 if chunks else 0)
        if used + extra <= budget_bytes:
            chunks.append(txt)
            inc.append(rid)
            used += extra
        elif r.get("priority") == "P0":
            om_p0.append(rid)
        else:
            om_other.append(rid)
    ok = not om_p0
    return {
        "ok": ok,
        "error": None if ok else "p0_budget_overflow",
        "bytes_used": used,
        "budget_bytes": budget_bytes,
        "included_ids": inc,
        "omitted_p0": om_p0,
        "omitted_count": len(om_p0) + len(om_other),
        "fallback_used": not any(seat in r.get("seats", []) for r in rules),  # 本地整改: 未知席即兜底
        "payload": "\n\n".join(chunks),
    }


# ---------------- 3. 黑板事件唤醒总线（单写锁 + UDP门铃零token阻塞） ----------------
ALLOWED_TOPICS = frozenset({
    "task.claimed", "task.done", "task.blocked",
    "gate.red", "gate.green", "waiver.granted", "monitor.stall",
})


@dataclasses.dataclass
class Subscriber:
    sub_id: str
    sock: socket.socket


class BlackboardBus:
    MAX_PAYLOAD_BYTES = 4096

    def __init__(self, root: pathlib.Path):
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.events_path = self.root / "events.jsonl"
        self.subs_path = self.root / "subs.json"
        self.cursors_path = self.root / "cursors.json"
        self.lock_path = self.root / "bus.lock"

    def _read_json(self, path: pathlib.Path) -> dict[str, Any]:
        return json.loads(path.read_text("utf-8")) if path.exists() else {}

    def subscribe(self, sub_id: str, host: str = "127.0.0.1") -> Subscriber:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind((host, 0))
        sock.setblocking(False)
        port = sock.getsockname()[1]
        with _file_lock(self.lock_path):
            subs = self._read_json(self.subs_path)
            subs[sub_id] = [host, port]
            _atomic_write_json(self.subs_path, subs)
        return Subscriber(sub_id, sock)

    def unsubscribe(self, sub: Subscriber) -> None:
        sub.sock.close()
        with _file_lock(self.lock_path):
            subs = self._read_json(self.subs_path)
            subs.pop(sub.sub_id, None)
            _atomic_write_json(self.subs_path, subs)

    def publish(
        self, *, event_id: str, topic: str, actor: str,
        task_id: str, payload: dict[str, Any], ts: float | None = None,
    ) -> dict[str, Any]:
        if topic not in ALLOWED_TOPICS:
            raise ValueError(f"invalid topic: {topic}")
        raw_p = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(raw_p) > self.MAX_PAYLOAD_BYTES:
            raise ValueError("payload exceeds 4096B")
        with _file_lock(self.lock_path):
            last_seq = 0
            seen: dict[str, int] = {}
            if self.events_path.exists():
                for ln in self.events_path.read_text("utf-8").splitlines():
                    if not ln.strip():
                        continue
                    ev = json.loads(ln)
                    last_seq = max(last_seq, ev["seq"])
                    seen[ev["event_id"]] = ev["seq"]
            if event_id in seen:
                return {"status": "duplicate", "event_id": event_id, "seq": seen[event_id]}
            seq = last_seq + 1
            ev = {
                "event_id": event_id, "seq": seq,
                "ts": time.time() if ts is None else ts,
                "topic": topic, "actor": actor,
                "task_id": task_id, "payload": payload,
            }
            with open(self.events_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            subs = self._read_json(self.subs_path)
        notified = 0
        msg = f"WAKE:{seq}".encode("ascii")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            for addr in subs.values():
                try:
                    tx.sendto(msg, (addr[0], int(addr[1])))
                    notified += 1
                except OSError:
                    pass
        return {"status": "published", "seq": seq, "notified": notified}

    def read_since(self, cursor: int) -> list[dict[str, Any]]:
        if not self.events_path.exists():
            return []
        with _file_lock(self.lock_path):
            out = []
            for ln in self.events_path.read_text("utf-8").splitlines():
                if not ln.strip():
                    continue
                ev = json.loads(ln)
                if ev["seq"] > cursor:
                    out.append(ev)
            return out

    def get_cursor(self, sub_id: str) -> int:
        with _file_lock(self.lock_path):
            return int(self._read_json(self.cursors_path).get(sub_id, 0))

    def ack(self, sub_id: str, seq: int) -> None:
        with _file_lock(self.lock_path):
            cursors = self._read_json(self.cursors_path)
            cursors[sub_id] = max(int(cursors.get(sub_id, 0)), int(seq))
            _atomic_write_json(self.cursors_path, cursors)

    def wait_next(self, sub: Subscriber, timeout_sec: float = 30.0) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout_sec
        while True:
            evs = self.read_since(self.get_cursor(sub.sub_id))
            if evs:
                return evs
            rem = deadline - time.monotonic()
            if rem <= 0:
                return []
            ready, _, _ = select.select([sub.sock], [], [], min(rem, 0.2))  # 本地整改: UDP门铃不可达时0.2s内核等待兜底查盘, 零token
            if ready:
                while True:
                    try:
                        sub.sock.recvfrom(1024)
                    except BlockingIOError:
                        break


# ---------------- 4. 减法闸门噪声界（配对精确检验 + 高基线动态余量） ----------------
def _binom_tail_ge(m: int, k: int) -> float:
    if m <= 0 or k <= 0:
        return 1.0
    if k > m:
        return 0.0
    if m > 5000:
        z = (k - 0.5 - 0.5 * m) / math.sqrt(0.25 * m)
        return max(0.0, min(1.0, 0.5 * math.erfc(z / math.sqrt(2.0))))
    ln2 = math.log(2.0)
    log_m = math.lgamma(m + 1)
    total = sum(
        math.exp(log_m - math.lgamma(i + 1) - math.lgamma(m - i + 1) - m * ln2)
        for i in range(k, m + 1)
    )
    return max(0.0, min(1.0, total))


def evaluate_subtraction(
    baseline: list[bool],
    candidate: list[bool],
    len_old: int,
    len_new: int,
    *,
    alpha: float = 0.05,
    min_n: int = 30,
    max_growth: float = 0.10,
    max_req_gain: float = 0.05,
    err_reduction_target: float = 0.25,
) -> dict[str, Any]:
    n = len(baseline)
    if n == 0 or len(candidate) != n or len_old <= 0 or len_new < 0:
        raise ValueError("invalid inputs")
    b = sum(1 for a, c in zip(baseline, candidate) if (not a and c))
    c = sum(1 for a, c in zip(baseline, candidate) if (a and not c))
    m = b + c
    p0 = sum(baseline) / n
    p1 = sum(candidate) / n
    diff = (b - c) / n
    p_gain = _binom_tail_ge(m, b)
    p_loss = _binom_tail_ge(m, c)
    se = math.sqrt(max(0.0, m / n - diff * diff) / n)
    ci95 = (round(diff - 1.96 * se, 6), round(diff + 1.96 * se, 6))
    headroom = 1.0 - p0
    req_gain = min(max_req_gain, err_reduction_target * headroom) if headroom > 0 else float("inf")
    len_ratio = (len_new - len_old) / len_old

    if n < min_n:
        dec = "HOLD_INSUFFICIENT_SAMPLE"
    elif c > b and p_loss < alpha:
        dec = "REJECT_REGRESSION"
    elif len_ratio > max_growth + 1e-12:
        dec = "REJECT_BLOAT"
    elif len_new > len_old:
        if headroom == 0.0:
            dec = "REJECT_CEILING"
        elif diff + 1e-12 >= req_gain and b > c and p_gain < alpha:
            dec = "ACCEPT_GAIN"
        else:
            dec = "REJECT_NOISE_OR_LOW_GAIN"
    elif b < c:
        dec = "HOLD_NOISE_DROP"
    elif len_new < len_old:
        dec = "ACCEPT_SHORTER"
    elif b > c and p_gain < alpha:
        dec = "ACCEPT_GAIN"
    else:
        dec = "REJECT_NOT_SHORTER"

    return {
        "decision": dec, "n": n, "p0": round(p0, 6), "p1": round(p1, 6),
        "diff": round(diff, 6), "b_wins": b, "c_losses": c,
        "p_gain": round(p_gain, 6), "p_loss": round(p_loss, 6),
        "ci95": ci95, "req_gain": None if math.isinf(req_gain) else round(req_gain, 6),
        "len_ratio": round(len_ratio, 6),
    }


# ---------------- 自测（unittest） ----------------
class _SelfTest(unittest.TestCase):
    def test_waiver_lifecycle_and_tamper(self):
        t0 = 1_700_000_000.0
        with tempfile.TemporaryDirectory() as td:
            wm = WaiverManager(pathlib.Path(td) / "waivers.jsonl")
            with self.assertRaises(ValueError):
                wm.grant(waiver_id="w0", check_id="syntax", scope_path="*", diff_sha="abcd1234",
                         reason="x", requested_by="工部", approved_by="刑部", ticket="T1", ttl_sec=60, now=t0)
            with self.assertRaises(ValueError):
                wm.grant(waiver_id="w1", check_id="l1.style", scope_path="src/*", diff_sha="abcd1234",
                         reason="x", requested_by="工部", approved_by="工部", ticket="T1", ttl_sec=60, now=t0)
            wm.grant(waiver_id="w1", check_id="l1.style", scope_path="src/*", diff_sha="abcd1234",
                     reason="误红待修", requested_by="工部", approved_by="门下", ticket="T1", ttl_sec=120, now=t0)
            fail_chk = [{"check_id": "l1.style", "path": "src/App.tsx", "ok": False, "msg": "fp"}]
            r_ok = wm.evaluate_gate(fail_chk, "abcd1234", now=t0 + 10)
            self.assertEqual(r_ok["status"], "PASS_WITH_WAIVER")
            self.assertTrue(r_ok["allow_next"])
            self.assertEqual(wm.evaluate_gate(fail_chk, "other999", now=t0 + 10)["status"], "RED")
            self.assertEqual(wm.evaluate_gate(fail_chk, "abcd1234", now=t0 + 121)["status"], "RED")
            wm.revoke("w1", "门下", "fixed", now=t0 + 20)
            self.assertEqual(wm.evaluate_gate(fail_chk, "abcd1234", now=t0 + 25)["status"], "RED")
            raw = wm.ledger_path.read_text("utf-8").replace("误红待修", "篡改")
            wm.ledger_path.write_text(raw, "utf-8")
            tampered = wm.evaluate_gate([], "abcd1234", now=t0 + 30)
            self.assertEqual(tampered["blocked"][0]["check_id"], "waiver_audit")

    def test_rule_coverage_and_injection(self):
        arch = "# R1\n铁律不可丢\n\n# R2\n工部前端规范\n"
        t1, t2 = "# R1\n铁律不可丢", "# R2\n工部前端规范"
        rules = [
            {"id": "R1", "priority": "P0", "text": t1, "sha256": _sha256(t1),
             "span": [1, 2], "seats": ["中书"], "files": ["*"]},
            {"id": "R2", "priority": "P1", "text": t2, "sha256": _sha256(t2),
             "span": [4, 5], "seats": ["工部"], "files": ["src/*"]},
        ]
        self.assertTrue(verify_rule_coverage(arch, rules, expected_p0_ids={"R1"})["ok"])
        bad = [{**rules[0], "text": "# R1", "sha256": _sha256("# R1")}, rules[1]]
        rep = verify_rule_coverage(arch, bad)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["missing_count"], 1)
        inj_fb = audit_injection(rules, "未知席", "x.py", budget_bytes=3072)
        self.assertTrue(inj_fb["fallback_used"] and "R1" in inj_fb["included_ids"])
        inj_ov = audit_injection(rules, "工部", "src/App.tsx", budget_bytes=8)
        self.assertEqual((inj_ov["ok"], inj_ov["error"]), (False, "p0_budget_overflow"))

    def test_bus_wakeup_and_cursor(self):
        with tempfile.TemporaryDirectory() as td:
            bus = BlackboardBus(pathlib.Path(td))
            sub = bus.subscribe("w1")
            got: list[list[dict[str, Any]]] = []
            try:
                th = threading.Thread(target=lambda: got.append(bus.wait_next(sub, 3.0)))
                t_start = time.monotonic()
                th.start()
                time.sleep(0.05)
                r1 = bus.publish(event_id="e1", topic="task.claimed", actor="工部",
                                 task_id="T1", payload={"owns": ["src/a.tsx"]})
                dup = bus.publish(event_id="e1", topic="task.claimed", actor="工部",
                                  task_id="T1", payload={})
                th.join(timeout=2.0)
                self.assertEqual((r1["seq"], dup["status"]), (1, "duplicate"))
                self.assertLess(time.monotonic() - t_start, 1.0)
                self.assertEqual(got[0][0]["seq"], 1)
                bus.ack("w1", 1)
                bus2 = BlackboardBus(pathlib.Path(td))
                self.assertEqual(bus2.read_since(bus2.get_cursor("w1")), [])
                bus2.publish(event_id="e2", topic="task.done", actor="工部", task_id="T1", payload={})
                self.assertEqual(bus2.wait_next(sub, 0.5)[0]["seq"], 2)
                with self.assertRaises(ValueError):
                    bus2.publish(event_id="e3", topic="bad.topic", actor="x", task_id="T1", payload={})
                with self.assertRaises(ValueError):
                    bus2.publish(event_id="e4", topic="task.done", actor="x", task_id="T1",
                                 payload={"big": "a" * 5000})
            finally:
                bus.unsubscribe(sub)

    def test_subtraction_noise_and_ceiling(self):
        self.assertEqual(
            evaluate_subtraction([True] * 10, [True] * 10, 100, 90)["decision"],
            "HOLD_INSUFFICIENT_SAMPLE",
        )
        # 高基线 96% -> 98%（仅 +2pt，误差减半，显著）放行变长
        hi = evaluate_subtraction(
            [True] * 384 + [False] * 16, [True] * 392 + [False] * 8, 1000, 1050
        )
        self.assertEqual(hi["decision"], "ACCEPT_GAIN")
        # 小样本噪声 +6pt (b=4, c=1, p=0.1875) 拦截变长
        noisy = evaluate_subtraction(
            [True] * 40 + [False] * 10,
            [True] * 39 + [False] + [True] * 4 + [False] * 6, 1000, 1050
        )
        self.assertEqual(noisy["decision"], "REJECT_NOISE_OR_LOW_GAIN")
        # 单次超 10% 膨胀硬拦
        self.assertEqual(
            evaluate_subtraction([True] * 384 + [False] * 16, [True] * 392 + [False] * 8, 1000, 1150)["decision"],
            "REJECT_BLOAT",
        )
        self.assertEqual(evaluate_subtraction([True] * 50, [True] * 50, 100, 102)["decision"], "REJECT_CEILING")
        self.assertEqual(
            evaluate_subtraction([True] * 45 + [False] * 5, [True] * 44 + [False] + [True] + [False] * 4, 100, 90)["decision"],
            "ACCEPT_SHORTER",
        )
        self.assertEqual(
            evaluate_subtraction([True] * 45 + [False] * 5, [True] * 44 + [False] + [True] + [False] * 4, 100, 100)["decision"],
            "REJECT_NOT_SHORTER",
        )
        self.assertEqual(
            evaluate_subtraction([True] * 45 + [False] * 5, [True] * 39 + [False] * 11, 100, 90)["decision"],
            "REJECT_REGRESSION",
        )
        self.assertEqual(
            evaluate_subtraction([True] * 45 + [False] * 5, [True] * 44 + [False] * 6, 100, 90)["decision"],
            "HOLD_NOISE_DROP",
        )


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.argv.remove("--self-test")
        unittest.main(verbosity=2)
    else:
        print("usage: python3 scripts/swarm_hardening.py --self-test")
