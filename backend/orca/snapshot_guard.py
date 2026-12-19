#!/usr/bin/env python3
"""快照防过期装活 (2026-12-15 低风险借鉴项3)。

每份 live 快照盖三件: seq (单调递增, 跨重启不回退) + generated_at +
collector_heartbeat_at (生产者心跳时刻; 无独立心跳源时=generated_at)。
seq 状态落 snapshot-seq.json (flock 串行化), 种子取 epoch 微秒:
状态文件丢了新 seq 也大于历史任何一份, 旧快照永远冒充不了新快照。
消费端校验 validate_snapshot / SnapshotGate: seq <= 已接受的 -> 拒收
(旧包/重放/乱序), generated_at 倒退 -> 拒收, 心跳太旧 -> 标记 stale 拒收。
无 seq 的旧格式快照: 首次接受 (兼容存量), 一旦接受过带 seq 的, 无 seq 一律拒。
"""
import fcntl, json, math, os, subprocess, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEQ_STATE = HERE / "snapshot-seq.json"


def now_iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc) \
        .isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def next_seq(stream, base=HERE):
    """该流下一个单调 seq。flock 保护读-改-写, 多生产者不撞号。"""
    base = Path(base)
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


def stamp(obj, stream, base=HERE, heartbeat_at=None):
    """就地给快照 dict 盖 seq/generated_at/collector_heartbeat_at, 返回 obj。"""
    gen = now_iso()
    obj["seq"] = next_seq(stream, base)
    obj["generated_at"] = gen
    obj["collector_heartbeat_at"] = heartbeat_at or gen
    return obj


def _validate_snapshot_python(new, last_accepted=None, max_heartbeat_age_sec=None, now=None):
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


# ---- Rust 单判定薄壳 (加速Rust续) ----
# validate_snapshot 判定唯一来源 console-core snapshot-check;
# 本模块只提取事实 (ISO 解析、now 解析、数值标签/repr)。
# 二进制缺失/超时/畸形 fail-closed 拒收, 不回落 Python 造绿。
# 回滚 SNAPSHOT_RUST_CHECK=0 纯 Python 降级非等价, 只许限时应急。
ENGINE = "python" if os.environ.get("SNAPSHOT_RUST_CHECK", "").strip() == "0" else "rust"
DEGRADED = ENGINE == "python"
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[1] / "core-rust" / "target" / "release" / "console-core"


def _tagged(v):
    if v is None:
        return {"kind": "none", "type": "NoneType", "repr": "None"}
    if isinstance(v, bool):
        return {"kind": "bool", "value": 1 if v else 0, "type": "bool", "repr": repr(v)}
    if isinstance(v, (int, float)):
        out = {"kind": "number", "type": type(v).__name__, "repr": repr(v)}
        if isinstance(v, float) and not math.isfinite(v):
            out["special"] = "nan" if math.isnan(v) else ("inf" if v > 0 else "-inf")
            out["value"] = 0
        else:
            try:
                out["value"] = float(v)
            except OverflowError:
                out["value"] = 0
                out["special"] = "inf" if v > 0 else "-inf"
        return out
    return {"kind": "other", "type": type(v).__name__, "repr": repr(v)[:80]}


def _snapshot_case(new, last_accepted, max_heartbeat_age_sec, now):
    if not isinstance(new, dict):
        return {"newIsDict": False}
    last = last_accepted or {}
    last_type_error = None
    if last_accepted and not isinstance(last_accepted, dict):
        last_type_error = type(last_accepted).__name__
    if not now:
        now_tag = {"kind": "number", "value": time.time(), "type": "float", "repr": ""}
    elif isinstance(now, (int, float)):
        now_tag = _tagged(now)
        if isinstance(now, bool):
            now_tag = {"kind": "number", "value": 1 if now else 0,
                       "type": "bool", "repr": repr(now)}
    else:
        now_tag = {"kind": "type-error", "type": type(now).__name__, "repr": ""}
    return {
        "newIsDict": True,
        "newSeq": _tagged(new.get("seq")),
        "lastSeq": _tagged(last.get("seq") if isinstance(last, dict) else None)
        if isinstance(last_accepted, dict) or last_accepted is None else _tagged(None),
        "newGen": _parse_iso(new.get("generated_at")),
        "lastGen": _parse_iso(last.get("generated_at")) if isinstance(last, dict) else None,
        "maxHeartbeatAgeSec": _tagged(max_heartbeat_age_sec),
        "heartbeat": _parse_iso(new.get("collector_heartbeat_at")),
        "now": now_tag,
        "lastTypeError": last_type_error,
    }


def _run_snapshot_rust(cases):
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary_missing_or_not_executable: {binp}"
    try:
        proc = subprocess.run(
            [str(binp), "snapshot-check", "--stdin"],
            input=json.dumps({"cases": cases}, ensure_ascii=False),
            capture_output=True, text=True, timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return None, f"timeout_{_RUST_TIMEOUT_SEC}s"
    except (OSError, UnicodeEncodeError) as exc:
        return None, f"spawn_error: {exc}"
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return None, f"malformed_output: {(proc.stdout or '').strip()[:200]}"
    if proc.returncode != 0 or not isinstance(doc, dict) or doc.get("ok") is not True \
            or not isinstance(doc.get("results"), list) \
            or len(doc["results"]) != len(cases):
        return None, f"rc={proc.returncode}: {str(doc)[:200]}"
    return doc["results"], None


def validate_snapshot(new, last_accepted=None, max_heartbeat_age_sec=None, now=None):
    """Rust 单判定; 回滚档走 Python 原判定 (降级非等价明标)。"""
    global LAST_RUST_ERROR
    if DEGRADED:
        return _validate_snapshot_python(new, last_accepted, max_heartbeat_age_sec, now)
    case = _snapshot_case(new, last_accepted, max_heartbeat_age_sec, now)
    results, err = _run_snapshot_rust([case])
    if err:
        LAST_RUST_ERROR = err
        return False, f"rust-unavailable: {err}"
    LAST_RUST_ERROR = None
    r = results[0]
    if r.get("errorType") == "TypeError":
        raise TypeError(str(r.get("reason", ""))[len("type-error: "):])
    if r.get("errorType") == "AttributeError":
        raise AttributeError(str(r.get("reason", ""))[len("attribute-error: "):])
    return bool(r.get("accept")), str(r.get("reason", ""))
