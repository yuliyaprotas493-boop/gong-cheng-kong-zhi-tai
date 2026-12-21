#!/usr/bin/env python3
"""atomic_envelope.py — 供给链唯一写者信封（纯标准库，flock + 单调 seq + 禁假0）。

职责：
1. 按文件名锁定唯一合法写者（WRITER_OWNERSHIP），阻止多脚本互相覆盖写。
2. 写入前加文件级排他锁（fcntl.flock），读取上一份 seq 并严格单调递增，防止旧进程复活覆写。
3. 强制写入统一 _envelope 元数据（writer_id / seq / updated_at / ttl_sec / source_ok / mode）。
4. 禁止 backfill 覆写 *-live.json；断链时用 write_degraded 保留末次真相并显式标 source_ok=False（禁假 0）。
5. 不在 WRITER_OWNERSHIP 表内的文件默认拒绝（*-backfill.json 按对应 live 文件的写者校验）；
   ttl_sec 不得超过表内默认值、且绝对上限 3600 秒；prev 文件损坏/信封 seq 损坏时拒绝写入并抛错报警，
   绝不静默把 seq 重置为 1（无信封的旧格式合法 JSON 首次迁移显式标 bootstrap_from_legacy）。
6. 生产环境（CONSOLE_ENV=prod/production 或 CONSOLE_PRODUCTION=1）禁止 warn/enforce=False 放行，
   且已有信封时 expected_min_seq 必填（内部 fencing，防旧进程覆写）。
"""
from __future__ import annotations

import copy
import fcntl
import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

CST = timezone(timedelta(hours=8), "Asia/Shanghai")
ENVELOPE_SCHEMA = "console-envelope/v1"

MAX_TTL_SEC = 3600

# 文件名 -> (唯一写者 writer_id, 默认新鲜度 TTL 秒)。
# 23 个运行时 *-live.json（backend/data，云端仓只有 .gitkeep，live 为运行时文件）
# + console-wire.json。写者逐个核云端 main 5172ab2 源码写口（见施工记录写者表）；
# 原表 wire.json 不存在，实为 refresh.py:97 WIRE=DATA/"console-wire.json"，已更正。
# ledger/file-index 写者为 Rust console-core（refresh.py 头注 + core-rust all_parallel.rs），
# 其迁移须 Rust 侧同等实现信封后才可切换，Python 写口不得冒充。
WRITER_OWNERSHIP: dict[str, tuple[str, int]] = {
    "advisory-live.json": ("advisory_live", 3600),
    "alarm-summary-live.json": ("learning_alarms", 3600),
    "bot-quota-live.json": ("bot_quota", 900),
    "context-live.json": ("context_guard", 300),
    "cost-live.json": ("cost_refresh", 900),
    "dashboard-live.json": ("refresh", 120),
    "file-index-live.json": ("console-core", 300),
    "freshness-live.json": ("freshness_probe", 300),
    "health-live.json": ("health", 300),
    "ledger-live.json": ("console-core", 300),
    "orca-live.json": ("refresh_orca", 300),
    "quota-hit-live.json": ("collector", 300),
    "quota-live.json": ("refresh", 900),
    "realtime-search-live.json": ("realtime_search", 300),
    "rollover-live.json": ("rollover", 900),
    "sansheng-live.json": ("sansheng", 300),
    "sessions-live.json": ("collector", 120),
    "skill-registry-live.json": ("skill_registry", 900),
    "snapshot-loop-live.json": ("snapshot_loop", 300),
    "supervisor-liveness-live.json": ("supervisor_liveness_live", 900),
    "sync-registry-live.json": ("sync_registry", 3600),
    "tasks-live.json": ("tasks_live", 300),
    "workers-live.json": ("workers", 300),
    "console-wire.json": ("refresh", 300),
}


class EnvelopeError(RuntimeError):
    """信封写入或校验基类异常。"""


class WriterOwnershipError(EnvelopeError):
    """非唯一写者越权尝试写盘。"""


class BackfillOverwriteError(EnvelopeError):
    """回填模式试图覆写实时 live 文件。"""


class UnknownLiveFileError(EnvelopeError):
    """不在唯一写者表内的文件默认拒绝写入。"""


class CorruptPrevError(EnvelopeError):
    """prev 文件损坏或信封 seq 损坏：拒绝写入报警，不静默重置 seq。"""


class FencingSeqError(EnvelopeError):
    """写者持有的期望序号落后于磁盘最新 seq（疑似脑裂/旧进程复活）。"""


def _now_cst(now: datetime | None = None) -> datetime:
    dt = now or datetime.now(CST)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt.astimezone(CST)


def _parse_iso(val: Any) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt.astimezone(CST)


def _is_production() -> bool:
    if os.environ.get("CONSOLE_PRODUCTION", "").strip().lower() in ("1", "true", "yes"):
        return True
    return os.environ.get("CONSOLE_ENV", "").strip().lower() in ("prod", "production")


