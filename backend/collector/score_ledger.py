#!/usr/bin/env python3
"""score_ledger.py — 回执落盘自动记分 → backend/data/score-ledger.json（工部 2026-12-18）

闭环（AGENTS.md「把活必须分出去、干了自动记分做进程序」）：
  执行者把回执落盘到 $CONSOLE_DATA_DIR/receipts/（默认 backend/data/receipts，
  环境变量 CONSOLE_DATA_DIR 覆写）→ 本程序解析回执自动记分 → 原子写
  backend/data/score-ledger.json → backend/orca/refresh.py 每轮刷新、
  backend/hud/publish_web.py 发布同源 → 控制台奖惩榜（api.getAwards）直读。
  gate-dispatch.py 拦截派活违规时也会落 gate_violation 回执，同一条线扣分。

记分规则（固定口径，写进账本供 UI 显示，程序化不靠人盯）：
  完成·证据齐全·审查通过            +5
  完成·证据齐全·审查有条件通过        +4
  完成·证据落盘·审查结论未落盘        +3（只记交付分，未经真审查不加审查分）
  完成·证据未落盘/文件不存在          +1 并标 evidence_unverified（无落盘不算实锤）
  部分完成                          +1
  失败（如实报）                     0（记录不罚，瞒报才是问题）
  封驳返工（result=rejected）        -2
  派活闸门违规（kind=gate_violation）  -2（记在统筹名下）
  巡检超时（kind=patrol_timeout）     -1

回执格式（schema console-receipt/v1）——JSON：
  {"schema":"console-receipt/v1","kind":"receipt","task_id":"T1","seat":"工部",
   "route":"路1","level":"L1","result":"done","review":"pass",
   "evidence":["out/路1.md"],"at":"2026-12-18T10:00:00+08:00","notes":"…"}
  也支持 Markdown 回执：`---` frontmatter 内写 task_id/seat/result/review/
  evidence(逗号分隔)/at，正文自由。gate_violation 由 gate-dispatch.py 自动生成。

幂等：一份回执文件当前只计一条分——entry id 取 源路径+内容 sha256，文件改了
就替换旧条目，重跑不重复入账；删除的回执保留历史条目（账本为凭）。

用法：
  python3 backend/collector/score_ledger.py            # 扫一轮并写账本
  python3 backend/collector/score_ledger.py --dry-run  # 只打印不落盘
  python3 backend/collector/score_ledger.py --selftest # 沙箱自测
退出码：0 正常 / 1 有解析失败或写盘失败。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ledger_unify import default_task_ledger_path, load_tasks, reconcile  # noqa: E402

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
RECEIPTS = DATA / "receipts"
OUT = DATA / "score-ledger.json"

SCHEMA = "console-score-ledger/v1"
RECEIPT_SCHEMA = "console-receipt/v1"
RESULTS = ("done", "partial", "failed", "rejected")
REVIEWS = ("pass", "conditional", "rejected", "")
RULES = [
    {"event": "receipt:done:pass", "points": 5, "basis": "完成·证据齐全·审查通过"},
    {"event": "receipt:done:conditional", "points": 4, "basis": "完成·证据齐全·审查有条件通过"},
    {"event": "receipt:done:noreview", "points": 3, "basis": "完成·证据齐全·未经审查（只记交付分）"},
    {"event": "receipt:done:noevidence", "points": 1, "basis": "完成但证据不全"},
    {"event": "receipt:partial", "points": 1, "basis": "部分完成"},
    {"event": "receipt:failed", "points": 0, "basis": "失败如实报：记录不罚"},
    {"event": "receipt:rejected", "points": -2, "basis": "门下封驳返工"},
    {"event": "gate_violation", "points": -2, "basis": "派活闸门拦截：任务书违规退回"},
    {"event": "patrol_timeout", "points": -1, "basis": "尚书巡检：超时无进展"},
]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm_result(v):
    v = str(v or "").strip().lower()
    alias = {"完成": "done", "done": "done", "部分完成": "partial", "partial": "partial",
             "失败": "failed", "failed": "failed", "封驳": "rejected", "返工": "rejected",
             "退回": "rejected", "rejected": "rejected"}
    return alias.get(v, v if v in RESULTS else "")


def _norm_review(v):
    v = str(v or "").strip().lower()
    alias = {"通过": "pass", "pass": "pass", "有条件": "conditional", "有条件通过": "conditional",
             "conditional": "conditional", "封驳": "rejected", "rejected": "rejected",
             "未审": "", "": ""}
    return alias.get(v, v if v in REVIEWS else "")


def parse_md_receipt(text):
    """Markdown 回执：取 --- frontmatter 的键值（seat/task_id/result/review/evidence/at）。"""
    m = re.match(r"^---\n([\s\S]*?)\n---", text)
    body = m.group(1) if m else text
    fields = {}
    for line in body.splitlines():
        km = re.match(r"^\s*(?:[-*]\s*)?([A-Za-z_\u4e00-\u9fff]+)\s*[:：]\s*(.+?)\s*$", line)
        if km and km.group(1) not in fields:
            fields[km.group(1)] = km.group(2)
    ev = re.split(r"[,，、;；\s]+", fields.get("evidence", fields.get("证据", "")))
    return {
        "schema": RECEIPT_SCHEMA, "kind": fields.get("kind", "receipt"),
        "task_id": fields.get("task_id", fields.get("任务", "")),
        "seat": fields.get("seat", fields.get("席位", "")), "who": fields.get("who", ""),
        "level": fields.get("level", ""), "route": fields.get("route", ""),
        "result": _norm_result(fields.get("result", fields.get("结果", ""))),
        "review": _norm_review(fields.get("review", fields.get("审查", ""))),
        "evidence": [e for e in ev if e], "at": fields.get("at", ""),
        "notes": fields.get("notes", ""),
    }


def load_receipt(p: Path):
    """返回 (receipt dict | None, 错误说明)。"""
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return None, f"读不到：{e}"
    if p.suffix.lower() == ".json":
        try:
            d = json.loads(raw)
        except ValueError as e:
            return None, f"JSON 解析失败：{e}"
        if not isinstance(d, dict) or d.get("schema") != RECEIPT_SCHEMA:
            return None, f"schema 不是 {RECEIPT_SCHEMA}，跳过"
        d.setdefault("kind", "receipt")
        d["result"] = _norm_result(d.get("result"))
        d["review"] = _norm_review(d.get("review"))
        ev = d.get("evidence") or []
        d["evidence"] = [str(x) for x in ev] if isinstance(ev, list) else [str(ev)]
        return d, ""
    if p.suffix.lower() == ".md":
        r = parse_md_receipt(raw)
        if not r["seat"]:
            return None, "markdown 回执缺 seat/席位，跳过"
        return r, ""
    return None, f"不支持的后缀 {p.suffix}，跳过"


def evidence_ok(evidence, root: Path):
    """证据路径在 root 下真实存在才算落盘（AGENTS.md 现实状态高于叙述）。"""
    if not evidence:
        return False, []
    checked = []
    for e in evidence:
        pe = Path(e).expanduser()
        if not pe.is_absolute():
            pe = root / pe
        checked.append({"path": e, "exists": pe.is_file()})
    return any(c["exists"] for c in checked), checked


# 隐形字符集（邮箱意见P3/P4）：全部 Cf/Cc/Cn 类 + Unicode 默认可忽略
# （Default_Ignorable）中非 Cf 的 Mn/Lo 区段 + 盲文空白/对象占位。
# 只用于判分/判空的归一化副本，原文不改：emoji ZWJ 组合、VS16
# 呈现、组合音标（U+0301 等真 Mn）不删，正常中文/英文/emoji
# 文本判空与计分不受影响。score_ledger._norm 与 dispatch 判空同口径。
_INVISIBLE_RANGES = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5),
                     (0x180B, 0x180D), (0x180F, 0x180F), (0x2065, 0x2065),
                     (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F),
                     (0xFFA0, 0xFFA0), (0xFFFC, 0xFFFC), (0xFFF0, 0xFFF8),
                     (0xE0000, 0xE0000), (0xE0002, 0xE001F),
                     (0xE0080, 0xE00FF), (0xE0100, 0xE01EF),
                     (0xE01F0, 0xE0FFF))


def _is_invisible(c):
    import unicodedata
    # Cn=未分配码位（P4）：无字形可显，夹枚举词/充空输出同隐形；
    # Co 私用区有实际用途不删。Cn 随 Python Unicode 版本变化，
    # 新分配字符在旧版 Python 下可能被判 Cn（只动副本，见上）。
    if unicodedata.category(c) in ("Cf", "Cc", "Cn"):
        return True
    o = ord(c)
    return any(lo <= o <= hi for lo, hi in _INVISIBLE_RANGES)


def _strip_invisible(s):
    return "".join(c for c in s if not _is_invisible(c))

# 预映射 (邮箱意见P15, P14 刑部残余1 改法②): ẚ/ŀ/Ŀ 经 NFKC
# 展开为 aʾ/l·/L·, 入 _CONFUSABLES 无效 (norm 先展开, 表项
# 永不见原字), 故判分/判空副本在 NFKC 前预映射 ẚ->a ŀ->l
# Ŀ->l; 展开尾符 ʾ/· 的拼写形 (aʾ/Aʾ/l·) 由 score norm 删
# 尾符收口 (dispatch 无枚举判定, 判空副本保留 ʾ/· 可见不
# 误判空)。只动副本, 原文不改; paral·lel 等真词删 · 后整
# 串仍不命中枚举不误伤。score/dispatch 本段逐字一致。
# P20: ŉ (U+0149) 经 NFKC 展开 ʼn 两字, 同理入
# _CONFUSABLES 为死条, 故预映射 ŉ->n 双端同步; 拼写形
# ʼn 预映射单走漏关 (改前亲测占 gate n 位 +5), 由 score
# norm 删展开符 ʼ (U+02BC) 收口 (同 P15 删 ʾ/· 先例,
# kʼicheʼ 等真词删 ʼ 后整串不命中枚举不误伤); 删 ʼ 单走
# 则 dispatch 判空副本 ŉ 未折 n 双端口径不一致, 故双走。
# P25 返工 (刑部封驳): 大写希腊字形≠小写读法者, score
# norm lower/NFKC 丢形 (Σ尖E->σo、Ξ三横E->ξ无读法、
# Δ三角A->δ无读法、Ω/Ώ马蹄O->ω/ώw、ΜM->μu、ΝN->νv、
# Η/ΉH->η/ήn、Υ/Ύ/Ϋ/ϒϓϔY->υ/ύ/ϋu、ϹC经NFKC->Σ
# ->σo), 只入 _CONFUSABLES 表项永不见原字 (同 ẚ/ŀ
# 先例), 故 lower/NFKC 前预映射双端同步: 映射到同
# 读法希腊大写 (ΣΞ->Ε ΩΏ->Ο Μ->Ϻ Ν->Π
# ΥΎΫϒϓϔ->Ψ Ϲ->Ϛ), 不映射 ASCII——ASCII 锚点
# 会触发 exact>=1 启发式误拦真词 (ΛΟΓΟΣ Σ->E
# 亲测误拦, 改 Ε 后 +5); Δ->A 例外: a 位仅
# gate/patrol 14 字枚举 (probe/true/yes 无 a)
# 不造短枚举锚点, patrol 占位串 μ=u 形近不全
# 靠 exact 锚点启发式关锁; Η/Ή 无希腊 h 字且
# 枚举无 h 位, 映射 H 不造锚点误拦。改前亲测
# ργοβΣ/ργΩβε/Υέφ/Ϋέφ 等 exact0 全希腊串
# +5 放行。ΓΛΠΦΨΘϴ 大写读法与小写一致
# (lower 真覆盖) 不预映射, 只入表锁 direct fold。
# 真希腊大写词 ΑΘΗΝΑ/ΕΛΛΑΔΑ 预映射后整串不命中
# 枚举不误伤。只动副本, 原文不改。
_PRE_NFKC = str.maketrans({"\u1e9a": "a", "\u0140": "l", "\u013f": "l",
                           "\u0149": "n", "\u03a3": "\u0395",
                           "\u039e": "\u0395", "\u0394": "A",
                           "\u03a9": "\u039f", "\u038f": "\u039f",
                           "\u039c": "\u03fa", "\u039d": "\u03a0",
                           "\u0397": "H", "\u0389": "H",
                           "\u03a5": "\u03a8", "\u038e": "\u03a8",
                           "\u03ab": "\u03a8", "\u03d2": "\u03a8",
                           "\u03d3": "\u03a8", "\u03d4": "\u03a8",
                           "\u03f9": "\u03da"})


def _pre_nfkc(s):
    return s.translate(_PRE_NFKC)

# 同形字折叠（邮箱意见P5）：西里尔/希腊等常见同形字冒充拉丁字母
# （如西里尔 е 冒充 e，亲测 probе 曾绕探针排除得 +5）。只折叠
# 判分/判空副本、整词精确匹配后才生效，原文不改；只用于探针
# 排除与罚分（gate_violation/patrol_timeout）判定，正向计分
# 字段 result/review 不折叠——同形字写 done/pass 本就失败关闭，
# 折叠反而会给分。中文/英文/café(é)/emoji 不在表内，不误伤；
# 表外同形字 P6 扩表+通用近似守卫（score_ledger）收口，
# 带音标拉丁字母（probé/próbe）P7 起判分副本折叠收口（见
# _fold_diacritics），café 等不命中枚举词不误伤。
_CONFUSABLES = str.maketrans({
    # 西里尔小写：а е о р с у х і ј ѕ һ т к м н в
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0442": "t",
    "\u043a": "k", "\u043c": "m", "\u043d": "h", "\u0432": "b",
    # 西里尔大写：А В Е К М Н О Р С Т Х І Ј Ѕ Һ
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0408": "J", "\u0405": "S", "\u04ba": "H",
    # 希腊小写：α ε ι κ ν ο ρ τ υ χ η μ γ ω
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03b7": "n", "\u03bc": "u",
    "\u03b3": "r", "\u03c9": "w",
    # 希腊大写：Α Β Ε Ζ Η Ι Κ Μ Ν Ο Ρ Τ Υ Χ
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0396": "Z",
    "\u0397": "H", "\u0399": "I", "\u039a": "K", "\u039c": "M",
    "\u039d": "N", "\u039f": "O", "\u03a1": "P", "\u03a4": "T",
    "\u03a5": "Y", "\u03a7": "X",
    # 拉丁形近：ɑ ℓ ı ſ ɡ ʋ
    "\u0251": "a", "\u2113": "l", "\u0131": "i", "\u017f": "s",
    "\u0261": "g", "\u028b": "v",
    # 表外扩充（邮箱意见P6）：亚美尼亚 օնսհ + 小体大写/修饰字母
    # ᴘʀᴏʙᴇᴛʏɢᴀᴠɪʟɴᴍᴋᴄꜱʜᵉᵖʳᵒᵇᵗʸᵃᵛⁱˡⁿᵐᵏᶜˢʰᵍ（NFKC 不折 ᴘ 等）
    "\u0585": "o", "\u0578": "n", "\u057d": "u", "\u0570": "h",
    "\u1d18": "p", "\u0280": "r", "\u1d0f": "o", "\u0299": "b",
    "\u1d07": "e", "\u1d1b": "t", "\u028f": "y", "\u0262": "g",
    "\u1d00": "a", "\u1d20": "v", "\u026a": "i", "\u029f": "l",
    "\u0274": "n", "\u1d0d": "m", "\u1d0b": "k", "\u1d04": "c",
    "\ua731": "s", "\u029c": "h", "\u1d49": "e", "\u1d56": "p",
    "\u02b3": "r", "\u1d52": "o", "\u1d47": "b", "\u1d57": "t",
    "\u02b8": "y", "\u1d43": "a", "\u1d65": "v", "\u2071": "i",
    "\u02e1": "l", "\u207f": "n", "\u1d50": "m", "\u1d4f": "k",
    "\u1d9c": "c", "\u02e2": "s", "\u02b0": "h", "\u1d4d": "g",
    # 表外扩充（邮箱意见P8）：逐位字形形近集扩充（只认字形不认读音，
    # пробе/нет/բարև 等真词折叠后不命中枚举不误伤）——西里尔
    # гьӏ、希腊 βσπ、亚美尼亚 փբերբաով、科普特 ⲣⲅⲟⲃⲉⲁⲛⲙⲧⲩⲓ、
    # 格鲁吉亚 პრობეანმუივ、切罗基 ꮲꮢꮻꮟꭼ/ᏢᏒᏫᏏᎬ、卢恩 ᚱᛒᛏᛁ。
    # score_ledger/dispatch 两表同口径逐字一致（P8 施工核）。
    "\u0433": "r", "\u044c": "b", "\u042c": "B", "\u04cf": "l",
    "\u03b2": "b", "\u03c3": "o", "\u03c0": "n",
    "\u0583": "p", "\u0562": "b", "\u0565": "e", "\u0580": "r",
    "\u0561": "a", "\u0578": "n", "\u057e": "v",
    "\u2ca3": "p", "\u2c85": "r", "\u2c9f": "o", "\u2c83": "b",
    "\u2c89": "e", "\u2c81": "a", "\u2c9b": "n", "\u2c99": "m",
    "\u2ca7": "t", "\u2ca9": "u", "\u2c93": "i",
    "\u10de": "p", "\u10e0": "r", "\u10dd": "o", "\u10d1": "b",
    "\u10d4": "e", "\u10d0": "a", "\u10dc": "n", "\u10db": "m",
    "\u10e3": "u", "\u10d8": "i", "\u10d5": "v",
    "\uabb2": "p", "\uaba2": "r", "\uabbb": "o", "\uab9f": "b",
    "\uab7c": "e", "\u13e2": "P", "\u13d2": "R", "\u13eb": "O",
    "\u13cf": "B", "\u13ac": "E",
    "\u16b1": "r", "\u16d2": "b", "\u16cf": "t", "\u16c1": "i",
    # P8 刑部审返工：补小体大写缺位 ᴜᴅꜰᴊꞯᴡᴢ（Unicode 名均为
    # LATIN LETTER SMALL CAPITAL U/D/F/J/Q/W/Z，NFKC 不折）——
    # 缺 ᴜ 曾致 ᴛʀᴜᴇ/ᴘᴀᴛʀᴏʟꜱᴛɪᴍᴇᴏᴜᴛ 全位形近一位不在表整串放行。
    "\u1d1c": "u", "\u1d05": "d", "\ua730": "f", "\u1d0a": "j",
    "\ua7af": "q", "\u1d21": "w", "\u1d22": "z",
    # P9 扩充: 拉丁扩展/IPA 划线·钩·转位变体 (ƥɼɵƀɇ 逐位形近
    # probe、ƭɼʉɛ 形近 true, 改前亲测单脚本 latinlike exact0
    # 非全位在表整串 +5 绕过)。只认字形基字母; ø/ħ/ŋ 等真
    # 正字法字母仅在整串折叠命中枚举或 exact0 全位形近时拦,
    # café/真词不命中不误伤。score/dispatch 两表逐字一致。
    "\u01a5": "p", "\u027c": "r", "\u027e": "r", "\u0281": "r",
    "\u1d72": "r", "\u0275": "o", "\u00f8": "o", "\u0180": "b",
    "\u0247": "e", "\u0259": "e", "\u025b": "e", "\u01ad": "t",
    "\u0288": "t", "\u0289": "u", "\u028a": "u", "\u0250": "a",
    "\u0257": "d", "\u0192": "f", "\u0127": "h", "\u0266": "h",
    "\u0268": "i", "\u029d": "j", "\u0199": "k", "\u026b": "l",
    "\u0271": "m", "\u014b": "n", "\u0272": "n", "\u0273": "n",
    "\u02a0": "q", "\u0282": "s", "\u028c": "v", "\u028d": "w",
    "\u028e": "y", "\u0290": "z", "\u0255": "c",
    # P10 扩充: IPA 转位/钩集成组+þð+拉丁扩展B 转位/钩/顶杠/
    # 划线缺位 (þɹɔɓɘ 逐位形近 probe、ʇɹʉɛ 形近 true, 改前
    # 亲测单脚本 latinlike exact0 非全位在表整串 +5 绕过)。
    # 只认基字母字形, norm 先 lower 故只收小写形; 真正字法
    # 字母 (þ/ð 冰岛语等) 仅整串折叠命中枚举或 exact0 全位
    # 形近时拦, 真词不命中不误伤。score/dispatch 两表逐字一致。
    # 不收: 喉塞/咂嘴/打击音 (无基字母字形)、连字双字母、
    # æß (非转位钩组), 残余明标。
    "\u00fe": "p", "\u00f0": "d", "\u0252": "a", "\u0253": "b",
    "\u0254": "o", "\u0256": "d", "\u0258": "e", "\u025a": "e",
    "\u025c": "e", "\u025d": "e", "\u025e": "e", "\u025f": "j",
    "\u0260": "g", "\u0263": "r", "\u0264": "r", "\u0265": "h",
    "\u0267": "h", "\u0269": "i", "\u026c": "l", "\u026d": "l",
    "\u026e": "l", "\u026f": "m", "\u0270": "m", "\u0276": "o",
    "\u0277": "w", "\u0278": "o", "\u0279": "r", "\u027a": "r",
    "\u027b": "r", "\u027d": "r", "\u027f": "r", "\u0283": "s",
    "\u0284": "j", "\u0285": "s", "\u0286": "s", "\u0287": "t",
    "\u0291": "z", "\u0292": "z", "\u0293": "z", "\u0297": "c",
    "\u029a": "e", "\u029b": "g", "\u029e": "k", "\u02ae": "h",
    "\u02af": "h", "\u0183": "b", "\u0185": "b", "\u0188": "c",
    "\u018c": "d", "\u0195": "h", "\u019a": "l", "\u019e": "n",
    "\u01a3": "o", "\u01a6": "r", "\u01a8": "s", "\u01aa": "s",
    "\u01ab": "t", "\u01b4": "y", "\u01b6": "z", "\u01b9": "z",
    "\u01ba": "z", "\u01bf": "p", "\u01dd": "e", "\u021d": "z",
    "\u0221": "d", "\u0223": "o", "\u0225": "z", "\u0234": "l",
    "\u0235": "n", "\u0236": "t", "\u0237": "j", "\u0238": "d",
    "\u0239": "q", "\u023c": "c", "\u023f": "s", "\u0240": "z",
    "\u0249": "j", "\u024b": "q", "\u024d": "r", "\u024f": "y",
    # P11 扩充: æ/ß 主读法 (æ->e/ß->b, 另一读法 a/s 见下方
    # _CONFUSABLE_MULTI 多读法折叠, 单映射关不全双义) + 字形
    # 明确的咂嘴/喉塞集 ʘ->o (圆圈点) ǀ->l (竖杠) ǃ->i
    # (竖杠加点)。真词 (straße/ǃKung/ǀXam) 整串折叠不命中
    # 枚举不误伤。score/dispatch 两表逐字一致。
    "\u00e6": "e", "\u00c6": "E", "\u00df": "b", "\u1e9e": "B",
    "\u0298": "o", "\u01c0": "l", "\u01c3": "i",
    # P12 扩充 (P11 刑部残余1 下批改法): 常用划线集
    # ł->l ŧ->t ǥ->g ⱥ->a ⱦ->t đ->d ĸ->k (改前亲测占
    # gate/patrol 形近位整串 +5 放行; đ/ĸ 枚举无 d/k 位,
    # 以 fold 证) + 小体大写/转位/划线形近集 (ᴉ=i ᵽ=p
    # ꝑ=p 等, 基字母字形明确者: ᴃᴈⱻ=e/b、ᴌꞁ=l、ᴎ=n、
    # ᴐᴓǿ=o、ᴙᴚⱹ=r、ᵷ=g、ᵻᵼ=i、ᵾᵿꞹ=u、ꝥꝧ=p 及枚举
    # 无位 ᴆᶑ=d ꝁꝅ=k ꞓ=c ꞙ=f ꝗ=q ⱳ=w ᴣ=z ⱨ=h)。
    # norm 先 lower, 大写形 (ŁŦǤĐⱣꝐ 等) 折小写后命中。
    # 真正字法词 (łódź/małpa/đi 等) 整串折叠不命中枚举
    # 不误伤。score/dispatch 两表逐字一致。
    "\u0142": "l", "\u0167": "t", "\u01e5": "g", "\u2c65": "a",
    "\u2c66": "t", "\u0111": "d", "\u0138": "k",
    "\u1d09": "i", "\u1d7d": "p", "\ua751": "p",
    "\u1d03": "b", "\u1d08": "e", "\u2c7b": "e", "\u1d0c": "l",
    "\ua781": "l", "\u1d0e": "n", "\u1d10": "o", "\u1d13": "o",
    "\u01ff": "o", "\u1d19": "r", "\u1d1a": "r", "\u2c79": "r",
    "\u1d77": "g", "\u1d7b": "i", "\u1d7c": "i", "\u1d7e": "u",
    "\u1d7f": "u", "\ua7b9": "u", "\ua765": "p", "\ua767": "p",
    "\u1d06": "d", "\u1d91": "d", "\ua741": "k", "\ua745": "k",
    "\ua793": "c", "\ua799": "f", "\ua757": "q", "\u2c73": "w",
    "\u1d23": "z", "\u2c68": "h",
    # P13 扩充 (P12 刑部残余1 下批改法): 中世纪/岛体/斜划线集
    # ⱱ=v ꞵ=b ꟺ=m ꟼ=p ꟾ=i ꝏꞷ=o ꞃ=r ꞅ=s ꞇ=t ꝇꝉ=l
    # ꝋꝍ=o ꞡ=g ꞥ=n ꞧ=r ꞩ=s ꟁ=o ꟊꟗꟙ=s ꟑ=g 及枚举无位
    # ꝺ=d ꟃ=w ꟈ=d ꟶ=h (fold 证)。改前亲测占枚举位整串
    # +5 放行; 小写形入表, 大写靠 norm lower 命中小写位。
    # 真词整串折叠不命中枚举不误伤。score/dispatch 两表一致。
    "\u2c71": "v", "\ua7b5": "b", "\ua7fa": "m", "\ua7fc": "p",
    "\ua7fe": "i", "\ua74f": "o", "\ua7b7": "o", "\ua783": "r",
    "\ua785": "s", "\ua787": "t", "\ua747": "l", "\ua749": "l",
    "\ua74b": "o", "\ua74d": "o", "\ua7a1": "g", "\ua7a5": "n",
    "\ua7a7": "r", "\ua7a9": "s", "\ua7c1": "o", "\ua7ca": "s",
    "\ua7d7": "s", "\ua7d9": "s", "\ua7d1": "g",
    "\ua77a": "d", "\ua7c3": "w", "\ua7c8": "d", "\ua7f6": "h",
    # P14 扩充 (P13 刑部残余1 下批改法): 花饰/尾饰/黑体/中
    # 划线/侧位集 ꝓꝕᵱ=p ꝛꭅꭇꭉꭋ=r ꝟꝩⱴ=v ꞗᵬ=b ꞑꬻᵰ=n
    # ꬳꬴⱸ=e ꬺᵯ=m ꬽꬾꬿⱺᴑᴒꭢꭣ=o ꭎꭒ=u ꭚ=y ⱡ=l ᵴꝭ=s
    # ᵵꝫ=t ᵹ=g。改前亲测占枚举位整串 +5 放行; 小写形入
    # 表, 大写 (ꝒꝔꝚꝞꝨꞖꞐⱠꝽꝪꝬ) 靠 norm lower 命中。
    # 真词整串折叠不命中枚举不误伤。score/dispatch 两表一致。
    "\ua753": "p", "\ua755": "p", "\ua75b": "r", "\ua75f": "v",
    "\ua769": "v", "\ua797": "b", "\ua791": "n", "\uab33": "e",
    "\uab34": "e", "\uab3a": "m", "\uab3b": "n", "\uab3d": "o",
    "\uab3e": "o", "\uab3f": "o", "\uab45": "r", "\uab47": "r",
    "\uab49": "r", "\uab4b": "r", "\uab4e": "u", "\uab52": "u",
    "\uab5a": "y", "\u2c61": "l", "\u2c74": "v", "\u2c78": "e",
    "\u2c7a": "o", "\u1d11": "o", "\u1d12": "o", "\u1d6c": "b",
    "\u1d6f": "m", "\u1d70": "n", "\u1d71": "p", "\u1d74": "s",
    "\u1d75": "t", "\u1d79": "g", "\ua76b": "t", "\ua76d": "s",
    "\uab62": "o", "\uab63": "o",
    # P15 扩充 (P14 刑部残余1 下批改法): 黑体/钩尾/侧位/转位
    # 集 ꬲᶒꭡ=e ꬰꬱꭤᶏ=a ꬶᶃ=g ꬷꬸꬹᶅꞎ=l ꬼᶇ=n ꭆꭈꭌᶉꭨ=r
    # ᴖᴗꭀⱷ=o ꭏᶙᴝ=u ᶌỽꝡ=v ᶀ=b ᶈ=p ᶆᴟ=m ᶊẝꭍ=s ỿ=y ᶖꞽ=i
    # (41 字; ᵔ 经 NFKC 折 ᴖ 入 ᴖ 即覆盖不入死条, ẚ/ŀ 走
    # _pre_nfkc 预映射)。改前亲测占枚举位整串 +5 放行; 小写
    # 形入表, 大写 (ỼꝠỾꞼ) 靠 norm lower 命中。双读法字
    # ꭈ/ꝡ/ꭀ/ꭡ 另入 _CONFUSABLE_MULTI (见下)。真词整串折叠
    # 不命中枚举不误伤。score/dispatch 两表逐字一致。
    "\uab32": "e", "\u1d92": "e", "\uab61": "e", "\uab30": "a",
    "\uab31": "a", "\uab64": "a", "\u1d8f": "a", "\uab36": "g",
    "\u1d83": "g", "\uab37": "l", "\uab38": "l", "\uab39": "l",
    "\u1d85": "l", "\ua78e": "l", "\uab3c": "n", "\u1d87": "n",
    "\uab46": "r", "\uab48": "r", "\uab4c": "r", "\u1d89": "r",
    "\uab68": "r", "\u1d16": "o", "\u1d17": "o", "\uab40": "o",
    "\u2c77": "o", "\uab4f": "u", "\u1d99": "u", "\u1d1d": "u",
    "\u1d8c": "v", "\u1efd": "v", "\ua761": "v", "\u1d80": "b",
    "\u1d88": "p", "\u1d86": "m", "\u1d1f": "m", "\u1d8a": "s",
    "\u1e9d": "s", "\uab4d": "s", "\u1eff": "y", "\u1d96": "i",
    "\ua7bd": "i",
    # P16 扩充 (P15 刑部残余1 下批改法): 侧位/修饰大写/钩尾/
    # 岛体/黑体集 ᴞ=u ᴯ=b ᴻ=n ᵎ=i ᵳ=r ᶓᶔ=e ᶗ=o ẜ=s ꝿ=g
    # ꞻ=a ꞿ=u ꟷ=i ꭃꭄ=o ꭊ=r ꟽꟿ=m (18 字)。改前亲测占枚举
    # 位整串 +5 放行; 小写/原形入表, 大写 (ꝾꞺꞾ) 靠 norm
    # lower 命中; ᴯ/ᴻ modifier capital lower 不变形 (亲测),
    # 原形入表。双读法字 ꭊ/ꭃ/ꭄ 另入 _CONFUSABLE_MULTI
    # (见下)。真词整串折叠不命中枚举不误伤。两表逐字一致。
    "\u1d1e": "u", "\u1d2f": "b", "\u1d3b": "n", "\u1d4e": "i",
    "\u1d73": "r", "\u1d93": "e", "\u1d94": "e", "\u1d97": "o",
    "\u1e9c": "s", "\ua77f": "g", "\ua7bb": "a", "\ua7bf": "u",
    "\ua7f7": "i", "\uab43": "o", "\uab44": "o", "\uab4a": "r",
    "\ua7fd": "m", "\ua7ff": "m",
    # P17 扩充 (P16 刑部残余1 下批改法): 合字集 ꭁꭂꞝ=o
    # ꭐꭑᵫꞟ=u ꞛꜳꜵꜷꜹꜽ=a ꝝ=r ꟓꟕᴩ=p ᵺ=t (18 字,
    # 主读法)。改前亲测占枚举位整串 +5 放行; 小写/原形入
    # 表, 大写 (ꞚꞜꞞꝜꜲꜴꜶꜸꜼ) 靠 norm lower 命中
    # (亲测 lower 形), 其余 9 字无大写形/lower 不变形原形
    # 入表。合字 16 字另入 _CONFUSABLE_MULTI 全读法 (见下),
    # ꝝ/ᴩ 单读法。真词整串折叠不命中枚举不误伤。两表一致。
    "\uab41": "o", "\uab42": "o", "\uab50": "u", "\uab51": "u",
    "\u1d6b": "u", "\ua79b": "a", "\ua79d": "o", "\ua79f": "u",
    "\ua75d": "r", "\ua733": "a", "\ua735": "a", "\ua737": "a",
    "\ua739": "a", "\ua73d": "a", "\ua7d3": "p", "\ua7d5": "p",
    "\u1d7a": "t", "\u1d29": "p",
    # P18 扩充 (P17 刑部残余1 纠正后下批改法): 合字/缩写/
    # 小体大写集 ꜻ=a ꞌ=y ᴧ=l ᴨ=n ᴪ=y ᴫ=l ꝰ=u ꝲ=l ꝳ=m
    # ꝴ=n ꝵ=r ꝷ=t ꝸ=u ꝯ=o ꜩ=t ꭠ=e ꭧ=t ꭩ=m (18 字,
    # 主读法)。改前亲测占枚举位整串 +5 放行、18 字均不在
    # 表; 小写/原形入表, 大写 (ꜺꞋꝮꜨ) 靠 norm lower 命中
    # (亲测 lower 形), 其余 14 字无大写形/lower 不变形原形
    # 入表。NFKC 亲测: 16 字不变, ꝰ->ꝯ、ꭩ->ʍ (score
    # norm 先 NFKC, 故 ꝯ 多读法合并 ꝰ 的 u/s/us、ʍ 补
    # (w,m) 承 ꭩ 的 m 读法, 见下; ꝰ/ꭩ 本条在 dispatch
    # 判空/direct fold 路径生效)。合字/缩写 12 字另入
    # _CONFUSABLE_MULTI 全读法, ꞌᴧᴨᴪᴫꭠ 单读法。真词整串
    # 折叠不命中枚举不误伤。score/dispatch 两表逐字一致。
    "\ua73b": "a", "\ua78c": "y", "\u1d27": "l", "\u1d28": "n",
    "\u1d2a": "y", "\u1d2b": "l", "\ua770": "u", "\ua772": "l",
    "\ua773": "m", "\ua774": "n", "\ua775": "r", "\ua777": "t",
    "\ua778": "u", "\ua76f": "o", "\ua729": "t", "\uab60": "e",
    "\uab67": "t", "\uab69": "m",
    # P19 扩充 (P18 残余1 下批改法): 18 字+Ʝ ꜣ=a ᶞ=o
    # ꝼ=s ỻ=l ᶲ=s ᶴ=t ꞏ=o ꝱ=d ꝶ=r ᶚ=s ᴦ=g ꝣ=g
    # ꜫ=e ẟ=o ꭦ=d ᶐ=a ᶕ=e ᶘ=s Ʝ=j (19 条, 主读法;
    # ʝ=j 已在表)。改前亲测占枚举位整串 +5 放行、19 字
    # 均不在表; 小写/原形入表, 大写 (ꜢꝻỺꝢꜪ) 靠 norm
    # lower 命中 (亲测 lower 形), Ʝ lower 为 ʝ 亦入表供
    # dispatch direct fold, 其余 13 字 lower 不变形原形
    # 入表。NFKC 亲测: 仅 ᶞ->ð、ᶲ->ɸ、ᶴ->ʃ (score
    # norm 先 NFKC, 故 ð/ɸ/ʃ 多读法合并 ᶞ/ᶲ/ᶴ 的
    # o/s/t 读法, 见下; ᶞ/ᶲ/ᶴ 本条在 dispatch 判空/
    # direct fold 路径生效, 不得只入死条)。合字/双义
    # ꝱꝶꝣꭦꞲʝ 及 ꝼ/ỻ/ᶞ/ᶲ/ᶴ/ð/ɸ/ʃ 另入
    # _CONFUSABLE_MULTI 全读法, ꜣꞏᶚᴦꜫẟᶐᶕᶘ 单读法。
    # 真词整串折叠不命中枚举不误伤。两表逐字一致。
    "\ua723": "a", "\u1d9e": "o", "\ua77c": "s", "\u1efb": "l",
    "\u1db2": "s", "\u1db4": "t", "\ua78f": "o", "\ua771": "d",
    "\ua776": "r", "\u1d9a": "s", "\u1d26": "g", "\ua763": "g",
    "\ua72b": "e", "\u1e9f": "o", "\uab66": "d", "\u1d90": "a",
    "\u1d95": "e", "\u1d98": "s", "\ua7b2": "j",
    # P20 扩充 (P19 残余1 下批改法): 18 字 ꜥ=a ꜭ=e
    # ꜯ=e ᶋ=s ꜧ=h ꜿ=c ꝃ=k ꝙ=q ꞔ=c ꞕ=h ꞣ=k ꭓ=x
    # ꬵ=f ᶁ=d ᶂ=f ᶄ=k ᶍ=x ᶎ=z (主读法; ŉ=n 走
    # _PRE_NFKC 预映射+score norm 删 ʼ, 不入本表死条)。
    # 改前亲测占枚举位整串 +5 放行、18 字均不在表; 小写/
    # 原形入表, 大写 (ꜤꜬꜮꜦꜾꝂꝘꟄꞢꞳꟆ) 靠 norm
    # lower 命中 (亲测 lower 形), 其余 7 字 (ᶋꞕꬵᶁᶂ
    # ᶄᶍ) lower 不变形原形入表。NFKC 亲测 18 字均不变
    # (ꭜ modifier heng 经 NFKC 折 ꜧ, 入 ꜧ 即覆盖)。
    # 双读法嫌疑探针亲测第二读法占枚举位 +5 后定 multi:
    # ꜥ ain c 形 (a,c)、ᶋ esh ʃ 形同 ʃ=(s,t)、ꜿ 反 c
    # 点 ɔ 形 (c,o) 另入 _CONFUSABLE_MULTI 全读法, 其余
    # 15 字单读法 (ꜧ heng≠eng 占 n 位/ꝙ q≠g/ꬵ lenis
    # f≠t 嫌疑亲测 +5 未采, name/字形不明确明标)。
    # 真词整串折叠不命中枚举不误伤。两表逐字一致。
    "\ua725": "a", "\ua72d": "e", "\ua72f": "e", "\u1d8b": "s",
    "\ua727": "h", "\ua73f": "c", "\ua743": "k", "\ua759": "q",
    "\ua794": "c", "\ua795": "h", "\ua7a3": "k", "\uab53": "x",
    "\uab35": "f", "\u1d81": "d", "\u1d82": "f", "\u1d84": "k",
    "\u1d8d": "x", "\u1d8e": "z",
    # P21 扩充 (P20 残余1/2 下批改法): 表外 41 字中字形
    # 明确者 23 字 ƍ=g ƛ=l ƻ=s ƽ=s ǣ=e ǯ=z ǽ=e ᴤ=s
    # ʬ=w ᵭ=d ᵮ=f ᵶ=z ꟻ=f ꭔꭕꭖꭗꭘꭙ=x ꭥ=o ⱪ=k
    # ⱬ=z ⱶ=h (主读法; ƍ 转位 delta 碗+下钩单层 g 形、
    # ƛ lambda 划线同 ᴧ=l、ƻ/ƽ 二/五形同 ƨ=s、ǣ/ǽ æ
    # 变体、ǯ ezh ʒ=z 加抑扬、ᴤ ƨ 形、ʬ 双 w 叠形、
    # ᵭᵮᵶ 中波浪基字母、ꟻ 反 f、ꭔꭕ chi 同 ꭓ=x、
    # ꭖ-ꭙ x 变体、ꭥ 小体大写 omega Ω 形、ⱪⱬ 下伸
    # 基字母、ⱶ 半 h)。改前亲测占枚举位 exact0 整串
    # +5 放行 (ꭥ 希腊脚本混 latinlike 模板已跨脚本关,
    # 以希腊模板 exact0 +5 亲测)、23 字均不在表; 小写/
    # 原形入表, 大写 (ƼǢǮǼⱩⱫⱵ) 靠 norm lower 命中
    # (亲测 lower 形), 23 字 lower 不变形、NFKC 均不变
    # (亲测)。双读法 ƛ/ǣ/ǽ/ꭥ 及 P20 嫌疑第二读法
    # ꜧ/ꝙ/ꬵ 另入 _CONFUSABLE_MULTI (见下)。不入明标:
    # ƾǂɂʔʕʖʡʢʭ 喉塞/咂嘴/打击音无基字母、ʹʺʻʽʾʿ
    # prime/半环上标符、ᴥ ain 团块形、ꞈ 低抑扬楔形,
    # exact0 仍开残余明标 (探针锁 +5); ʼ 已 norm 删符
    # 收口不入死条。真词整串折叠不命中枚举不误伤。两表一致。
    "\u018d": "g", "\u019b": "l", "\u01bb": "s", "\u01bd": "s",
    "\u01e3": "e", "\u01ef": "z", "\u01fd": "e", "\u1d24": "s",
    "\u02ac": "w", "\u1d6d": "d", "\u1d6e": "f", "\u1d76": "z",
    "\ua7fb": "f", "\uab54": "x", "\uab55": "x", "\uab56": "x",
    "\uab57": "x", "\uab58": "x", "\uab59": "x", "\uab65": "o",
    "\u2c6a": "k", "\u2c6c": "z", "\u2c76": "h",
    # P22 扩充 (P21 刑部扩围 49 字): spacing modifier
    # 16 字 (02C0/02C1/02C6-02D1/02EC/02EE, 任务书称
    # 15, 刑部逐字清单实 16, 16+1+1+31=49) 与无基
    # 字母集同口径明标不入 (重音/喉塞/竖杠/三角冒号等
    # 符号形, 字形渲染亲核, exact0 仍开锁残余); 入表
    # 32 字 ⅎ=f 𐞀=a 𝼀=f
    # 𝼁𝼂=g 𝼃=k
    # 𝼄𝼅=l 𝼆=y
    # 𝼇=n 𝼈=r 𝼉=t
    # 𝼊=i (retroflex click 同 ǃ=i 先例)
    # 𝼋𝼌=s (esh) 𝼍=t
    # 𝼏=c (stretched c 同 ʗ=c 先例)
    # 𝼐=k 𝼑=l 𝼒=d
    # 𝼓=l 𝼔=n (eng 同 ŋ=n)
    # 𝼕𝼖=r 𝼗=t
    # 𝼘=z (ezh 同 ʒ=z) 𝼙=d
    # 𝼚=i 𝼛=o 𝼜=t
    # 𝼝=c 𝼞=s (主读法)。不入明标
    # 另 𝼎 inverted glottal stop with curl
    # 同 ʕ/ʔ 无基字母。改前亲测占枚举位
    # exact0 整串 +5 放行 (f/k/c/z/d 无枚举位合成靶
    # 全 False)、32 字均不在表; 49 字 lower 不变形、
    # NFKC 均不变 (亲测), 原形入表。双读法/合字 10 字
    # 另入 _CONFUSABLE_MULTI (见下)。扫描口径: 本批
    # 只处置刑部扩围清单 49 字 (latinlike 八区段+
    # AB30-AB6F+2C60-2C7F+10780-107BA+1DF00-1DF1E
    # 扩围扫描 67 字中明标 18 字外 49 字); latinlike
    # 表外 foreign 逐字审计仍非穷尽, 残余明标。真词
    # 整串折叠不命中枚举不误伤。两表逐字一致。
    "\u214e": "f", "\U00010780": "a", "\U0001df00": "f",
    "\U0001df01": "g", "\U0001df02": "g", "\U0001df03": "k",
    "\U0001df04": "l", "\U0001df05": "l", "\U0001df06": "y",
    "\U0001df07": "n", "\U0001df08": "r", "\U0001df09": "t",
    "\U0001df0a": "i", "\U0001df0b": "s", "\U0001df0c": "s",
    "\U0001df0d": "t", "\U0001df0f": "c", "\U0001df10": "k",
    "\U0001df11": "l", "\U0001df12": "d", "\U0001df13": "l",
    "\U0001df14": "n", "\U0001df15": "r", "\U0001df16": "r",
    "\U0001df17": "t", "\U0001df18": "z", "\U0001df19": "d",
    "\U0001df1a": "i", "\U0001df1b": "o", "\U0001df1c": "t",
    "\U0001df1d": "c", "\U0001df1e": "s",
    # P23 扩充 (P22 刑部扩围 16 字): 基字母形 7 字
    # 入表 ↄ=c (reversed c, 大写形 Ↄ U+2183 经
    # norm lower 命中 ↄ) 𝼥=d 𝼦=l 𝼧=n
    # 𝼨=r 𝼩=s 𝼪=t (mid-height left
    # hook, Extended-G 1DF25-1DF2A, 1DF1F-1DF24
    # 未分配); tone modifier 9 字 ꜗꜘꜙꜚꜛꜜꜝꜞꜟ
    # (U+A717-A71F, dot/angle/arrow/exclamation
    # 符号形) 与 spacing modifier 同口径明标不入
    # (无基字母, exact0 仍开锁残余)。改前亲测占
    # 枚举位 exact0 整串 +5 放行 (c/d 无枚举位
    # 合成靶全 False)、7 字均不在表; 16 字 lower
    # 不变形 (ↄ 除外大写形另见上)、NFKC 均不变
    # (亲测), 原形入表; ↄ 形近 ɔ 双读法 (c,o,
    # 同 ꜿ 先例) 另入 _CONFUSABLE_MULTI (P23
    # 刑部封驳返工, o 位 exact0 关锁), 余 6 hook
    # 字第二读法复核 (left-hook 先例 ɲ=n/ꭒ=u
    # 均单读法, 无第二读法证据) 单读法维持明标
    # 不入。扫描口径扩至: latinlike
    # 八区段+AB30-AB6F+2C60-2C7F+10780-107BA+
    # 1DF00-1DF2A+A717-A71F+2184; latinlike
    # 表外 foreign 逐字审计仍非穷尽, 残余明标。
    # 真词整串折叠不命中枚举不误伤。两表逐字一致。
    "\u2184": "c", "\U0001df25": "d", "\U0001df26": "l",
    "\U0001df27": "n", "\U0001df28": "r", "\U0001df29": "s",
    "\U0001df2a": "t",
    # P24 扩充 (latinlike 表外 foreign 逐字审计扩围
    # 一档): 全域亲算 (unidata 15.0, L 类+foreign+
    # latinlike+未登记) 扫描口径外恰 40 字, 全为
    # lower 不变/NFKC 变化字 (口径外 lower+NFKC
    # 均不变者 0 字, 口径内同过滤未登记恰 44 字
    # 无基字母集不变): modifier small 33 字
    # (1D9B-1DBF 中未入表者, 1D9C/1D9E/1DB2/1DB4
    # 已在表) + 连字 7 字 (FB00-FB06)。33 字
    # NFKC 目标 32 字已在表/ASCII (读法继承目标:
    # ᶛa ᶝc ᶟe ᶠf ᶡj ᶢg ᶣh ᶤᶥᶦᶧi ᶨj ᶩᶪᶫl
    # ᶬᶭm ᶮᶯᶰn ᶱo ᶳs ᶵt ᶶᶷᶸu ᶹᶺv ᶻᶼᶽᶾz),
    # score norm 先 NFKC 故占枚举位改前已关
    # (探针亲测), 入表锁 dispatch direct fold/
    # 判空同口径 (同 ᶞᶲᶴ 先例); ᶨ 目标 ʝ 双读法
    # (j,y) 另入 _CONFUSABLE_MULTI 继承。ᶿ 目标
    # θ (U+03B8) 改前不在表, θ 椭圆横杠形读 o
    # 单读法 (e 无字形证据) 与 ᶿ=o 同入 (NFKC
    # 目标合并同 ð/ɸ/ʃ 先例; 大写 Θ 经 norm
    # lower 命中 θ; 改前 ᶿ/θ 占 latinlike 模板
    # 靠跨脚本关, direct fold 全 False)。连字
    # 7 字只入展开读法 ﬀff ﬁfi ﬂfl ﬃffi ﬄffl
    # ﬅst ﬆst, 单字母分量读法不入 (无枚举含
    # ff/fi/fl/ffi/ffl/st 子串亲算, score NFKC
    # 展开同口径)。扫描口径扩至 +1D80-1DBF+
    # FB00-FB06; 现行 script/foreign 定义下
    # latinlike L 类口径外未登记归 0, 但他脚本/
    # 非 L 类/未来 Unicode 审计仍非穷尽明标。
    # 真词 (θεωρία/eﬀect/ﬁle 等) 整串不命中
    # 枚举不误伤。两表逐字一致。
    "\u1d9b": "a", "\u1d9d": "c", "\u1d9f": "e",
    "\u1da0": "f", "\u1da1": "j", "\u1da2": "g",
    "\u1da3": "h", "\u1da4": "i", "\u1da5": "i",
    "\u1da6": "i", "\u1da7": "i", "\u1da8": "j",
    "\u1da9": "l", "\u1daa": "l", "\u1dab": "l",
    "\u1dac": "m", "\u1dad": "m", "\u1dae": "n",
    "\u1daf": "n", "\u1db0": "n", "\u1db1": "o",
    "\u1db3": "s", "\u1db5": "t", "\u1db6": "u",
    "\u1db7": "u", "\u1db8": "u", "\u1db9": "v",
    "\u1dba": "v", "\u1dbb": "z", "\u1dbc": "z",
    "\u1dbd": "z", "\u1dbe": "z", "\u1dbf": "o",
    "\u03b8": "o",
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl",
    "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st",
    "\ufb06": "st",
    # P25 扩充 (希腊基本区 0370-03FF 逐字审计
    # 扩围一档, 承 P24 残余2 他脚本审计): 全区
    # 亲算 (unidata 15.0) 144 码位 L 类 129
    # (Ll67/Lu60/Lm2), 已登记 32 (大写同形
    # ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ + 小写 αβγεηθικμν
    # οπρστυχω), 未登记 97 (lower 不变 54/
    # 变化 43, NFKC 不变 82/变化 15, 双不变
    # 41); 非 L 类 15 (Cn9/Sk3/Po2/Sm1) 不在
    # 本批。字形证据 (DejaVu 大字形渲染亲核
    # 存 ext + 先例) 者 57 字入表: tonos/
    # dialytika 变体 19 字读法随基字母 (小写
    # άa έe ήn ίi όo ύu ώw ΐi ΰu ϊi ϋu,
    # 大写 ΆA ΈE ΉH ΊI ΌO ΎY ΪI ΫY, Ή/Ύ
    # 随 Η=H/Υ=Y 与小写 ή=n/ύ=u 大小写分读
    # 同 Η/η、Υ/υ 先例; Ώ 返工随 Ω=O 入表);
    # NFKC 符号变体 12 字读法继承目标 (ϐb
    # ϑo ϕo ϖn ϰk ϱp ϵe, ϲ/Ϲ c 形入 c/C,
    # ϒϓϔ 随 Υ=Y; score norm 先 NFKC 故
    # ϐϑϰϱϵ 占位改前已关, 入表锁 direct
    # fold 双端同口径同 P24 先例, ϕ 目标 φ
    # 改前不在表同入合并); 核心小写 5 字
    # λl (ƛ/ᴧ 先例, y 第二读法入 MULTI)、
    # φo (ɸ 同形族, s 入 MULTI)、ψy (ᴪ
    # 先例, u 碗形第二读法入 MULTI)、ζz
    # (Ζ=Z 小写 z 形同 γ=r 先例)、ςc
    # (ϲ c 形带钩, s 无字形证据不入);
    # 古体同形 21 字 ͻͼͽ/ϽϾϿ c 形 (ↄ/ꜿ
    # 先例 o 第二读法入 MULTI)、ϜF ϝf、
    # ͿJ ϳj、ϘQ ϙq、ϼp (ρ 加划)、ϏK ϗk
    # (kai κ 形)、ϚC ϛc (stigma c 形钩)、
    # ϷP ϸp (sho)、ϺM ϻm (san)。P25 返工 (刑部封驳,
    # 大写字形全量自查 60 Lu 逐字过字形):
    # 原不入大写 ΓΔΘΛΞΠΣΦΨΩ 实 10 字
    # (原报告误称 9 字、负例漏 Ξ, 订正)
    # +Ώ+ϴ 共 12 字字形证据入表 ΓR (随
    # γ=r)、ΔA 三角、ΘO/ϴO 横杠椭圆 (随
    # θ=o)、ΛL ∧ (随 λ=l, y 入 MULTI)、
    # ΞE 三横、ΠN 门 (随 π=n)、ΣE 尖、ΦO
    # 圆加干 (随 φ=o, s 入 MULTI)、ΨY 三叉
    # (随 ψ=y, u 入 MULTI)、ΩO/ΏO 马蹄;
    # 其中字形≠小写读法者 (ΣΞΔΩΏ 及已登记
    # ΜΝΗΉΥΎΫϒϓϔϹ) score lower/NFKC
    # 丢形走 _PRE_NFKC 预映射 (见上),
    # ΓΛΠΦΨΘϴ 读法与小写一致 lower 真
    # 覆盖不预映射。返工后已登记 101、不入
    # 28 字明标: Ͱͱ heta ⊢ 形、Ͳͳ/Ϡϡ
    # sampi π 中腿形、ʹ numeral sign/ͺ
    # ypogegrammeni 无基字母标记 (同 44 字
    # 集口径不动)、Ͷͷ pamphylian 镜像 N
    # 形 (и 未登记同口径, 西里尔审计另批)、
    # δ ∂ 形 (d/a 证据不足)、ξ 曲形、Ϟϟ
    # koppa 折线形 (z 证据不足, DeepSeek
    # 低思考异议采纳)、COPTIC 03E2-03EF
    # 14 字不动 (分桶残余另批, 大写
    # ϢϤϦϨϪϬϮ 字形另批处置)。改前亲测:
    # έ/ό/ϕ/ψ/λ 占枚举位 exact0 全希腊串
    # +5 放行 (patrol 全希腊串 +5), direct
    # fold 57 字双端全 False; 返工前大写
    # ΣΞΔΩΏΜΥΎΫϒϓϔ 占位同 +5 (刑部
    # 11 串+全量自查补), 改后全关。真词
    # θεωρία/αθήνα/ψυχή/κόσμος 等整串不
    # 命中枚举不误伤。扫描口径扩至希腊基本
    # 区 0370-03FF; 1F00-1FFF 希腊扩展/
    # 他脚本/非 L 类审计仍非穷尽明标。
    # 两表逐字一致。
    "\u03ac": "a", "\u03ad": "e", "\u03ae": "n",
    "\u03af": "i", "\u03cc": "o", "\u03cd": "u",
    "\u03ce": "w", "\u0390": "i", "\u03b0": "u",
    "\u03ca": "i", "\u03cb": "u", "\u0386": "A",
    "\u0388": "E", "\u0389": "H", "\u038a": "I",
    "\u038c": "O", "\u038e": "Y", "\u03aa": "I",
    "\u03ab": "Y", "\u03d0": "b", "\u03d1": "o",
    "\u03d5": "o", "\u03d6": "n", "\u03f0": "k",
    "\u03f1": "p", "\u03f5": "e", "\u03f2": "c",
    "\u03f9": "C", "\u03d2": "Y", "\u03d3": "Y",
    "\u03d4": "Y", "\u03bb": "l", "\u03c6": "o",
    "\u03c8": "y", "\u03b6": "z", "\u03c2": "c",
    "\u037b": "c", "\u037c": "c", "\u037d": "c",
    "\u03fd": "C", "\u03fe": "C", "\u03ff": "C",
    "\u03dc": "F", "\u03dd": "f", "\u037f": "J",
    "\u03f3": "j", "\u03d8": "Q", "\u03d9": "q",
    "\u03fc": "p", "\u03cf": "K", "\u03d7": "k",
    "\u03da": "C", "\u03db": "c", "\u03f7": "P",
    "\u03f8": "p", "\u03fa": "M", "\u03fb": "m",
    "\u0393": "R", "\u0394": "A", "\u0398": "O",
    "\u039b": "L", "\u039e": "E", "\u03a0": "N",
    "\u03a3": "E", "\u03a6": "O", "\u03a8": "Y",
    "\u03a9": "O", "\u038f": "O", "\u03f4": "O",
})

# 多读法折叠 (邮箱意见P11): æ (a/e 双义)、ß (b/s 双义)、œ 与
# 连字/合字 (基字母单读 + 展开双字母: ʧ t/ts、ʣ d/dz、ǉ l/lj
# 等)、ǀ (l/i)、ǁ (ll 双杠展开)。单映射只能关一种读法
# (þɹɔßɘ ß=b 与 probe=ʏɘß ß=s 不可兼得), 故枚举判定走
# _fold_matches 逐位多读法 DP 对齐, 不枚举组合不爆炸;
# _fold_confusables 取展开读法 (ʧ->ts) 或主读法 (æ->e)。
# 无基字母字形者 (ʔʕʖʬʭʡʢǂ) 不收: 其符号串不形似任何枚举
# 词, 与 IPA/Khoisan 真串同为单脚本 exact0 放行, 残余明标,
# 不以字符类整串封禁凑绿 (DeepSeek 低思考意见同结论)。
# score/dispatch 两端本表与下方两函数逐字一致 (AST 亲核);
# dispatch 无枚举判定, 只动判空副本, 折叠后仍可见不误判空。
_CONFUSABLE_MULTI = {
    "\u00e6": ("a", "e"), "\u00c6": ("a", "e"),
    "\u00df": ("b", "s"), "\u1e9e": ("b", "s"),
    "\u0153": ("o", "e", "oe"), "\u0152": ("o", "e", "oe"),
    "\u02a3": ("d", "dz"), "\u02a4": ("d", "dz"),
    "\u02a5": ("d", "dz"), "\u02a6": ("t", "ts"),
    "\u02a7": ("t", "ts"), "\u02a8": ("t", "tc"),
    "\u02a9": ("f", "fn"), "\u02aa": ("l", "ls"),
    "\u02ab": ("l", "lz"),
    "\u01c4": ("d", "dz"), "\u01c5": ("d", "dz"),
    "\u01c6": ("d", "dz"), "\u01c7": ("l", "lj"),
    "\u01c8": ("l", "lj"), "\u01c9": ("l", "lj"),
    "\u01ca": ("n", "nj"), "\u01cb": ("n", "nj"),
    "\u01cc": ("n", "nj"), "\u01f1": ("d", "dz"),
    "\u01f2": ("d", "dz"), "\u01f3": ("d", "dz"),
    "\u01c0": ("l", "i"), "\u01c1": ("ll",),
    # P12: ᴁ (小体大写 æ)/ᴂ (转位 æ) 双义 a/e (P11 残余1);
    # ᴔ 转位 œ 三读 o/e/oe、ᴕ 小体大写 ou 双读 o/u。
    # 改前亲测占 gate/patrol/probe/true 的 a/e/o/u 位 +5。
    "\u1d01": ("a", "e"), "\u1d02": ("a", "e"),
    "\u1d14": ("o", "e", "oe"), "\u1d15": ("o", "u"),
    # P15: 双读法字 (P14 刑部残余1 改法①, 改前双读法探针亲测
    # 两读法占枚举位均 +5) ꭈ double r (r/rr)、ꝡ vy (v/y/vy,
    # y 位占 probe=yes)、ꭀ inverted oe (o/e/oe, e 位占 probe)、
    # ꭡ iotified e (e/i/ie, i 位占 gate_violation); 展开读法
    # rr/vy/oe/ie 无现行枚举目标, 入表锁 _fold_matches 全读法,
    # _fold_confusables 取展开读法。主读法另在 _CONFUSABLES。
    "\uab48": ("r", "rr"), "\ua761": ("v", "y", "vy"),
    "\uab40": ("o", "e", "oe"), "\uab61": ("e", "i", "ie"),
    # P16: 双读法字 (P15 刑部残余1 改法①, 改前双读法探针亲测
    # 两读法占枚举位均 +5/合成靶全 False) ꭊ double r crossed-
    # tail (r/rr, 同 ꭈ double r 口径)、ꭃ/ꭄ turned o open-o
    # (o/e/oe, e 位占 probe, 同 ꭀ inverted oe 口径); 展开读法
    # rr/oe 无现行枚举目标, 入表锁 _fold_matches 全读法,
    # _fold_confusables 取展开读法。主读法另在 _CONFUSABLES。
    "\uab4a": ("r", "rr"), "\uab43": ("o", "e", "oe"),
    "\uab44": ("o", "e", "oe"),
    # P17: 合字双读法字 (P16 刑部残余1 改法①, 改前双读法
    # 探针亲测第二读法占枚举位 +5/合成靶全 False) ꭁ/ꭂ/ꞝ
    # oe 合字 (o/e/oe)、ꭐ/ꭑ ui (u/i/ui)、ᵫ/ꞟ ue (u/e/ue)、
    # ꞛ ae (a/e/ae)、ꜳ aa (a/aa)、ꜵ ao (a/o/ao)、ꜷ au
    # (a/u/au)、ꜹ av (a/v/av, v 位占 gate)、ꜽ ay (a/y/ay,
    # y 位占 yes)、ꟓ double thorn/ꟕ double wynn (p/pp,
    # ꟕ 查 p/pp 属实)、ᵺ th (t/th); 展开读法无现行枚举
    # 目标, 入表锁 _fold_matches 全读法, _fold_confusables
    # 取展开读法。主读法另在 _CONFUSABLES。ꝝ/ᴩ 单读法不入。
    "\uab41": ("o", "e", "oe"), "\uab42": ("o", "e", "oe"),
    "\uab50": ("u", "i", "ui"), "\uab51": ("u", "i", "ui"),
    "\u1d6b": ("u", "e", "ue"), "\ua79b": ("a", "e", "ae"),
    "\ua79d": ("o", "e", "oe"), "\ua79f": ("u", "e", "ue"),
    "\ua733": ("a", "aa"), "\ua735": ("a", "o", "ao"),
    "\ua737": ("a", "u", "au"), "\ua739": ("a", "v", "av"),
    "\ua73d": ("a", "y", "ay"), "\ua7d3": ("p", "pp"),
    "\ua7d5": ("p", "pp"), "\u1d7a": ("t", "th"),
    # P18: 合字/缩写多读法字 (P17 刑部残余1 改法②, 改前
    # 双读法探针亲测组分读法占枚举位 +5/合成靶全 False)
    # ꜻ av 合字 (a/v/av)、ꝰ us 缩写 (u/s/us)、中世纪缩写
    # ꝲ lum (l/u/m/lum)、ꝳ mum (m/u/mum)、ꝴ num
    # (n/u/m/num)、ꝵ rum (r/u/m/rum)、ꝷ tum (t/u/m/tum)、
    # ꝸ um (u/m/um)、ꝯ con 缩写 (o/c/n/con) 并合并 NFKC
    # 等价 ꝰ 的 u/s/us (score norm ꝰ->ꝯ, 不合并则 ꝰ
    # 读法在判分路径全漏; ꝯ/ꝰ 同为 9 形缩写字形)、ꜩ tz
    # (t/z/tz)、ꭧ ts (t/s/ts)、ꭩ turned w (m/w) 及 NFKC
    # 目标 ʍ 补 (w,m) (score norm ꭩ->ʍ, ʍ 字形 m 形,
    # 不补则 ꭩ 的 m 读法判分路径漏); 展开读法无现行枚举
    # 目标, 入表锁 _fold_matches 全读法, _fold_confusables
    # 取展开读法 (ꭩ/ʍ 末读法单字母取主读法 m/w)。主读法
    # 另在 _CONFUSABLES。ꞌᴧᴨᴪᴫꭠ 单读法不入。
    "\ua73b": ("a", "v", "av"), "\ua770": ("u", "s", "us"),
    "\ua772": ("l", "u", "m", "lum"), "\ua773": ("m", "u", "mum"),
    "\ua774": ("n", "u", "m", "num"), "\ua775": ("r", "u", "m", "rum"),
    "\ua777": ("t", "u", "m", "tum"), "\ua778": ("u", "m", "um"),
    "\ua76f": ("o", "c", "n", "u", "s", "us", "con"),
    "\ua729": ("t", "z", "tz"), "\uab67": ("t", "s", "ts"),
    "\uab69": ("m", "w"), "\u028d": ("w", "m"),
    # P19: 合字/双义多读法字 (P18 残余1 改法, 改前双读法
    # 探针亲测第二/组分读法占枚举位 +5/合成靶全 False)
    # ꝱ dum 缩写 (d/u/m/dum)、ꝶ small capital rum
    # (r/u/m/rum, 同 ꝵ rum 口径)、ꝣ visigothic z (g/z)、
    # ꭦ dz 合字 (d/z/dz)、Ʝ/ʝ j 双义 (j/y, y 位占 yes,
    # j 位不回归)、ꝼ insular f (s/f)、ỻ middle-welsh
    # ll (l/ll); NFKC 合并: ᶞ (o/d) 与目标 ð (d,o)、
    # ᶲ (s/o) 与 ɸ (o,s)、ᶴ (t/s) 与 ʃ (s,t) 双向登记
    # (score norm ᶞ->ð/ᶲ->ɸ/ᶴ->ʃ, 不合并则 o/s/t
    # 读法判分路径全漏, 只预映射则重开已关的 o/s 位);
    # 展开读法 dum/rum/dz/ll 无现行枚举目标, 入表锁
    # _fold_matches 全读法, _fold_confusables 取展开
    # 读法 (末读法单字母者取主读法)。主读法另在
    # _CONFUSABLES。ꜣꞏᶚᴦꜫẟᶐᶕᶘ 单读法不入。
    "\ua771": ("d", "u", "m", "dum"), "\ua776": ("r", "u", "m", "rum"),
    "\ua763": ("g", "z"), "\uab66": ("d", "z", "dz"),
    "\ua7b2": ("j", "y"), "\u029d": ("j", "y"),
    "\ua77c": ("s", "f"), "\u1efb": ("l", "ll"),
    "\u1d9e": ("o", "d"), "\u00f0": ("d", "o"),
    "\u1db2": ("s", "o"), "\u0278": ("o", "s"),
    "\u1db4": ("t", "s"), "\u0283": ("s", "t"),
    # P20: 双读法字 (P19 残余1 改法, 改前双读法探针亲测
    # 第二读法占枚举位 +5/合成靶全 False) ꜥ egyptological
    # ain c 形 (a,c, c 无枚举位合成靶锁)、ᶋ esh with
    # palatal hook ʃ 形 (s,t, 同 ʃ=(s,t) 口径, t 位占
    # gate)、ꜿ reversed c with dot ɔ 形 (c,o, o 位占
    # probe); 末读法单字母, _fold_confusables 取主读法。
    # 主读法另在 _CONFUSABLES。其余 15 字单读法不入。
    "\ua725": ("a", "c"), "\u1d8b": ("s", "t"),
    "\ua73f": ("c", "o"),
    # P21: 双读法字 (P20 残余1/2 改法, 改前第二读法探针
    # 亲测占枚举位 exact0 +5/合成靶全 False) ꜧ heng
    # 拱+下钩 eng ŋ 形 (h,n, n 位占 gate)、ꝙ q 斜划
    # 碗+下伸尾 g 形 (q,g, g 位占 gate)、ꬵ lenis f
    # 横划高干 t 形 (f,t, t 位占 gate)、ƛ lambda 形
    # (l,y, 同 ᴧ=l/ʎ=y 两形, y 位占 yes)、ǣ/ǽ æ 变体
    # (a,e, 同 æ 口径)、ꭥ 小体大写 omega (o,w, 同
    # ω=w 第二形); 末读法单字母, _fold_confusables 取
    # 主读法。主读法另在 _CONFUSABLES。其余新字单读法。
    "\ua727": ("h", "n"), "\ua759": ("q", "g"),
    "\uab35": ("f", "t"), "\u019b": ("l", "y"),
    "\u01e3": ("a", "e"), "\u01fd": ("a", "e"),
    "\uab65": ("o", "w"),
    # P22: 双读法/合字字 (P21 刑部扩围, 改前第二读法/
    # 组分探针亲测占枚举位 exact0 +5/合成靶全 False)
    # ⅎ turned f 干+下钩 ɟ 形 (f,j, DeepSeek
    # 低思考意见亲核采纳)、𐞀 small capital
    # aa (a,aa, 同 ꜳ 口径)、𝼀 feng
    # digraph 组分 f+eng (f,n,fn, n 位占 gate)、
    # 𝼆 turned y belt lambda 形 (y,l, 同
    # ƛ 口径)、𝼋/𝼌 esh 双杠/
    # 卷舌 (s,t, 同 ʃ 口径)、𝼒/
    # 𝼙 dezh digraph (d,z,dz)、𝼗/
    # 𝼜 tesh digraph (t,s,ts); 展开读法
    # aa/fn/dz/ts 无现行枚举目标, 入表锁
    # _fold_matches 全读法, 末读法单字母者
    # _fold_confusables 取主读法。主读法另在
    # _CONFUSABLES。其余新字单读法不入。
    "\u214e": ("f", "j"), "\U00010780": ("a", "aa"),
    "\U0001df00": ("f", "n", "fn"), "\U0001df06": ("y", "l"),
    "\U0001df0b": ("s", "t"), "\U0001df0c": ("s", "t"),
    "\U0001df12": ("d", "z", "dz"), "\U0001df17": ("t", "s", "ts"),
    "\U0001df19": ("d", "z", "dz"), "\U0001df1c": ("t", "s", "ts"),
    # P23 返工: ↄ reversed c ɔ 形双读法 (c,o, 同
    # ꜿ reversed c with dot 先例, P23 刑部封驳:
    # o 位占 probe/patrol/gate exact0 改前 +5);
    # 末读法单字母, _fold_confusables 取主读法 c。
    # 主读法另在 _CONFUSABLES。余 6 hook 字
    # (𝼥-𝼪) 第二读法复核无证据, 单读法不入。
    "\u2184": ("c", "o"),
    # P24: ᶨ modifier small j with crossed-tail
    # NFKC 目标 ʝ 双读法 (j,y) 继承 (主读法 j
    # 另在 _CONFUSABLES, 末读法单字母
    # _fold_confusables 取主读法); 余 P24 新字
    # 目标均单读法/展开读法, 单读法不入。
    "\u1da8": ("j", "y"),
    # P25: 双读法字 (字形亲核+先例) λ (l,y,
    # 同 ƛ lambda 双读法)、φ/ϕ (o,s, 同 ɸ
    # 圆加干双读法)、ψ (y,u, ᴪ=y 先例+u
    # 碗形)、ϖ (n,w, NFKC 目标 π=n+字形
    # w 形)、ͻͼͽ/ϽϾϿ (c,o, 同 ↄ/ꜿ c 形
    # 双读法); 主读法另在 _CONFUSABLES, 末
    # 读法单字母 _fold_confusables 取主读法。
    # 余 P25 新字单读法不入。DeepSeek 低思考
    # 对 λ/φ/ψ/ϖ 双读法与 ζ=z 持异议, 先例
    # 与字形亲核为准不采纳 (施工报告明标)。
    # P25 返工: 大写 Λ/Φ/Ψ 继承小写双读法
    # (l,y)/(o,s)/(y,u), 主读法 L/O/Y 另在
    # _CONFUSABLES, 末读法单字母取主读法;
    # score lower 后 λ/φ/ψ 本已覆盖, 入表
    # 锁 direct fold 双端同口径。
    "\u03bb": ("l", "y"), "\u03c6": ("o", "s"), "\u03c8": ("y", "u"),
    "\u03d5": ("o", "s"), "\u03d6": ("n", "w"), "\u037b": ("c", "o"),
    "\u037c": ("c", "o"), "\u037d": ("c", "o"), "\u03fd": ("c", "o"),
    "\u03fe": ("c", "o"), "\u03ff": ("c", "o"),
    "\u039b": ("l", "y"), "\u03a6": ("o", "s"), "\u03a8": ("y", "u"),
}


def _fold_confusables(s):
    # 连字/合字先展开双字母 (ʧ->ts/ǁ->ll/œ->oe), 其余走同形
    # 表主读法 (æ->e/ß->b/ǀ->l); 只动判分/判空副本, 原文不改。
    return "".join(
        _CONFUSABLE_MULTI[c][-1]
        if c in _CONFUSABLE_MULTI and len(_CONFUSABLE_MULTI[c][-1]) > 1
        else c for c in s).translate(_CONFUSABLES)


def _fold_matches(cand, target):
    """多读法枚举对齐 (P11): cand 每字可按任一读法 (多读法表
    或同形表主读法/展开) 对齐 target, "_" 位只许外来字母
    通配 (同 exact0 口径)。DP 只记可达 target 位置集,
    复杂度 O(len(cand)*len(target)), 多 æ/ß 不组合爆炸。
    cand/target 均为小写归一副本; 真词整串不对齐枚举不误伤。"""
    import unicodedata
    reach = {0}
    for c in cand:
        readings = set(_CONFUSABLE_MULTI.get(c, ()))
        readings.add(_fold_confusables(c))
        nxt = set()
        for j in reach:
            if (j < len(target) and target[j] == "_" and ord(c) > 127
                    and (unicodedata.category(c).startswith("L")
                         or unicodedata.category(c) == "Co")):
                nxt.add(j + 1)
            for r in readings:
                if target.startswith(r, j):
                    nxt.add(j + len(r))
        reach = nxt
        if not reach:
            return False
    return len(target) in reach


def _fold_diacritics(s):
    """带音标拉丁折叠（邮箱意见P7）：仅 NFD 可分解为 ASCII 字母+
    组合记号者折为该 ASCII 字母（é->e、ó->o），只动判分/判空副本、
    原文不改。ø 无此分解不折、ß/æ 由多读法折叠收口 (P11)，й/ά 等非 ASCII 基字母不折，
    café 折为 cafe 不命中任何枚举词、不误伤；probé 折为 probe
    命中探针枚举不得绕（kind/probe 是内部枚举字段，非自由文本）。"""
    import unicodedata
    out = []
    for c in s:
        d = unicodedata.normalize("NFD", c)
        if (len(d) >= 2 and d[0].isascii() and d[0].isalpha()
                and all(unicodedata.combining(x)
                        or unicodedata.category(x).startswith("M")
                        for x in d[1:])):
            out.append(d[0])
        else:
            out.append(c)
    # 组合形式（e+U+0301 未预组合）同样折：删 ASCII 字母后的组合记号
    s2 = "".join(out)
    return "".join(c for i, c in enumerate(s2)
                   if not (unicodedata.combining(c) and i > 0
                           and s2[i - 1].isascii() and s2[i - 1].isalpha()))

def _is_foreign_letter(c):
    """非 ASCII 字母且非真带音标拉丁/CJK/假名/谚文（P6 近似守卫触发集）。
    真带音标拉丁（é/ó）不算外来字母（P7 改由 _fold_diacritics
    折叠副本精确命中枚举才拦，café/回执真 done 仍 +5）；CJK 等合法；
    拉丁扩展中无此分解者（ƥ/ø/æ/ß 等，P6 刑部审条件B 改法一）与
    亚美尼亚/切罗基/科普特/小体大写等字母冒充 ASCII 枚举位才触发。
    私用区 Co（P9）：无标准字形、kind 枚举字段无合法用途，算
    外来字母进守卫（probe+PUA 尾随删后命中、PUA 跨块混写判
    跨脚本，P10 细到 16 码位块；同块 PUA 串单桶仍放行，残
    余明标），原文不删。"""
    import unicodedata
    o = ord(c)
    if o < 128 or not (unicodedata.category(c).startswith("L")
                       or unicodedata.category(c) == "Co"):
        return False
    if 0x00C0 <= o <= 0x024F or 0x1E00 <= o <= 0x1EFF:
        decomposed = unicodedata.normalize("NFD", c)
        if (len(decomposed) >= 2 and decomposed[0].isascii()
                and decomposed[0].isalpha()
                and all(unicodedata.combining(x)
                        or unicodedata.category(x).startswith("M")
                        for x in decomposed[1:])):
            return False  # 真带音标拉丁（é/ó/ñ 等合法正字法）
        return True  # ƥ/ø 等无分解拉丁扩展字母冒充枚举位
    if (0x2E80 <= o <= 0x31EF or 0x3400 <= o <= 0x9FFF
            or 0xA960 <= o <= 0xA97F or 0xAC00 <= o <= 0xD7AF
            or 0xF900 <= o <= 0xFAFF or o >= 0x20000):
        return False  # CJK/假名/谚文
    return True


# 脚本归属（邮箱意见P8/P9）：exact0 跨脚本守卫用。同文字多页
# （希腊 1F00/03xx、西里尔 04xx/05xx、阿拉伯 06xx/07xx）归同一
# 脚本不误伤真词。P8 未收录区段统一 "other" 单桶，other 内部
# 多脚本混写（Tagalog/Hanunoo/Buhid/Tagbanwa/Limbu 等）exact0
# 仍可绕（P9 改前亲测 +5）；P9 起 other 内按 Unicode 字符名
# 脚本词细分（见 _script_of），单脚本真词（含 Yi/Bamum 等跨页
# 大脚本）不误伤。
_SCRIPT_RANGES = (
    ("latinlike", ((0x00C0, 0x024F), (0x0250, 0x02FF),
                   (0x1D00, 0x1D7F), (0x1E00, 0x1EFF),
                   (0x2070, 0x209F), (0x2100, 0x214F),
                   (0xA720, 0xA7FF))),
    ("greek", ((0x0370, 0x03FF), (0x1F00, 0x1FFF))),
    ("cyrillic", ((0x0400, 0x052F), (0x1C80, 0x1C8F),
                  (0x2DE0, 0x2DFF), (0xA640, 0xA69F))),
    ("armenian", ((0x0530, 0x058F),)),
    ("hebrew", ((0x0590, 0x05FF),)),
    ("arabic", ((0x0600, 0x06FF), (0x0750, 0x077F),
                (0x08A0, 0x08FF), (0xFB50, 0xFDFF),
                (0xFE70, 0xFEFF))),
    ("syriac", ((0x0700, 0x074F),)),
    ("thaana", ((0x0780, 0x07BF),)),
    ("devanagari", ((0x0900, 0x097F), (0xA8E0, 0xA8FF))),
    ("bengali", ((0x0980, 0x09FF),)),
    ("gurmukhi", ((0x0A00, 0x0A7F),)),
    ("gujarati", ((0x0A80, 0x0AFF),)),
    ("oriya", ((0x0B00, 0x0B7F),)),
    ("tamil", ((0x0B80, 0x0BFF),)),
    ("telugu", ((0x0C00, 0x0C7F),)),
    ("kannada", ((0x0C80, 0x0CFF),)),
    ("malayalam", ((0x0D00, 0x0D7F),)),
    ("sinhala", ((0x0D80, 0x0DFF),)),
    ("thai", ((0x0E00, 0x0E7F),)),
    ("lao", ((0x0E80, 0x0EFF),)),
    ("tibetan", ((0x0F00, 0x0FFF),)),
    ("myanmar", ((0x1000, 0x109F),)),
    ("georgian", ((0x10A0, 0x10FF), (0x1C90, 0x1CBF),
                  (0x2D00, 0x2D2F))),
    ("hangul", ((0x1100, 0x11FF), (0x3130, 0x318F),
                (0xA960, 0xA97F), (0xAC00, 0xD7AF))),
    ("ethiopic", ((0x1200, 0x139F), (0x2D80, 0x2DDF),
                  (0xAB00, 0xAB2F))),
    ("cherokee", ((0x13A0, 0x13FF), (0xAB70, 0xABBF))),
    ("canadian", ((0x1400, 0x167F), (0x18B0, 0x18FF))),
    ("ogham", ((0x1680, 0x169F),)),
    ("runic", ((0x16A0, 0x16FF),)),
    ("khmer", ((0x1780, 0x17FF),)),
    ("mongolian", ((0x1800, 0x18AF),)),
    ("coptic", ((0x2C80, 0x2CFF),)),
    ("tifinagh", ((0x2D30, 0x2D7F),)),
    ("lisu", ((0xA4D0, 0xA4FF),)),
    ("vai", ((0xA500, 0xA63F),)),
)


# other 细分（P9）：字符名首词多为脚本名（TAGALOG/YI/CUNEIFORM
# LETTER...），同脚本跨页/跨区块同归一桶（按码位页细分会把
# Yi/Bamum/楔形等大脚本真词拆桶误拦，DeepSeek 低思考意见同
# 结论亲核采纳）；OLD/TAI/LINEAR/NEW/INSCRIPTIONAL 首词下有
# 多个脚本，取前两词（OLD ITALIC≠OLD HUNGARIAN、TAI LE≠
# TAI THAM、LINEAR A≠LINEAR B）；已收录脚本的扩展区块字符名
# 首词别名归回已收录脚本（ARABIC 扩展-B/HEBREW 呈现形/
# MYANMAR 扩展/MODIFIER LETTER CYRILLIC 等与主区块混写是真
# 词不误拦，改前亲测 Arabic/Myanmar 多区块同长撞枚举曾误拦
# 0 分）；LATIN/MODIFIER 归 latinlike，假名扩展/变体假名归
# kana。P10：MEROITIC 入前两词集（MEROITIC HIEROGLYPHIC≠
# MEROITIC CURSIVE，改前同首词混写 +5 绕过；单脚本真词同
# 桶不误伤）。无名字符（私用区 Co）P9 按 256 码位页细分，
# P10 细到 16 码位块（o>>4）：同页不同块混写判跨脚本；同
# 16 块内混写残余明标（PUA 无标准字形/脚本身份，已知字体
# 区段内同区混写与真 PUA 词不可区分）。
_SCRIPT_NAME_ALIAS = {name.upper(): name for name, _ in _SCRIPT_RANGES}
_SCRIPT_NAME_ALIAS.update({"LATIN": "latinlike", "MODIFIER": "latinlike",
                           "KATAKANA": "kana", "HIRAGANA": "kana",
                           "HENTAIGANA": "kana"})
_SCRIPT_NAME_TWO_WORD = ("OLD", "TAI", "LINEAR", "NEW", "INSCRIPTIONAL",
                         "MEROITIC")


def _script_of(c):
    o = ord(c)
    for name, ranges in _SCRIPT_RANGES:
        if any(lo <= o <= hi for lo, hi in ranges):
            return name
    import unicodedata
    tokens = unicodedata.name(c, "").split()
    if not tokens:
        return f"other:page-{o >> 4:x}"
    if (tokens[:2] == ["MODIFIER", "LETTER"] and len(tokens) > 2
            and tokens[2] in _SCRIPT_NAME_ALIAS):
        return _SCRIPT_NAME_ALIAS[tokens[2]]
    if tokens[0] in _SCRIPT_NAME_TWO_WORD and len(tokens) > 1:
        return "other:" + tokens[0] + " " + tokens[1]
    if tokens[0] in _SCRIPT_NAME_ALIAS:
        return _SCRIPT_NAME_ALIAS[tokens[0]]
    return "other:" + tokens[0]


# 逐位字形形近目标（P8）：由同形折叠表反推，字形形近哪个
# ASCII 字母（只认字形不认读音）。exact0 全位形近才算冒充
# （DeepSeek 低思考意见采纳：len-1 阈值对短枚举失真且拦真词，
# 改全位）；gate_violation/patrol_timeout 的 "_" 位无字形对应，
# 该位任意外来字母通配，其余位须全位形近。
_CONFUSABLE_TARGET = {chr(k): v.lower()
                      for k, v in _CONFUSABLES.items()}


def _matches_enum(normed, target):
    """枚举词近似匹配（邮箱意见P6/P7/P8）：精确相等，或同形字+带
    音标折叠后精确相等（ᴘʀᴏʙᴇ/probé/ргоье/ⲣⲅⲟⲃⲉ），或同长、
    差异位全为外来字母且（精确位 ≥1 的 ASCII 锚点——P7 由 P6 的
    ≥半数收紧，过半表外 prᏢᏢᏢ 不得绕；或精确位 0 但逐位字形
    全位形近目标字母（"_" 位通配）；或精确位 0 但跨脚本混写
    ≥2 脚本——рρσьε 西里尔+希腊、Ꮲробе 切罗基+西里尔，真词
    不跨脚本混写），或删去外来字母后精确相等（probeօ 尾随/
    夹入）。只用于 ASCII 锚定枚举字段（kind/probe 标记），自由
    文本不启用；原文不改、只判副本。P8 收窄 P7 全稀有区段
    一刀切：单脚本真外来词同长撞枚举（亚美尼亚 բարև/probe=
    այո、科普特 ⲁⲃⲅⲇⲉ、格鲁吉亚/加拿大音节/卢恩/傈僳真词、
    希腊多调 ἀγορά、пробе/нет/а×14）逐位不全形近且不跨脚本，
    不误罚；café/résumé 折叠后不命中枚举词，ASCII 拼写错误
    不触发。P9：other 桶内按字符名脚本词细分判跨脚本（单脚本
    真词含 Yi/Bamum 跨页不误伤，同脚本扩展区块别名归一），
    拉丁扩展/IPA 划线钩转位字形（ƥɼɵƀɇ/ƭɼʉɛ）同形表收口。
    P10：IPA 转位/钩集成组补表（þɹɔɓɘ/ʇɹʉɛ 收口），
    MEROITIC 前两词细分、PUA 细到 16 码位块。P11：æ/ß
    双义与连字/合字多读法折叠（þɹɔßɘ/þɹɔɓæ/ʏɘß/ʧɹʉɛ
    收口）、ʘ/ǀ/ǃ 字形折叠；同首词全量排查无新增两词组
    （HALFWIDTH/MATHEMATICAL/FULLWIDTH 已 NFKC 先行，
    其余多第二词组均为同脚本大小写/功能变体）。P12：
    常用划线集 łŧǥⱥⱦđĸ + ᴁ/ᴂ 双义 a/e + 小体大写
    转位集 ᴉᵽꝑ 等基字母明确者入表双端同步（改前占
    gate/patrol/probe/true 形近位 +5，łódź 等真词仍
    +5）；latinlike 表外其余 foreign 字母逐字审计未穷尽，
    残余明标。残余：
    无基字母字形符号集（ʔʕʖʬʭʡʢǂ、ǁ 单杠位）单脚本
    符号串不形似枚举词、与 IPA/Khoisan 真串不可区分，
    P15：P14 残余1 的 44 字收口（41 入表、ᵔ 经 NFKC 折 ᴖ
    覆盖、ẚ/ŀ 预映射+删展开尾符、双读法 ꭈꝡꭀꭡ 入多读
    法表，paral·lel/łódź 等真词仍 +5）；latinlike 表外
    foreign 逐字审计仍非穷尽，残余明标。
    P16：P15 残余1 的 18 字入表（双读法 ꭊ/ꭃ/ꭄ 入多读法
    表）+ 同长枚举按证据强度选（见 _enum_match_strength，
    patrol 形 ẚ/aʾ 回 -1、gate 形仍 -2）；latinlike 表外
    foreign 逐字审计仍非穷尽，残余明标。
    P17：P16 残余1 的 18 合字入表（16 字双读法入多读法表
    全读法登记、ꝝ/ᴩ 单读法，łódź/paral·lel 等真词仍
    +5）；latinlike 表外 foreign 逐字审计仍非穷尽，残余
    明标。
    P18：P17 残余1 纠正后 18 字入表（12 字合字/缩写多读
    法全读法登记、ꞌᴧᴨᴪᴫꭠ 单读法，ꝰ/ꭩ 经 NFKC 折
    ꝯ/ʍ 由合并读法关闭，łódź/paral·lel 等真词仍 +5）；
    latinlike 表外 foreign 逐字审计仍非穷尽，残余明标。
    P19：P18 残余1 的 18 字+Ʝ/ʝ 入表（合字/双义
    ꝱꝶꝣꭦꞲʝ 全读法登记、ᶞ/ᶲ/ᶴ 经 NFKC 折 ð/ɸ/ʃ
    由合并读法关闭，łódź/paral·lel 等真词仍 +5）；
    latinlike 表外 foreign 逐字审计仍非穷尽，残余明标。
    P20：P19 残余1 的 19 字收口（18 字入表、ꜥ/ᶋ/ꜿ
    双读法全读法登记、ŉ 预映射+删 ʼ 关闭，
    łódź/paral·lel 等真词仍 +5）；latinlike 表外
    foreign 逐字审计仍非穷尽，残余明标。
    P21：P20 残余1 第二读法 ꜧ=n/ꝙ=g/ꬵ=t 入多读法表
    exact0 关闭、残余2 表外 41 字中字形明确 23 字入表
    （ƛ/ǣ/ǽ/ꭥ 双读法全读法登记，łódź/paral·lel 等
    真词仍 +5）；无基字母符号集 ƾǂɂʔʕʖʡʢʭ/prime 半环
    集/ᴥ/ꞈ exact0 仍开明标，latinlike 表外 foreign
    逐字审计仍非穷尽，残余明标。
    P22：P21 刑部扩围 49 字（spacing modifier 16 字
    02C0/02C1/02C6–02D1/02EC/02EE、ⅎ、𐞀、Latin
    Extended-G 31 字）中字形明确 32 字入表（双读法/
    合字 10 字全读法登记，łódź/paral·lel 等真词仍
    +5）；spacing modifier 与 𝼎 倒喉塞无基字母集
    同口径明标不入 exact0 仍开。扫描口径：本批只
    处置刑部扩围清单 49 字（latinlike 八区段+AB30–
    AB6F+2C60–2C7F+10780–107BA+1DF00–1DF1E 扩围
    扫描 67 字中明标 18 字外 49 字），latinlike
    表外 foreign 逐字审计仍非穷尽，残余明标。
    P23：P22 刑部扩围 16 字中基字母形 7 字
    （ↄ、𝼥–𝼪）入表（ↄ 形近 ɔ 双读法 c/o、
    同 ꜿ 先例，余 6 hook 字单读法维持明标，
    łódź/paral·lel 等真词仍 +5）；tone
    modifier 9 字
    （U+A717–A71F）无基字母与 spacing modifier
    同口径明标不入 exact0 仍开。扫描口径扩至
    1DF2A/A717–A71F/2184（latinlike 八区段+
    AB30–AB6F+2C60–2C7F+10780–107BA+
    1DF00–1DF2A+A717–A71F+2184），latinlike
    表外 foreign 逐字审计仍非穷尽，残余明标。
    P24：latinlike 表外逐字审计扩围一档，全域
    亲算口径外未登记恰 40 字（modifier small
    33 字 1D9B–1DBF 未入表者+连字 7 字
    FB00–FB06，全 lower 不变/NFKC 变化，
    口径外 lower+NFKC 均不变者 0 字、口径内
    44 字无基字母集不变）逐字处置入表：33 字
    读法继承 NFKC 目标（ᶨ 继承 ʝ 双读法
    j/y 入多读法表），ᶿ 目标 θ 改前不在表、
    θ=o 单读法同入合并，连字只入展开读法
    ff/fi/fl/ffi/ffl/st/st（单字母分量不入，
    无枚举含该子串）；score 占位改前已由
    NFKC/跨脚本关，入表锁 direct fold 双端
    同口径，θεωρία/eﬀect/ﬁle 等真词仍 +5。
    扫描口径扩至 +1D80–1DBF+FB00–FB06；
    现行定义下 latinlike L 类口径外未登记
    归 0，他脚本/非 L 类/未来 Unicode 审计
    仍非穷尽，残余明标。
    P25：希腊基本区 0370–03FF 逐字审计扩围
    一档，全区 L 类 129 字已登记 32、未登记
    97 字中字形证据者 57 字入表（tonos/
    dialytika 变体随基字母、NFKC 符号变体
    继承目标、λ/φ/ψ/ζ/ς 与古体同形
    Ϝϝ/Ϳϳ/Ϙϙ/Ϸϸ/Ϻϻ 等，双读法
    λ/φ/ψ/ϕ/ϖ/ͻͼͽϽϾϿ 入多读法表），
    返工（刑部封驳）：大写 ΓΔΘΛΞΠΣΦΨΩ
    实 10 字（原误称 9、负例漏 Ξ）+Ώ+ϴ
    字形入表，字形≠小写读法者（ΣΞΔΩΏ
    及 ΜΝΗΉΥΎΫϒϓϔϹ）走 _PRE_NFKC
    预映射防 lower/NFKC 丢形，ΓΛΠΦΨΘϴ
    读法与小写一致 lower 真覆盖；返工后
    已登记 101、不入 28 字明标（heta/
    sampi/koppa 形、无基标记、δ/ξ、
    COPTIC 14 字不动）；改前 έ/ό/ϕ/ψ/λ
    与大写 ΣΞΔΩΏΜΥΎ 占位 exact0 全
    希腊串 +5 放行改后关锁，θεωρία/
    αθήνα/ψυχή/κόσμος 与大写 ΑΘΗΝΑ/
    ΕΛΛΑΔΑ 等真词仍 +5。扫描口径扩至
    0370–03FF，
    1F00–1FFF 希腊扩展/他脚本/非 L 类
    审计仍非穷尽，残余明标。
    私用区同 16 块混写仍可绕，明标另批。"""
    return _enum_match_strength(normed, target)[0] > 0


def _enum_match_strength(normed, target):
    """枚举匹配证据强度 (P16)：(tier, 形近一致位数, exact 位数)。

    tier 4 整串折叠/多读法精确命中，3 删外来字母后 ASCII 骨架
    精确，2 exact0 全位形近/跨脚本，1 exact>=1 启发式（同长、
    差异位全外来字母、至少一位 ASCII 锚点），0 不命中。命中
    集合与原 _matches_enum 布尔口径逐分支相同，只多记强度：
    同长两枚举（gate_violation/patrol_timeout 均 14 字）都命中
    时 score_one 按强度选，exact>=1 启发式不再因判定顺序把
    patrol 形串（ẚ/aʾ 预映射/删尾符成 ASCII a 锚点，折叠精确
    命中 patrol）误判 gate 罚重一档；同 tier 比形近一致位数
    （锚点+表外字时 patrol 形 13/14 对 gate 形 3/14），平局
    或弱证据取重罚 gate 不放行。只判副本，落盘值不改。"""
    best = (0, 0, 0)
    for cand in (normed, _fold_diacritics(normed)):
        if (cand == target or _fold_confusables(cand) == target
                or _fold_matches(cand, target)):
            return (4, len(target), len(target))
        if len(cand) == len(target) and all(
                a == b or _is_foreign_letter(a)
                for a, b in zip(cand, target)):
            exact = sum(1 for a, b in zip(cand, target) if a == b)
            consistent = sum(
                1 for a, b in zip(cand, target)
                if a == b or b == "_"
                or _CONFUSABLE_TARGET.get(a.lower()) == b
                or b in _CONFUSABLE_MULTI.get(a, ()))
            if exact >= 1:
                best = max(best, (1, consistent, exact))
            # exact0（P8）：逐位字形全位形近（"_" 通配）才拦，
            # 单脚本真外来词（բարև/ⲁⲃⲅⲇⲉ）不误拦
            elif all(b == "_" or _CONFUSABLE_TARGET.get(a.lower()) == b
                     for a, b in zip(cand, target)):
                best = max(best, (2, len(target), 0))
            # exact0 跨脚本混写（P8）：рρσьε/Ꮲробе 等真词不
            # 跨脚本；同文字多页（ἀγορά）归同一脚本不误伤
            elif len({_script_of(c) for c in cand}) >= 2:
                best = max(best, (2, consistent, 0))
        stripped = "".join(c for c in cand if not _is_foreign_letter(c))
        if stripped == target and len(stripped) < len(cand):
            best = max(best, (3, len(target), len(target)))
    return best

def score_one(r: dict, root: Path):
    """一条回执 → (points, reason, flags, event_key)。"""
    kind = r.get("kind", "receipt")
    # 归一化后判探针（刑部审条件1）：大小写/首尾空格、probe 标记
    # 写成 "true"/"yes"/1 等变体都排除，写法稍变不得绕过计分。
    def _norm(v):
        import unicodedata
        # 删隐形字符（P2 删全部 Cf，P3 补 Mn/Lo/So 默认可忽略集，
        # 见 _INVISIBLE_RANGES）+ 全部空白：夹在 kind/probe 里不得
        # 绕过判分；kind 是枚举词无合法内部空白，组合音标不删。
        # P15: ẚ/ŀ/Ŀ 先预映射再 NFKC (展开 aʾ/l· 入表无效),
        # 拼写形展开尾符 ʾ/· 删去 (aʾ/l· 占枚举位同关;
        # paral·lel 删 · 后不命中枚举, 真词仍 +5)。
        # P20: ŉ 先预映射 n, 拼写形 ʼn 展开符 ʼ 删去同关
        # (kʼicheʼ 等真词删 ʼ 后不命中枚举, 真词仍 +5)。
        # P25 返工: 大写希腊字形≠小写读法者 (ΣΞΔΩΏΜΝΗΉ
        # ΥΎΫϒϓϔϹ) 先预映射字形读法再 NFKC/lower,
        # 防 lower 丢形 (ργοβΣ/Υέφ 改前 +5); 真大写词
        # ΑΘΗΝΑ/ΕΛΛΑΔΑ 整串不命中枚举仍 +5。
        s = unicodedata.normalize("NFKC", _pre_nfkc(str(v)))
        s = s.replace("\u02be", "").replace("\u00b7", "").replace(
            "\u02bc", "")
        # 不在此折叠同形字（P6）：折叠会把外来字母变 ASCII 丢失
        # 近似守卫信息（probeօ→probeo 曾漏）；枚举判定走
        # _matches_enum 未折叠副本，折叠表与 dispatch 同口径保留。
        return "".join(
            c for c in _strip_invisible(s) if not c.isspace()).lower()
    kind_norm = _norm(kind) if kind is not None else ""
    probe_flag = r.get("probe")
    probe_marked = probe_flag is True or probe_flag == 1 and not isinstance(probe_flag, bool) or (
        isinstance(probe_flag, str)
        and (_norm(probe_flag) == "1"
             or _matches_enum(_norm(probe_flag), "true")
             or _matches_enum(_norm(probe_flag), "yes")))
    if _matches_enum(kind_norm, "probe") or kind_norm == "探针" or probe_marked:
        # 探针回执只证链路通，不算业务完成（邮箱意见P2 条目16 行为断言：
        # 此前 kind=probe+done+pass 实测得 +5，与「探针排除」口径不符）。
        return 0, "探针回执不计分", ["probe_excluded"], "receipt:probe"
    # 复核残余建议同修：gate_violation 同走归一化，空格/大写/Cf 不绕 -2。
    # P16: gate/patrol 同长 14 字, exact>=1 启发式对两枚举都会
    # 命中 (patrol 形 ẚ/aʾ 锚点改前先判 gate -2 罚重), 故按
    # 证据强度选枚举: patrol 强度更高 (折叠精确>启发式, 或同
    # tier 形近一致位数过半且更高) 才判 -1, 平局/弱证据取重
    # 罚 gate; 命中集合不变, 只定罚档, 落盘 kind 原文不改。
    gate_strength = _enum_match_strength(kind_norm, "gate_violation")
    patrol_strength = _enum_match_strength(kind_norm, "patrol_timeout")
    patrol_wins = patrol_strength > gate_strength and (
        patrol_strength[0] != gate_strength[0] or patrol_strength[1] >= 7)
    if gate_strength[0] and not patrol_wins:
        return -2, "派活闸门拦截：任务书违规退回，不得开跑", [], "gate_violation"
    if patrol_strength[0]:  # 同 gate 走归一化+近似守卫，同形字/空格/大写不绕 -1（P5/P6）
        return -1, "尚书巡检：超时无进展", ["timeout"], "patrol_timeout"
    result, review = r.get("result", ""), r.get("review", "")
    if result == "rejected":
        return -2, "门下封驳返工", [], "receipt:rejected"
    if result == "partial":
        return 1, "部分完成（如实报）", [], "receipt:partial"
    if result == "failed":
        return 0, "失败如实报：记录不罚", [], "receipt:failed"
    if result == "done":
        ev_ok, ev_checked = evidence_ok(r.get("evidence", []), root)
        if not ev_ok:
            return 1, "完成但证据不全", ["evidence_unverified"], "receipt:done:noevidence"
        if review == "pass":
            return 5, "完成·证据齐全·审查通过", [], "receipt:done:pass"
        if review == "conditional":
            return 4, "完成·证据齐全·审查有条件通过", [], "receipt:done:conditional"
        return 3, "完成·证据齐全·未经审查（不加审查分）", ["review_unrecorded"], "receipt:done:noreview"
    return 0, "result 无法识别，只记录不记分", ["result_unknown"], "receipt:unknown"


def entry_from(r: dict, rel: str, raw: bytes, root: Path):
    points, reason, flags, event = score_one(r, root)
    who = r.get("who") or r.get("seat") or r.get("owner") or "未署名"
    if event == "gate_violation":
        who = r.get("who") or r.get("seat") or "尚书"  # 派活是尚书/统筹的职责线
    entry = {
        "id": "rc-" + hashlib.sha256(rel.encode() + b"\0" + raw).hexdigest()[:16],
        "source": rel,
        "ts": str(r.get("at") or now_iso()),
        "kind": r.get("kind", "receipt"),
        "task_id": str(r.get("task_id", "")),
        "who": who,
        "seat": str(r.get("seat", who)),
        "route": str(r.get("route", "")),
        "level": str(r.get("level", "")),
        "result": r.get("result", ""),
        "review": r.get("review", ""),
        "points": points,
        "reason": reason,
        "rule": event,
        "flags": flags,
        "evidence": r.get("evidence", []),
        "errors": r.get("errors", []),
        "auto": True,
    }
    return entry


def build_ledger(receipts_dir: Path, root: Path, tasks=None, task_ledger_why=""):
    entries, skipped = [], []
    files = sorted(receipts_dir.glob("*")) if receipts_dir.is_dir() else []
    for p in files:
        if p.name.startswith(".") or p.suffix.lower() not in (".json", ".md"):
            continue
        try:
            raw = p.read_bytes()
        except OSError as e:
            skipped.append({"source": str(p.relative_to(receipts_dir)), "why": f"读取失败：{e}"})
            continue
        r, err = load_receipt(p)
        rel = "receipts/" + p.name
        if r is None:
            skipped.append({"source": rel, "why": err})
            continue
        entries.append(entry_from(r, rel, raw, root))
    entries.sort(key=lambda e: (e["ts"], e["id"]))
    # 一份回执当前只计一条分：同 source 后写替换先写（文件改了不重复入账）。
    by_source = {}
    for e in entries:
        by_source[e["source"]] = e
    entries = sorted(by_source.values(), key=lambda e: (e["ts"], e["id"]))
    totals = {}
    for e in entries:
        t = totals.setdefault(e["who"], {"who": e["who"], "points": 0, "entries": 0,
                                         "penalties": 0, "lastAt": ""})
        t["points"] += e["points"]
        t["entries"] += 1
        if e["points"] < 0:
            t["penalties"] += 1
        if e["ts"] > t["lastAt"]:
            t["lastAt"] = e["ts"]
    total_rows = sorted(totals.values(), key=lambda t: (-t["points"], t["who"]))
    # 双账本对账：记分条目与任务账本按 ledgerKey=task_id|seat 对齐（ledger_unify 唯一口径）
    rec = reconcile(entries, tasks)
    rec["taskLedgerWhy"] = task_ledger_why
    return {
        "schema": SCHEMA, "generatedAt": now_iso(),
        "source": str(receipts_dir),
        "rules": RULES,
        "counts": {"entries": len(entries), "skipped": len(skipped),
                   "penalties": sum(1 for e in entries if e["points"] < 0),
                   "reconciled": rec["matched"],
                   "unreconciledTasks": rec["unreconciledCount"]},
        "reconcile": rec,
        "entries": entries,
        "totals": total_rows,
        "skipped": skipped,
    }


def atomic_write_json(path: Path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def print_summary(doc, out_path):
    print(f"回执目录 {doc['source']}：入账 {doc['counts']['entries']} 条"
          f"（罚 {doc['counts']['penalties']}），跳过 {doc['counts']['skipped']}")
    for s in doc["skipped"]:
        print(f"  ⚠ 跳过 {s['source']}：{s['why']}")
    for t in doc["totals"]:
        print(f"  {t['who']:　<6} 总分 {t['points']:+d}（{t['entries']} 条，罚 {t['penalties']}）")
    for e in doc["entries"]:
        flag = f" [{'，'.join(e['flags'])}]" if e["flags"] else ""
        print(f"    {e['ts']} {e['who']} {e['points']:+d} {e['reason']}{flag} ← {e['source']}")
    print(f"账本：{out_path}")


def _selftest():
    ok = True
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        rd = root / "receipts"
        rd.mkdir()
        (root / "out").mkdir()
        (root / "out" / "路1.md").write_text("产物在", encoding="utf-8")
        (rd / "r1.json").write_text(json.dumps({
            "schema": RECEIPT_SCHEMA, "kind": "receipt", "task_id": "T1", "seat": "工部",
            "route": "路1", "level": "L1", "result": "done", "review": "pass",
            "evidence": ["out/路1.md"], "at": "2026-12-18T10:00:00+08:00"}, ensure_ascii=False),
            encoding="utf-8")
        (rd / "r2.md").write_text(
            "---\ntask_id: T1\nseat: 兵部\nresult: 完成\nreview: 通过\n"
            "evidence: out/没有这个文件.md\nat: 2026-12-18T11:00:00+08:00\n---\n正文。\n",
            encoding="utf-8")
        (rd / "gate-violation-1.json").write_text(json.dumps({
            "schema": RECEIPT_SCHEMA, "kind": "gate_violation", "task_id": "任务书.md",
            "who": "尚书", "errors": ["施工未分路"], "at": "2026-12-18T12:00:00+08:00"},
            ensure_ascii=False), encoding="utf-8")
        (rd / "坏文件.json").write_text("{not json", encoding="utf-8")
        doc = build_ledger(rd, root)
        e1 = next(e for e in doc["entries"] if e["source"] == "receipts/r1.json")
        e2 = next(e for e in doc["entries"] if e["source"] == "receipts/r2.md")
        e3 = next(e for e in doc["entries"] if e["kind"] == "gate_violation")
        checks = [
            ("完成+证据+审查通过=+5", e1["points"] == 5),
            ("证据缺失降级+1并标未验证", e2["points"] == 1 and "evidence_unverified" in e2["flags"]),
            ("闸门违规=-2记统筹", e3["points"] == -2 and e3["who"] == "尚书"),
            ("坏文件跳过不炸", any("坏文件" in s["source"] for s in doc["skipped"])),
            ("totals 汇总正确", {t["who"]: t["points"] for t in doc["totals"]}
             == {"工部": 5, "兵部": 1, "尚书": -2}),
        ]
        # 幂等：重跑同目录，条目 id 与总分完全一致。
        doc2 = build_ledger(rd, root)
        checks.append(("重跑幂等", json.dumps(doc2["totals"], sort_keys=True)
                       == json.dumps(doc["totals"], sort_keys=True)
                       and [e["id"] for e in doc2["entries"]] == [e["id"] for e in doc["entries"]]))
        # 回执更新后重记：同 source 替换旧条目，不双计。
        (rd / "r1.json").write_text(json.dumps({
            "schema": RECEIPT_SCHEMA, "kind": "receipt", "task_id": "T1", "seat": "工部",
            "result": "rejected", "review": "rejected", "evidence": ["out/路1.md"],
            "at": "2026-12-18T13:00:00+08:00"}, ensure_ascii=False), encoding="utf-8")
        doc3 = build_ledger(rd, root)
        src1 = [e for e in doc3["entries"] if e["source"] == "receipts/r1.json"]
        checks.append(("同回执只留当前分", len(src1) == 1 and src1[0]["points"] == -2))
        # 双账本对账：T1 completed 对齐、T9 无回执明列、查无任务打 flag
        tasks = {"T1": {"id": "T1", "owner": "工部", "state": "completed"},
                 "T9": {"id": "T9", "owner": "兵部", "state": "completed"}}
        doc4 = build_ledger(rd, root, tasks)
        checks.append(("对账匹配补taskState/owner", any(
            e["taskState"] == "completed" and e["owner"] == "工部"
            and e["ledgerKey"] == "T1|工部" for e in doc4["entries"])))
        checks.append(("终态无回执明列", doc4["reconcile"]["unreconciledCount"] == 1
                       and doc4["reconcile"]["unreconciledTasks"][0]["task_id"] == "T9"))
        doc5 = build_ledger(rd, root, {})
        checks.append(("查无任务打flag", any("task_not_in_ledger" in e["flags"]
                                            for e in doc5["entries"] if e["kind"] == "receipt")))
        doc6 = build_ledger(rd, root, None, "未配置")
        checks.append(("账本不可用明标不误报", doc6["reconcile"]["taskLedgerAvailable"] is False
                       and all("task_not_in_ledger" not in e["flags"] for e in doc6["entries"])))
        for name, good in checks:
            print(f"[自测] {name} → {'PASS' if good else 'FAIL'}")
            ok = ok and good
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="回执落盘自动记分")
    ap.add_argument("--receipts", default=str(RECEIPTS))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--root", default=str(BACKEND.parent),
                    help="证据存在性核对的根（默认仓库根）")
    ap.add_argument("--task-ledger", default=None,
                    help="任务账本 channel-tasks.json 路径（默认 env CHANNEL_TASKS_DB）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    tl_path = Path(args.task_ledger) if args.task_ledger else default_task_ledger_path()
    tasks, tl_why = load_tasks(tl_path)
    doc = build_ledger(Path(args.receipts), Path(args.root), tasks, tl_why)
    if args.dry_run:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    atomic_write_json(Path(args.out), doc)
    print_summary(doc, args.out)
    return 0 if doc["counts"]["entries"] > 0 or not doc["skipped"] else 1


if __name__ == "__main__":
    sys.exit(main())
