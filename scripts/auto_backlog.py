#!/usr/bin/env python3
"""auto_backlog.py — AUTO 开路自动入账积压止血（稳定收口26，确定性零模型）。

背景：开路自动入账（稳定收口19）后每路 register 必增一条 AUTO 阻塞，
批次级回执 task_id 为批次名与绑定校验错配、监督/刑部席无自身回执，
处置速度 < 增速，积压单调上升（收口25 时点 AUTO 待处置 47→53）。
本脚本只做确定性止血，不审、不签、不迁账本：

  issue-template  签发骨架：task_id 程序强制 = 承诺 id（不可覆盖为批次名），
                  先核账本有此 id、审查席与账本一致、审查席 != 负责席
                  （防自审）、条目未完成；任一不符 exit 1 不出骨架。
                  审查人填 result/evidence/notes 后须跑 issue-check。
  issue-check     签发前/落盘前校验一张回执（全绑定校验，triage ready
                  分类复用同一 check_receipt_doc，不另设宽松口径）：
                  schema、task_id 恰等于承诺 id、seat 与账本审查席对应
                  （slug 别名归一）且 != 负责席、result 非空、at 可解析
                  且不为未来时刻（容差 300 秒时钟偏差，无时区按
                  Asia/Shanghai 解读）、evidence 非空数组且每条为相对
                  路径并实存。evidence 基准明示三处（任一命中且解析后
                  仍在 workspace 根内）：workspace 根（形如
                  frontend-20261218/…、console-cloud-latest/…）、仓库根
                  （形如 scripts/…、receipts/…）、workspace/ 前缀形
                  （workspace/frontend-20261218/…，等价家目录基准）。
                  拒 ~/、绝对路径、盘符、URL、反斜杠、.. 穿越分量、
                  符号链接解析后逃出 workspace 根、自由文本条目
                  （亲核说明写 notes/checks，不进 evidence）。
                  错配 exit 1 并给改法（重签绑定回执，不改旧回执冒充）。
  triage          只读盘点账本 AUTO 阻塞条目并分类排批，时点 Asia/
                  Shanghai（+08:00）显示与 reconcile 对齐：
                  ready_adjudicate（绑定回执过 check_receipt_doc 全
                  校验且 result 为无条件通过白名单——恰为 pass/passed/
                  通过/無條件通過等精确值，限定口径写 notes/verdict
                  不进 result；拒绝/不予通过/no pass/有条件等一律
                  不入 ready，统筹零新审凭此 adjudicate）/
                  conditional_unclosed（绑定合格但结论非无条件通过，
                  或下一动作明标条件未闭，条件闭环前不迁完成）/
                  menxia_review（审查席=门下，刑部审稿待门下真审）/
                  xingbu_review_supervisor（尚书/监督负责、刑部审）/
                  xingbu_review_other（工部/门下等负责、刑部审）/
                  running（登记未 finished，待 prepare/交卷，不进
                  处置批）。绑定不符的回执（错席/缺 seat/schema/
                  evidence/at 不合）不算绑定：条目降回对应审查道，
                  entry.binding_mismatch 逐条明标文件与原因。
                  排批：ready 先行；真审按审查席分道、每道每批上限
                  --batch-max（默认 8，须 >=1，否则 exit 2）；
                  审签路自身必增 1 条 AUTO，故单批真审 < --min-batch
                  （默认 4，须 >=1）明标 net_positive 警告——批量审签
                  摊薄自身入账是净增趋零的算术前提，单条审签禁止常态化。
                  输出含巡检到期分布与净增核算（本批新开路 vs 可关闭）。
                  永不写账本/回执，分类只是排批建议，真审结论归审查席。
  --selftest      隔离临时账本/登记/回执自测（含错配负控）。

词法 advisory（2026-12-19 DeepSeek编码3 接线，刑部有条件通过3条件
返工待复核，本地未推云端）：issue-check 在全绑定校验（唯一权威，exit 与 triage 分类
只认它）之外附加 deepseek_hardened_checks.check_receipt 词法核对
字段 lexical_advisory（--json 输出字段、文本模式 stderr 一行
[advisory词法核对·非批准]）。适配只改最小副本：schema 原样、
task_id/seat 按账本身份模拟（notes 明标，绑定仍以权威为准）、
result 精确变体（conditional_pass/conditional-pass/无条件通过/
passed/rejected/封驳返工等）映射到词法枚举、evidence 数组原样、
字符串 evidence 包数组继续探测但必记 warning 不报 ok、未知
result（如 done/长式有条件通过（…））只警告不映射。advisory
警告永不改 exit/triage（防生产回执误拦：抽样 515 张 result/
evidence 变体多）；模块缺失/导入失败/check_fn 异常（含 SystemExit，恶意模块顶层/
check_receipt 抛 SystemExit 同）或返回非 list 一律 status=degraded
明标不崩、不造假绿、不翻转权威 exit（不捕 KeyboardInterrupt，
os._exit 进程级退出不可捕明标边界）；probe 全字段深拷贝防恶意
check_fn 改嵌套污染原件。triage 不跑
advisory（分类口径零改动）。

退出码：0 合格/盘点完成 / 1 校验不符 / 2 用法或 IO 错误。
用法见 --help。宿主自动触发未接通：靠签发者与尚书巡检执行，明标未接通。
刑部审稳定收口26 conditional 三条件返工（2026-12-19）：ready 全绑定
校验+result 白名单、evidence 实存+at 拒未来、参数校验 exit 2+时点
+08:00。存量回执不合新口径者（如 evidence 缺失/含自由文本）降回
审查道明标，不设祖父豁免；须审查席真审后重签绑定回执。
"""
import argparse
import json
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEAT_ALIASES = {"xingbu": "刑部", "menxia": "门下", "gongbu": "工部",
                "bingbu": "兵部", "libu": "吏部", "hubu": "户部",
                "libu-rites": "礼部", "shangshu": "尚书"}
