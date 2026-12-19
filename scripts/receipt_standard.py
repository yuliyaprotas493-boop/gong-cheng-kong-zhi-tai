#!/usr/bin/env python3
"""receipt_standard.py — 回执口径只读校验/规范化建议（2026-12-19 MiniMax编码5）。

痛点：各批回执口径不一（task_id 写批次名、evidence 绝对路径、result
写法五花八门、缺字段），靠人工核。既有工具各管一段：auto_backlog
issue-check 须绑账本承诺逐张校验、result 只查非空；deepseek_hardened
check-receipt 单张签前自验；receipt_sanitize 只查本机路径。本脚本补
「不绑账本的批量口径面」：对 receipts/ 全量只读扫描，统一口径分级
点名并给规范化建议，永不改回执、不改账本、不迁状态。

口径（新回执按此签，存量不合者点名不设祖父豁免、也不回改旧回执）：
  必填 schema/task_id/seat/result/at/evidence；notes 缺失 warn。
  schema 恰 console-receipt/v1；JSON 重复键/深嵌套/非对象 error。
  result 规范值恰 pass/conditional/reject；中文 通过/有条件通过/封驳
    为已认别名 warn 并给规范化建议；partial/conditional_pass/passed
    等白名单外写法 error（passed 不认别名：存量 0 张、四处口径只认
    中文三别名，与無條件通過等从严口径一致；auto_backlog
    PASS_WHITELIST 是 ready 分类另一层，不反推规范别名。限定口径
    写 notes/verdict，不进 result）。
  task_id 恰为承诺 id 形（字母数字开头、[A-Za-z0-9._-]、无空白）；
    非 AUTO- 前缀只记 info（可能是正规承诺 id，无账本不判错配）。
    给 --ledger 时另核 task_id 在账本、seat 对应账本审查席且不对
    应负责席：本地 slug↔中文席名全表（14 席含一席/二席区分）把
    seat 与账本席名各映射为 slug 集合，交集非空即对应；账本写无
    后缀工部/兵部/中书（或旧 slug gongbu/bingbu/zhongshu）按该部
    两席集合判定，自审同集合口径。不动 auto_backlog 共享判定。
  seat 规范 slug 见 SEAT_CANONICAL（与 seat_bindings.SEATS 同表）；
    旧别名（gongbu/bingbu/libu/中文席名等）warn 给建议，表外 error。
  at ISO 时刻可解析、不为未来（容差 300 秒，与 auto_backlog 同口径）；
    无时区 warn（按 Asia/Shanghai 解读）。
  evidence 非空数组、每条相对路径实存拒穿越——判定复用
    auto_backlog._evidence_errors 同一实现（三基准 workspace 根/
    仓库根/workspace/ 前缀，拒 ~/绝对/盘符/URL/反斜杠/../符号链接
    逃逸），不另设宽松口径；字符串形 evidence 本工具 error
    （口径收紧为数组，issue-check 仍容忍字符串形，明标差异）。
  conditions 若存在须字符串数组且每项非空；pass 时非空 error
    （结论与条件矛盾）；conditional/reject 缺 conditions 或为空
    warn（条件应结构化落 conditions，不只埋 notes）。
  未知字段 warn（已知可选字段表外）；同 task_id+seat 多张 info
    （重签合法，只提示核对哪张为准）。

退出码：0 无 error（warn/info 不拦，--strict 时 warn 亦退 1）/
1 有 error / 2 用法或路径不存在。坏 JSON 计 error 不崩整批。
用法：scripts/receipt_standard.py check [文件或目录...] [--json]
      [--strict] [--all] [--ledger backend/data/commitments.json]
      scripts/receipt_standard.py disposition [文件或目录...] [--json]
      [--ledger backend/data/commitments.json] [--now ISO]
      scripts/receipt_standard.py --selftest

disposition（2026-12-19 MiniMax编码6，存量处置只读分类）：对每张
error/warn 回执恰给一个主分类（覆盖断言：分类数=error+仅warn
张数、无遗漏无重复计数，断言不过 exit 2），永不回改旧回执、
不手改账本、不代签重签、不设祖父豁免。优先级：
  superseded：同 task_id+seat 有更晚无 error 回执，或同批次
    （batch_key 相同）已有更晚、同席、绑定账本且无 error 的
    回执，或同 task_id 账本审查席已换席且旧 seat 与现审查席
    不符、已有更晚无 error 且 seat=现审查席的绑定回执（依据
    same_task_id_ledger_reviewer，MiniMax编码7 核账修复：旧件
    重签亦无法绑定、不得虚增重签队列；同批次不放宽跨席）
    （warn 允许但明标 superseded_by.warnings；监督任务与
    审查席自有任务不作 superseder，同批依据明标 same_batch
    与 same_task_id 区分）。旧件保留为历史、不再作迁完成依据。
  result_remap_needs_resign：result 白名单外且有规范建议
    （partial/conditional_pass→conditional，限定口径入 notes），
    明标须原审查席真审重签才生效，工具不改件。
  needs_resign：其余 error（含账本错配）。账本错配按批次键/
    登记 id/审查席对应给候选承诺 id+核对依据+置信度（候选
    排除监督任务与审查席自有任务，审查席不符明标；置信按与
    相邻候选最小分差判定，同分/分差≤10 一律 ambiguous 且不得
    high，high 仅唯一最高且领先>10）；找不到候选明标
    no_ledger_match。
    工具只列重签队列，不代签。
  warn_accept_historical：仅 warn（别名/conditions_missing/
    notes_missing 等）历史接受、不回改，新签按规范。
另逐组判定 duplicate_task_seat 现行依据（最新无 error 者为准；
结论变化/无合格者/最新件不合格/同刻并列异结论逐项明标，
同刻按解析后时刻判（+08/Z 异写法同刻同组）异结论为
ambiguous）。跑前后对回执+账本做 sha256
核对，不一致 exit 2 fail-closed。disposition exit 码：
0 无重签队列且无 ambiguous 重复组 / 1 有重签队列或 ambiguous
重复组 / 2 用法、路径/账本读不了、覆盖断言或 hash 核对失败。
宿主自动触发未接通（无 cron/hook/CI 步自动跑），靠签发者与巡检执行；
不替代 issue-check 全绑定校验与 receipt_sanitize 脱敏检查。
"""
import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_backlog as ab  # noqa: E402  同仓复用 evidence/at/seat 口径

CST = timezone(timedelta(hours=8), "Asia/Shanghai")
REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent

REQUIRED = ("schema", "task_id", "seat", "result", "at", "evidence")
KNOWN_OPTIONAL = {"notes", "conditions", "kind", "verdict", "conclusion",
                  "checks", "scope", "unclosed", "review", "route",
                  "glm", "heartbeat"}
RESULT_CANONICAL = {"pass", "conditional", "reject"}
# 别名表恰中文三别名（C2 返工删 passed，理由见 docstring）。
RESULT_ALIASES = {"通过": "pass", "有条件通过": "conditional",
                  "封驳": "reject"}
# 与 seat_bindings.SEATS 同表（14 席 slug）；本地 slug↔中文席名全表
# （C1 返工：不复用 auto_backlog.norm_seat 旧别名表，它只通 4/14 席）。
SEAT_LEDGER_NAME = {"muse": "Muse", "taizi": "太子",
                    "zhongshu-1": "中书一席", "zhongshu-2": "中书二席",
                    "menxia": "门下", "shangshu": "尚书",
                    "libu-li": "吏部", "hubu": "户部", "libu-li2": "礼部",
                    "bingbu-1": "兵部一席", "bingbu-2": "兵部二席",
                    "xingbu": "刑部", "gongbu-1": "工部一席",
                    "gongbu-2": "工部二席"}
