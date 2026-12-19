"""execution_loop_claim_decide.py — execution_loop.py 第五刀抽出的领取判定簇（外审修复12）。

自 scripts/execution_loop.py 逐字搬移（行为零变化）：全部字符串键值对
提取（claim/transition/prepare/refill 共用）、claim 参数校验、epoch
微秒换算、Python claim 原判定（回滚/矩阵对照）与 Rust claim-check
单判定包装（事实提取+fail-closed）。只判定不落盘：账本写路径
claim_item/heartbeat/release 仍在 execution_loop。依赖 execution_loop_helpers
的 is_paused/claim_of/claim_active/parse_time（第一刀单源）与 stdlib；
REPO 按本文件位置推导与原模块同口径。execution_loop import re-export
全部 6 名，原入口与外部 import 路径不变。本模块不反向 import
execution_loop，无循环导入；import 时无副作用。
已知边界：monkeypatch execution_loop._rust_claim_check 等旧模块名不会
影响 claim_item 内部互调以外的本模块互调（全仓 grep 零此类打桩点，
现行行为零变化，同前四刀口径）。
"""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from execution_loop_helpers import claim_active, claim_of, is_paused, parse_time

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

__all__ = [
    "CLAIM_RUST_TIMEOUT_SEC", "_string_pairs", "_claim_params_reject",
    "_epoch_us", "_claim_reject_reason", "_rust_claim_check",
]


# ---------------------------------------------------------------- 独占领取/裁定
CLAIM_RUST_TIMEOUT_SEC = 5  # 锁内子进程超时（Rust接线第二批路C）


