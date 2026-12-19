#!/usr/bin/env python3
"""artifact_policy Rust 单判定全量矩阵对照 (加速并行路2-A, 刑部条件1入仓)。

锚点: 冻结码点白名单 shared/orca-artifact-word-ranges.json
(Python 3.12 re \\w / Unicode 15.0 一次冻结, 748 区间 / 137936
码点, 高端审查 F4)。Rust include_str! 内嵌、Python 读同一文件,
两侧均不依赖运行时 Unicode 分类, 本脚本在任意 Python/Rust 版本
应 exit 0, 不再要求运行环境与锚点版本一致; 改表须同步两侧计数/
sha 锚并重跑全量。CI 跑 --quick 抽样档作漂移守卫。

用法:
  python3 scripts/matrix-artifact-policy.py           # 全量 (~44s)
  python3 scripts/matrix-artifact-policy.py --quick   # 抽样 (CI 守卫)
前置: 先 cargo build --release --manifest-path backend/core-rust/Cargo.toml
(或 CONSOLE_CORE_BIN 指向已构建的 console-core)。

对照面:
 A 策略校验: 组合枚举 attachment/preview 集合与变异 (缺/多键、非对象、
   空/重复/大写/超长/非字符串元素含有限 float、必需格式缺失、
   preview 非子集), Python _validate_policy_python 的
   (通过+两集合 | 错误串) vs Rust。
 A2 非有限 float 明标差异: 策略元素/取值为 NaN/Infinity/-Infinity 时
   Python 口径为 invalid values (非字符串元素), Rust JSON 解析不收
   NaN/Infinity 字面量退 rc2 malformed。生产路径策略文件经 Python
   json 解析后转发同一字面量, 导入期 RuntimeError fail-closed,
   仅错误串不同、不造绿。此差异在此写死断言: 任一侧行为变化
   本脚本即报不一致, 须同步改口径文档, 不许静默漂移。
 B 文件名判定 (真实策略 42 扩展名): 全 Unicode 码点作茎部单字符
   (除孤代理区, 该区薄壳事实过滤恒 False 已单独验)、茎长边界、
   扩展名池 x 茎变体、点/斜杠/空白/控制字符、非字符串值。
 C 文件名判定 (最小策略): 同 B 的结构化子集, 验扩展名成员判定不靠
   真实策略巧合。
任一不一致打印前 20 例并 exit 1; 全零不一致 exit 0 并打印例数。
"""
import hashlib
import itertools
import json
import math
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

QUICK = "--quick" in sys.argv[1:]
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/orca"))
import artifact_policy as ap  # noqa: E402

BIN = Path(os.environ.get("CONSOLE_CORE_BIN", "").strip()).expanduser() \
    if os.environ.get("CONSOLE_CORE_BIN", "").strip() \
    else ROOT / "backend/core-rust/target/release/console-core"
mismatches = []
counts = {"policy": 0, "names_real": 0, "names_minimal": 0}

# 锚点核对: 运行环境版本仅记录, 不作判定依据 (冻结共享表,
# 任意 Python 版本应 exit 0); 表本身以计数+sha+探针写死断言,
# 任一漂移即 exit 1, 改表须先改此处与两侧代码锚并说明。
anchor = (f"Python {sys.version_info.major}.{sys.version_info.minor} "
          f"Unicode {unicodedata.unidata_version}")
print("runtime:", anchor,
      "| frozen table: Python 3.12 re word / Unicode 15.0",
      "| mode:", "quick" if QUICK else "full")
_table = json.loads(
    (ROOT / "shared/orca-artifact-word-ranges.json").read_text(
        encoding="utf-8"))
_ranges = _table["ranges"]
_table_sha = hashlib.sha256(json.dumps(
    _ranges, separators=(",", ":")).encode()).hexdigest()
assert _table["format"] == "orca-artifact-word-ranges/v1"
assert _table["unicodeVersion"] == "15.0.0"
assert _table["rangeCount"] == len(_ranges) == 748
assert _table["codepointCount"] == \
    sum(hi - lo + 1 for lo, hi in _ranges) == 137936
assert _table["rangesSha256"] == _table_sha == \
    "a728abc1b5f2758b2f3a6752d45165a9811a79fffca46917026826fa77fecb10"
# F4 分叉探针: Unicode 14 未分配的 U+319CC/U+31A31 在冻结表内,
# 组合记号/emoji 不在; Python 侧先断言, Rust 侧由 B1 全码点覆盖。
for _cp, _want in [(0x319CC, True), (0x31A31, True), (0x5F, True),
                   (0x301, False), (0x1F600, False)]:
    assert ap._is_word_char(chr(_cp)) is _want, hex(_cp)
