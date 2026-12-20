#!/usr/bin/env python3
"""巡检失败归因分离（零模型、只读、确定性）。

背景：15 分钟巡检 cron（console-watchdog-backup，步号 1/4/5/6/7/8/9 =
ensure/watchdog/relay/succession/learning/ensure_watch/alarm）整轮
status=failed 时，混着两种完全不同的事：巡检机制步真坏了，或机制步全好、
只是 worker 自报业务阻塞（队列断档/GLM 额度 0%/待派受阻）。本分类器按锚点
时刻窗口读现有留痕，逐歩分类、整轮归因，把两者分开，不改 cron、不写任何
生产文件。

逐歩分类：mechanism_ok / mechanism_fail / business_alarm / unknown_missing
整轮归因与 exit 码：
  0  ok                全部机制步好且无业务报警
  3  business_blocked  机制步全好，仅业务报警（队列断档 reserve_needed、
                       GLM critical 类告警 emit、待派受阻等）——不得报机制失败
  1  mechanism_failed  任一机制步真失败（ensure ok 非 true、routine eval
                       新失败、alarm tick ok=false、账本/state 损坏、
                       watchdog 线断未恢复、窗口闭合后留痕断行/重复等）；
                       与业务报警混合时机制失败优先
  2  unknown           用法错误，或证据缺失/窗口未闭合无法判定——证据缺失
                       不得判 ok；业务信号照列但整轮不下结论

判定要点：
- 窗口：[anchor-before_sec, anchor+after_sec]，默认 60/600 秒。锚点默认取
  最近一个 CST …:01:52/:16:52/:31:52/:46:52；--anchor 可显式给（无时区
  按 Asia/Shanghai 解读）。
- jsonl 步（ensure/succession/routine/alarm）：文件缺失=unknown_missing；
  文件在、窗口已闭合、无本轮 cron 行=mechanism_fail（断行/跳步已证）；
  窗口未闭合无行=unknown_missing（pending）。坏行按位置归属（审查修复1，
  刑部审 MiniMaxDeepSeek 审查1 P1/P2/P3）：strict 解码失败整文件
  unknown_missing 点名（不洗替换符）；按 \\n 切行（U+2028/U+2029 不拆行）；
  深嵌套 RecursionError 计坏行。坏行以文件顺序相邻好行时刻区间归属：
  区间与窗口重叠（窗内/相邻区间，无法排除属本轮）降 unknown_missing
  并点名行号，有效行不遮蔽；区间全在窗外（旧坏行/后轮坏行）只在
  detail 明标不降级，历史坏行不永久毒化。detail 分型明标（审查修复2，
  判定不变 fail-closed）：窗内/相邻区间、文件尾坏行区间未闭合保守
  suspect（无下一好行闭合、下一好行落盘后重判自解）、文件头左侧
  未闭合、无好行锚点、相邻乱序、相邻 at 不可解析，互不混报；
  文件 mtime/prev 远早于窗均不作不降级依据（mtime 可保留/回写，
  尾坏行时刻仍无法排除属本轮）。窗口内多行按步分口径
  （续批25 刑部审条件2）：succession 合法重跑（g/h 收尾探针）取末行判定、
  detail 明标行数与首/末 exit_code，但任一行 exit_code=2 或 alarm 非空仍
  mechanism_fail、不被末行洗白；ensure（第1/8步同源）双行首 ok=false+
  末 ok=true=已解释复验判 mechanism_ok 并明标，双 false 判 fail、首 true
  后再多行判 fail 重复、>2 行判 fail；routine/alarm 无合法重跑落行，
  多行保持 mechanism_fail（非恰+1，重复/手动混入）。
- relay-status.json 是单文件投影（每轮覆写）：at 在窗口外且新于窗口=
  已被后轮覆写，unknown_missing；at 旧于窗口且窗口闭合=mechanism_fail
  （本轮未更新）；文件损坏=mechanism_fail，缺失=unknown_missing。
  ledger_corrupt/state_corrupt/对账程序异常/巡检记录过期=mechanism_fail；
  其余 alarms（额度预检阻塞/阻塞超巡检/待迁/goalWakeup 受阻等）=
  business_alarm——relay 步本身跑通并报警，不是机制坏。
- watchdog（第 4 步）：--watchdog-status 显式给或默认文件存在时按锚点窗口
  语义判（与 relay 对齐，分类器是按锚点回溯判定、不是判「现在活不活」，
  判定时刻不得推翻窗口内证据）：时间戳在 [anchor-180s, 窗口 hi] 内=
  mechanism_ok；新于窗口 hi=已被后轮覆写 unknown_missing 并明标（窗口外
  新证据不得冒充本轮）；旧于 anchor-180s=线断未恢复 mechanism_fail；
  显式路径缺失=unknown_missing，损坏=mechanism_fail。默认文件不存在时
  退而用本轮 ensure 行的 watchdog 子步 after.alive 佐证并明标来源；
  子步也无=unknown_missing。
- succession：exit_code=2/alarm 非空=mechanism_fail；actions 中「报警」类
  含损坏/缺失/过期字样=mechanism_fail（kill switch 除外，属业务处置）；
  reserve_needed/队列断档/待派受阻/阻塞待迁等 wake 信号=business_alarm。
- learning routine：ok 非 true/eval_ok 非 true/eval_new_failures 非空/
  apply_errors 非空=mechanism_fail。
- alarm tick：ok=false 或 source_errors>0=mechanism_fail；ok=true 且
  emitted>0=business_alarm（业务告警发出，如 GLM critical 重复计数）；
  emitted=0=mechanism_ok。
- ensure_watch（第 8 步）：与 ensure_watch.py 同口径复算本锚点恰+1。

只读：只 open 读、只往 stdout 打 JSON。用法：
  python3 scripts/patrol_attribution.py [--anchor ISO] [--now ISO]
      [--data-dir DIR] [--watchdog-status PATH] [--before-sec N] [--after-sec N]
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = ROOT / "backend/data"

OK, FAIL, BIZ, UNK = "mechanism_ok", "mechanism_fail", "business_alarm", "unknown_missing"
EXIT = {"ok": 0, "mechanism_failed": 1, "unknown": 2, "business_blocked": 3}
# relay alarms 中属机制损坏的 kind（其余皆业务报警）
RELAY_MECHANISM_KINDS = {"账本损坏", "relay-state损坏", "对账程序异常", "巡检记录过期"}


def parse_ts(s, naive_tz=timezone.utc):
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=naive_tz)
    return dt.astimezone(timezone.utc)


def latest_anchor(now):
    local = now.astimezone(CST).replace(second=52, microsecond=0)
    local -= timedelta(minutes=(local.minute - 1) % 15)
    if local > now.astimezone(CST):
        local -= timedelta(minutes=15)
    return local.astimezone(timezone.utc)


def step(no, name, verdict, detail, evidence_at=None):
    return {"step": no, "name": name, "verdict": verdict, "detail": detail,
            "evidence_at_cst": evidence_at.astimezone(CST).isoformat() if evidence_at else None}


class Window:
    def __init__(self, anchor, now, before_sec, after_sec):
        self.anchor, self.now = anchor, now
        self.lo = anchor - timedelta(seconds=before_sec)
        self.hi = anchor + timedelta(seconds=after_sec)
        self.closed = now > self.hi

    def contains(self, dt):
        return dt is not None and self.lo <= dt <= self.hi


def read_jsonl(path):
    """返回 (rows[(at,obj,行号)], bad[坏行行号], error)。

    error 非空=文件缺失/读不了/非 UTF-8（strict 解码收口，不洗替换符，
    整文件 unknown 点名）。按 \\n 切行：合法 JSON 字符串内字面
    U+2028/U+2029 不拆行。坏 JSON/非对象/深嵌套 RecursionError 计坏行
    并记物理行号，供坏行位置归属判定。
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        return [], [], f"证据文件缺失/读不了: {Path(path).name} ({e.__class__.__name__})"
    except UnicodeDecodeError:
        return [], [], (f"证据文件非 UTF-8 损坏: {Path(path).name}"
                        "（strict 解码失败，整文件证据不可信）")
    rows, bad = [], []
    for lineno, ln in enumerate(text.split("\n"), 1):
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except (json.JSONDecodeError, RecursionError):
            bad.append(lineno)
            continue
        if isinstance(obj, dict):
            rows.append((parse_ts(obj.get("at")), obj, lineno))
        else:
            bad.append(lineno)
    return rows, bad, None


