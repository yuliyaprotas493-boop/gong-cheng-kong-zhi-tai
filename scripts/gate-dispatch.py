#!/usr/bin/env python3
"""gate-dispatch.py — 派活前任务书闸门（工部 2026-12-17，2026-12-18 强化）

依据 AGENTS.md 与运行制度：任务书四要素（目标/原文输入/边界禁区/验收回执）
必须齐全且填实；常驻席位绑通道前须真测并核额度（无额度、额度不明不许绑）；
审查者不得参与施工，L2 审查至少 2 人。本闸门做机械核验，语义仍归门下。

检查项（任一不过即退出码非 0）：
  1. 四要素齐全 —— ## 目标 / ## 原文输入 / ## 验收回执 四节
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
  5. 施工路非主干独占（2026-12-18 强化）—— L1/L2 必须按
     「- 施工路N: 席位@模型, 席位@模型 | 工作区: … 分支: … 产出: …」逐路
     声明；旧式扁平 `施工:` 列单不证分路并行，一律拦。每路必须声明工作区
     与分支；分支/工作区写 main/master/develop/trunk/主干 的判「占主干」
     拦截；两路共用同一分支或同一工作区路径也拦（分路隔离是假的）。
     每路必须有独立产出路径（一路一产出，回执指得到文件）。
  6. 每路模型数达级别门槛（2026-12-18 强化）—— L1/L2 至少 2 路并行，每路
     至少 2 个不同模型（席位@模型 令牌缺 @模型、或同模型双开凑数都算不达标）；
     L2 全任务（施工+审查）至少 6 实例。家族数门槛只在 --roster 名册提供家族
     映射时机械判（L1 每路 ≥2 家族、L2 全任务 ≥3 家族），名册缺家族信息降级
     为人工核验提示。
  7. 外部 Agent 承担施工（2026-12-18 强化）—— 施工席位不得是内置角色
     （Muse/太子/中书/门下/尚书：统筹与审查线不下场施工）；给了
     --roster 名册（默认 backend/data/agent-roster.json，可用环境变量
     CONSOLE_AGENT_ROSTER 覆写）时，每个施工席位必须已登记且 kind=external，
     Muse 原生子代理（kind=native）承担施工直接拦；名册没接通时只按内置
     禁区拦并在输出明标「外部登记核验未接通」，不静默当通过。

违规自动记账（2026-12-18）：任一拦截发生时，默认往回执目录
（$CONSOLE_DATA_DIR/receipts，默认 backend/data/receipts）落一份
gate_violation 回执 JSON，由 backend/collector/score_ledger.py 自动记分
（派活闸门违规 -2，记在统筹名下），实现「把活分出去」的程序闭环。
--no-record 关闭落盘，--record-dir 覆写目录，--selftest 不落盘。

退出码：0 放行 / 1 拦截 / 2 用法或解析错误。
用法：scripts/gate-dispatch.py <任务书.md> [--max-age-days N] [--today YYYY-MM-DD]
      [--roster 名册.json] [--record-dir DIR] [--no-record] [--selftest]
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

FOUR = ["目标", "原文输入", "边界禁区", "验收回执"]
PLACEHOLDER_RE = re.compile(r"<[^<>\n]*>|<!--[\s\S]*?-->")
EMPTY_CELL_RE = re.compile(r"^(?:—|-|未核|无|待核|n/?a|tbd|\?)$", re.I)
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
TRUNKS = {"main", "master", "develop", "trunk", "主干", "线上主干"}
# 内置角色不下场施工（AGENTS.md：外部 Agent 承担绝大部分实际施工）。
BUILTIN_NOT_BUILDERS = {"Muse", "muse", "太子", "中书", "中书省", "门下", "门下省", "尚书", "尚书省"}
ROUTE_RE = re.compile(r"^\s*(?:[-*]\s*)?施工路\s*(\d+)\s*[:：]\s*(.+?)\s*$", re.M)
FIELD_RE = re.compile(r"(工作区|分支|产出)\s*[:：]\s*(.+?)(?=\s+(?:工作区|分支|产出)\s*[:：]|$)")
BACKEND = Path(__file__).resolve().parent.parent / "backend"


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


def split_tokens(raw):
    """`工部@MiniMax M4, 兵部@GPT-6.3` → [("工部","MiniMax M4"), …]。"""
    out = []
    for tok in re.split(r"[,，、;；]+|\s{2,}", raw):
        tok = tok.strip(" 。|")
        if not tok or PLACEHOLDER_RE.fullmatch(tok):
            continue
        if "@" in tok:
            seat, model = tok.split("@", 1)
            out.append((seat.strip(" 。|"), model.strip(" 。|")))
        else:
            out.append((re.split(r"[@（(]", tok)[0].strip(), ""))
    return out


def parse_roster(text):
    """返回 {施工:[名], 审查:[名], 统筹:[名]}，名字取 @ 前席位段。
    施工路 N 的席位一并计入施工名单（旧审查独立检查不变）。"""
    roster = {"施工": [], "审查": [], "统筹": []}
    for m in re.finditer(r"^\s*(?:[-*]\s*)?(施工|审查|统筹)\s*[:：]\s*(.+)$", text, re.M):
        role, raw = m.group(1), m.group(2)
        for seat, _ in split_tokens(raw):
            if seat:
                roster[role].append(seat)
    for m in ROUTE_RE.finditer(text):
        for seat, _ in split_tokens(m.group(2).split("|")[0]):
            if seat:
                roster["施工"].append(seat)
    return roster


def parse_routes(text):
    """施工路声明 → [{"n","tokens":[(席位,模型)],"工作区","分支","产出"}]。"""
    routes = []
    for m in ROUTE_RE.finditer(text):
        n, rest = int(m.group(1)), m.group(2)
        head, _, tail = rest.partition("|")
        fields = {}
        for seg in tail.split("|"):
            for k, v in FIELD_RE.findall(seg):
                fields[k] = v.strip(" 。|")
        routes.append({"n": n, "tokens": split_tokens(head), "fields": fields})
    return routes


def load_agent_roster(path):
    """外部 Agent 名册 JSON → {name: {kind, models, family}}；读不到返回 None。"""
    if not path or not Path(path).is_file():
        return None
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    agents = {}
    for a in doc.get("agents", []):
        name = str(a.get("name", "")).strip()
        if not name:
            continue
        models, family = [], {}
        for m in a.get("models", []):
            if isinstance(m, dict):
                models.append(str(m.get("model", "")))
                if m.get("family"):
                    family[str(m.get("model", ""))] = str(m.get("family"))
            else:
                models.append(str(m))
        agents[name] = {"kind": str(a.get("kind", "")), "models": models, "family": family}
    return agents or None


def check_routes(level, routes, errors, warns):
    """检查 5+6：施工路非主干独占、每路模型数达级别门槛。"""
    if level not in ("L1", "L2"):
        if routes:
            warns.append("L0 出现施工路声明：L0 单人不称集群，请核对级别是否写低（不拦）。")
        return
    if not routes:
        errors.append("施工未分路：L1/L2 必须按「- 施工路N: 席位@模型, … | 工作区: … 分支: … 产出: …」"
                      "逐路声明；扁平 施工: 列单证明不了分路并行，活必须分出去")
        return
    if len(routes) < 2:
        errors.append(f"施工路仅 {len(routes)} 路：L1/L2 门槛至少 2 路并行")
    seen_branch, seen_ws, seen_out = {}, {}, {}
    for r in routes:
        tag = f"施工路{r['n']}"
        models = [m for _, m in r["tokens"] if m]
        if len(models) < len(r["tokens"]):
            errors.append(f"{tag} 有令牌未写 @模型 —— 门槛核验必须 席位@模型")
        uniq = sorted(set(models))
        if len(uniq) < 2:
            errors.append(f"{tag} 只有 {len(uniq)} 个不同模型（{uniq or '无'}）——"
                          "门槛：每路至少 2 个不同模型，同模型双开不凑数")
        ws = r["fields"].get("工作区", "")
        br = r["fields"].get("分支", "")
        out = r["fields"].get("产出", "")
        if not ws and not br:
            errors.append(f"{tag} 未声明工作区/分支 —— 未隔离即视为占主干施工，必须独立 worktree/分支")
        for label, val in (("分支", br), ("工作区", ws)):
            if val and val.strip().lower() in TRUNKS:
                errors.append(f"{tag} {label}「{val}」是主干 —— 施工路非主干独占：主干只由集成者合入")
        if br:
            if br.lower() in seen_branch:
                errors.append(f"{tag} 与施工路{seen_branch[br.lower()]} 共用分支「{br}」—— 分路隔离是假的")
            seen_branch[br.lower()] = r["n"]
        if ws:
            if ws in seen_ws:
                errors.append(f"{tag} 与施工路{seen_ws[ws]} 共用工作区「{ws}」—— 一路一独立会话/产出")
            seen_ws[ws] = r["n"]
        if not out:
            errors.append(f"{tag} 未声明产出路径 —— 一路一产出，验收回执必须指得到文件")
        elif out in seen_out:
            errors.append(f"{tag} 产出「{out}」与施工路{seen_out[out]} 相同 —— 产出必须独立")
        else:
            seen_out[out] = r["n"]


def check_external(level, routes, roster, agents, errors, warns):
    """检查 7：外部 Agent 承担施工（内置禁区 + 名册登记）。"""
    if routes:
        builders = [(s, m, r["n"]) for r in routes for s, m in r["tokens"]]
    else:  # L0 或旧格式：退回扁平施工名单，仍按内置禁区拦
        builders = [(s, "", 0) for s in roster["施工"]]
    names = sorted({s for s, _, _ in builders})
    if not names:
        return
    builtin = [s for s in names if s in BUILTIN_NOT_BUILDERS]
    if builtin:
        errors.append(f"内置角色承担施工：{'、'.join(builtin)} —— 施工必须由外部 Agent 承担"
                      "（统筹/审查线不下场）")
    if agents is None:
        warns.append("外部Agent名册未接通（backend/data/agent-roster.json 或 --roster）："
                     "只按内置禁区拦，席位外部登记核验标未接通，不算通过")
        return
    for s in names:
        a = agents.get(s)
        if a is None:
            errors.append(f"施工席位「{s}」未登记在外部Agent名册 —— 不许用没登记的人头派活")
        elif a["kind"] != "external":
            errors.append(f"施工席位「{s}」名册 kind={a['kind'] or '未标'} ≠ external —— "
                          "Muse 原生子代理/程序不计入施工席位")
    for s, m, n in builders:
        a = agents.get(s)
        if a and m and a["models"] and m not in a["models"]:
            warns.append(f"施工席位「{s}」@「{m}」不在名册绑定模型里（路{n}）——"
                         "可能是额度自动换绑，派活前核实/更新名册，本闸门不拦")
    # 家族门槛只在名册给全家族映射时机械判。
    tokens = [(s, m) for s, m, _ in builders if m]

    def route_fams(pairs):
        out = set()
        for s, m in pairs:
            f = agents.get(s, {}).get("family", {}).get(m)
            if not f:
                return None
            out.add(f)
        return out
    if tokens:
        if route_fams(tokens) is None:
            warns.append("名册家族映射不全，家族门槛转人工核验（门下）。")
        elif level == "L1":
            for r in routes:
                f = route_fams([(s, m) for s, m in r["tokens"] if m])
                if f is not None and len(f) < 2:
                    errors.append(f"施工路{r['n']} 模型家族 {len(f)} 个 < 2（名册家族口径）—— L1 每路至少 2 家族")
        elif level == "L2":
            f = route_fams(tokens)
            if f is not None and len(f) < 3:
                errors.append(f"全任务施工模型家族 {len(f)} 个 < 3（名册家族口径）—— L2 门槛全任务至少 3 家族")
    else:
        warns.append("施工令牌未写模型或名册缺失，家族门槛转人工核验（门下）。")
    inst = len(roster["施工"]) + len(roster["审查"])
    if level == "L2" and inst < 6:
        errors.append(f"L2 全任务施工+审查 {inst} 实例 < 6 —— 门槛：全任务至少 6 实例")


def record_violation(path, level, roster, errors, record_dir):
    """拦截即落 gate_violation 回执，供 score_ledger.py 自动记分（-2 记统筹）。"""
    owner = (roster.get("统筹") or ["尚书"])[0]
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", path.stem)[:40] or "task"
    doc = {
        "schema": "console-receipt/v1", "kind": "gate_violation",
        "gate": "gate-dispatch", "task_id": path.name, "level": level,
        "who": owner, "seat": owner, "builders": sorted(set(roster["施工"])),
        "reviewers": sorted(set(roster["审查"])), "errors": errors,
        "points_basis": "派活闸门拦截：任务书违规退回，不得开跑",
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
    }
    d = Path(record_dir)
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"gate-violation-{time.strftime('%Y%m%d-%H%M%S')}-{slug}.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    return out


def run_check(path: Path, max_age, today, agents=None, record_dir=None):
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

    # 5+6. 施工路非主干独占 + 每路模型数达门槛（2026-12-18 强化）
    routes = parse_routes(text)
    check_routes(level, routes, errors, warns)

    # 7. 外部 Agent 承担施工（2026-12-18 强化）
    check_external(level, routes, roster, agents, errors, warns)

    print(f"任务书 {path.name}（级别 {level}，施工路 {len(routes)} 路）")
    for e in errors:
        print(f"  ✗ {e}")
    for w in warns:
        print(f"  ⚠ {w}")
    print("结论：", "拦截，退回补全" if errors else "四要素/额度已核/审查独立/分路与外部Agent达标，放行")
    if errors and record_dir:
        p = record_violation(path, level, roster, errors, record_dir)
        print(f"  ↳ 违规回执已落盘：{p}（score_ledger.py 将自动记分）")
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
- 礼部 | 通道: Gemini | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期
- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 待注册 | 重置: 订阅周期
- 户部 | 通道: GLM-5.3 | 额度已核: {today} | 剩余: 81% | 重置: 白天/夜晚各一次

## 编成
- 施工路1: 工部@MiniMax M4, 兵部@GPT-6.3 | 工作区: wt/路1 分支: feat/gate-a 产出: out/路1.md
- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md
- 审查: 门下@Claude Opus
- 统筹: Muse

## 验收回执
产物 scripts/gate-push-scan.py 等三件；证据为自测输出与真仓扫描记录。
"""

