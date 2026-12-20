"""execution_loop_record_guard.py — execution_loop.py 第十二刀抽出的记录守卫簇（外审修复19）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_record_guard.py 先锁定现行为）：find_item
账本条目查找、INTERVENTION_KINDS 干预类别、RECORD_FUTURE_TOLERANCE_SEC
登记时刻未来容差、_record_item_or_refuse 送达/干预登记条目守卫
（无此 id/暂停拒绝）、_record_at_or_refuse 登记时刻守卫（不可解析/
超未来容差拒绝）、_record_candidate_paused_refuse 登记后副本暂停
双查、_delivery_receipt_at 审查回执 at 真读（不可读明标时序未核）。
只判不写：record_delivery/record_intervention 写路径（mutate_ledger
唯一写者）留原文件。依赖已切模块 execution_loop_helpers（fmt_time/
is_paused/parse_time）、execution_loop_receipt（_receipt_path）与
stdlib，不读原文件可变全局、无账本写路径。find_item 切出后批次门
簇只剩可变全局 _BATCH_GATE_SELFTEST_BYPASS（selftest 重绑）一个
不干净依赖，留待后续刀处理，本刀不碰。execution_loop import
re-export 全部 7 名，原入口与外部 import 路径不变。本模块不反向
import execution_loop，无循环导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响本
模块内部互调（函数 __globals__ 指向本模块，如
_record_item_or_refuse 调 find_item、_delivery_receipt_at 调
_receipt_path），改 execution_loop.RECORD_FUTURE_TOLERANCE_SEC 也不
更新本模块常量与内部引用；全仓 grep 零此类打桩/重绑点（外部引用
仅 test_learning_loop 读 el.find_item，同前十一刀口径）。日后打桩
须打本模块路径并断言补丁生效。
"""
import json
from pathlib import Path

from execution_loop_helpers import fmt_time, is_paused, parse_time
from execution_loop_receipt import _receipt_path

def find_item(doc, cid):
    for it in doc["commitments"]:
        if it.get("id") == cid:
            return it
    return None


INTERVENTION_KINDS = ("催办", "纠错", "改派", "补信息", "其他")
RECORD_FUTURE_TOLERANCE_SEC = 60  # 与监督核验未来容差同口径


def _record_item_or_refuse(doc, cid, cmd):
    item = find_item(doc, cid)
    if item is None:
        raise ValueError(f"拒绝 {cmd}：账本无此 id：{cid}，账本不变")
    if is_paused(item):
        raise ValueError(
            f"拒绝 {cmd}：承诺 {cid} 属暂停项目，暂停条目不登记"
            "送达/干预（暂停不推进，解除暂停只许绽令改条目），账本不变")
    return item


def _record_at_or_refuse(raw, now, cid, cmd):
    at = parse_time(raw)
    if at is None:
        raise ValueError(
            f"拒绝 {cmd}：承诺 {cid} at 不可解析 {raw!r}"
            "（须 ISO 时刻），账本不变")
    if (at - now).total_seconds() > RECORD_FUTURE_TOLERANCE_SEC:
        raise ValueError(
            f"拒绝 {cmd}：承诺 {cid} at {fmt_time(at)} 晚于 now "
            f"{fmt_time(now)} 超 {RECORD_FUTURE_TOLERANCE_SEC} 秒容差"
            "（未来送达/干预不登记），账本不变")
    return at


def _record_candidate_paused_refuse(item, mutate_candidate, detail,
                                    now, cid, cmd):
    """登记后副本（含未截断留痕）暂停双查，同 update-fields 口径：
    登记文本引入暂停关键词拒绝，防借登记把条目洗成/洗掉暂停标识。"""
    import copy
    candidate = copy.deepcopy(item)
    mutate_candidate(candidate)
    candidate.setdefault("迁移留痕", []).append(
        {"at": fmt_time(now), "action": cmd, "detail": detail})
    if is_paused(candidate):
        raise ValueError(
            f"拒绝 {cmd}：承诺 {cid} 登记后将属暂停项目"
            "（登记文本含暂停关键词），账本不变")


def _delivery_receipt_at(item, ledger_path):
    """审查回执 at 真读（指南落地17）：回执路径按 cwd/仓根/账本同目录
    解析，JSON 对象 at 可解析才算可读。返回 (时刻或 None, 明标注记)；
    不可读不编时序，注记入迁移留痕，guide_metrics 仍按时序未知判。"""
    receipt = item.get("审查回执")
    if not str(receipt or "").strip():
        return None, "未登记审查回执，送达与回执时序未核"
    cand = _receipt_path(receipt)
    if cand is None and not Path(str(receipt)).expanduser().is_absolute():
        alt = Path(ledger_path).expanduser().parent / str(receipt)
        cand = alt if alt.is_file() else None
    if cand is None:
        return None, "审查回执读不到，送达与回执时序未核"
    try:
        doc = json.loads(cand.read_text(encoding="utf-8"))
    except Exception:
        return None, "审查回执不可解析，送达与回执时序未核"
    at = parse_time(doc.get("at")) if isinstance(doc, dict) else None
    if at is None:
        return None, "审查回执 at 缺失/不可解析，送达时序未核"
    return at, f"审查回执 at={fmt_time(at)} 已核送达不早于回执"
