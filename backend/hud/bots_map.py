#!/usr/bin/env python3
"""bots_map.py — 常驻席位 ↔ BOT 档案目录 ↔ 会话 cwd 的共用映射 (2026-12-17 工部).

机制借鉴 scherff 的"席位/账号身份可解析"思路, 不搬代码不引依赖: 它按账号目录
切登录态, 我们按 ~/workspace/bots/<id>/ 的 BOT.md 头一行 "# <席位名>（职能）"
解析席位名, 会话按 cwd 前缀归属到席位 (落不到明标 None, 不硬猜)。

消费方:
- collector.py: 实时溢出侦听命中时给告警卡附上"该席位已换到X/需换道"提示;
- rollover.py: 交接迁移按席位定位目标 BOT 档案 (MEMORY.md + handoffs/)。
只读, 不写任何档案; 目录或 BOT.md 缺失返回空映射, 由调用方降级处理。
环境变量 CONSOLE_BOTS_DIR 覆核目录 (测试沙箱用)。
"""
import os
import re
from pathlib import Path

BOTS_DIR = Path(os.environ.get("CONSOLE_BOTS_DIR", str(Path.home() / "workspace" / "bots")))
_HEAD = re.compile(r"^#\s*([^\s（(]+)")


def load_seat_map(bots_dir=None):
    """{席位名: 档案目录Path}; BOT.md 缺失/无标题头的目录跳过, 不编席位。"""
    root = Path(bots_dir or os.environ.get("CONSOLE_BOTS_DIR", str(BOTS_DIR)))
    out = {}
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        bot_md = d / "BOT.md"
        if not bot_md.is_file():
            continue
        try:
            first = bot_md.read_text(encoding="utf-8", errors="ignore").lstrip().splitlines()[0]
        except (OSError, IndexError):
            continue
        m = _HEAD.match(first)
        if m:
            out.setdefault(m.group(1), d)
    return out


def seat_for_cwd(cwd, seat_map=None):
    """会话 cwd 落在哪个席位档案目录下 (含子目录); 认不出返回 None。"""
    if not cwd:
        return None, None
    try:
        target = Path(cwd).expanduser().resolve()
    except OSError:
        return None, None
    seat_map = seat_map if seat_map is not None else load_seat_map()
    best_seat, best_dir, best_len = None, None, -1
    for seat, d in seat_map.items():
        try:
            rd = d.resolve()
        except OSError:
            continue
        if target == rd or (str(target) + os.sep).startswith(str(rd) + os.sep):
            if len(str(rd)) > best_len:  # 嵌套目录取最深归属
                best_seat, best_dir, best_len = seat, d, len(str(rd))
    return best_seat, best_dir


def switch_hint(botquota, seat):
    """从 bot-quota-live.json 给该席位的换通道结论; 数据缺失/stale 如实说明。
    只引用不重判 (与 collector 对 bot-quota 的口径一致)。"""
    if not isinstance(botquota, dict):
        return {"text": "席位额度数据不可用，需人工核实备用通道", "to": None}
    if botquota.get("stale"):
        return {"text": "额度数据陈旧未核实，先刷新再定换道（不拿陈旧数据出结论）", "to": None}
    row = next((s for s in botquota.get("seats") or [] if s.get("seat") == seat), None)
    if not row:
        return {"text": "该席位不在 BOT 席位额度表内，换道需人工定夺", "to": None}
    status = row.get("status")
    if status == "auto_replaced":
        return {"text": f"席位已自动换绑到 {row.get('boundProvider')}", "to": row.get("boundProvider")}
    if status in ("low_no_fallback", "provider_missing", "read_failed", "pending_registration"):
        return {"text": f"席位状态 {status}，无已核实备用通道，需用户定夺", "to": None}
    if status == "ok":
        return {"text": f"席位绑定 {row.get('boundProvider')} 本轮仍核实有额度；"
                        "会话却报额度耗尽，属额度读不到≠没额度的分歧，人工复核该通道", "to": None}
    return {"text": f"席位状态 {status}，换道结论见 bot-quota-live.json", "to": None}


if __name__ == "__main__":
    import json
    sm = load_seat_map()
    print(json.dumps({k: str(v) for k, v in sm.items()}, ensure_ascii=False, indent=1))
