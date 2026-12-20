"""execution_loop_rust_core.py — execution_loop.py 第十一刀抽出的 prepare/refill Rust 单判定调用簇（外审修复18）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_rust_core.py 先锁定现行为）：PREPARE_RUST_TIMEOUT_SEC/
REFILL_RUST_TIMEOUT_SEC 子进程超时常量、_rust_core_call console-core
子命令单判定调用（env 开关回滚 disabled、缺失/超时/畸形 fail-closed）、
_rust_prepare_check_coded/_rust_prepare_check prepare-check 包装、
_prepare_single prepare 单判定（disabled 回滚 Python _prepare_decide
明标降级非等价）、_prepare_check_note 判定来源文案、_guard_message
guard 拒绝文案组装、_rust_refill_check refill-check 包装。依赖已切
模块 execution_loop_prepare_facts（_strip_private_facts/_prepare_decide/
_guard_decide）、execution_loop_refill_facts（_refill_skip_detail）与
stdlib；REPO 按本文件位置推导与原模块同口径（同 claim_decide/
transition），不读原文件可变全局、无账本写路径（只调子进程单判定，
写账本仍唯一写者 mutate_ledger 留原文件）。execution_loop import
re-export 全部 9 名，原入口与外部 import 路径不变。本模块不反向
import execution_loop，无循环导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响本
模块内部互调（函数 __globals__ 指向本模块，如 _prepare_single 调
_rust_prepare_check_coded、_rust_refill_check 调 _rust_core_call 与
_refill_skip_detail），改 execution_loop.PREPARE_RUST_TIMEOUT_SEC/
REFILL_RUST_TIMEOUT_SEC 也不更新本模块常量与内部引用；全仓 grep
零此类打桩/重绑点（外部引用仅 refill_facts 模块/测试注释提及旧
位置，同前十刀口径）。日后打桩须打本模块路径并断言补丁生效。
"""
import json
import os
import subprocess
from pathlib import Path

from execution_loop_prepare_facts import (
    _guard_decide, _prepare_decide, _strip_private_facts,
)
from execution_loop_refill_facts import _refill_skip_detail

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

PREPARE_RUST_TIMEOUT_SEC = 5  # 子进程超时（同 claim/transition-check）


REFILL_RUST_TIMEOUT_SEC = 5


