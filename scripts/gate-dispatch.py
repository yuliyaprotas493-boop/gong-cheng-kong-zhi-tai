#!/usr/bin/env python3
"""gate-dispatch.py — 派活前任务书闸门（工部 2026-12-17）

依据 AGENTS.md 与运行制度：任务书四要素（目标/原文输入/边界禁区/验收回执）
必须齐全且填实；常驻席位绑通道前须真测并核额度（无额度、额度不明不许绑）；
审查者不得参与施工，L2 审查至少 2 人。本闸门做机械核验，语义仍归门下。

检查项（任一不过即退出码非 0）：
  1. 四要素齐全 —— ## 目标 / ## 原文输入 / ## 边界禁区 / ## 验收回执 四节
     必须存在，且剥掉 <占位符> 与注释后仍有实际内容。
  2. 级别已选定 —— 必须有「级别：」行且写明唯一 L0/L1/L2；留候选原样、写
     「待定」等识别不出的值、多候选并存或缺行都按未裁决拦截，绝不静默按
     默认口径放行（拿不准就升一级写死）。
  3. 席位通道额度已核 —— ## 席位通道 节每行席位必须带四个字段：
     通道 / 额度已核(YYYY-MM-DD) / 剩余 / 重置；额度已核缺失、写「未核」
     或核对日超过 --max-age-days（默认 1 天，额度每天刷新两次）判违规。
     支持 `- 席位 | 键: 值` 行式与 markdown 表格式两种写法。
  4. 审查人不参与施工 —— 施工: 与 审查: 名单（`席位@模型` 逗号分隔）取
     交集判违规；L1/L2 必须有审查，L2 审查至少 2 人，统筹也不得兼任 L1/L2
     审查。家族交叉（审查至少 1 人与全部施工不同家族）需模型家族表，本闸门
     只提示人工核验，不判。

退出码：0 放行 / 1 拦截 / 2 用法或解析错误。
用法：scripts/gate-dispatch.py <任务书.md> [--max-age-days N] [--today YYYY-MM-DD] [--selftest]
"""
import argparse
import re
import sys
from datetime import date
from pathlib import Path

FOUR = ["目标", "原文输入", "边界禁区", "验收回执"]
PLACEHOLDER_RE = re.compile(r"<[^<>\n]*>|<!--[\s\S]*?-->")
EMPTY_CELL_RE = re.compile(r"^(?:—|-|未核|无|待核|n/?a|tbd|\?)$", re.I)
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def sections(text):
    """返回 [(标题, 正文)]，正文不含标题行本身。"""
    heads = [(m.start(), m.end(), m.group(2).strip()) for m in
             re.finditer(r"^(#{1,6})\s+(.+?)\s*$", text, re.M)]
    out = []
    for i, (start, end, title) in enumerate(heads):
        nxt = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        out.append((title, text[end:nxt]))
    return out


def filled(body):
    """剥掉占位符与注释后是否仍有实际内容。"""
    stripped = PLACEHOLDER_RE.sub("", body)
    lines = [ln for ln in stripped.splitlines()
             if ln.strip() and not re.match(r"^[#|\-—=\s]*$", ln)]
    return len(lines) >= 1, lines


def parse_seat_rows(body):
    """解析席位通道行；返回 [(席位名, {键:值})]。支持行式 `- 席位 | 键: 值`
    与 markdown 表（首行为列名）。"""
    rows = []
    table_header = None
    for ln in body.splitlines():
        s = ln.strip()
        if not s or set(s) <= set("|-: "):
            continue
        if not s.startswith(("-", "*", "|")):
            continue
        cells = [c.strip() for c in s.lstrip("-* ").split("|") if c.strip()]
        if not cells:
            continue
        if s.startswith("|") and table_header is None:
            table_header = cells  # 表头行：按列名取值
            continue
        kv = {}
        if table_header and s.startswith("|"):
            for i, c in enumerate(cells):
                if i < len(table_header) and c:
                    kv[table_header[i]] = c
        else:
            for i, c in enumerate(cells):
                if ":" in c or "：" in c:
                    k, v = re.split(r"[:：]", c, maxsplit=1)
                    kv[k.strip()] = v.strip()
                elif i == 0:
                    kv["席位"] = c
        name = kv.pop("席位", None) or kv.pop("seat", None) or cells[0]
        rows.append((name, kv))
    return rows


