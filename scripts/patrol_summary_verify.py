#!/usr/bin/env python3
"""巡检摘要定式行只读校验器（续批29返工，本地未推云端，待刑部复核）。

背景：21:46 轮 cron result_summary 为空、22:01 轮无 patrol 定式行，
靠人工亲查才发现。分类器只判日志、不读摘要；本校验器补缺行检测：
给定一轮 cron 摘要文本与该轮锚点，机械核验双定式行恰各一行、格式
严格、anchor 与锚点对齐、exit/verdict/步表自洽。首审封驳后按现行
cron 第8/10步定式契约重写（十码/note 枚举/步号域/时刻合法性），
合法 pending/alarm/exit2/降级/note 变体形不误拒，自相矛盾形全拒。

定式行（与 cron 第8/10步口径逐字一致）：
  ensure_watch（第8步，短码十码：ok / pending-logError /
      pending-回退已报 / pending-疑似跳步已报 / alarm-断行 /
      alarm-重复 / alarm-ok非true / exit2-读不到jsonl /
      exit2-入参错误 / exit2-脚本无法运行）：
    exit0/1 形：ensure_watch exit=<0|1>
        anchors=<HHMMSS>=<七码之一>,<HHMMSS>=<七码之一>
        [ note=查不到前轮摘要按第1轮]
        （恰两锚点、不重复、含本轮锚点；exit0 不得含 alarm-*，
        pending-疑似跳步已报 exit 仍 0 合法；exit1 至少一 alarm-*）
    exit2 形：ensure_watch exit=2 anchors=unavailable
        verdict=<exit2三码之一> [ note=查不到前轮摘要按首轮]
        （无锚点可对齐，明标降级不查 anchors 含本轮；
        patrol 行 anchor 为 HHMMSS 时仍须与本轮锚点对齐）
  patrol_attribution（第10步）：exit=<0|1|2|3>
      verdict=<ok|mechanism_failed|unknown|business_blocked>
      anchor=<HHMMSS|unavailable> fail_steps=<none|步号表>
      biz_steps=<none|步号表> unknown_steps=<none|步号表>
      [ note=<码>[,<码>...]]
      note 码只许 anchor-long-round / anchor-unresolved /
      anchor-default-fallback / anchor-mismatch / long-round /
      already-reported / classifier-unavailable / 查不到前轮摘要按首轮，
      逗号组合、不重复。步号限 {1,4,5,6,7,8,9}、biz_steps 限
      {5,6,9}；anchor/anchors 时刻须 HH<24、MM<60、SS<60。
      降级码（anchor-unresolved/anchor-default-fallback/long-round/
      classifier-unavailable）须 exit=2 且三表全 none；anchor=
      unavailable 须 exit=2、三表全 none 且带 anchor-unresolved/
      anchor-default-fallback/classifier-unavailable 之一，明标降级
      不查 anchor 对齐；note 含 anchor-mismatch 时明标锚点不一致，
      不查 ensure anchors 含本轮（其余自洽不放松）。exit1 带
      biz/unknown、exit2 带 fail/biz 系混合归因合法形，不拦；
      ensure exit2 轮 patrol 须降级定式（第10步③无 anchors 直接
      降级，不跑分类器冒充本轮）。

  succession_rerun（第6步g收尾明标，续批31定式、续批33尾检）：
    succession_rerun=done seq=<正整数,无前导零> exit=<0|1|2>
    或 succession_rerun=none
        reason=<probe-exit0|probe-exit2|probe-unavailable|round-aborted>

--tail（续批33）：在双行校验之上机械核末三行——succession_rerun/
ensure_watch/patrol_attribution 恰各一行、为摘要最后三行且顺序
succession_rerun→ensure_watch→patrol_attribution 连续无空行间隔、
patrol 为末行其后无任何文字（仅容忍文末单个换行终止符，patrol 后
空行/文字均拒）、三行行首行尾无空格、succession 格式合法（上式）。
不带 --tail 时旧行为逐字不变（不核 succession 行、不核末行位置）。

判定：exit 0=双行齐且自洽（--tail 时另须末三行齐序）；1=摘要证据缺失/矛盾（空摘要、缺行、
重复行、anchor 不对齐、exit/verdict/步表/短码矛盾）——只证摘要证据
不成立，不等于巡检机制失败，机制定性仍归 patrol_attribution；
2=用法错误。永不写文件、不改 cron、不跑分类器补行。
caller 自报不可区分手动冒充不在本校验器能力内（摘要本身可伪造），
证据强度仍是 scheduled 触发+时刻链+日志互证，明标不冒充。
用法：python3 scripts/patrol_summary_verify.py --anchor HHMMSS
      (--summary-file PATH | --summary-text TEXT) [--tail] [--json]
      --selftest 跑隔离夹具。
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from freepool_utils import fmt_bytes, safe_text, truncate_text  # noqa: E402  免费池7接入（待刑部审）

VERDICT_BY_EXIT = {0: "ok", 1: "mechanism_failed", 2: "unknown",
                   3: "business_blocked"}
SEVEN_CODES = ("ok", "pending-logError", "pending-回退已报",
               "pending-疑似跳步已报", "alarm-断行", "alarm-重复",
               "alarm-ok非true")
EXIT2_CODES = ("exit2-读不到jsonl", "exit2-入参错误", "exit2-脚本无法运行")
NOTE_CODES = ("anchor-long-round", "anchor-unresolved",
              "anchor-default-fallback", "anchor-mismatch", "long-round",
              "already-reported", "classifier-unavailable",
              "查不到前轮摘要按首轮")
DEGRADED_NOTES = {"anchor-unresolved", "anchor-default-fallback",
                  "long-round", "classifier-unavailable"}
UNAVAILABLE_NOTES = {"anchor-unresolved", "anchor-default-fallback",
                     "classifier-unavailable"}
STEP_DOMAIN = {1, 4, 5, 6, 7, 8, 9}
BIZ_DOMAIN = {5, 6, 9}
_SEVEN = "|".join(SEVEN_CODES)
_EXIT2 = "|".join(EXIT2_CODES)
_NOTE = "|".join(NOTE_CODES)
ENSURE_RE = re.compile(
    r"^ensure_watch exit=(?:([01]) anchors="
    r"(\d{6}=(?:" + _SEVEN + r"),\d{6}=(?:" + _SEVEN + r"))"
    r"( note=查不到前轮摘要按第1轮)?"
    r"|2 anchors=unavailable verdict=(" + _EXIT2 + r")"
    r"( note=查不到前轮摘要按首轮)?)$")
PATROL_RE = re.compile(
    r"^patrol_attribution exit=([0123]) "
    r"verdict=(ok|mechanism_failed|unknown|business_blocked) "
    r"anchor=(\d{6}|unavailable) "
    r"fail_steps=(none|\d+(?:,\d+)*) biz_steps=(none|\d+(?:,\d+)*) "
    r"unknown_steps=(none|\d+(?:,\d+)*)"
    r"(?: note=(" + _NOTE + r")(?:,(" + _NOTE + r"))*)?$")


SUCCESSION_RE = re.compile(
    r"^succession_rerun=(?:done seq=([1-9]\d*) exit=([012])"
    r"|none reason=(probe-exit0|probe-exit2|probe-unavailable|round-aborted))$")
TAIL_PREFIXES = ("succession_rerun", "ensure_watch ", "patrol_attribution ")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _sanitize_surrogates(text):
    """免费池15：孤代理字符替换为 U+FFFD（无代理字符原样返回）。"""
    return _SURROGATE_RE.sub("\ufffd", text)


def _time_ok(hhmmss):
    return (int(hhmmss[0:2]) < 24 and int(hhmmss[2:4]) < 60
            and int(hhmmss[4:6]) < 60)


def _steps(s, label, domain, errors):
    if s == "none":
        return []
    out = []
    for tok in s.split(","):
        if len(tok) > 18:
            # 免费池15：超长步号 token 不做 int 转换（>4300 位撞
            # int→str 上限抛 ValueError），错误摘录截 120 字防超长
            # 输出；入列用规范化值（去前导零后 ≤18 位转 int、更长
            # 用规范串），保重复步号检测语义与原 int 路径一致。
            canon = tok.lstrip("0") or "0"
            if tok.startswith("0"):
                errors.append(f"{label} 步号 {truncate_text(tok, 120)}"
                              " 非规范写法（前导零）")
            else:
                errors.append(f"{label} 步号 {truncate_text(tok, 120)}"
                              f" 不在域 {sorted(domain)} 内")
            out.append(int(canon) if len(canon) <= 18 else canon)
            continue
        n = int(tok)
        if str(n) != tok:
            errors.append(f"{label} 步号 {tok} 非规范写法（前导零）")
        elif n not in domain:
            errors.append(f"{label} 步号 {n} 不在域 {sorted(domain)} 内")
        out.append(n)
    return out


def verify(summary, anchor_hhmmss, tail=False):
    """返回 (ok, errors)。summary 为 None/空=证据缺失。

    tail=True（续批33）另核末三行恰各一行、顺序
    succession_rerun→ensure_watch→patrol_attribution 连续居末、
    patrol 为末行其后无文字、succession 格式合法；默认 False
    时旧行为逐字不变。
    """
    errors = []
    # 免费池15：anchor 非字符串（int/bool/list/bytes 等）回既有错误
    # 信息，不让 re.fullmatch 抛 TypeError（CLI 恒传 str，API 直调防护）
    if not isinstance(anchor_hhmmss, str) \
            or not re.fullmatch(r"\d{6}", anchor_hhmmss):
        return False, ["anchor 须为 HHMMSS 六位"]
    if not _time_ok(anchor_hhmmss):
        return False, [f"anchor {anchor_hhmmss} 时刻不合法（HH<24、MM<60、SS<60）"]
    summary = safe_text(summary)  # 非字符串按空摘要判错（原为 AttributeError 崩溃）
    # 免费池15：孤代理字符（argv surrogateescape/API 直调）替换为
    # U+FFFD，防错误摘录 json/文本打印与 summary_size encode 抛
    # UnicodeEncodeError；定式行恒 ASCII，判定语义不变
    summary = _sanitize_surrogates(summary)
    if not summary.strip():
        return False, ["摘要为空：双定式行缺失，摘要证据不成立"
                       "（不等于机制失败，机制定性归分类器日志判定）"]
    lines = [ln.strip() for ln in summary.split("\n")]
    ensure = [ln for ln in lines if ln.startswith("ensure_watch ")]
    patrol = [ln for ln in lines if ln.startswith("patrol_attribution ")]
    if len(ensure) != 1:
        errors.append(f"ensure_watch 定式行须恰一行，实得 {len(ensure)} 行")
    if len(patrol) != 1:
        errors.append(f"patrol_attribution 定式行须恰一行，实得 {len(patrol)} 行")

    # 先解析 patrol note：anchor-mismatch 明标时豁免 ensure 含本轮核查。
    pm = PATROL_RE.match(patrol[0]) if patrol else None
    notes = []
    if pm:
        # note 组合尾段在 group(8) 之后无法逐组捕获，改从行尾切分复核。
        note_tail = patrol[0].split(" note=", 1)
        if len(note_tail) == 2:
            notes = note_tail[1].split(",")
    mismatch_marked = "anchor-mismatch" in notes

    ensure_exit2 = False
    if ensure:
        m = ENSURE_RE.match(ensure[0])
        if not m:
            errors.append(f"ensure_watch 行格式不合定式: {truncate_text(ensure[0], 120)}")
        elif m.group(1) is not None:  # exit0/1 形
            code = int(m.group(1))
            pairs = [p.split("=", 1) for p in m.group(2).split(",")]
            times = [t for t, _ in pairs]
            codes = [c for _, c in pairs]
            for t in times:
                if not _time_ok(t):
                    errors.append(f"ensure anchors 时刻 {t} 不合法"
                                  "（HH<24、MM<60、SS<60）")
            if len(set(times)) != len(times):
                errors.append(f"ensure anchors 两锚点重复: {m.group(2)}")
            if anchor_hhmmss not in times and not mismatch_marked:
                errors.append(f"ensure_watch anchors 未含本轮锚点 {anchor_hhmmss}")
            alarms = [c for c in codes if c.startswith("alarm-")]
            if code == 0 and alarms:
                errors.append(f"ensure exit=0 不得含 alarm 短码: {','.join(alarms)}")
            if code == 1 and not alarms:
                errors.append("ensure exit=1 须至少一 alarm 短码，实得 "
                              + ",".join(codes))
        elif m.group(4) is not None:  # exit2 形明标降级，不查含本轮
            ensure_exit2 = True

    if patrol:
        if not pm:
            errors.append(f"patrol_attribution 行格式不合定式: {truncate_text(patrol[0], 160)}")
        else:
            code, verdict, anchor = int(pm.group(1)), pm.group(2), pm.group(3)
            fail = _steps(pm.group(4), "fail_steps", STEP_DOMAIN, errors)
            biz = _steps(pm.group(5), "biz_steps", BIZ_DOMAIN, errors)
            unk = _steps(pm.group(6), "unknown_steps", STEP_DOMAIN, errors)
            if len(notes) != len(set(notes)):
                errors.append(f"patrol note 码重复: {','.join(notes)}")
            degraded = [n for n in notes if n in DEGRADED_NOTES]
            if anchor == "unavailable":
                if not (code == 2 and not fail and not biz and not unk
                        and UNAVAILABLE_NOTES & set(notes)):
                    errors.append("anchor=unavailable 须 exit=2、三表全 none 且带"
                                  " anchor-unresolved/anchor-default-fallback/"
                                  "classifier-unavailable 之一")
            else:
                if not _time_ok(anchor):
                    errors.append(f"patrol anchor={anchor} 时刻不合法"
                                  "（HH<24、MM<60、SS<60）")
                if anchor != anchor_hhmmss:
                    errors.append(f"patrol anchor={anchor} 与本轮锚点 "
                                  f"{anchor_hhmmss} 不对齐")
            if VERDICT_BY_EXIT[code] != verdict:
                errors.append(f"exit={code} 与 verdict={verdict} 矛盾")
            if ensure_exit2 and not degraded:
                errors.append("ensure exit=2 轮 patrol 须降级定式"
                              "（exit=2 三表全 none 带降级 note）")
            if degraded and not (code == 2 and not fail and not biz and not unk):
                errors.append("降级 note（" + ",".join(degraded)
                              + "）须 exit=2 且三表全 none")
            if code == 0 and (fail or biz or unk):
                errors.append("exit=0 ok 须三表全 none")
            if code == 3 and (fail or unk or not biz):
                errors.append("exit=3 business_blocked 须 fail/unknown=none 且 biz 非空")
            if code == 1 and not fail:
                errors.append("exit=1 mechanism_failed 须 fail_steps 非空")
            if code == 2 and not unk and not degraded:
                errors.append("exit=2 unknown 须 unknown_steps 非空或降级形")
            seen = fail + biz + unk
            if len(seen) != len(set(seen)):
                errors.append("步号在三表中重复")
    if tail:
        errors.extend(_tail_errors(summary))
    return not errors, errors


def _tail_errors(summary):
    """末三行尾检（续批33）：恰各一行、连续居末、顺序固定、patrol 末行。"""
    errors = []
    raw = summary.split("\n")
    # 仅容忍文末单个换行终止符；patrol 后空行（即末尾双换行）仍拒。
    if raw and raw[-1] == "":
        raw = raw[:-1]
    raw = [ln[:-1] if ln.endswith("\r") else ln for ln in raw]
    succ = [ln for ln in raw if ln.strip().startswith("succession_rerun")]
    if len(succ) != 1:
        errors.append(f"succession_rerun 定式行须恰一行，实得 {len(succ)} 行")
    elif not SUCCESSION_RE.match(succ[0].strip()):
        errors.append("succession_rerun 行格式不合定式（须 "
                      "succession_rerun=done seq=<正整数> exit=<0|1|2> 或 "
                      "succession_rerun=none reason=<probe-exit0|probe-exit2|"
                      f"probe-unavailable|round-aborted>）: {truncate_text(succ[0].strip(), 120)}")
    if len(raw) < 3:
        errors.append("摘要不足三行，末三行尾检不成立")
        return errors
    last3 = raw[-3:]
    for ln, prefix in zip(last3, TAIL_PREFIXES):
        if not ln.startswith(prefix):
            errors.append(
                "末三行顺序/位置不合（须依次 succession_rerun→ensure_watch→"
                f"patrol_attribution 连续居末、patrol 为末行其后无文字），"
                f"实得末三行首词: {[x.split(' ')[0].split('=')[0] for x in last3]}")
            break
    for ln in last3:
        if ln != ln.strip():
            errors.append(f"末三行行首/行尾不得有空格: {truncate_text(ln, 120)!r}")
            break
    return errors


def verify_tail_lines(succession, ensure, patrol, anchor_hhmmss):
    """三行原文尾检（patrol_tail_record 落盘前/核验共用同一逻辑）。"""
    for label, ln in (("succession", succession), ("ensure", ensure),
                      ("patrol", patrol)):
        if not isinstance(ln, str) or not ln or "\n" in ln or "\r" in ln:
            return False, [f"{label} 行须为单行非空字符串"]
    return verify("\n".join((succession, ensure, patrol)),
                  anchor_hhmmss, tail=True)


def selftest():
    good3 = ("ensure_watch exit=0 anchors=221652=ok,223152=ok\n"
             "patrol_attribution exit=3 verdict=business_blocked anchor=223152 "
             "fail_steps=none biz_steps=5,6,9 unknown_steps=none")
    patrol_ok = ("patrol_attribution exit=0 verdict=ok anchor=223152 "
                 "fail_steps=none biz_steps=none unknown_steps=none")
    ensure_ok = "ensure_watch exit=0 anchors=221652=ok,223152=ok"
    cases = [
        ("exit3双行齐", good3, "223152", True),
        ("空摘要", "", "214652", False),
        ("None摘要", None, "214652", False),
        ("缺patrol行", "ensure_watch exit=0 anchors=214652=ok,220152=ok",
         "220152", False),
        ("patrol重复", good3 + "\n" + good3.split("\n")[1], "223152", False),
        ("anchor不对齐", good3, "221652", False),
        ("exit/verdict矛盾", good3.replace("exit=3", "exit=1"), "223152", False),
        ("exit3带fail", good3.replace("fail_steps=none", "fail_steps=6"),
         "223152", False),
        ("exit0全好", ensure_ok + "\n" + patrol_ok, "223152", True),
        ("exit1机制失败",
         "ensure_watch exit=1 anchors=221652=ok,223152=alarm-断行\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none", "223152", True),
        ("exit2降级形",
         "ensure_watch exit=2 anchors=unavailable verdict=exit2-读不到jsonl\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=classifier-unavailable", "223152", True),
        ("exit2无unknown步", ensure_ok + "\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=none", "223152", False),
        ("句中定式不计数", "本轮 ensure_watch exit=0 anchors=223152=ok 已报\n"
         + good3.split("\n")[1], "223152", False),
        # --- 封驳1：十码合法形 ---
        ("exit0 pending-logError",
         "ensure_watch exit=0 anchors=221652=ok,223152=pending-logError\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=8", "223152", True),
        ("exit0 pending-疑似跳步已报",
         "ensure_watch exit=0 anchors=221652=ok,223152=pending-疑似跳步已报\n"
         + patrol_ok, "223152", True),
        ("exit0 pending-回退已报",
         "ensure_watch exit=0 anchors=221652=ok,223152=pending-回退已报\n"
         + patrol_ok, "223152", True),
        ("exit1 alarm+pending",
         "ensure_watch exit=1 anchors=221652=alarm-断行,223152=pending-logError\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none", "223152", True),
        ("exit1 alarm-重复/ok非true",
         "ensure_watch exit=1 anchors=221652=alarm-重复,223152=alarm-ok非true\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none", "223152", True),
        ("exit2 入参错误+note按首轮",
         "ensure_watch exit=2 anchors=unavailable verdict=exit2-入参错误 "
         "note=查不到前轮摘要按首轮\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=classifier-unavailable", "223152", True),
        ("exit2 脚本无法运行+anchor-unresolved unavailable",
         "ensure_watch exit=2 anchors=unavailable verdict=exit2-脚本无法运行\n"
         "patrol_attribution exit=2 verdict=unknown anchor=unavailable "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=anchor-unresolved", "223152", True),
        ("ensure note查不到前轮摘要按第1轮",
         "ensure_watch exit=1 anchors=221652=alarm-断行,223152=pending-logError "
         "note=查不到前轮摘要按第1轮\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none", "223152", True),
        ("exit0带alarm拒",
         "ensure_watch exit=0 anchors=221652=ok,223152=alarm-断行\n"
         + patrol_ok, "223152", False),
        ("exit1无alarm拒",
         "ensure_watch exit=1 anchors=221652=ok,223152=pending-logError\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none", "223152", False),
        ("锚点重复拒",
         "ensure_watch exit=0 anchors=223152=ok,223152=ok\n" + patrol_ok,
         "223152", False),
        ("锚点重复异码拒",
         "ensure_watch exit=1 anchors=223152=ok,223152=alarm-断行\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none", "223152", False),
        ("anchors仅一元素拒",
         "ensure_watch exit=0 anchors=223152=ok\n" + patrol_ok,
         "223152", False),
        ("anchors三元素拒",
         "ensure_watch exit=0 anchors=220152=ok,221652=ok,223152=ok\n"
         + patrol_ok, "223152", False),
        ("旧码fail拒",
         "ensure_watch exit=0 anchors=221652=ok,223152=fail\n" + patrol_ok,
         "223152", False),
        ("旧码unknown拒",
         "ensure_watch exit=2 anchors=221652=ok,223152=unknown\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=classifier-unavailable", "223152", False),
        ("exit2 verdict七码拒",
         "ensure_watch exit=2 anchors=unavailable verdict=ok\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=classifier-unavailable", "223152", False),
        ("exit0 unavailable拒",
         "ensure_watch exit=0 anchors=unavailable verdict=exit2-读不到jsonl\n"
         + patrol_ok, "223152", False),
        ("ensure note乱写拒",
         ensure_ok + " note=乱写\n" + patrol_ok, "223152", False),
        ("ensure不含本轮拒",
         "ensure_watch exit=0 anchors=220152=ok,221652=ok\n" + patrol_ok,
         "223152", False),
        # --- 封驳2：patrol note 枚举 ---
        ("note already-reported",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none "
         "note=already-reported", "223152", True),
        ("note anchor-long-round,long-round",
         "ensure_watch exit=0 anchors=223152=ok,224652=ok\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=anchor-long-round,long-round", "223152", True),
        ("note anchor-long-round非降级",
         "ensure_watch exit=0 anchors=223152=ok,224652=ok\n"
         "patrol_attribution exit=3 verdict=business_blocked anchor=223152 "
         "fail_steps=none biz_steps=5 unknown_steps=none "
         "note=anchor-long-round", "223152", True),
        ("note anchor-mismatch明标",
         "ensure_watch exit=0 anchors=220152=ok,221652=ok\n"
         "patrol_attribution exit=3 verdict=business_blocked anchor=223152 "
         "fail_steps=none biz_steps=5 unknown_steps=none "
         "note=anchor-mismatch", "223152", True),
        ("note 查不到前轮摘要按首轮",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none "
         "note=查不到前轮摘要按首轮", "223152", True),
        ("note anchor-default-fallback降级",
         ensure_ok + "\n"
         "patrol_attribution exit=2 verdict=unknown anchor=unavailable "
         "fail_steps=none biz_steps=none unknown_steps=none "
         "note=anchor-default-fallback", "223152", True),
        ("note乱写拒",
         ensure_ok + "\n" + patrol_ok + " note=乱写", "223152", False),
        ("note组合含乱码拒",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none "
         "note=already-reported,乱写", "223152", False),
        ("note重复拒",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=none unknown_steps=none "
         "note=already-reported,already-reported", "223152", False),
        ("降级note非exit2拒",
         ensure_ok + "\n" + patrol_ok + " note=long-round",
         "223152", False),
        ("classifier-unavailable带unknown步拒",
         ensure_ok + "\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=8 "
         "note=classifier-unavailable", "223152", False),
        ("anchor unavailable无降级码拒",
         ensure_ok + "\n"
         "patrol_attribution exit=0 verdict=ok anchor=unavailable "
         "fail_steps=none biz_steps=none unknown_steps=none",
         "223152", False),
        # --- 封驳3：步号域/时刻/矛盾 ---
        ("biz_steps 0,99拒",
         ensure_ok + "\n"
         "patrol_attribution exit=3 verdict=business_blocked anchor=223152 "
         "fail_steps=none biz_steps=0,99 unknown_steps=none",
         "223152", False),
        ("biz_steps域外1拒",
         ensure_ok + "\n"
         "patrol_attribution exit=3 verdict=business_blocked anchor=223152 "
         "fail_steps=none biz_steps=1 unknown_steps=none", "223152", False),
        ("fail_steps域外2拒",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=2 biz_steps=none unknown_steps=none", "223152", False),
        ("unknown_steps域外10拒",
         ensure_ok + "\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=10", "223152", False),
        ("步号前导零拒",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=01 biz_steps=none unknown_steps=none", "223152", False),
        ("步号尾逗号拒",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=1, biz_steps=none unknown_steps=none", "223152", False),
        ("步号三表重复拒",
         ensure_ok + "\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=5 biz_steps=5 unknown_steps=none", "223152", False),
        ("patrol anchor 999999拒",
         ensure_ok + "\n"
         "patrol_attribution exit=0 verdict=ok anchor=999999 "
         "fail_steps=none biz_steps=none unknown_steps=none",
         "999999", False),
        ("ensure anchors时刻不合法拒",
         "ensure_watch exit=0 anchors=221652=ok,246052=ok\n"
         "patrol_attribution exit=0 verdict=ok anchor=246052 "
         "fail_steps=none biz_steps=none unknown_steps=none",
         "246052", False),
        ("入参anchor时刻不合法拒", good3, "236060", False),
        ("exit1带biz/unknown混合合法",
         "ensure_watch exit=1 anchors=221652=ok,223152=alarm-断行\n"
         "patrol_attribution exit=1 verdict=mechanism_failed anchor=223152 "
         "fail_steps=8 biz_steps=5 unknown_steps=7", "223152", True),
        ("ensure exit2配patrol exit0拒",
         "ensure_watch exit=2 anchors=unavailable verdict=exit2-读不到jsonl\n"
         + patrol_ok, "223152", False),
        ("ensure exit2配patrol非降级unknown拒",
         "ensure_watch exit=2 anchors=unavailable verdict=exit2-读不到jsonl\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=none biz_steps=none unknown_steps=8", "223152", False),
        ("exit2带fail/biz混合合法",
         ensure_ok + "\n"
         "patrol_attribution exit=2 verdict=unknown anchor=223152 "
         "fail_steps=8 biz_steps=5 unknown_steps=7", "223152", True),
    ]
    # --- 续批33 --tail 尾检 ---
    succ_done = "succession_rerun=done seq=77 exit=1"
    succ_none = "succession_rerun=none reason=probe-exit0"
    tail_good = "散文一句\n" + succ_done + "\n" + ensure_ok + "\n" + patrol_ok
    tail_cases = [
        ("tail正常done", tail_good, True),
        ("tail正常none", succ_none + "\n" + ensure_ok + "\n" + patrol_ok, True),
        ("tail末尾单换行", tail_good + "\n", True),
        ("tail缺succession", ensure_ok + "\n" + patrol_ok, False),
        ("tail错序", ensure_ok + "\n" + succ_done + "\n" + patrol_ok, False),
        ("tail patrol后跟文字", tail_good + "\n关键文件清单", False),
        ("tail patrol后空行", tail_good + "\n\n", False),
        ("tail三行间空行",
         succ_done + "\n\n" + ensure_ok + "\n" + patrol_ok, False),
        ("tail none乱码",
         "succession_rerun=none reason=乱写\n" + ensure_ok + "\n" + patrol_ok,
         False),
        ("tail done缺seq",
         "succession_rerun=done exit=1\n" + ensure_ok + "\n" + patrol_ok,
         False),
        ("tail done seq0",
         "succession_rerun=done seq=0 exit=1\n" + ensure_ok + "\n" + patrol_ok,
         False),
        ("tail done seq前导零",
         "succession_rerun=done seq=007 exit=1\n" + ensure_ok + "\n" + patrol_ok,
         False),
        ("tail done exit3",
         "succession_rerun=done seq=77 exit=3\n" + ensure_ok + "\n" + patrol_ok,
         False),
        ("tail succession重复",
         succ_done + "\n" + succ_done + "\n" + ensure_ok + "\n" + patrol_ok,
         False),
        ("tail patrol行首空格", tail_good.replace("\npatrol", "\n patrol"), False),
        ("tail succession空格形",
         "succession_rerun done seq=77 exit=1\n" + ensure_ok + "\n" + patrol_ok,
         False),
    ]
    bad = 0
    for name, summary, anchor, want in cases:
        ok, errors = verify(summary, anchor)
        if ok != want:
            bad += 1
            print(f"FAIL {name}: ok={ok} want={want} errors={errors}")
    for name, summary, want in tail_cases:
        ok, errors = verify(summary, "223152", tail=True)
        if ok != want:
            bad += 1
            print(f"FAIL {name}: ok={ok} want={want} errors={errors}")
    # 不带 --tail 旧行为不变：缺 succession / patrol 后跟文字仍只核双行。
    old_cases = [
        ("无tail缺succession旧行为", ensure_ok + "\n" + patrol_ok, True),
        ("无tail patrol后跟文字旧行为", tail_good + "\n关键文件清单", True),
    ]
    for name, summary, want in old_cases:
        ok, errors = verify(summary, "223152")
        if ok != want:
            bad += 1
            print(f"FAIL {name}: ok={ok} want={want} errors={errors}")
    total = len(cases) + len(tail_cases) + len(old_cases)
    print(f"selftest {total - bad}/{total}")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="巡检摘要定式行只读校验")
    ap.add_argument("--anchor", help="本轮锚点 HHMMSS（CST）")
    ap.add_argument("--summary-file")
    ap.add_argument("--summary-text")
    ap.add_argument("--tail", action="store_true",
                    help="另核末三行 succession_rerun→ensure_watch→"
                         "patrol_attribution 恰各一行连续居末、patrol 为末行")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.anchor or (args.summary_file is None) == (args.summary_text is None):
        print("用法错误：须 --anchor 且 --summary-file/--summary-text 恰给一",
              file=sys.stderr)
        return 2
    if args.summary_file:
        try:
            with open(args.summary_file, encoding="utf-8") as f:
                summary = f.read()
        except (OSError, UnicodeDecodeError) as e:
            # 免费池16：非法字节 UnicodeDecodeError（ValueError 子类，
            # 非 OSError）原漏捕抛 traceback 且 exit1 冒充证据不成立；
            # 与读文件失败同口径 exit2、stderr 明标，不假绿
            print(f"读摘要文件失败: {e}", file=sys.stderr)
            return 2
    else:
        summary = args.summary_text
    ok, errors = verify(summary, args.anchor, tail=args.tail)
    if args.json:
        payload = {"ok": ok, "anchor": args.anchor, "errors": errors,
                          "summary_size": fmt_bytes(len(
                              _sanitize_surrogates(
                                  safe_text(summary)).encode("utf-8"))),
                          "note": "摘要证据校验，不等于机制定性；"
                                  "caller自报不可区分手动冒充"}
        if args.tail:
            payload["tail"] = True
        print(json.dumps(payload, ensure_ascii=False))
    else:
        ok_msg = "ok 末三行齐序且自洽" if args.tail else "ok 双定式行齐且自洽"
        print(ok_msg if ok else "FAIL " + "；".join(errors))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