def _resolve_owner(name: str) -> tuple[str, int] | None:
    spec = WRITER_OWNERSHIP.get(name)
    if spec is not None:
        return spec
    if name.endswith("-backfill.json"):
        return WRITER_OWNERSHIP.get(name[: -len("-backfill.json")] + "-live.json")
    return None


def _check_policy(path: Path, writer_id: str, mode: str,
                  enforce: bool | None = None) -> int:
    name = path.name
    if mode == "backfill" and name.endswith("-live.json"):
        raise BackfillOverwriteError(
            f"禁止 backfill 覆写实时文件 {name}，请写入 *-backfill.json"
        )
    if mode not in ("live", "backfill"):
        raise EnvelopeError(f"非法 mode={mode!r}，仅允许 'live' 或 'backfill'")
    warn_requested = enforce is False or (
        enforce is None
        and os.environ.get("CONSOLE_ENVELOPE_MODE", "enforce").strip().lower() == "warn"
    )
    if warn_requested and _is_production():
        raise EnvelopeError(
            "生产环境禁止 CONSOLE_ENVELOPE_MODE=warn / enforce=False 放行越权写"
            "（CONSOLE_ENV=prod 或 CONSOLE_PRODUCTION=1 时 warn 直接拒绝）"
        )
    enforce = not warn_requested
    owner_spec = _resolve_owner(name)
    if owner_spec is None:
        raise UnknownLiveFileError(
            f"{name} 不在 WRITER_OWNERSHIP 唯一写者表内，默认拒绝写入"
            f"（writer_id={writer_id!r}）；新 live 文件须先登记真实写者再写"
        )
    owner, default_ttl = owner_spec
    if writer_id != owner and enforce:
        raise WriterOwnershipError(
            f"{name} 的唯一写者为 {owner!r}，拒绝 {writer_id!r} 越权写入"
        )
    return default_ttl