SEAT_CANONICAL = set(SEAT_LEDGER_NAME)
# 无后缀部名/旧 slug -> 该部两席集合（账本写「工部」时任一席可对）。
SEAT_GROUP = {"工部": {"gongbu-1", "gongbu-2"},
              "gongbu": {"gongbu-1", "gongbu-2"},
              "兵部": {"bingbu-1", "bingbu-2"},
              "bingbu": {"bingbu-1", "bingbu-2"},
              "中书": {"zhongshu-1", "zhongshu-2"},
              "zhongshu": {"zhongshu-1", "zhongshu-2"}}
SEAT_ALIAS_SUGGEST = {"gongbu": "gongbu-1/gongbu-2",
                      "bingbu": "bingbu-1/bingbu-2",
                      "libu": "libu-li", "libu-rites": "libu-li2",
                      "zhongshu": "zhongshu-1/zhongshu-2",
                      **{name: slug for slug, name
                         in SEAT_LEDGER_NAME.items()},
                      "工部": "gongbu-1/gongbu-2",
                      "兵部": "bingbu-1/bingbu-2",
                      "中书": "zhongshu-1/zhongshu-2"}


def seat_slug_set(v):
    """席位任一写法 -> 规范 slug 集合（未知 {原值}，空 set()）。

    规范 slug/中文席名/旧单席别名 libu·libu-rites -> 单席集合；
    无后缀部名/旧部 slug -> 该部两席集合。账本绑定与自审判定
    均以两集合交集非空为「对应」，一席/二席不互通。
    """
    s = v.strip() if isinstance(v, str) else ""
    if not s:
        return set()
    if s in SEAT_GROUP:
        return set(SEAT_GROUP[s])
    low = s.lower()
    if low in SEAT_GROUP:
        return set(SEAT_GROUP[low])
    if low in SEAT_CANONICAL:
        return {low}
    for slug, name in SEAT_LEDGER_NAME.items():
        if s == name or low == name.lower():
            return {slug}
    if low == "libu":
        return {"libu-li"}
    if low == "libu-rites":
        return {"libu-li2"}
    return {s}
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def canonical_result(v):
    if v in RESULT_CANONICAL:
        return v
    return RESULT_ALIASES.get(v)


def check_doc(doc, now=None, workspace_root=None, repo_root=None,
              ledger_by_id=None):
    """返回 (errors, warnings, infos)，每项 (code, detail)。只读。"""
    errs, warns, infos = [], [], []
    if not isinstance(doc, dict):
        return [("not_object", "回执 JSON 非对象")], warns, infos
    for f in REQUIRED:
        if f not in doc:
            errs.append(("missing_field", f"缺必填字段 {f}"))
    if "schema" in doc and doc["schema"] != "console-receipt/v1":
        errs.append(("bad_schema", f"schema={doc['schema']!r} 须 console-receipt/v1"))
    tid = doc.get("task_id")
    if "task_id" in doc:
        if not isinstance(tid, str) or not TASK_ID_RE.match(tid):
            errs.append(("bad_task_id",
                         f"task_id={tid!r} 须承诺 id 形（字母数字开头、"
                         "[A-Za-z0-9._-]、无空白；批次名/自由文本不算绑定）"))
        elif not tid.startswith("AUTO-"):
            infos.append(("task_id_non_auto",
                          f"task_id={tid} 非 AUTO- 前缀（无账本不判错配，"
                          "给 --ledger 核绑定）"))
    seat = doc.get("seat")
    if "seat" in doc:
        if not isinstance(seat, str) or not seat.strip():
            errs.append(("bad_seat", f"seat={seat!r} 须审查席 slug 非空字符串"))
        elif seat in SEAT_CANONICAL:
            pass
        elif seat in SEAT_ALIAS_SUGGEST:
            warns.append(("seat_alias",
                          f"seat={seat} 为旧别名，规范 slug 用 "
                          f"{SEAT_ALIAS_SUGGEST[seat]}"))
        elif ab.norm_seat(seat) in ab.SEAT_SLUGS or seat in ab.SEAT_ALIASES:
            warns.append(("seat_alias",
                          f"seat={seat} 非规范 slug，改用席位 slug"
                          "（如 xingbu/menxia）"))
        else:
            errs.append(("unknown_seat", f"seat={seat!r} 不在 14 席 slug 表内"))
    result = doc.get("result")
    canon = canonical_result(result) if isinstance(result, str) else None
    if "result" in doc:
        if result in RESULT_CANONICAL:
            pass
        elif result in RESULT_ALIASES:
            warns.append(("result_alias",
                          f"result={result} 为已认别名，规范值写 "
                          f"{RESULT_ALIASES[result]}"))
        else:
            errs.append(("result_not_whitelisted",
                         f"result={result!r} 不在白名单 pass/conditional/"
                         "reject（别名 通过/有条件通过/封驳）；partial/"
                         "conditional_pass/passed 等写法改规范值，"
                         "限定口径写 notes/verdict"))
    if "at" in doc:
        at_raw = doc["at"]
        at = ab.parse_at(at_raw) if isinstance(at_raw, str) else None
        if at is None:
            errs.append(("bad_at", f"at={at_raw!r} 不可解析（须 ISO 时刻）"))
        else:
            if not re.search(r"(Z|[+-]\d\d:\d\d)$", at_raw.strip()):
                warns.append(("at_no_tz",
                              f"at={at_raw} 无时区（按 Asia/Shanghai 解读，"
                              "规范写法带 +08:00）"))
            now = now or datetime.now(CST)
            if now.tzinfo is None:
                now = now.replace(tzinfo=CST)
            if at > now + ab.AT_FUTURE_TOLERANCE:
                errs.append(("at_future",
                             f"at={at_raw} 为未来时刻（容差 "
                             f"{int(ab.AT_FUTURE_TOLERANCE.total_seconds())} 秒）"))
    if "evidence" in doc:
        ev = doc["evidence"]
        if isinstance(ev, str):
            errs.append(("evidence_not_list",
                         "evidence 须非空数组，字符串形不合口径"))
        elif not isinstance(ev, list) or not ev:
            errs.append(("evidence_empty", "evidence 须非空数组"))
        else:
            if len(set(map(str, ev))) != len(ev):
                warns.append(("evidence_duplicate", "evidence 有重复条目"))
            for e in ab._evidence_errors(
                    ev, workspace_root or WORKSPACE_ROOT,
                    repo_root or REPO_ROOT):
                errs.append(("evidence_invalid", e))
    cond = doc.get("conditions")
    if "conditions" in doc:
        if not isinstance(cond, list) or \
                any(not isinstance(c, str) or not c.strip() for c in cond):
            errs.append(("conditions_malformed",
                         "conditions 须字符串数组且每项非空"))
            cond = None
    if canon == "pass" and isinstance(cond, list) and cond:
        errs.append(("pass_with_conditions",
                     "result=pass 但 conditions 非空（结论与条件矛盾；"
                     "有未闭条件改 conditional）"))
    if canon in ("conditional", "reject") and not cond:
        warns.append(("conditions_missing",
                      f"result={result} 但 conditions 缺失/为空"
                      "（条件/返工改法应结构化落 conditions）"))
    if "notes" not in doc:
        warns.append(("notes_missing", "缺 notes（结论限定口径写 notes）"))
    elif not isinstance(doc["notes"], str):
        errs.append(("notes_not_str", "notes 须字符串"))
    unknown = sorted(set(doc) - set(REQUIRED) - KNOWN_OPTIONAL)
    if unknown:
        warns.append(("unknown_field", f"未知字段 {','.join(unknown)}"))
    if ledger_by_id is not None and isinstance(tid, str):
        it = ledger_by_id.get(tid)
        if it is None:
            errs.append(("task_id_not_in_ledger",
                         f"task_id={tid} 账本无此承诺 id（批次名错配；"
                         "改法：审查席真审后重签绑定回执）"))
        else:
            reviewer, owner = it.get("审查席"), it.get("负责席")
            seat_set = seat_slug_set(seat)
            if reviewer and not seat_set & seat_slug_set(reviewer):
                errs.append(("seat_mismatch_ledger",
                             f"seat={seat!r} 与账本审查席 {reviewer!r} 不对应"))
            if owner and seat_set & seat_slug_set(owner):
                errs.append(("seat_is_owner",
                             f"seat 与负责席同为 {owner}，自审禁止"))
    return errs, warns, infos


