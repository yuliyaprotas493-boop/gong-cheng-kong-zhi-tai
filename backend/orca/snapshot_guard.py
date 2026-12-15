#!/usr/bin/env python3
"""快照防过期装活 (2026-12-15 低风险借鉴项3)。

每份 live 快照盖三件: seq (单调递增, 跨重启不回退) + generated_at +
collector_heartbeat_at (生产者心跳时刻; 无独立心跳源时=generated_at)。
seq 状态落数据目录 snapshot-seq.json (flock 串行化), 种子取 epoch 微秒:
状态文件丢了新 seq 也大于历史任何一份, 旧快照永远冒充不了新快照。
消费端校验 validate_snapshot / SnapshotGate: seq <= 已接受的 -> 拒收
(旧包/重放/乱序), generated_at 倒退 -> 拒收, 心跳太旧 -> 标记 stale 拒收。
无 seq 的旧格式快照: 首次接受 (兼容存量), 一旦接受过带 seq 的, 无 seq 一律拒。
"""
import fcntl, json, os, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
SEQ_STATE = DATA / "snapshot-seq.json"


def now_iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc) \
        .isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def next_seq(stream, base=None):
    """该流下一个单调 seq。flock 保护读-改-写, 多生产者不撞号。"""
    base = Path(base) if base else DATA
    base.mkdir(parents=True, exist_ok=True)
    state_path = base / "snapshot-seq.json"
    lock_f = open(str(state_path) + ".lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
        prev = int(state.get(stream) or 0)
        seq = max(prev + 1, time.time_ns() // 1000)  # 微秒种子: 状态丢了也不回退
        state[stream] = seq
        tmp = Path(str(state_path) + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, state_path)
        return seq
    finally:
        lock_f.close()


def stamp(obj, stream, base=None, heartbeat_at=None):
    """就地给快照 dict 盖 seq/generated_at/collector_heartbeat_at, 返回 obj。"""
    gen = now_iso()
    obj["seq"] = next_seq(stream, base)
    obj["generated_at"] = gen
    obj["collector_heartbeat_at"] = heartbeat_at or gen
    return obj


def validate_snapshot(new, last_accepted=None, max_heartbeat_age_sec=None, now=None):
    """校验一份新快照能否顶掉已接受的。返回 (accept: bool, reason: str)。

    last_accepted: 上一份已接受快照 dict 或 None。
    max_heartbeat_age_sec: 给了才查心跳新鲜度 (防生产者死了快照还装活)。
    """
    if not isinstance(new, dict):
        return False, "not-a-dict"
    new_seq = new.get("seq")
    last_seq = (last_accepted or {}).get("seq")
    if last_seq is not None:
        if new_seq is None:
            return False, "missing-seq-after-seq-accepted"
        if not isinstance(new_seq, (int, float)) or isinstance(new_seq, bool):
            return False, "seq-not-a-number"
        if new_seq <= last_seq:
            return False, f"stale-seq {new_seq} <= accepted {last_seq}"
    new_gen = _parse_iso(new.get("generated_at"))
    last_gen = _parse_iso((last_accepted or {}).get("generated_at"))
    if new_gen is not None and last_gen is not None and new_gen < last_gen:
        return False, "generated_at-went-backwards"
    if max_heartbeat_age_sec is not None:
        hb = _parse_iso(new.get("collector_heartbeat_at")) or new_gen
        if hb is None:
            return False, "missing-heartbeat"
        age = (now or time.time()) - hb
        if age > max_heartbeat_age_sec:
            return False, f"heartbeat-stale {round(age)}s > {max_heartbeat_age_sec}s"
    return True, "ok"


class SnapshotGate:
    """消费端门: 按流记住已接受快照, 旧 seq 拒收不顶替。"""

    def __init__(self, max_heartbeat_age_sec=None):
        self.accepted = {}
        self.max_heartbeat_age_sec = max_heartbeat_age_sec

    def offer(self, stream, snapshot, now=None):
        ok, reason = validate_snapshot(snapshot, self.accepted.get(stream),
                                       self.max_heartbeat_age_sec, now=now)
        if ok:
            self.accepted[stream] = snapshot
        return ok, reason

    def current(self, stream):
        return self.accepted.get(stream)
