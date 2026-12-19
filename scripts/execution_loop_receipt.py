"""execution_loop_receipt.py — execution_loop.py 第三刀抽出的回执判定簇（外审修复10）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_receipt.py 先锁定现行为）：审查回执路径解析、
形态校验（schema/result）、task/seat 绑定、结论关键词判定（否定/条件词
优先于「通过」、暂缓类只阻通过不算封驳、否定封驳不误迁、英文 pass
词界、全角归一；与 Rust transition verdict 同表同序）。仅依赖 json、
pathlib 与簇内互调；REPO 按与原模块相同口径自本文件位置推导
（scripts/ 的父目录），不反向 import execution_loop，无循环导入，
import 时无副作用。execution_loop import re-export 全部 14 名，原入口
与外部 import 路径不变。
已知边界：monkeypatch execution_loop._receipt_path / _validate_review_receipt
/ REPO 等旧模块名不会影响本模块内部互调与 REPO（全仓 grep 零此类打桩点，
现行行为零变化，同第一、二刀口径）；日后打桩须打本模块路径。
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

__all__ = [
    "_receipt_path", "_validate_review_receipt", "_SEAT_ALIASES",
    "_receipt_binding", "_receipt_verdict_blob", "_VERDICT_PASS_BLOCKERS",
    "_VERDICT_REJECT_KEYWORDS", "_VERDICT_NEGATED_REJECT", "_verdict_norm",
    "_verdict_has_pass_word", "_verdict_passes", "_verdict_rejects",
    "_receipt_passes", "_receipt_rejects",
]


def _receipt_path(receipt):
    p = Path(str(receipt)).expanduser()
    if p.is_file():
        return p
    if not p.is_absolute() and (REPO / p).is_file():
        return REPO / p
    return None


def _validate_review_receipt(receipt):
    """刑部复审条件1：回执须非空文件、JSON 可解析、含 schema/result 字段。
    schema 须为 console-receipt/v1，result 须为非空字符串（刑部改法原文只定
    含字段，未定 result 枚举，不自创枚举误拦真回执）。返回错误串，空串=合格。
    只验形态不验内容真伪（审查是否真独立仍靠回执来源与刑部确认）。"""
    if not str(receipt or "").strip():
        return "无审查回执"
    p = _receipt_path(receipt)
    if p is None:
        return f"审查回执路径不存在（{receipt!r}）"
    try:
        text = p.read_text(encoding="utf-8")
    except Exception as e:
        return f"审查回执读不了（{e}）：{receipt!r}"
    if not text.strip():
        return f"审查回执为空文件（{receipt!r}），空回执不算审查"
    try:
        doc = json.loads(text)
    except Exception as e:
        return f"审查回执坏 JSON 不可解析（{e}）：{receipt!r}"
    if not isinstance(doc, dict):
        return f"审查回执 JSON 非对象（{receipt!r}），须含 schema/result 字段"
    if doc.get("schema") != "console-receipt/v1":
        return (f"审查回执 schema 不合格（{doc.get('schema')!r}，"
                f"须 console-receipt/v1）：{receipt!r}")
    if not isinstance(doc.get("result"), str) or not doc["result"].strip():
        return f"审查回执缺 result 字段或为空（{receipt!r}）"
    return ""


_SEAT_ALIASES = {"xingbu": "刑部", "menxia": "门下", "gongbu": "工部",
                 "bingbu": "兵部", "libu": "吏部", "hubu": "户部",
                 "libu-rites": "礼部"}


def _receipt_binding(receipt, cid=None, reviewer=None):
    """回执绑定校验（焊账本刑部审附带观察）：回执含 task_id/commitment_id/id
    时须与承诺 id 对应，含 seat/reviewer/审查席 时须与审查席对应（slug 别名
    归一）；缺失不拒绝但返回明标未绑定的留痕注记。返回 (错误串, 留痕注记)。"""
    err = _validate_review_receipt(receipt)
    if err:
        return err, ""
    doc = json.loads(_receipt_path(receipt).read_text(encoding="utf-8"))
    bound = []
    for key in ("task_id", "commitment_id", "承诺id", "id"):
        v = doc.get(key)
        if isinstance(v, str) and v.strip():
            if cid and v.strip() != str(cid):
                return (f"审查回执绑定不符：回执 {key}={v.strip()!r} 与承诺 "
                        f"{cid} 不对应，任意回执不许完成任意条目，拒绝"), ""
            bound.append(f"承诺id={v.strip()}")
            break
    for key in ("seat", "reviewer", "review_seat", "审查席"):
        v = doc.get(key)
        if isinstance(v, str) and v.strip():
            seat = _SEAT_ALIASES.get(v.strip().lower(), v.strip())
            if reviewer and seat != str(reviewer).strip():
                return (f"审查回执绑定不符：回执 {key}={v.strip()!r} 与审查席 "
                        f"{reviewer} 不对应，拒绝"), ""
            bound.append(f"审查席={seat}")
            break
    if len(bound) == 2:
        return "", "回执绑定已核（" + "、".join(bound) + "）"
    missing = "承诺id" if not any(b.startswith("承诺id") for b in bound) else "审查席"
    return "", (f"回执未完全绑定（缺{missing}绑定"
                + (f"，已核{'、'.join(bound)}" if bound else "，无 task_id/seat")
                + "，明标未绑定）")


def _receipt_verdict_blob(receipt):
    doc = json.loads(_receipt_path(receipt).read_text(encoding="utf-8"))
    return str(doc.get("verdict") or "") + " " + str(doc.get("result") or "")


# 回执结论关键词口径（刑部审继续开发条件1，三处同改）：否定/条件词
# 优先于「通过」子串——「未通过/没通过/不予通过/尚未通过/有条件通过」
# 不得洗白迁完成；对称面「未封驳」等否定封驳不得误迁封驳返工。
# 英文同理：not pass/conditional 不算通过，not reject 不算封驳。
# 暂缓/延期/待定类同理只阻通过不算封驳（推进批小修，枚举漏网收口）。
# 全角转半角+小写后匹配（ＰＡＳＳ/pass/PASS 同口径），pass 须词界
# （password/compass 不算通过）。与 Rust transition::verdict_passes/
# verdict_rejects 同表同序，矩阵对照逐例比机器码。
_VERDICT_PASS_BLOCKERS = (
    "封驳", "封駁", "不通过", "不通過", "未通过", "未通過", "没通过",
    "沒通過", "不予通过", "不予通過", "尚未通过", "尚未通過", "未能通过",
    "未能通過", "无法通过", "無法通過", "暂未通过", "暫未通過", "不得通过",
    "不得通過", "拒绝通过", "拒絕通過", "有条件", "有條件", "附条件",
    "附條件", "带条件", "帶條件",
    # 暂缓类 (推进批小修): 暂缓/延期/待定既非无条件通过、也非封驳,
    # 只进通过阻断表、不进封驳表——「暂缓通过」不得洗白迁完成,
    # 也不得误迁封驳返工。与 Rust VERDICT_PASS_BLOCKERS 同表同序。
    "暂缓", "暫緩", "暂不", "暫不", "暂定", "暫定", "延期", "延後",
    "延后", "推迟", "推遲", "搁置", "擱置", "缓议", "緩議", "待定",
    "待审", "待審", "待复审", "待復審", "待复核", "待復核",
    "fail", "reject", "conditional", "not pass", "never pass",
    "deferred", "defer", "pending", "postponed", "on hold", "on-hold")
_VERDICT_REJECT_KEYWORDS = (
    "封驳", "封駁", "不通过", "不通過", "未通过", "未通過", "没通过",
    "沒通過", "不予通过", "不予通過", "尚未通过", "尚未通過", "未能通过",
    "未能通過", "无法通过", "無法通過", "暂未通过", "暫未通過",
    "拒绝通过", "拒絕通過",
    "fail", "reject", "not pass", "never pass")
_VERDICT_NEGATED_REJECT = (
    "尚未封驳", "尚未封駁", "未被封驳", "未被封駁", "不予封驳", "不予封駁",
    "未封驳", "未封駁", "没封驳", "沒封駁", "非封驳", "非封駁", "无封驳",
    "無封駁", "不封驳", "不封駁",
    "not reject", "no reject", "never reject",
    "not fail", "no fail", "never fail")


def _verdict_norm(blob):
    return "".join(chr(ord(ch) - 0xFEE0) if "\uFF01" <= ch <= "\uFF5E"
                   else ch for ch in str(blob or "")).lower()


def _verdict_has_pass_word(norm):
    """英文 pass 词界匹配：pass/passed/passes/passing 算，password/
    compass 不算（与 Rust 同逻辑）。"""
    start = 0
    while True:
        i = norm.find("pass", start)
        if i < 0:
            return False
        prev_ok = i == 0 or not ("a" <= norm[i - 1] <= "z")
        rest = norm[i + 4:]
        if prev_ok:
            if not rest or not ("a" <= rest[0] <= "z"):
                return True
            for suf in ("ed", "es", "ing"):
                if rest.startswith(suf):
                    tail = rest[len(suf):]
                    if not tail or not ("a" <= tail[0] <= "z"):
                        return True
        start = i + 1


def _verdict_passes(blob):
    """结论明示无条件通过：无否定/条件/封驳词，且含通过/pass。"""
    norm = _verdict_norm(blob)
    if any(k in norm for k in _VERDICT_PASS_BLOCKERS):
        return False
    return "通过" in norm or "通過" in norm or _verdict_has_pass_word(norm)


def _verdict_rejects(blob):
    """结论明示封驳/不通过：先剔否定封驳短语（未封驳等），再查封驳词；
    「有条件通过」不算封驳。"""
    norm = _verdict_norm(blob)
    for k in _VERDICT_NEGATED_REJECT:
        norm = norm.replace(k, "")
    return any(k in norm for k in _VERDICT_REJECT_KEYWORDS)


def _receipt_passes(receipt, cid=None, reviewer=None):
    """迁完成验结论（焊账本刑部审条件1）：格式+绑定合格且结论明示通过、
    非封驳/不通过，才算审过。返回错误串，空串=通过。"""
    err, _note = _receipt_binding(receipt, cid, reviewer)
    if err:
        return err
    blob = _receipt_verdict_blob(receipt)
    if not _verdict_passes(blob):
        return (f"审查回执结论非通过（非无条件通过：{blob[:80]}），未通过/有条件"
                "通过/封驳均不算审过，拒绝晋升")
    return ""


def _receipt_rejects(receipt, cid=None, reviewer=None):
    """迁封驳返工验结论（焊账本刑部审条件1对称面）：结论须明示封驳/不通过，
    通过回执拒绝迁封驳。返回错误串，空串=封驳结论成立。"""
    err, _note = _receipt_binding(receipt, cid, reviewer)
    if err:
        return err
    blob = _receipt_verdict_blob(receipt)
    if _verdict_rejects(blob):
        return ""
    return (f"审查回执结论未明示封驳/不通过（{blob[:80]}），"
            "通过/有条件通过/未封驳回执不许迁封驳返工，拒绝")
