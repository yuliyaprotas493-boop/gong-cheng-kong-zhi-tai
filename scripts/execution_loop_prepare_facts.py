"""execution_loop_prepare_facts.py — execution_loop.py 第八刀抽出的 prepare 事实/判定簇（外审修复15）。

原定批次门簇因 _batch_gate_reason/_apply_batch_gate_to_plan 依赖原文件
可变全局 _BATCH_GATE_SELFTEST_BYPASS（selftest 四处重绑）、
_batch_member_conflicts 依赖未切 find_item，依赖不干净，按任务书改选
本簇。自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化
测试 scripts/test_execution_loop_prepare_facts.py 先锁定现行为）：
_claim_of、送 Rust 前剥私有事实、claim/guard/幂等/prepare 事实提取、
共享预检事实、_prepare_facts 组装与 _prepare_decide 纯判定，及常量
CLAIM_STALE_SEC 与 DEFAULT_SEAT_BINDINGS（REPO 按本文件位置推导与原
模块同口径，路径相等已验）。依赖 execution_loop_helpers、
execution_loop_claim_decide、execution_loop_quota、
execution_loop_transition 与 stdlib，均为已切模块。execution_loop
import re-export 全部 13 名（11 簇名+2 常量），原入口与外部 import
路径不变（relay_loop/idle_refill_shadow 读 DEFAULT_SEAT_BINDINGS 经
re-export 同一对象）。本模块不反向 import execution_loop，无循环
导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响本模块
内部互调（函数 __globals__ 指向本模块；全仓 grep 零此类打桩/赋值点，
同前七刀口径）；日后打桩须打本模块路径并断言补丁生效。
"""
from pathlib import Path

from execution_loop_claim_decide import _epoch_us, _string_pairs
from execution_loop_helpers import (
    DAILY_SPAWN_HARD_CAP, _resolved, _token_hash, _tz, claim_of,
    default_kill_switch, file_sha256, parse_time,
)
from execution_loop_quota import (
    _age_fact, _bindings_facts, _family_quota_decide, _precheck_item_facts,
    _quota_facts,
)
from execution_loop_transition import _transition_paused

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_SEAT_BINDINGS = REPO / "backend" / "data" / "seat-bindings.json"
CLAIM_STALE_SEC = 600       # 准备中 claim 超此秒数视为崩溃残留可接管


def _claim_of(item):
    c = item.get("准备中")
    return c if isinstance(c, dict) else {}


def _strip_private_facts(obj):
    """送 Rust 前剥掉下划线开头的 Python-only 事实（文案/路径/原值）。"""
    if isinstance(obj, dict):
        return {k: _strip_private_facts(v) for k, v in obj.items()
                if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_strip_private_facts(v) for v in obj]
    return obj


def _claim_facts(item, now, claim_token=None):
    c = claim_of(item)
    exp = parse_time(c.get("expires_at"))
    return {
        "tokenHash": c.get("token_hash") if isinstance(
            c.get("token_hash"), str) and c.get("token_hash") else None,
        "providedTokenHash": _token_hash(claim_token or ""),
        "expiresAt": int(exp.timestamp()) if exp else None,
        # 微秒整数串: 秒截断曾误判同秒内活跃租约过期 (矩阵抓到),
        # Rust 优先 expiresAtUs, 旧二进制仍读 expiresAt 秒协议。
        "expiresAtUs": str(_epoch_us(exp)) if exp else None,
        "_holder": c.get("holder"),
        "_expiresAtRaw": c.get("expires_at"),
    }


def _guard_facts(ledger_path, doc, now, kill_switch=None,
                 daily_spawn_limit=DAILY_SPAWN_HARD_CAP):
    kill = Path(kill_switch).expanduser() if kill_switch \
        else default_kill_switch(ledger_path)
    day = now.astimezone(_tz()).date().isoformat()
    meta = (doc or {}).get("meta") if isinstance(doc, dict) else None
    daily = meta.get("daily_spawn") if isinstance(meta, dict) else None
    try:
        spawned = int(daily.get(day, 0)) if isinstance(daily, dict) else 0
    except (TypeError, ValueError):
        raise ValueError(
            "账本 meta.daily_spawn 当日已派数畸形，fail-closed 拒绝派发，"
            "账本不变；人工核对账本后重试")
    return {
        "killOn": kill.exists(),
        "dailySpawnLimit": int(daily_spawn_limit)
        if daily_spawn_limit is not None else None,
        "spawnedToday": spawned,
        "hardCap": DAILY_SPAWN_HARD_CAP,
        "_killPath": str(kill),
    }


def _guard_decide(guard):
    """guard_block_reason 纯判定版（同序同文案）：返回 (机器码, 原因)
    或 None。kill 文件存在性/单日已派数由 _guard_facts 提取。"""
    limit = guard["dailySpawnLimit"]
    if limit is not None and limit > guard["hardCap"]:
        return ("daily_limit_over_hard_cap",
                f"单日 spawn 上限参数 {limit} 超硬顶 "
                f"{guard['hardCap']}，拒绝调高护栏")
    if guard["killOn"]:
        return ("kill_switch_on",
                f"kill switch 生效（{guard['_killPath']} 存在）：只告警不派，"
                "人工确认后删该文件才恢复")
    if limit is not None and guard["spawnedToday"] >= limit:
        return ("daily_spawn_full",
                f"单日 spawn 上限已满：今日已派 {guard['spawnedToday']} ≥ 上限 "
                f"{limit}，只告警不派（防烧额度凑假集群）")
    return None