def bad_line_attribution_detail(rows, bad, win):
    """坏行位置归属分型 -> dict（审查修复2：判定不变，detail 分型）。

    坏行时刻只能定位到文件顺序相邻好行区间 [prev_at, next_at]
    （缺一侧=开区间，at 不可解析=该侧开区间）：区间与窗口重叠=
    无法排除属本轮（suspect，降 unknown 点名）；区间全在窗外=
    旧坏行/后轮坏行（outside，只明标不降级，历史坏行不永久毒化）。
    相邻好行时刻乱序（prev_at>next_at）无法定位，按 suspect 论。
    无任何好行时坏行无法定位，亦 suspect。suspect 按成因分型供
    detail 明标互不混报：window=窗内/相邻区间（两侧好行俱在）、
    tail=文件尾坏行区间未闭合（无下一好行，保守 suspect，下一
    好行落盘闭合区间后重判）、head=文件头左侧未闭合、
    unanchored=无好行锚点、disorder=相邻乱序、unparsed=相邻好行
    at 不可解析致区间未闭合。文件 mtime 与 prev 远早于窗都不作
    不降级依据：mtime 可保留/回写且非行时刻上界，尾坏行仍无法
    排除属本轮失败行/重复行，fail-closed 不坏判好。
    """
    out = {"window": [], "tail": [], "head": [], "unanchored": [],
           "disorder": [], "unparsed": [], "outside": []}
    for lineno in bad:
        prev = next(((at, ln) for at, _o, ln in reversed(rows)
                     if ln < lineno), None)
        nxt = next(((at, ln) for at, _o, ln in rows if ln > lineno), None)
        prev_at = prev[0] if prev else None
        next_at = nxt[0] if nxt else None
        disorder = (prev_at is not None and next_at is not None
                    and prev_at > next_at)
        if not disorder and not ((prev_at is None or prev_at <= win.hi)
                                 and (next_at is None
                                      or next_at >= win.lo)):
            out["outside"].append(lineno)
        elif not rows:
            out["unanchored"].append(lineno)
        elif disorder:
            out["disorder"].append(lineno)
        elif nxt is None:
            out["tail"].append(lineno)
        elif prev is None:
            out["head"].append(lineno)
        elif prev_at is None or next_at is None:
            out["unparsed"].append(lineno)
        else:
            out["window"].append(lineno)
    return out


