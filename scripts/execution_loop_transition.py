"""execution_loop_transition.py — execution_loop.py 第六刀抽出的状态迁移判定簇（外审修复13）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_transition.py 先锁定现行为）：状态机常量
STATUSES/TRANSITIONS、暂停全拦与 adjudicate 关闭出口、终态、未知只许
adjudicate、非法迁移、回执通过/封驳判定、Rust transition-check 单判定
包装（事实提取+fail-closed）与 disabled 回滚纯 Python 原判定。只判定
不落盘：账本写路径 update_status/adjudicate 仍在 execution_loop。
依赖 execution_loop_helpers 的 _norm_text/is_paused、
execution_loop_receipt 的回执形态/绑定/结论判定、
execution_loop_claim_decide 的 _string_pairs 与 stdlib；REPO 按本文件
位置推导与原模块同口径。execution_loop import re-export 全部 9 名，
原入口与外部 import 路径不变。本模块不反向 import execution_loop，
无循环导入；import 时无副作用。
已知边界：monkeypatch execution_loop._rust_transition_check /
_transition_single_check / STATUSES / TRANSITIONS 等旧模块名不会影响
本模块内部互调（函数 __globals__ 指向本模块；全仓 grep 零此类打桩点，
外部引用仅 succession_probe 读 el.STATUSES，re-export 同一对象故行为
零变化，同前五刀口径）；日后打桩须打本模块路径并断言补丁生效。
STATUSES/TRANSITIONS 为可变对象，re-export 与原模块共享同一对象，
任一方原地修改全局可见；重绑 execution_loop.STATUSES 不会同步本模块。
"""
import json
import os
import subprocess
from pathlib import Path

from execution_loop_claim_decide import _string_pairs
from execution_loop_helpers import _norm_text, is_paused
from execution_loop_receipt import (
    _receipt_binding, _receipt_verdict_blob, _validate_review_receipt,
    _verdict_passes, _verdict_rejects,
)

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

__all__ = [
    "STATUSES", "TRANSITIONS", "TRANSITION_RUST_TIMEOUT_SEC",
    "_transition_paused", "_receipt_verdict_or_none",
    "_transition_reject_reason", "_rust_transition_check",
    "_transition_single_check", "_transition_check_note",
]


STATUSES = ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"]
# 刑部条件1：封驳返工/阻塞不许直跳在跑（须重走 dispatch-prepare 置待派/可派），
# 阻塞没跑过不许直跳待审。
TRANSITIONS = {
    "待派": {"在跑", "阻塞", "未知"},
    "在跑": {"待审", "阻塞", "待派", "未知"},
    "待审": {"完成", "封驳返工", "阻塞"},
    "封驳返工": {"待派", "阻塞"},
    "阻塞": {"待派"},
    "完成": set(),
    # 未知不重派：update-status 不许迁出未知，只能 adjudicate 对账裁定。
    "未知": set(),
}


# ---------------------------------------------------------------- 状态迁移 Rust 单判定
# 补位续批B：transition-check 单判定（迁移表/未知出口/回执结论/暂停
# 全拦/终态），update-status/adjudicate 锁内写账本前调用，Python 只
# 提取事实，任一拒绝账本不变；其余护栏（迁在跑登记/指纹/额度、待审
# 证据、回执形态与绑定）仍 Python。_transition_reject_reason 仅供
# 回滚与矩阵对照。
# 暂停口径（条件2 定版）：update 全迁拦，adjudicate 只许限迁阻塞/完成
# 关闭出口（理由+证据+通过回执）；规范化只走 _norm_text 单一实现
# （全角已并入 is_paused），claim/prepare/refill/transition 同口径。
# 二进制缺失/超时/输出畸形按
# claim-check 口径 fail-closed 并明标回滚法；TRANSITION_RUST_CHECK=0
# 回滚纯 Python（降级运行非等价，返回值/留痕明标 disabled，限时应急）。
TRANSITION_RUST_TIMEOUT_SEC = 5  # 锁内子进程超时（同 claim-check）


def _transition_paused(fields):
    """fields 为全部字符串键值对，键名与值都扫（同 Rust is_paused_fields）。
    规范化只走 _norm_text 单一实现（全角已并入，条件2），与 is_paused
    同口径，不再另立一套。"""
    keywords = ("种种", "secondchance", "zhongzhong")
    return any(k in _norm_text(text)
               for pair in fields for text in pair for k in keywords)