ROSTER_JSON = json.dumps({
    "schema": "console-agent-roster/v1", "updated": "2026-12-18",
    "agents": [
        {"name": "工部", "kind": "external", "seat": "gong.1",
         "models": [{"model": "MiniMax M4", "family": "MiniMax"}, {"model": "Qwen4 Max", "family": "Qwen"}]},
        {"name": "兵部", "kind": "external", "seat": "bing.1",
         "models": [{"model": "GPT-6.3", "family": "OpenAI"}]},
        {"name": "礼部", "kind": "external", "seat": "li-ritual.1",
         "models": [{"model": "Gemini", "family": "Google"}]},
        {"name": "刑部", "kind": "external", "seat": "xing.1",
         "models": [{"model": "Kimi K3.1", "family": "Moonshot"}]},
        {"name": "户部", "kind": "external", "seat": "hu.1",
         "models": [{"model": "GLM-5.3", "family": "Zhipu"}]},
        {"name": "门下", "kind": "external", "seat": "menxia.1",
         "models": [{"model": "Claude Opus", "family": "Anthropic"}]},
        {"name": "Muse", "kind": "native", "seat": "muse.1", "models": []},
    ],
}, ensure_ascii=False)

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
    # ---- 2026-12-18 强化项 ----
    ("L1未分路拦截(扁平施工列单)",
     GOOD.replace("- 施工路1: 工部@MiniMax M4, 兵部@GPT-6.3 | 工作区: wt/路1 分支: feat/gate-a 产出: out/路1.md\n"
                  "- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md",
                  "- 施工: 工部@MiniMax M4, 兵部@GPT-6.3, 礼部@Gemini"), 1, ["施工未分路"]),
    ("主干独占拦截",
     GOOD.replace("分支: feat/gate-a", "分支: main"), 1, ["是主干"]),
    ("两路共用分支拦截",
     GOOD.replace("分支: feat/gate-b", "分支: feat/gate-a"), 1, ["共用分支"]),
    ("每路模型数不足拦截",
     GOOD.replace("- 施工路1: 工部@MiniMax M4, 兵部@GPT-6.3 |", "- 施工路1: 工部@MiniMax M4 |"),
     1, ["每路至少 2 个不同模型"]),
    ("同模型双开凑数拦截",
     GOOD.replace("兵部@GPT-6.3", "工部@MiniMax M4"), 1, ["每路至少 2 个不同模型"]),
    ("缺工作区声明拦截",
     GOOD.replace("| 工作区: wt/路1 分支: feat/gate-a 产出: out/路1.md", "| 产出: out/路1.md"),
     1, ["未声明工作区"]),
    ("内置角色施工拦截",
     GOOD.replace("工部@MiniMax M4", "Muse@子代理"), 1, ["内置角色承担施工"]),
    ("名册未登记席位拦截", GOOD.replace("刑部@Kimi K3.1", "散修@Kimi K3.1"),
     1, ["未登记在外部Agent名册"]),
    ("原生子代理施工拦截",
     GOOD, 1, ["≠ external"]),  # 用 kind=native 名册变体跑，见 _selftest
    ("L2实例不足拦截", GOOD.replace("- 级别：L1", "- 级别：L2")
                        .replace("- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md",
                                 "- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md"),
     1, ["实例 < 6"]),
]