def bad_line_attribution(rows, bad, win):
    """坏行位置归属 -> (suspect[行号], outside[行号])，分型见 detail 版。"""
    detail = bad_line_attribution_detail(rows, bad, win)
    suspect = sorted(ln for kind, lns in detail.items()
                     if kind != "outside" for ln in lns)
    return suspect, detail["outside"]


def pick_window_rows(rows, bad, err, win, keep):
    """jsonl 步取窗口内全部 cron 行（按 at 升序，首/末行口径以此为准）。
    返回 (hits[(at,obj,行号)], verdict_or_None, detail)；verdict 非 None
    表示取行阶段已定性（缺失/断行/pending/窗内坏行），多行口径由各步
    自判。detail 恒带坏行归属明标（窗外坏行不降级亦明标），各步须
    拼入自身 detail，不得吞掉。"""
    if err:
        return [], UNK, err
    kinds = bad_line_attribution_detail(rows, bad, win)
    outside = kinds["outside"]
    note = ""
    if outside:
        note = (f"；文件另有 {len(outside)} 坏行（行号 {outside}）位于窗口外"
                "区间（旧坏行/后轮坏行），明标不降级")
    hits = sorted(((at, o, ln) for at, o, ln in rows
                   if win.contains(at) and keep(o)),
                  key=lambda h: h[0])
    # suspect 分型明标（审查修复2）：文件尾未闭合保守 suspect 与窗内
    # 坏行分开点名，不混报；判定同为降 unknown（fail-closed 不变）
    parts = []
    if kinds["window"]:
        parts.append(f"坏行（行号 {kinds['window']}）落在窗口内/相邻区间，"
                     "无法排除属本轮（可能是本轮失败行/重复行），"
                     "证据完整性存疑降 unknown")
    if kinds["tail"]:
        parts.append(f"文件尾坏行（行号 {kinds['tail']}）区间未闭合保守 "
                     "suspect（无下一好行闭合区间，无法排除属本轮失败行/"
                     "重复行），降 unknown；下一好行落盘后区间闭合重判，"
                     "归窗外则自动解除")
    if kinds["head"]:
        parts.append(f"文件头坏行（行号 {kinds['head']}）左侧区间未闭合"
                     "保守 suspect（无上一好行，无法排除属本轮），降 unknown")
    if kinds["unanchored"]:
        parts.append(f"坏行（行号 {kinds['unanchored']}）无好行锚点无法"
                     "定位保守 suspect，降 unknown")
    if kinds["disorder"]:
        parts.append(f"坏行（行号 {kinds['disorder']}）相邻好行时刻乱序"
                     "无法定位保守 suspect，降 unknown")
    if kinds["unparsed"]:
        parts.append(f"坏行（行号 {kinds['unparsed']}）相邻好行时刻不可"
                     "解析、区间未闭合保守 suspect，降 unknown")
    if parts:
        return hits, UNK, "；".join(parts) + note
    if hits:
        return hits, None, note
    if not win.closed:
        return [], UNK, "窗口未闭合，本轮留痕尚未落（pending）" + note
    return [], FAIL, "窗口闭合无本轮 cron 留痕（断行/跳步已证）" + note


