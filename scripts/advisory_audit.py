#!/usr/bin/env python3
"""advisory_audit.py — advisory-live.json 只读审计器（DeepSeek编码6）。

只读校验批5供给 backend/data/advisory-live.json：schema/advisory_only、
generatedAt 新鲜度、五段 ok/degraded/consistent 形状与矛盾（与批5
advisory_live._check_section 同口径：合法形仅 (ok,¬degraded,*)、
(¬ok,degraded,null)、(¬ok,¬degraded,null)）、顶层 state/degraded/
reasons 与段汇总一致性、剥离检查（本机绝对路径/任务指纹样式不得
出现在供给面）。永不写文件、永不改任何判定，只输出 JSON 摘要。

分类口径：
- missing：文件不存在；invalid：坏 JSON/非对象/schema 错/
  advisory_only 非 true/generatedAt 缺失·不可解析·无时区·未来
  超 60 秒容差/段缺失或形状类型坏/顶层字段类型坏。exit 2。
- stale：age > --max-age-sec（默认 300）；degraded：任一段
  degraded、consistent=false、段矛盾、state 与段汇总不一致、
  剥离命中。exit 1。stale 与 degraded 并存时 state=stale，
  warnings 与 degraded 字段照实并列，不互相遮蔽；invalid 优先
  于 stale（形状都不可信时不谈新鲜度）。
- ok：以上皆无，exit 0。ok=false/degraded=false/consistent=null
  是批5合法「不适用」形，只计数不报警；consistent=null 表示
  未核成/不直比，不计一致也不计不一致。
用法错（--now 不可解析/无时区、--max-age-sec 非有限正数含
nan/inf）exit 2；audit() 直调同守，state=invalid 不报 ok。
"""
import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCHEMA = "advisory-live/v1"
SECTIONS = ("deepseek_reserve", "isolated_queue_plan",
            "deepseek_freshness", "deepseek_dedup",
            "isolated_health_summary")
FUTURE_TOLERANCE_SEC = 60
# 剥离检查：供给面不得带本机绝对路径与任务指纹/任务 id 样式。
# ranked_top_count / duplicate_fingerprint_count 等计数键合法，
# 只拦精确键名，不拦 *_count。
_FORBIDDEN_KEYS = {"ranked_top", "duplicate_fingerprints",
                   "fingerprint", "fingerprints", "sha256"}
_LEAK_PATTERNS = (
    ("本机绝对路径", re.compile(
        r"(?<![\w:/.-])/(?:home|Users|tmp|opt|var|etc|root|mnt|private)/")),
    # 冒号紧贴形 note:/home/x（刑部非阻断观察）：冒号前非 / 且冒号后
    # 紧跟 /(home|…)/ 才命中；https://a/home/page 冒号后是 // 不命中。
    ("本机绝对路径", re.compile(
        r"(?<!/):/(?:home|Users|tmp|opt|var|etc|root|mnt|private)/")),
    ("本机绝对路径", re.compile(r"(?<![\w])~/")),
    ("本机绝对路径", re.compile(r"\b[A-Za-z]:\\")),
    ("本机绝对路径", re.compile(r"file://")),
    ("指纹样式", re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{40,}"
                            r"(?![0-9a-fA-F])")),
    ("任务id样式", re.compile(r"\bAUTO-[\w][\w-]*")),
)