def _atomic_replace(path: Path, payload_bytes: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(payload_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def write_enveloped(
    path: str | Path,
    payload: dict[str, Any],
    *,
    writer_id: str,
    ttl_sec: int | None = None,
    source_ok: bool = True,
    mode: str = "live",
    stale_reason: str | None = None,
    expected_min_seq: int | None = None,
    now: datetime | None = None,
    enforce: bool | None = None,
) -> dict[str, Any]:
    """带 flock + 单调 seq + 唯一写者校验的原子落盘。"""
    target = Path(path)
    default_ttl = _check_policy(target, writer_id, mode, enforce=enforce)
    ttl = default_ttl if ttl_sec is None else int(ttl_sec)
    if ttl <= 0:
        raise EnvelopeError(f"ttl_sec 须 >0，收到 {ttl}")
    if ttl > MAX_TTL_SEC or ttl > default_ttl:
        raise EnvelopeError(
            f"ttl_sec={ttl} 放大被拒：不得超过表内默认 {default_ttl}s，"
            f"且绝对上限 {MAX_TTL_SEC}s（{target.name}）"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(f".{target.name}.lock")
    ts = _now_cst(now).isoformat(timespec="seconds")

    with open(lock_path, "a+", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            prev_seq = 0
            prev_ok_at = None
            bootstrap_from_legacy = False
            if target.is_file():
                try:
                    prev = json.loads(target.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise CorruptPrevError(
                        f"报警：{target.name} prev 文件损坏（{exc}），拒绝写入、"
                        "不静默重置 seq；须人工核查/修复后再写"
                    ) from exc
                if not isinstance(prev, dict):
                    raise CorruptPrevError(
                        f"报警：{target.name} prev 非 JSON 对象，拒绝写入、不静默重置 seq"
                    )
                env = prev.get("_envelope")
                if env is None:
                    # 旧格式合法 JSON 首次迁移：显式标记，非静默重置。
                    bootstrap_from_legacy = True
                elif not isinstance(env, dict) or env.get("schema") != ENVELOPE_SCHEMA:
                    raise CorruptPrevError(
                        f"报警：{target.name} prev 信封 schema 损坏，拒绝写入、不静默重置 seq"
                    )
                else:
                    seq_val = env.get("seq")
                    if not isinstance(seq_val, int) or isinstance(seq_val, bool) or seq_val <= 0:
                        raise CorruptPrevError(
                            f"报警：{target.name} prev 信封 seq 损坏（{seq_val!r}），"
                            "拒绝写入、不静默重置 seq"
                        )
                    prev_seq = seq_val
                    prev_ok_at = env.get("last_ok_at") or (
                        env.get("updated_at") if env.get("source_ok") else None
                    )
            if _is_production() and prev_seq > 0 and expected_min_seq is None:
                raise FencingSeqError(
                    f"生产写口 {target.name} 须传 expected_min_seq（内部 fencing），"
                    f"磁盘 seq={prev_seq}，未传拒绝写入防旧进程覆写"
                )
            if expected_min_seq is not None and prev_seq > expected_min_seq:
                raise FencingSeqError(
                    f"{target.name} 磁盘 seq={prev_seq} 已超过写者预期 {expected_min_seq}，拒绝旧写者覆写"
                )
            doc = copy.deepcopy(payload)
            doc["_envelope"] = {
                "schema": ENVELOPE_SCHEMA,
                "writer_id": writer_id,
                "seq": prev_seq + 1,
                "updated_at": ts,
                "last_ok_at": ts if source_ok else prev_ok_at,
                "ttl_sec": ttl,
                "source_ok": bool(source_ok),
                "mode": mode,
                "stale_reason": None if source_ok else (stale_reason or "source_unreadable"),
                "bootstrap_from_legacy": bootstrap_from_legacy,
            }
            raw = (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
            _atomic_replace(target, raw)
            return doc
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def write_degraded(
    path: str | Path,
    *,
    writer_id: str,
    reason: str,
    fallback_payload: dict[str, Any] | None = None,
    ttl_sec: int | None = None,
    now: datetime | None = None,
    enforce: bool | None = None,
) -> dict[str, Any]:
    """上游断链专用写口：保留上次真相数据、显式标 source_ok=False，绝不写假 0。"""
    target = Path(path)
    base: dict[str, Any] = {}
    prev_seq: int | None = None
    if target.is_file():
        try:
            prev = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CorruptPrevError(
                f"报警：{target.name} prev 文件损坏（{exc}），write_degraded 拒绝写入、"
                "不写空 payload 假装降级"
            ) from exc
        if isinstance(prev, dict):
            base = {k: v for k, v in prev.items() if k != "_envelope"}
            env = prev.get("_envelope")
            if isinstance(env, dict) and isinstance(env.get("seq"), int):
                prev_seq = env["seq"]
    if not base and fallback_payload:
        base = copy.deepcopy(fallback_payload)
    return write_enveloped(
        target,
        base,
        writer_id=writer_id,
        ttl_sec=ttl_sec,
        source_ok=False,
        mode="live",
        stale_reason=reason,
        expected_min_seq=prev_seq,
        now=now,
        enforce=enforce,
    )


def read_with_freshness(
    path: str | Path,
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """统一只读新鲜度判定：供 SSE、doctor、entry_probe 共用唯一口径。"""
    target = Path(path)
    if not target.is_file():
        return None, {"exists": False, "fresh": False, "reason": "missing"}
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, {"exists": True, "fresh": False, "reason": f"corrupt:{exc}"}
    env = doc.get("_envelope") if isinstance(doc, dict) else None
    if not isinstance(env, dict) or env.get("schema") != ENVELOPE_SCHEMA:
        return doc, {"exists": True, "fresh": False, "reason": "missing_envelope"}

    owner_spec = _resolve_owner(target.name)
    if owner_spec is None:
        return doc, {"exists": True, "fresh": False, "reason": "unknown_live_file"}
    if env.get("writer_id") != owner_spec[0]:
        return doc, {"exists": True, "fresh": False,
                     "reason": f"writer_mismatch:{env.get('writer_id')}!={owner_spec[0]}"}
    if not isinstance(env.get("seq"), int) or env.get("seq", 0) <= 0:
        return doc, {"exists": True, "fresh": False, "reason": "invalid_seq"}
    ttl_cap = min(MAX_TTL_SEC, owner_spec[1])
    if int(env.get("ttl_sec") or 0) > ttl_cap:
        return doc, {"exists": True, "fresh": False,
                     "reason": f"ttl_amplified:{env.get('ttl_sec')}>{ttl_cap}"}
    cur = _now_cst(now)
    upd = _parse_iso(env.get("updated_at"))
    ttl = int(env.get("ttl_sec") or 0)
    if upd is None or ttl <= 0:
        return doc, {"exists": True, "fresh": False, "reason": "invalid_timestamp_or_ttl"}

    age_sec = (cur - upd).total_seconds()
    source_ok = bool(env.get("source_ok"))
    mode = env.get("mode")
    if mode != "live":
        reason = f"non_live_mode:{mode}"
    elif not source_ok:
        reason = f"source_degraded:{env.get('stale_reason') or 'unknown'}"
    elif age_sec < -300:
        reason = f"future_timestamp:{int(age_sec)}s"
    elif age_sec > ttl:
        reason = f"expired:{int(age_sec)}s>{ttl}s"
    else:
        reason = "ok"

    return doc, {
        "exists": True,
        "fresh": reason == "ok",
        "reason": reason,
        "writer_id": env.get("writer_id"),
        "seq": env.get("seq"),
        "age_sec": round(age_sec, 2),
        "ttl_sec": ttl,
        "source_ok": source_ok,
        "mode": mode,
        "updated_at": env.get("updated_at"),
        "last_ok_at": env.get("last_ok_at"),
    }