def pick_window_row(rows, bad, err, win, keep):
    """jsonl 步通用取行（无合法重跑的步：routine/alarm）。返回
    (row_obj, row_at, verdict_or_None, detail)；多行=重复 fail。"""
    hits, verdict, detail = pick_window_rows(rows, bad, err, win, keep)
    if verdict:
        return None, hits[-1][0] if hits else None, verdict, detail
    if len(hits) > 1:
        return None, hits[-1][0], FAIL, (f"窗口内 {len(hits)} 行 cron 留痕，"
                                         "非恰+1（重复/手动混入）" + detail)
    return hits[0][1], hits[0][0], None, detail


def ensure_pair_verdict(hits):
    """ensure 双行口径（第1/8步同源同判定，续批25 条件2）。返回
    (verdict_or_None, detail_prefix)：None=按末行单行口径续判（单行或
    false→true 已解释复验）；非 None=已定性 fail。"""
    if len(hits) == 1:
        return None, ""
    if len(hits) > 2:
        return FAIL, f"窗口内 {len(hits)} 行 ensure 留痕，>2 行判重复 fail"
    first, last = hits[0][1], hits[-1][1]
    if first.get("ok") is False and last.get("ok") is True:
        return None, "ensure 双行复验：首行 ok=false、末行 ok=true，已解释复验；"
    if first.get("ok") is True:
        return FAIL, (f"ensure 双行首行 ok=true 后再多行（末行 ok={last.get('ok')!r}），"
                      "重复 fail 保留")
    return FAIL, (f"ensure 双行首行 ok={first.get('ok')!r}、末行 ok={last.get('ok')!r}，"
                  "非 false→true 复验，判 fail")