def _run_text(tpl, today, agents=None, record_dir=None, text_date=None):
    import contextlib
    import io
    if isinstance(today, str):
        today = date.fromisoformat(today)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "任务书.md"
        p.write_text(tpl.format(today=text_date or today.isoformat()), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_check(p, 1, today, agents=agents, record_dir=record_dir)
        return rc, buf.getvalue()


def _selftest():
    ok = True
    today = date.today()
    roster = json.loads(ROSTER_JSON)
    td = Path(tempfile.mkdtemp())
    rp = td / "agent-roster.json"
    rp.write_text(ROSTER_JSON, encoding="utf-8")
    agents = load_agent_roster(rp)
    bad_doc = json.loads(ROSTER_JSON)
    bad_doc["agents"][0]["kind"] = "native"  # 工部标成 Muse 原生子代理
    bad_path = td / "roster-native.json"
    bad_path.write_text(json.dumps(bad_doc, ensure_ascii=False), encoding="utf-8")
    bad = load_agent_roster(bad_path)
    for name, tpl, want, subs in CASES:
        d = (today - (__import__("datetime").timedelta(days=5)
                      if "过期" in name else __import__("datetime").timedelta(0))).isoformat()
        use = bad if "原生子代理" in name else agents
        rec = td / ("rec-" + re.sub(r"\W+", "", name))
        # 文本里的核对日用 d，判定日始终是今天——过期用例靠这个差值触发。
        rc, out = _run_text(tpl, today, agents=use, record_dir=rec if want == 1 else None,
                            text_date=d)
        good = rc == want and all(s in out for s in subs)
        if want == 1 and rec.is_dir():
            good = good and any(f.name.startswith("gate-violation-") for f in rec.iterdir())
        print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good
    # 席位表格式写法（| 列名 | 表）应与行式等价放行。
    tbl = GOOD.replace(
        "- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次\n"
        "- 兵部 | 通道: GPT-6.3 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期\n"
        "- 礼部 | 通道: Gemini | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期\n"
        "- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 待注册 | 重置: 订阅周期\n"
        "- 户部 | 通道: GLM-5.3 | 额度已核: {today} | 剩余: 81% | 重置: 白天/夜晚各一次",
        "| 席位 | 通道 | 额度已核 | 剩余 | 重置 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 工部 | MiniMax M4 | {today} | 78% | 12:00/00:00 |\n"
        "| 兵部 | GPT-6.3 | {today} | 订阅内 | 订阅周期 |\n"
        "| 礼部 | Gemini | {today} | 订阅内 | 订阅周期 |\n"
        "| 刑部 | Kimi K3.1 | {today} | 待注册 | 订阅周期 |\n"
        "| 户部 | GLM-5.3 | {today} | 81% | 12:00/00:00 |")
    rc, out = _run_text(tbl, today.isoformat(), agents=agents)
    good = rc == 0 and "放行" in out
    print(f"[自测] 席位表格式写法解析: 期望 0 实得 {rc} → {'PASS' if good else 'FAIL'}")
    ok = ok and good
    # 名册缺失 → 降级：放行但明标未接通（内置禁区仍生效）。
    rc, out = _run_text(GOOD, today.isoformat(), agents=None)
    good = rc == 0 and "名册未接通" in out
    print(f"[自测] 名册缺失降级明标未接通: 期望 0 实得 {rc} → {'PASS' if good else 'FAIL'}")
    ok = ok and good
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="派活前任务书闸门", add_help=False)
    ap.add_argument("task", nargs="?")
    ap.add_argument("--max-age-days", type=int, default=1)
    ap.add_argument("--today")
    ap.add_argument("--roster", default=os.environ.get("CONSOLE_AGENT_ROSTER",
                      str(BACKEND / "data" / "agent-roster.json")))
    ap.add_argument("--record-dir", default=os.environ.get("CONSOLE_DATA_DIR",
                      str(BACKEND / "data")) + "/receipts")
    ap.add_argument("--no-record", action="store_true")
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
    agents = load_agent_roster(args.roster)
    return run_check(p, args.max_age_days, today, agents=agents,
                     record_dir=None if args.no_record else args.record_dir)


if __name__ == "__main__":
    sys.exit(main())
