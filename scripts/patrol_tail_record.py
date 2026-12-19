#!/usr/bin/env python3
"""巡检末三行落盘记录器（续批33+返工两条件，本地未推云端，待刑部复核）。

背景：续批32 两自然轮 cron result_summary 末三行
（succession_rerun/ensure_watch/patrol_attribution）被宿主摘要生成侧
整段丢弃/改写散文，cron 正文硬要求已到上限。仓库侧绕开宿主残余：
巡检轮结束前（第10步后、摘要前）把末三行原文落盘本机 jsonl，
核验方以本文件 --check + 各步日志对账为准，宿主摘要仍写末三行
但证据不依赖它。

落盘文件默认 backend/data/patrol-summary-tail.jsonl（运行态，
.gitignore backend/data/* 已覆盖、不入仓）。append-only：只追加、
fsync 文件与目录、持 flock 防并发双写；永不改写/删除已有行。
每行一条 JSON：{anchor, succession_rerun, ensure_watch,
patrol_attribution, sha256, recorded_at}。anchor 为带日期全键
YYYYMMDD-HHMMSS（CST 本轮锚点时刻所属日期+时刻，跨午夜按锚点
日期不按落盘墙钟；刑部审续批33条件1：日期同时入去重键、sha256
canonical、--check 查询键三处，跨日同 HHMMSS 各落各检、错日期
check 不得拿昨日记录冒充今日）。sha256 =
sha256("<YYYYMMDD-HHMMSS>\\n<succession>\\n<ensure>\\n<patrol>\\n"
UTF-8)。recorded_at 为落盘时刻（Asia/Shanghai ISO，仅供人读、
不入哈希、不得拿它判日期）。校验器双行/tail 的 anchor 对齐仍用
HHMMSS 部分（patrol 行内 anchor 不变）。旧格式（无日期 HHMMSS）
入参拒绝（exit 2）；已有文件含旧格式/非法日期记录时写入与
--check 均 fail-closed 点名行号，不静默当今日记录。

写入前用 patrol_summary_verify.verify_tail_lines 同一逻辑验三行
（双行自洽+末三行尾检+HHMMSS 对齐），不合法拒绝落盘。同全键
anchor 同 hash 去重幂等（不追加、exit 0）；同全键异 hash 拒绝并
报错（防改写、exit 1、不追加）；跨日同 HHMMSS 为不同键各自落盘。
已有文件含坏行（坏 JSON/非对象/缺字段/旧格式 anchor）时写入与
--check 均 fail-closed 点名行号，不静默跳过。追加前已有文本非空
且不以换行结尾（末行合法 JSON 无末换行，如崩溃截断/手工编辑）
时先补一个换行再写新行（条件2：不拼坏已有证据，补换行不改末行
内容与 hash；幂等命中不追加时文件原样不动）。

--check 只读：核该 anchor 恰一条记录、字段齐、sha256 复算一致、
三行经校验器逻辑合法；文件不存在/无该 anchor/重复 anchor 均
exit 1。不创建文件、不写任何东西。核验通过时另报落盘延迟
（续批36，刑部审续批35建议另定阈值）：delay_sec=recorded_at
减 anchor 时刻（CST），阈值 DELAY_THRESHOLD_SEC=840 秒（14 分钟：
巡检轮本身最长约 14 分钟，anchor 间隔 15 分钟，超 14 分钟即逼近
/跨入下一 anchor 窗口判迟到，留 1 分钟缓冲；两自然轮实测延迟
9 分 28 秒/13 分 17 秒均在阈内）。delay_verdict=on_time（≤840）/
late（>840，明标 LATE 迟到）/unknown（recorded_at 缺失或不可解析，
不静默算正常）/invalid（recorded_at 早于 anchor，负延迟）。
比较用 timedelta 精确差值（续批37 修小数秒向零截断：840.9 判
late、840.0 判 on_time、-0.9 判 invalid，delay_sec 如实带小数）。
延迟只报告明标、不改 exit 语义：迟到/unknown/invalid 仍 exit 0
（exit 只判记录存在/完整/合法，时效与完整性分开，迟到不等于
证据无效）；recorded_at 不入哈希可伪造，延迟是报告级证据、
不冒充完整性证据。

--check-latest 只读迟到/缺行核查（续批38，迟到报警程序化）：
与 --check 分开的新模式，不改 --check exit 语义/落盘格式/哈希/
写入路径。给定 --now（ISO，可注入便于测试，默认当前 CST，
无时区按 CST 解，坏值 exit 2）与可选 --expect-anchor，判定：
目标行（给了 expect 查该 anchor、否则查末行=最大 anchor）延迟
on_time/late/unknown/invalid 口径同上（840s 阈值、timedelta
精确比较）；expect 缺行明标 verdict=missing exit 1 不假绿
（文件不存在/空文件同 missing，带 expect 时三路同式带
due=pending/overdue+overdue_sec 区分 now 是否已过 expect+840
截止，未到期也 exit 1、由调用方决定何时期望，脚本不替调用方
放行）；末行陈旧另判：now 超末行 anchor+1740s（900s 轮次间隔
+840s 落盘截止，即下一轮截止已过仍无新行）判 late/stale
exit 1，恰等 1740 不判（下一轮在截止时刻落盘仍 on_time）；
不用 840 判陈旧（正常轮次间隔内末行 age 必超 840，误报）。
本模式只有 on_time exit 0，late/unknown/invalid/missing 均
exit 1（报警语义，与 --check 只报告分开）；判定前先对全部
记录做 anchor 全局去重并逐行自洽校验（sha256 复算+三行校验
器），任一重复/篡改/坏行判 invalid 点名（续批38返工条件1，
更早行重复/改写不被末行好掩盖）；目标行与末行都过 delay/时刻
链判定（同行去重，续批38返工条件2：expect 旧行 on_time 不
放行末行 late/unknown/未来 anchor/recorded_at 晚于 now/负
延迟，offending_anchor 点名不过行；两行均 on_time 且未陈旧
才 exit 0）。不创建/不写文件。

判定：exit 0=落盘/幂等/核验过；1=三行不合法、同 anchor 异 hash
冲突、--check 不过；2=用法错误/IO 错误。caller 自报不可区分手动
冒充不在本脚本能力内（落盘行可伪造），证据强度仍是 scheduled
触发+时刻链+各步日志对账（succession seq/行数、ensure/patrol
实际输出），明标不冒充；本脚本只保证落盘后不可无痕改写
（改任一行即 sha256/校验不过，删行即 --check 缺失）。

用法：
  写入 python3 scripts/patrol_tail_record.py --anchor YYYYMMDD-HHMMSS \
         --succession '<succession_rerun 行>' \
         --ensure '<ensure_watch 行>' --patrol '<patrol_attribution 行>'
  核验 python3 scripts/patrol_tail_record.py --check --anchor YYYYMMDD-HHMMSS
  迟到/缺行核查 python3 scripts/patrol_tail_record.py --check-latest
         [--now ISO] [--expect-anchor YYYYMMDD-HHMMSS]
  --file PATH 覆盖落盘路径（自测/隔离用）；--selftest 隔离临时目录。
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patrol_summary_verify import verify_tail_lines  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = REPO_ROOT / "backend" / "data" / "patrol-summary-tail.jsonl"
FIELDS = ("anchor", "succession_rerun", "ensure_watch",
          "patrol_attribution", "sha256")
CST = timezone(timedelta(hours=8))
ANCHOR_RE = re.compile(r"^(\d{8})-(\d{6})$")
# 落盘延迟阈值（续批36）：anchor→recorded_at ≤14 分钟正常。
# 依据：巡检轮最长约 14 分钟、anchor 间隔 15 分钟，超 14 分钟
# 逼近/跨入下一 anchor 窗口；两自然轮实测 568s/797s 均在阈内。
DELAY_THRESHOLD_SEC = 14 * 60
# 末行陈旧阈值（续批38，仅 --check-latest）：末行 anchor 后下一轮
# anchor 在 +900s（轮次间隔 15 分钟）、其落盘截止再 +840s，
# now 超 anchor+1740s 仍无新行即下一轮已迟到/缺行。恰等不判。
STALE_THRESHOLD_SEC = 15 * 60 + DELAY_THRESHOLD_SEC


def parse_anchor(anchor):
    """全键 YYYYMMDD-HHMMSS 严格校验（正则定形+真实日期/时刻，
    不靠 strptime 宽松解析）。合法返回 HHMMSS 部分，否则 None。"""
    if not isinstance(anchor, str):
        return None
    m = ANCHOR_RE.match(anchor)
    if not m:
        return None
    try:
        datetime.strptime(anchor, "%Y%m%d-%H%M%S")
    except ValueError:
        return None
    return m.group(2)


def anchor_dt_of(anchor):
    return datetime.strptime(anchor, "%Y%m%d-%H%M%S").replace(tzinfo=CST)


def recorded_delay(rec):
    """(status, delay_td, recorded_dt)：status=ok/missing/unparseable。

    无时区 recorded_at 按 CST 解（落盘端恒带 +08:00）。
    delay_report 与 check_latest 共用同一解析/差值，不另算一份。
    """
    raw = rec.get("recorded_at")
    if not isinstance(raw, str) or not raw:
        return "missing", None, None
    try:
        recorded = datetime.fromisoformat(raw)
    except ValueError:
        return "unparseable", None, None
    if recorded.tzinfo is None:
        recorded = recorded.replace(tzinfo=CST)
    # 续批37：timedelta 精确比较（整数微秒），不用 int(total_seconds())
    # 向零截断——840.9 须 late、-0.9 须 invalid，840.0 恰等 on_time。
    return "ok", recorded - anchor_dt_of(rec["anchor"]), recorded


def _fmt_sec(td):
    sec = td.total_seconds()
    return str(int(sec)) if sec == int(sec) else f"{sec:.6f}".rstrip("0")


def delay_report(rec):
    """落盘延迟报告（续批36，只报告明标不改 exit）。

    返回定式片段 delay_sec/delay/delay_verdict/delay_threshold_sec。
    recorded_at 缺失/非字符串/不可解析→unknown 不假绿；早于
    anchor→invalid。不回显 recorded_at 原文（防注入换行污染定式行）。
    """
    base = f"delay_threshold_sec={DELAY_THRESHOLD_SEC}"
    status, delay_td, _recorded = recorded_delay(rec)
    if status == "missing":
        return f"delay_sec=unknown delay_verdict=unknown {base}（recorded_at缺失）"
    if status == "unparseable":
        return (f"delay_sec=unknown delay_verdict=unknown {base}"
                "（recorded_at不可解析）")
    delay = delay_td.total_seconds()
    delay_str = str(int(delay)) if delay == int(delay) else f"{delay:.6f}".rstrip("0")
    mins, secs = divmod(abs(delay), 60)
    secs_str = str(int(secs)) if secs == int(secs) else f"{secs:.6f}".rstrip("0")
    human = f"{int(mins)}分{secs_str}秒"
    if delay_td < timedelta(0):
        return (f"delay_sec={delay_str} delay=-{human} delay_verdict=invalid "
                f"{base}（recorded_at早于anchor）")
    if delay_td > timedelta(seconds=DELAY_THRESHOLD_SEC):
        return (f"delay_sec={delay_str} delay={human} delay_verdict=late "
                f"{base} LATE迟到（超14分钟逼近/跨入下一anchor窗口）")
    return (f"delay_sec={delay_str} delay={human} delay_verdict=on_time {base}")


def record_sha256(anchor, succession, ensure, patrol):
    canonical = f"{anchor}\n{succession}\n{ensure}\n{patrol}\n"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_lines(text):
    """返回 (records, errors)；坏行点名行号不跳过。空行视为坏行。"""
    records, errors = [], []
    if not text:
        return records, errors
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]  # 文末换行终止符
    for i, ln in enumerate(lines, 1):
        try:
            obj = json.loads(ln)
        except ValueError:
            errors.append(f"第{i}行坏 JSON")
            continue
        if not isinstance(obj, dict):
            errors.append(f"第{i}行非 JSON 对象")
            continue
        missing = [f for f in FIELDS if not isinstance(obj.get(f), str)]
        if missing:
            errors.append(f"第{i}行缺/坏字段 {','.join(missing)}")
            continue
        if parse_anchor(obj["anchor"]) is None:
            errors.append(f"第{i}行 anchor={obj['anchor']!r} 非 "
                          "YYYYMMDD-HHMMSS（旧格式/非法日期，"
                          "fail-closed 不当今日记录）")
            continue
        obj["_lineno"] = i
        records.append(obj)
    return records, errors


def _validate_record(rec):
    """单条记录自洽：sha256 复算 + 三行校验器逻辑。返回 errors。"""
    errors = []
    want = record_sha256(rec["anchor"], rec["succession_rerun"],
                         rec["ensure_watch"], rec["patrol_attribution"])
    if rec["sha256"] != want:
        errors.append(f"anchor={rec['anchor']} sha256 复算不一致（疑改写）")
    ok, errs = verify_tail_lines(rec["succession_rerun"], rec["ensure_watch"],
                                 rec["patrol_attribution"],
                                 parse_anchor(rec["anchor"]))
    if not ok:
        errors.extend(errs)
    return errors


def record(path, anchor, succession, ensure, patrol):
    """落盘三行。返回 (exit_code, message)。"""
    hhmmss = parse_anchor(anchor)
    if hhmmss is None:
        return 2, (f"FAIL anchor={anchor!r} 非 YYYYMMDD-HHMMSS"
                   "（须带 CST 本轮日期，旧 HHMMSS 形拒绝）")
    ok, errors = verify_tail_lines(succession, ensure, patrol, hhmmss)
    if not ok:
        return 1, "FAIL 三行不合法拒绝落盘：" + "；".join(errors)
    digest = record_sha256(anchor, succession, ensure, patrol)
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a+", encoding="utf-8") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            f.seek(0)
            text = f.read()
            records, errors = _parse_lines(text)
            if errors:
                return 1, ("FAIL 已有落盘文件含坏行拒绝追加（不静默跳过）："
                           + "；".join(errors))
            same = [r for r in records if r["anchor"] == anchor]
            if same:
                if all(r["sha256"] == digest for r in same) and len(same) == 1:
                    return 0, (f"ok already-recorded anchor={anchor} "
                               f"sha256={digest}（同 anchor 同 hash 幂等不追加）")
                return 1, (f"FAIL anchor={anchor} 已有记录且 hash 不同/重复"
                           f"（已有 {len(same)} 条 sha256="
                           f"{','.join(r['sha256'][:12] for r in same)}，"
                           f"本次 {digest[:12]}）拒绝改写、不追加")
            rec = {"anchor": anchor,
                   "succession_rerun": succession,
                   "ensure_watch": ensure,
                   "patrol_attribution": patrol,
                   "sha256": digest,
                   "recorded_at": datetime.now(CST).isoformat(timespec="seconds")}
            f.seek(0, os.SEEK_END)
            # 条件2：已有末行无换行时先补换行，不与旧行粘连拼坏
            prefix = "\n" if text and not text.endswith("\n") else ""
            f.write(prefix + json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError as e:
        return 2, f"FAIL 落盘 IO 错误: {e}"
    return 0, f"ok recorded anchor={anchor} sha256={digest}"


def check(path, anchor):
    """只读核 anchor 记录。返回 (exit_code, message)。"""
    if parse_anchor(anchor) is None:
        return 2, (f"FAIL anchor={anchor!r} 非 YYYYMMDD-HHMMSS"
                   "（须带日期查询，旧 HHMMSS 形拒绝）")
    path = Path(path)
    if not path.is_file():
        return 1, f"FAIL 落盘文件不存在: {path}（anchor={anchor} 无记录）"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return 2, f"FAIL 读落盘文件错误: {e}"
    records, errors = _parse_lines(text)
    if errors:
        return 1, "FAIL 落盘文件含坏行：" + "；".join(errors)
    same = [r for r in records if r["anchor"] == anchor]
    if not same:
        return 1, f"FAIL anchor={anchor} 无落盘记录（共 {len(records)} 条）"
    if len(same) != 1:
        return 1, f"FAIL anchor={anchor} 有 {len(same)} 条记录（须恰一条）"
    errors = _validate_record(same[0])
    if errors:
        return 1, f"FAIL anchor={anchor} 记录不合法：" + "；".join(errors)
    return 0, (f"ok check anchor={anchor} sha256={same[0]['sha256']} "
               f"第{same[0]['_lineno']}行三行合法 {delay_report(same[0])}")


def parse_now(raw):
    """--now ISO 解析：无时区按 CST。坏值返回 None（用法错误）。"""
    if raw is None:
        return datetime.now(CST).replace(microsecond=0)
    try:
        dt = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt


def check_latest(path, now_dt, expect_anchor=None):
    """只读迟到/缺行核查（续批38）。返回 (exit_code, message)。

    只有 on_time exit 0；late/unknown/invalid/missing exit 1；
    expect 格式坏 exit 2。不创建/不写文件，不改 --check 语义。
    """
    if expect_anchor is not None and parse_anchor(expect_anchor) is None:
        return 2, (f"FAIL expect-anchor={expect_anchor!r} 非 "
                   "YYYYMMDD-HHMMSS（须带日期，旧 HHMMSS 形拒绝）")
    now_s = now_dt.astimezone(CST).isoformat(timespec="seconds")
    head = (f"check_latest now={now_s} "
            f"expect_anchor={expect_anchor or 'none'} "
            f"delay_threshold_sec={DELAY_THRESHOLD_SEC} "
            f"stale_threshold_sec={STALE_THRESHOLD_SEC}")
    def due_frag():
        # 条件3：expect 缺行三路（文件不存在/空/有文件无该行）同式
        # 带 due/overdue_sec，调用方按 due 分流不漏；无 expect 为空。
        if expect_anchor is None:
            return ""
        due_td = now_dt - (anchor_dt_of(expect_anchor)
                           + timedelta(seconds=DELAY_THRESHOLD_SEC))
        due = "overdue" if due_td > timedelta(0) else "pending"
        return f" due={due} overdue_sec={_fmt_sec(due_td)}"

    path = Path(path)
    if not path.is_file():
        return 1, (f"FAIL {head} verdict=missing latest_anchor=none"
                   f"{due_frag()}（落盘文件不存在: {path}）")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return 2, f"FAIL {head} verdict=invalid 读落盘文件错误: {e}"
    records, errors = _parse_lines(text)
    if errors:
        return 1, (f"FAIL {head} verdict=invalid latest_anchor=unknown"
                   "（落盘文件含坏行：" + "；".join(errors) + "）")
    if not records:
        return 1, (f"FAIL {head} verdict=missing latest_anchor=none"
                   f"{due_frag()}（落盘文件无记录）")
    latest_dt = max(anchor_dt_of(r["anchor"]) for r in records)
    latest_anchor = max(r["anchor"] for r in records)
    age_td = now_dt - latest_dt
    common = (f"latest_anchor={latest_anchor} records={len(records)} "
              f"latest_age_sec={_fmt_sec(age_td)}")
    # 条件1：全部记录 anchor 全局去重+逐行自洽，更早行重复/篡改
    # 不被目标/末行好掩盖；点名 anchor/行号，fail-closed invalid。
    seen = {}
    for r in records:
        seen.setdefault(r["anchor"], []).append(r["_lineno"])
    dups = [f"anchor={a} 有 {len(ls)} 条记录（第"
            f"{','.join(str(x) for x in ls)}行，须恰一条）"
            for a, ls in seen.items() if len(ls) != 1]
    if dups:
        return 1, (f"FAIL {head} verdict=invalid {common}"
                   "（重复 anchor：" + "；".join(dups) + "）")
    bad = []
    for r in records:
        errs = _validate_record(r)
        if errs:
            bad.append(f"第{r['_lineno']}行 anchor={r['anchor']}："
                       + "；".join(errs))
    if bad:
        return 1, (f"FAIL {head} verdict=invalid {common}"
                   "（记录不合法：" + "；".join(bad) + "）")
    latest = next(r for r in records if r["anchor"] == latest_anchor)
    if expect_anchor is not None:
        same = [r for r in records if r["anchor"] == expect_anchor]
        if not same:
            return 1, (f"FAIL {head} verdict=missing {common}{due_frag()}"
                       "（期望 anchor 无落盘记录，不假绿；"
                       "pending=未到 anchor+840 截止，overdue=已过截止）")
        target = same[0]
    else:
        target = latest

    def judge(rec):
        """单行 delay/时刻链判定：返回 (verdict|None, 说明片段)。"""
        if now_dt < anchor_dt_of(rec["anchor"]):
            return "invalid", "（now 早于该行 anchor，时刻链矛盾）"
        status, delay_td, recorded = recorded_delay(rec)
        if status != "ok":
            return "unknown", "（recorded_at 缺失/不可解析，不假绿）"
        if recorded > now_dt:
            return "invalid", "（recorded_at 晚于 now，时刻链矛盾）"
        if delay_td < timedelta(0):
            return "invalid", ""
        if delay_td > timedelta(seconds=DELAY_THRESHOLD_SEC):
            return "late", ""
        return None, ""

    # 条件2：目标行与末行都判定（同行去重），expect 旧行 on_time
    # 不放行末行 late/unknown/时刻链矛盾；多行不过取最重
    # （invalid>unknown>late），offending_anchor 点名。
    judged = [target] if target is latest else [target, latest]
    fails = [(v, r, note) for r in judged
             for v, note in [judge(r)] if v is not None]
    if fails:
        rank = {"invalid": 3, "unknown": 2, "late": 1}
        verdict, off, note = max(fails, key=lambda x: rank[x[0]])
        off_frag = ("" if off is target
                    else f" offending_anchor={off['anchor']}")
        extra = ("" if off is target
                 else "（expect 旧行不放行末行判定）")
        return 1, (f"FAIL {head} verdict={verdict} {common} "
                   f"target_anchor={target['anchor']}{off_frag} "
                   f"{delay_report(off)}{note}{extra}")
    if age_td > timedelta(seconds=STALE_THRESHOLD_SEC):
        return 1, (f"FAIL {head} verdict=late {common} "
                   f"target_anchor={target['anchor']} {delay_report(target)} "
                   "stale=1（末行 anchor+1740s 下一轮截止已过仍无新行，"
                   "下一轮迟到/缺行）")
    return 0, (f"ok {head} verdict=on_time {common} "
               f"target_anchor={target['anchor']} {delay_report(target)}")


def selftest():
    succ = "succession_rerun=done seq=77 exit=1"
    succ_none = "succession_rerun=none reason=probe-exit0"
    ensure = "ensure_watch exit=0 anchors=221652=ok,223152=ok"
    patrol = ("patrol_attribution exit=0 verdict=ok anchor=223152 "
              "fail_steps=none biz_steps=none unknown_steps=none")
    ensure2 = "ensure_watch exit=0 anchors=223152=ok,224652=ok"
    patrol2 = ("patrol_attribution exit=0 verdict=ok anchor=224652 "
               "fail_steps=none biz_steps=none unknown_steps=none")
    bad = total = 0

    def chk(name, cond, detail=""):
        nonlocal bad, total
        total += 1
        if not cond:
            bad += 1
            print(f"FAIL {name} {detail}")

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "sub" / "patrol-summary-tail.jsonl"
        # --check 文件不存在
        rc, _ = check(path, "20261220-223152")
        chk("check缺文件", rc == 1 and not path.exists())
        # 不合法三行拒绝落盘且不建文件
        rc, _ = record(path, "20261220-223152", "succession_rerun=none reason=乱写",
                       ensure, patrol)
        chk("none乱码拒落盘", rc == 1 and not path.exists())
        rc, _ = record(path, "20261220-223152", "succession_rerun=done exit=1",
                       ensure, patrol)
        chk("done缺seq拒落盘", rc == 1 and not path.exists())
        rc, _ = record(path, "20261220-223152", succ, ensure,
                       patrol.replace("anchor=223152", "anchor=221652"))
        chk("patrol anchor不对齐拒落盘", rc == 1 and not path.exists())
        # 旧格式/非法日期入参拒绝（exit 2）不建文件
        for bad_anchor in ("223152", "20261301-223152", "20261220-246152",
                           "2026-12-20-223152"):
            rc, _ = record(path, bad_anchor, succ, ensure, patrol)
            chk(f"坏anchor入参拒{bad_anchor}", rc == 2 and not path.exists())
            rc, _ = check(path, bad_anchor)
            chk(f"坏anchor check拒{bad_anchor}", rc == 2)
        # 正常落盘 + check
        rc, msg = record(path, "20261220-223152", succ, ensure, patrol)
        chk("正常落盘", rc == 0 and path.is_file(), msg)
        lines1 = path.read_text(encoding="utf-8").splitlines()
        chk("落盘恰一行", len(lines1) == 1)
        rec = json.loads(lines1[0])
        chk("记录字段齐", rec["anchor"] == "20261220-223152"
            and rec["succession_rerun"] == succ
            and rec["ensure_watch"] == ensure
            and rec["patrol_attribution"] == patrol
            and rec["sha256"] == record_sha256("20261220-223152", succ, ensure, patrol)
            and bool(rec.get("recorded_at")))
        rc, _ = check(path, "20261220-223152")
        chk("check过", rc == 0)
        rc, _ = check(path, "20261220-224652")
        chk("check无此anchor", rc == 1)
        # 同 anchor 同 hash 幂等
        rc, msg = record(path, "20261220-223152", succ, ensure, patrol)
        chk("同anchor同hash幂等", rc == 0
            and len(path.read_text(encoding="utf-8").splitlines()) == 1, msg)
        # 同 anchor 异 hash 拒绝不追加（改 succession seq）
        rc, _ = record(path, "20261220-223152",
                       "succession_rerun=done seq=78 exit=1", ensure, patrol)
        chk("同anchor异hash拒", rc == 1
            and len(path.read_text(encoding="utf-8").splitlines()) == 1)
        # 异 anchor 正常追加第二行
        rc, _ = record(path, "20261220-224652", succ_none, ensure2, patrol2)
        chk("异anchor追加", rc == 0
            and len(path.read_text(encoding="utf-8").splitlines()) == 2)
        rc, _ = check(path, "20261220-224652")
        chk("check第二锚点", rc == 0)
        # 条件1 跨日：同 HHMMSS 异日期异 seq 各落各检
        rc, msg = record(path, "20261221-223152",
                         "succession_rerun=done seq=78 exit=1", ensure, patrol)
        chk("跨日同HHMMSS落盘", rc == 0
            and len(path.read_text(encoding="utf-8").splitlines()) == 3, msg)
        rc, _ = check(path, "20261221-223152")
        chk("跨日check过", rc == 0)
        rc, _ = check(path, "20261220-223152")
        chk("昨日check仍过", rc == 0)
        rc, _ = check(path, "20261222-223152")
        chk("错日期check拒", rc == 1)
        rc, _ = record(path, "20261221-223152",
                       "succession_rerun=done seq=79 exit=1", ensure, patrol)
        chk("跨日后同日异hash仍拒", rc == 1
            and len(path.read_text(encoding="utf-8").splitlines()) == 3)
        good_text = path.read_text(encoding="utf-8")
        # 篡改三行原文（hash 不变）check 须拒
        path.write_text(good_text.replace("seq=77", "seq=79"), encoding="utf-8")
        rc, _ = check(path, "20261220-223152")
        chk("篡改行check拒", rc == 1)
        # 篡改 sha256 check 须拒
        path.write_text(good_text.replace(rec["sha256"], "0" * 64),
                        encoding="utf-8")
        rc, _ = check(path, "20261220-223152")
        chk("篡改hash check拒", rc == 1)
        # 重复 anchor（手工复制一行）check 须拒、写入须拒
        path.write_text(good_text + lines1[0] + "\n", encoding="utf-8")
        rc, _ = check(path, "20261220-223152")
        chk("重复anchor check拒", rc == 1)
        rc, _ = record(path, "20261220-223152", succ, ensure, patrol)
        chk("重复anchor写入拒", rc == 1)
        # 坏行 fail-closed
        path.write_text(good_text + "不是json\n", encoding="utf-8")
        rc, _ = check(path, "20261220-223152")
        chk("坏行check拒", rc == 1)
        rc, _ = record(path, "20261220-230152", succ_none,
                       "ensure_watch exit=0 anchors=224652=ok,230152=ok",
                       "patrol_attribution exit=0 verdict=ok anchor=230152 "
                       "fail_steps=none biz_steps=none unknown_steps=none")
        chk("坏行写入拒不追加", rc == 1
            and path.read_text(encoding="utf-8") == good_text + "不是json\n")
        # 旧格式记录文件 fail-closed：check/写入均拒且文件不变
        old_path = Path(td) / "old.jsonl"
        old_rec = {"anchor": "223152", "succession_rerun": succ,
                   "ensure_watch": ensure, "patrol_attribution": patrol,
                   "sha256": record_sha256("223152", succ, ensure, patrol)}
        old_text = json.dumps(old_rec, ensure_ascii=False) + "\n"
        old_path.write_text(old_text, encoding="utf-8")
        rc, msg = check(old_path, "20261220-223152")
        chk("旧格式记录check拒点名", rc == 1 and "旧格式" in msg, msg)
        rc, _ = record(old_path, "20261220-223152", succ, ensure, patrol)
        chk("旧格式记录写入拒不变", rc == 1
            and old_path.read_text(encoding="utf-8") == old_text)
        # 条件2 无末换行追加：补换行后新旧两条 check 均过
        nl_path = Path(td) / "nonl.jsonl"
        rc, _ = record(nl_path, "20261220-223152", succ, ensure, patrol)
        chk("无换行前置落盘", rc == 0)
        stripped = nl_path.read_text(encoding="utf-8")[:-1]  # 去末换行
        assert not stripped.endswith("\n")
        nl_path.write_text(stripped, encoding="utf-8")
        rc, msg = record(nl_path, "20261221-223152",
                         "succession_rerun=done seq=78 exit=1", ensure, patrol)
        chk("无末换行追加过", rc == 0, msg)
        nl_lines = nl_path.read_text(encoding="utf-8").splitlines()
        chk("无末换行追加恰两行可解析", len(nl_lines) == 2
            and all(json.loads(x) for x in nl_lines))
        rc, _ = check(nl_path, "20261220-223152")
        chk("无末换行旧条check过", rc == 0)
        rc, _ = check(nl_path, "20261221-223152")
        chk("无末换行新条check过", rc == 0)
        # 幂等命中于无末换行文件：不追加、文件逐字不变
        stripped2 = nl_path.read_text(encoding="utf-8")[:-1]
        nl_path.write_text(stripped2, encoding="utf-8")
        rc, _ = record(nl_path, "20261221-223152",
                       "succession_rerun=done seq=78 exit=1", ensure, patrol)
        chk("无末换行幂等不变", rc == 0
            and nl_path.read_text(encoding="utf-8") == stripped2)
        # 续批36 延迟报告：阈值840s，迟到/unknown/invalid只明标exit不变
        def delay_case(name, recorded_at, want_frag, anchor="20261220-223152",
                       ens=None, pat=None):
            p = Path(td) / f"delay-{name}.jsonl"
            r = {"anchor": anchor, "succession_rerun": succ,
                 "ensure_watch": ens or ensure,
                 "patrol_attribution": pat or patrol,
                 "sha256": record_sha256(anchor, succ, ens or ensure,
                                         pat or patrol)}
            if recorded_at is not None:
                r["recorded_at"] = recorded_at
            p.write_text(json.dumps(r, ensure_ascii=False) + "\n",
                         encoding="utf-8")
            rc, msg = check(p, anchor)
            chk(f"延迟-{name}", rc == 0 and want_frag in msg, msg)
            return msg
        # 两自然轮实测延迟复刻：568s=9分28秒、797s=13分17秒均on_time
        delay_case("实测568", "2026-12-20T22:41:20+08:00",
                   "delay_sec=568 delay=9分28秒 delay_verdict=on_time")
        delay_case("实测797", "2026-12-20T22:45:09+08:00",
                   "delay_sec=797 delay=13分17秒 delay_verdict=on_time")
        delay_case("阈值边界840", "2026-12-20T22:45:52+08:00",
                   "delay_sec=840 delay=14分0秒 delay_verdict=on_time")
        delay_case("超阈841迟到", "2026-12-20T22:45:53+08:00",
                   "delay_sec=841 delay=14分1秒 delay_verdict=late")
        delay_case("跨轮900迟到", "2026-12-20T22:46:52+08:00", "LATE迟到")
        delay_case("缺失unknown", None, "delay_verdict=unknown")
        msg = delay_case("不可解析unknown", "乱写\n注入行",
                         "delay_verdict=unknown")
        chk("延迟-不可解析不回显原文", "\n" not in msg and "注入行" not in msg, msg)
        delay_case("负延迟invalid", "2026-12-20T22:31:51+08:00",
                   "delay_sec=-1 delay=-0分1秒 delay_verdict=invalid")
        # 续批37 小数秒精确比较：截断会把 840.9→840 误判 on_time、
        # -0.9→0 误判非负；840.0 恰等阈值 on_time，839.9 on_time
        delay_case("小数840.0恰等", "2026-12-20T22:45:52.000+08:00",
                   "delay_sec=840 delay=14分0秒 delay_verdict=on_time")
        delay_case("小数840.9迟到", "2026-12-20T22:45:52.900+08:00",
                   "delay_sec=840.9 delay=14分0.9秒 delay_verdict=late")
        delay_case("小数839.9正常", "2026-12-20T22:45:51.900+08:00",
                   "delay_sec=839.9 delay=13分59.9秒 delay_verdict=on_time")
        delay_case("负小数-0.9invalid", "2026-12-20T22:31:51.100+08:00",
                   "delay_sec=-0.9 delay=-0分0.9秒 delay_verdict=invalid")
        delay_case("无时区按CST", "2026-12-20T22:45:52",
                   "delay_sec=840 delay=14分0秒 delay_verdict=on_time")
        delay_case("跨午夜840", "2026-12-21T00:05:52+08:00",
                   "delay_sec=840 delay=14分0秒 delay_verdict=on_time",
                   anchor="20261220-235152",
                   ens="ensure_watch exit=0 anchors=233652=ok,235152=ok",
                   pat=("patrol_attribution exit=0 verdict=ok anchor=235152 "
                        "fail_steps=none biz_steps=none unknown_steps=none"))
        # 续批38 --check-latest：只有 on_time exit0，缺行/迟到不假绿。
        # 夹具末行 anchor 20261220-223152 recorded 22:41:20（568s）。
        def latest_case(name, recorded_at, now_raw, want_rc, want_frag,
                        expect=None):
            p = Path(td) / f"latest-{name}.jsonl"
            r = {"anchor": "20261220-223152", "succession_rerun": succ,
                 "ensure_watch": ensure, "patrol_attribution": patrol,
                 "sha256": record_sha256("20261220-223152", succ, ensure,
                                         patrol)}
            if recorded_at is not None:
                r["recorded_at"] = recorded_at
            p.write_text(json.dumps(r, ensure_ascii=False) + "\n",
                         encoding="utf-8")
            rc, msg = check_latest(p, parse_now(now_raw), expect)
            chk(f"check-latest-{name}", rc == want_rc and want_frag in msg, msg)
            return p, msg
        latest_case("on_time", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T22:45:00+08:00", 0, "verdict=on_time")
        latest_case("边界840", "2026-12-20T22:45:52+08:00",
                    "2026-12-20T22:46:00+08:00", 0,
                    "verdict=on_time")
        latest_case("边界840.9late", "2026-12-20T22:45:52.900+08:00",
                    "2026-12-20T22:46:00+08:00", 1, "verdict=late")
        latest_case("841late", "2026-12-20T22:45:53+08:00",
                    "2026-12-20T22:46:00+08:00", 1, "verdict=late")
        latest_case("unknown缺失", None, "2026-12-20T22:45:00+08:00",
                    1, "verdict=unknown")
        latest_case("unknown不可解析", "乱写", "2026-12-20T22:45:00+08:00",
                    1, "verdict=unknown")
        latest_case("invalid负延迟", "2026-12-20T22:31:51+08:00",
                    "2026-12-20T22:45:00+08:00", 1, "verdict=invalid")
        latest_case("invalid记录晚于now", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T22:40:00+08:00", 1, "verdict=invalid")
        # 陈旧边界：末行+1740=23:00:52 恰等 on_time，+1741 stale late
        latest_case("陈旧边界1740", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T23:00:52+08:00", 0, "verdict=on_time")
        latest_case("陈旧1741late", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T23:00:53+08:00", 1, "stale=1")
        # expect 在场 on_time；expect 缺行 missing（overdue/pending 均 exit1）
        latest_case("expect在场", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T22:45:00+08:00", 0, "verdict=on_time",
                    expect="20261220-223152")
        latest_case("expect缺行overdue", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T23:04:00+08:00", 1,
                    "verdict=missing", expect="20261220-224652")
        _p, msg = latest_case("expect缺行pending", "2026-12-20T22:41:20+08:00",
                              "2026-12-20T22:50:00+08:00", 1,
                              "due=pending", expect="20261220-224652")
        chk("check-latest-missing明标", "verdict=missing" in msg, msg)
        # 文件不存在/空文件 missing exit1 且不建文件
        no_path = Path(td) / "latest-不存在.jsonl"
        rc, msg = check_latest(no_path, parse_now("2026-12-20T22:45:00+08:00"),
                               "20261220-223152")
        chk("check-latest-缺文件missing", rc == 1 and "verdict=missing" in msg
            and not no_path.exists(), msg)
        empty_path = Path(td) / "latest-空.jsonl"
        empty_path.write_text("", encoding="utf-8")
        rc, msg = check_latest(empty_path,
                               parse_now("2026-12-20T22:45:00+08:00"))
        chk("check-latest-空文件missing", rc == 1 and "verdict=missing" in msg,
            msg)
        # expect 旧 anchor 在场但末行陈旧：后续轮缺行不假绿
        latest_case("expect旧行末行陈旧", "2026-12-20T22:41:20+08:00",
                    "2026-12-20T23:30:00+08:00", 1, "stale=1",
                    expect="20261220-223152")
        # 续批38返工变异用例（刑部 conditional 三条件）。
        def mkrec(anchor, ens, pat, recorded_at, succ_=None, sha=None):
            r = {"anchor": anchor, "succession_rerun": succ_ or succ,
                 "ensure_watch": ens, "patrol_attribution": pat,
                 "sha256": sha or record_sha256(anchor, succ_ or succ,
                                                ens, pat)}
            if recorded_at is not None:
                r["recorded_at"] = recorded_at
            return r

        def multi_case(name, rows, now_raw, want_rc, want_frag, expect=None):
            p = Path(td) / f"latest-multi-{name}.jsonl"
            p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                                 for r in rows), encoding="utf-8")
            rc, msg = check_latest(p, parse_now(now_raw), expect)
            chk(f"check-latest-{name}", rc == want_rc and want_frag in msg,
                msg)
            return msg

        ensure_e = "ensure_watch exit=0 anchors=220152=ok,221652=ok"
        patrol_e = ("patrol_attribution exit=0 verdict=ok anchor=221652 "
                    "fail_steps=none biz_steps=none unknown_steps=none")
        early = mkrec("20261220-221652", ensure_e, patrol_e,
                      "2026-12-20T22:26:20+08:00")
        good31 = mkrec("20261220-223152", ensure, patrol,
                       "2026-12-20T22:41:20+08:00")
        # 条件1：更早行重复/篡改/三行不自洽，末行好也不放行
        msg = multi_case("更早重复invalid", [early, early, good31],
                         "2026-12-20T22:45:00+08:00", 1, "verdict=invalid",
                         expect="20261220-223152")
        chk("check-latest-更早重复点名",
            "anchor=20261220-221652 有 2 条" in msg, msg)
        multi_case("更早篡改sha invalid",
                   [mkrec("20261220-221652", ensure_e, patrol_e,
                          "2026-12-20T22:26:20+08:00", sha="0" * 64),
                    good31],
                   "2026-12-20T22:45:00+08:00", 1, "verdict=invalid",
                   expect="20261220-223152")
        multi_case("更早三行不自洽invalid",
                   [mkrec("20261220-221652", ensure_e, patrol_e,
                          "2026-12-20T22:26:20+08:00",
                          succ_="succession_rerun=none reason=乱写"),
                    good31],
                   "2026-12-20T22:45:00+08:00", 1, "verdict=invalid",
                   expect="20261220-223152")
        multi_case("expect缺行更早篡改invalid优先",
                   [mkrec("20261220-221652", ensure_e, patrol_e,
                          "2026-12-20T22:26:20+08:00", sha="0" * 64),
                    good31],
                   "2026-12-20T23:04:00+08:00", 1, "verdict=invalid",
                   expect="20261220-224652")
        # 条件2：expect 旧行 on_time 不放行末行 late/未来/unknown 等
        msg = multi_case(
            "expect旧行末行late",
            [good31, mkrec("20261220-224652", ensure2, patrol2,
                           "2026-12-20T23:02:00+08:00")],
            "2026-12-20T23:03:00+08:00", 1, "verdict=late",
            expect="20261220-223152")
        chk("check-latest-末行late点名",
            "offending_anchor=20261220-224652" in msg, msg)
        multi_case("expect旧行未来末行invalid",
                   [good31, mkrec("20261220-224652", ensure2, patrol2,
                                  "2026-12-20T22:55:00+08:00")],
                   "2026-12-20T22:45:00+08:00", 1, "verdict=invalid",
                   expect="20261220-223152")
        multi_case("expect旧行末行记录晚于now invalid",
                   [good31, mkrec("20261220-224652", ensure2, patrol2,
                                  "2026-12-20T23:00:00+08:00")],
                   "2026-12-20T22:55:00+08:00", 1, "verdict=invalid",
                   expect="20261220-223152")
        multi_case("expect旧行末行unknown",
                   [good31, mkrec("20261220-224652", ensure2, patrol2,
                                  None)],
                   "2026-12-20T22:55:00+08:00", 1, "verdict=unknown",
                   expect="20261220-223152")
        multi_case("expect旧行末行负延迟invalid",
                   [good31, mkrec("20261220-224652", ensure2, patrol2,
                                  "2026-12-20T22:46:00+08:00")],
                   "2026-12-20T22:55:00+08:00", 1, "verdict=invalid",
                   expect="20261220-223152")
        multi_case("expect旧行末行on_time不误伤",
                   [good31, mkrec("20261220-224652", ensure2, patrol2,
                                  "2026-12-20T22:55:00+08:00")],
                   "2026-12-20T23:03:00+08:00", 0, "verdict=on_time",
                   expect="20261220-223152")
        multi_case("expect旧行late末行on_time仍late",
                   [mkrec("20261220-223152", ensure, patrol,
                          "2026-12-20T22:46:52+08:00"),
                    mkrec("20261220-224652", ensure2, patrol2,
                          "2026-12-20T22:55:00+08:00")],
                   "2026-12-20T23:03:00+08:00", 1, "verdict=late",
                   expect="20261220-223152")
        # 条件3：文件不存在/空文件带 expect 补 due/overdue_sec
        for name, now_raw, frag in (
                ("缺文件expect pending", "2026-12-20T22:40:00+08:00",
                 "due=pending overdue_sec=-352"),
                ("缺文件expect overdue", "2026-12-20T22:50:00+08:00",
                 "due=overdue overdue_sec=248")):
            p = Path(td) / f"latest-{name}.jsonl"
            rc, msg = check_latest(p, parse_now(now_raw), "20261220-223152")
            chk(f"check-latest-{name}", rc == 1 and "verdict=missing" in msg
                and frag in msg and not p.exists(), msg)
        for name, now_raw, frag in (
                ("空文件expect pending", "2026-12-20T22:40:00+08:00",
                 "due=pending overdue_sec=-352"),
                ("空文件expect overdue", "2026-12-20T22:50:00+08:00",
                 "due=overdue overdue_sec=248")):
            p = Path(td) / f"latest-{name}.jsonl"
            p.write_text("", encoding="utf-8")
            rc, msg = check_latest(p, parse_now(now_raw), "20261220-223152")
            chk(f"check-latest-{name}", rc == 1 and "verdict=missing" in msg
                and frag in msg, msg)
        # CLI --check-latest 往返与用法错误
        cli_latest = Path(td) / "cli-latest.jsonl"
        cli_rec = {"anchor": "20261220-223152", "succession_rerun": succ,
                   "ensure_watch": ensure, "patrol_attribution": patrol,
                   "sha256": record_sha256("20261220-223152", succ, ensure,
                                           patrol),
                   "recorded_at": "2026-12-20T22:41:20+08:00"}
        cli_latest.write_text(json.dumps(cli_rec, ensure_ascii=False) + "\n",
                              encoding="utf-8")
        cli_now = "2026-12-20T22:45:00+08:00"
        rc = main(["--file", str(cli_latest), "--check-latest",
                   "--now", cli_now, "--expect-anchor", "20261220-223152"])
        chk("CLI check-latest expect在场", rc == 0)
        rc = main(["--file", str(cli_latest), "--check-latest",
                   "--now", cli_now, "--expect-anchor", "20261220-224652"])
        chk("CLI check-latest expect缺行exit1", rc == 1)
        rc = main(["--file", str(cli_latest), "--check-latest",
                   "--now", "乱写"])
        chk("CLI check-latest坏now用法错", rc == 2)
        rc = main(["--file", str(cli_latest), "--check-latest",
                   "--expect-anchor", "224652"])
        chk("CLI check-latest旧格式expect用法错", rc == 2)
        rc = main(["--file", str(cli_latest), "--check", "--check-latest",
                   "--anchor", "20261220-223152"])
        chk("CLI check与check-latest冲突用法错", rc == 2)
        rc = main(["--file", str(cli_latest), "--check",
                   "--anchor", "20261220-223152",
                   "--now", cli_now])
        chk("CLI check带now用法错", rc == 2)
        # CLI 写入/check 往返（隔离文件）
        cli_path = Path(td) / "cli.jsonl"
        rc = main(["--file", str(cli_path), "--anchor", "20261220-223152",
                   "--succession", succ, "--ensure", ensure,
                   "--patrol", patrol])
        chk("CLI写入", rc == 0)
        rc = main(["--file", str(cli_path), "--check", "--anchor", "20261220-223152"])
        chk("CLI check", rc == 0)
        rc = main(["--file", str(cli_path), "--anchor", "20261220-223152"])
        chk("CLI缺三行用法错", rc == 2)
        rc = main(["--file", str(cli_path), "--check", "--anchor", "223152"])
        chk("CLI旧格式anchor用法错", rc == 2)
    print(f"selftest {total - bad}/{total}")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="巡检末三行落盘记录/核验")
    ap.add_argument("--anchor", help="本轮锚点全键 YYYYMMDD-HHMMSS（CST 本轮日期+时刻）")
    ap.add_argument("--succession", help="succession_rerun 行原文")
    ap.add_argument("--ensure", help="ensure_watch 行原文")
    ap.add_argument("--patrol", help="patrol_attribution 行原文")
    ap.add_argument("--check", action="store_true", help="只读核该 anchor 记录")
    ap.add_argument("--check-latest", action="store_true",
                    help="只读迟到/缺行核查（续批38，只有 on_time exit 0）")
    ap.add_argument("--now", help="--check-latest 核查时刻 ISO（默认当前 CST，"
                                  "无时区按 CST）")
    ap.add_argument("--expect-anchor",
                    help="--check-latest 期望 anchor 全键 YYYYMMDD-HHMMSS")
    ap.add_argument("--file", default=str(DEFAULT_FILE),
                    help="落盘 jsonl 路径（默认 backend/data/"
                         "patrol-summary-tail.jsonl）")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.check_latest:
        if args.check or args.anchor or args.succession or args.ensure \
                or args.patrol:
            print("用法错误：--check-latest 不带 --check/--anchor/三行参数",
                  file=sys.stderr)
            return 2
        now_dt = parse_now(args.now)
        if now_dt is None:
            print("用法错误：--now 非 ISO 时刻", file=sys.stderr)
            return 2
        rc, msg = check_latest(args.file, now_dt, args.expect_anchor)
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    if args.now or args.expect_anchor:
        print("用法错误：--now/--expect-anchor 仅 --check-latest 用",
              file=sys.stderr)
        return 2
    if not args.anchor:
        print("用法错误：须 --anchor", file=sys.stderr)
        return 2
    if args.check:
        if args.succession or args.ensure or args.patrol:
            print("用法错误：--check 不带三行参数", file=sys.stderr)
            return 2
        rc, msg = check(args.file, args.anchor)
    else:
        if not (args.succession and args.ensure and args.patrol):
            print("用法错误：写入须 --succession/--ensure/--patrol 三行齐",
                  file=sys.stderr)
            return 2
        rc, msg = record(args.file, args.anchor, args.succession,
                         args.ensure, args.patrol)
    print(msg, file=sys.stderr if rc else sys.stdout)
    return rc


if __name__ == "__main__":
    sys.exit(main())