def _parse_ts(value):
    """ISO8601 解析（含 Z）；无时区/不可解析返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _safe_key(k):
    """位置拼接用键名：键本身命中泄漏样式时用固定占位，防键原文
    借嵌套命中位置回显（路径键/AUTO-id 键/指纹键形）。逐层拼接
    前都过此函数，祖先 where 因此恒不带未剥离键原文。禁键名
    （sha256 等）本身不是泄漏样式，照常拼、照常点名。"""
    if isinstance(k, str) and any(pat.search(k)
                                  for _, pat in _LEAK_PATTERNS):
        return "<键已剥离>"
    return k


def _find_leaks(obj, where="$"):
    """递归剥离检查，返回命中描述列表（只报位置与类型，不回显原文）。"""
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _FORBIDDEN_KEYS:
                hits.append(f"{where}.{_safe_key(k)} 含未剥离键 {k}")
            hits += _find_leaks(k, where)
            hits += _find_leaks(v, f"{where}.{_safe_key(k)}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits += _find_leaks(v, f"{where}[{i}]")
    elif isinstance(obj, str):
        for label, pat in _LEAK_PATTERNS:
            if pat.search(obj):
                hits.append(f"{where} 含{label}")
    return hits


def _section_contradiction(name, s):
    """批5三态矛盾口径；调用前已验 ok/degraded 布尔、consistent 三态。"""
    if s["ok"] and s["degraded"]:
        return f"{name} ok 与 degraded 同真自相矛盾"
    if not s["ok"] and s.get("consistent") is not None:
        return (f"{name} ok=false 却 consistent="
                f"{str(s['consistent']).lower()} 自相矛盾")
    return None


_MAX_AGE_SEC_CAP = 10 ** 12  # 与 succession_probe age 上界同口径


def _valid_max_age_sec(x):
    """新鲜度上限须有限正数：nan 比较恒假、inf 永不过期，只判 <=0
    会漏过两者把 stale 供给报 ok（假绿，与 succession_probe 同型）。
    bool 不算数值，字符串等非数值一并拒。界限前置短路（编码8
    返工同型全量自查）：x=10**400 时 isfinite 抛 OverflowError
    使 audit() 直调崩；先判 0<x<=1e12 再 isfinite，nan/inf/
    超大 int 均挡住转 invalid 不假绿。"""
    return type(x) in (int, float) and 0 < x <= _MAX_AGE_SEC_CAP \
        and math.isfinite(x)


def audit(path, max_age_sec=300, now=None):
    """只读审计，返回 (摘要 dict, exit 码)。永不写文件。"""
    now = now or datetime.now(timezone.utc)
    summary = {
        "schema": "advisory-audit/v1",
        "file": Path(path).name,
        "state": "invalid",
        "age_sec": None,
        "max_age_sec": max_age_sec,
        "generatedAt": None,
        "degraded": None,
        "stale": False,
        "sections": {"total": len(SECTIONS), "present": 0, "ok": 0,
                     "degraded": 0, "consistent_true": 0,
                     "consistent_false": 0, "consistent_null": 0,
                     "contradictions": 0},
        "warnings": [],
    }
    warn = summary["warnings"].append
    if not _valid_max_age_sec(max_age_sec):
        # 直调入口守法：非有限/非正/非数值按用法错口径 invalid
        # exit2，不进新鲜度判定绝不报 ok；回显置 null 防 nan/inf
        # 原值进 json.dumps 产非法 JSON，原值不回显。
        summary["max_age_sec"] = None
        warn("max-age-sec 不是有限正数"
             f"（{type(max_age_sec).__name__}，原值不回显）；审计未做")
        return summary, 2
    p = Path(path)
    if not p.is_file():
        summary["state"] = "missing"
        warn(f"供给文件不存在：{p.name}（snapshot_loop 未供给或已停）")
        return summary, 2
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
        warn(f"供给文件读不出合法 JSON：{type(e).__name__}")
        return summary, 2
    if not isinstance(doc, dict):
        warn("供给文件不是 JSON 对象")
        return summary, 2

    invalid = []
    inconsistent = []
    if doc.get("schema") != SCHEMA:
        invalid.append(f"schema 不是 {SCHEMA}（原值不回显）")
    if doc.get("advisory_only") is not True:
        invalid.append("advisory_only 不是 true（附加核对口径被改）")
    gen_raw = doc.get("generatedAt")
    gen = _parse_ts(gen_raw)
    # 只回显可解析时间戳；坏值可能带路径等原文，一律不回显。
    summary["generatedAt"] = gen_raw if gen is not None else None
    age = None
    if gen is None:
        invalid.append("generatedAt 缺失/不可解析/无时区")
    else:
        age = (now - gen).total_seconds()
        summary["age_sec"] = round(age, 3)
        if age < -FUTURE_TOLERANCE_SEC:
            invalid.append(
                f"generatedAt 在未来 {-age:.0f} 秒"
                f"（超 {FUTURE_TOLERANCE_SEC} 秒容差，时钟或供给不可信）")
        elif age > max_age_sec:
            summary["stale"] = True
    if type(doc.get("degraded")) is not bool:
        invalid.append("顶层 degraded 不是布尔")
    if doc.get("state") not in ("ok", "degraded"):
        invalid.append("顶层 state 不是 ok/degraded（原值不回显）")
    reasons = doc.get("reasons")
    if not isinstance(reasons, list) \
            or not all(isinstance(r, str) for r in reasons):
        invalid.append("顶层 reasons 不是字符串数组")
        reasons = []
    for opt in ("authoritative", "sources"):
        if opt in doc and doc[opt] is not None \
                and not isinstance(doc[opt], dict):
            invalid.append(f"顶层 {opt} 不是对象/null")

    counts = summary["sections"]
    any_degraded = False
    shape_ok = True
    for name in SECTIONS:
        s = doc.get(name)
        if not isinstance(s, dict):
            invalid.append(f"段 {name} 缺失或不是对象")
            shape_ok = False
            continue
        counts["present"] += 1
        if s.get("advisory_only") is not True \
                or type(s.get("ok")) is not bool \
                or type(s.get("degraded")) is not bool:
            invalid.append(f"段 {name} 缺 advisory_only/ok/degraded 布尔")
            shape_ok = False
            continue
        consistent = s.get("consistent", None)
        if consistent is not None and type(consistent) is not bool:
            invalid.append(f"段 {name} consistent 不是 true/false/null")
            shape_ok = False
            continue
        if not isinstance(s.get("warning", ""), str):
            invalid.append(f"段 {name} warning 不是字符串")
            shape_ok = False
            continue
        counts["ok"] += bool(s["ok"])
        counts["degraded"] += bool(s["degraded"])
        counts["consistent_" + ("null" if consistent is None
                                 else str(consistent).lower())] += 1
        any_degraded = any_degraded or s["degraded"]
        contra = _section_contradiction(name, s)
        if contra:
            counts["contradictions"] += 1
            inconsistent.append(contra)
        elif s["degraded"]:
            inconsistent.append(
                f"段 {name} degraded（warning 见供给原文，不回显）")
        elif consistent is False:
            inconsistent.append(
                f"段 {name} consistent=false（与权威不一致，"
                "以既有判定为准）")

    if shape_ok:
        summary["degraded"] = any_degraded
        expected_state = "degraded" if any_degraded else "ok"
        if type(doc.get("degraded")) is bool \
                and doc["degraded"] is not any_degraded:
            inconsistent.append(
                f"顶层 degraded={str(doc['degraded']).lower()} 与段汇总"
                f" degraded={str(any_degraded).lower()} 不一致")
        if doc.get("state") in ("ok", "degraded") \
                and doc["state"] != expected_state:
            inconsistent.append(
                f"顶层 state={doc['state']} 与段汇总应为 "
                f"{expected_state} 不一致")
        if any_degraded and not reasons:
            inconsistent.append("段有 degraded 但顶层 reasons 为空")
        if not any_degraded and reasons:
            inconsistent.append("段无 degraded 但顶层 reasons 非空")

    for hit in _find_leaks(doc):
        inconsistent.append(f"剥离检查命中：{hit}")

    if invalid:
        summary["state"] = "invalid"
        summary["warnings"] = invalid + inconsistent
        if summary["stale"]:
            summary["warnings"].append(
                f"供给已过期 age={age:.0f}s > {max_age_sec}s")
        return summary, 2
    summary["warnings"] = inconsistent
    if summary["stale"]:
        summary["state"] = "stale"
        summary["warnings"].append(
            f"供给已过期 age={age:.0f}s > {max_age_sec}s"
            "（snapshot_loop 常驻未重启或供给停更）")
        return summary, 1
    if inconsistent:
        summary["state"] = "degraded"
        return summary, 1
    summary["state"] = "ok"
    return summary, 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="advisory-live.json 只读审计（永不写文件/改判定）")
    ap.add_argument("--file", default=str(
        REPO / "backend" / "data" / "advisory-live.json"),
        help="供给文件（默认 backend/data/advisory-live.json）")
    ap.add_argument("--max-age-sec", type=float, default=300,
                    help="新鲜度上限秒（默认 300）")
    ap.add_argument("--now", default=None,
                    help="注入判定时刻 ISO8601 带时区（单测/复演用）")
    args = ap.parse_args(argv)
    if not _valid_max_age_sec(args.max_age_sec):
        ap.error("--max-age-sec 必须为有限正数"
                 "（nan/inf/-inf/<=0 均用法错）")
    now = None
    if args.now is not None:
        now = _parse_ts(args.now)
        if now is None:
            ap.error("--now 不可解析或无时区")
    summary, rc = audit(args.file, args.max_age_sec, now)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
