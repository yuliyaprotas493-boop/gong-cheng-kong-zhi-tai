#!/usr/bin/env python3
"""Free OpenCode dispatch; shared pools cool down before further assignment.

A limit observed during an Agent run does not prove that no tools ran. Only
explicitly retry_safe tasks may be replayed on a different authorized pool.
All other failed runs retain their result for inspection/checkpoint recovery.
No paid fallback or cross-platform execution is implied by this module.
"""
import json
import subprocess
import sys
import time
import pathlib
import concurrent.futures
import datetime
import os as _os
import fcntl
import tempfile
from collections import deque

HERE = pathlib.Path(__file__).parent
BIN = str(pathlib.Path.home() / ".opencode/bin/opencode")
ZERO_RETENTION = {"deepseek-v4.1-flash-free", "hy4-flash-free", "mimo-v2.6-flash-free"}
OWN_BUCKET = set(filter(None, _os.environ.get("DISPATCH_OWN_BUCKET", "").split(",")))
EXCLUDE = set(filter(None, _os.environ.get("DISPATCH_EXCLUDE", "").split(",")))
MAX_CONC, STAGGER = 3, 0.5


def free_models():
    p = subprocess.run(["curl", "-fsS", "-m", "20", "https://opencode.ai/zen/v1/models"],
                       capture_output=True, text=True, check=True)
    ids = [m["id"] for m in json.loads(p.stdout)["data"]]
    return list(dict.fromkeys(i for i in ids if isinstance(i, str) and i.endswith("-free") and i not in EXCLUDE))


def bucket(m):
    return m if m in OWN_BUCKET else "shared"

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


def load_state():
    p = HERE / "state.json"
    return json.loads(p.read_text()) if p.exists() else {"parked": {}, "usage": {}}


def atomic_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with _os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=1)
            out.flush()
            _os.fsync(out.fileno())
        _os.replace(tmp, path)
    finally:
        if _os.path.exists(tmp):
            _os.unlink(tmp)


def save_state(s):
    atomic_json(HERE / "state.json", s)


def pick(models, state, sensitive, excluded_pools=()):
    now = time.time()
    pool = [m for m in models if bucket(m) not in excluded_pools and state["parked"].get(bucket(m), 0) <= now]
    if sensitive:
        pool = [m for m in pool if m in ZERO_RETENTION]
    pool.sort(key=lambda m: (0 if m in OWN_BUCKET else 1, state["usage"].get(bucket(m), 0)))
    return pool[0] if pool else None


