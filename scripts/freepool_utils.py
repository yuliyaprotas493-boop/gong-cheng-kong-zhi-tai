"""免费池工具库（免费池8八函数全接生产调用方，待刑部审）。

来源批次：免费池1-5终版已采七函数机械组装 + 免费池6路B新增 safe_text（2026-12-19）。
函数体由脚本按 AST 行段逐字抽取、不人工改函数体；逐字自证见
workspace/frontend-20261218/免费池6-真派/verbatim-proof.json。
scripts/patrol_summary_verify.py 首接三函数
safe_text/truncate_text/fmt_bytes（免费池7，刑部复核pass）；
scripts/supervisor_liveness.py CLI --json 附加 display 字段接余
五函数 clamp_percent/fmt_dur/pct_text/clamp_int/mask_middle
（免费池8，2026-12-19，待刑部审；判定完成后 lazy import 计算，
不回喂判定/exit/账本语义）。
免费池14返工（刑部conditional条件1）：fmt_dur/fmt_bytes 对格式化位数超
Python int→str 上限而原本抛 ValueError 的超大输入统一回「未知」哨兵；
仅异常收口，不改变任何现行可正常输出的结果（含超长展示串原样保留）。
"""
import math
from decimal import Decimal
from fractions import Fraction
from math import isfinite

__all__ = [
    "clamp_percent",
    "fmt_dur",
    "pct_text",
    "fmt_bytes",
    "clamp_int",
    "truncate_text",
    "mask_middle",
    "safe_text",  # 免费池6路B本批新增
]

# --- clamp_percent：来源 免费池1路A（frontend-20261218/免费池1-真测/laneA_clamp_percent.py）---
def clamp_percent(s):
    if s is None or isinstance(s, bool):
        return None
    if isinstance(s, (int, float)):
        v = s
    elif isinstance(s, str):
        t = s.strip()
        if t.endswith('%'):
            t = t[:-1].strip()
        if not t:
            return None
        try:
            v = float(t)
        except ValueError:
            return None
    else:
        return None
    if v != v or v in (float('inf'), float('-inf')):
        return None
    return max(0, min(100, int(v)))


# --- fmt_dur：来源 免费池2路A修边角版（frontend-20261218/免费池2-真测/laneA_fmt_dur.py）---
def fmt_dur(sec):
    if isinstance(sec, bool) or not isinstance(sec, (int, float, Decimal, Fraction)):
        return "未知"
    if isinstance(sec, float) and not isfinite(sec):
        return "未知"
    if isinstance(sec, Decimal) and not sec.is_finite():
        return "未知"
    if sec < 0:
        return "未知"
    try:
        total = int(sec)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        if h: return f"{h}h{m:02d}m{s:02d}s"
        if m: return f"{m}m{s:02d}s"
        return f"{s}s"
    except ValueError:
        # 超大 int/Decimal/Fraction 格式化撞 int→str 位数上限：回哨兵不抛错
        return "未知"


# --- pct_text：来源 免费池3 laneA2（frontend-20261218/免费池3-真派/laneA2_pct_text.py）---
def pct_text(x):
    if x is None or isinstance(x, bool):
        return '未知'
    if isinstance(x, int):
        v = x
    elif isinstance(x, float):
        if not math.isfinite(x):
            return '未知'
        v = x
    else:
        return '未知'
    if v < 0:
        v = 0
    elif v > 100:
        v = 100
    return f'{math.floor(v + 0.5)}%'


# --- fmt_bytes：来源 免费池4 laneA升档版（frontend-20261218/免费池4-真派/laneA_fmt_bytes.py）---
def fmt_bytes(n):
    if n is None or isinstance(n, bool) or not isinstance(n, (int, float)):
        return '未知'
    if isinstance(n, float) and (n != n or n in (float('inf'), float('-inf'))):
        return '未知'
    if n < 0:
        return '未知'
    try:
        return _fmt_bytes_checked(n)
    except ValueError:
        # 超大 int 格式化撞 int→str 位数上限：回哨兵不抛错
        return '未知'


def _fmt_bytes_checked(n):
    units = ['B', 'KB', 'MB', 'GB', 'TB']
    if isinstance(n, int):
        if n < 1024:
            return f'{n}B'
        i, base = 1, 1024
        while i < 4 and n >= base * 1024:
            i, base = i + 1, base * 1024
        tenths = (20 * n + base) // (2 * base)
        while i < 4 and tenths >= 10240:
            i, base = i + 1, base * 1024
            tenths = (20 * n + base) // (2 * base)
        return f'{tenths // 10}.{tenths % 10}{units[i]}'
    i, base = 0, 1.0
    while i < 4 and n >= base * 1024:
        i, base = i + 1, base * 1024
    tenths = int(n / base * 10 + 0.5) if i else int(n + 0.5)
    if i == 0 and tenths >= 1024:
        i, base = 1, 1024.0
        tenths = int(n / base * 10 + 0.5)
    while i and i < 4 and tenths >= 10240:
        i, base = i + 1, base * 1024
        tenths = int(n / base * 10 + 0.5)
    return f'{tenths}B' if i == 0 else f'{tenths // 10}.{tenths % 10}{units[i]}'


# --- clamp_int：来源 免费池4 laneB（frontend-20261218/免费池4-真派/laneB_clamp_int.py）---
def clamp_int(value, lo, hi):
    if isinstance(lo, bool) or not isinstance(lo, int):
        return None
    if isinstance(hi, bool) or not isinstance(hi, int):
        return None
    if lo > hi:
        return None
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int):
        return lo if value < lo else hi if value > hi else value
    if not math.isfinite(value):
        return None
    if value < lo:
        return lo
    if value > hi:
        return hi
    return int(value)


# --- truncate_text：来源 免费池5 laneA（frontend-20261218/免费池5-真派/laneA_truncate_text.py）---
def truncate_text(text, max_len):
    if not isinstance(text, str):
        return ''
    if isinstance(max_len, bool) or not isinstance(max_len, int) or max_len <= 0:
        return ''
    if len(text) <= max_len:
        return text
    if max_len == 1:
        return '…'
    return text[:max_len - 1] + '…'


# --- mask_middle：来源 免费池5 laneB（frontend-20261218/免费池5-真派/laneB_mask_middle.py）---
def mask_middle(text, keep=2):
    if not isinstance(text, str) or text == '':
        return ''
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
        return '***'
    if keep == 0:
        return '***'
    if len(text) <= 2 * keep:
        return '***'
    return text[:keep] + '***' + text[-keep:]


# --- safe_text：来源 免费池6路B本批新增（opencode/hy4-flash-free，亲测采）---
def safe_text(value, default=""):
    if not isinstance(default, str):
        default = ""
    if isinstance(value, str):
        return value
    return default