def _receipt_verdict_or_none(receipt):
    """回执形态合格才给结论串（verdict+result），缺失/不合格给 None；
    形态与绑定细节仍由 _receipt_binding 在原护栏报错。"""
    if _validate_review_receipt(receipt):
        return None
    return _receipt_verdict_blob(receipt)


def _transition_reject_reason(mode, frm, to, fields, receipt_verdict):
    """Python 状态迁移原判定（与 Rust transition::transition_check 同
    口径同顺序）：返回 (机器码, 拒绝原因)，None=可迁移。单判定后仅供
    TRANSITION_RUST_CHECK=0 回滚与矩阵对照。"""
    if mode not in ("update-status", "adjudicate"):
        return ("invalid_mode",
                f"迁移入口非法：{mode!r}，只许 update-status/adjudicate，账本不变")
    frm_s, to_s = str(frm or "").strip(), str(to or "").strip()
    if frm_s not in STATUSES or to_s not in STATUSES:
        return ("invalid_status",
                f"状态非法：{frm!r} → {to!r}，须为 {'/'.join(STATUSES)}，账本不变")
    paused = _transition_paused(fields)
    # 暂停关闭出口定版（刑部审继续开发条件2 方案ii）：暂停条目唯一出口
    # 是 adjudicate 限迁阻塞/完成，且须理由+证据（adjudicate 入口必填）
    # +通过回执（下方 receipt 判定）；update-status 全拦，adjudicate
    # 迁待派/待审等一律 paused。解除暂停本身仍只许绽令改条目。
    paused_exit = paused and mode == "adjudicate" and to_s in ("阻塞", "完成")
    if paused and not paused_exit:
        return ("paused",
                "暂停项目全拦：属暂停项目，update-status 全迁拦、"
                "adjudicate 只许限迁阻塞/完成关闭出口（理由+证据+通过"
                "回执），账本不变")
    if frm_s == "完成":
        return ("terminal", "已完成（终态）不可迁：终态拒绝迁移，账本不变")
    if mode == "update-status":
        if frm_s == "未知":
            return ("unknown_only_adjudicate",
                    "未知不重派：状态=未知，update-status 不许迁出，"
                    "只能 adjudicate 对账裁定，账本不变")
        if to_s not in TRANSITIONS.get(frm_s, set()):
            allowed = "/".join(sorted(TRANSITIONS.get(frm_s, set()))) \
                or "无（终态）"
            return ("illegal_transition",
                    f"非法状态迁移拒绝：{frm_s} → {to_s} 不允许"
                    f"（{frm_s} 只许 → {allowed}），账本不变")
    else:
        if to_s not in ("待派", "待审", "阻塞", "完成"):
            return ("adjudicate_target_invalid",
                    f"裁定目标非法：{to_s}，只许 待派/待审/阻塞/完成，账本不变")
        if to_s != "完成" and frm_s != "未知" and not paused_exit:
            return ("adjudicate_only_from_unknown",
                    f"裁定迁{to_s}只许从未知：状态={frm_s}，"
                    "常规迁移走 update-status，账本不变")
    if (to_s == "完成" or paused_exit) and not (
            receipt_verdict is not None
            and _verdict_passes(receipt_verdict)):
        return ("receipt_not_passed",
                "拒绝迁完成/暂停关闭：审查回执结论未明示无条件通过"
                "（未通过/有条件通过/封驳/无合格回执均不算），"
                "审过才算完成，账本不变")
    if to_s == "封驳返工" and not (
            receipt_verdict is not None
            and _verdict_rejects(receipt_verdict)):
        return ("receipt_not_rejected",
                "拒绝迁封驳返工：审查回执结论未明示封驳/不通过"
                "（或无合格回执），通过回执不许迁封驳，账本不变")
    return None