def check_seats(body, today, max_age, errors, warns):
    rows = parse_seat_rows(body)

    if not rows:
        errors.append("席位通道节没有任何席位行（- 席位 | 通道: … 或表格）")
        return
    for name, kv in rows:
        for field in ("通道", "额度已核", "剩余", "重置"):
            val = next((v for k, v in kv.items() if field in k), None)
            if val is None:
                errors.append(f"席位「{name}」缺字段：{field}")
                continue
            if EMPTY_CELL_RE.match(val):
                errors.append(f"席位「{name}」字段 {field} 为空/未核：{val!r}")
                continue
            if field == "额度已核":
                m = DATE_RE.search(val)
                if not m:
                    errors.append(f"席位「{name}」额度已核不是日期：{val!r}")
                else:
                    checked = date.fromisoformat(m.group(0))
                    age = (today - checked).days
                    if age < 0:
                        errors.append(f"席位「{name}」额度核对日在未来：{checked}")
                    elif age > max_age:
                        errors.append(f"席位「{name}」额度核对已过期："
                                      f"{checked} 距今 {age} 天 > {max_age} 天（额度每日刷新，须重核）")
    if rows:
        warns.append(f"席位 {len(rows)} 行已核格式；「通道能真回复」属真测事实，台账外本闸门不判。")


def parse_roster(text):
    """返回 {施工:[名], 审查:[名], 统筹:[名]}，名字取 @ 前席位段。"""
    roster = {"施工": [], "审查": [], "统筹": []}
    for m in re.finditer(r"^\s*(?:[-*]\s*)?(施工|审查|统筹)\s*[:：]\s*(.+)$", text, re.M):
        role, raw = m.group(1), m.group(2)
        for tok in re.split(r"[,，、;；/]+|\s{2,}", raw):
            tok = tok.strip(" 。|")
            if not tok or PLACEHOLDER_RE.fullmatch(tok):
                continue
            name = re.split(r"[@（(]", tok)[0].strip()
            if name:
                roster[role].append(name)
    return roster


def run_check(path: Path, max_age, today):
    errors, warns = [], []
    text = path.read_text(encoding="utf-8")
    secs = sections(text)

    # 1. 四要素（按标题开头匹配，避免「任务书 — <一句话目标>」这类大标题串扰）
    for want in FOUR:
        hit = [(t, b) for t, b in secs if t.strip().startswith(want)]
        if not hit:
            errors.append(f"缺四要素章节：## {want}")
            continue
        ok, _ = filled("\n".join(b for _, b in hit))
        if not ok:
            errors.append(f"四要素章节「{want}」只有占位符/空内容，未填实")

    # 2. 级别 —— 必须写明唯一 L0/L1/L2（门下审查 D3：候选原样、待定、
    # 缺失、多候选并存都=未裁决即拦；不得静默按 L1 口径放行）。
    lm = re.search(r"级别\s*[:：]\s*(.+)", text)
    level = "L1"
    cands = set(re.findall(r"L([012])", lm.group(1))) if lm else set()
    if not lm:
        errors.append("级别未选定：任务书没有「级别：L0/L1/L2」行")
    elif len(cands) != 1:
        why = ("没有任何级别值（如「待定」按未裁决处理）" if not cands
               else "同时出现多个候选值（未裁决）")
        errors.append(f"级别未选定：级别行必须写明唯一 L0/L1/L2，{why}；"
                      "拿不准就升一级，不许留白放行")
    else:
        level = f"L{next(iter(cands))}"

    # 3. 席位通道额度
    seat_secs = [b for t, b in secs if "席位" in t]
    if not seat_secs:
        errors.append("缺 ## 席位通道 节：派活前每席通道额度必须已核并写日期")
    else:
        check_seats("\n".join(seat_secs), today, max_age, errors, warns)

    # 4. 审查独立
    roster = parse_roster(text)
    if not roster["施工"]:
        errors.append("施工名单为空（任务书必须写明施工席位）")
    if not roster["审查"]:
        if level in ("L1", "L2"):
            errors.append(f"{level} 任务缺独立审查名单（审查: 行）")
        else:
            warns.append("L0 单人无独立审查，回执须由门下抽验")
    overlap = set(roster["施工"]) & set(roster["审查"])
    if overlap:
        errors.append(f"审查人参与施工：{'、'.join(sorted(overlap))}")
    if level in ("L1", "L2"):
        ctrl = set(roster["统筹"]) & set(roster["审查"])
        if ctrl:
            errors.append(f"统筹兼任审查（L1/L2 审查须独立）：{'、'.join(sorted(ctrl))}")
    if level == "L2" and 0 < len(roster["审查"]) < 2:
        errors.append("L2 审查至少 2 人（现行集群门槛，不许凑数降级）")
    if roster["审查"]:
        warns.append("家族交叉门槛（审查至少 1 人与全部施工不同家族）由门下人工核验，本闸门不判。")

    print(f"任务书 {path.name}（级别 {level}）")
    for e in errors:
        print(f"  ✗ {e}")
    for w in warns:
        print(f"  ⚠ {w}")
    print("结论：", "拦截，退回补全" if errors else "四要素/额度已核/审查独立，放行")
    return 1 if errors else 0