SEAT_SLUGS = {v: k for k, v in SEAT_ALIASES.items()}
# 无条件通过白名单（刑部条件1改法二选一之白名单路）：result 规范化后
# 须精确命中，拒绝/不予通过/no pass/有条件通过/暂缓等任何非白名单
# 结论一律不入 ready——比阻断词表更严，execution_loop 迁完成判定
# （阻断词表+通过词）仍是迁完成唯一来源，本白名单只管 ready 分类，
# 白名单命中者必过 execution_loop 结论判定（无阻断词且含通过/pass）。
PASS_WHITELIST = {"pass", "passed", "通过", "通過",
                  "无条件通过", "無條件通過", "无条件通過", "無條件通过"}
COND_NEXT_MARKERS = ("真实名单", "条件未闭", "未带扫", "canary")
CST = timezone(timedelta(hours=8), "Asia/Shanghai")
AT_FUTURE_TOLERANCE = timedelta(seconds=300)
_REPO_ROOT = Path(__file__).resolve().parent.parent
_WORKSPACE_ROOT = _REPO_ROOT.parent


def norm_seat(v):
    s = str(v or "").strip()
    s = SEAT_ALIASES.get(s.lower(), s)
    for suf in ("一席", "二席"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s


def _verdict_norm(blob):
    return "".join(chr(ord(ch) - 0xFEE0) if "\uFF01" <= ch <= "\uFF5E"
                   else ch for ch in str(blob or "")).strip().lower()


def result_is_unconditional_pass(result):
    return _verdict_norm(result) in PASS_WHITELIST


def parse_at(v):
    """ISO 时刻解析；无时区按 Asia/Shanghai。失败返回 None。"""
    s = str(v or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt


def _evidence_errors(ev, workspace_root, repo_root):
    errs = []
    if ev is None:
        return ["缺 evidence（须非空数组，每条相对路径且实存；"
                "亲核说明写 notes/checks 不进 evidence）"]
    if isinstance(ev, str):
        ev = [ev]
    if not isinstance(ev, list) or not ev:
        return ["evidence 须非空数组（每条相对路径且实存）"]
    ws = Path(workspace_root).resolve()
    repo = Path(repo_root).resolve()
    for e in ev:
        if not isinstance(e, str) or not e.strip():
            errs.append(f"evidence 条目非非空字符串 {e!r}")
            continue
        s = e.strip()
        if s.startswith("~") or s.startswith("/") or "\\" in s \
                or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", s) \
                or re.match(r"^[A-Za-z]:", s):
            errs.append(f"evidence {s[:60]} 非相对路径（拒 ~/、绝对路径、"
                        "盘符、URL、反斜杠；须 workspace 根/仓库根/"
                        "workspace/ 前缀相对形）")
            continue
        parts = Path(s).parts
        if ".." in parts or "." in parts:
            errs.append(f"evidence {s[:60]} 含穿越/当前目录分量，拒绝")
            continue
        cands = [ws / s, repo / s]
        if parts and parts[0] == "workspace":
            cands.append(ws / Path(*parts[1:]) if len(parts) > 1 else ws)
        hit = None
        for c in cands:
            try:
                r = c.resolve()
            except Exception:
                continue
            if r == ws or ws in r.parents:
                try:
                    exists = r.exists()
                except (OSError, ValueError):
                    # exists() 对超长分量/坏路径等可能抛 OSError/ValueError，
                    # 一律按不实存记 error，不让 check_receipt_doc 崩。
                    exists = False
                if exists:
                    hit = r
                    break
        if hit is None:
            errs.append(f"evidence {s[:60]} 按基准（workspace 根/仓库根/"
                        "workspace/ 前缀）不实存或解析后逃出 workspace 根"
                        "（自由文本条目不算 evidence，写 notes/checks）")
    return errs


def load_ledger(path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    items = doc.get("commitments") or []
    return doc, {i.get("id"): i for i in items if isinstance(i, dict)}


def check_receipt_doc(doc, cid, reviewer, owner=None, now=None,
                      workspace_root=None, repo_root=None):
    """全绑定校验，返回错误列表；空=绑定合格。task_id 必须恰等于承诺 id。

    issue-check 与 triage ready 分类共用此函数（刑部条件1/2），
    不另设宽松口径。now 可注入（自测/复核确定性），默认当前时刻。
    """
    errs = []
    if not isinstance(doc, dict):
        return ["回执 JSON 非对象"]
    if doc.get("schema") != "console-receipt/v1":
        errs.append(f"schema={doc.get('schema')!r} 须 console-receipt/v1")
    tid = doc.get("task_id")
    if tid != cid:
        errs.append(f"task_id={tid!r} 与承诺 id {cid!r} 不等"
                    "（批次名回执与绑定校验错配；改法：审查席真审后"
                    "重签 task_id=承诺id 的绑定回执，不改旧回执冒充）")
    seat = norm_seat(doc.get("seat") or doc.get("reviewer") or "")
    if not seat:
        errs.append("缺 seat（审查席 slug，如 xingbu/menxia）")
    elif reviewer and seat != norm_seat(reviewer):
        errs.append(f"seat={doc.get('seat')!r} 与账本审查席 {reviewer!r} 不对应")
    if owner and seat and seat == norm_seat(owner):
        errs.append(f"seat 与负责席同为 {seat}，自审禁止")
    if not str(doc.get("result") or "").strip():
        errs.append("缺 result（无条件通过须恰写 pass/通过/无条件通过，"
                    "限定口径写 notes/verdict）")
    at_raw = str(doc.get("at") or "").strip()
    at = parse_at(at_raw)
    if at is None:
        errs.append(f"at={at_raw!r} 不可解析（须 ISO 时刻，真实签发时刻不补造）")
    else:
        now = now or datetime.now(CST)
        if now.tzinfo is None:
            now = now.replace(tzinfo=CST)
        if at > now + AT_FUTURE_TOLERANCE:
            errs.append(f"at={at_raw!r} 为未来时刻（容差 "
                        f"{int(AT_FUTURE_TOLERANCE.total_seconds())} 秒），"
                        "真实签发时刻不补造")
    errs.extend(_evidence_errors(
        doc.get("evidence"),
        workspace_root or _WORKSPACE_ROOT,
        repo_root or _REPO_ROOT))
    return errs


# result 精确变体 -> 词法枚举（仅 advisory 映射，权威/triage 看原值；
# 未知/长式不猜测映射，只警告。生产抽样变体见模块头 advisory 段）。
RESULT_VARIANT_MAP = {
    **{k: "pass" for k in ("pass", "passed", "通过", "通過",
                            "无条件通过", "無條件通過", "无条件通過",
                            "無條件通过")},
    **{k: "conditional" for k in ("conditional", "conditional_pass",
                                   "conditional-pass", "有条件通过",
                                   "有條件通過")},
    **{k: "reject" for k in ("reject", "rejected", "封驳", "封駁",
                              "封驳返工", "不通过", "不通過", "拒绝",
                              "拒絕", "不予通过", "不予通過")},
}
_ADVISORY_MAX_WARNINGS = 10
_ADVISORY_MAX_EVIDENCE = 500
_advisory_check_fn = None  # 缓存已加载的 check_receipt（False=加载失败）


def _load_advisory_check_fn():
    """加载同目录 deepseek_hardened_checks.check_receipt；失败抛异常
    由调用方降级。按文件路径加载，不依赖 sys.path。"""
    global _advisory_check_fn
    if _advisory_check_fn is not None:
        if _advisory_check_fn is False:
            raise ImportError("deepseek_hardened_checks 此前加载失败")
        return _advisory_check_fn
    try:
        import importlib.util
        p = Path(__file__).resolve().parent / "deepseek_hardened_checks.py"
        spec = importlib.util.spec_from_file_location(
            "deepseek_hardened_checks", p)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载 {p.name}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = mod.check_receipt
        if not callable(fn):
            raise ImportError("deepseek_hardened_checks.check_receipt 不可调用")
    except (Exception, SystemExit):
        # 恶意模块 exec_module 抛 SystemExit 也按加载失败缓存 False；
        # 不捕 KeyboardInterrupt；os._exit 是进程级退出不可捕。
        _advisory_check_fn = False
        raise
    _advisory_check_fn = fn
    return fn


def lexical_advisory(doc, cid, reviewer, _check_fn=None, _loader=None):
    """附加词法核对（advisory_only，永不改 issue-check exit/triage）。

    适配最小副本后调 check_receipt：schema 原样、task_id/seat 按账本
    身份模拟、result 精确变体映射、evidence 数组原样（字符串包数组
    但记 warning）。模块缺失/异常/返回非 list -> degraded 明标不崩。
    _check_fn/_loader 仅供单测注入（模块缺失降级模拟）。
    """
    warnings, notes = [], []

    def warn(msg):
        if msg not in warnings:
            warnings.append(msg)

    def finish(status):
        return {"advisory_only": True, "authoritative": "issue-check",
                "status": status,
                "warnings": warnings[:_ADVISORY_MAX_WARNINGS],
                "warnings_total": len(warnings),
                "warnings_truncated": len(warnings) > _ADVISORY_MAX_WARNINGS,
                "notes": notes}

    try:
        if not isinstance(doc, dict):
            warn(f"回执非对象（{type(doc).__name__}），词法核对无从进行")
            return finish("warnings")
        expected_seat = SEAT_SLUGS.get(norm_seat(reviewer),
                                       norm_seat(reviewer))
        if not expected_seat:
            expected_seat = str(doc.get("seat") or doc.get("reviewer")
                                or "").strip()
        if not cid or not expected_seat:
            warn("缺承诺 id/审查席，词法核对降级（绑定以 issue-check 为准）")
            return finish("degraded")
        notes.append("task_id/seat 按账本身份模拟核对，绑定以 "
                     "issue-check 全绑定校验为准")
        raw_result = doc.get("result")
        if isinstance(raw_result, str):
            mapped = RESULT_VARIANT_MAP.get(_verdict_norm(raw_result))
            if mapped is None:
                warn(f"result={raw_result[:60]!r} 非词法枚举/已知变体"
                     "（限定口径写 notes，result 恰写 pass/conditional/"
                     "reject/通过/有条件通过/封驳 或已知变体）")
                mapped = raw_result
            elif mapped != raw_result:
                notes.append(f"result 变体 {raw_result[:60]!r} 按词法映射为 "
                             f"{mapped}（权威/triage 仍看原值）")
        else:
            warn(f"result 非字符串（{type(raw_result).__name__}）")
            mapped = raw_result
        from copy import deepcopy
        ev = doc.get("evidence")
        if isinstance(ev, str):
            warn("evidence 为字符串非数组（权威要求非空数组），"
                 "已包成数组继续词法核对，不报 ok")
            ev_copy = deepcopy([ev])
        elif isinstance(ev, list):
            if len(ev) > _ADVISORY_MAX_EVIDENCE:
                notes.append(f"evidence 共 {len(ev)} 条，词法核对只扫前 "
                             f"{_ADVISORY_MAX_EVIDENCE} 条")
            ev_copy = deepcopy(ev[:_ADVISORY_MAX_EVIDENCE])
        else:
            ev_copy = deepcopy(ev)
        # 最小副本：只给 check_fn 词法所需字段；probe 全字段深拷贝
        # （schema/result/evidence 不论形态，含 dict schema/list result/
        # dict evidence），防恶意 check_fn 改嵌套污染原件
        probe = {"schema": deepcopy(doc.get("schema")), "task_id": cid,
                 "seat": expected_seat, "result": deepcopy(mapped),
                 "evidence": ev_copy}
        check_fn = _check_fn or (_loader or _load_advisory_check_fn)()
        if not callable(check_fn):
            warn("词法核对函数不可调用，降级明标")
            return finish("degraded")
        out = check_fn(probe, cid, expected_seat)
        if not isinstance(out, list) or \
                any(not isinstance(x, str) for x in out):
            warn("词法核对返回非字符串列表，契约破坏降级明标")
            return finish("degraded")
        for x in out:
            warn(x)
        return finish("warnings" if warnings else "ok")
    except (Exception, SystemExit) as e:
        # SystemExit（含 check_fn/loader 抛 0/1）与 Exception 并列降级；
        # 不捕 KeyboardInterrupt；os._exit 是进程级退出不可捕。
        warn(f"词法核对降级（{type(e).__name__}: {str(e)[:120]}），"
             "判定以 issue-check 为准")
        return finish("degraded")


def _advisory_or_degraded(doc, cid, reviewer):
    """外层兜底：advisory 自身任何异常/SystemExit 都不许拖崩签名流程。"""
    try:
        return lexical_advisory(doc, cid, reviewer)
    except (Exception, SystemExit) as e:
        # 不捕 KeyboardInterrupt；os._exit 是进程级退出不可捕。
        return {"advisory_only": True, "authoritative": "issue-check",
                "status": "degraded",
                "warnings": [f"词法核对降级（{type(e).__name__}），"
                             "判定以 issue-check 为准"],
                "warnings_total": 1, "warnings_truncated": False,
                "notes": []}


def cmd_issue_template(a):
    _, by = load_ledger(a.ledger)
    it = by.get(a.commitment_id)
    if it is None:
        print(f"账本无此 id {a.commitment_id}：先正规入账再签回执，"
              "不签未入账 id（收口23/24 卡点）", file=sys.stderr)
        return 1
    reviewer, owner = it.get("审查席"), it.get("负责席")
    if norm_seat(a.seat) != norm_seat(reviewer):
        print(f"seat {a.seat!r} 与账本审查席 {reviewer!r} 不对应", file=sys.stderr)
        return 1
    if norm_seat(a.seat) == norm_seat(owner):
        print(f"审查席与负责席同为 {owner}，自审禁止", file=sys.stderr)
        return 1
    if it.get("状态") == "完成":
        print(f"{a.commitment_id} 已完成，不再签回执", file=sys.stderr)
        return 1
    doc = {"schema": "console-receipt/v1", "task_id": a.commitment_id,
           "seat": SEAT_SLUGS.get(norm_seat(a.seat), a.seat),
           "result": "", "at": "", "evidence": [], "notes": ""}
    print(json.dumps(doc, ensure_ascii=False, indent=1))
    print("填 result（无条件通过恰写 pass/通过/无条件通过，限定口径写 "
          "notes）/at（真实时刻，不未来）/evidence（非空数组，每条相对"
          "路径实存，基准 workspace 根/仓库根/workspace/ 前缀，拒 ~/、"
          "绝对、穿越、自由文本）/notes 后跑 issue-check 再落盘；"
          "task_id 不得改批次名。issue-check 附词法 advisory"
          "（--json 看 lexical_advisory 字段），警告不改判定、"
          "不等于批准。", file=sys.stderr)
    return 0


def cmd_issue_check(a):
    _, by = load_ledger(a.ledger)
    it = by.get(a.commitment_id)
    if it is None:
        if getattr(a, "json", False):
            print(json.dumps({"ok": False,
                              "commitment_id": a.commitment_id,
                              "errors": [f"账本无此 id {a.commitment_id}"]},
                             ensure_ascii=False))
        else:
            print(f"账本无此 id {a.commitment_id}", file=sys.stderr)
        return 1
    try:
        doc = json.loads(Path(a.receipt).read_text(encoding="utf-8"))
    except Exception as e:
        if getattr(a, "json", False):
            print(json.dumps({"ok": False,
                              "commitment_id": a.commitment_id,
                              "errors": [f"回执读不了：{e}"]},
                             ensure_ascii=False))
        else:
            print(f"回执读不了：{e}", file=sys.stderr)
        return 2
    # 权威判定先行且唯一：errs 决定 exit，advisory 只附加字段/一行提示
    errs = check_receipt_doc(doc, a.commitment_id, it.get("审查席"),
                             it.get("负责席"),
                             workspace_root=a.workspace_root,
                             repo_root=a.repo_root)
    advisory = _advisory_or_degraded(doc, a.commitment_id, it.get("审查席"))
    if getattr(a, "json", False):
        print(json.dumps({"ok": not errs,
                          "commitment_id": a.commitment_id,
                          "errors": errs,
                          "lexical_advisory": advisory},
                         ensure_ascii=False))
        return 1 if errs else 0
    adv_line = (f"[advisory词法核对·非批准] status={advisory['status']} "
                f"warnings={advisory['warnings_total']}"
                + (f"：{'；'.join(advisory['warnings'][:3])}"
                   if advisory["warnings"] else "")
                + "（判定以 issue-check 为准，不改 exit）")
    if errs:
        for e in errs:
            print("不符：" + e, file=sys.stderr)
        print(adv_line, file=sys.stderr)
        return 1
    print(f"绑定合格 task_id={a.commitment_id} seat={doc.get('seat')} "
          f"result={doc.get('result')}")
    print(adv_line, file=sys.stderr)
    return 0


def scan_receipts(dirs):
    """task_id -> [{file, seat, result, doc}]（保留整 doc 供全绑定校验），
    坏 JSON 明标计数不吞。"""
    out, bad = {}, 0
    for d in dirs:
        p = Path(d)
        if not p.is_dir():
            continue
        for f in sorted(p.glob("*.json")):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                bad += 1
                continue
            if isinstance(doc, dict) and doc.get("task_id"):
                out.setdefault(doc["task_id"], []).append(
                    {"file": f.name, "seat": doc.get("seat"),
                     "result": doc.get("result"), "doc": doc})
    return out, bad


def triage(ledger_path, workers_path, receipt_dirs, batch_max=8, min_batch=4,
           now=None, workspace_root=None, repo_root=None,
           cap_auto=None, cap_bad_receipts=None):
    if batch_max < 1 or min_batch < 1:
        raise ValueError("--batch-max/--min-batch 须 >=1")
    for _name, _val in (("cap_auto", cap_auto),
                        ("cap_bad_receipts", cap_bad_receipts)):
        if _val is not None and (
                isinstance(_val, bool) or not isinstance(_val, int) or _val < 0):
            raise ValueError(f"--{_name.replace('_', '-')} 须 >=0 整数")
    doc, by = load_ledger(ledger_path)
    workers = {}
    if workers_path and Path(workers_path).exists():
        w = json.loads(Path(workers_path).read_text(encoding="utf-8"))
        workers = {x.get("id"): x for x in w.get("workers") or []}
    receipts, bad = scan_receipts(receipt_dirs)
    now = now or datetime.now(CST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CST)
    now = now.astimezone(CST)
    cats = {k: [] for k in ("ready_adjudicate", "conditional_unclosed",
                             "menxia_review", "xingbu_review_supervisor",
                             "xingbu_review_other", "running", "other")}
    overdue = []
    for cid, it in by.items():
        if not str(cid).startswith("AUTO-") or it.get("状态") != "阻塞":
            continue
        wid = it.get("登记id") or cid[len("AUTO-"):]
        w = workers.get(wid) or {}
        bound = receipts.get(cid) or []
        # 全绑定校验（刑部条件1）：错席/缺 seat/schema/evidence/at 不合
        # 者不算绑定，降回审查道并明标；绑定合格者再按 result 白名单分
        # ready / conditional，拒绝/不予通过/no pass 不入 ready。
        valid, mismatch = [], []
        for b in bound:
            errs = check_receipt_doc(b["doc"], cid, it.get("审查席"),
                                     it.get("负责席"), now=now,
                                     workspace_root=workspace_root,
                                     repo_root=repo_root)
            if errs:
                mismatch.append({"file": b["file"], "errors": errs})
            else:
                valid.append(b)
        entry = {"id": cid, "owner": it.get("负责席"),
                 "reviewer": it.get("审查席"), "worker": wid,
                 "bound_receipts": [{"file": b["file"], "seat": b["seat"],
                                     "result": b["result"]} for b in bound],
                 "binding_mismatch": mismatch,
                 "inspect_at": it.get("巡检时间")}
        insp = parse_at(it.get("巡检时间"))
        if insp is not None and insp < now:
            overdue.append(cid)
        if w and not w.get("finishedAt"):
            cats["running"].append(entry)
            continue
        passes = [b for b in valid
                  if result_is_unconditional_pass(b.get("result"))]
        nonpasses = [b for b in valid if b not in passes]
        # 同条目既有合格 pass 又有不早于它的合格非 pass（后签 conditional/
        # 封驳推翻先前 pass）时不入 ready，按 conditional 明标待复核。
        superseded = False
        if passes and nonpasses:
            latest_pass = max(parse_at(b["doc"].get("at")) for b in passes)
            superseded = any(parse_at(b["doc"].get("at")) >= latest_pass
                             for b in nonpasses)
        nxt = str(it.get("下一动作") or "")
        if passes and not superseded:
            cats["ready_adjudicate"].append(entry)
        elif nonpasses or any(m in nxt for m in COND_NEXT_MARKERS):
            cats["conditional_unclosed"].append(entry)
        elif norm_seat(it.get("审查席")) == "门下":
            cats["menxia_review"].append(entry)
        elif norm_seat(it.get("审查席")) == "刑部" and \
                norm_seat(it.get("负责席")) in ("尚书", "监督", "监督席"):
            cats["xingbu_review_supervisor"].append(entry)
        elif norm_seat(it.get("审查席")) == "刑部":
            cats["xingbu_review_other"].append(entry)
        else:
            cats["other"].append(entry)
    # 排批：ready 零新审先行；真审分道、每道每批上限 batch_max；
    # 每道审签路自身 +1 AUTO，批内真审 < min_batch 明标净增警告。
    lanes = []
    if cats["ready_adjudicate"]:
        lanes.append({"lane": "统筹凭既有绑定回执 adjudicate（零新开路）",
                      "ids": [e["id"] for e in cats["ready_adjudicate"]],
                      "new_lanes": 0,
                      "closes": len(cats["ready_adjudicate"])})
    for cat, who in (("menxia_review", "门下批量真审刑部审稿"),
                     ("xingbu_review_supervisor", "刑部批量真审监督报告"),
                     ("xingbu_review_other", "刑部批量真审施工/门下条目")):
        ids = [e["id"] for e in cats[cat]]
        for i in range(0, len(ids), batch_max):
            chunk = ids[i:i + batch_max]
            lanes.append({"lane": who, "ids": chunk, "new_lanes": 1,
                          "closes": len(chunk),
                          "net_positive_warning": len(chunk) < min_batch})
    auto_blocked = sum(len(v) for v in cats.values())
    pending = sum(len(v) for k, v in cats.items() if k != "running")
    exceeded = []
    if cap_auto is not None and auto_blocked > cap_auto:
        exceeded.append("auto_blocked")
    if cap_bad_receipts is not None and bad > cap_bad_receipts:
        exceeded.append("bad_receipt_files")
    cap_probe = {
        "cap_auto": cap_auto,
        "cap_bad_receipts": cap_bad_receipts,
        "auto_blocked": auto_blocked,
        "bad_receipt_files": bad,
        "exceeded": exceeded,
        "ok": not exceeded,
    }
    return {"schema": "auto-backlog-triage/v1",
            "at": now.isoformat(timespec="seconds"),
            "ledger_version": (doc.get("meta") or {}).get("version"),
            "commitments": len(by),
            "auto_blocked": auto_blocked,
            "pending_finished": pending,
            "counts": {k: len(v) for k, v in cats.items()},
            "categories": cats, "bad_receipt_files": bad,
            "inspect_overdue": overdue, "batch_plan": lanes,
            "cap_probe": cap_probe,
            "net_note": "每条审签路自身必增1条AUTO；批内关闭数须≥新开路数"
                        "净增才不升，批量≥%d摊薄，单条审签常态化必净增。"
                        % min_batch}


def cmd_triage(a):
    r = triage(a.ledger, a.workers, a.receipts_dir, a.batch_max, a.min_batch,
               workspace_root=a.workspace_root, repo_root=a.repo_root,
               cap_auto=a.cap_auto, cap_bad_receipts=a.cap_bad_receipts)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print(f"{r['at']} 账本{r['commitments']}条/v{r['ledger_version']} "
              f"AUTO阻塞{r['auto_blocked']}（finished待处置"
              f"{r['pending_finished']}、running{r['counts']['running']}）")
        for k, v in r["counts"].items():
            print(f"  {k}: {v}")
        print(f"  巡检已到期: {len(r['inspect_overdue'])}；"
              f"坏回执文件: {r['bad_receipt_files']}")
        for lane in r["batch_plan"]:
            warn = " ⚠批内<下限净增警告" if lane.get("net_positive_warning") else ""
            print(f"  排批[{lane['lane']}] 关{lane['closes']} "
                  f"新开路{lane['new_lanes']}{warn}: {', '.join(lane['ids'])}")
        mism = [(e["id"], m) for v in r["categories"].values() for e in v
                for m in e.get("binding_mismatch") or []]
        for cid, m in mism:
            print(f"  绑定不符 {cid} {m['file']}: {'; '.join(m['errors'])}")
        print(" ", r["net_note"])
    return 0


def _positive_int(v):
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{v!r} 不是整数")
    if n < 1:
        raise argparse.ArgumentTypeError(f"{v} 须 >=1")
    return n


def _nonneg_int(v):
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{v!r} 不是整数")
    if n < 0:
        raise argparse.ArgumentTypeError(f"{v} 须 >=0")
    return n


def selftest():
    ok = []
    def chk(name, cond):
        ok.append((name, bool(cond)))
    now = datetime(2026, 12, 19, 21, 0, tzinfo=CST)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "x.md").write_text("证据", encoding="utf-8")
        items = [
            {"id": "AUTO-a", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "a", "下一动作": "待独审",
             "巡检时间": "2020-01-01T00:00:00+08:00"},
            {"id": "AUTO-b", "负责席": "刑部", "审查席": "门下",
             "状态": "阻塞", "登记id": "b", "下一动作": "待门下审"},
            {"id": "AUTO-c", "负责席": "尚书", "审查席": "刑部",
             "状态": "阻塞", "登记id": "c", "下一动作": "待审监督"},
            {"id": "AUTO-d", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "d", "下一动作": "真实名单未带扫"},
            {"id": "AUTO-e", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "e", "下一动作": "在跑"},
            {"id": "AUTO-f", "负责席": "工部一席", "审查席": "刑部",
             "状态": "完成", "登记id": "f"},
            # 刑部条件1三例：错席 pass / 缺 seat pass / result 拒绝类
            {"id": "AUTO-g", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "g", "下一动作": "待独审"},
            {"id": "AUTO-h", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "h", "下一动作": "待独审"},
            {"id": "AUTO-i", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "i", "下一动作": "待独审"},
            {"id": "AUTO-j", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "j", "下一动作": "待独审"},
            {"id": "AUTO-k", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": "k", "下一动作": "待独审"},
        ]
        led = td / "led.json"
        led.write_text(json.dumps({"meta": {"version": 7},
                                   "commitments": items}), encoding="utf-8")
        wk = td / "wk.json"
        wk.write_text(json.dumps({"workers": [
            {"id": x, "finishedAt": "2026-12-19T20:00:00+08:00"}
            for x in "abcdghijk"] + [{"id": "e"}]}), encoding="utf-8")
        rd = td / "receipts"; rd.mkdir()

        def receipt(cid, **kw):
            d = {"schema": "console-receipt/v1", "task_id": cid,
                 "seat": "xingbu", "result": "pass",
                 "at": "2026-12-19T20:01:00+08:00", "evidence": ["x.md"]}
            d.update(kw)
            return d
        def put(name, d):
            (rd / name).write_text(json.dumps(d), encoding="utf-8")
        put("r-a.json", receipt("AUTO-a"))
        put("r-g.json", receipt("AUTO-g", seat="menxia"))          # 错席 pass
        h = receipt("AUTO-h"); del h["seat"]
        put("r-h.json", h)                                          # 缺 seat pass
        put("r-i.json", receipt("AUTO-i", result="拒绝"))
        put("r-j.json", receipt("AUTO-j", result="不予通过"))
        put("r-k.json", receipt("AUTO-k", result="no pass"))
        (rd / "bad.json").write_text("not json", encoding="utf-8")
        r = triage(str(led), str(wk), [str(rd)], now=now,
                   workspace_root=td, repo_root=td)
        ready_ids = [e["id"] for e in r["categories"]["ready_adjudicate"]]
        chk("ready only valid pass", ready_ids == ["AUTO-a"])
        chk("menxia=1", r["counts"]["menxia_review"] == 1)
        chk("supervisor=1", r["counts"]["xingbu_review_supervisor"] == 1)
        chk("conditional=markers+rejects",
            r["counts"]["conditional_unclosed"] == 4)
        chk("running=1", r["counts"]["running"] == 1)
        chk("done excluded", r["auto_blocked"] == 10)
        chk("bad receipt counted", r["bad_receipt_files"] == 1)
        chk("overdue flagged", r["inspect_overdue"] == ["AUTO-a"])
        chk("small lane net warning",
            any(l.get("net_positive_warning") for l in r["batch_plan"]))
        other_ids = [e["id"] for e in r["categories"]["xingbu_review_other"]]
        chk("wrong/missing seat pass demoted to review lane",
            sorted(other_ids) == ["AUTO-g", "AUTO-h"])
        mism = {e["id"]: e["binding_mismatch"]
                for v in r["categories"].values() for e in v
                if e.get("binding_mismatch")}
        chk("binding mismatch labelled", sorted(mism) == ["AUTO-g", "AUTO-h"])
        chk("triage at +08:00", r["at"].endswith("+08:00"))
        r_utc = triage(str(led), str(wk), [str(rd)],
                       now=datetime(2026, 12, 19, 13, 0, tzinfo=timezone.utc),
                       workspace_root=td, repo_root=td)
        chk("triage UTC now shown +08:00",
            r_utc["at"] == "2026-12-19T21:00:00+08:00")
        chk("cap_probe default ok", r["cap_probe"]["ok"] and r["cap_probe"]["exceeded"] == [])
        r_cap_hit = triage(str(led), str(wk), [str(rd)], now=now,
                           workspace_root=td, repo_root=td,
                           cap_auto=9, cap_bad_receipts=0)
        chk("cap_probe both exceeded",
            r_cap_hit["cap_probe"]["exceeded"] == ["auto_blocked", "bad_receipt_files"]
            and not r_cap_hit["cap_probe"]["ok"])
        r_cap_eq = triage(str(led), str(wk), [str(rd)], now=now,
                          workspace_root=td, repo_root=td,
                          cap_auto=10, cap_bad_receipts=1)
        chk("cap_probe exact boundary ok",
            r_cap_eq["cap_probe"]["ok"] and r_cap_eq["cap_probe"]["exceeded"] == [])
        try:
            triage(str(led), str(wk), [str(rd)], now=now, cap_auto=-1)
            chk("cap_probe rejects negative cap", False)
        except ValueError:
            chk("cap_probe rejects negative cap", True)
        good = receipt("AUTO-a")
        def chkdoc(d, cid="AUTO-a", rev="刑部", own="工部一席"):
            return check_receipt_doc(d, cid, rev, own, now=now,
                                     workspace_root=td, repo_root=td)
        chk("good receipt passes", chkdoc(good) == [])
        chk("batch-name task_id rejected",
            chkdoc(dict(good, task_id="stable-batch")))
        chk("wrong seat rejected", chkdoc(dict(good, seat="menxia")))
        chk("self-review rejected",
            chkdoc(dict(good, seat="gongbu"), rev="工部"))
        # 刑部条件2：evidence 五类负控 + 自由文本 + at 未来
        chk("evidence empty rejected", chkdoc(dict(good, evidence=[])))
        noev = dict(good); del noev["evidence"]
        chk("evidence missing rejected", chkdoc(noev))
        chk("evidence nonexistent rejected",
            chkdoc(dict(good, evidence=["nope/missing.md"])))
        chk("evidence ~/ rejected",
            chkdoc(dict(good, evidence=["~/workspace/x.md"])))
        chk("evidence traversal rejected",
            chkdoc(dict(good, evidence=["../x.md"])))
        chk("evidence abs rejected",
            chkdoc(dict(good, evidence=["/x/y.md"])))
        chk("evidence free-text rejected",
            chkdoc(dict(good, evidence=["亲核:自测全过"])))
        chk("evidence workspace-prefix resolves",
            chkdoc(dict(good, evidence=["workspace/x.md"])) == [])
        chk("bad at rejected", chkdoc(dict(good, at="")))
        chk("future at rejected",
            chkdoc(dict(good, at="2026-12-19T22:00:00+08:00")))
        chk("at within tolerance passes",
            chkdoc(dict(good, at="2026-12-19T21:04:00+08:00")) == [])
        chk("naive at as CST passes",
            chkdoc(dict(good, at="2026-12-19T20:01:00")) == [])
        # 刑部条件3：参数校验（CLI 层 exit 2，函数层 ValueError）
        for bad_v in ("0", "-1", "x"):
            try:
                _positive_int(bad_v)
                chk(f"positive_int rejects {bad_v}", False)
            except argparse.ArgumentTypeError:
                chk(f"positive_int rejects {bad_v}", True)
        try:
            triage(str(led), str(wk), [str(rd)], batch_max=0, now=now,
                   workspace_root=td, repo_root=td)
            chk("triage batch_max=0 raises", False)
        except ValueError:
            chk("triage batch_max=0 raises", True)
        chk("whitelist pass/通过/无条件通过",
            all(result_is_unconditional_pass(x)
                for x in ("pass", " PASS ", "通过", "无条件通过")))
        chk("whitelist rejects 拒绝/不予通过/no pass/有条件通过",
            not any(result_is_unconditional_pass(x) for x in
                    ("拒绝", "不予通过", "no pass", "有条件通过",
                     "conditional", "pass（限本条）")))
        # 词法 advisory（DeepSeek编码3）：只附加不改判定
        adv_good = {"schema": "console-receipt/v1", "task_id": "AUTO-a",
                    "seat": "刑部", "result": "conditional_pass",
                    "evidence": ["x.md"]}
        adv = lexical_advisory(adv_good, "AUTO-a", "刑部")
        chk("advisory variant+array ok", adv["status"] == "ok"
            and adv["advisory_only"] is True)
        chk("advisory unknown result warns",
            lexical_advisory(dict(adv_good, result="done"),
                             "AUTO-a", "刑部")["status"] == "warnings")
        chk("advisory string evidence warns not ok",
            lexical_advisory(dict(adv_good, evidence="x.md"),
                             "AUTO-a", "刑部")["status"] == "warnings")
        chk("advisory non-dict warns",
            lexical_advisory(None, "AUTO-a", "刑部")["status"] == "warnings")
        def _boom():
            raise ImportError("simulated missing module")
        chk("advisory module missing degraded",
            lexical_advisory(adv_good, "AUTO-a", "刑部",
                             _loader=_boom)["status"] == "degraded")
        chk("advisory non-list return degraded",
            lexical_advisory(adv_good, "AUTO-a", "刑部",
                             _check_fn=lambda *a: None)["status"]
            == "degraded")
        def _exit0(*a):
            raise SystemExit(0)
        chk("advisory check_fn SystemExit degraded",
            lexical_advisory(adv_good, "AUTO-a", "刑部",
                             _check_fn=_exit0)["status"] == "degraded")
        chk("advisory loader SystemExit degraded",
            lexical_advisory(adv_good, "AUTO-a", "刑部",
                             _loader=_exit0)["status"] == "degraded")
        _evil_doc = dict(adv_good, evidence={"n": [1]},
                         result=["pass", {"n": [1]}],
                         schema={"n": [1]})
        import copy as _copy
        _evil_before = _copy.deepcopy(_evil_doc)
        def _evil(probe, cid, seat):
            probe["evidence"]["n"].append(2)
            probe["result"][1]["n"].append(2)
            probe["schema"]["n"].append(2)
            return []
        lexical_advisory(_evil_doc, "AUTO-a", "刑部", _check_fn=_evil)
        chk("advisory three-shape deepcopy unchanged",
            _evil_doc == _evil_before)
        chk("superlong evidence errors not crash",
            bool(chkdoc(dict(good, evidence=["a" * 5000 + ".md"]))))
        _before = _copy.deepcopy(adv_good)
        lexical_advisory(adv_good, "AUTO-a", "刑部")
        chk("advisory doc unchanged", adv_good == _before)
    failed = [n for n, v in ok if not v]
    for n, v in ok:
        print(("PASS " if v else "FAIL ") + n)
    print(f"selftest {len(ok) - len(failed)}/{len(ok)}")
    return 1 if failed else 0


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--selftest", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    base = _REPO_ROOT
    for name in ("issue-template", "issue-check", "triage"):
        s = sub.add_parser(name)
        s.add_argument("--ledger", default=str(
            base / "backend/data/commitments.json"))
        s.add_argument("--workspace-root", default=None,
                       help="evidence 基准 workspace 根（默认仓库父目录）")
        s.add_argument("--repo-root", default=None,
                       help="evidence 基准仓库根（默认脚本所在仓库）")
        if name != "triage":
            s.add_argument("--commitment-id", required=True)
        if name == "issue-template":
            s.add_argument("--seat", required=True)
        if name == "issue-check":
            s.add_argument("receipt")
            s.add_argument("--json", action="store_true",
                           help="输出 {ok,errors,lexical_advisory} 单 JSON"
                                "对象（advisory 不改 exit）")
        if name == "triage":
            s.add_argument("--workers", default=str(
                base / "backend/data/workers-live.json"))
            s.add_argument("--receipts-dir", action="append", default=[])
            s.add_argument("--batch-max", type=_positive_int, default=8)
            s.add_argument("--min-batch", type=_positive_int, default=4)
            s.add_argument("--cap-auto", type=_nonneg_int, default=None)
            s.add_argument("--cap-bad-receipts", type=_nonneg_int, default=None)
            s.add_argument("--json", action="store_true")
    a = p.parse_args()
    if a.selftest:
        return selftest()
    if a.cmd == "triage" and not a.receipts_dir:
        a.receipts_dir = [str(base / "receipts"),
                          str(base.parent / "frontend-20261218/receipts")]
    fn = {"issue-template": cmd_issue_template,
          "issue-check": cmd_issue_check, "triage": cmd_triage}.get(a.cmd)
    if fn is None:
        p.print_help()
        return 2
    try:
        return fn(a)
    except (OSError, json.JSONDecodeError, ValueError) as e:
        print(f"IO/解析/参数错误：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