def classify_ensure(rows, bad, err, win):
    hits, verdict, detail = pick_window_rows(
        rows, bad, err, win,
        lambda o: o.get("mode") == "ensure"
        and o.get("trigger") != "event-wake")  # 与 ensure_watch 同口径
    if verdict:
        # 窗内坏行降 unknown 时仍回末行供 watchdog 子步佐证（alive 证据
        # 本身可读，降级理由已在 detail 点名，不连坐 watchdog 步）
        return step(1, "ensure", verdict, detail,
                    hits[-1][0] if hits else None), \
            (hits[-1][1] if hits else None)
    obj, at = hits[-1][1], hits[-1][0]  # 末行=最终状态，watchdog 子步佐证亦取末行
    pair_verdict, prefix = ensure_pair_verdict(hits)
    if pair_verdict:
        return step(1, "ensure", pair_verdict, prefix + detail, at), obj
    bad_steps = [s.get("name") for s in obj.get("steps") or []
                 if isinstance(s, dict) and s.get("ok") is False]
    if obj.get("ok") is not True or bad_steps:
        return step(1, "ensure", FAIL,
                    prefix + f"ensure ok={obj.get('ok')!r} 非 true，失败子步={bad_steps}" + detail,
                    at), obj
    rec = obj.get("recovered") or []
    return step(1, "ensure", OK,
                prefix + "ensure ok=true" + (f"，本轮自愈恢复 {rec}" if rec else "") + detail,
                at), obj


def classify_watchdog(path, explicit, ensure_obj, win):
    p = Path(path)
    if explicit or p.exists():
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except OSError:
            return step(4, "watchdog", UNK, f"watchdog-status 显式路径缺失/读不了: {p.name}")
        except (ValueError, RecursionError):
            return step(4, "watchdog", FAIL,
                        "watchdog-status 损坏（非 JSON/非 UTF-8/深嵌套）")
        if not isinstance(obj, dict):
            return step(4, "watchdog", FAIL, "watchdog-status 损坏（非对象）")
        ts = None
        for key in ("at", "generated_at", "collector_heartbeat_at", "heartbeatAt"):
            cand = parse_ts(obj.get(key))
            if cand and (ts is None or cand > ts):
                ts = cand
        if ts is None:
            return step(4, "watchdog", UNK, "watchdog-status 无可解析时间戳，证据不足")
        if ts > win.hi:
            return step(4, "watchdog", UNK,
                        "watchdog-status 已被后轮覆写（时间戳新于本锚点窗口），"
                        "本轮证据缺失，不得以窗口外新证据冒充本轮", ts)
        if ts < win.anchor - timedelta(seconds=180):
            return step(4, "watchdog", FAIL,
                        "watchdog-status 时间戳旧于锚点 180s 以上，线断未恢复", ts)
        return step(4, "watchdog", OK,
                    "watchdog-status 时间戳在本锚点窗口内（锚点窗口语义，"
                    "判定时刻晚不推翻窗口内证据）", ts)
    # 默认文件不存在：退用本轮 ensure 行 watchdog 子步佐证，明标来源
    sub = None
    for s in (ensure_obj or {}).get("steps") or []:
        if isinstance(s, dict) and s.get("name") == "watchdog":
            sub = s
    if sub is None:
        return step(4, "watchdog", UNK,
                    "watchdog-status 默认文件不存在且本轮 ensure 行无 watchdog 子步，证据缺失")
    after = sub.get("after") or {}
    if after.get("alive") is True and sub.get("ok") is not False:
        return step(4, "watchdog", OK,
                    "watchdog-status 默认文件不存在，以本轮 ensure 子步 after.alive=true 佐证")
    return step(4, "watchdog", FAIL,
                f"ensure 子步 watchdog after.alive={after.get('alive')!r}，线断未恢复")