# ---------------------------------------------------------------- 自测
GOOD = """# 任务书 — 三闸门程序
- 级别：L1

## 目标
交付 scripts/gate-*.py 三个闸门并真测，报告落盘工部施工.md。

## 原文输入
用户原话全文在：workspace 内 任务原话.md，执行者先回执确认收到全文。

## 边界禁区
- 只动 repo/scripts；backend 与页面不动；禁止 push 仓库。

## 席位通道
- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次
- 兵部 | 通道: GPT-6.3 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期

## 编成
- 施工: 工部@MiniMax M4, 兵部@GPT-6.3
- 审查: 门下@Claude Opus
- 统筹: Muse

## 验收回执
产物 scripts/gate-push-scan.py 等三件；证据为自测输出与真仓扫描记录。
"""

CASES = [
    ("完整任务书放行", GOOD, 0, ["放行"]),
    ("模板占位未填拦截", GOOD.replace("## 目标\n交付 scripts/gate-*.py 三个闸门并真测，报告落盘工部施工.md。",
                                      "## 目标\n<做成什么样，验收标准>"), 1, ["只有占位符"]),
    ("级别未选拦截", GOOD.replace("- 级别：L1", "- 级别：L0/L1/L2"), 1, ["级别未选定"]),
    ("级别待定静默放行拦截(D3)", GOOD.replace("- 级别：L1", "- 级别：待定"), 1, ["级别未选定"]),
    ("级别多候选未裁决拦截(D3)", GOOD.replace("- 级别：L1", "- 级别：L1 或 L2 还没定"), 1, ["级别未选定"]),
    ("缺原文输入节拦截", GOOD.replace("## 原文输入", "## 参考资料"), 1, ["缺四要素章节：## 原文输入"]),
    ("额度未核拦截", GOOD.replace("额度已核: {today}", "额度已核: —"), 1, ["为空/未核"]),
    ("额度核对过期拦截", GOOD, 1, ["已过期"]),  # 用 today=+5天 触发，见下
    ("审查参与施工拦截", GOOD.replace("- 审查: 门下@Claude Opus", "- 审查: 工部@MiniMax M4"),
     1, ["审查人参与施工"]),
    ("L2审查不足拦截", GOOD.replace("- 级别：L1", "- 级别：L2"), 1, ["L2 审查至少 2 人"]),
    ("L0单人告警放行", GOOD.replace("- 级别：L1", "- 级别：L0")
                           .replace("- 审查: 门下@Claude Opus\n", ""), 0, ["L0 单人"]),
]


def _selftest():
    import contextlib
    import io
    import tempfile
    ok = True
    today = date.today()
    for name, tpl, want, subs in CASES:
        with tempfile.TemporaryDirectory() as td:
            d = (today - (__import__("datetime").timedelta(days=5)
                          if "过期" in name else __import__("datetime").timedelta(0))).isoformat()
            p = Path(td) / "任务书.md"
            p.write_text(tpl.format(today=d), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = run_check(p, 1, today)
            out = buf.getvalue()
            good = rc == want and all(s in out for s in subs)
            print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
            ok = ok and good
    # 席位表格式写法（| 列名 | 表）应与行式等价放行。
    tbl = GOOD.replace(
        "- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次\n"
        "- 兵部 | 通道: GPT-6.3 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期",
        "| 席位 | 通道 | 额度已核 | 剩余 | 重置 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 工部 | MiniMax M4 | {today} | 78% | 12:00/00:00 |\n"
        "| 兵部 | GPT-6.3 | {today} | 订阅内 | 订阅周期 |")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "任务书.md"
        p.write_text(tbl.format(today=date.today().isoformat()), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_check(p, 1, date.today())
        good = rc == 0 and "放行" in buf.getvalue()
        print(f"[自测] 席位表格式写法解析: 期望 0 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="派活前任务书闸门", add_help=False)
    ap.add_argument("task", nargs="?")
    ap.add_argument("--max-age-days", type=int, default=1)
    ap.add_argument("--today")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(__doc__)
        return 0
    if args.selftest:
        return _selftest()
    if not args.task:
        print("缺参数：任务书路径（或 --selftest）", file=sys.stderr)
        return 2
    p = Path(args.task).expanduser()
    if not p.is_file():
        print(f"任务书不存在: {p}", file=sys.stderr)
        return 2
    today = date.fromisoformat(args.today) if args.today else date.today()
    return run_check(p, args.max_age_days, today)


if __name__ == "__main__":
    sys.exit(main())