def _string_pairs(obj):
    """全部字符串键值对（_all_strings 口径，键名也送）：每个字符串要么作
    键、要么作值出现在某一对里，供 Rust 做暂停变体扫描。非字符串键
    （int/bytes/tuple 等）下的字符串值也要送（补位批B矩阵抓到旧版丢值，
    claim/transition/prepare/refill 共用本提取，同修）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield [k, v if isinstance(v, str) else ""]
            elif isinstance(v, str):
                yield ["", v]
            if not isinstance(v, str):
                yield from _string_pairs(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            if isinstance(v, str):
                yield ["", v]
            else:
                yield from _string_pairs(v)


def _claim_params_reject(holder, lease_seconds):
    """claim 参数校验（薄壳，判定外）：holder 非空、租约 60–3600 秒。
    返回拒绝原因，None=参数合法。类型畸形（None/list/非数字串）同拒。"""
    if not str(holder or "").strip():
        return "claim 须 --holder 写明领取席/路，账本不变"
    try:
        lease = int(lease_seconds)
    except (TypeError, ValueError):
        return f"租约 {lease_seconds!r} 秒非法：须 60–3600，账本不变"
    if not (60 <= lease <= 3600):
        return f"租约 {lease_seconds} 秒非法：须 60–3600，账本不变"
    return None


def _epoch_us(dt):
    """aware datetime -> epoch 微秒整数（整数运算，不经 float 不丢精度）。"""
    return (dt - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(
        microseconds=1)


def _claim_reject_reason(item, cid, now):
    """Python claim 原判定：返回拒绝原因，None=可领。只判定不落盘。
    2026-12-19 补位批B 全量矩阵零不一致后生产切 Rust 单判定，本函数
    仅供 CLAIM_RUST_CHECK=0 回滚（降级非等价明标）与矩阵对照。"""
    if is_paused(item):
        return f"暂停项目不领取：承诺 {cid} 属暂停项目，拒绝 claim，账本不变"
    if item.get("状态") == "未知":
        return (f"未知不重派：承诺 {cid} 状态=未知，禁止 claim，"
                "只能 adjudicate 对账裁定，账本不变")
    if item.get("状态") != "待派":
        return f"拒绝 claim：承诺 {cid} 状态={item.get('状态')} 非待派，账本不变"
    if item.get("待批准"):
        return f"拒绝 claim：承诺 {cid} 待批准，审批默认开，账本不变"
    if claim_active(item, now):
        c = claim_of(item)
        return (f"重复触发不双派：承诺 {cid} 已被 {c.get('holder')} 独占领取"
                f"（租约至 {c.get('expires_at')}），本路拒绝；"
                "只能 reconcile 对账，账本不变")
    return None


def _rust_claim_check(item, holder, now, lease_seconds):
    """Rust claim-check --stdin 单判定（锁内调用，超时 5s；补位批B）。

    Python 只提取事实（状态/待批准/全部字符串键值对/既有领取 holder+
    token 的 sha256 哈希+租约到期微秒+回收次数/holder/now 微秒/lease），
    判定（暂停/未知/非待派/待批准/活跃租约/过期回收）唯一来源 Rust；
    真 token 永不传给子进程、不落日志，落盘唯一写者仍 Python
    mutate_ledger。返回 ("ok", None, reclaimed) /
    ("rejected", Rust 拒绝原因, None) / ("disabled", None, None)
    （CLAIM_RUST_CHECK=0 回滚，调用方走 Python 原判定并明标降级）。
    二进制缺失/不可执行/超时/输出畸形/事实提取异常一律 fail-closed
    抛 ValueError 并明标回滚法，不回落 Python 造绿。"""
    if os.environ.get("CLAIM_RUST_CHECK") == "0":
        return "disabled", None, None
    bin_path = os.environ.get("CONSOLE_CORE_BIN") or str(
        REPO / "backend" / "core-rust" / "target" / "release" / "console-core")
    rollback = ("回滚法：CLAIM_RUST_CHECK=0 关闭 Rust 单判定走纯 Python"
                "（降级运行非等价，返回值明标 rustCheck=disabled/"
                "degraded=true，恢复后立即切回）")

    def fail_closed(detail):
        raise ValueError(
            f"Rust claim-check 不可用（{detail}），fail-closed 拒绝 claim，"
            f"账本不变；{rollback}")

    try:
        c = claim_of(item)
        existing = None
        if c.get("token_hash"):
            exp = parse_time(c.get("expires_at"))
            try:
                reclaims = max(0, int(c.get("reclaims", 0)))
            except (TypeError, ValueError):
                reclaims = 0
            existing = {"holder": str(c.get("holder") or ""),
                        "tokenHash": str(c["token_hash"]),
                        "expiresAtUs": str(_epoch_us(exp)) if exp else None,
                        "reclaims": reclaims}
        payload = {"status": str(item.get("状态") or ""),
                   "pendingApproval": bool(item.get("待批准")),
                   "fields": list(_string_pairs(item)),
                   "holder": str(holder),
                   "nowUs": str(_epoch_us(now)),
                   "leaseSeconds": int(lease_seconds),
                   "existing": existing}
        # ensure_ascii=True: 孤代理等畸形字符串转义后子进程可解析
        # (Rust 侧落 U+FFFD, 不改变暂停关键词判定), 不再 UnicodeEncodeError 崩。
        payload_text = json.dumps(payload, ensure_ascii=True)
    except Exception as e:
        fail_closed(f"事实提取异常 {type(e).__name__}")
    try:
        proc = subprocess.run(
            [bin_path, "claim-check", "--stdin"],
            input=payload_text,
            text=True, capture_output=True,
            timeout=CLAIM_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        fail_closed(f"子进程超时 {CLAIM_RUST_TIMEOUT_SEC}s")
    except OSError as e:
        fail_closed(f"二进制缺失/不可执行 {bin_path}（{type(e).__name__}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        fail_closed(f"输出畸形非 JSON（rc={proc.returncode}）")
    if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
        fail_closed(f"输出畸形缺 ok 布尔（rc={proc.returncode}）")
    if out["ok"] and proc.returncode == 0:
        if not isinstance(out.get("reclaimed"), bool):
            fail_closed(f"输出畸形缺 reclaimed 布尔（rc={proc.returncode}）")
        return "ok", None, out["reclaimed"]
    if not out["ok"] and proc.returncode == 1:
        return ("rejected",
                str(out.get("error") or "（Rust 未给原因）")[:300], None)
    fail_closed(f"输出与退出码矛盾（ok={out['ok']} rc={proc.returncode}）")