def classify_relay(path, win):
    p = Path(path)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return step(5, "relay", UNK, f"证据文件缺失/读不了: {p.name}")
    except (ValueError, RecursionError):
        return step(5, "relay", FAIL,
                    "relay-status.json 损坏（非 JSON/非 UTF-8/深嵌套）")
    if not isinstance(obj, dict):
        return step(5, "relay", FAIL, "relay-status.json 损坏（非对象）")
    at = parse_ts(obj.get("at"))
    if at is None:
        return step(5, "relay", UNK, "relay-status 无可解析 at，证据不足")
    if at > win.hi:
        return step(5, "relay", UNK,
                    "relay-status 已被后轮覆写（at 新于本锚点窗口），本轮证据缺失", at)
    if at < win.lo:
        if not win.closed:
            return step(5, "relay", UNK, "窗口未闭合，relay-status 尚未更新到本轮（pending）", at)
        return step(5, "relay", FAIL, "relay-status 未更新到本轮（at 旧于窗口），本轮 relay 步断行", at)
    if obj.get("ledger_corrupt") or obj.get("state_corrupt"):
        return step(5, "relay", FAIL,
                    f"账本/state 损坏 ledger_corrupt={obj.get('ledger_corrupt')!r} "
                    f"state_corrupt={obj.get('state_corrupt')!r}", at)
    alarms = [a for a in obj.get("alarms_new") or [] if isinstance(a, dict)]
    mech = sorted({a.get("kind") for a in alarms} & RELAY_MECHANISM_KINDS)
    if mech:
        return step(5, "relay", FAIL, f"relay 报机制损坏类报警: {mech}", at)
    if alarms or obj.get("ok") is False:
        kinds = {}
        for a in alarms:
            kinds[a.get("kind")] = kinds.get(a.get("kind"), 0) + 1
        return step(5, "relay", BIZ,
                    f"relay 步跑通并报业务报警 {len(alarms)} 条: {kinds}", at)
    return step(5, "relay", OK, "relay ok=true 且无报警", at)


def classify_succession(rows, bad, err, win):
    # 合法重跑多行取末行判定（g/h 收尾探针即最终状态），detail 明标行数与
    # 首/末 exit_code；任一行 exit_code=2 或 alarm 非空仍 fail，不被末行洗白。
    hits, verdict, detail = pick_window_rows(
        rows, bad, err, win, lambda o: o.get("caller") == "watchdog-cron")
    if verdict:
        return step(6, "succession", verdict, detail)
    obj, at = hits[-1][1], hits[-1][0]
    prefix = ""
    if len(hits) > 1:
        prefix = (f"窗口内 {len(hits)} 行合法重跑取末行判定"
                  f"（首 exit_code={hits[0][1].get('exit_code')!r}、"
                  f"末 exit_code={obj.get('exit_code')!r}）；")
    elif len(hits) == 1:
        # 续批29观察项：22:16/22:31两轮仅1行、无g收尾重跑留痕。
        # 只明标不改判定——单行本身合法（末行即判定行），收尾核对
        # 是否执行无留痕，不冒充已核、也不判机制失败。
        prefix = "窗口内仅1行、无g收尾重跑留痕（观察项，不改判定）；"
    poisoned = [o for _at, o, _ln in hits if o.get("exit_code") == 2 or o.get("alarm")]
    if poisoned:
        bad_row = poisoned[0]
        return step(6, "succession", FAIL,
                    prefix + f"探针 exit_code={bad_row.get('exit_code')!r} "
                    f"alarm={str(bad_row.get('alarm'))[:120]!r}（坏账本/程序异常类，"
                    "多行不被末行洗白）" + detail, at)
    mech_alarms = []
    for a in obj.get("actions") or []:
        if isinstance(a, dict) and a.get("category") == "报警":
            text = f"{a.get('reason') or ''}{a.get('next') or ''}"
            if any(w in text for w in ("损坏", "缺失", "过期")) and "kill" not in text.lower():
                mech_alarms.append(text[:80])
    if mech_alarms:
        return step(6, "succession", FAIL,
                    prefix + f"探针报机制损坏类报警: {mech_alarms}" + detail, at)
    queue = obj.get("queue") or {}
    summary = obj.get("summary") or {}
    biz = []
    if queue.get("reserve_needed") is True:
        biz.append("队列断档 reserve_needed=true")
    for cat in ("队列断档", "待派受阻", "阻塞待迁", "未知待裁", "待审超巡检", "待派可领"):
        if summary.get(cat):
            biz.append(f"{cat}×{summary[cat]}")
    if biz or obj.get("wake_agent") is True or obj.get("exit_code") == 1:
        return step(6, "succession", BIZ,
                    prefix + "探针跑通并报业务阻塞: "
                    + ("；".join(biz) if biz else "wake_agent=true") + detail, at)
    return step(6, "succession", OK, prefix + "探针 exit_code=0 无动作" + detail, at)