print("frozen table anchor ok: 748 ranges / 137936 codepoints /",
      "sha256", _table_sha[:12])


def rust(policy, names):
    proc = subprocess.run(
        [str(BIN), "artifact-check", "--stdin"],
        input=json.dumps({"policy": policy, "names": names}, ensure_ascii=False),
        capture_output=True, text=True, timeout=120)
    return proc.returncode, json.loads(proc.stdout)


def check_policy(policy):
    counts["policy"] += 1
    try:
        norm = ap._validate_policy_python(policy)
        py = ("ok", norm["attachmentExtensions"], norm["textPreviewExtensions"])
    except RuntimeError as exc:
        py = ("err", str(exc))
    rc, doc = rust(policy, [])
    if py[0] == "ok":
        ok = (rc == 0 and doc.get("ok") is True
              and frozenset(doc["attachmentExtensions"]) == py[1]
              and frozenset(doc["textPreviewExtensions"]) == py[2])
    else:
        ok = rc == 1 and doc.get("code") == "policy-invalid" \
            and doc.get("error") == py[1]
    if not ok:
        mismatches.append(("policy", policy, py, rc, doc))


def check_nonfinite_marked(policy, label):
    """A2: NaN/Infinity 明标差异写死断言 (见头注), 非零不一致豁免。"""
    counts["policy"] += 1
    try:
        ap._validate_policy_python(policy)
        py_err = None
    except RuntimeError as exc:
        py_err = str(exc)
    rc, doc = rust(policy, [])
    ok = py_err == "artifact extension policy contains invalid values" \
        and rc == 2 and doc.get("code") == "malformed"
    if not ok:
        mismatches.append(("policy-nonfinite-marked", label, py_err, rc, doc))


def check_names(policy, attachments, names, key):
    counts[key] += len(names)
    expect = [ap._valid_python(n, attachments) for n in names]
    got = []
    for i in range(0, len(names), 32768):
        rc, doc = rust(policy, names[i:i + 32768])
        assert rc == 0 and doc["ok"], (rc, doc)
        got.extend(doc["valid"])
    for n, e, g in zip(names, expect, got):
        if e != g:
            mismatches.append((key, repr(n), e, g))
            if len(mismatches) > 50:
                return


# ---- A 策略矩阵 ----
REQ_A = ["pdf", "png", "jpg", "jpeg", "md", "txt"]
REQ_P = ["md", "txt"]
EXTRA = ["json", "zip", "r", "a1", "x" * 16]
# 附件集: 必需集的子集变体 x 额外集子集; 预览集同理交叉 (抽样步长保例数)
att_variants = []
for drop in range(len(REQ_A) + 1):
    base = REQ_A[:drop] + REQ_A[drop + 1:] if drop < len(REQ_A) else list(REQ_A)
    for r in range(len(EXTRA) + 1):
        for combo in itertools.combinations(EXTRA, r):
            att_variants.append(base + list(combo))
prev_variants = []
for drop in range(len(REQ_P) + 1):
    base = REQ_P[:drop] + REQ_P[drop + 1:] if drop < len(REQ_P) else list(REQ_P)
    for r in range(len(EXTRA) + 1):
        for combo in itertools.combinations(EXTRA, r):
            prev_variants.append(base + list(combo))
cross_mod = 37 if QUICK else 3
for i, att in enumerate(att_variants):
    for j, prev in enumerate(prev_variants):
        if (i * 7 + j) % cross_mod == 0:  # 确定性抽样交叉, 覆盖三类结果
            check_policy({"attachmentExtensions": att,
                          "textPreviewExtensions": prev})
# 变异面 (含有限 float 元素/取值: 两侧均 invalid values, 须逐字一致)
bad_values = [[], ["PDF"], ["p df"], ["p.df"], [""], ["x" * 17], [1], [None],
              [True], [["pdf"]], [{"a": 1}], "pdf", 123, None, True,
              [1.5], [-0.0], [1e2], 1.5,
              REQ_A + ["pdf"], REQ_A + ["JSON"], REQ_A + [""], REQ_A + [0],
              REQ_A + [1.5]]
for bad in bad_values:
    check_policy({"attachmentExtensions": bad, "textPreviewExtensions": REQ_P})
    check_policy({"attachmentExtensions": REQ_A, "textPreviewExtensions": bad})
