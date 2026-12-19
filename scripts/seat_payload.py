#!/usr/bin/env python3
"""seat_payload.py — 常驻指令注入载荷口径的唯一实现（礼部返工 2026-12-19）

刑部审注入程序条件 5：指纹/载荷/占位判定原先在 seat-instruction.py 与
gate-dispatch.py 各一份实现，改一处漏一处即误拦/误放。现抽到本模块，
两程序共用同一份代码，不再有双实现漂移。改口径只改这里，两边自测
同时覆盖。

口径：规范化载荷 = "seat: <slug>" + 三份文件规范化文本（CRLF→LF、
行尾去空白、去首尾空行、末尾恰一个换行；MEMORY 超 200 行截断明标、
占位记忆明标行在载荷内）+「必须调用技能（程序注入）」段，按固定分隔
拼接，sha256(UTF-8)。指纹计算先做稳定投影（指南落地6解耦）：BOT 段
「状态/共享明标/额度与重置」易变额度行整行占位、「持续来源/绑定通道」
行剥日期/额度/换绑括注，载荷正文不变；通道名/职责/指令/记忆/技能
仍全入指纹，额度刷新不再使上岗审失效，旧指纹不双认须复审换发。
注入日期与来源路径在载荷外，不进指纹；但来源与
日期由闸门另行绑核（见 expected_source 与 gate-dispatch.py 检查 9），
不是装饰字段。

技能段（吏部返工 2026-12-19，刑部审继续开发条件 4）：已审必须调用
技能表 SEAT_SKILLS 唯一实现在本模块，seat-instruction 程序注入、
gate-dispatch 指纹复算、seat_bindings 技能闸共用同一份，不靠派活方
在任务书正文手写（手写漏写即不加载，已实证为断点）。有技能席位段内
逐项写「必须调用：~/workspace/custom-skills/<相对路径>」；无已审技能
席位明标候选未上岗。技能段进指纹：删段/改路径即指纹失效，旧注入
（无技能段）复算对不上判过期，须重跑 seat-instruction.py。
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

# 已审必须调用技能表：slug -> 相对 ~/workspace/custom-skills 的路径。
# 只登记已过刑部审者（工部三项、兵部调研；2026-12-19 下一批四项技能
# 经刑部审准落席：中书规划/尚书调度/太子沟通/礼部落文；同日补位批
# 三项技能经刑部审准落席：吏部评测/门下双轴/户部账本，落席≠上岗，
# 上岗须落席后重测+上岗审；同日补位续批 xingbu-audit 经门下审准落席
# （刑部自产不自审，上岗审亦归门下）；同日续批3 muse 两项自研技能
# 经刑部审续批2裁定自研口径准落 muse 席，十四席技能全落席（落席≠
# 上岗，muse 待真测/试用/上岗审）。新增技能落席须先过刑部审（刑部本席技能过门下审）
# 再改本表，改表即改全部相关席位注入指纹（旧注入判过期）。
SEAT_SKILLS = {
    "muse": ["muse-team-command/SKILL.md",
             "muse-verification/SKILL.md"],
    "zhongshu-1": ["zhongshu-planning/SKILL.md"],
    "zhongshu-2": ["zhongshu-planning/SKILL.md"],
    "shangshu": ["shangshu-dispatch/SKILL.md"],
    "taizi": ["taizi-communication/SKILL.md"],
    "libu-li2": ["libu-li2-writing/SKILL.md"],
    "libu-li": ["libu-li-skill-eval/SKILL.md"],
    "menxia": ["menxia-review/SKILL.md"],
    "hubu": ["hubu-ledger/SKILL.md"],
    "xingbu": ["xingbu-audit/SKILL.md"],
    "bingbu-1": ["bingbu-research/SKILL.md"],
    "bingbu-2": ["bingbu-research/SKILL.md"],
    "gongbu-1": ["gongbu-build-deploy/SKILL.md",
                 "gongbu-real-device/SKILL.md",
                 "gongbu-interface-visual/SKILL.md"],
    "gongbu-2": ["gongbu-build-deploy/SKILL.md",
                 "gongbu-real-device/SKILL.md",
                 "gongbu-interface-visual/SKILL.md"],
}
SKILLS_HOME = "~/workspace/custom-skills"


def skill_segment(slug):
    """载荷末段：已审必须调用技能路径逐项明示，或无技能明标候选。"""
    rels = SEAT_SKILLS.get(slug) or []
    if not rels:
        return ("--- 必须调用技能（程序注入）---\n"
                "本席无已审必须调用技能：候选未上岗，"
                "不得冒充专家已上岗。\n")
    lines = ["--- 必须调用技能（程序注入）---",
             "本席已审必须调用技能（执行本席任务前必须调用下列技能，"
             "漏调用即未按常驻指令执行）："]
    lines += [f"- 必须调用：{SKILLS_HOME}/{rel}" for rel in rels]
    return "\n".join(lines) + "\n"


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
               f"--- MEMORY.md ---\n{normalize(mem_text)}"
               f"{skill_segment(slug)}")
    return payload, mem_state, trunc


# 指纹解耦（指南落地6，2026-12-19）：BOT.md 易变额度文本不进指纹。
# 夜刷新改「状态/共享明标/额度与重置」行（额度数字、重置时间、共享池
# 名单）曾使十三席上岗审指纹全失效（指南落地5根因）。解耦口径：
# 载荷正文不变（注入仍带全文），只在指纹计算时对 BOT 段做稳定投影——
# 易变三行整行占位（行在不在仍进指纹，删行即变）、「持续来源/绑定
# 通道」行剥含日期/额度/换绑/刷新/重置的括注（通道名本身仍逐字入）。
# 职责/身份/备用/核查/标题、INSTRUCTION、MEMORY、技能段全入指纹：
# 通道偷换（持续来源改名）、职责偷改、指令技能变了旧审照样失效。
# 同 provider 内换账号/换池不入指纹（BOT 本无账号标识），靠真测闸
# provider 绑定与额度管线兜底，明标残余。旧指纹不双认：解耦前登记
# 的 instructionFingerprint 须按新口径复审换发，不无条件放行旧审。
VOLATILE_BOT_LABELS = ("状态", "共享明标", "额度与重置")
CHANNEL_BOT_LABELS = ("持续来源", "绑定通道")
_VOLATILE_PAREN_RE = re.compile(
    r"[（(][^（）()\n]*(?:\d{4}-\d{2}-\d{2}|额度|换绑|刷新|重置|周剩|5h)"
    r"[^（）()\n]*[）)]")


def _stable_bot_section(bot_text):
    out = []
    for ln in bot_text.split("\n"):
        m = re.match(r"^(\s*-\s*)([^：:\s]+)\s*[：:]", ln)
        label = m.group(2) if m else None
        if label in VOLATILE_BOT_LABELS:
            out.append(f"- {label}：<易变额度文本不入指纹>")
        elif label in CHANNEL_BOT_LABELS:
            out.append(_VOLATILE_PAREN_RE.sub("", ln).rstrip())
        else:
            out.append(ln)
    return "\n".join(out)


def stable_payload(payload):
    """指纹用稳定投影：只改 BOT 段易变行，其余逐字。无 BOT 段原样。

    段标记伪造 fail-closed（刑部审指南落地6条件1）：三段标记任一
    出现次数不为 1（源文件正文伪造段标记藏实质内容）即不投影、
    全文入指纹，改一字指纹必变，不让隐藏面扩进 INSTRUCTION/MEMORY。
    """
    for marker in ("--- INSTRUCTION.md ---", "--- BOT.md ---",
                   "--- MEMORY.md ---"):
        if payload.count(marker) != 1:
            return payload
    head = "--- BOT.md ---\n"
    tail = "\n--- MEMORY.md ---"
    i = payload.find(head)
    if i < 0:
        return payload
    j = payload.find(tail, i + len(head))
    if j < 0:
        return payload
    bot = payload[i + len(head):j + 1]  # 含段末换行，与 normalize 口径一致
    return payload[:i + len(head)] + _stable_bot_section(bot) + payload[j + 1:]


def fingerprint(payload):
    return hashlib.sha256(stable_payload(payload).encode("utf-8")).hexdigest()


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
