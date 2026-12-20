#!/usr/bin/env python3
"""learning_loop 减法进化闸门（借 GEPA/Hermes，2026-12-20 汲取亲审）。

进化只做加法=越进化越臃肿。新规则/技能迭代准入须同时过:
1. 留出集对照: holdout 用例上新版通过率 >= 旧版(不退步);
2. 长度/token 预算: 新版字符数 <= 旧版 * (1+MAX_GROWTH), 且
   若变长必须换来通过率显著提升(>=MIN_GAIN), 否则拒;
3. 等效必减法: 通过率持平时只许变短或等长, 不许纯加条款。
输入 JSON: {old:{text,holdout_pass,holdout_total},
            new:{text,holdout_pass,holdout_total}}
输出判定 JSON, exit 0 准入 / 1 拒绝。
"""
import argparse
import json
import sys

MAX_GROWTH = 0.10     # 单次迭代长度最多涨 10%
MIN_GAIN = 0.05       # 变长须换来留出集通过率 +5pt


def _rate(d):
    total = int(d.get("holdout_total") or 0)
    return (int(d.get("holdout_pass") or 0) / total) if total else None


def judge(old: dict, new: dict) -> dict:
    ro, rn = _rate(old), _rate(new)
    lo, ln = len(old.get("text", "")), len(new.get("text", ""))
    out = {"old_rate": ro, "new_rate": rn, "old_chars": lo,
           "new_chars": ln, "old_tokens_est": lo // 4,
           "new_tokens_est": ln // 4, "reasons": []}
    # 输入校验 (Pareto 取优): 越界/样本不足/安全退步一律拒
    for d in (old, new):
        hp, ht = d.get("holdout_pass"), d.get("holdout_total")
        if hp is not None and ht is not None and not (0 <= hp <= ht):
            out["reasons"].append("invalid-holdout: pass 越界")
        if ht is not None and ht < 5:
            out["reasons"].append("insufficient-holdout: 须>=5")
    if int(new.get("safety_violations") or 0) > 0:
        out["reasons"].append("safety-regression")
    if ro is None or rn is None:
        out["reasons"].append("holdout-missing: 无留出集对照不准入")
    elif rn < ro:
        out["reasons"].append(f"holdout-regression: {rn:.2f}<{ro:.2f}")
    if lo and ln > lo * (1 + MAX_GROWTH):
        out["reasons"].append(
            f"length-budget: {ln}>{lo}*(1+{MAX_GROWTH})")
    elif ln > lo and (rn is None or ro is None or rn - ro < MIN_GAIN):
        out["reasons"].append(
            "growth-without-gain: 变长未换来留出集显著提升")
    out["admit"] = not out["reasons"]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("spec", help="JSON 文件路径, - 读 stdin")
    a = ap.parse_args(argv)
    raw = sys.stdin.read() if a.spec == "-" else \
        open(a.spec, encoding="utf-8").read()
    spec = json.loads(raw)
    out = judge(spec["old"], spec["new"])
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["admit"] else 1


if __name__ == "__main__":
    sys.exit(main())
