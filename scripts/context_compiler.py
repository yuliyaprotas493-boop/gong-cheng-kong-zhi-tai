#!/usr/bin/env python3
"""Context Compiler 第一刀（2026-12-20 蓝图）: 把 AGENTS 全文归档
编译成结构化规则库, 按席位+目标文件注入 <=3KB, 不再整份塞上下文。

- compile: 归档 md 按标题切规则条目 {id,title,body,tags,sha},
  tags 由关键词词典打标(席位/文件域), 落 docs/rules-compiled.json
- inject --seat 工部 --file src/App.tsx: 按 tag 相关度排序取条目,
  累计 <=3072 字节输出; 铁律条目恒优先。
- 关键句优先段(2026-12-20 蓝图四-4): 从最高分档规则提取关键句
  (强标记 必须/禁止/不许/一律/绝不/不得 等, 明标过泛只给低权;
  或含关键标识符/命名状态的句子)置注入头部, 占注入额度四成以内,
  整句进或不进不截断; 其余额度再填整条规则(装不下时按整句
  节选), 总字节恒 <=3072。修 r0017 关键串被整条截断挤掉。
根 AGENTS.md 封顶 200 行(见 check: 超限 exit 1)。
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "docs" / "AGENTS-全文归档-20261220.md"
RULES = ROOT / "docs" / "rules-compiled.json"
BUDGET = 3072
TAG_WORDS = {
    "工部": ["界面", "前端", "构建", "部署", "真机", "截图"],
    "刑部": ["审查", "封驳", "回执", "证据", "虚报"],
    "兵部": ["调研", "GitHub", "技能"],
    "尚书": ["派活", "调度", "额度", "巡检", "队列"],
    "户部": ["账本", "费用", "对账"],
    "礼部": ["报告", "口径", "落文"],
    "吏部": ["名册", "席位", "上岗"],
    "中书": ["规划", "目标", "战略"],
    "门下": ["审查", "封驳"],
    "太子": ["沟通", "审批", "用户"],
    "src/": ["界面", "前端", "底栏", "panel"],
    "scripts/": ["闸门", "脚本", "派活", "巡检"],
    "backend/": ["后端", "数据", "账本", "投影"],
    "铁律": ["铁律", "真通", "不编造", "明标"],
}


def compile_rules(src=ARCHIVE):
    text = src.read_text(encoding="utf-8")
    parts = re.split(r"(?m)^(#{1,3} .+)$", text)
    rules = []
    for i in range(1, len(parts), 2):
        title = parts[i].lstrip("# ").strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        # 长节再按段落切, 单条 <=1200 字保证可注入
        chunks = [body[j:j + 1200] for j in range(0, max(len(body), 1),
                                                  1200)] or [""]
        for k, chunk in enumerate(chunks):
            tags = [t for t, words in TAG_WORDS.items()
                    if any(w in title + chunk for w in words)]
            rules.append({
                "id": f"r{len(rules):04d}", "title": title,
                "part": k, "body": chunk, "tags": tags,
                "sha": hashlib.sha256(
                    (title + chunk).encode()).hexdigest()[:12]})
    return {"source": src.name, "source_sha256": hashlib.sha256(
        text.encode()).hexdigest(), "count": len(rules),
        "rules": rules}


# 强标记权重: 明标全库 741 次过泛只给低权, 其余按约束强度。
KEY_MARKERS = {"必须": 40, "禁止": 36, "不许": 36, "不准": 36,
               "严禁": 36, "铁律": 30, "一律": 28, "绝不": 28,
               "不得": 24, "明标": 6}
# 命名状态词: 标识符+状态断言(如 organization bindings 仍全空)是
# 锚点型关键句, 单独加权, 否则短状态句会被长标识符句挤掉。
KEY_STATE = ("全空", "为空", "仍未", "未接通", "未通", "现为",
             "仍", "当前", "已回填", "未上岗", "零调用")
KEY_CAP_RATIO = 0.4       # 关键句段占总预算上限
KEY_MAX_CLAUSE = 160      # 关键句字节上限, 超限整句不进(不截断)
KEY_PER_RULE = 2          # 每条规则最多贡献句数, 防一规则霸屏
_RE_ASSIGN_STATE = re.compile(
    r"[A-Za-z_][\w.]*\s*=\s*(?:0|false|true|null|none|\d)", re.I)
_RE_ASSIGN = re.compile(r"[A-Za-z_][\w.]*\s*[=<>]")
_RE_IDENT = re.compile(r"[a-z]+[A-Z]|[a-z]+_[a-z]+|[A-Za-z]{2,}\s+[A-Za-z]{2,}")
_RE_PATH = re.compile(r"[\w.-]+/[\w./-]+|`[^`]+`")
_RE_CJK = re.compile(r"[一-鿿]")
_RE_ASCII_WORD = re.compile(r"[A-Za-z]{2,}")


def _clauses(body):
    """两级分句: 一级 。；！？换行; 超 160B 再按 ，、： 切。
    不切英文 . , : = , 防撕裂 boundSeatCount=0 类标识符。
    返回的每句都是原文连续子串(整句完整性可验)。"""
    out = []
    for seg in re.split(r"[\n。；！？]", body):
        seg = seg.strip(" -*#>\t")
        if not seg:
            continue
        if len(seg.encode()) > KEY_MAX_CLAUSE:
            out += [c.strip(" -*#>\t")
                    for c in re.split(r"[，、：]", seg) if c.strip()]
        else:
            out.append(seg)
    return out


def _key_value(clause):
    """关键句价值: 强标记 + 标识符 + 命名状态; 无信号返回 0。"""
    mark = min(sum(w for m, w in KEY_MARKERS.items() if m in clause), 48)
    ident = 0
    if _RE_ASSIGN_STATE.search(clause):
        ident += 26
    elif _RE_ASSIGN.search(clause):
        ident += 14
    if _RE_IDENT.search(clause):
        ident += 16
    if _RE_PATH.search(clause):
        ident += 4
    ident = min(ident, 40)
    if mark == 0 and ident == 0:
        return 0
    state = 0
    if _RE_ASCII_WORD.search(clause) and any(s in clause for s in KEY_STATE):
        state = 24
    elif re.search(r"=\s*(?:0|false|null)\b", clause, re.I):
        state = 12
    return mark + ident + state


def _bigrams(text):
    t = re.sub(r"[\s\W_]+", "", text.lower())
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def _key_segment(top_rules, cap_bytes):
    """从最高分档规则提取关键句, 按价值密度(价值/(字节+10)^0.7)
    贪心装入 cap_bytes(含段头); 整句进或不进, 近重复去重。
    返回 (段文本, 已选句集合); 无句入选返回 ('', set())。"""
    cand = []
    for order, r in enumerate(top_rules):
        for idx, clause in enumerate(_clauses(r["body"])):
            size = len(clause.encode())
            if size < 12 or size > KEY_MAX_CLAUSE:
                continue
            if len(_RE_CJK.findall(clause)) < 2:
                continue  # 纯标识符碎片(est_after=null)不是关键句
            value = _key_value(clause)
            if value < 24:  # 明标低权+碎片标识符不算关键句
                continue
            cand.append((value / (size + 10) ** 0.7, value, size,
                         order, idx, r.get("id", "?"), clause))
    cand.sort(key=lambda x: (-x[0], -x[1], x[2], x[3], x[4]))
    head = "## 关键句（高分规则整句优先）\n"
    lines, total, per_rule, grams, chosen = [], len(head.encode()), {}, [], set()
    for _density, _value, _size, _order, _idx, rid, clause in cand:
        if per_rule.get(rid, 0) >= KEY_PER_RULE:
            continue
        gram = _bigrams(clause)
        if any(len(gram & g) / max(len(gram | g), 1) > 0.5 for g in grams):
            continue  # 近重复(如多条 MiniMax/GLM 零调用)只留一句
        line = f"- [{rid}] {clause}\n"
        if total + len(line.encode()) > cap_bytes:
            continue  # 整句不进, 继续找更短句, 不截断
        lines.append(line)
        total += len(line.encode())
        per_rule[rid] = per_rule.get(rid, 0) + 1
        grams.append(gram)
        chosen.add(re.sub(r"\s+", "", clause.lower()))
    if not lines:
        return "", set()
    return head + "".join(lines), chosen


def inject(seat="", target="", budget=BUDGET, rules=None):
    rules = rules or json.loads(RULES.read_text(encoding="utf-8"))["rules"]
    def score(r):
        s = 0
        if "铁律" in r["tags"]:
            s += 100
        if seat and seat in r["tags"]:
            s += 50
        for prefix in ("src/", "scripts/", "backend/"):
            if target.startswith(prefix) and prefix in r["tags"]:
                s += 40
        return s
    def cap(s):  # UTF-8 字节硬顶 (Gemini 版严格封顶, 取优吸收)
        return s.encode()[:budget].decode("utf-8", "ignore")
    seat_mapped = bool(seat) and any(seat in r["tags"] for r in rules)
    file_mapped = any(target.startswith(p)
                      for p in ("src/", "scripts/", "backend/"))
    if not seat_mapped and not file_mapped:
        # 未映射兜底: 无匹配不许静默空注入, 回铁律+明标。
        # 注: 铁律 tag 本身给分, 旧判据 any(score>0) 永不触发, 已修正。
        iron = [r for r in rules if "铁律" in r["tags"]][:2]
        head = "<!-- 未映射席位/文件: 兜底注入铁律, 须补tag词典 -->\n"
        return cap(head + "\n".join(
            f"## {r['title']}\n{r['body']}" for r in iron))
    notes = ""
    if seat and not seat_mapped:
        notes += f"<!-- 未映射席位 {seat}: 仅按文件域/铁律注入, 须补tag词典 -->\n"
    if target and not file_mapped:
        notes += f"<!-- 未映射文件域 {target}: 仅按席位/铁律注入 -->\n"
    scored = sorted(((score(r), i, r) for i, r in enumerate(rules)
                     if score(r) > 0), key=lambda x: (-x[0], x[1]))
    top_score = scored[0][0]
    key_text, chosen = _key_segment(
        [r for s, _i, r in scored if s == top_score],
        int(budget * KEY_CAP_RATIO))
    out = notes + key_text
    total = len(out.encode())
    # 其余预算填整条规则: 整条装得下就整条进; 第一条装不下且余量
    # 足够时按整句节选(跳过已进关键段的句, 分句级去重), 不再
    # 字节硬截尾条; 节选无整句可装时才字节封顶兜底。
    excerpted = False
    for _s, _i, r in scored:
        if total >= budget:
            break
        piece = f"## {r['title']}\n{r['body']}\n"
        if total + len(piece.encode()) <= budget:
            out += piece
            total += len(piece.encode())
            continue
        if excerpted or budget - total < 64:
            continue
        head = f"## {r['title']}（节选）\n"
        room = budget - total - len(head.encode()) - len("；…\n".encode())
        picked, used = [], 0
        for clause in _clauses(r["body"]):
            if re.sub(r"\s+", "", clause.lower()) in chosen:
                continue
            add = len(clause.encode()) + (3 if picked else 0)  # ；分隔
            if used + add > room:
                continue
            picked.append(clause)
            used += add
        if picked:
            text = ""
            for clause in picked:
                text += clause
                if not clause.endswith(("，", "、", "：", "）", "」")):
                    text += "；"
            piece = head + text + "…\n"
        else:  # 无整句可装(如无标点长串): 字节封顶, 不空耗预算
            piece = (head + r["body"]).encode()[:budget - total].decode(
                "utf-8", "ignore")
        out += piece
        total += len(piece.encode())
        excerpted = True
    return cap(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("compile")
    ij = sub.add_parser("inject")
    ij.add_argument("--seat", default="")
    ij.add_argument("--file", default="")
    sub.add_parser("check")   # 根 AGENTS 封顶 200 行
    a = ap.parse_args(argv)
    if a.cmd == "compile":
        doc = compile_rules()
        RULES.write_text(json.dumps(doc, ensure_ascii=False),
                         encoding="utf-8")
        print(json.dumps({"rules": doc["count"],
                          "source_sha256": doc["source_sha256"][:16]}))
        return 0
    if a.cmd == "inject":
        out = inject(a.seat, a.file)
        print(out)
        print(f"<!-- injected {len(out.encode())}B / {BUDGET}B -->",
              file=sys.stderr)
        return 0
    lines = len((ROOT / "AGENTS.md").read_text(
        encoding="utf-8").splitlines())
    print(json.dumps({"agents_lines": lines, "cap": 200}))
    return 0 if lines <= 200 else 1


if __name__ == "__main__":
    sys.exit(main())
