#!/usr/bin/env python3
"""seat_payload.py — 常驻指令注入载荷口径的唯一实现（礼部返工 2026-12-19）

刑部审注入程序条件 5：指纹/载荷/占位判定原先在 seat-instruction.py 与
gate-dispatch.py 各一份实现，改一处漏一处即误拦/误放。现抽到本模块，
两程序共用同一份代码，不再有双实现漂移。改口径只改这里，两边自测
同时覆盖。

口径：规范化载荷 = "seat: <slug>" + 三份文件规范化文本（CRLF→LF、
行尾去空白、去首尾空行、末尾恰一个换行；MEMORY 超 200 行截断明标、
占位记忆明标行在载荷内）按固定分隔拼接，sha256(UTF-8)。注入日期与
来源路径在载荷外，不进指纹；但来源与日期由闸门另行绑核（见
expected_source 与 gate-dispatch.py 检查 9），不是装饰字段。
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SECTION_TITLE = "常驻指令注入（程序生成，勿手改）"
FIXED_SECTIONS = ["身份与职责", "不负责（边界）", "专业口径与查证标尺",
                  "红线", "输出与回执格式", "记忆与回填", "上岗状态"]
MEMORY_MAX_LINES = 200
SEAT_FILES = ("INSTRUCTION.md", "BOT.md", "MEMORY.md")
PLACEHOLDER_LINE_RE = re.compile(
    r"随任务积累|只记本席专业事实|占位|待回填|未回填|TODO|TBD|<[^<>\n]*>", re.I)
DATE_FULL_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def today_local():
    """组织所在时区（Asia/Shanghai）的今天。

    宿主 VM 时区可能是 UTC，与用户日期差一天；注入日期/额度核对日
    以用户时区为准，否则凌晨注入会被误判「未来日期」。zoneinfo
    不可用时退回固定 UTC+8（中国无夏令时，等价）。
    """
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Shanghai")).date()
    except Exception:
        return datetime.now(timezone(timedelta(hours=8))).date()


def parse_date_strict(s):
    """严格 YYYY-MM-DD 且为真实日期 → date；格式坏/日期不存在 → None。"""
    if not s or not DATE_FULL_RE.fullmatch(s):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def normalize(text):
    """规范化：CRLF/CR→LF、每行去行尾空白、去首尾空行、末尾恰一个换行。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


def memory_is_placeholder(text):
    """除标题/空行/占位套话外无实质行 → 占位未回填。"""
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if PLACEHOLDER_LINE_RE.search(s):
            continue
        return False
    return True


def build_payload(slug, instruction, bot, memory):
    """返回 (规范化载荷, 记忆状态, 截断说明)。注入与闸门复算共用。"""
    mem_lines = memory.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    # 原行数：去掉末尾因结尾换行产生的空尾巴后计数
    while mem_lines and not mem_lines[-1].strip():
        mem_lines.pop()
    orig = len(mem_lines)
    trunc = ""
    if orig > MEMORY_MAX_LINES:
        mem_text = "\n".join(mem_lines[:MEMORY_MAX_LINES])
        trunc = (f"MEMORY.md 原 {orig} 行，超过上限 {MEMORY_MAX_LINES} 行，"
                 f"只注入前 {MEMORY_MAX_LINES} 行，其余未注入（截断明标）")
        mem_text += f"\n\n[截断明标] {trunc}。"
    else:
        mem_text = memory
    placeholder = memory_is_placeholder(memory)
    mem_state = "未回填（占位）" if placeholder else "已回填"
    if placeholder:
        mem_text = normalize(mem_text) + \
            "[记忆状态明标] 本席专业记忆未回填（占位），不得当作已有专业积累。\n"
    payload = (f"seat: {slug}\n"
               f"--- INSTRUCTION.md ---\n{normalize(instruction)}"
               f"--- BOT.md ---\n{normalize(bot)}"
               f"--- MEMORY.md ---\n{normalize(mem_text)}")
    return payload, mem_state, trunc


def fingerprint(payload):
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def instruction_problems(slug, text, where="INSTRUCTION.md"):
    """固定节齐全且每节有实质内容；返回问题列表。"""
    heads = [(m.start(), m.end(), m.group(1).strip())
             for m in re.finditer(r"^##\s+(.+?)\s*$", text, re.M)]
    bodies = {}
    for i, (start, end, title) in enumerate(heads):
        nxt = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        bodies[title] = text[end:nxt]
    problems = []
    for want in FIXED_SECTIONS:
        body = next((b for t, b in bodies.items() if t.startswith(want)), None)
        if body is None:
            problems.append(f"席位 {slug} {where} 缺固定节「## {want}」")
            continue
        # 实质行：去掉占位套话后仍剩足够文字（正文里提到「占位」一词不算占位）
        real = [ln for ln in body.splitlines()
                if len(PLACEHOLDER_LINE_RE.sub("", ln.strip())) >= 8]
        if not real:
            problems.append(f"席位 {slug} {where} 节「## {want}」只有占位/空内容")
    return problems


def expected_source(seats_dir, slug):
    """注入块「来源」字段的唯一合法值：<seats-dir名>/<slug>/三文件三段。

    注入程序生成与闸门核验共用本函数，两边格式永远一致；闸门精确
    等值比较，evil/<slug>/INSTRUCTION.md、缺段、多段一律拦。
    seats-dir 名取目录 basename（本机 ~/workspace/bots 与仓库 bots/
    同名 bots，任务书可跨两处过闸；指纹仍绑文件内容本身）。
    """
    base = Path(seats_dir).name or "bots"
    return "; ".join(f"{base}/{slug}/{n}" for n in SEAT_FILES)