def _rust_transition_check(mode, frm, to, fields, receipt_verdict):
    """Rust transition-check --stdin 单判定（锁内调用，超时 5s）。

    返回 ("ok"|"disabled", None) 或 ("rejected", (机器码, Rust 拒绝原因))；
    二进制缺失/不可执行/超时/输出畸形一律 fail-closed 抛 ValueError
    并明标回滚开关。TRANSITION_RUST_CHECK=0 关闭回滚纯 Python。
    只送入口/起止状态/全部字符串键值对/回执结论串，不送 token 与文件路径，
    子进程 stdout/stderr 原文不进报错（只取结构化 code/error 并截断）。"""
    if os.environ.get("TRANSITION_RUST_CHECK") == "0":
        return "disabled", None
    payload = {"mode": str(mode or ""), "from": str(frm or ""),
               "to": str(to or ""),
               "fields": [list(pair) for pair in fields],
               "receiptVerdict": receipt_verdict}
    bin_path = os.environ.get("CONSOLE_CORE_BIN") or str(
        REPO / "backend" / "core-rust" / "target" / "release" / "console-core")
    rollback = ("回滚法：TRANSITION_RUST_CHECK=0 关闭 Rust 校验走纯 Python"
                "（返回值/留痕明标 rustCheck=disabled，降级非等价）")

    def fail_closed(detail):
        raise ValueError(
            f"Rust transition-check 不可用（{detail}），fail-closed 拒绝迁移，"
            f"账本不变；{rollback}")

    try:
        # ensure_ascii=True: 孤代理转义后子进程可解析 (同 claim-check)。
        payload_text = json.dumps(payload, ensure_ascii=True)
    except Exception as e:
        fail_closed(f"事实序列化异常 {type(e).__name__}")
    try:
        proc = subprocess.run(
            [bin_path, "transition-check", "--stdin"],
            input=payload_text,
            text=True, capture_output=True,
            timeout=TRANSITION_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        fail_closed(f"子进程超时 {TRANSITION_RUST_TIMEOUT_SEC}s")
    except OSError as e:
        fail_closed(f"二进制缺失/不可执行 {bin_path}（{type(e).__name__}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        fail_closed(f"输出畸形非 JSON（rc={proc.returncode}）")
    if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
        fail_closed(f"输出畸形缺 ok 布尔（rc={proc.returncode}）")
    if out["ok"] and proc.returncode == 0:
        return "ok", None
    if not out["ok"] and proc.returncode == 1:
        return "rejected", (str(out.get("code") or "unknown")[:64],
                             str(out.get("error") or "（Rust 未给原因）")[:300])
    fail_closed(f"输出与退出码矛盾（ok={out['ok']} rc={proc.returncode}）")


def _transition_single_check(item, cid, mode, to, receipt):
    """锁内 Rust transition-check 单判定（补位续批B全量矩阵零不一致
    后由双判定切换）：Python 只提取事实（全部字符串键值对/回执结论
    串），判定（迁移表/未知出口/回执结论/暂停/终态）唯一来源 Rust；
    回执形态/绑定细节仍 Python 护栏报错。TRANSITION_RUST_CHECK=0
    回滚 Python 原判定并明标降级非等价。返回 "ok"|"disabled"。
    receipt 为已解析的回执路径（update 取参数或条目存量，
    adjudicate 取参数）。事实提取异常 fail-closed 拒绝账本不变。"""
    try:
        fields = list(_string_pairs(item))
        verdict = _receipt_verdict_or_none(receipt) \
            if to in ("完成", "封驳返工") or mode == "adjudicate" else None
    except Exception as e:
        raise ValueError(
            f"transition 事实提取异常（{type(e).__name__}），fail-closed "
            "拒绝迁移，账本不变；回滚法：TRANSITION_RUST_CHECK=0 关闭 "
            "Rust 单判定走纯 Python（降级非等价）")
    # 回执形态/绑定细节留 Python 报错：拒绝时附上，不丢空文件/坏
    # JSON/schema/result/绑定不符等具体原因（结论判定本身归 Rust）。
    receipt_detail = ""
    if to in ("完成", "封驳返工") or (
            mode == "adjudicate" and to == "阻塞" and is_paused(item)):
        receipt_detail = _receipt_binding(
            receipt, cid, item.get("审查席"))[0]
    detail_note = (f"；Python 回执形态/绑定校验：{receipt_detail}"
                   if receipt_detail else "")
    rust_check, rust_reject = _rust_transition_check(
        mode, item.get("状态"), to, fields, verdict)
    if rust_check == "disabled":
        py_reject = _transition_reject_reason(
            mode, item.get("状态"), to, fields, verdict)
        if py_reject:
            raise ValueError(
                f"拒绝迁移：承诺 {cid} [{py_reject[0]}] {py_reject[1]}"
                "（TRANSITION_RUST_CHECK=0 回滚纯 Python，降级非等价）"
                + detail_note)
        return "disabled"
    if rust_check == "rejected":
        code, msg = rust_reject
        raise ValueError(
            f"Rust transition-check 拒绝迁移：承诺 {cid} [{code}] {msg}"
            + detail_note)
    return rust_check


def _transition_check_note(rust_check):
    return ("transition判定=rust单判定" if rust_check == "ok" else
            "transition判定=disabled（TRANSITION_RUST_CHECK=0 回滚纯 "
            "Python，降级非等价）")