def load_doc(path):
    """读回执；重复键/坏 JSON/深嵌套返回 (None, code, detail)。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except Exception as e:
        return None, "unreadable", str(e)[:120]
    dup = []

    def hook(pairs):
        seen = set()
        for k, _ in pairs:
            if k in seen:
                dup.append(k)
            seen.add(k)
        return dict(pairs)
    try:
        doc = json.loads(text, object_pairs_hook=hook)
    except RecursionError:
        return None, "bad_json", "JSON 嵌套过深"
    except Exception as e:
        return None, "bad_json", str(e)[:120]
    if dup:
        return doc, "duplicate_key", f"JSON 重复键 {','.join(sorted(set(dup)))}"
    return doc, None, None


def _display(p):
    """显示路径相对 workspace 根（不把本机绝对路径带进报告）。"""
    try:
        return str(Path(p).resolve().relative_to(WORKSPACE_ROOT.resolve()))
    except Exception:
        return Path(p).name


def scan(paths, now=None, workspace_root=None, repo_root=None,
         ledger_by_id=None):
    rows = []
    for p in paths:
        doc, code, detail = load_doc(p)
        if doc is None:
            rows.append({"file": _display(p), "task_id": None, "seat": None,
                         "result": None, "canonical_result": None,
                         "at": None,
                         "errors": [(code, detail)], "warnings": [],
                         "infos": []})
            continue
        errs, warns, infos = check_doc(
            doc, now=now, workspace_root=workspace_root,
            repo_root=repo_root, ledger_by_id=ledger_by_id)
        if code:
            errs = [(code, detail)] + errs
        rows.append({"file": _display(p),
                     "task_id": doc.get("task_id") if isinstance(doc, dict) else None,
                     "seat": doc.get("seat") if isinstance(doc, dict) else None,
                     "result": doc.get("result") if isinstance(doc, dict) else None,
                     "canonical_result": canonical_result(doc.get("result"))
                     if isinstance(doc, dict) else None,
                     "at": doc.get("at") if isinstance(doc, dict) else None,
                     "errors": errs, "warnings": warns, "infos": infos})
    return rows


def summarize(rows):
    ec, wc, ic = Counter(), Counter(), Counter()
    for r in rows:
        ec.update(c for c, _ in r["errors"])
        wc.update(c for c, _ in r["warnings"])
        ic.update(c for c, _ in r["infos"])
    pair = Counter((r["task_id"], r["seat"]) for r in rows
                   if r["task_id"] and r["seat"])
    return {
        "total": len(rows),
        "ok": sum(1 for r in rows if not r["errors"] and not r["warnings"]),
        "with_errors": sum(1 for r in rows if r["errors"]),
        "with_warnings_only": sum(1 for r in rows
                                  if r["warnings"] and not r["errors"]),
        "error_codes": dict(ec.most_common()),
        "warning_codes": dict(wc.most_common()),
        "info_codes": dict(ic.most_common()),
        "result_counts": dict(Counter(str(r["result"]) for r in rows)
                              .most_common()),
        "canonical_result_counts": dict(
            Counter(str(r["canonical_result"]) for r in rows).most_common()),
        # 确定性排序：count 降序、同 count 按 task_id/seat（DeepSeek 路2 采纳）
        "duplicate_task_seat": [
            {"task_id": k[0], "seat": k[1], "count": v}
            for k, v in sorted(pair.items(),
                               key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
            if v > 1],
    }


def collect_paths(args):
    paths = []
    for a in args or [str(REPO_ROOT / "receipts")]:
        p = Path(a)
        if not p.exists():
            return None, a
        if p.is_dir():
            paths.extend(sorted(p.glob("*.json")))
        else:
            paths.append(p)
    return paths, None


# ---- disposition：存量 error/warn 只读处置分类（MiniMax编码6） ----
RESULT_REMAP = {
    "partial": ("conditional",
                "partial→conditional，限定口径（哪部分通过/未闭什么）"
                "入 notes，未闭项入 conditions"),
    "conditional_pass": ("conditional",
                         "conditional_pass→conditional，未闭条件入 "
                         "conditions、限定口径入 notes"),
}
_BATCH_EXCLUDE_STEMS = {"auto", "backfill", "supervisor", "sup",
                        "xingbu", "menxia", "gongbu", "bingbu",
                        "zhongshu", "libu", "hubu", "taizi", "muse",
                        "a", "b", "r", "v"}
_SEAT_STEMS = {"xingbu", "menxia", "gongbu", "bingbu", "zhongshu",
               "libu", "hubu", "taizi", "muse", "shangshu"}
_STAGE_TOKENS = {"rework", "recheck", "final", "r2", "re"}


def _norm_tokens(s):
    if not isinstance(s, str):
        return []
    s = s.lower().replace("frontend", "fe").replace("xuexi", "learn")
    return re.findall(r"[a-z0-9]+", s)


def batch_key(task_id):
    """批次键：首个字母+数字 token（fe12/learn11/guide2/rust13）。

    frontend→fe、xuexi→learn 归一；纯日期 token（1219/20261219）
    与席位/前缀词干（auto/xingbu/gongbu 等）跳过。找不到 None。
    （DeepSeek 路2 代码亲核 assert 8/8 后采纳，扩排除词干表。）
    """
    for tok in _norm_tokens(task_id):
        m = re.fullmatch(r"([a-z]+)([0-9]+)", tok)
        if m and m.group(1) not in _BATCH_EXCLUDE_STEMS:
            return tok
    return None


def _is_supervisor_task(task_id):
    toks = _norm_tokens(task_id)
    return "supervisor" in toks or "sup" in toks


def _own_task_seat(task_id):
    """AUTO-xingbu-fe19 形：首个实义 token 是席位词=该席自有任务。"""
    for tok in _norm_tokens(task_id):
        if tok in ("auto", "backfill"):
            continue
        return tok if tok in _SEAT_STEMS else None
    return None


def _row_at(row):
    return ab.parse_at(row["at"]) if isinstance(row.get("at"), str) \
        else None


def _find_superseder(row, rows, ledger_by_id):
    """更晚、无 error 的合格回执（同 task_id/同批次绑定/换席绑定）。

    一般须同席；唯一跨席例外（MiniMax编码7）：同 task_id 在
    账本、旧 seat 与账本现审查席不符、后件 seat=现审查席——
    旧件重签亦无法绑定，现行依据为后件。监督任务/审查席自有
    任务不作 superseder；同批次须有账本且 superseder 的
    task_id 在账本（绑定证明），无账本只认同 task_id 同席。
    返回 (superseder_row, basis) 或 (None, None)。
    """
    at = _row_at(row)
    if at is None or not row.get("seat"):
        return None, None
    bk = batch_key(row.get("task_id"))
    best = {}  # basis -> (key, row)；同 task_id 依据优先于同批次
    for o in rows:
        if o is row or o["errors"] or not o.get("canonical_result"):
            continue
        oat = _row_at(o)
        if oat is None or oat <= at:
            continue
        same_seat = bool(seat_slug_set(row["seat"])
                         & seat_slug_set(o.get("seat")))
        if _is_supervisor_task(o.get("task_id")) \
                or _own_task_seat(o.get("task_id")):
            continue
        if o.get("task_id") and o["task_id"] == row.get("task_id") \
                and same_seat:
            basis = "same_task_id"
        elif o.get("task_id") and o["task_id"] == row.get("task_id") \
                and ledger_by_id is not None \
                and o["task_id"] in ledger_by_id:
            reviewer = (ledger_by_id[o["task_id"]] or {}).get("审查席")
            if not (seat_slug_set(o.get("seat"))
                    & seat_slug_set(reviewer)) \
                    or seat_slug_set(row["seat"]) \
                    & seat_slug_set(reviewer):
                continue
            basis = "same_task_id_ledger_reviewer"
        elif same_seat and bk and ledger_by_id is not None \
                and batch_key(o.get("task_id")) == bk \
                and o.get("task_id") in ledger_by_id:
            basis = "same_batch_ledger_bound"
        else:
            continue
        key = (oat, o["file"])
        if basis not in best or key > best[basis][0]:
            best[basis] = (key, o)
    for basis in ("same_task_id", "same_task_id_ledger_reviewer",
                  "same_batch_ledger_bound"):
        if basis in best:
            return best[basis][1], basis
    return None, None


def ledger_candidates(row, ledger_items, limit=3):
    """账本错配候选承诺：批次键/登记id/审查席对应打分，只列不签。

    排除监督任务与审查席自有任务（负责席=回执 seat）；审查席
    不符不排除但扣分明标。无批次键命中且无登记 id 精确命中
    即无候选（调用方明标 no_ledger_match），不靠字面相似硬凑。
    """
    tid = row.get("task_id")
    if not isinstance(tid, str) or not ledger_items:
        return []
    bk = batch_key(tid)
    rtoks = set(_norm_tokens(tid))
    out = []
    for it in ledger_items:
        if not isinstance(it, dict) or not it.get("id"):
            continue
        cid, reg = it["id"], it.get("登记id") or ""
        if _is_supervisor_task(cid) or _is_supervisor_task(reg):
            if not _is_supervisor_task(tid):
                continue
        owner, reviewer = it.get("负责席"), it.get("审查席")
        if owner and seat_slug_set(row.get("seat")) \
                & seat_slug_set(owner):
            continue  # 审查席自有任务，不是被审承诺
        ctoks, gtoks = set(_norm_tokens(cid)), set(_norm_tokens(reg))
        exact_reg = bool(reg) and tid.lower() in (
            reg.lower(), ("AUTO-" + reg).lower())
        bk_hit = bool(bk) and (bk in ctoks or bk in gtoks)
        if not bk_hit and not exact_reg:
            continue
        score, basis = 0, []
        if bk and bk in ctoks:
            score += 30
            basis.append(f"批次键 {bk} 命中承诺 id")
        if bk and bk in gtoks:
            score += 25
            basis.append(f"批次键 {bk} 命中登记 id {reg}")
        if exact_reg:
            score += 50
            basis.append(f"task_id 与登记 id {reg} 精确对应")
        if reviewer and seat_slug_set(row.get("seat")) \
                & seat_slug_set(reviewer):
            score += 40
            basis.append(f"账本审查席 {reviewer} 与回执 seat "
                         f"{row.get('seat')} 对应")
        else:
            score -= 20
            basis.append(f"账本审查席 {reviewer!r} 与回执 seat "
                         f"{row.get('seat')!r} 不对应（重签前须核对"
                         "审查席口径，不得直接绑定）")
        shared = (rtoks & (ctoks | gtoks)) - _BATCH_EXCLUDE_STEMS \
            - {bk, "20261219", "1219"}
        shared = {t for t in shared if not t.isdigit()}
        if shared:
            score += min(15, 5 * len(shared))
            basis.append(f"共有词 {','.join(sorted(shared))}")
        cand_stage = bool((ctoks | gtoks) & _STAGE_TOKENS) or \
            any(re.fullmatch(r"rework\d+|final\d+", t)
                for t in ctoks | gtoks)
        row_stage = bool(rtoks & _STAGE_TOKENS) or \
            any(re.fullmatch(r"rework\d+|final\d+", t) for t in rtoks)
        if cand_stage and not row_stage:
            score -= 10
            basis.append("候选为返工/复核阶段承诺，回执为原审阶段"
                         "（阶段不符，降分）")
        if score < 20:
            continue
        out.append({"id": cid, "score": score, "basis": basis,
                    "reviewer": reviewer, "owner": owner,
                    "status": it.get("状态"), "登记id": reg or None})
    out.sort(key=lambda c: (-c["score"], c["id"]))
    # C1 返工（刑部 conditional）：置信/ambiguous 按与相邻（前/后）
    # 候选的最小分差判定——原只看下一名、末位 gap=99，三同分末位
    # 误标 high 且 ambiguous=false。同分/分差≤10 一律 ambiguous
    # 且不得 high；high 仅唯一最高（i=0）且 score≥90 且领先第二名
    # >10（单候选无第二名视为唯一最高）。全表算完再截断 limit，
    # 末位与截断外下一名的近分不漏标。
    for i, c in enumerate(out):
        gaps = []
        if i > 0:
            gaps.append(out[i - 1]["score"] - c["score"])
        if i + 1 < len(out):
            gaps.append(c["score"] - out[i + 1]["score"])
        min_gap = min(gaps) if gaps else None
        c["ambiguous_with_next"] = min_gap is not None and min_gap <= 10
        lead = gaps[-1] if i == 0 and gaps else None
        c["confidence"] = "high" if i == 0 and c["score"] >= 90 \
            and (lead is None or lead > 10) \
            else "medium" if c["score"] >= 50 else "low"
    return out[:limit]


def _duplicate_groups(rows):
    """同 task_id+seat 多张逐组判定现行依据与冲突。"""
    groups = []
    for g in summarize(rows)["duplicate_task_seat"]:
        members = [r for r in rows if r["task_id"] == g["task_id"]
                   and r["seat"] == g["seat"]]
        members.sort(key=lambda r: (_row_at(r) or
                                    datetime.min.replace(tzinfo=CST),
                                    r["file"]))
        qualified = [r for r in members if not r["errors"]]
        current = qualified[-1] if qualified else members[-1]
        flags = []
        if not qualified:
            flags.append("none_qualified")
        canon = {r["canonical_result"] for r in members
                 if r["canonical_result"]}
        if len(canon) > 1:
            flags.append("result_change")
        if members[-1] is not current:
            flags.append("latest_not_qualified")
        if current["warnings"]:
            flags.append("current_has_warnings")
        # 同刻并列且结论异：现行依据真歧义，须人工核定。C2 返工
        # （刑部 conditional）：by_at 键为解析后时刻（UTC），同一
        # 时刻 +08/Z 等异时区写法同组——原按 at 字符串分组漏报；
        # 解析失败件（已有 bad_at error）不并组。
        by_at = {}
        for r in qualified:
            rat = _row_at(r)
            if rat is not None:
                by_at.setdefault(rat.astimezone(timezone.utc),
                                 set()).add(r["canonical_result"])
        ambiguous = any(len(v) > 1 for v in by_at.values())
        if ambiguous:
            flags.append("same_at_tie_diff_result")
        groups.append({
            "task_id": g["task_id"], "seat": g["seat"],
            "count": g["count"],
            "members": [{"file": r["file"], "at": r.get("at"),
                         "result": r["result"],
                         "canonical_result": r["canonical_result"],
                         "error_codes": [c for c, _ in r["errors"]],
                         "warning_codes": [c for c, _ in r["warnings"]]}
                        for r in members],
            "current_basis": current["file"],
            "current_basis_qualified": bool(qualified),
            "flags": flags, "ambiguous": ambiguous,
            "verdict": ("无合格件，最新件仅为暂定依据，须重签"
                        if not qualified else
                        "最新无 error 件为现行依据"
                        + ("，结论曾变化（复核进展）"
                           if "result_change" in flags else "")
                        + ("，同 at 并列异结论须人工核定"
                           if ambiguous else "")),
        })
    return groups


def build_disposition(rows, ledger_by_id=None, ledger_items=None):
    """error/warn 每张恰一个主分类；覆盖断言不过抛 ValueError。"""
    items = []
    for row in rows:
        if not row["errors"] and not row["warnings"]:
            continue
        ecodes = [c for c, _ in row["errors"]]
        wcodes = [c for c, _ in row["warnings"]]
        sup, basis = _find_superseder(row, rows, ledger_by_id)
        remap = None
        if row.get("result") in RESULT_REMAP \
                and "result_not_whitelisted" in ecodes:
            suggested, note = RESULT_REMAP[row["result"]]
            remap = {"from": row["result"], "suggested": suggested,
                     "notes_requirement": note, "must_resign": True}
        cands, match_status = [], "not_applicable"
        if "task_id_not_in_ledger" in ecodes:
            if ledger_items is None:
                match_status = "ledger_not_provided"
            else:
                cands = ledger_candidates(row, ledger_items)
                match_status = "candidate_found" if cands \
                    else "no_ledger_match"
        if sup is not None:
            cat, resign = "superseded", False
            nxt = ("旧件保留为历史、不再作为迁完成依据；现行依据见 "
                   "superseded_by，不重签不回改")
        elif remap is not None:
            cat, resign = "result_remap_needs_resign", True
            nxt = (f"原审查席真审后重签：result 改规范值 "
                   f"{remap['suggested']}（{remap['notes_requirement']}）"
                   + ("；同时绑定候选承诺 id" if cands else
                      "；账本候选见 ledger_candidates/"
                      "ledger_match_status")
                   + "。工具不改件，重签前不生效")
        elif row["errors"]:
            cat, resign = "needs_resign", True
            if "missing_field" in ecodes and not (
                    row.get("task_id") and row.get("seat")
                    and row.get("result")):
                # MiniMax编码7 核账：误放 receipts/ 的真派原始输出
                # 等非回执件无 task/seat/result，重签无从签起
                nxt = ("疑非回执件（必填字段缺失）：先核归属——"
                       "误放的原始输出等由落盘方移出 receipts/，"
                       "或补全为规范回执；不得按重签队列代签/回改"
                       "冒充绑定，核清前不生效")
            else:
                nxt = ("原审查席真审后重签绑定回执（task_id=承诺 id）；"
                       "候选见 ledger_candidates，"
                       "no_ledger_match 者先核对承诺是否入账/批次归属，"
                       "不得手改账本或旧回执冒充绑定")
        else:
            cat, resign = "warn_accept_historical", False
            nxt = "仅 warn 历史接受、不回改；新签按规范口径"
        items.append({
            "file": row["file"], "task_id": row.get("task_id"),
            "seat": row.get("seat"), "result": row.get("result"),
            "canonical_result": row.get("canonical_result"),
            "at": row.get("at"), "error_codes": ecodes,
            "warning_codes": wcodes, "disposition": cat,
            "next_action": nxt, "resign_queue": resign,
            "superseded_by": ({"file": sup["file"],
                               "task_id": sup.get("task_id"),
                               "result": sup.get("result"),
                               "at": sup.get("at"),
                               "warning_codes":
                                   [c for c, _ in sup["warnings"]],
                               "basis": basis}
                              if sup is not None else None),
            "result_remap": remap,
            "ledger_candidates": cands,
            "ledger_match_status": match_status,
        })
    check = summarize(rows)
    expect = check["with_errors"] + check["with_warnings_only"]
    files = [i["file"] for i in items]
    if len(items) != expect or len(set(files)) != len(files):
        raise ValueError(
            f"disposition 覆盖断言失败：分类 {len(items)} 张，"
            f"error+仅warn 应 {expect} 张，文件去重 {len(set(files))}")
    counts = Counter(i["disposition"] for i in items)
    groups = _duplicate_groups(rows)
    return {
        "summary": {
            "total": check["total"], "ok": check["ok"],
            "with_errors": check["with_errors"],
            "with_warnings_only": check["with_warnings_only"],
            "classified": len(items),
            "disposition_counts": dict(counts.most_common()),
            "resign_queue_count": sum(1 for i in items
                                      if i["resign_queue"]),
            "duplicate_group_count": len(groups),
            "ambiguous_duplicate_groups":
                sum(1 for g in groups if g["ambiguous"]),
            "coverage": {"error_warn_rows": expect,
                         "classified": len(items),
                         "unclassified": 0, "double_counted": 0},
        },
        "check_summary": check,
        "items": items,
        "duplicate_groups": groups,
    }


def _hash_files(paths, ledger_path=None):
    h = hashlib.sha256()
    for p in sorted(str(x) for x in paths):
        h.update(Path(p).name.encode())
        h.update(Path(p).read_bytes())
    if ledger_path:
        h.update(b"ledger:")
        h.update(Path(ledger_path).read_bytes())
    return h.hexdigest()


def cmd_disposition(a):
    paths, missing = collect_paths(a.paths)
    if missing:
        print(f"路径不存在: {missing}", file=sys.stderr)
        return 2
    ledger_by_id, ledger_items = None, None
    if a.ledger:
        try:
            doc, ledger_by_id = ab.load_ledger(a.ledger)
            ledger_items = doc.get("commitments") or []
        except Exception as e:
            print(f"账本读不了: {e}", file=sys.stderr)
            return 2
    now = ab.parse_at(a.now) if a.now else None
    if a.now and now is None:
        print(f"--now 不可解析: {a.now}", file=sys.stderr)
        return 2
    try:
        hash_before = _hash_files(paths, a.ledger)
        rows = scan(paths, now=now, ledger_by_id=ledger_by_id)
        disp = build_disposition(rows, ledger_by_id, ledger_items)
        hash_after = _hash_files(paths, a.ledger)
    except Exception as e:
        print(f"disposition 失败（fail-closed）: {e}", file=sys.stderr)
        return 2
    unchanged = hash_before == hash_after
    disp["read_only_check"] = {"sha256_before": hash_before,
                               "sha256_after": hash_after,
                               "unchanged": unchanged,
                               "scope": "回执文件+账本（若给）"}
    disp["exit_code_meaning"] = (
        "0 无重签队列且无 ambiguous 重复组 / 1 有重签队列或 "
        "ambiguous 重复组 / 2 用法、路径/账本读不了、覆盖断言"
        "或 hash 核对失败")
    if a.json:
        print(json.dumps(disp, ensure_ascii=False, indent=1))
    else:
        s = disp["summary"]
        print(f"合计 {s['total']} 张：合格 {s['ok']}、仅 warn "
              f"{s['with_warnings_only']}、error {s['with_errors']}；"
              f"已分类 {s['classified']}（覆盖 "
              f"{s['coverage']['error_warn_rows']}，无遗漏无重复）")
        print(f"处置分类 {s['disposition_counts']}；重签队列 "
              f"{s['resign_queue_count']} 张")
        for i in disp["items"]:
            extra = ""
            if i["superseded_by"]:
                extra = (f" superseded_by={i['superseded_by']['file']}"
                         f"({i['superseded_by']['basis']})")
            elif i["ledger_candidates"]:
                c = i["ledger_candidates"][0]
                extra = (f" 候选={c['id']}(score={c['score']},"
                         f"{c['confidence']})")
            elif i["ledger_match_status"] == "no_ledger_match":
                extra = " no_ledger_match"
            print(f"[{i['disposition']}] {i['file']} "
                  f"task_id={i['task_id']} result={i['result']} "
                  f"errors={i['error_codes']} warns={i['warning_codes']}"
                  f"{extra}")
            print(f"  下一步：{i['next_action']}")
        for g in disp["duplicate_groups"]:
            print(f"重复组 {g['task_id']}+{g['seat']} x{g['count']}："
                  f"现行依据 {g['current_basis']} flags={g['flags']} "
                  f"{g['verdict']}")
        print(f"只读核对 sha256 不变={unchanged}")
    if not unchanged:
        print("hash 核对失败：回执/账本在跑动期间被改动，"
              "结果不可信", file=sys.stderr)
        return 2
    if disp["summary"]["resign_queue_count"] \
            or disp["summary"]["ambiguous_duplicate_groups"]:
        return 1
    return 0


def cmd_check(a):
    paths, missing = collect_paths(a.paths)
    if missing:
        print(f"路径不存在: {missing}", file=sys.stderr)
        return 2
    ledger_by_id = None
    if a.ledger:
        try:
            _, ledger_by_id = ab.load_ledger(a.ledger)
        except Exception as e:
            print(f"账本读不了: {e}", file=sys.stderr)
            return 2
    now = ab.parse_at(a.now) if a.now else None
    if a.now and now is None:
        print(f"--now 不可解析: {a.now}", file=sys.stderr)
        return 2
    rows = scan(paths, now=now, ledger_by_id=ledger_by_id)
    summary = summarize(rows)
    if a.json:
        print(json.dumps({"summary": summary, "rows": [
            {**r, "errors": [list(x) for x in r["errors"]],
             "warnings": [list(x) for x in r["warnings"]],
             "infos": [list(x) for x in r["infos"]]} for r in rows]},
            ensure_ascii=False, indent=1))
    else:
        for r in rows:
            if not (r["errors"] or r["warnings"]) and not a.all:
                continue
            print(f"{r['file']} task_id={r['task_id']} seat={r['seat']} "
                  f"result={r['result']}")
            for lvl in ("errors", "warnings", "infos"):
                for code, detail in r[lvl]:
                    print(f"  {lvl[:-1]} {code}: {detail}")
        print(f"合计 {summary['total']} 张：口径合格 {summary['ok']}、"
              f"仅 warn {summary['with_warnings_only']}、"
              f"error {summary['with_errors']}")
        print(f"result 分布 {summary['result_counts']}；"
              f"规范化后 {summary['canonical_result_counts']}")
        if summary["error_codes"]:
            print(f"error 码 {summary['error_codes']}")
        if summary["warning_codes"]:
            print(f"warn 码 {summary['warning_codes']}")
        if summary["info_codes"]:
            print(f"info 码 {summary['info_codes']}")
        if summary["duplicate_task_seat"]:
            print(f"同 task_id+seat 多张 {summary['duplicate_task_seat']}")
    if summary["with_errors"]:
        return 1
    if a.strict and summary["with_warnings_only"]:
        return 1
    return 0


def selftest():
    fails = []

    def chk(name, cond):
        print(("PASS " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "workspace"
        repo = ws / "console-cloud-latest"
        (repo / "receipts").mkdir(parents=True)
        (ws / "ev.md").write_text("x", encoding="utf-8")
        now = ab.parse_at("2026-12-19T22:00:00+08:00")
        good = {"schema": "console-receipt/v1",
                "task_id": "AUTO-demo-a-1219", "seat": "xingbu",
                "result": "pass", "at": "2026-12-19T21:00:00+08:00",
                "evidence": ["ev.md"], "notes": "ok", "conditions": []}

        def codes(doc, **kw):
            e, w, i = check_doc(doc, now=now, workspace_root=ws,
                                repo_root=repo, **kw)
            return ({c for c, _ in e}, {c for c, _ in w},
                    {c for c, _ in i})

        e, w, i = codes(good)
        chk("good clean", not e and not w and not i)
        d = dict(good); del d["seat"]
        chk("missing seat", "missing_field" in codes(d)[0])
        d = dict(good, schema="v2")
        chk("bad schema", "bad_schema" in codes(d)[0])
        d = dict(good, result="partial")
        chk("partial error", "result_not_whitelisted" in codes(d)[0])
        d = dict(good, result="conditional_pass")
        chk("conditional_pass error",
            "result_not_whitelisted" in codes(d)[0])
        d = dict(good, result="有条件通过", conditions=["c1"])
        e, w, _ = codes(d)
        chk("alias warn only", not e and "result_alias" in w)
        d = dict(good, result="conditional")
        chk("conditional no conditions warn",
            "conditions_missing" in codes(d)[1])
        d = dict(good, conditions=["未闭"])
        chk("pass with conditions error",
            "pass_with_conditions" in codes(d)[0])
        d = dict(good, result="reject", conditions="改法")
        chk("conditions malformed", "conditions_malformed" in codes(d)[0])
        d = dict(good, result="reject", conditions=["", "x"])
        chk("conditions empty item", "conditions_malformed" in codes(d)[0])
        d = dict(good, task_id="批次名 5")
        chk("batch task_id error", "bad_task_id" in codes(d)[0])
        d = dict(good, task_id="ACCEL-FE12-20261219")
        e, w, i = codes(d)
        chk("non-auto info only", not e and "task_id_non_auto" in i)
        d = dict(good, seat="gongbu")
        chk("seat alias warn", "seat_alias" in codes(d)[1])
        d = dict(good, seat="刑部")
        chk("seat chinese warn", "seat_alias" in codes(d)[1])
        d = dict(good, seat="nobody")
        chk("unknown seat error", "unknown_seat" in codes(d)[0])
        d = dict(good, at="2026-12-19T23:00:00+08:00")
        chk("future at error", "at_future" in codes(d)[0])
        d = dict(good, at="2026-12-19T21:00:00")
        chk("no tz warn", "at_no_tz" in codes(d)[1])
        d = dict(good, evidence="ev.md")
        chk("evidence str error", "evidence_not_list" in codes(d)[0])
        d = dict(good, evidence=[])
        chk("evidence empty error", "evidence_empty" in codes(d)[0])
        d = dict(good, evidence=["../ev.md"])
        chk("evidence traversal error", "evidence_invalid" in codes(d)[0])
        d = dict(good, evidence=["/etc/passwd"])
        chk("evidence absolute error", "evidence_invalid" in codes(d)[0])
        d = dict(good, evidence=["nope.md"])
        chk("evidence missing error", "evidence_invalid" in codes(d)[0])
        d = dict(good, evidence=["ev.md", "ev.md"])
        chk("evidence dup warn", "evidence_duplicate" in codes(d)[1])
        d = dict(good); del d["notes"]
        chk("notes missing warn", "notes_missing" in codes(d)[1])
        d = dict(good, bogus=1)
        chk("unknown field warn", "unknown_field" in codes(d)[1])
        ledger = {"AUTO-demo-a-1219": {"审查席": "刑部", "负责席": "工部一席"}}
        chk("ledger bound ok", not codes(good, ledger_by_id=ledger)[0])
        d = dict(good, task_id="AUTO-nope-1219")
        chk("ledger missing id",
            "task_id_not_in_ledger" in codes(d, ledger_by_id=ledger)[0])
        d = dict(good, seat="menxia")
        chk("ledger seat mismatch",
            "seat_mismatch_ledger" in codes(d, ledger_by_id=ledger)[0])
        # C2：passed 不认别名，归 error（存量 0 张，口径只认中文三别名）
        d = dict(good, result="passed")
        chk("passed error not alias",
            "result_not_whitelisted" in codes(d)[0]
            and canonical_result("passed") is None)
        # C1：14 席逐席绑定合格（账本中文席名 vs 规范 slug）
        all_bound = True
        for slug, name in SEAT_LEDGER_NAME.items():
            owner_name = "刑部" if slug != "xingbu" else "工部一席"
            led = {"AUTO-demo-a-1219": {"审查席": name,
                                        "负责席": owner_name}}
            if codes(dict(good, seat=slug), ledger_by_id=led)[0]:
                all_bound = False
        chk("ledger 14 seats bound ok", all_bound)
        # C1 自审：gongbu-1/libu-li 负责=审查同席须 seat_is_owner
        for slug, name in (("gongbu-1", "工部一席"), ("libu-li", "吏部")):
            led = {"AUTO-demo-a-1219": {"审查席": name, "负责席": name}}
            chk(f"self review {slug}",
                "seat_is_owner" in codes(dict(good, seat=slug),
                                         ledger_by_id=led)[0])
        # C1 无后缀部名：审查席「工部」两席任一可对；负责席「工部」
        # 时 gongbu-2 自审；一席/二席区分不互通（错席仍 mismatch）
        led = {"AUTO-demo-a-1219": {"审查席": "工部", "负责席": "刑部"}}
        chk("unsuffixed reviewer either seat",
            not codes(dict(good, seat="gongbu-2"), ledger_by_id=led)[0])
        led = {"AUTO-demo-a-1219": {"审查席": "刑部", "负责席": "工部"}}
        chk("unsuffixed owner self review",
            "seat_is_owner" in codes(dict(good, seat="gongbu-2"),
                                     ledger_by_id=led)[0])
        led = {"AUTO-demo-a-1219": {"审查席": "工部二席",
                                    "负责席": "刑部"}}
        chk("seat1 vs seat2 mismatch",
            "seat_mismatch_ledger" in codes(dict(good, seat="gongbu-1"),
                                            ledger_by_id=led)[0])
        # 文件面：坏 JSON / 重复键 / 深嵌套不崩整批
        rd = repo / "receipts"
        (rd / "a.json").write_text(json.dumps(good), encoding="utf-8")
        (rd / "b.json").write_text("{bad", encoding="utf-8")
        (rd / "c.json").write_text(
            '{"schema":"console-receipt/v1","schema":"x"}', encoding="utf-8")
        (rd / "d.json").write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
        rows = scan(sorted(rd.glob("*.json")), now=now,
                    workspace_root=ws, repo_root=repo)
        s = summarize(rows)
        chk("scan survives bad files", s["total"] == 4
            and s["with_errors"] == 3 and s["ok"] == 1)
        chk("dup key coded", s["error_codes"].get("duplicate_key") == 1)
        # ---- disposition 分类用例（MiniMax编码6）----
        chk("batch_key fe", batch_key("accel-frontend19-20261219")
            == "fe19")
        chk("batch_key learn", batch_key("xingbu-learn20-recheck-1219")
            == "learn20")
        chk("batch_key guide", batch_key("AUTO-guide2-rework11-1219")
            == "guide2")
        chk("batch_key rust", batch_key("rust13") == "rust13")
        chk("batch_key review",
            batch_key("AUTO-minimax-deepseek-review1-1219") == "review1")
        chk("batch_key none", batch_key("AUTO-xingbu-20261219") is None
            and batch_key("") is None and batch_key(None) is None)
        dd = Path(td) / "disp"
        dd.mkdir()

        def w(name, **kw):
            doc = dict(good, **kw)
            (dd / name).write_text(json.dumps(doc, ensure_ascii=False),
                                   encoding="utf-8")
            return doc
        # superseded 同 task_id：旧 partial 被更晚 pass 覆盖（优先于 remap）
        w("s1-old.json", task_id="AUTO-fe90-a-1219", result="partial",
          at="2026-12-19T20:00:00+08:00")
        w("s1-new.json", task_id="AUTO-fe90-a-1219", result="pass",
          at="2026-12-19T21:00:00+08:00")
        # superseded 同批次：旧错配 partial，被更晚绑定 rework
        # conditional（warn 明标）覆盖；supervisor pass 不作 superseder
        w("s2-old.json", task_id="accel-frontend99-20261219",
          result="partial", at="2026-12-19T20:00:00+08:00")
        w("s2-sup.json", task_id="AUTO-supervisor-fe99-1219",
          result="pass", at="2026-12-19T20:30:00+08:00")
        w("s2-new.json", task_id="AUTO-accel-fe99-rework-1219",
          result="conditional", conditions=[],
          at="2026-12-19T21:00:00+08:00")
        # needs_resign 有候选 / no_ledger_match
        w("n1.json", task_id="accel-frontend98-20261219", result="pass",
          at="2026-12-19T20:00:00+08:00")
        w("n2.json", task_id="accel-learn77-20261219", result="pass",
          at="2026-12-19T20:00:00+08:00")
        # result_remap：绑定账本 partial / conditional_pass，无 superseder
        w("r1.json", task_id="AUTO-fe97-a-1219", result="partial",
          at="2026-12-19T20:00:00+08:00")
        w("r2.json", task_id="AUTO-fe96-a-1219",
          result="conditional_pass", at="2026-12-19T20:00:00+08:00")
        # warn_accept：别名 warn 绑定合格
        w("w1.json", task_id="AUTO-fe95-a-1219", result="通过",
          at="2026-12-19T20:00:00+08:00")
        # 重复组结论变化 conditional→pass（旧件 superseded）
        w("d1-old.json", task_id="AUTO-fe94-a-1219",
          result="conditional", conditions=["c"],
          at="2026-12-19T20:00:00+08:00")
        w("d1-new.json", task_id="AUTO-fe94-a-1219", result="pass",
          at="2026-12-19T21:00:00+08:00")
        # 重复组无合格件：两张同 task_id 均账本错配
        w("d2-old.json", task_id="ACCEL-FE93-20261219",
          result="conditional_pass", at="2026-12-19T20:00:00+08:00")
        w("d2-new.json", task_id="ACCEL-FE93-20261219", result="pass",
          at="2026-12-19T21:00:00+08:00")
        # C2 返工：同一时刻异时区写法（+08 与 Z）并列异结论
        w("t1-a.json", task_id="AUTO-fe92-a-1219", result="pass",
          at="2026-12-19T20:00:00+08:00")
        w("t1-b.json", task_id="AUTO-fe92-a-1219",
          result="conditional", conditions=["c"],
          at="2026-12-19T12:00:00Z")
        # MiniMax编码7：账本审查席换席（刑部→门下）后门下更晚
        # pass 同 task_id 绑定，旧刑部件 superseded 不入重签队列；
        # 负例：账本审查席仍刑部、后件门下（自身 seat_mismatch
        # error）不作 superseder，旧 partial 仍 remap 待重签
        w("x1-old.json", task_id="AUTO-fe91-a-1219",
          result="conditional", conditions=["c"],
          at="2026-12-19T20:00:00+08:00")
        w("x1-new.json", task_id="AUTO-fe91-a-1219", seat="menxia",
          result="pass", at="2026-12-19T21:00:00+08:00")
        w("x2-old.json", task_id="AUTO-fe89-a-1219", result="partial",
          at="2026-12-19T20:00:00+08:00")
        w("x2-new.json", task_id="AUTO-fe89-a-1219", seat="menxia",
          result="pass", at="2026-12-19T21:00:00+08:00")
        # 坏件不崩：bad json 归 needs_resign
        (dd / "bad.json").write_text("{bad", encoding="utf-8")
        # MiniMax编码7：误放的非回执件（无必填字段）处置文案明标
        (dd / "m1.json").write_text(
            json.dumps({"route": "ds-raw", "stdout": "x"}),
            encoding="utf-8")
        led_items = [
            {"id": i, "审查席": "刑部", "负责席": "工部一席",
             "登记id": i[5:], "状态": "阻塞"}
            for i in ("AUTO-fe90-a-1219", "AUTO-supervisor-fe99-1219",
                      "AUTO-accel-fe99-rework-1219", "AUTO-fe97-a-1219",
                      "AUTO-fe96-a-1219", "AUTO-fe95-a-1219",
                      "AUTO-fe94-a-1219", "AUTO-fe92-a-1219")]
        led_items.append({"id": "ACCEL-FE98-A-20261219",
                          "审查席": "刑部", "负责席": "工部一席",
                          "登记id": "accel-fe98-a-1219", "状态": "阻塞"})
        led_items.append({"id": "AUTO-fe91-a-1219", "审查席": "门下",
                          "负责席": "工部一席",
                          "登记id": "fe91-a-1219", "状态": "完成"})
        led_items.append({"id": "AUTO-fe89-a-1219", "审查席": "刑部",
                          "负责席": "工部一席",
                          "登记id": "fe89-a-1219", "状态": "阻塞"})
        led_by = {i["id"]: i for i in led_items}
        drows = scan(sorted(dd.glob("*.json")), now=now,
                     workspace_root=ws, repo_root=repo,
                     ledger_by_id=led_by)
        disp = build_disposition(drows, led_by, led_items)
        by_file = {Path(i["file"]).name: i for i in disp["items"]}
        chk("disp superseded same task",
            by_file["s1-old.json"]["disposition"] == "superseded"
            and by_file["s1-old.json"]["superseded_by"]["basis"]
            == "same_task_id")
        chk("disp superseded same batch warn marked",
            by_file["s2-old.json"]["disposition"] == "superseded"
            and by_file["s2-old.json"]["superseded_by"]["basis"]
            == "same_batch_ledger_bound"
            and "conditions_missing" in
            by_file["s2-old.json"]["superseded_by"]["warning_codes"])
        chk("disp needs_resign candidate",
            by_file["n1.json"]["disposition"] == "needs_resign"
            and by_file["n1.json"]["ledger_candidates"]
            and by_file["n1.json"]["ledger_candidates"][0]["id"]
            == "ACCEL-FE98-A-20261219")
        chk("disp no_ledger_match",
            by_file["n2.json"]["disposition"] == "needs_resign"
            and by_file["n2.json"]["ledger_match_status"]
            == "no_ledger_match"
            and not by_file["n2.json"]["ledger_candidates"])
        chk("disp remap partial",
            by_file["r1.json"]["disposition"]
            == "result_remap_needs_resign"
            and by_file["r1.json"]["result_remap"]["suggested"]
            == "conditional"
            and by_file["r1.json"]["result_remap"]["must_resign"])
        chk("disp remap conditional_pass",
            by_file["r2.json"]["disposition"]
            == "result_remap_needs_resign")
        chk("disp warn accept",
            by_file["w1.json"]["disposition"]
            == "warn_accept_historical"
            and not by_file["w1.json"]["resign_queue"])
        chk("disp bad file needs_resign no crash",
            by_file["bad.json"]["disposition"] == "needs_resign")
        chk("disp cross-seat ledger reviewer superseded",
            by_file["x1-old.json"]["disposition"] == "superseded"
            and by_file["x1-old.json"]["superseded_by"]["basis"]
            == "same_task_id_ledger_reviewer"
            and not by_file["x1-old.json"]["resign_queue"])
        chk("disp cross-seat non-reviewer not superseded",
            by_file["x2-old.json"]["disposition"]
            == "result_remap_needs_resign"
            and by_file["x2-old.json"]["resign_queue"])
        chk("disp non-receipt artifact flagged not resign",
            by_file["m1.json"]["disposition"] == "needs_resign"
            and "疑非回执件" in by_file["m1.json"]["next_action"])
        chk("disp coverage exact",
            disp["summary"]["coverage"]["unclassified"] == 0
            and disp["summary"]["classified"]
            == disp["summary"]["with_errors"]
            + disp["summary"]["with_warnings_only"])
        grp = {g["task_id"]: g for g in disp["duplicate_groups"]}
        chk("disp duplicate current basis",
            grp["AUTO-fe94-a-1219"]["current_basis"].endswith(
                "d1-new.json")
            and "result_change" in grp["AUTO-fe94-a-1219"]["flags"]
            and grp["AUTO-fe94-a-1219"]["current_basis_qualified"])
        chk("disp duplicate none qualified",
            "none_qualified" in grp["ACCEL-FE93-20261219"]["flags"]
            and not grp["ACCEL-FE93-20261219"]
            ["current_basis_qualified"])
        # C2：异时区同刻异结论报 same_at_tie_diff_result+ambiguous
        # （summary ambiguous 组≥1 即 disposition exit 1 分支）
        chk("disp same instant diff tz tie ambiguous",
            "same_at_tie_diff_result"
            in grp["AUTO-fe92-a-1219"]["flags"]
            and grp["AUTO-fe92-a-1219"]["ambiguous"]
            and disp["summary"]["ambiguous_duplicate_groups"] >= 1)
        # C1 返工：三候选同分 100，末位非 high、三者 ambiguous
        tie_items = [
            {"id": f"ACCEL-FE98-{s}-20261219", "审查席": "刑部",
             "负责席": "工部一席", "登记id": f"accel-fe98-{s.lower()}-1219",
             "状态": "阻塞"} for s in ("A", "B", "C")]
        tie = ledger_candidates(
            {"task_id": "accel-frontend98-xingbu-20261219",
             "seat": "xingbu"}, tie_items)
        chk("cand three-way tie no high all ambiguous",
            len(tie) == 3
            and all(c["score"] == 100 for c in tie)
            and all(c["confidence"] != "high" for c in tie)
            and all(c["ambiguous_with_next"] for c in tie))
        # C1：唯一最高领先>10 仍 high 且不 ambiguous（单候选）
        solo = ledger_candidates(
            {"task_id": "accel-frontend98-xingbu-20261219",
             "seat": "xingbu"}, tie_items[:1])
        chk("cand solo unique high kept",
            len(solo) == 1 and solo[0]["confidence"] == "high"
            and not solo[0]["ambiguous_with_next"])
    print(f"selftest {'FAIL ' + str(fails) if fails else 'all PASS'}")
    return 1 if fails else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="回执口径只读校验/规范化建议")
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check", help="扫描回执文件/目录（默认 receipts/）")
    c.add_argument("paths", nargs="*")
    c.add_argument("--json", action="store_true")
    c.add_argument("--strict", action="store_true", help="warn 亦退 1")
    c.add_argument("--all", action="store_true", help="合格回执也逐张列")
    c.add_argument("--ledger", help="承诺账本路径，另核 task_id/seat 绑定")
    c.add_argument("--now", help="注入判定时刻 ISO（复核确定性）")
    d = sub.add_parser("disposition",
                       help="存量 error/warn 只读处置分类（不改件不代签）")
    d.add_argument("paths", nargs="*")
    d.add_argument("--json", action="store_true")
    d.add_argument("--ledger", help="承诺账本路径（同批次 superseded "
                                    "与候选核对须给）")
    d.add_argument("--now", help="注入判定时刻 ISO（复核确定性）")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.cmd == "check":
        return cmd_check(a)
    if a.cmd == "disposition":
        return cmd_disposition(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