def _rust_core_call(subcommand, facts, env_switch, timeout_sec):
    """调 console-core 子命令单判定：返回 (rust_check, 输出dict)。
    env_switch=0 回滚 disabled；缺失/超时/畸形 fail-closed 抛
    ValueError 并明标回滚法。子进程原文不进报错。"""
    if os.environ.get(env_switch) == "0":
        return "disabled", None
    bin_path = os.environ.get("CONSOLE_CORE_BIN") or str(
        REPO / "backend" / "core-rust" / "target" / "release" / "console-core")
    rollback = (f"回滚法：{env_switch}=0 关闭 Rust 校验走纯 Python"
                "（明标 rustCheck=disabled，降级非等价）")

    def fail_closed(detail):
        raise ValueError(
            f"Rust {subcommand} 不可用（{detail}），fail-closed 拒绝，"
            f"账本不变；{rollback}")

    try:
        # ensure_ascii=True: 孤代理等畸形字符串转义后子进程可解析
        # (Rust 侧落 U+FFFD, 不改变暂停关键词判定, 同 claim-check)。
        payload_text = json.dumps(_strip_private_facts(facts),
                                  ensure_ascii=True)
    except Exception as e:
        fail_closed(f"事实序列化异常 {type(e).__name__}")
    try:
        proc = subprocess.run(
            [bin_path, subcommand, "--stdin"],
            input=payload_text,
            text=True, capture_output=True, timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        fail_closed(f"子进程超时 {timeout_sec}s")
    except OSError as e:
        fail_closed(f"二进制缺失/不可执行 {bin_path}（{type(e).__name__}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        fail_closed(f"输出畸形非 JSON（rc={proc.returncode}）")
    if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
        fail_closed(f"输出畸形缺 ok 布尔（rc={proc.returncode}）")
    return proc, out


def _rust_prepare_check_coded(facts):
    """Rust prepare-check 单判定：返回 (rust_check, outcome, code,
    [(预检机器码, 文案)])；fail-closed 抛 ValueError。文案随判定
    返回，Python 不再重判生成。旧二进制无 precheckMessages 时
    以机器码作文案（仍拒绝，文案降级明标在报告口径）。"""
    got = _rust_core_call("prepare-check", facts, "PREPARE_RUST_CHECK",
                          PREPARE_RUST_TIMEOUT_SEC)
    if got[0] == "disabled":
        return "disabled", None, None, []
    proc, out = got
    if out["ok"] and proc.returncode == 0 \
            and out.get("outcome") in ("proceed", "idempotent"):
        return "ok", out["outcome"], out["outcome"], []
    if not out["ok"] and proc.returncode == 1 \
            and isinstance(out.get("code"), str):
        codes = out.get("precheckCodes")
        codes = [str(c)[:64] for c in codes] if isinstance(codes, list) \
            else []
        messages = out.get("precheckMessages")
        messages = [str(m)[:500] for m in messages] \
            if isinstance(messages, list) else []
        coded = [(c, messages[i] if i < len(messages) else c)
                 for i, c in enumerate(codes)]
        return "rejected", "reject", out["code"][:64], coded
    raise ValueError(
        f"Rust prepare-check 输出与退出码矛盾（ok={out['ok']} "
        f"rc={proc.returncode}），fail-closed 拒绝，账本不变；"
        "回滚法：PREPARE_RUST_CHECK=0 关闭 Rust 单判定走纯 Python"
        "（明标 rustCheck=disabled，降级非等价）")


def _rust_prepare_check(facts):
    """兼容签名（矩阵/自测比机器码）：返回 (rust_check, outcome,
    code, precheck_codes)。"""
    rust_check, outcome, code, coded = _rust_prepare_check_coded(facts)
    return rust_check, outcome, code, [c for c, _m in coded]


def _prepare_single(facts):
    """prepare Rust 单判定（补位续批B全量矩阵零不一致后由双判定
    切换）：返回 (outcome, code, precheck_coded, rust_check, "")。
    Python 只提取事实；PREPARE_RUST_CHECK=0 回滚 Python 原判定
    并明标降级非等价。"""
    rust_check, outcome, code, coded = _rust_prepare_check_coded(facts)
    if rust_check == "disabled":
        py_outcome, py_code, py_coded = _prepare_decide(facts)
        return py_outcome, py_code, py_coded, "disabled", ""
    return outcome, code, coded, "ok", ""


def _prepare_check_note(rust_check):
    return ("prepare判定=rust单判定" if rust_check == "ok" else
            "prepare判定=disabled（PREPARE_RUST_CHECK=0 回滚纯 "
            "Python，降级非等价）")


def _guard_message(facts):
    """guard 拒绝文案（事实组装，非判定）：判定码已由单判定给出。"""
    decided = _guard_decide(facts["guard"])
    if decided:
        return decided[1]
    return "guard 护栏拦截（kill switch/单日上限），不注入不过闸不派"


def _rust_refill_check(facts):
    """Rust refill-check 单判定：返回 (rust_check, outcome_dict)；
    fail-closed 抛 ValueError（调用方不推荐明标）。skipped 含
    precheck_coded 文案与 detail（依赖/写锁/审查负载）。"""
    got = _rust_core_call("refill-check", facts, "REFILL_RUST_CHECK",
                          REFILL_RUST_TIMEOUT_SEC)
    if got[0] == "disabled":
        return "disabled", None
    proc, out = got
    valid = out["ok"] and proc.returncode == 0 \
        and isinstance(out.get("gap"), (int, float)) \
        and isinstance(out.get("want"), (int, float)) \
        and isinstance(out.get("recommend"), list) \
        and all(isinstance(x, str) for x in out["recommend"]) \
        and isinstance(out.get("skipped"), list) \
        and all(isinstance(x, dict) and isinstance(x.get("id"), str)
                and isinstance(x.get("code"), str)
                for x in out["skipped"])
    if not valid:
        raise ValueError(
            f"Rust refill-check 输出畸形（ok={out['ok']} "
            f"rc={proc.returncode}），fail-closed 拒绝，账本不变；"
            "回滚法：REFILL_RUST_CHECK=0 关闭 Rust 单判定走纯 Python"
            "（明标 rustCheck=disabled，降级非等价）")

    def skipped_entry(x):
        codes = [str(c)[:64] for c in x.get("precheckCodes") or []
                 if isinstance(c, str)]
        messages = x.get("precheckMessages")
        messages = [str(m)[:500] for m in messages] \
            if isinstance(messages, list) else []
        detail = x.get("detail") if isinstance(x.get("detail"), dict) \
            else {}
        clash = detail.get("clash")
        return {
            "id": x["id"], "code": x["code"][:64],
            "precheck_codes": codes,
            "precheck_coded": [(c, messages[i] if i < len(messages) else c)
                               for i, c in enumerate(codes)],
            "detail": _refill_skip_detail(x["code"], detail, clash),
        }
    return "ok", {
        "gap": int(out["gap"]), "want": int(out["want"]),
        "daily_left": int(out["dailyLeft"])
        if isinstance(out.get("dailyLeft"), (int, float)) else None,
        "recommend": list(out["recommend"]),
        "skipped": [skipped_entry(x) for x in out["skipped"]],
    }
