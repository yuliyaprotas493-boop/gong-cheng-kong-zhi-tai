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

判定：exit 0=双行齐且自洽；1=摘要证据缺失/矛盾（空摘要、缺行、
重复行、anchor 不对齐、exit/verdict/步表/短码矛盾）——只证摘要证据
不成立，不等于巡检机制失败，机制定性仍归 patrol_attribution；
2=用法错误。永不写文件、不改 cron、不跑分类器补行。
caller 自报不可区分手动冒充不在本校验器能力内（摘要本身可伪造），
证据强度仍是 scheduled 触发+时刻链+日志互证，明标不冒充。
用法：python3 scripts/patrol_summary_verify.py --anchor HHMMSS
      (--summary-file PATH | --summary-text TEXT) [--json]
      --selftest 跑隔离夹具。
"""
import argparse
import json
import re
import sys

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


def _time_ok(hhmmss):
    return (int(hhmmss[0:2]) < 24 and int(hhmmss[2:4]) < 60
            and int(hhmmss[4:6]) < 60)


def _steps(s, label, domain, errors):
    if s == "none":
        return []
    out = []
    for tok in s.split(","):
        n = int(tok)
        if str(n) != tok:
            errors.append(f"{label} 步号 {tok} 非规范写法（前导零）")
        elif n not in domain:
            errors.append(f"{label} 步号 {n} 不在域 {sorted(domain)} 内")
        out.append(n)
    return out


def verify(summary, anchor_hhmmss):
    """返回 (ok, errors)。summary 为 None/空=证据缺失。"""
    errors = []
    if not re.fullmatch(r"\d{6}", anchor_hhmmss or ""):
        return False, ["anchor 须为 HHMMSS 六位"]
    if not _time_ok(anchor_hhmmss):
        return False, [f"anchor {anchor_hhmmss} 时刻不合法（HH<24、MM<60、SS<60）"]
    if summary is None or not summary.strip():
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
        tail = patrol[0].split(" note=", 1)
        if len(tail) == 2:
            notes = tail[1].split(",")
    mismatch_marked = "anchor-mismatch" in notes

    ensure_exit2 = False
    if ensure:
        m = ENSURE_RE.match(ensure[0])
        if not m:
            errors.append(f"ensure_watch 行格式不合定式: {ensure[0][:120]}")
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
            errors.append(f"patrol_attribution 行格式不合定式: {patrol[0][:160]}")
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
    return not errors, errors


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
    bad = 0
    for name, summary, anchor, want in cases:
        ok, errors = verify(summary, anchor)
        if ok != want:
            bad += 1
            print(f"FAIL {name}: ok={ok} want={want} errors={errors}")
    print(f"selftest {len(cases) - bad}/{len(cases)}")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="巡检摘要定式行只读校验")
    ap.add_argument("--anchor", help="本轮锚点 HHMMSS（CST）")
    ap.add_argument("--summary-file")
    ap.add_argument("--summary-text")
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
        except OSError as e:
            print(f"读摘要文件失败: {e}", file=sys.stderr)
            return 2
    else:
        summary = args.summary_text
    ok, errors = verify(summary, args.anchor)
    if args.json:
        print(json.dumps({"ok": ok, "anchor": args.anchor, "errors": errors,
                          "note": "摘要证据校验，不等于机制定性；"
                                  "caller自报不可区分手动冒充"},
                         ensure_ascii=False))
    else:
        print("ok 双定式行齐且自洽" if ok else "FAIL " + "；".join(errors))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