for policy in [None, [], "x", 1, 1.5, True, {},
               {"attachmentExtensions": REQ_A},
               {"textPreviewExtensions": REQ_P},
               {"attachmentExtensions": REQ_A, "textPreviewExtensions": REQ_P,
                "extra": []},
               {"AttachmentExtensions": REQ_A, "textPreviewExtensions": REQ_P},
               {"attachmentExtensions": REQ_A, "textPreviewExtensions": REQ_P,
                "": []}]:
    check_policy(policy)
print("A policy cases:", counts["policy"], "mismatches:", len(mismatches))

# ---- A2 非有限 float 明标差异 (NaN/Infinity/-Infinity) ----
for label, value in [("NaN", math.nan), ("Infinity", math.inf),
                     ("-Infinity", -math.inf)]:
    check_nonfinite_marked(
        {"attachmentExtensions": REQ_A + [value],
         "textPreviewExtensions": REQ_P}, f"{label} attachment element")
    check_nonfinite_marked(
        {"attachmentExtensions": REQ_A,
         "textPreviewExtensions": REQ_P + [value]}, f"{label} preview element")
    check_nonfinite_marked(
        {"attachmentExtensions": value, "textPreviewExtensions": REQ_P},
        f"{label} attachment value")
    check_nonfinite_marked(
        {"attachmentExtensions": REQ_A, "textPreviewExtensions": value},
        f"{label} preview value")
print("A2 nonfinite marked-diff cases: 12, mismatches:", len(mismatches),
      "(Python invalid values vs Rust rc2 malformed, 生产导入期 fail-closed)")

# ---- B 文件名矩阵 (真实策略) ----
real_policy = ap._POLICY_RAW
real_att = ap.ATTACHMENT_EXTENSIONS
# B1 全码点茎部单字符 (孤代理区除外: JSON/UTF-8 不可达, 薄壳恒 False);
# quick 档步长 101 抽样, 全量档逐码点
names = [chr(cp) + ".txt" for cp in range(0, 0x110000, 101 if QUICK else 1)
         if not 0xD800 <= cp <= 0xDFFF]
check_names(real_policy, real_att, names, "names_real")
print("B1 all-codepoint stem cases:", len(names), "mismatches:", len(mismatches))
# B2 全码点作扩展名首字符 (a.<cp>txt) 抽 BMP+星平面步长
names = ["a." + chr(cp) + "txt"
         for cp in range(0, 0x110000, 707 if QUICK else 7)
         if not 0xD800 <= cp <= 0xDFFF]
check_names(real_policy, real_att, names, "names_real")
print("B2 ext-char cases:", len(names), "mismatches:", len(mismatches))
# B3 结构化: 茎变体 x 扩展名池 x 大小写
stems = ["", "a", "A", "a-b", "-a", "a-", "-", "_", "a_b", "a--b", "报告",
         "a b", "a/b", "a\\b", "..", ".a", "a.", "a..b", "😀", "é",
         "a" * 79, "a" * 80, "a" * 81, "报" * 80, "报" * 81,
         "-" * 80, "-" * 81, "a" * 40 + "-" + "b" * 39,
         "a" * 40 + "-" + "b" * 40, "\ta", "a\n", "a\x00b", "ＡＢ",
         "①②", "a·b", "a‿b"]
exts = sorted(real_att) + ["zip", "exe", "", "t", "tx", "txtt", "t" * 16,
                           "t" * 17, "t x", "t.x", "１２", "ｔｘｔ"]
names = []
for stem, ext in itertools.product(stems, exts):
    names += [f"{stem}.{ext}", f"{stem}.{ext.upper()}",
              f"{stem}.{ext.capitalize()}"]
names += ["noext", ".", "..", "...", "a.txt.", ".txt", "a..txt",
          "a.txt ", " a.txt", "a.txt\n", "a.TXT", "a.TxT"]
names += [None, 123, 1.5, True, False, [], {}, ["a.txt"]]
check_names(real_policy, real_att, names, "names_real")
print("B3 structured cases:", len(names), "mismatches:", len(mismatches))

# ---- C 最小策略结构化子集 ----
minimal = {"attachmentExtensions": REQ_A, "textPreviewExtensions": REQ_P}
check_names(minimal, frozenset(REQ_A), names, "names_minimal")
print("C minimal-policy cases:", len(names), "mismatches:", len(mismatches))

print("TOTAL", counts, "sum=", sum(counts.values()),
      "mismatches=", len(mismatches), "mode=", "quick" if QUICK else "full")
for m in mismatches[:20]:
    print("MISMATCH", m)
sys.exit(1 if mismatches else 0)