def classify_routine(rows, bad, err, win):
    obj, at, verdict, detail = pick_window_row(
        rows, bad, err, win, lambda o: o.get("caller") == "watchdog-cron")
    if verdict:
        return step(7, "learning", verdict, detail, at)
    problems = []
    if obj.get("ok") is not True:
        problems.append(f"routine ok={obj.get('ok')!r} 非 true")
    if obj.get("eval_ok") is not True:
        problems.append(f"eval_ok={obj.get('eval_ok')!r} 非 true")
    if obj.get("eval_new_failures"):
        problems.append(f"eval 新失败 {len(obj['eval_new_failures'])} 条")
    if obj.get("apply_errors"):
        problems.append(f"apply_errors {len(obj['apply_errors'])} 条")
    if problems:
        return step(7, "learning", FAIL, "；".join(problems) + detail, at)
    return step(7, "learning", OK, "routine ok=true、eval 无新失败" + detail, at)


def classify_ensure_watch(rows, bad, err, win):
    # 与 ensure 同源同判定（续批25 条件2）：单行 ok=true 好；双行
    # false→true 已解释复验好；双 false/首 true 后多行/>2 行 fail。
    hits, verdict, detail = pick_window_rows(
        rows, bad, err, win,
        lambda o: o.get("mode") == "ensure"
        and o.get("trigger") != "event-wake")  # 与 ensure_watch 同口径
    if verdict:
        return step(8, "ensure_watch", verdict, detail)
    obj, at = hits[-1][1], hits[-1][0]
    pair_verdict, prefix = ensure_pair_verdict(hits)
    if pair_verdict:
        return step(8, "ensure_watch", pair_verdict, prefix + detail, at)
    if obj.get("ok") is not True:
        return step(8, "ensure_watch", FAIL,
                    prefix + "ensure 末行 ok 非 true" + detail, at)
    if prefix:
        return step(8, "ensure_watch", OK, prefix + "末行 ok=true" + detail, at)
    return step(8, "ensure_watch", OK, "本锚点 ensure 恰+1 且 ok=true" + detail, at)


def classify_alarm(rows, bad, err, win):
    obj, at, verdict, detail = pick_window_row(
        rows, bad, err, win,
        lambda o: o.get("caller") == "watchdog-cron" and o.get("cmd", "tick") == "tick")
    if verdict:
        return step(9, "alarm", verdict, detail, at)
    if obj.get("ok") is not True:
        return step(9, "alarm", FAIL,
                    f"alarm tick ok={obj.get('ok')!r} 非 true" + detail, at)
    if (obj.get("source_errors") or 0) > 0:
        return step(9, "alarm", FAIL,
                    f"alarm tick source_errors={obj['source_errors']}（告警源读不到，机制降级）"
                    + (f"，同轮 emitted={obj.get('emitted')}" if obj.get("emitted") else "")
                    + detail, at)
    if (obj.get("emitted") or 0) > 0:
        return step(9, "alarm", BIZ,
                    f"alarm tick ok=true 并发出业务告警 emitted={obj['emitted']}（如 GLM critical 类）"
                    + detail, at)
    return step(9, "alarm", OK, "alarm tick ok=true 且 emitted=0" + detail, at)


