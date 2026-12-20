"""execution_loop_ledger_write.py — execution_loop.py 第二十一刀
抽出的账本写整簇（外审修复28 账本写簇口径定版）。

自 scripts/execution_loop.py 逐字搬移（函数/类体零改动，拆前特征化
测试 scripts/test_execution_loop_ledger_write.py 22例先锁定现行为）：
LedgerNoOp（no-op 哨兵）+ mutate_ledger（flock+CAS+指纹唯一写者）
+ adopt_legacy_ledger（显式采纳旧账本）+ 17 命令函数（add_item/
ensure_worker_commitment/update_status/update_fields/record_delivery/
record_intervention/claim_item/heartbeat_claim/release_claim/
adjudicate/remove_test_item/batch_register/supervisor_heartbeat/
supervisor_handover/batch_close/_finalize_prepare/dispatch_prepare）
+ _PrepareRefuse/_PrepareIdempotent + 4 常量（DEFAULT_LEDGER/
DEFAULT_WORKERS/DEFAULT_KILL/PREPARE_TIMEOUT_SEC），共 26 名。

整簇搬移边界论证：命令函数对残余符号仅依赖 mutate_ledger（及
LedgerNoOp/DEFAULT_WORKERS/REPO/HERE/PREPARE_TIMEOUT_SEC/prepare
哨兵），整簇自包含；只搬 mutate 核心会把 LedgerNoOp isinstance
判定与命令函数构造拆到两模块、命令互调跨模块解析打桩点，整簇
搬内部互调全走本模块命名空间、哨兵身份唯一。依赖仅已切模块
（helpers/coverage/receipt/reserve_scan/claim_decide/transition/
quota/prepare_facts/workers/rust_core/record_guard/supervisor_alerts/
pure_facts/ledger_read/completion_hooks/batch_gate）+ stdlib，
无循环导入（依赖模块均不反向 import 本模块/execution_loop），
import 时无副作用（仅常量赋值）。锁/CAS/指纹路径全由入参 path
派生（.lock/.tmp/audit 同目录），不依赖模块级可变全局；本簇无
可变全局。HERE/REPO 在本模块同式重算（与 execution_loop 等值
Path，原文件保留自用供 sys.path/_fake_seat/main/_selftest），
DEFAULT_* 由本模块 REPO 派生后经 execution_loop re-export 同一
对象。execution_loop import 本模块别名 _ledger_write_module 并
re-export 全部 26 名（同一对象，调用方零改，含 compass_fingerprint
的 mutate_ledger、idle_refill_shadow 的 DEFAULT_*）；唯一
monkeypatch 点 _selftest 竞态打桩 globals()["mutate_ledger"] 3 处
改走 _ledger_write_module.mutate_ledger 属性赋值（同外审修复27
批次门专项口径），dispatch_prepare 内部互调解析本模块全局、
打桩语义等价。已知边界：monkeypatch/重绑 execution_loop 上的
上述名字不会影响本模块内部互调（全仓 grep 零此类打桩/赋值点，
外部引用仅经 execution_loop import/el. 调用）；日后打桩须打本
模块路径并断言补丁生效。函数 __module__/__globals__ 指向本模块。
"""
import fcntl
import json
import os
import subprocess
import sys
import unicodedata
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from execution_loop_batch_gate import _batch_gate_reason, reserve_assessment
from execution_loop_claim_decide import (
    _claim_params_reject, _claim_reject_reason, _rust_claim_check,
)
from execution_loop_completion_hooks import (
    _learning_auto_scan, retire_relay_packets,
)
from execution_loop_coverage import (
    _check_coverage, _explicit_uncovered, _mention_covered,
    _record_coverage, _uncovered_marked,
)
from execution_loop_helpers import (
    DAILY_SPAWN_HARD_CAP, ROSTER_WHITELIST, SEATS_WHITELIST,
    _check_claim_token, _norm_text, _token_hash, _trace, _tz,
    claim_active, claim_expired, claim_of, default_kill_switch,
    file_sha256, fmt_time, guard_block_reason, is_paused,
    normalize_lock, parse_time, roster_allowed, seats_dir_allowed,
)
from execution_loop_ledger_read import _load_ledger, read_ledger
from execution_loop_prepare_facts import (
    DEFAULT_SEAT_BINDINGS, _claim_of, _prepare_facts,
    _shared_precheck_facts,
)
from execution_loop_pure_facts import (
    AUTO_LEDGER_MARK, DEFAULT_SKILLS_DIR, REQUIRED_FIELDS,
    REQUIRED_NONEMPTY, _ledger_fingerprint, _owner_for_fn,
    _skills_dir_allowed,
)
from execution_loop_quota import _BINDING_SEAT_ALIASES, worker_ids_of
from execution_loop_receipt import _receipt_binding
from execution_loop_record_guard import (
    INTERVENTION_KINDS, RECORD_FUTURE_TOLERANCE_SEC,
    _delivery_receipt_at, _record_at_or_refuse,
    _record_candidate_paused_refuse, _record_item_or_refuse, find_item,
)
from execution_loop_reserve_scan import (
    _FAMILY_KEY_ALIASES, _PROVIDER_ALIASES,
)
from execution_loop_rust_core import (
    _guard_message, _prepare_check_note, _prepare_single,
)
from execution_loop_supervisor_alerts import _batch_member_conflicts, find_batch
from execution_loop_transition import (
    STATUSES, _transition_check_note, _transition_single_check,
)
from execution_loop_workers import load_workers, worker_state

# 与 execution_loop 同式重算（等值 Path；原文件保留自用，见头注）。
HERE = Path(__file__).resolve().parent
REPO = HERE.parent


DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"
DEFAULT_WORKERS = REPO / "backend" / "data" / "workers-live.json"
DEFAULT_KILL = REPO / "backend" / "data" / "execution-loop.kill"

PREPARE_TIMEOUT_SEC = 120   # 注入/闸门子进程超时（刑部条件8）


class LedgerNoOp:
    """mutate_ledger 的 no-op 哨兵（稳定收口20 条件2）：fn 锁内复检
    发现无需变更时返回 LedgerNoOp(result)，mutate 不写文件、不涨
    meta.version、不重算指纹，直接回 result。锁/CAS/指纹校验仍在
    fn 执行前照常跑，不因 no-op 放松；fn 若已改 doc 又返回哨兵，
    改动随 doc 丢弃不落盘。"""
    __slots__ = ("result",)

    def __init__(self, result=None):
        self.result = result