def run_one(task, model):
    t0 = time.time()
    try:
        p = subprocess.run([BIN, "run", "-m", f"opencode/{model}", task["prompt"]],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        # 空判在完整输出上做（刑部审条件2）：先 strip 判空再截断，
        # 真内容 + 长尾随空格不得被截断尾巴误判 empty；截断只管 tail。
        full = ((p.stdout or "") + (p.stderr or "")).strip()
        out = full[-4000:]
        # 空 content 不算完成（邮箱意见P2 条目22）：rc=0 但无任何输出
        # 记失败不崩，tail 明标原因，账本照常落一条。
        # Only classify a failed CLI invocation as quota-limited. Successful
        # model text may itself contain a discussion of HTTP 429.
        limited = p.returncode != 0 and ("429" in p.stderr or "FreeUsageLimit" in out or "FreeTierError" in out)
        # 删隐形字符再判空（P2 删全部 Cf，P3 补 Mn/Lo/So 默认可
        # 忽略集，同 score_ledger._norm 口径）：纯 U+3164/FE0F/2800
        # 等输出同样是 empty 失败；只动判空副本，tail 原文不改。
        empty = not _strip_invisible(_fold_diacritics(_fold_confusables(_pre_nfkc(full)))).strip()  # P5/P7 同口径折叠副本，原文 tail 不改
        return {"id": task["id"], "model": model, "bucket": bucket(model),
                "ok": p.returncode == 0 and not limited and not empty,
                "limited": limited, "secs": round(time.time() - t0, 1),
                "tail": "empty content: 模型无输出，记失败" if empty else out[-800:]}
    except Exception as e:
        return {"id": task["id"], "model": model, "bucket": bucket(model), "ok": False,
                "limited": False, "secs": round(time.time() - t0, 1), "tail": str(e)[:300]}


def next_reset():
    # Conservative historical default for this adapter only. Actual reset time
    # must be supplied by an authoritative provider adapter when available.
    return (datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            + datetime.timedelta(days=1)).timestamp()


def dispatch_batch(tasks, models, state, runner=run_one, persist=save_state, stagger=STAGGER, record=lambda result: None):
    """Bounded feedback-driven scheduling. At most one in-flight call per pool.

    Retain original result order and every attempt. Reserve/persist a slot
    before launch; park a limited pool before submitting more work. A task
    without an eligible pool remains explicitly resource-waiting.
    """
    if not isinstance(tasks, list) or any(not isinstance(t, dict) or not isinstance(t.get("id"), str)
            or not t["id"] or not isinstance(t.get("prompt"), str)
            or not _strip_invisible(_fold_diacritics(_fold_confusables(_pre_nfkc(t["prompt"])))).strip() for t in tasks):
        raise ValueError("tasks require nonempty string id and nonempty string prompt")
    if len({t["id"] for t in tasks}) != len(tasks):
        raise ValueError("duplicate task ID in batch")
    waiting = deque(range(len(tasks)))
    histories = [[] for _ in tasks]
    final = [None for _ in tasks]
    active = {}
    with concurrent.futures.ThreadPoolExecutor(MAX_CONC) as ex:
        while waiting or active:
            busy = {p for _, p in active.values()}
            for _ in range(len(waiting)):
                if len(active) >= MAX_CONC:
                    break
                i = waiting.popleft()
                t = tasks[i]
                tried = {r["bucket"] for r in histories[i]}
                m = pick(models, state, t.get("sensitive", False), tried | busy)
                if not m:
                    if pick(models, state, t.get("sensitive", False), tried):
                        waiting.append(i)
                    else:
                        final[i] = {"id": t["id"], "ok": False, "limited": bool(histories[i]),
                                    "state": "resource_waiting", "tail": "没有符合授权与额度条件的免费资源，等待恢复或其他平台接续",
                                    "attempts": histories[i]}
                    continue
                p = bucket(m)
                state["usage"][p] = state["usage"].get(p, 0) + 1
                persist(state)
                active[ex.submit(runner, t, m)] = (i, p)
                busy.add(p)
                if stagger:
                    time.sleep(stagger)
            if not active:
                continue
            done, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
            for f in done:
                i, p = active.pop(f)
                t = tasks[i]
                try:
                    result = f.result()
                except Exception as exc:
                    result = {"id": t["id"], "ok": False, "limited": False, "tail": str(exc)[:300]}
                result = {**result, "bucket": p}
                histories[i].append(result)
                record(result)
                if result.get("limited"):
                    state["parked"][p] = max(state["parked"].get(p, 0), next_reset())
                    persist(state)
                    if t.get("retry_safe") is True:
                        waiting.append(i)
                        continue
                final[i] = {**result, "state": "completed" if result.get("ok") else "needs_review",
                            "attempts": histories[i]}
    return final


def main():
    # One scheduler instance per local shared quota state; serialize competing
    # invocations to avoid lost cooldowns and oversubscription across processes.
    with open(HERE / ".dispatch.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        s = load_state()
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        if s.get("day") != today:
            s = {"day": today, "parked": s.get("parked", {}), "usage": {}}
        models = free_models()
        if sys.argv[1:2] == ["status"]:
            print(json.dumps({"free_models": models, "max_conc": MAX_CONC,
                              "parked": s["parked"], "usage_today": s["usage"],
                              "channels_file": "channels.json"}, ensure_ascii=False, indent=1))
            return
        tasks = json.loads(pathlib.Path(sys.argv[2]).read_text())
        with open(HERE / "ledger.jsonl", "a", encoding="utf-8") as fh:
            def record(result):
                fh.write(json.dumps({**result, "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}, ensure_ascii=False) + "\n")
                fh.flush()
                _os.fsync(fh.fileno())
            results = dispatch_batch(tasks, models, s, record=record)
        save_state(s)
        atomic_json(HERE / "status.json", {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "free_models": models, "results": results, "usage_today": s["usage"], "parked": s["parked"]})
        print(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