def classify(anchor, now, paths, before_sec=60, after_sec=600):
    win = Window(anchor, now, before_sec, after_sec)
    ensure_rows = read_jsonl(paths["ensure"])
    ensure_step, ensure_obj = classify_ensure(*ensure_rows, win)
    steps = [
        ensure_step,
        classify_watchdog(paths["watchdog"], paths.get("watchdog_explicit", False),
                          ensure_obj, win),
        classify_relay(paths["relay"], win),
        classify_succession(*read_jsonl(paths["succession"]), win),
        classify_routine(*read_jsonl(paths["routine"]), win),
        classify_ensure_watch(*ensure_rows, win),
        classify_alarm(*read_jsonl(paths["alarm"]), win),
    ]
    verdicts = [s["verdict"] for s in steps]
    if FAIL in verdicts:
        attribution = "mechanism_failed"
    elif UNK in verdicts:
        attribution = "unknown"
    elif BIZ in verdicts:
        attribution = "business_blocked"
    else:
        attribution = "ok"
    return {
        "schema": "patrol-attribution/v1",
        "anchor_cst": anchor.astimezone(CST).isoformat(),
        "window_cst": [win.lo.astimezone(CST).isoformat(), win.hi.astimezone(CST).isoformat()],
        "window_closed": win.closed,
        "checked_at_cst": now.astimezone(CST).isoformat(),
        "steps": steps,
        "attribution": attribution,
        "exit_code": EXIT[attribution],
        "mechanism_fail_steps": [s["step"] for s in steps if s["verdict"] == FAIL],
        "business_alarm_steps": [s["step"] for s in steps if s["verdict"] == BIZ],
        "unknown_steps": [s["step"] for s in steps if s["verdict"] == UNK],
        "note": "只读归因：business_blocked=机制步全好、仅业务阻塞，不得报巡检机制失败；"
                "unknown=证据缺失/窗口未闭合，不得判 ok；"
                "caller=watchdog-cron 系命令参数自报、ensure 无 caller 字段，"
                "手动冒充在日志上不可区分，证据强度为 scheduled 触发+时刻链互证，"
                "非密码学证明（续批29明标）",
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="巡检失败归因分离（只读）")
    ap.add_argument("--anchor", help="锚点时刻 ISO（无时区按 Asia/Shanghai）；默认最近锚点")
    ap.add_argument("--now", help="判定时刻 ISO（默认当前时间；自测用）")
    ap.add_argument("--data-dir", default=str(DEFAULT_DATA))
    ap.add_argument("--ensure-jsonl")
    ap.add_argument("--succession-jsonl")
    ap.add_argument("--routine-jsonl")
    ap.add_argument("--alarm-jsonl")
    ap.add_argument("--relay-status")
    ap.add_argument("--watchdog-status", help="watchdog-status.json 路径（显式给则必须存在）")
    ap.add_argument("--before-sec", type=int, default=60)
    ap.add_argument("--after-sec", type=int, default=600)
    args = ap.parse_args(argv)
    now = parse_ts(args.now, CST) if args.now else datetime.now(timezone.utc)
    anchor = parse_ts(args.anchor, CST) if args.anchor else (
        latest_anchor(now) if now else None)
    if now is None or anchor is None or args.before_sec < 0 or args.after_sec < 0:
        print(json.dumps({"attribution": "unknown", "exit_code": 2,
                          "error": "用法错误：--anchor/--now 须为 ISO 时刻，窗口秒数须 >=0"},
                         ensure_ascii=False))
        return 2
    data = Path(args.data_dir)
    paths = {
        "ensure": args.ensure_jsonl or data / "ensure-loops.jsonl",
        "succession": args.succession_jsonl or data / "succession-probe.jsonl",
        "routine": args.routine_jsonl or data / "learning/routine-log.jsonl",
        "alarm": args.alarm_jsonl or data / "learning/alarm-schedule-log.jsonl",
        "relay": args.relay_status or data / "relay-status.json",
        "watchdog": args.watchdog_status or data / "watchdog-status.json",
        "watchdog_explicit": bool(args.watchdog_status),
    }
    result = classify(anchor, now, paths, args.before_sec, args.after_sec)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