def mutate_ledger(path, fn, expected_version=None, expected_fingerprint=None):
    """持锁读-改-原子写+CAS；fn 抛错则不写、账本不变。
    expected_version/fingerprint 与锁内真值不符拒绝覆盖（冲突不静默）。
    每次成功写 meta.version+1 并重算指纹（焊账本唯一真相）。
    fn 返回 LedgerNoOp(result) 则 no-op：不写不涨版，返回 result
    （并发首登记锁内复检命中走此路，防 version 膨胀造 CAS churn）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = _load_ledger(path)
        cur_v = int(doc["meta"].get("version", 0))
        cur_fp = doc["meta"].get("fingerprint") or _ledger_fingerprint(doc)
        if expected_version is not None and int(expected_version) != cur_v:
            raise ValueError(
                f"CAS 冲突拒绝覆盖：期望账本版本 {expected_version}，"
                f"锁内真值 {cur_v}，先重读对账再写，账本不变")
        if expected_fingerprint and expected_fingerprint != cur_fp:
            raise ValueError(
                "CAS 冲突拒绝覆盖：期望账本指纹与锁内真值不符，"
                "先重读对账再写，账本不变")
        result = fn(doc)
        if isinstance(result, LedgerNoOp):
            return result.result
        # 指南落地4 迁移：旧账本无 batches 键，首次机制写入补齐后
        # 指纹按含 batches 新口径重焊（此后删 batches 载入即拒）。
        doc.setdefault("batches", [])
        doc["meta"]["version"] = cur_v + 1
        doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
        doc["meta"]["updated_at"] = fmt_time(datetime.now(_tz()))
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:  # 目录 fsync，防崩溃丢替换（刑部建议项）
            dfd = os.open(str(path.parent), os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return result

def adopt_legacy_ledger(path, now, reason=""):
    """显式采纳无 fingerprint 的真旧账本（焊账本刑部审条件2）：必填理由，
    持锁核形后焊 version+1/fingerprint 并在 commitments-audit.jsonl 留痕。
    已焊指纹（相符无需采纳/不符疑手改）一律拒绝，不许借采纳洗白手改账本；
    默认载入永不静默采纳。审计在账本写入后追加（与 remove-test 同口径，
    崩溃窗口可能丢审计行，meta.adopted_legacy 亦留痕互证）。"""
    if not str(reason or "").strip():
        raise ValueError("adopt-legacy 须 --reason 写明采纳旧账本依据，账本不变")
    path = Path(path).expanduser()
    if not path.exists():
        raise ValueError(f"adopt-legacy 账本不存在：{path}，无可采纳")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            raise ValueError(f"adopt-legacy 账本不可解析（{e}），拒绝采纳，账本不变")
        if not isinstance(doc, dict) \
                or not isinstance(doc.get("commitments"), list) \
                or not isinstance(doc.get("meta", {}), dict) \
                or ("batches" in doc
                    and not isinstance(doc.get("batches"), list)) \
                or ("compass_baseline" in doc
                    and not isinstance(doc.get("compass_baseline"), dict)):
            raise ValueError("adopt-legacy 账本形状不对（须含 commitments 列表），拒绝采纳")
        doc.setdefault("meta", {}).setdefault("daily_spawn", {})
        doc["meta"].setdefault("version", 0)
        try:
            prior_version = int(doc["meta"].get("version", 0))
        except (TypeError, ValueError):
            raise ValueError("adopt-legacy meta.version 不是整数，拒绝采纳，账本不变")
        fp = doc["meta"].get("fingerprint")
        if isinstance(fp, str) and fp.strip():
            if fp == _ledger_fingerprint(doc):
                raise ValueError("账本已焊 fingerprint 且相符，无需采纳，账本不变")
            raise ValueError(
                "账本 fingerprint 与内容不符（疑手改），拒绝借 adopt-legacy 洗白，"
                "须人工对账裁定，账本不变")
        doc.setdefault("batches", [])  # 采纳即迁移到含 batches 新口径
        doc["meta"]["version"] = prior_version + 1
        doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
        doc["meta"]["updated_at"] = fmt_time(now)
        doc["meta"]["adopted_legacy"] = {
            "at": fmt_time(now), "reason": str(reason),
            "prior_version": prior_version,
            "commitments": len(doc["commitments"])}
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:
            dfd = os.open(str(path.parent), os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        result = {"adopted": True, "ledger": str(path),
                  "prior_version": prior_version,
                  "version": doc["meta"]["version"],
                  "fingerprint": doc["meta"]["fingerprint"],
                  "commitments": len(doc["commitments"]),
                  "reason": str(reason)}
    audit = path.parent / "commitments-audit.jsonl"
    with open(audit, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": fmt_time(now), "action": "adopt-legacy",
                            **result}, ensure_ascii=False) + "\n")
    result["audit"] = str(audit)
    return result

def add_item(path, fields, now):
    # 刑部条件6：核心字段逐项非空，缺项逐条点名；证据路径可后补但明标。
    missing = [k for k in REQUIRED_NONEMPTY
               if not str(fields.get(k) or "").strip()]
    if missing:
        extra = ("；无授权来源的自生任务不进承诺账本/自动派发队列（审批默认开）"
                 if "授权来源" in missing else "")
        raise ValueError("入账必填字段缺失拒绝入账，缺：" + "、".join(missing)
                         + extra)
    if parse_time(fields.get("巡检时间")) is None:
        raise ValueError(f"巡检时间不可解析拒绝入账：{fields.get('巡检时间')!r}"
                         "（须 ISO 时刻，如 2026-12-19T06:00:00+08:00）")
    if fields.get("状态", "待派") not in STATUSES:
        raise ValueError(f"状态非法：{fields.get('状态')!r}，须为 {'/'.join(STATUSES)}")
    if fields.get("状态", "待派") not in ("待派", "阻塞"):
        raise ValueError("新承诺只能入账为待派/阻塞：在跑须经 dispatch-prepare "
                         "双过+登记后迁移，待审/完成须走状态机留痕，不许跳步入账")

    def apply(doc):
        if find_item(doc, fields["id"]):
            raise ValueError(f"账本 id 重复：{fields['id']}（同 id 不覆盖旧承诺）")
        item = {k: fields.get(k, "") for k in REQUIRED_FIELDS}
        locks = []
        for lk in fields.get("写锁", []):
            nl = normalize_lock(lk)
            if nl and nl not in locks:
                locks.append(nl)
        item.update({
            "优先级": fields.get("优先级", 100),
            "依赖": fields.get("依赖", []),
            "写锁": locks,
            "待批准": bool(fields.get("待批准", False)),
            "负责家族": fields.get("负责家族", fields.get("施工家族", "")),
            "审查家族": fields.get("审查家族", ""),
            "负责通道": fields.get("负责通道", fields.get("施工通道", "")),
            "审查通道": fields.get("审查通道", ""),
            "登记id": fields.get("登记id", ""),
            "可派": False,
            "阻塞原因": fields.get("阻塞原因", ""),
            "开路自动入账": bool(fields.get("开路自动入账", False)),
            "任务书": "",
            "任务书指纹": "",
            "准备席位": [],
            "准备时刻": "",
            "准备中": "",
            "曾在跑": False,
            "领取": "",
            "迁移留痕": [{"at": fmt_time(now), "action": "入账",
                          "detail": f"状态={item.get('状态')}"
                          + ("；开路自动入账，待 prepare 双过/独审，"
                             "勿重复派发" if fields.get("开路自动入账")
                             else "")}],
            "审查回执": "",
            "证据待补": not str(fields.get("证据路径") or "").strip(),
            "创建时间": fmt_time(now),
            "更新时间": fmt_time(now),
        })
        doc["commitments"].append(item)
        return dict(item)
    return mutate_ledger(path, apply)

def ensure_worker_commitment(path, wid, name, fn, task, now, seat=0):
    """确保账本有绑定登记id=wid 的承诺，幂等。返回 dict：
    created=True 新建阻塞条目；created=False 已有绑定不重复建
    （含同 id 重登记）；已有条目状态完成/未知、或开路自动入账条目
    的登记快照 name/fn/task 与本次登记不一致（同 id 换任务/换 fn
    静默绑旧承诺，稳定收口20 条件1）时带 warning 明标，不静默当
    没事。账本 id 冲突（AUTO-<wid> 已被非绑定条目占用）
    抛 ValueError 大声失败，不覆盖不洗白。"""
    wid = str(wid or "").strip()
    if not wid:
        raise ValueError("ensure-worker 缺登记id，拒绝入账")
    name = str(name or "").strip() or wid
    fn = str(fn or "").strip()
    task = str(task or "").strip() or "未明标任务（开路自动入账默认值）"

    def _existing(doc):
        for item in doc["commitments"]:
            if wid in worker_ids_of(item):
                out = {"ok": True, "created": False, "existing": True,
                       "worker_id": wid, "commitment_id": item.get("id"),
                       "status": item.get("状态"),
                       "auto_ledger": bool(item.get("开路自动入账"))}
                warnings = []
                if item.get("状态") in ("完成", "未知"):
                    warnings.append(
                        f"已有绑定承诺 {item.get('id')} 状态="
                        f"{item.get('状态')}，同 id 重登记未新建："
                        "须核是同活续跑还是新活误用旧 id，"
                        "新活请换登记id或走 adjudicate 对账，勿重复派发")
                # 条件1：自动入账条目比对登记快照，同 id 换 name/fn/
                # task 不许静默绑旧承诺（目标/负责席/审查席仍旧快照，
                # 含工部改刑部审查席仍刑部的自审形）。非自动条目无
                # 快照不强比（维持完成/未知 warning）。
                snap = item.get("自动入账登记")
                if item.get("开路自动入账") and isinstance(snap, dict):
                    cur = {"name": name, "fn": fn, "task": task}
                    diffs = [
                        f"{k} 旧快照「{str(snap.get(k) or '').strip()}」"
                        f"vs 本次「{cur[k]}」"
                        for k in ("name", "fn", "task")
                        if str(snap.get(k) or "").strip() != cur[k]]
                    if diffs:
                        warnings.append(
                            f"同 id 重登记与开路自动入账登记快照不一致"
                            f"（{'；'.join(diffs)}），未新建、账本目标/"
                            "负责席/审查席仍为旧登记快照：须核是同活"
                            "续跑还是新活误用旧 id，新活请换登记id或"
                            "走 adjudicate 对账处置，勿重复派发")
                if warnings:
                    out["warning"] = "；".join(warnings)
                return out
        return None

    # 快路径只读：重复登记不写账本、不涨 version 制造 CAS  churn。
    hit = _existing(read_ledger(path))
    if hit:
        return hit
    owner = _owner_for_fn(fn, seat)
    reviewer = "门下" if owner == "刑部" else "刑部"
    fields = {
        "id": f"AUTO-{wid}",
        "目标": f"{task}（登记 {wid}「{name}」[{fn or '未明标部门'}]"
                "开路自动入账）",
        "授权来源": "开路自动入账（派活方登记触发，非新增授权；"
                    "原授权以派活任务书为准，待派活方核对补正）",
        "根目标及版本": "未明标（开路自动入账默认值，待派活方补正）",
        "范围/保留项": "以派活任务书为准（开路自动入账默认值，"
                       "未核范围/保留项，待派活方补正）",
        "预算": "未明标（开路自动入账默认值，不新增费用授权，待补正）",
        "验收": "待 prepare 双过+独立审回执（开路自动入账默认值，"
                "待派活方补正验收标准）",
        "负责席": owner, "审查席": reviewer, "状态": "阻塞",
        "下一动作": AUTO_LEDGER_MARK + "；派活方核对授权/范围/预算/"
                    "验收并补家族通道后跑 dispatch-prepare，登记真"
                    "在跑后迁在跑，收工迁待审送独审；登记已 "
                    "finished 的走 adjudicate 对账处置",
        "巡检时间": fmt_time(now + timedelta(hours=24)),
        "证据路径": "", "登记id": wid, "开路自动入账": True,
        "阻塞原因": AUTO_LEDGER_MARK,
    }

    def apply(doc):
        hit2 = _existing(doc)  # 锁内复检：并发首登记只建一条
        if hit2:
            # 条件2：复检命中走 no-op 不写不涨版（原照常写使 8 路
            # 并发首登记 version=8 造 CAS churn）；锁/CAS/指纹不放松。
            return LedgerNoOp(hit2)
        if find_item(doc, fields["id"]):
            raise ValueError(
                f"账本 id {fields['id']} 已被非绑定条目占用，"
                f"开路自动入账拒绝覆盖（登记 {wid} 无账，须人工对账）")
        # 复用 add_item 的字段组装口径需在同一把锁内完成，故此处
        # 按同表组装（REQUIRED_FIELDS+补满字段），不另起形状。
        item = {k: fields.get(k, "") for k in REQUIRED_FIELDS}
        item.update({
            "优先级": 100, "依赖": [], "写锁": [], "待批准": False,
            "负责家族": "", "审查家族": "",
            "负责通道": "", "审查通道": "",
            "登记id": wid, "可派": False,
            "阻塞原因": AUTO_LEDGER_MARK,
            "开路自动入账": True,
            "自动入账登记": {"id": wid, "name": name, "fn": fn,
                             "task": task, "at": fmt_time(now)},
            "任务书": "", "任务书指纹": "", "准备席位": [],
            "准备时刻": "", "准备中": "", "曾在跑": False,
            "领取": "",
            "迁移留痕": [{"at": fmt_time(now), "action": "入账",
                          "detail": "状态=阻塞；" + AUTO_LEDGER_MARK}],
            "审查回执": "", "证据待补": True,
            "创建时间": fmt_time(now), "更新时间": fmt_time(now),
        })
        doc["commitments"].append(item)
        return {"ok": True, "created": True, "existing": False,
                "worker_id": wid, "commitment_id": item["id"],
                "status": "阻塞", "auto_ledger": True,
                "owner": owner, "reviewer": reviewer,
                "note": AUTO_LEDGER_MARK}
    return mutate_ledger(path, apply)

def update_status(path, cid, to, now, next_action=None, evidence=None,
                  reason=None, worker_id=None, patrol=None,
                  workers_path=None, review_receipt=None,
                  kill_switch=None,
                  daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                  claim_token=None, learning_trigger=None,
                  learning_store=None, no_learning_scan=False,
                  quota_live=None, seat_bindings=None,
                  review_capacity=3):
    """状态迁移硬校验（刑部条件1/3/4），全部在账本锁内复检，拒绝账本不变：
    →在跑：可派=True、任务书指纹未变、准备当日有效、登记真在跑（心跳≤10分）、
    kill/单日上限未拦、非待批准；→待审：曾在跑且证据非空；
    →完成：审查回执结论明示通过（封驳回执拒绝）；→封驳返工：回执结论明示
    封驳/不通过（通过回执拒绝）；回执绑定 task_id/seat 有则校验、缺则留痕
    明标未绑定；且证据非空（焊账本刑部审条件1）。"""
    if to not in STATUSES:
        raise ValueError(f"状态非法：{to!r}，须为 {'/'.join(STATUSES)}")
    if patrol is not None and parse_time(patrol) is None:
        raise ValueError(f"巡检时间不可解析拒绝：{patrol!r}")
    # 交卷 queue 额度事实锁外预读（稳定收口7 条件1）：quota-live/
    # seat-bindings 只读一次，锁内只用已读 doc+预读事实纯计算
    # reserve_assessment，不在 mutate_ledger 锁内重读账本/quota
    # 文件、不递归调用写账路径。读不到/stale 由预检 fail-closed。
    _reserve_shared = None
    if to in ("完成", "待审"):
        _reserve_shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        cur = item.get("状态")
        # 补位续批B：锁内 Rust transition-check 单判定（迁移表/未知
        # 出口/回执结论/暂停全拦/终态），Python 只提取事实+其余护栏
        # （迁在跑登记/指纹、待审证据、回执形态与绑定）；任一拒绝
        # 账本不变。未知/非法迁移/暂停不再 Python 重判。
        rust_check = _transition_single_check(
            item, cid, "update-status", to,
            review_receipt or item.get("审查回执", ""))
        if to == "未知" and not str(reason or "").strip():
            raise ValueError(
                f"拒绝迁未知：承诺 {cid} 须 --reason 写明未知原因"
                "（如发送结果未知），账本不变")
        eff_evidence = evidence if evidence is not None \
            else item.get("证据路径", "")
        if to == "在跑":
            if claim_active(item, now):
                _check_claim_token(item, claim_token, cid)
            elif claim_expired(item, now):
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 领取租约已过期，须先 claim 回收重领"
                    "再凭新 token 迁在跑，账本不变")
            if item.get("待批准"):
                raise ValueError(f"拒绝迁在跑：承诺 {cid} 待批准，审批默认开，账本不变")
            if not item.get("可派"):
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 未过 dispatch-prepare（可派≠True），"
                    "不许绕包装器直迁在跑；先跑 dispatch-prepare 注入+闸门双过，账本不变")
            task = Path(str(item.get("任务书") or "")).expanduser()
            if not task.is_file() or not item.get("任务书指纹") \
                    or file_sha256(task) != item["任务书指纹"]:
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 可派已失效（任务书缺失或 prepare 后"
                    "被改动，指纹不一致），须重跑 dispatch-prepare，账本不变")
            prep_at = parse_time(item.get("准备时刻"))
            if prep_at is None or prep_at.astimezone(_tz()).date() \
                    != now.astimezone(_tz()).date():
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 可派已过期（准备时刻 "
                    f"{item.get('准备时刻')!r} 非当日），须重跑 dispatch-prepare，账本不变")
            blocked = guard_block_reason(path, doc, now, kill_switch,
                                         daily_spawn_limit)
            if blocked:
                raise ValueError(f"拒绝迁在跑：{blocked}，账本不变")
            wpath = Path(workers_path).expanduser() if workers_path \
                else DEFAULT_WORKERS
            workers, werr = load_workers(wpath)
            wid = worker_id or (worker_ids_of(item) or [cid])[0]
            w = next((x for x in (workers or []) if x.get("id") == wid), None)
            if werr or w is None or worker_state(w, now) != "running":
                raise ValueError(
                    f"拒绝迁在跑：登记 id {wid} 在 workers-live 非真在跑"
                    f"（{werr or ('无此登记' if w is None else '状态=' + worker_state(w, now) + ' 心跳=' + str(w.get('heartbeatAt')))}），"
                    "须先登记且心跳≤10分钟再回账在跑，账本不变")
            _bg = _batch_gate_reason(doc, cid)  # 指南11事前硬拦
            if _bg:
                raise ValueError(_bg)
        if to == "待审":
            if not item.get("曾在跑"):
                raise ValueError(
                    f"拒绝迁待审：承诺 {cid} 从未在跑（曾在跑≠True），"
                    "没跑过不许进待审，账本不变")
            if not str(eff_evidence or "").strip():
                raise ValueError(
                    f"拒绝迁待审：承诺 {cid} 证据路径为空（入账时明标待补），"
                    "先用 --evidence 补证据路径，账本不变")
        binding_note = ""
        if to in ("完成", "封驳返工"):
            receipt = review_receipt or item.get("审查回执", "")
            # 回执结论判定归 Rust 单判定（回滚时 Python 原判定同判）；
            # 此处只验形态与绑定 task_id/seat（焊账本刑部审条件1）。
            rerr, binding_note = _receipt_binding(
                receipt, cid, item.get("审查席"))
            if rerr:
                raise ValueError(
                    f"拒绝迁{to}：承诺 {cid} {rerr}，须 --review-receipt 给"
                    "独立审查回执（非空、JSON 可解析、schema=console-receipt/v1、"
                    "result 非空，且结论"
                    + ("明示通过" if to == "完成" else "明示封驳/不通过")
                    + "），账本不变")
            if not str(eff_evidence or "").strip():
                raise ValueError(
                    f"拒绝迁{to}：承诺 {cid} 证据路径为空，账本不变")
        item["状态"] = to
        item["更新时间"] = fmt_time(now)
        _trace(item, now, f"update-status {cur}→{to}",
               (reason or "") + (f"；{binding_note}" if binding_note else "")
               + f"；{_transition_check_note(rust_check)}")
        if to in ("待审", "完成", "封驳返工", "阻塞", "未知"):
            item["领取"] = ""  # 领取凭据随阶段结束失效（留痕在迁移留痕）
        if next_action is not None:
            item["下一动作"] = next_action
        if evidence is not None:
            item["证据路径"] = evidence
            item["证据待补"] = not str(evidence or "").strip()
        if patrol is not None:
            item["巡检时间"] = patrol
        if worker_id is not None:
            item["登记id"] = worker_id
        if review_receipt is not None:
            item["审查回执"] = review_receipt
        if to == "阻塞":
            item["阻塞原因"] = reason or item.get("阻塞原因") or "未写明（巡检点名）"
            item["可派"] = False
        elif cur == "阻塞":
            item["阻塞原因"] = ""
        if to in ("待审", "完成", "封驳返工"):
            item["可派"] = False
        if to == "在跑":
            item["可派"] = False
            item["曾在跑"] = True
            day = now.astimezone(_tz()).date().isoformat()
            daily = doc["meta"].setdefault("daily_spawn", {})
            daily[day] = int(daily.get(day, 0)) + 1
            item["派发日期"] = day
        result = dict(item)
        result["rustCheck"] = rust_check
        result["engine"] = "rust" if rust_check == "ok" else "python"
        result["degraded"] = rust_check != "ok"
        # 批次完成自动补位闸（2026-12-19 断档教训）：交卷/迁完成同轮
        # 算队列储备，目标未完成且无在跑无可派储备即在结果里大声警告，
        # 汇报前必须先入账至少一批待派储备，不许交完就停等追问。
        # 稳定收口7 条件1：与 refill-plan 同一预检真口径（额度/家族/
        # 依赖/锁/审查容量/claim/暂停/待批准/kill/单日上限），锁内只用
        # 已读 doc+锁外预读 quota/bindings 事实纯计算；额度全挡时
        # reserve_needed/warning 不静默，quota 读不到/stale fail-closed。
        if to in ("完成", "待审"):
            _unf = [str(i.get("id")) for i in doc["commitments"]
                    if i.get("状态") != "完成" and not is_paused(i)]
            _run = sum(1 for i in doc["commitments"]
                       if i.get("状态") == "在跑" and not is_paused(i))
            _pend = sum(1 for i in doc["commitments"]
                        if i.get("状态") == "待派" and not is_paused(i)
                        and not i.get("待批准"))
            _kill = Path(kill_switch).expanduser() if kill_switch \
                else default_kill_switch(path)
            _assess = reserve_assessment(
                doc, _run, now, kill_on=_kill.exists(),
                shared=_reserve_shared,
                review_capacity=review_capacity,
                daily_spawn_limit=daily_spawn_limit)
            result["queue"] = {
                "ledger_running": _run,
                "ledger_pending": _pend,
                "unfinished_ids": _unf,
                "target_reserve_batches": 1,
                **_assess}
            if _assess["reserve_needed"]:
                result["queue_reserve_warning"] = (
                    "队列断档报警：本批交完后目标仍未完成（"
                    + "、".join(_unf) + "）但无在跑、无可派储备（"
                    + (f"名义待派池 {_assess['nominal_pool_count']} 条"
                       "全被挡，挡因见 queue.skipped"
                       if _assess["reserve_blocked"] else "待派池空")
                    + "，refill 预检真口径）；"
                    "汇报完成前必须先生成至少一批待派储备入账并派发"
                    "（全被挡则拆可做子项/等额度重置明标/更新阻塞并报绽），"
                    "不许交完就停")
            elif _assess["reserve_blocked"]:
                result["queue_reserve_warning"] = (
                    "下一批储备全被挡警告：" + _assess["warning"])
        return result
    result = mutate_ledger(path, apply)
    if to in ("完成", "封驳返工"):
        result["learning_scan"] = _learning_auto_scan(
            path, cid, to, now, trigger=learning_trigger,
            store=learning_store, flag_off=no_learning_scan)
    return result

def update_fields(path, cid, now, reason=None, next_action=None,
                  patrol=None, block_reason=None, owner=None, reviewer=None,
                  owner_family=None, owner_channel=None,
                  reviewer_family=None, reviewer_channel=None,
                  expected_version=None, expected_fingerprint=None):
    """原地更新下一动作/巡检/阻塞原因/负责审查席及家族通道（稳定收口13，
    刑部条件4）：阻塞条目不必迁待派或手改账本即可更新。全部校验在
    mutate_ledger 锁内，任一拒绝 fn 抛错不写、账本不变；CAS 走
    mutate_ledger 的 expected_version/expected_fingerprint。
    护栏：reason 必填非空、至少一个字段、各字段 strip 后非空、patrol
    可解析、block_reason 仅状态=阻塞、无实际变化拒绝；完成/未知拒绝
    （未知只许 adjudicate）、暂停条目拒绝且更新后副本（含留痕）变暂停
    也拒绝（is_paused 前后双查，防借改字段洗掉/引入暂停关键词）。
    改负责席仅待派/阻塞、非曾在跑、无活跃 claim，且须同批给
    owner_family+owner_channel；改审查席仅待派/阻塞/在跑/封驳返工，
    须同批给 reviewer_family+reviewer_channel；家族/通道单独变更
    视同改席、同受状态限制。席位/家族/通道任一变更后负责席≠审查席、
    负责家族≠审查家族（任一家族为空拒绝改席类变更）、通道禁 codex，
    并清可派/准备时刻/任务书指纹/准备席位（与 prepare 失败收尾同
    口径，保留任务书路径），旧 prepare 失效须重跑 dispatch-prepare。
    返工（刑部审稳定收口13封驳）：席位/家族/通道比较在本函数内强
    规范化——_norm_text 全角转半角+小写+去分隔符，家族叠加
    _FAMILY_KEY_ALIASES/_PROVIDER_ALIASES 别名表（反重力/gemini/
    antigravity、智谱/zai/glm、moonshot/kimi 等同族），通道规范化后
    含 codex 子串即拒（Ｃｏｄｅｘ/openai-codex 等变体同拦），席位按
    别名表 slug 集合判同席（工部={gongbu-1,gongbu-2}，与
    gate-dispatch SEAT_NAME_TO_SLUGS 同口径）。不动共享 _norm_family
    （prepare/quota 与 Rust 单判定口径），故无 Rust 矩阵牵连。暂停
    双查用未截断 detail 构造副本，长 reason 尾部暂停词同样拒绝。
    返工2（刑部复审封驳）：_strong_norm 内加繁→简映射（席位/家族
    别名表用字全量核：書門禮戶審關譜連體種，其余中下尚吏兵刑工
    太子星辰大地美把清言月之暗面反重力省席部深求接家族本繁简同形
    无须映射；中書/門下/禮部/戶部/尚書/審美把關/智譜清言/連接同判），
    NFKD 分解后去 Cf 格式符（含 U+2063）/Cc 控制符/组合标记
    Mn·Mc·Me（含 U+0301，预组合 ó 同归一）及空白填充符，家族补
    「清言」→glm。仅比较用、不改落账原值。
    返工3（刑部再复审封驳）：_seat_slugs 精确键优先（工部一席/
    工部二席等表内形不变、不同席口径不破），未命中依次剥后缀
    「一席」「二席」「席」再查别名（礼部一席→礼部、审美把关席→
    审美把关、反重力席→反重力、星辰席→星辰），剥后命中才取
    slug、仍未命中维持原 slug；异体映射补戸→户、関/闗→关、
    闁→门，并全量自查席位/家族用字异体补淸→清、闇→暗、
    尙→尚、蓆→席（繁简/日式新字体/常用异体同判，如戸部/
    審美把関/闁下/尙書/淸言/月之闇面/礼部一蓆），其余用字
    繁简同形，冷僻异体按残余记录不无限追。"""
    import copy
    import unicodedata

    # 繁体/日式新字体/常用异体 -> 简体（仅席位/家族词表用字全量
    # 自查：戶戸、關関闗、門闁、禮、書、審、譜、連、體、種、
    # 淸、闇、尙、蓆；其余用字繁简同形，冷僻异体残余不追）。
    _trad_to_simp = str.maketrans({
        "書": "书", "門": "门", "闁": "门", "禮": "礼", "戶": "户",
        "戸": "户", "審": "审", "關": "关", "関": "关", "闗": "关",
        "譜": "谱", "連": "连", "體": "体", "種": "种", "淸": "清",
        "闇": "暗", "尙": "尚", "蓆": "席",
    })
    _blank_fillers = "\u115f\u1160\u3164\uffa0\u2800"

    def _strong_norm(v):
        t = unicodedata.normalize("NFKD", str(v or ""))
        t = "".join(ch for ch in t
                    if unicodedata.category(ch) not in ("Cf", "Cc")
                    and not unicodedata.category(ch).startswith("M")
                    and ch not in _blank_fillers)
        t = _norm_text(t).translate(_trad_to_simp)
        return "".join(ch for ch in t
                       if ch not in "()[]{}<>「」『』【】\"'“”‘’")

    _fam_alias = {}
    for _table in (_PROVIDER_ALIASES, _FAMILY_KEY_ALIASES):
        for _k, _v in _table.items():
            _fam_alias[_strong_norm(_k)] = _strong_norm(_v)
    _fam_alias.update({
        "智谱": "glm", "清言": "glm", "zhipu": "glm", "moonshot": "kimi",
        "月之暗面": "kimi", "claude": "claudecode",
    })
    _fam_prefix = (
        ("geminicli", "geminicli"), ("minimax", "minimax"),
        ("antigravity", "antigravity"), ("gemini", "antigravity"),
        ("moonshot", "kimi"), ("kimi", "kimi"), ("glm", "glm"),
        ("zhipu", "glm"), ("claude", "claudecode"),
        ("deepseek", "deepseek"), ("qwen", "qwen"),
        ("openai", "openai"), ("gpt", "openai"), ("muse", "musehost"),
    )

    def _strong_family(v):
        t = _strong_norm(v)
        for suf in ("连接", "family", "家族"):
            if t.endswith(suf):
                t = t[: -len(suf)]
        if not t:
            return ""
        if t in _fam_alias:
            return _fam_alias[t]
        if "智谱" in t or "清言" in t:
            return "glm"
        if "反重力" in t:
            return "antigravity"
        if "月之暗面" in t:
            return "kimi"
        for pre, key in _fam_prefix:
            if t.startswith(pre):
                return key
        return t

    # 席位别名 -> slug 集合（与 gate-dispatch SEAT_NAME_TO_SLUGS 同
    # 口径：双席部门泛称含两席，任一交集即同席；_BINDING_SEAT_ALIASES
    # 的一席/二席/吏部/礼部映射并入）。键经 _strong_norm 归一，
    # 全角/大小写/分隔符变体同判。
    _seat_alias_raw = {
        "muse": ["muse"], "太子": ["taizi"], "taizi": ["taizi"],
        "星辰": ["zhongshu-1"], "中书一席": ["zhongshu-1"],
        "中书省一席": ["zhongshu-1"], "zhongshu-1": ["zhongshu-1"],
        "大地": ["zhongshu-2"], "中书二席": ["zhongshu-2"],
        "中书省二席": ["zhongshu-2"], "zhongshu-2": ["zhongshu-2"],
        "中书": ["zhongshu-1", "zhongshu-2"],
        "中书省": ["zhongshu-1", "zhongshu-2"],
        "门下": ["menxia"], "门下省": ["menxia"], "opus": ["menxia"],
        "menxia": ["menxia"],
        "尚书": ["shangshu"], "尚书省": ["shangshu"],
        "shangshu": ["shangshu"],
        "吏部": ["libu-li"], "libu-li": ["libu-li"],
        "礼部": ["libu-li2"], "libu-li2": ["libu-li2"],
        "户部": ["hubu"], "hubu": ["hubu"],
        "反重力": ["bingbu-1"], "兵部一席": ["bingbu-1"],
        "bingbu-1": ["bingbu-1"],
        "深求": ["bingbu-2"], "兵部二席": ["bingbu-2"],
        "bingbu-2": ["bingbu-2"],
        "兵部": ["bingbu-1", "bingbu-2"],
        "刑部": ["xingbu"], "kimi": ["xingbu"], "xingbu": ["xingbu"],
        "审美把关": ["gongbu-1"], "工部一席": ["gongbu-1"],
        "gongbu-1": ["gongbu-1"],
        "sonnet": ["gongbu-2"], "工部二席": ["gongbu-2"],
        "gongbu-2": ["gongbu-2"],
        "工部": ["gongbu-1", "gongbu-2"],
    }
    for _k, _v in _BINDING_SEAT_ALIASES.items():
        _seat_alias_raw.setdefault(_k, [_v])
    _seat_alias = {_strong_norm(k): {_strong_norm(s) for s in v}
                   for k, v in _seat_alias_raw.items()}

    def _seat_slugs(v):
        t = _strong_norm(v)
        if not t:
            return set()
        if t in _seat_alias:
            return _seat_alias[t]
        # 精确未命中才剥席位后缀再查（刑部再复审封驳：单席部门
        # 「礼部一席/门下一席/审美把关席/反重力席」等后缀形此前
        # 不在别名表、同席放行）。精确优先保工部一席≠工部二席；
        # 逐层剥「一席」「二席」「席」（工部一席席→工部一席），
        # 剥后命中才取其 slug 集，仍未命中维持原 slug 不误并。
        cur = t
        while True:
            for suf in ("一席", "二席", "席"):
                if cur.endswith(suf) and len(cur) > len(suf):
                    cur = cur[: -len(suf)]
                    break
            else:
                return {t}
            if cur in _seat_alias:
                return _seat_alias[cur]
    field_map = [
        ("下一动作", next_action), ("巡检时间", patrol),
        ("阻塞原因", block_reason), ("负责席", owner),
        ("审查席", reviewer), ("负责家族", owner_family),
        ("负责通道", owner_channel), ("审查家族", reviewer_family),
        ("审查通道", reviewer_channel),
    ]
    provided = [(k, v) for k, v in field_map if v is not None]
    owner_side = ("负责席", "负责家族", "负责通道")
    reviewer_side = ("审查席", "审查家族", "审查通道")
    seat_class = owner_side + reviewer_side

    def apply(doc):
        if not str(reason or "").strip():
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 须 --reason 写明更新理由"
                "（必填非空），账本不变")
        if not provided:
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 至少给一个字段"
                "（--next/--patrol/--block-reason/--owner/--reviewer/"
                "--owner-family/--owner-channel/--reviewer-family/"
                "--reviewer-channel），账本不变")
        proposed = {}
        for k, v in provided:
            if not isinstance(v, str) or not v.strip():
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 字段 {k} 须非空字符串，"
                    "账本不变")
            proposed[k] = v.strip()
        if "巡检时间" in proposed \
                and parse_time(proposed["巡检时间"]) is None:
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 巡检时间不可解析"
                f" {proposed['巡检时间']!r}（须 ISO 时刻），账本不变")
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        cur = item.get("状态")
        if cur == "完成":
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态=完成（终态），"
                "不许原地更新，账本不变")
        if cur == "未知":
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态=未知，未知只许 "
                "adjudicate 对账裁定，不许原地更新，账本不变")
        if is_paused(item):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 属暂停项目，暂停条目"
                "不许原地更新（解除暂停只许绽令改条目），账本不变")
        if "阻塞原因" in proposed and cur != "阻塞":
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态={cur}，阻塞原因"
                "仅状态=阻塞时可改，账本不变")
        changed = {k: [item.get(k, ""), v] for k, v in proposed.items()
                   if item.get(k, "") != v}
        if not changed:
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 所给字段与账本现值全同、"
                "无实际变化，账本不变")
        # 改席同批家族+通道（防家族/通道残留旧席）；家族/通道单独
        # 变更视同改席，同受下方状态限制。
        if "负责席" in changed and (owner_family is None
                                    or owner_channel is None):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 改负责席须同批给 "
                "--owner-family 与 --owner-channel（防家族通道残留旧席），"
                "账本不变")
        if "审查席" in changed and (reviewer_family is None
                                    or reviewer_channel is None):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 改审查席须同批给 "
                "--reviewer-family 与 --reviewer-channel"
                "（防家族通道残留旧席），账本不变")
        if any(k in changed for k in owner_side):
            if cur not in ("待派", "阻塞"):
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 状态={cur}，负责席/"
                    "家族/通道仅状态待派/阻塞可改，账本不变")
            if item.get("曾在跑"):
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 曾在跑，负责席/"
                    "家族/通道不许原地改（防绕预检换施工方），账本不变")
            if claim_active(item, now):
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 有活跃独占领取，"
                    "负责席/家族/通道不许原地改，账本不变")
        if any(k in changed for k in reviewer_side) \
                and cur not in ("待派", "阻塞", "在跑", "封驳返工"):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态={cur}，审查席/"
                "家族/通道仅状态待派/阻塞/在跑/封驳返工可改，账本不变")
        seat_changed = any(k in changed for k in seat_class)
        if seat_changed:
            eff = {k: proposed.get(k, item.get(k, "")) for k in seat_class}
            # 强规范化判同席：全角/大小写/分隔符归一 + 别名 slug
            # 集合交集（工部 vs gongbu-1、工部一席 vs ＧＯＮＧＢＵ－１
            # 等变体同席拒，刑部审稳定收口13封驳点3）。
            oseats = _seat_slugs(eff["负责席"])
            rseats = _seat_slugs(eff["审查席"])
            if not oseats or not rseats or oseats & rseats:
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 更新后负责席与审查席"
                    "须非空且不同席（施工不自审），账本不变")
            # 家族强规范化：_family_key 别名表 + 全角归一（反重力/
            # gemini vs antigravity、ＭｉｎｉＭａｘ vs MiniMax、智谱/
            # zai vs GLM 等同族拒，封驳点2/6）。
            ofam = _strong_family(eff["负责家族"])
            rfam = _strong_family(eff["审查家族"])
            if not ofam or not rfam:
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 负责家族/审查家族"
                    "有一边为空，拒绝改席类变更（家族须齐全才许改席），"
                    "账本不变")
            if ofam == rfam:
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 更新后负责家族与"
                    "审查家族同家族，拒绝改席类变更，账本不变")
            for label in ("负责家族", "审查家族"):
                if "codex" in _strong_norm(eff[label]):
                    raise ValueError(
                        f"拒绝 update-fields：承诺 {cid} {label}为 codex"
                        "（禁走 Codex），拒绝改席类变更，账本不变")
            # 通道强规范化后含 codex 子串即拒（Ｃｏｄｅｘ/
            # openai-codex/ＣＯＤＥＸ-ＣＬＩ 等变体同拦，封驳点1）；
            # 通道规范化后为空（纯分隔符）同样拒绝。
            for label in ("负责通道", "审查通道"):
                chan = _strong_norm(eff[label])
                if not chan:
                    raise ValueError(
                        f"拒绝 update-fields：承诺 {cid} {label}为空，"
                        "拒绝改席类变更，账本不变")
                if "codex" in chan:
                    raise ValueError(
                        f"拒绝 update-fields：承诺 {cid} {label}为 codex"
                        "（禁走 Codex），拒绝改席类变更，账本不变")
        detail = "理由：" + str(reason).strip() + "".join(
            f"；{k}：{old!r}→{new!r}" for k, (old, new) in changed.items())
        if seat_changed:
            detail += ("；席位/家族/通道变更，旧 prepare 失效"
                       "（清可派/准备时刻/任务书指纹/准备席位），"
                       "须重跑 dispatch-prepare")
        # 更新后副本（含将写入的留痕）暂停双查：理由/新值引入暂停
        # 关键词同样拒绝，防条目被原地更新洗成暂停或借更新解暂停。
        candidate = copy.deepcopy(item)
        candidate.update(proposed)
        if seat_changed:
            candidate["可派"] = False
            candidate["准备时刻"] = ""
            candidate["任务书指纹"] = ""
            candidate["准备席位"] = []
        candidate["更新时间"] = fmt_time(now)
        # 双查副本留痕用未截断 detail（刑部审稳定收口13封驳点4）：
        # _trace 落痕截断 500 字，长 reason 尾部暂停词若只查截断后
        # 副本会被漏放；此处先以完整 detail 查 is_paused 再落痕截断。
        candidate.setdefault("迁移留痕", []).append(
            {"at": fmt_time(now), "action": "update-fields",
             "detail": detail})
        if is_paused(candidate):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 更新后将属暂停项目"
                "（新值/理由含暂停关键词），不许借原地更新引入或洗掉"
                "暂停标识，账本不变")
        item.update(proposed)
        if seat_changed:
            item["可派"] = False
            item["准备时刻"] = ""
            item["任务书指纹"] = ""
            item["准备席位"] = []
        item["更新时间"] = fmt_time(now)
        _trace(item, now, "update-fields", detail)
        result = dict(item)
        result["changed"] = changed
        return result
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

def record_delivery(path, cid, at, channel, evidence, now,
                    recorded_by=None, reason=None,
                    expected_version=None, expected_fingerprint=None):
    """登记送达（指南落地16建入口、17收紧）：仅状态=完成可记（未知/
    未完成/暂停拒绝），写「送达时间」+「送达记录」[{at,channel,
    evidence,reason?,recorded_by?}] 两处一致+迁移留痕，不回填历史
    假送达、不手改账本。--at ISO 必填可解析（无时区按 +08、归一
    到秒），不晚于 now+60 秒容差（容差内未来须明标入记录/留痕）；
    审查回执 at 可读时送达须 ≥回执 at，不可读明标未核。--channel
    必填，--evidence/--reason 至少一必填留痕。同值（at+channel+
    evidence+reason 全等）幂等成功账本不变（LedgerNoOp 不涨版）；
    异值冲突拒绝不追加第二条不改写；既有送达字段单侧/不一致/
    畸形拒绝洗白补齐、先对账。全部校验 mutate_ledger 锁内+CAS。"""
    def apply(doc):
        import copy
        if not isinstance(channel, str) or not channel.strip():
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} --channel 送达渠道"
                "须非空，账本不变")
        ev = evidence.strip() if isinstance(evidence, str) else ""
        rs = reason.strip() if isinstance(reason, str) else ""
        if (evidence is not None and not ev) or (reason is not None
                                                 and not rs):
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} --evidence/--reason"
                "给了就须非空，账本不变")
        if not ev and not rs:
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} 须 --evidence 证据"
                "或 --reason 理由至少一留痕，账本不变")
        if recorded_by is not None and (not isinstance(recorded_by, str)
                                        or not recorded_by.strip()):
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} --by 登记席给了"
                "就须非空，账本不变")
        raw_at = parse_time(at)
        if raw_at is None:
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} --at 不可解析 {at!r}"
                "（须 ISO 时刻），账本不变")
        at_dt = parse_time(fmt_time(raw_at))  # 归一 +08 到秒，两处同串
        # 指南落地17返工（刑部conditional1）：未来容差/回执时序用截断前
        # raw_at 比较，归一秒只存储——亚秒截断曾放行 now+60.9。
        future_sec = (raw_at - now).total_seconds()
        if future_sec > RECORD_FUTURE_TOLERANCE_SEC:
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} --at {raw_at.isoformat()}"
                f" 晚于 now {fmt_time(now)} 超 "
                f"{RECORD_FUTURE_TOLERANCE_SEC} 秒容差"
                "（未来送达不登记），账本不变")
        item = _record_item_or_refuse(doc, cid, "record-delivery")
        if item.get("状态") != "完成":
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} 状态="
                f"{item.get('状态')!r} 非完成，未知/未完成不记送达"
                "（审过完成才送达，防未交付先记账），账本不变")
        chan = channel.strip()
        records = item.get("送达记录")
        primary = item.get("送达时间")
        alias = item.get("delivered_at")
        has_records = records not in (None, [])
        has_primary = primary not in (None, "")
        has_alias = alias not in (None, "")
        if has_records or has_primary or has_alias:
            # 既有送达：须双处齐全互一致才认；单侧/不一致/畸形不洗白。
            # 16返工同类自查：时刻/渠道/证据须字符串原值，数字等
            # 非字符串不靠 str()/parse_time 强转蒙混过形状校验。
            primary_dt = parse_time(primary) \
                if has_primary and isinstance(primary, str) else None
            alias_dt = parse_time(alias) \
                if has_alias and isinstance(alias, str) else None
            entries_ok = has_records and isinstance(records, list) \
                and all(isinstance(r, dict)
                        and isinstance(r.get("at"), str)
                        and parse_time(r.get("at")) is not None
                        and isinstance(r.get("channel"), str)
                        and r.get("channel").strip()
                        and ("evidence" not in r
                             or isinstance(r.get("evidence"), str))
                        and ("reason" not in r
                             or isinstance(r.get("reason"), str))
                        and ((isinstance(r.get("evidence"), str)
                              and r.get("evidence").strip())
                             or (isinstance(r.get("reason"), str)
                                 and r.get("reason").strip()))
                        and ("recorded_by" not in r
                             or (isinstance(r.get("recorded_by"), str)
                                 and r.get("recorded_by").strip()))
                        for r in records)
            consistent = entries_ok and primary_dt is not None \
                and primary_dt == max(parse_time(r.get("at"))
                                      for r in records) \
                and (not has_alias or alias_dt == primary_dt)
            if not consistent:
                raise ValueError(
                    f"拒绝 record-delivery：承诺 {cid} 既有送达字段"
                    "单侧/不一致/畸形（送达时间/delivered_at/送达记录"
                    "须双处齐全互一致），不洗白补齐、先对账裁定，"
                    "账本不变")
            for r in records:
                if parse_time(r.get("at")) == at_dt \
                        and str(r.get("channel", "")).strip() == chan \
                        and str(r.get("evidence", "")).strip() == ev \
                        and str(r.get("reason", "")).strip() == rs:
                    result = copy.deepcopy(item)
                    result["recorded"] = copy.deepcopy(r)
                    result["idempotent"] = True
                    result["note"] = ("同值重复登记幂等成功，账本不变"
                                      "（不追加记录、不涨版本）")
                    return LedgerNoOp(result)
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} 已有送达记录"
                f"（送达时间 {fmt_time(primary_dt)}），本次 at/channel/"
                "evidence/reason 与既有异值冲突，不追加第二条不改写，"
                "账本不变")
        receipt_at, receipt_note = _delivery_receipt_at(item, path)
        if receipt_at is not None and raw_at < receipt_at:
            raise ValueError(
                f"拒绝 record-delivery：承诺 {cid} 送达 "
                f"{raw_at.isoformat()} 早于审查回执 at "
                f"{receipt_at.isoformat()}（审过才送达），账本不变")
        entry = {"at": fmt_time(at_dt), "channel": chan, "evidence": ev}
        if rs:
            entry["reason"] = rs
        if recorded_by is not None:
            entry["recorded_by"] = recorded_by.strip()
        future_note = ""
        if future_sec > 0:
            future_note = (f"送达 at 晚于登记时刻约 {future_sec:.0f} 秒"
                           f"（≤{RECORD_FUTURE_TOLERANCE_SEC} 秒容差明标）")
            entry["未来容差明标"] = future_note
        detail = (f"送达 at={entry['at']} channel={chan} "
                  f"evidence={ev}"
                  + (f" reason={rs}" if rs else "")
                  + (f" recorded_by={entry['recorded_by']}"
                     if "recorded_by" in entry else "")
                  + f"；{receipt_note}"
                  + (f"；{future_note}" if future_note else ""))

        def _mut(cand):
            cand["送达记录"] = [entry]
            cand["送达时间"] = entry["at"]
            cand["更新时间"] = fmt_time(now)
        _record_candidate_paused_refuse(item, _mut, detail, now, cid,
                                        "record-delivery")
        _mut(item)
        _trace(item, now, "record-delivery", detail)
        result = copy.deepcopy(item)
        result["recorded"] = entry
        result["idempotent"] = False
        return result
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

def record_intervention(path, cid, kind, by, note, now, at=None,
                        expected_version=None,
                        expected_fingerprint=None, force_new=False):
    """登记干预（指南落地16）：追加「干预记录」并同步「干预次数」
    =len（恒一致），供 guide_metrics.intervention_assessment 按
    定义算干预次数。状态不限，暂停拒绝；kind 白名单、by/note
    非空、at 缺省 now 且不晚于 now+容差；既有次数与记录矛盾/
    有次数无记录拒绝先对账，不静默改写历史计数。16返工（刑部
    conditional两条件）：英文 alias interventions 在场且非
    None/空列表拒绝登记先对账（读侧先认干预记录，登记将静默
    遮蔽 alias 历史）；既有干预记录条目形状校验（at 可解析
    ISO 字符串、kind 原值在白名单、by/note 非空字符串），
    畸形条目拒绝不计数不覆盖，账本不变。
    指南落地18同值幂等：既有记录已有完全同值条目（at 归一
    +08 到秒后同刻——naive 按 +08、纯日期午夜 +08、Z/异偏移
    按时刻值比；kind/by/note strip 后全等）时默认幂等成功
    不追加、账本不变不涨版、结果明标 idempotent（重试须带
    同一 --at，缺省 now 跨秒重试非同值照常追加）。合法同值
    两次真干预默认会被幂等吞掉，显式区分办法选 --force-new
    （force_new=True 照常追加、留痕按追加前是否存在同值条目
    分档明标——有同值写同值真干预、无同值写无同值条目，
    异值 force 不谎称同值；不选改
    note 区分——note 是语义内容，造假区分污染记录且重试方
    未必能改）。注意 --force-new 本身无幂等：带 force 重试
    会再追加一条，幂等重试勿带 force。"""
    def apply(doc):
        import copy
        kind_s = kind.strip() if isinstance(kind, str) else ""
        if kind_s not in INTERVENTION_KINDS:
            raise ValueError(
                f"拒绝 record-intervention：承诺 {cid} --kind {kind!r} "
                f"不在白名单 {'|'.join(INTERVENTION_KINDS)}，账本不变")
        if not isinstance(by, str) or not by.strip():
            raise ValueError(
                f"拒绝 record-intervention：承诺 {cid} --by 登记席"
                "须非空，账本不变")
        if not isinstance(note, str) or not note.strip():
            raise ValueError(
                f"拒绝 record-intervention：承诺 {cid} --note 说明"
                "须非空，账本不变")
        at_dt = now if at is None else _record_at_or_refuse(
            at, now, cid, "record-intervention")
        item = _record_item_or_refuse(doc, cid, "record-intervention")
        # 16返工条件1：alias interventions 历史不静默遮蔽。读侧
        # intervention_assessment 先认「干预记录」其次 alias，
        # alias 在场（非 None/空列表）时登记新记录会让 alias
        # 历史从指标消失且无 gaps 点名——拒绝先对账，不静默合并。
        alias = item.get("interventions")
        if alias is not None and alias != []:
            if isinstance(alias, list):
                raise ValueError(
                    f"拒绝 record-intervention：承诺 {cid} 既有英文 "
                    f"alias「interventions」{len(alias)} 条历史在场，"
                    "登记「干预记录」将静默遮蔽 alias 历史，先对账"
                    "迁移/裁定，不静默合并，账本不变")
            raise ValueError(
                f"拒绝 record-intervention：承诺 {cid} 既有英文 "
                "alias「interventions」畸形（非列表），先对账不"
                "静默遮蔽，账本不变")
        records = item.get("干预记录")
        if records is None:
            records = []
        if not isinstance(records, list) or any(
                not isinstance(r, dict) for r in records):
            raise ValueError(
                f"拒绝 record-intervention：承诺 {cid} 既有「干预记录」"
                "畸形（非列表/条目非对象），先对账不覆盖，账本不变")
        # 16返工条件2：既有条目形状校验，垃圾 dict 不照计次数。
        for _i, r in enumerate(records):
            if not isinstance(r.get("at"), str) \
                    or parse_time(r.get("at")) is None \
                    or r.get("kind") not in INTERVENTION_KINDS \
                    or not isinstance(r.get("by"), str) \
                    or not r.get("by").strip() \
                    or not isinstance(r.get("note"), str) \
                    or not r.get("note").strip():
                raise ValueError(
                    f"拒绝 record-intervention：承诺 {cid} 既有"
                    f"「干预记录」第{_i + 1}条畸形（at 须可解析 ISO "
                    "字符串、kind 须原值在白名单 "
                    f"{'|'.join(INTERVENTION_KINDS)}、by/note 须非空"
                    "字符串），先对账不覆盖不计数，账本不变")
        counted = item.get("干预次数")
        if counted is not None:
            if isinstance(counted, bool) or not isinstance(counted, int) \
                    or counted < 0:
                raise ValueError(
                    f"拒绝 record-intervention：承诺 {cid} 既有"
                    "「干预次数」畸形（非非负整数），先对账，账本不变")
            if counted != len(records):
                raise ValueError(
                    f"拒绝 record-intervention：承诺 {cid} 既有干预次数"
                    f"={counted} 与干预记录 {len(records)} 条矛盾"
                    "（含 有次数无记录），先对账不静默改写，账本不变")
        entry = {"at": fmt_time(at_dt), "kind": kind_s,
                 "by": by.strip(), "note": note.strip()}
        # 指南落地18：同值幂等（校验全过后、追加前）。at 按时刻
        # 值归一 +08 到秒比，异偏移/Z/naive 同刻判等；亚秒差异
        # 归秒后同值亦幂等（真区分走 --force-new）。同值存在与否
        # 无条件先算（18返工刑部条件1）：force 留痕据此分两档，
        # 异值 force 不谎称同值真干预。
        _same = next((r for r in records
                      if fmt_time(parse_time(r["at"])) == entry["at"]
                      and r["kind"] == kind_s
                      and r["by"].strip() == entry["by"]
                      and r["note"].strip() == entry["note"]), None)
        if _same is not None and not force_new:
            result = copy.deepcopy(item)
            result["recorded"] = copy.deepcopy(_same)
            result["idempotent"] = True
            result["note"] = (
                "同值（at归一/kind/by/note全等）重复登记幂等"
                "成功，账本不变（不追加记录、不涨版本）；"
                "合法同值真干预须 --force-new 显式追加")
            return LedgerNoOp(result)
        if force_new and _same is not None:
            _force_detail = ("；--force-new 同值真干预显式追加"
                             "（默认同值幂等不追加，带 force "
                             "重试会再追加）")
        elif force_new:
            _force_detail = ("；--force-new 显式追加（无同值条目；"
                             "带 force 重试会再追加）")
        else:
            _force_detail = ""
        detail = (f"干预 kind={kind_s} by={entry['by']} "
                  f"at={entry['at']} note={entry['note']}"
                  + _force_detail)

        def _mut(cand):
            cand["干预记录"] = list(records) + [entry]
            cand["干预次数"] = len(records) + 1
            cand["更新时间"] = fmt_time(now)
        _record_candidate_paused_refuse(item, _mut, detail, now, cid,
                                        "record-intervention")
        _mut(item)
        _trace(item, now, "record-intervention", detail)
        result = copy.deepcopy(item)
        result["recorded"] = entry
        result["idempotent"] = False
        return result
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

def claim_item(path, cid, holder, now, lease_seconds=900,
               expected_version=None, expected_fingerprint=None):
    """原子独占领取：仅待派、非暂停/待批准/未知；活跃租约重复触发拒绝
    （只能对账不能重派）；过期租约回收重领并留痕。返回含 token 的凭据
    （token 只在返回值出现一次，账本只存 sha256）。"""
    param_reason = _claim_params_reject(holder, lease_seconds)
    if param_reason:
        raise ValueError(param_reason)
    token = uuid.uuid4().hex

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        # 补位批B：锁内 Rust claim-check 单判定（全量矩阵零不一致后切换），
        # Python 只提取事实+唯一写者落盘；CLAIM_RUST_CHECK=0 回滚纯 Python
        # 原判定并明标降级非等价。任一拒绝账本不变。
        rust_check, rust_error, rust_reclaimed = _rust_claim_check(
            item, holder, now, lease_seconds)
        if rust_check == "rejected":
            raise ValueError(
                f"Rust claim-check 拒绝 claim：承诺 {cid} {rust_error}")
        if rust_check == "disabled":
            reason = _claim_reject_reason(item, cid, now)
            if reason:
                raise ValueError(
                    reason + "（CLAIM_RUST_CHECK=0 回滚纯 Python，"
                    "降级运行非等价）")
            reclaimed = claim_expired(item, now)
        else:
            reclaimed = bool(rust_reclaimed)
        _bg = _batch_gate_reason(doc, cid)  # 指南11事前硬拦（锁内）
        if _bg:
            raise ValueError(_bg)
        if reclaimed:
            old = claim_of(item)
            _trace(item, now, "领取过期回收",
                   f"原领取 {old.get('holder')} 租约至 {old.get('expires_at')} 已过期，回收重领")
        try:
            prev_reclaims = max(0, int(claim_of(item).get("reclaims", 0)))
        except (TypeError, ValueError):
            prev_reclaims = 0
        item["领取"] = {
            "holder": str(holder), "token_hash": _token_hash(token),
            "claimed_at": fmt_time(now), "heartbeat_at": fmt_time(now),
            "expires_at": fmt_time(now + timedelta(seconds=int(lease_seconds))),
            "lease_seconds": int(lease_seconds),
            "reclaims": prev_reclaims + (1 if reclaimed else 0),
        }
        item["更新时间"] = fmt_time(now)
        judge_note = ("claim判定=rust单判定" if rust_check == "ok" else
                      "claim判定=disabled（CLAIM_RUST_CHECK=0 回滚纯 Python，"
                      "降级非等价）")
        _trace(item, now, "claim 独占领取",
               f"holder={holder} 租约{lease_seconds}秒"
               f"{'（过期回收）' if reclaimed else ''}；{judge_note}")
        return {"id": cid, "holder": str(holder), "claim_token": token,
                "expires_at": item["领取"]["expires_at"],
                "reclaimed_expired": reclaimed,
                "rustCheck": rust_check,
                "engine": "rust" if rust_check == "ok" else "python",
                "degraded": rust_check != "ok",
                "note": "token 只出现一次，heartbeat/release/prepare/迁在跑凭此校验；账本只存 sha256"
                        + ("" if rust_check == "ok" else
                           "；CLAIM_RUST_CHECK=0 回滚纯 Python，降级运行非等价，恢复后切回")}
    return mutate_ledger(path, apply, expected_version, expected_fingerprint)

def heartbeat_claim(path, cid, token, now, lease_seconds=None):
    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        _check_claim_token(item, token, cid)
        if claim_expired(item, now):
            raise ValueError(f"承诺 {cid} 租约已过期，心跳续租拒绝；须 claim 回收重领，账本不变")
        lease = int(lease_seconds or claim_of(item).get("lease_seconds", 900))
        if not (60 <= lease <= 3600):
            raise ValueError(f"租约 {lease} 秒非法：须 60–3600，账本不变")
        item["领取"]["heartbeat_at"] = fmt_time(now)
        item["领取"]["expires_at"] = fmt_time(now + timedelta(seconds=lease))
        item["领取"]["lease_seconds"] = lease
        item["更新时间"] = fmt_time(now)
        _trace(item, now, "heartbeat 续租", f"租约至 {item['领取']['expires_at']}")
        return {"id": cid, "expires_at": item["领取"]["expires_at"],
                "heartbeat_at": fmt_time(now)}
    return mutate_ledger(path, apply)

def release_claim(path, cid, token, now, reason=""):
    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        _check_claim_token(item, token, cid)
        holder = claim_of(item).get("holder")
        item["领取"] = ""
        item["更新时间"] = fmt_time(now)
        _trace(item, now, "release 释放领取", f"holder={holder} {reason}")
        return {"id": cid, "released": True, "holder": holder}
    return mutate_ledger(path, apply)

def adjudicate(path, cid, to, now, reason=None, evidence=None,
               review_receipt=None, next_action=None,
               learning_trigger=None, learning_store=None,
               no_learning_scan=False):
    """对账裁定迁移：未知迁出唯一入口；亦关闭历史已完成条目。
    必填裁定理由+证据文件（真存在）；迁完成另须独立审查回执且结论通过；
    迁待派/待审/阻塞只许从未知（待审另须证据）。全程留痕，不手改 JSON。"""
    if to not in ("待派", "待审", "阻塞", "完成"):
        raise ValueError(f"裁定目标非法：{to!r}，只许 待派/待审/阻塞/完成，账本不变")
    if not str(reason or "").strip():
        raise ValueError("adjudicate 须 --reason 写明对账裁定依据，账本不变")
    ev = evidence
    if not str(ev or "").strip():
        raise ValueError("adjudicate 须 --evidence 给证据文件路径，账本不变")
    evp = Path(str(ev)).expanduser()
    if not evp.is_file() and not (REPO / str(ev)).is_file():
        raise ValueError(f"adjudicate 证据文件不存在：{ev!r}，账本不变")
    if to == "完成":
        # 结论判定在锁内单判定；锁外只验回执形态/承诺绑定。
        rerr = _receipt_binding(review_receipt, cid)[0]
        if rerr:
            raise ValueError(f"拒绝裁定完成：承诺 {cid} {rerr}，账本不变")

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        # 补位续批B：锁内 Rust 单判定（裁定规则/回执结论/暂停全拦/
        # 终态），再走 Python 绑定等护栏；任一拒绝账本不变。
        rust_check = _transition_single_check(
            item, cid, "adjudicate", to, review_receipt)
        binding_note = ""
        if to == "完成" or (to == "阻塞" and is_paused(item)):
            # 锁内复检绑定审查席（预检时不知条目审查席）；暂停关闭出口
            # 迁阻塞同须通过回执（条件2 方案ii），非暂停迁阻塞不须回执。
            rerr, binding_note = _receipt_binding(
                review_receipt, cid, item.get("审查席"))
            if rerr:
                raise ValueError(f"拒绝裁定{to}：承诺 {cid} {rerr}，账本不变")
            if to == "阻塞":
                binding_note = ("暂停关闭出口（adjudicate 限迁阻塞，"
                                "理由+证据+通过回执）；" + binding_note)
        cur = item.get("状态")
        # 终态/只许从未知/暂停关闭出口已由单判定判过，不再 Python 重判。
        item["状态"] = to
        item["证据路径"] = str(ev)
        item["证据待补"] = False
        if review_receipt:
            item["审查回执"] = str(review_receipt)
        if next_action is not None:
            item["下一动作"] = next_action
        elif to == "完成":
            item["下一动作"] = "已按证据+独立审查回执裁定关闭，不再派发"
        item["领取"] = ""
        item["可派"] = False
        if to == "阻塞":
            item["阻塞原因"] = str(reason)
        item["更新时间"] = fmt_time(now)
        _trace(item, now, f"adjudicate 裁定 {cur}→{to}",
               f"依据：{reason}；证据：{ev}"
               + (f"；审查回执：{review_receipt}" if review_receipt else "")
               + (f"；{binding_note}" if binding_note else "")
               + f"；{_transition_check_note(rust_check)}")
        result = dict(item)
        result["rustCheck"] = rust_check
        result["engine"] = "rust" if rust_check == "ok" else "python"
        result["degraded"] = rust_check != "ok"
        return result
    item = mutate_ledger(path, apply)
    if to == "完成":
        item["_投影退役"] = retire_relay_packets(path, cid, now)
        item["learning_scan"] = _learning_auto_scan(
            path, cid, to, now, trigger=learning_trigger,
            store=learning_store, flag_off=no_learning_scan)
    return item

def remove_test_item(path, cid, now, reason=""):
    """清理可撤销测试条目：只许 WELD-TEST-/TEST- 前缀，经机制移除并在
    同目录 commitments-audit.jsonl 留痕（不删真承诺、不静默）。"""
    if not (cid.startswith("WELD-TEST-") or cid.startswith("TEST-")):
        raise ValueError(f"remove-test 只许测试前缀条目，{cid} 拒绝，账本不变")
    if not str(reason or "").strip():
        raise ValueError("remove-test 须 --reason，账本不变")

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        doc["commitments"] = [i for i in doc["commitments"]
                              if i.get("id") != cid]
        return dict(item)
    removed = mutate_ledger(path, apply)
    audit = Path(path).expanduser().parent / "commitments-audit.jsonl"
    with open(audit, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": fmt_time(now), "action": "remove-test",
                            "id": cid, "reason": reason,
                            "removed_status": removed.get("状态"),
                            "迁移留痕": removed.get("迁移留痕", [])},
                           ensure_ascii=False) + "\n")
    return {"id": cid, "removed": True, "audit": str(audit)}

def batch_register(path, batch_id, member_ids, supervisor, first_check,
                   successor, escalation, now, shangshu="", taizi="",
                   expected_version=None, expected_fingerprint=None):
    """派发前登记监督席入账本同一批次记录（§4.3）。成员须账本已有
    承诺；暂停/未知成员拒绝明标（暂停不推进、未知先裁定，不许借批次
    洗状态）；完成成员拒绝（已收口活不入新批）；batch_id 重复拒绝
    （已收口批次不得借重登记重开）。指南落地8：尚书/太子真 id
    旧 CLI 不传兼容（记录空字段明标未登记、报警点名），传则须同给
    且尚书/监督/太子/接替人两两互异、尚书/太子不得兼任成员施工/
    审查。拒绝账本不变。"""
    batch_id = str(batch_id or "").strip()
    supervisor = str(supervisor or "").strip()
    successor = str(successor or "").strip()
    escalation = str(escalation or "").strip()
    shangshu = str(shangshu or "").strip()
    taizi = str(taizi or "").strip()
    members = [str(x).strip() for x in (member_ids or []) if str(x).strip()]
    missing = [k for k, v in (("batch_id", batch_id),
                              ("监督真id", supervisor),
                              ("失联接替人", successor),
                              ("升级条件", escalation)) if not v]
    if not members:
        missing.append("成员承诺ids")
    if missing:
        raise ValueError("batch-register 必填缺失拒绝，缺：" + "、".join(missing)
                         + "，账本不变")
    if len(set(members)) != len(members):
        raise ValueError("batch-register 成员承诺ids 重复拒绝，账本不变")
    if supervisor == successor:
        raise ValueError("batch-register 监督真id 与失联接替人同人拒绝"
                         "（失联时无人接替），账本不变")
    if bool(shangshu) != bool(taizi):
        raise ValueError("batch-register 尚书真id/太子真id 须同给拒绝"
                         "只给一方（三方互异无法核），账本不变；旧 CLI "
                         "两者都不传兼容明标未登记")
    if shangshu:
        parties = [("尚书", shangshu), ("监督", supervisor),
                   ("太子", taizi), ("接替人", successor)]
        dup = [f"{a}与{b}同人（{x}）"
               for i, (a, x) in enumerate(parties)
               for b, y in parties[i + 1:] if x == y]
        if dup:
            raise ValueError("batch-register 三方互异拒绝："
                             + "；".join(dup)
                             + "（尚书/监督/太子/接替人须两两不同人），"
                             "账本不变")
    fc = parse_time(first_check)
    if fc is None:
        raise ValueError(f"batch-register 首次检查期限不可解析拒绝："
                         f"{first_check!r}（须 ISO 时刻），账本不变")

    def apply(doc):
        if find_batch(doc, batch_id) is not None:
            raise ValueError(f"batch-register 批次 {batch_id} 已登记拒绝"
                             "重复登记（已收口亦不许重开），账本不变")
        absent = [c for c in members if find_item(doc, c) is None]
        if absent:
            raise ValueError("batch-register 成员承诺不在账本拒绝："
                             + "、".join(absent) + "，账本不变")
        bad = []
        for cid in members:
            it = find_item(doc, cid)
            if is_paused(it):
                bad.append(f"{cid}=暂停（暂停不推进，不入监督批次）")
            elif it.get("状态") == "未知":
                bad.append(f"{cid}=未知（先 adjudicate 裁定，不入批次）")
            elif it.get("状态") == "完成":
                bad.append(f"{cid}=完成（已收口不入新批）")
        if bad:
            raise ValueError("batch-register 成员状态不许入批拒绝："
                             + "；".join(bad) + "，账本不变")
        conflicts = (_batch_member_conflicts(doc, members, supervisor, "监督")
                     + _batch_member_conflicts(doc, members, successor, "接替人"))
        if shangshu:
            conflicts += (_batch_member_conflicts(doc, members, shangshu, "尚书")
                          + _batch_member_conflicts(doc, members, taizi, "太子"))
        if conflicts:
            raise ValueError("batch-register 兼任拒绝：" + "；".join(conflicts)
                             + "，账本不变")
        batch = {
            "batch_id": batch_id,
            "成员承诺ids": members,
            "监督真id": supervisor,
            "尚书真id": shangshu,
            "太子真id": taizi,
            "首次检查期限": fmt_time(fc),
            "失联接替人": successor,
            "升级条件": escalation,
            "心跳时间戳": "",
            "逐路核验记录": [],
            "处置记录": [{"at": fmt_time(now), "by": supervisor,
                          "action": "登记",
                          "detail": f"监督登记入账本同一批次记录，成员 "
                                    f"{'、'.join(members)}，首次检查期限 "
                                    f"{fmt_time(fc)}，接替人 {successor}，"
                                    f"升级条件：{escalation}；"
                                    + (f"尚书真id {shangshu}、太子真id "
                                       f"{taizi}，三方互异已核"
                                       if shangshu else
                                       "尚书/太子真id未登记（旧 CLI 兼容，"
                                       "三方互异未核，报警明标）")}],
            "状态": "进行中",
            "登记时刻": fmt_time(now),
        }
        doc.setdefault("batches", []).append(batch)
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

def supervisor_heartbeat(path, batch_id, supervisor, check, action, now,
                         checked_members=None, uncovered_members=None,
                         expected_version=None, expected_fingerprint=None):
    """监督真 id 心跳写入同一批次记录：真 id 须与批次现任一致（冒名/
    旧监督接替后心跳拒绝），已收口拒绝；逐路核验/处置至少一项非空
    追加记录并更新心跳时间戳；监督中断状态下现任（接替人）首个心跳
    恢复进行中并留痕。指南落地8：逐路核验须覆盖全部成员（id 边界
    精确匹配、--checked-members 结构化声明可补）或明标未覆盖成员
    （--check 写「未覆盖：ids」或 --uncovered-members 与实际一致），
    未明标/声明与实际不符/声明非成员拒绝；核验记录落覆盖成员/
    未覆盖成员。只处置心跳仍可（核验过期报警兜底）。拒绝账本不变。"""
    supervisor = str(supervisor or "").strip()
    check = str(check or "").strip()
    action = str(action or "").strip()
    checked = None if checked_members is None else [
        str(x).strip() for x in checked_members if str(x).strip()]
    uncovered_decl = None if uncovered_members is None else [
        str(x).strip() for x in uncovered_members if str(x).strip()]
    if not supervisor:
        raise ValueError("supervisor-heartbeat 缺监督真id拒绝，账本不变")
    if checked and not check:
        check = "逐路核验覆盖：" + "、".join(checked)
    if uncovered_decl is not None and not check:
        raise ValueError("supervisor-heartbeat 未覆盖声明须随逐路核验"
                         "同给拒绝（只声明未覆盖不算核验），账本不变")
    if not check and not action:
        raise ValueError("supervisor-heartbeat 逐路核验与处置至少一项非空"
                         "拒绝空心跳（只有存活不算核验），账本不变")

    def apply(doc):
        batch = find_batch(doc, batch_id)
        if batch is None:
            raise ValueError(f"supervisor-heartbeat 批次 {batch_id} 未登记"
                             "拒绝（先 batch-register），账本不变")
        if batch.get("状态") == "已收口":
            raise ValueError(f"supervisor-heartbeat 批次 {batch_id} 已收口"
                             "拒绝心跳，账本不变")
        if supervisor != batch.get("监督真id"):
            raise ValueError(
                f"supervisor-heartbeat 监督真id不符拒绝：批次 {batch_id} "
                f"现任监督={batch.get('监督真id')}，来者={supervisor}"
                "（冒名或旧监督接替后残留心跳），账本不变")
        members = [str(m) for m in (batch.get("成员承诺ids") or [])]
        covered = uncovered = None
        if check:
            for label, decl in (("已核成员", checked),
                                ("未覆盖成员", uncovered_decl)):
                bad = [x for x in (decl or []) if x not in members]
                if bad:
                    raise ValueError(
                        f"supervisor-heartbeat {label}声明含非本批成员"
                        f"拒绝：{'、'.join(bad)}（成员 "
                        f"{'、'.join(members)}），账本不变")
            # 返工条件1：显式未覆盖与提及覆盖/checked 声明相交=
            # 矛盾声明，拒绝入账（监督改口重发），不许记全覆盖收口。
            _explicit = _explicit_uncovered(members, check)
            _raw = set(_mention_covered(members, check)) \
                | set(checked or [])
            _conflict = [m for m in _explicit if m in _raw]
            if _conflict:
                raise ValueError(
                    "supervisor-heartbeat 核验覆盖矛盾拒绝：成员 "
                    + "、".join(_conflict)
                    + " 同时被提及/声明已核与显式未覆盖（未覆盖段/"
                    "未核等否定形），矛盾声明须监督改口重发，账本不变")
            covered, uncovered = _check_coverage(members, check, checked)
            if uncovered_decl is not None \
                    and set(uncovered_decl) != set(uncovered):
                raise ValueError(
                    "supervisor-heartbeat 未覆盖声明与实际未覆盖不符"
                    f"拒绝：声明 {'、'.join(uncovered_decl) or '无'}，"
                    f"实际 {'、'.join(uncovered) or '无'}，账本不变")
            if uncovered and uncovered_decl is None \
                    and not _uncovered_marked(check, uncovered, members):
                raise ValueError(
                    "supervisor-heartbeat 逐路核验未覆盖全部成员且未"
                    f"明标拒绝：未覆盖 {'、'.join(uncovered)}（须在 "
                    "--check 写「未覆盖：ids」或给 "
                    "--uncovered-members 明标），账本不变")
        was = batch.get("状态")
        batch["心跳时间戳"] = fmt_time(now)
        if check:
            batch.setdefault("逐路核验记录", []).append(
                {"at": fmt_time(now), "by": supervisor, "detail": check,
                 "覆盖成员": covered, "未覆盖成员": uncovered})
        if action:
            batch.setdefault("处置记录", []).append(
                {"at": fmt_time(now), "by": supervisor,
                 "action": "处置", "detail": action})
        if was == "监督中断":
            batch["状态"] = "进行中"
            batch.setdefault("处置记录", []).append(
                {"at": fmt_time(now), "by": supervisor,
                 "action": "接替恢复",
                 "detail": "接替人首个心跳+核验，监督中断恢复进行中"})
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

def supervisor_handover(path, batch_id, successor, reconcile_note, reason,
                        now, next_successor="",
                        override_successor=False, override_reason="",
                        shangshu="", taizi="",
                        expected_version=None,
                        expected_fingerprint=None):
    """失联接替（指南落地4返工条件2）：接替人须等于批次登记的失联
    接替人，任意新人不得绕登记接替；例外须显式 override_successor
    + override_reason 非空，override 与理由写入处置记录留痕（登记
    接替人为「待尚书另行登记」占位时同理，须 override 不通配）。
    下一接替人不得等于旧监督/现任监督（override 不豁免此禁配）。
    先对账声明必填，旧监督处置留痕，状态置监督中断明标（不假报
    监督正常），心跳清零待接替人首个 supervisor-heartbeat 恢复
    进行中；接替时逐路核验条数记入处置记录，供 batch-close 判
    接手后新核验。拒绝账本不变。"""
    successor = str(successor or "").strip()
    reconcile_note = str(reconcile_note or "").strip()
    reason = str(reason or "").strip()
    override_reason = str(override_reason or "").strip()
    shangshu = str(shangshu or "").strip()
    taizi = str(taizi or "").strip()
    # 只给一方是否合法取决于批次现登记（返工条件2半登记补齐
    # 空缺一方），在 apply 内按现值判，此处不预拒。
    if not successor or not reconcile_note or not reason:
        raise ValueError("supervisor-handover 接替人/先对账声明/接替理由"
                         "必填非空拒绝，账本不变")
    if override_reason and not override_successor:
        raise ValueError("supervisor-handover override 理由须与显式 "
                         "--override-successor 同给拒绝（只给理由不算"
                         "显式 override），账本不变")
    if override_successor and not override_reason:
        raise ValueError("supervisor-handover --override-successor 须"
                         "同时给 --override-reason 非空理由拒绝，账本不变")

    def apply(doc):
        batch = find_batch(doc, batch_id)
        if batch is None:
            raise ValueError(f"supervisor-handover 批次 {batch_id} 未登记"
                             "拒绝，账本不变")
        if batch.get("状态") == "已收口":
            raise ValueError(f"supervisor-handover 批次 {batch_id} 已收口"
                             "拒绝接替，账本不变")
        old = batch.get("监督真id")
        if successor == old:
            raise ValueError("supervisor-handover 接替人与现任监督同人"
                             "拒绝，账本不变")
        registered = batch.get("失联接替人")
        if successor != registered and not override_successor:
            raise ValueError(
                f"supervisor-handover 接替人 {successor} 不等于批次 "
                f"{batch_id} 登记失联接替人 {registered} 拒绝绕登记"
                "接替（例外须显式 --override-successor "
                "--override-reason 理由留痕），账本不变")
        # 指南落地8：接替人/下一接替人不得等于尚书/太子（接替后
        # 监督换人，三方互异不得塌陷；override 不豁免；旧批次无
        # 三方字段跳过兼容）。
        parties = [(k, str(batch.get(k) or "").strip())
                   for k in ("尚书真id", "太子真id")]
        parties = [(k, v) for k, v in parties if v]
        for k, v in parties:
            if successor == v:
                raise ValueError(
                    f"supervisor-handover 接替人与{k}同人拒绝三方塌陷："
                    f"接替人={successor}，{k}={v}，账本不变")
        conflicts = _batch_member_conflicts(
            doc, batch.get("成员承诺ids") or [], successor, "接替人")
        ns = str(next_successor or "").strip()
        for k, v in parties:
            if ns and ns == v:
                raise ValueError(
                    f"supervisor-handover 下一接替人与{k}同人拒绝三方"
                    f"塌陷：下一接替人={ns}，{k}={v}，账本不变")
        if ns:
            if ns == old or ns == successor:
                raise ValueError(
                    "supervisor-handover 下一接替人不得等于旧监督/"
                    f"现任监督拒绝：下一接替人={ns}，旧监督={old}，"
                    f"现任监督（接替人）={successor}，账本不变")
            conflicts += _batch_member_conflicts(
                doc, batch.get("成员承诺ids") or [], ns, "下一接替人")
        if conflicts:
            raise ValueError("supervisor-handover 兼任拒绝："
                             + "；".join(conflicts) + "，账本不变")
        # 指南落地8+返工条件2 三方补登记处置入口：双空缺借接替
        # 补登记、半登记补齐空缺一方（可同给两方且已登记值须与
        # 来者全等，或只给空缺一方）；已登记值改人照旧拒绝。
        # 补入方同过三方互异（对新监督/下一接替人）+兼任闸，
        # 处置留痕，报警不永久滚动无入口。
        party_note = ""
        if shangshu or taizi:
            cur_s = str(batch.get("尚书真id") or "").strip()
            cur_t = str(batch.get("太子真id") or "").strip()
            cur = {"尚书": cur_s, "太子": cur_t}
            given = {"尚书": shangshu, "太子": taizi}
            if bool(shangshu) != bool(taizi):
                role = "尚书" if shangshu else "太子"
                other = "太子" if shangshu else "尚书"
                if cur[role] or not cur[other]:
                    raise ValueError(
                        "supervisor-handover 补登记尚书真id/太子真id "
                        "须同给拒绝只给一方（半登记仅可只给空缺一方"
                        f"补齐）：现尚书={cur_s or '未登记'}、太子="
                        f"{cur_t or '未登记'}，来者只给{role}="
                        f"{given[role]}，账本不变")
            changed = [r for r in ("尚书", "太子")
                       if cur[r] and given[r] and cur[r] != given[r]]
            if changed:
                raise ValueError(
                    "supervisor-handover 尚书/太子已登记不许借"
                    f"接替改人拒绝：现尚书={cur_s or '未登记'}、"
                    f"太子={cur_t or '未登记'}，来者尚书="
                    f"{shangshu or '未给'}、太子={taizi or '未给'}"
                    "（已登记值须全等、仅空缺可补），账本不变")
            final = {"尚书": cur_s or shangshu,
                     "太子": cur_t or taizi}
            filled = [r for r in ("尚书", "太子")
                      if not cur[r] and given[r]]
            if filled:
                parties2 = [("尚书", final["尚书"]),
                            ("监督", successor),
                            ("太子", final["太子"])]
                if ns:
                    parties2.append(("下一接替人", ns))
                dup = [f"{a}与{b}同人（{x}）"
                       for i, (a, x) in enumerate(parties2)
                       for b, y in parties2[i + 1:] if x == y]
                if dup:
                    raise ValueError("supervisor-handover 补登记三方"
                                     "互异拒绝：" + "；".join(dup)
                                     + "，账本不变")
                pc = []
                for r in filled:
                    pc += _batch_member_conflicts(
                        doc, batch.get("成员承诺ids") or [],
                        given[r], r)
                if pc:
                    raise ValueError("supervisor-handover 补登记兼任"
                                     "拒绝：" + "；".join(pc)
                                     + "，账本不变")
                batch["尚书真id"] = final["尚书"]
                batch["太子真id"] = final["太子"]
                party_note = (
                    f"；旧批次三方补登记"
                    f"{'补齐空缺' if (cur_s or cur_t) else ''}："
                    f"尚书真id {final['尚书']}、太子真id "
                    f"{final['太子']}，三方互异已核")
        override_note = ""
        if override_successor:
            override_note = (
                f"；override 接替留痕：登记失联接替人 {registered} "
                f"被显式 override，实际接替人 {successor}，"
                f"override 理由：{override_reason}")
        batch.setdefault("处置记录", []).append(
            {"at": fmt_time(now), "by": successor, "action": "接替对账",
             "接替时核验条数": len(batch.get("逐路核验记录") or []),
             "detail": f"旧监督 {old} 处置留痕（接替理由：{reason}）；"
                       f"接替人先对账声明：{reconcile_note}；"
                       "监督中断明标，待接替人首个心跳恢复"
                       + override_note + party_note})
        batch["监督真id"] = successor
        # 原接替人已接替：下一接替人另行登记，未给明标待登记不冒充。
        batch["失联接替人"] = (str(next_successor or "").strip()
                               or "待尚书另行登记")
        batch["心跳时间戳"] = ""
        batch["状态"] = "监督中断"
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

def batch_close(path, batch_id, supervisor, note, now,
                expected_version=None, expected_fingerprint=None):
    """收口（指南落地4返工条件3）：现任监督真 id 操作，逐路核验与
    处置记录均非空（抽查指不出心跳/处置即不合格，空记录不许收口
    洗白），收口说明必填。状态=监督中断拒绝收口（凭旧监督核验
    收口会把中断洗白）；发生过接替的批次须已恢复进行中且有接手
    后新逐路核验——接替时刻后、by=现任监督的核验记录（以接替
    对账处置记录的接替时核验条数为界，其后新增且 by 相符才算，
    同秒接替/核验不误判；旧批次接替记录无条数时退化为 by=现任
    且时刻不早于接替时刻），只恢复心跳无新核验仍拒绝。"""
    supervisor = str(supervisor or "").strip()
    note = str(note or "").strip()
    if not supervisor or not note:
        raise ValueError("batch-close 监督真id/收口说明必填非空拒绝，账本不变")

    def apply(doc):
        batch = find_batch(doc, batch_id)
        if batch is None:
            raise ValueError(f"batch-close 批次 {batch_id} 未登记拒绝，账本不变")
        if batch.get("状态") == "已收口":
            raise ValueError(f"batch-close 批次 {batch_id} 已收口拒绝重复收口，账本不变")
        if supervisor != batch.get("监督真id"):
            raise ValueError(f"batch-close 监督真id不符拒绝：现任="
                             f"{batch.get('监督真id')}，来者={supervisor}，账本不变")
        if batch.get("状态") == "监督中断":
            raise ValueError(f"batch-close 批次 {batch_id} 状态=监督中断"
                             "拒绝收口（接替人未恢复，凭旧核验收口会"
                             "洗白中断）：须接替人先 supervisor-heartbeat "
                             "恢复进行中且留接手后新逐路核验，账本不变")
        if batch.get("状态") != "进行中":
            raise ValueError(f"batch-close 批次 {batch_id} 状态="
                             f"{batch.get('状态')!r} 非进行中拒绝收口，"
                             "账本不变")
        checks = batch.get("逐路核验记录") or []
        if not checks:
            raise ValueError(f"batch-close 批次 {batch_id} 无逐路核验记录"
                             "拒绝收口（指不出核验即不合格），账本不变")
        handovers = [d for d in (batch.get("处置记录") or [])
                     if isinstance(d, dict)
                     and d.get("action") == "接替对账"]
        if handovers:
            last = handovers[-1]
            before = last.get("接替时核验条数")
            if isinstance(before, int) and not isinstance(before, bool) \
                    and 0 <= before <= len(checks):
                fresh = [c for c in checks[before:]
                         if isinstance(c, dict)
                         and c.get("by") == supervisor]
            else:
                at = parse_time(last.get("at"))
                fresh = [c for c in checks
                         if isinstance(c, dict)
                         and c.get("by") == supervisor
                         and at is not None
                         and parse_time(c.get("at")) is not None
                         and parse_time(c.get("at")) >= at]
            if not fresh:
                raise ValueError(
                    f"batch-close 批次 {batch_id} 无接手后新逐路核验"
                    f"拒绝收口（最近接替时刻 {last.get('at')} 后无 "
                    f"by={supervisor} 的核验记录，旧监督核验不算接替人"
                    "已核）：接替人先逐路核验发 supervisor-heartbeat "
                    "--check，账本不变")
        # 指南落地8：最近一条核验须覆盖全成员（部分覆盖明标的
        # 核验可入账催办，但不许凭它收口；旧记录无覆盖字段按
        # detail 同口径复算，须补全覆盖核验后收口）。
        members = [str(m) for m in (batch.get("成员承诺ids") or [])]
        _cov, _uncov = _record_coverage(members, checks[-1])
        if _uncov:
            raise ValueError(
                f"batch-close 批次 {batch_id} 最近核验未覆盖全成员"
                f"拒绝收口：未覆盖 {'、'.join(_uncov)}（最近核验 "
                f"{checks[-1].get('at') if isinstance(checks[-1], dict) else checks[-1]!r} "
                f"覆盖 {'、'.join(_cov) or '无'}）：监督先逐路核验"
                "覆盖全部成员发 supervisor-heartbeat，账本不变")
        if not batch.get("处置记录"):
            raise ValueError(f"batch-close 批次 {batch_id} 无处置记录"
                             "拒绝收口，账本不变")
        batch["状态"] = "已收口"
        batch.setdefault("处置记录", []).append(
            {"at": fmt_time(now), "by": supervisor, "action": "收口",
             "detail": note})
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)

class _PrepareRefuse(Exception):
    pass

class _PrepareIdempotent(Exception):
    pass

def _finalize_prepare(ledger_path, cid, token, state_at_claim, now, ok,
                      reason="", task_path=None, seats=None, fingerprint=""):
    """prepare 收尾 mutate 复检（刑部条件8）：claim token、状态、待批准、
    任务书指纹任一在子进程期间被改，都拒绝覆盖（只清自己的 claim）。
    返回 (是否落账, 承诺dict或拒绝原因)。批次闸收尾拒放行同为清理
    落账（清准备 claim/可派置否，version 涨），文案明标非账本不变
    （指南11返工条件2；账本不变口径限三入口预检/锁内复检）。"""
    def apply(doc):
        it = find_item(doc, cid)
        if it is None:
            return False, f"承诺 {cid} 已不在账本"
        if _claim_of(it).get("token") != token:
            return False, f"承诺 {cid} 准备 claim 已被接管/清除，不覆盖"
        it["准备中"] = ""
        if it.get("状态") != state_at_claim or it.get("待批准"):
            it["可派"] = False
            return False, (f"承诺 {cid} 在 prepare 期间状态已变"
                           f"（{state_at_claim}→{it.get('状态')}，"
                           f"待批准={bool(it.get('待批准'))}），拒绝覆盖回待派/阻塞")
        if ok:
            _bg = _batch_gate_reason(doc, cid)  # 指南11收尾复检
            if _bg:
                it["可派"] = False
                # 返工条件2：收尾拒放行已清准备 claim（上）+可派置否
                # 并经 mutate 落账，文案不得称账本不变（_bg 模板含
                # 「拒绝派发，账本不变」，收尾路径改写+明标清理落账）。
                return False, (_bg.replace("拒绝派发，账本不变",
                                            "拒绝放行")
                               + "（收尾清理已落账：准备中 claim 已清、"
                                 "可派置否，账本 version 已涨，"
                                 "非账本不变）")
        if ok and (not Path(task_path).is_file()
                   or file_sha256(task_path) != fingerprint):
            it["可派"] = False
            return False, f"承诺 {cid} 任务书在过闸后被改动（指纹不一致），拒绝放行"
        it["任务书"] = str(task_path)
        it["更新时间"] = fmt_time(now)
        if ok:
            it["状态"] = "待派"
            it["可派"] = True
            it["阻塞原因"] = ""
            it["任务书指纹"] = fingerprint
            it["准备席位"] = list(seats or [])
            it["准备时刻"] = fmt_time(now)
            it["下一动作"] = "派活方按清单 spawn 并登记，登记后 update-status --to 在跑"
        else:
            it["状态"] = "阻塞"
            it["阻塞原因"] = reason
            it["可派"] = False
            it["任务书指纹"] = ""
            it["准备席位"] = []
            it["准备时刻"] = ""
            it["下一动作"] = "按阻塞原因修任务书，重跑 dispatch-prepare"
        return True, dict(it)
    return mutate_ledger(ledger_path, apply)

def dispatch_prepare(ledger_path, cid, task_path, seats, seats_dir, now,
                     roster=None, record_dir=None, force=False,
                     kill_switch=None,
                     daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                     timeout_sec=PREPARE_TIMEOUT_SEC, quota_live=None,
                     seat_bindings=None, skills_dir=None,
                     claim_token=None):
    """注入→闸门双过才放行。返回 (exit_code, 输出文本)。

    任一步不过：账本标阻塞写明原因、exit 1、输出绝不含派发清单。
    不传任何闸门放宽参数；--record-dir 只是落盘位置。闸门子进程
    透传 --seat-bindings（本函数 seat_bindings 或缺省真相源，与预检
    同一份文件，指南落地10刑部审条件2）：预检读调用方指定真相源、
    闸门检查11读同一份，不再各读各的、也不受环境变量改道。闸门
    检查12罗盘基准透传 --ledger 本账本（指南落地13）：基准就存
    本账本 top-level，罗盘目录走闸门默认 ~ / CONSOLE_COMPASS_DIR。注入子进程
    透传 --skills-dir（skills_dir 或缺省 ~/workspace/custom-skills，
    生产只认默认目录，临时夹具仅限账本同在/tmp的自测语境且临时根钉死/tmp不认TMPDIR）：干净克隆自测在临时目录造
    SEAT_SKILLS 占位文件传入，不再隐式耦合宿主技能目录（高端审查
    已知未闭11根因）。席位/名册只认白名单
    （刑部条件5）；kill switch/单日上限先拦（条件4）；同 id 准备中 claim
    防双清单、收尾 mutate 复检、子进程超时（条件8）；双过记任务书指纹+
    席位+时刻，重复 prepare 幂等不双清单（条件3，--force 才重备）。
    判定（可派状态/暂停/领取/待批准/guard/家族额度预检/幂等）为
    Rust prepare-check 单判定（补位续批B），Python 只提取事实；
    任一拒绝账本不变；PREPARE_RUST_CHECK=0 回滚纯 Python 降级
    非等价明标。
    """
    if not seats_dir_allowed(seats_dir):
        return 1, (f"✗ 派发包装器拒绝：--seats-dir {seats_dir} 非白名单席位来源"
                   f"（只认 {'、'.join(str(x) for x in SEATS_WHITELIST)}），"
                   "假席位目录不双过，账本不变")
    if roster and not roster_allowed(roster):
        return 1, (f"✗ 派发包装器拒绝：--roster {roster} 非白名单名册来源"
                   f"（只认 {'、'.join(str(x) for x in ROSTER_WHITELIST)}），"
                   "假名册不双过，账本不变")
    if skills_dir is not None and not _skills_dir_allowed(
            skills_dir, ledger_path):
        return 1, (f"✗ 派发包装器拒绝：--skills-dir {skills_dir} 非白名单技能来源"
                   f"（生产只认 {DEFAULT_SKILLS_DIR}；临时夹具仅限"
                   "账本同在 /tmp 的自测语境），"
                   "假技能目录不双过，账本不变")
    if not seats:
        return 2, "✗ 派发包装器拒绝：缺席位 slug 列表（施工与审查席都要注）"
    task_path = Path(task_path).expanduser()
    if not task_path.is_file():
        return 2, f"✗ 派发包装器拒绝：任务书不存在：{task_path}"
    if timeout_sec is None or not (0 < float(timeout_sec) <= 600):
        return 2, f"✗ 派发包装器拒绝：子进程超时参数非法：{timeout_sec!r}（须 0<秒≤600）"
    doc = read_ledger(ledger_path)
    item = find_item(doc, cid)
    if item is None:
        return 2, f"✗ 派发包装器拒绝：账本无此 id：{cid}（先 add 入账再派）"
    # 补位续批B：锁外预检 Rust 单判定（可派状态/暂停/领取/待批准/
    # guard/家族额度预检/幂等），任一拒绝不注入不过闸、账本不变；
    # 事实提取异常 fail-closed 同拒。
    try:
        shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)
        pre_facts = _prepare_facts(
            "pre", item, doc, ledger_path, task_path, seats, now,
            force=force, kill_switch=kill_switch,
            daily_spawn_limit=daily_spawn_limit, claim_token=claim_token,
            shared=shared)
        outcome, code, coded, rust_check, drift = _prepare_single(pre_facts)
    except ValueError as e:
        return 1, f"✗ 派发包装器拒绝：{e}"
    if outcome == "reject":
        claim_facts = pre_facts["item"]["claim"]
        if code == "status_not_preparable":
            return 1, (f"✗ 派发包装器拒绝：承诺 {cid} 状态={item.get('状态')}，"
                       "不在可准备派发状态（待派/阻塞/封驳返工才走包装器；"
                       f"未知不重派只能 adjudicate 裁定），账本不变{drift}")
        if code == "paused":
            return 1, (f"✗ 暂停项目不领取：承诺 {cid} 属暂停项目，"
                       f"包装器拒绝，账本不变{drift}")
        if code == "claim_active_token_mismatch":
            return 1, (f"✗ 独占领取拦截：承诺 {cid} 已被 "
                       f"{claim_facts['_holder']} 领取，prepare 须凭 "
                       f"--claim-token，重复触发不双派，账本不变{drift}")
        if code == "claim_expired":
            return 1, (f"✗ 领取过期：承诺 {cid} 租约已过期，先 claim 回收重领"
                       f"再凭新 token prepare，账本不变{drift}")
        if code == "pending_approval":
            return 1, (f"✗ 派发包装器拒绝：承诺 {cid} 待批准，审批默认开，"
                       f"批准前不注入不过闸不派，账本不变{drift}")
        if code in ("daily_limit_over_hard_cap", "kill_switch_on",
                    "daily_spawn_full"):
            blocked = _guard_message(pre_facts)
            return 1, (f"✗ 派发包装器拒绝：{blocked}，"
                       f"不注入不过闸不派，账本不变{drift}")
        if code == "family_quota_blocked":
            return 1, ("✗ 家族/额度预检阻塞："
                       + "；".join(msg for _c, msg in coded)
                       + "。明标阻塞，不注入不过闸不派，账本不变；补齐家族/通道"
                         f"入账或等 quota-live 真读刷新后再派，查不到不编数。{drift}")
        return 1, (f"✗ 派发包装器拒绝：承诺 {cid} prepare 纯判定拒绝 "
                   f"[{code}]，账本不变{drift}")
    _bg = _batch_gate_reason(doc, cid)  # 指南11事前硬拦（锁外先拦）
    if _bg:
        return 1, f"✗ 派发包装器拒绝：{_bg}"
    if outcome == "idempotent":
        return 0, (f"✓ 承诺 {cid} 已准备（幂等）：任务书指纹/席位/当日未变，"
                   "不重复输出派发清单；需重备加 --force，派活方按原清单执行。"
                   f"（{_prepare_check_note(rust_check)}{drift}）")

    token = uuid.uuid4().hex
    claim_rust = {"check": rust_check}

    def claim(doc):
        it = find_item(doc, cid)
        if it is None:
            raise _PrepareRefuse(f"账本无此 id：{cid}")
        # 锁内复检 Rust 单判定（状态/暂停/领取含过期/待批准/guard/
        # 幂等/准备中 claim 新鲜度），任一拒绝账本不变；预检锁外
        # 已单判，锁内不重读 quota/bindings 文件。
        try:
            facts = _prepare_facts(
                "claim", it, doc, ledger_path, task_path, seats, now,
                force=force, kill_switch=kill_switch,
                daily_spawn_limit=daily_spawn_limit, claim_token=claim_token,
                shared=shared)
            outcome, code, _coded, rust_check, drift = _prepare_single(facts)
        except ValueError as e:
            raise _PrepareRefuse(str(e))
        claim_rust["check"] = rust_check
        claim_rust["drift"] = drift
        if outcome == "reject":
            if code == "status_not_preparable":
                raise _PrepareRefuse(
                    f"承诺 {cid} 状态={it.get('状态')} 不可准备派发{drift}")
            if code == "paused":
                raise _PrepareRefuse(f"承诺 {cid} 属暂停项目，不领取{drift}")
            if code == "claim_active_token_mismatch":
                raise _PrepareRefuse(
                    f"承诺 {cid} 已被独占领取，prepare 凭据不符{drift}")
            if code == "claim_expired":
                raise _PrepareRefuse(
                    f"承诺 {cid} 领取租约已过期，先 claim 回收重领"
                    f"再凭新 token prepare{drift}")
            if code == "pending_approval":
                raise _PrepareRefuse(f"承诺 {cid} 待批准，批准前不派{drift}")
            if code in ("daily_limit_over_hard_cap", "kill_switch_on",
                        "daily_spawn_full"):
                raise _PrepareRefuse(_guard_message(facts) + drift)
            if code == "prepare_in_progress":
                raise _PrepareRefuse(
                    f"承诺 {cid} 已有 prepare 在进行"
                    f"（claim {facts['prepareClaim']['_at']}），"
                    f"同 id 并发只许一清单，本路拒绝{drift}")
            raise _PrepareRefuse(
                f"承诺 {cid} prepare 纯判定拒绝 [{code}]{drift}")
        # 指南11返工条件1：锁内批次闸在幂等判定前（reject 后）——
        # 锁外预检时批次进行中、锁内并发路已 prepare 完成且批次恰
        # 收口/中断时，幂等成功返回「按原清单执行」即派发授权，
        # 不过闸不得回放，拒绝且账本不变（mutate 抛错不写）。
        _bg = _batch_gate_reason(doc, cid)  # 指南11锁内复检
        if _bg:
            raise _PrepareRefuse(_bg)
        if outcome == "idempotent":
            raise _PrepareIdempotent()
        it["准备中"] = {"token": token, "pid": os.getpid(),
                        "at": fmt_time(now)}
        return it.get("状态")
    try:
        state_at_claim = mutate_ledger(ledger_path, claim)
    except _PrepareIdempotent:
        return 0, (f"✓ 承诺 {cid} 已准备（幂等）：并发路已双过且任务书未变，"
                   "不重复输出派发清单；需重备加 --force。"
                   f"（{_prepare_check_note(claim_rust['check'])}"
                   f"{claim_rust.get('drift', '')}）")
    except _PrepareRefuse as e:
        return 1, f"✗ 派发包装器拒绝：{e}，账本不变"

    steps = [
        ("常驻指令注入", [sys.executable, str(HERE / "seat-instruction.py"),
                          str(task_path), *seats,
                          "--seats-dir", str(Path(seats_dir).expanduser()),
                          "--skills-dir",
                          str(Path(skills_dir or DEFAULT_SKILLS_DIR)
                              .expanduser())]),
        ("派活闸门", [sys.executable, str(HERE / "gate-dispatch.py"),
                      str(task_path),
                      "--seats-dir", str(Path(seats_dir).expanduser()),
                      "--seat-bindings",
                      str(Path(seat_bindings
                               or DEFAULT_SEAT_BINDINGS).expanduser()),
                      "--ledger", str(Path(ledger_path).expanduser())]
                     + (["--roster", str(roster)] if roster else [])
                     + (["--record-dir", str(record_dir)] if record_dir else [])),
    ]
    out_lines = [f"派发包装器：承诺 {cid}「{item.get('目标')}」任务书 {task_path} "
                 f"席位 {' '.join(seats)}"]
    try:
        for name, cmd in steps:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=float(timeout_sec))
            except subprocess.TimeoutExpired:
                reason = (f"{name}子进程超时（>{timeout_sec} 秒被杀），"
                          "见包装器输出；查注入/闸门卡死原因后重跑包装器")
                applied, res = _finalize_prepare(
                    ledger_path, cid, token, state_at_claim, now, False,
                    reason=reason, task_path=task_path, seats=seats)
                out_lines.append(f"--- {name}（超时 >{timeout_sec} 秒）---")
                out_lines.append(
                    f"✗ {name}超时：承诺 {cid} "
                    + (f"账本已标阻塞（{reason}）" if applied
                       else f"收尾复检拒绝覆盖（{res}）")
                    + "，不放行、不派活。")
                return 1, "\n".join(out_lines)
            out_lines.append(f"--- {name}（exit {proc.returncode}）---")
            out_lines.append((proc.stdout + proc.stderr).strip())
            if proc.returncode != 0:
                reason = f"{name}未过（exit {proc.returncode}），见包装器输出；修任务书后重跑包装器"
                applied, res = _finalize_prepare(
                    ledger_path, cid, token, state_at_claim, now, False,
                    reason=reason, task_path=task_path, seats=seats)
                out_lines.append(
                    f"✗ {name}未过：承诺 {cid} "
                    + (f"账本已标阻塞（{reason}）" if applied
                       else f"收尾复检拒绝覆盖（{res}）")
                    + "，不放行、不派活。")
                return 1, "\n".join(out_lines)
        fingerprint = file_sha256(task_path)
        applied, res = _finalize_prepare(
            ledger_path, cid, token, state_at_claim, now, True,
            task_path=task_path, seats=seats, fingerprint=fingerprint)
        if not applied:
            out_lines.append(f"✗ 收尾复检拒绝放行：{res}，不输出派发清单。")
            return 1, "\n".join(out_lines)
        item = res
    except Exception:
        # 异常清自己的 claim，不留假准备中（账本其余字段不动）。
        try:
            def clear(doc):
                it = find_item(doc, cid)
                if it is not None and _claim_of(it).get("token") == token:
                    it["准备中"] = ""
            mutate_ledger(ledger_path, clear)
        except Exception:
            pass
        raise
    wid = (worker_ids_of(item) or [cid])[0]
    out_lines += [
        f"✓ 注入+闸门双过：承诺 {cid} 账本置待派/可派"
        f"（任务书指纹 {fingerprint[:12]}…，准备时刻 {item.get('准备时刻')}，"
        f"当日有效，任务书改动即失效须重备；"
        f"{_prepare_check_note(claim_rust['check'])}"
        f"{claim_rust.get('drift', '')}）。",
        "可 spawn 清单（宿主 spawn 未接通，本程序不真 spawn，由派活方执行）：",
        f"  - 承诺: {cid}「{item.get('目标')}」负责席 {item.get('负责席')} "
        f"审查席 {item.get('审查席')}",
        f"  - 任务书: {task_path}（已注入 {' '.join(seats)}）",
        f"  - 登记命令: python3 backend/collector/workers.py register "
        f"--id {wid} --name {item.get('负责席') or cid} "
        f"--fn {item.get('负责席') or '工部'} --task \"{item.get('目标')}\"",
        f"  - 登记后回账: python3 scripts/execution_loop.py update-status "
        f"--id {cid} --to 在跑 --worker-id {wid}",
    ]
    return 0, "\n".join(out_lines)
