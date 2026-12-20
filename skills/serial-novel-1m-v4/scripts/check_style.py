#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T1/T2/T3/T4 与结构热源粗检（零依赖）。

用法：
    python scripts/check_style.py 正文/第001章.md
    python scripts/check_style.py 正文/ --json

只做诊断，不改稿。T1 是“优先检查”，不是绝对禁字；
中文网文的破折号、省略号、成语、排比、感叹号按协议 R13 处理。
"""

import argparse
import json
import re
import sys
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff]")
SENT_END = re.compile(r"[。！？…]+")
DIALOG_LINE = re.compile(r"^\s*[“「\"]")

T1 = [
    (r"不是[^。！？\n]{1,24}而是", "“不是A而是B”句式"),
    (r"带着[一二三四五六七八九十几半两][丝分抹]", "“带着一丝/几分”万能状语"),
    (r"(仿佛|犹如|宛若)[^。！？\n]{0,20}(一般|一样|似的)", "“仿佛/犹如……一般”"),
    (r"当[^。！？\n]{1,24}时[，,]", "“当……时”"),
    (r"(他|她|我)(意识到|感到|注意到)[，,]", "“他意识到/感到/注意到”前置"),
    (r"与此同时", "“与此同时”"),
    (r"作为(一个|一名|一位)", "“作为一个/一名”"),
    (r"不禁|不由得", "“不禁/不由得”"),
    (r"心中一(紧|沉|动|暖|凉)", "“心中一紧/一沉”"),
    (r"空气(仿佛|似乎)?(凝固|安静)", "“空气仿佛凝固”"),
    (r"这一刻[，,]", "“这一刻，”"),
    (r"值得一提(的是)?", "“值得一提的是”"),
    (r"不得不说", "“不得不说”"),
    (r"总而言之|综上所述", "总结腔"),
    (r"(本章|下一章|故事还在继续|且听下回)", "元叙事/说书人残留"),
]

T2 = [
    (r"然而|不过", "转折连词"),
    (r"此外|另外|同时", "递进/并列连词"),
    (r"虽然[^。！？\n]{0,30}但是", "“虽然……但是”"),
]

T3_KEYWORDS = ["重要", "关键", "核心"]

# T4 姿态体：用姿态代替信息，删掉不影响剧情（对应 references/05-syntax.md §8.7）
# 只认“独立成段的表态”，不碰对白与 R14 独白；命中项需人工确认，不做一刀切
T4_POSE_SINGLE = "认懂接透悟忍"
T4_POSE_SHORT = [
    (r"这话我不接", "「这话我不接」式表态"),
    (r"我不接", "「我不接」式表态"),
    (r"我认了?", "「我认」式单字表态"),
    (r"(早|就)?看透了?", "「看透」式通透"),
]
T4_ELLIPSIS_PER_K = 2.5


def clean(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"^>\s?.*$", "", text, flags=re.M)
    text = re.sub(r"^---+$", "", text, flags=re.M)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    return re.sub(r"\*\*|__|`", "", text)


def split_paras(text: str):
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def scan_t1(paras):
    hits = []
    for i, p in enumerate(paras, 1):
        for pattern, name in T1:
            for m in re.finditer(pattern, p):
                hits.append({"para": i, "type": name, "text": m.group(0)[:30]})
    return hits


def scan_t2(paras):
    hits = []
    for i, p in enumerate(paras, 1):
        for pattern, name in T2:
            found = re.findall(pattern, p)
            if len(found) >= 2:
                hits.append({"para": i, "type": name, "count": len(found)})
    return hits


def scan_t3(paras, text):
    de_per_para = [p.count("了") for p in paras]
    avg_de = round(sum(de_per_para) / len(de_per_para), 2) if de_per_para else 0

    sentences = [s for s in SENT_END.split(text) if CJK.search(s)]
    # 对白句与叙述句分开统计：对白天然短而齐，合在一起会把正常问答判成“句长单调”
    nar_lens = [len(CJK.findall(s)) for s in sentences if "“" not in s and "”" not in s]
    dia_lens = [len(CJK.findall(s)) for s in sentences if "“" in s or "”" in s]

    def longest_run(lens):
        best = run = 1 if lens else 0
        for a, b in zip(lens, lens[1:]):
            if abs(a - b) <= 1:
                run += 1
                best = max(best, run)
            else:
                run = 1
        return best

    max_same = longest_run(nar_lens)
    max_same_dia = longest_run(dia_lens)

    kw = {w: text.count(w) for w in T3_KEYWORDS if text.count(w) > 3}

    issues = []
    if avg_de > 2.5:
        issues.append(f"“了”字每段平均 {avg_de}（>2.5）")
    if max_same >= 5:
        issues.append(f"连续 {max_same} 句叙述句句长差 ≤1")
    if max_same_dia >= 9:
        issues.append(f"连续 {max_same_dia} 句对白句长差 ≤1")
    for w, c in kw.items():
        issues.append(f"“{w}”出现 {c} 次（>3）")

    return {"avg_de_per_para": avg_de, "max_same_length_run": max_same, "max_same_dialog_run": max_same_dia, "keyword_overuse": kw, "issues": issues}


def scan_t4(paras, text):
    """姿态体检测：单字成段、独立表态、省略号当遮羞布、叙述者下结论。

    T4 与 T1 定位不同：T1 查词句指纹，T4 查“句子在用姿态代替信息”。
    只报不判死——R14 独白、人物设定为寡言者时可能正当。
    """
    hits = []
    for i, p in enumerate(paras, 1):
        if "“" in p or "「" in p or p.lstrip().startswith('"'):
            continue
        body = "".join(CJK.findall(p))
        if not body:
            continue
        if len(body) == 1 and body in T4_POSE_SINGLE:
            hits.append({"para": i, "type": "A1 姿态单字成段", "text": p[:12]})
            continue
        if len(body) <= 8:
            for pattern, name in T4_POSE_SHORT:
                if re.search(pattern, body):
                    hits.append({"para": i, "type": "A2 " + name, "text": p[:12]})
                    break
        if len(body) <= 12 and re.match(r"(他|她)(终于|总算)?(才)?(明白|懂|知道|看清)了?", body):
            hits.append({"para": i, "type": "A4 叙述者下结论", "text": p[:20]})

    cjk_total = len(CJK.findall(text))
    ell = len(re.findall(r"…+", text))
    density = round(ell / (cjk_total / 1000), 2) if cjk_total else 0.0
    if cjk_total and density > T4_ELLIPSIS_PER_K:
        hits.append({
            "para": 0,
            "type": "A3 省略号密度",
            "text": f"{ell} 处 / {cjk_total} 字（{density}/千字，阈值 {T4_ELLIPSIS_PER_K}）",
        })
    return {"ellipsis_count": ell, "ellipsis_per_k": density, "hits": hits}


def scan_structure(paras, text):
    issues = []

    # 问答链：连续以引号开头的段落
    run = best = 0
    for p in paras:
        if DIALOG_LINE.match(p):
            run += 1
            best = max(best, run)
        else:
            run = 0
    if best >= 13:
        issues.append(f"连续对话段 {best} 段，疑问答链过长（阈值 12）")

    # 章首起手
    head = "".join(paras[:2])[:120]
    if re.match(r"^(夜幕|夜色|天边|晨光|清晨|阳光|夕阳|黄昏|风|雨|雪|他站在|她站在)", head):
        issues.append("章首疑似环境/站位起手，建议改用动作、对话或异常物件")

    # 章尾
    tail = "".join(paras[-2:])[-120:]
    for pattern, name in [
        (r"他不知道的是", "“他不知道的是”"),
        (r"这一切(才)?(刚刚)?(开始|结束)", "“这一切才刚开始”"),
        (r"真正的[^。！？\n]{0,12}(才)?(刚刚)?(开始|到来)", "“真正的……才刚开始”"),
        (r"风暴(即将|就要)?(来临|到来)", "“风暴即将来临”"),
    ]:
        if re.search(pattern, tail):
            issues.append(f"章尾出现{name}")

    return issues


def score(t1, t2, t3, struct, t4=None):
    s = 100
    s -= min(40, len(t1) * 4)
    s -= min(15, len(t2) * 3)
    s -= min(20, len(t3["issues"]) * 5)
    s -= min(25, len(struct) * 6)
    if t4:
        s -= min(10, len(t4["hits"]) * 2)
    return max(0, s)


def analyze(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = path.read_text(encoding="gbk", errors="ignore")
    body = clean(text)
    paras = split_paras(body)
    t1 = scan_t1(paras)
    t2 = scan_t2(paras)
    t3 = scan_t3(paras, body)
    t4 = scan_t4(paras, body)
    struct = scan_structure(paras, body)
    return {
        "file": str(path),
        "score": score(t1, t2, t3, struct, t4),
        "paras": len(paras),
        "t1": t1,
        "t2": t2,
        "t3": t3,
        "t4": t4,
        "structure": struct,
        "advice": "先改结构，再改词；T1 逐条判断是否保留，不做一刀切。",
    }


def iter_files(path: Path):
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file() and p.suffix.lower() in {".md", ".txt"}:
                yield p
    elif path.is_file():
        yield path


def render(r: dict) -> str:
    out = [f"文件：{r['file']}", f"自检分：{r['score']}/100（仅诊断，不是文学标准）", ""]
    if r["t1"]:
        out.append(f"T1 命中 {len(r['t1'])} 处（优先检查）：")
        for h in r["t1"][:20]:
            out.append(f"  第{h['para']}段｜{h['type']}｜{h['text']}")
    else:
        out.append("T1：无命中")
    if r["t2"]:
        out.append(f"T2 同段聚集 {len(r['t2'])} 处：")
        for h in r["t2"][:10]:
            out.append(f"  第{h['para']}段｜{h['type']} ×{h['count']}")
    else:
        out.append("T2：无命中")
    if r["t3"]["issues"]:
        out.append("T3 密度：")
        for x in r["t3"]["issues"]:
            out.append(f"  - {x}")
    else:
        out.append("T3：正常")
    if r["t4"]["hits"]:
        out.append("T4 姿态体（句子在代替信息干活，逐条人工确认）：")
        for h in r["t4"]["hits"][:10]:
            loc = f"第{h['para']}段" if h["para"] else "全文"
            out.append(f"  {loc}｜{h['type']}｜{h['text']}")
    else:
        out.append("T4：无命中")
    if r["structure"]:
        out.append("结构热源：")
        for x in r["structure"]:
            out.append(f"  - {x}")
    else:
        out.append("结构热源：未发现明显问题")
    out.append("")
    out.append(r["advice"])
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="T1/T2/T3/T4 与结构热源粗检")
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    results = []
    for raw in args.paths:
        p = Path(raw)
        if not p.exists():
            print(f"[跳过] 不存在：{p}", file=sys.stderr)
            continue
        for f in iter_files(p):
            results.append(analyze(f))

    if not results:
        print("没有可检查的文件。", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for i, r in enumerate(results):
            if i:
                print("=" * 48)
            print(render(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