def _idempotent_facts(item, task_path, seats, now, force=False):
    """幂等事实提取：路径/席位/当日/指纹等同性（文件 IO 留 Python），
    合取判定两侧同做（状态须待派在 _prepare_decide/Rust 内判）。"""
    prep_at = parse_time(item.get("准备时刻"))
    return {
        "force": bool(force),
        "dispatchable": bool(item.get("可派")),
        "taskPathSame": _resolved(item.get("任务书") or "/nonexistent")
        == _resolved(task_path),
        "seatsSame": list(item.get("准备席位") or []) == list(seats),
        "preparedToday": prep_at is not None
        and prep_at.astimezone(_tz()).date() == now.astimezone(_tz()).date(),
        "fingerprintSame": Path(task_path).is_file()
        and file_sha256(task_path) == item.get("任务书指纹"),
    }


def _prepare_claim_facts(item, now):
    c = _claim_of(item)
    cat = parse_time(c.get("at"))
    return {
        "hasToken": bool(c.get("token")),
        "ageSec": _age_fact((now - cat).total_seconds())
        if cat is not None else None,
        "_at": c.get("at"),
    }


def _prepare_item_facts(item, claim_token=None):
    facts = {
        "status": str(item.get("状态") or ""),
        "pendingApproval": bool(item.get("待批准")),
        "fields": [list(pair) for pair in _string_pairs(item)],
        "claim": _claim_facts(item, None, claim_token),
    }
    facts.update(_precheck_item_facts(item))
    return facts


def _shared_precheck_facts(quota_live, seat_bindings, now):
    """quota/bindings 文件事实只读一次（prepare 单条/refill 全池共用）。"""
    quota_facts, quota_meta = _quota_facts(quota_live, now)
    if seat_bindings:
        bindings_facts, bindings_meta = _bindings_facts(seat_bindings, now)
    else:
        bindings_facts, bindings_meta = None, None
    return quota_facts, quota_meta, bindings_facts, bindings_meta


def _prepare_facts(phase, item, doc, ledger_path, task_path, seats, now,
                   force=False, kill_switch=None,
                   daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                   quota_live=None, seat_bindings=None, claim_token=None,
                   shared=None):
    if shared is None:
        shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)
    quota_facts, quota_meta, bindings_facts, bindings_meta = shared
    return {
        "phase": phase,
        "now": int(now.timestamp()),
        "nowUs": str(_epoch_us(now)),
        "item": _prepare_item_facts(item, claim_token),
        "guard": _guard_facts(ledger_path, doc, now, kill_switch,
                              daily_spawn_limit),
        "quota": quota_facts,
        "bindings": bindings_facts,
        "idempotent": _idempotent_facts(item, task_path, seats, now, force),
        "prepareClaim": _prepare_claim_facts(item, now),
        # meta 只供 Rust 预检文案 (source/errorType), 非判定输入。
        "quotaMeta": {"source": quota_meta["source"],
                      "errorType": quota_meta["error_type"] or ""},
        "bindingsMeta": ({"source": bindings_meta["source"],
                          "errorType": bindings_meta["error_type"] or ""}
                         if bindings_meta else None),
        "_quota_meta": quota_meta,
        "_bindings_meta": bindings_meta,
    }


def _prepare_decide(facts):
    """Python prepare 原判定（与 Rust prepare::prepare_check 同口径
    同顺序，仅供回滚与矩阵对照）：返回 (outcome, code, precheck_coded)。
    outcome=proceed/idempotent/reject；phase=pre 含家族额度预检，
    phase=claim 含准备中 claim 新鲜度、不重跑预检；claim_expired
    两阶段同拦（锁内补齐过期复检，防预检后租约过期仍放行）；
    状态只认待派/阻塞/封驳返工（非法状态收紧拒绝，不再漏放注入）。"""
    item = facts["item"]
    status = item["status"]
    if status not in ("待派", "阻塞", "封驳返工"):
        return "reject", "status_not_preparable", []
    if _transition_paused([tuple(pair) for pair in item["fields"]]):
        return "reject", "paused", []
    claim = item["claim"]
    has_hash = bool(claim["tokenHash"])
    expires_us = claim.get("expiresAtUs")
    expires_us = int(expires_us) if expires_us is not None else (
        claim["expiresAt"] * 1_000_000
        if claim["expiresAt"] is not None else None)
    now_us = int(facts["nowUs"]) if facts.get("nowUs") is not None \
        else facts["now"] * 1_000_000
    active = has_hash and expires_us is not None and expires_us > now_us
    expired = has_hash and not active
    if active and claim["providedTokenHash"] != claim["tokenHash"]:
        return "reject", "claim_active_token_mismatch", []
    if expired:
        return "reject", "claim_expired", []
    if item["pendingApproval"]:
        return "reject", "pending_approval", []
    guard = _guard_decide(facts["guard"])
    if guard:
        return "reject", guard[0], []
    if facts["phase"] == "pre":
        _ok, coded, _detail = _family_quota_decide(
            item, facts["quota"], facts["_quota_meta"],
            facts["bindings"], facts["_bindings_meta"])
        if coded:
            return "reject", "family_quota_blocked", coded
    idem = facts["idempotent"]
    if (not idem["force"] and idem["dispatchable"] and status == "待派"
            and idem["taskPathSame"] and idem["seatsSame"]
            and idem["preparedToday"] and idem["fingerprintSame"]):
        return "idempotent", "idempotent", []
    if facts["phase"] == "claim":
        pc = facts["prepareClaim"]
        if pc["hasToken"] and pc["ageSec"] is not None \
                and pc["ageSec"] <= CLAIM_STALE_SEC:
            return "reject", "prepare_in_progress", []
    return "proceed", "proceed", []
