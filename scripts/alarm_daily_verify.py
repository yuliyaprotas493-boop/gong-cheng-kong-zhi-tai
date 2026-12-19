#!/usr/bin/env python3
"""每日汇总卡只读确定性校验器（加速学习18）：次日 09:05 后验收。

只读：本程序永不写 state/log/outbox/live，永不跑 tick/daily/deliver，
不改 cron。snapshot 把基线 JSON 打到 stdout（由调用方重定向落盘）；
verify 按基线对账当日每日卡是否真由 watchdog-cron 在窗口后发出。

判据（verify --date YYYY-MM-DD，时区默认 Asia/Shanghai、窗口 09:05）：
- 未到窗口 exit 3（not_due，不冒充失败也不冒充通过）；
- alarm-schedule-log 当日 daily_ran=true 行全部 caller=watchdog-cron
  （手动补跑 caller=manual 冒充即 fail），且窗口后至少一行
  daily_ran=true、ok=true、caller=watchdog-cron（首行时刻报出）；
- state last_daily_date=当日、daily_first_attempt 当日且不早于窗口、
  last_daily_delivered_at 不早于首次尝试；
- outbox 恰一张当日每日卡：created_at 与 daily_first_attempt.at
  同一时刻、指纹/id 不重复、delivered=true 且
  delivery_status=delivered 且带 delivered_at/证据 hash；
  相对基线：窗口后新增卡恰这一张（窗口前新增的 immediate 升级卡
  单列 intervening 明标、不冒充每日卡也不误判失败），基线卡不得消失；
- 基线本身须完好：state/log/outbox 三处 error 键必备且均为 null
  （缺键即手改/异源损坏）、lines 在场须 int 非 bool 非负、outbox.ids
  为字符串列表（lines 在场时须与 ids 条数一致）、bad_lines 在场须
  行号+hash 形状完好，损坏即 fail 不造绿；
- 全部证据面 strict UTF-8 解码（非法字节不洗替换符判好）、按 \n 切行
  （U+2028/U+2029 不拆行）、深嵌套 RecursionError 收口点名不抛栈
  （collect state·live/baseline 加载三处，审查修复1）；
- jsonl 坏行按位置归属（审查修复3，参照 patrol_attribution 口径）：
  按字节 \n 切行后逐行 strict 解码，坏 JSON/非对象/深嵌套/非法
  UTF-8 均计坏行记物理行号+内容 hash，不再任一坏行整文件 error。
  坏行时刻只能定位到文件顺序最近可解析时刻锚点区间（跳过
  at=None 行，区间只变宽；log 用 at、outbox 用 created_at；基线
  已存坏行以 captured_at 为区间上界，行号+hash 双匹配，基线
  已证 captured_at<相关起点直接 outside 不被邻居乱序覆盖）：
  log 相关区间=[目标日 00:00, 次日 00:00)，outbox 相关
  区间=[窗口, ∞)。区间与相关区间不重叠=历史坏行，detail 明标
  不降级、不永久毒化；重叠/文件尾未闭合/文件头未闭合/无好行锚点/
  锚点乱序/锚点时刻不可解析=fail-closed 点名行号，有效行不遮蔽
  （非基线乱序坏行仍 suspect、可能永久毒化，恢复=清理坏行后
  窗口前重跑 snapshot，不宣称永久毒化清零）。
  基线坏行在 verify 时消失/变更/移位（行号+hash 对不上）fail-closed
  点名，不许删坏行造绿；log 另核基线前缀（bytes+sha256，append-only
  台账被改写/截断即 fail，outbox 因 deliver 整文件回写不核前缀）。
  前提：台账 append-only 且行时刻大体递增（与 patrol 同口径）；
  基线 captured_at 与既有 ids/delta 同信任级，不另行签名；
- log 中 at 不可解析且 daily_ran 为真的行同按相邻好行区间归属：
  区间全在目标日外明标不降级，无法排除属目标日点名 fail
  （无法证明它不是当日手动补跑行，不静默丢弃）；
- backend/data、public、dist 三处 alarm-summary-live.json sha256
  一致，且与每日卡 delivery_evidence_hash 一致、live 的
  delivery.outbox_ids 含每日卡 id（--allow-live-superseded 时后两项
  降为明标：live 已被其后一轮发布覆盖，三处一致仍必查；live 本身
  解析失败/非对象属损坏，superseded 不豁免）；
- 失败保持未投递：每日卡未投递/state 未标完成一律 exit 1 明标，
  本程序只读不会替它标送达。
退出码：0 通过 / 1 判据不成立或文件损坏 / 2 用法错误 / 3 未到窗口。
delivered 只证供给面同源双发回读一致，≠用户已看到。

用法：
  python3 scripts/alarm_daily_verify.py snapshot > baseline.json
  python3 scripts/alarm_daily_verify.py verify --date 2026-12-20 \
      --baseline baseline.json
隔离/测试：--state/--log/--outbox/--data-dir/--public-dir/--dist-dir
全可指临时目录，--now 可测。
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_BASELINE = "alarm-daily-baseline/v1"
LIVE_NAME = "alarm-summary-live.json"


def parse_ts(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def read_file(path):
    """返回 (bytes|None, error|None, missing)，只读。

    missing 只认 FileNotFoundError：jsonl 台账文件尚不存在=空台账
    （snapshot 基线记 error=null+missing=true，ids/lines 均为零），
    权限等其他读错误仍是 error 非空的损坏基线。
    """
    try:
        return path.read_bytes(), None, False
    except FileNotFoundError as exc:
        return None, f"{path} 读不到（{exc}）", True
    except OSError as exc:
        return None, f"{path} 读不到（{exc}）", False


def parse_jsonl(raw, label):
    """返回 (entries[(行号,doc)], bad[{line,reason,sha256}], error|None)。

    按字节 \\n 切行后逐行 strict 解码（审查修复3）：非法 UTF-8 只
    计该行坏行点名，不洗替换符判好、也不再整文件 error 永久毒化；
    字面 U+2028/U+2029 不拆行（其 UTF-8 字节不含 0x0A）。坏 JSON/
    非对象/深嵌套 RecursionError 同计坏行记物理行号+原始行 hash，
    供位置归属与基线双匹配。error 非空仅 raw 为 None（文件缺失/
    读不到，整面不可信）。
    """
    if raw is None:
        return [], [], f"{label} 不存在/读不到"
    entries, bad = [], []
    for i, raw_line in enumerate(raw.split(b"\n"), 1):
        if not raw_line.strip():
            continue
        reason = None
        try:
            line = raw_line.decode("utf-8")
        except UnicodeDecodeError as exc:
            reason = f"不是合法 UTF-8（{exc}）"
        else:
            try:
                doc = json.loads(line)
            except (ValueError, RecursionError) as exc:
                reason = f"不是合法 JSON（{exc}）"
            else:
                if isinstance(doc, dict):
                    entries.append((i, doc))
                    continue
                reason = "不是 JSON 对象"
        bad.append({"line": i, "reason": reason,
                    "sha256": sha256_bytes(raw_line)})
    return entries, bad, None


def bad_line_attribution(rows, bad, lo, hi, baseline_bad=(),
                         captured_at=None):
    """坏行位置归属 -> (suspect[(行号,分型)], outside[行号], 基线坏行
    消失[(行号,hash前缀)])。审查修复3，参照 patrol 口径结合本校验器
    日期/窗口语义。

    rows=[(行号, 时刻|None)] 好行；bad=parse_jsonl 坏行清单；
    相关区间 [lo, hi)（hi=None 表 ∞）。坏行区间=[最近可解析时刻
    锚点上一好行时刻, 最近可解析时刻锚点下一好行时刻]（跳过
    at=None 行，区间只变宽不变窄，不新增放行面；审查修复3返工
    条件2：原只看紧邻好行，历史坏行下一好行 at 不可解析恒
    unparsed suspect 永久毒化），基线已存坏行（行号+hash 双匹配）
    另以 captured_at 为上界（它在基线时已存在）；基线已证坏行
    （in_baseline 且 captured_at<lo，窗前已存在）直接 outside，
    不被邻居乱序 disorder 覆盖。区间上界 < lo 或下界 >= hi 才
    outside（边界恰等 lo 仍 suspect，闭口径 fail-closed）；其余
    suspect 并分型：window 窗内/锚点区间、tail 文件尾未闭合、
    head 文件头未闭合、unanchored 无好行锚点、disorder 锚点乱序
    （非基线乱序坏行仍 suspect、可能永久毒化，恢复=清理坏行后
    窗口前重跑 snapshot，不宣称永久毒化清零）、unparsed 锚点时刻
    不可解析。基线坏行在现文件对不上（消失/变更/移位）单独
    返回，调用方 fail-closed 点名，不许删坏行造绿。
    """
    base_keys = {(b.get("line"), b.get("sha256")) for b in baseline_bad
                 if isinstance(b, dict)}
    cur_keys = {(b["line"], b["sha256"]) for b in bad}
    vanished = sorted((ln, (sha or "")[:12]) for ln, sha in base_keys
                       if (ln, sha) not in cur_keys)
    suspect, outside = [], []
    for b in bad:
        lineno = b["line"]
        prev = next(((ln, at) for ln, at in reversed(rows)
                     if ln < lineno), None)
        nxt = next(((ln, at) for ln, at in rows if ln > lineno), None)
        # 锚点跳过 at=None 行取最近可解析时刻（区间只变宽）；
        # prev/nxt 本身仍用于 head/tail 存在性分型
        prev_at = next((at for ln, at in reversed(rows)
                        if ln < lineno and at is not None), None)
        next_at = next((at for ln, at in rows
                        if ln > lineno and at is not None), None)
        in_baseline = (lineno, b["sha256"]) in base_keys
        # 基线已证窗前存在：直接 outside，邻居乱序不覆盖证明
        if in_baseline and captured_at is not None and captured_at < lo:
            outside.append(lineno)
            continue
        uppers = [t for t in (next_at,
                              captured_at if in_baseline else None)
                  if t is not None]
        upper = min(uppers) if uppers else None
        disorder = (prev_at is not None and next_at is not None
                    and prev_at > next_at)
        if not disorder and ((upper is not None and upper < lo)
                             or (prev_at is not None and hi is not None
                                 and prev_at >= hi)):
            outside.append(lineno)
        elif not rows and not in_baseline:
            suspect.append((lineno, "unanchored"))
        elif disorder:
            suspect.append((lineno, "disorder"))
        elif nxt is None and not in_baseline:
            suspect.append((lineno, "tail"))
        elif prev is None:
            suspect.append((lineno, "head"))
        elif prev_at is None or (next_at is None and not in_baseline):
            suspect.append((lineno, "unparsed"))
        else:
            suspect.append((lineno, "window"))
    return suspect, outside, vanished


_BAD_KIND_LABEL = {
    "window": "落在相关区间内/相邻区间，无法排除与目标日期/窗口相关",
    "tail": "文件尾坏行区间未闭合（无下一好行、基线亦无此行，"
            "无法排除属相关区间；下一好行落盘闭合或次日窗口前移后重判）",
    "head": "文件头坏行左侧区间未闭合，无法排除与目标日期/窗口相关",
    "unanchored": "无好行锚点无法定位",
    "disorder": "最近可解析锚点时刻乱序无法定位（非基线乱序坏行"
                "可能永久毒化，恢复=清理坏行后窗口前重跑 snapshot）",
    "unparsed": "最近可解析锚点时刻不可解析、区间未闭合",
}


def bad_line_detail(label, suspect, outside, vanished):
    """坏行归属 detail 明标串（无坏行返回空串）；suspect/vanished
    调用方须 fail-closed，outside 只明标不降级。"""
    parts = []
    by_kind = {}
    for lineno, kind in suspect:
        by_kind.setdefault(kind, []).append(lineno)
    for kind in ("window", "tail", "head", "unanchored", "disorder",
                 "unparsed"):
        if kind in by_kind:
            parts.append(f"{label} 坏行（行号 {by_kind[kind]}）"
                         f"{_BAD_KIND_LABEL[kind]}，fail-closed")
    if vanished:
        parts.append(f"{label} 基线坏行消失/变更/移位（行号/hash 前缀 "
                     f"{vanished}），文件被改写嫌疑，fail-closed"
                     "（合法清理历史坏行须次日窗口前重跑 snapshot）")
    if outside:
        parts.append(f"{label} 另有 {len(outside)} 坏行（行号 {outside}）"
                     "位于相关区间外（历史坏行），明标不降级")
    return "；".join(parts)


def paths_of(args):
    data_dir = Path(args.data_dir).expanduser() if args.data_dir \
        else REPO_ROOT / "backend" / "data"
    return {
        "state": Path(args.state).expanduser() if args.state
        else data_dir / "learning" / "alarm-schedule-state.json",
        "log": Path(args.log).expanduser() if args.log
        else data_dir / "learning" / "alarm-schedule-log.jsonl",
        "outbox": Path(args.outbox).expanduser() if args.outbox
        else data_dir / "learning" / "alarm-outbox.jsonl",
        "live_backend": data_dir / LIVE_NAME,
        "live_public": (Path(args.public_dir).expanduser()
                        if args.public_dir else REPO_ROOT / "public")
        / LIVE_NAME,
        "live_dist": (Path(args.dist_dir).expanduser()
                      if args.dist_dir else REPO_ROOT / "dist") / LIVE_NAME,
    }


def collect(paths):
    """只读采集全部证据面；损坏逐项记 error，不抛栈。"""
    out = {}
    raw, err, _missing = read_file(paths["state"])
    state, state_err = None, err
    if raw is not None:
        try:
            state = json.loads(raw.decode("utf-8"))
            if not isinstance(state, dict):
                state, state_err = None, "state 不是 JSON 对象"
        except (ValueError, RecursionError) as exc:
            state_err = f"state 不是合法 JSON（{exc}）"
    out["state"] = {"doc": state, "error": state_err,
                    "bytes": len(raw) if raw is not None else None,
                    "sha256": sha256_bytes(raw) if raw is not None else None}
    for key in ("log", "outbox"):
        raw, err, missing = read_file(paths[key])
        rows, bad, perr = parse_jsonl(raw, key) if raw is not None \
            else ([], [], err)
        out[key] = {"entries": [doc for _ln, doc in rows],
                    "rows": rows, "bad_lines": bad,
                    "error": perr, "missing": missing, "raw": raw,
                    "lines": len(rows),
                    "bytes": len(raw) if raw is not None else None,
                    "sha256": sha256_bytes(raw) if raw is not None else None}
    out["live"] = {}
    for key in ("live_backend", "live_public", "live_dist"):
        raw, err, _missing = read_file(paths[key])
        doc = None
        if raw is not None:
            try:
                doc = json.loads(raw.decode("utf-8"))
                if not isinstance(doc, dict):
                    err = f"{key} live 不是 JSON 对象"
                    doc = None
            except (ValueError, RecursionError) as exc:
                err = f"{key} live 不是合法 JSON（{exc}）"
                doc = None
        out["live"][key] = {
            "error": err, "doc": doc,
            "bytes": len(raw) if raw is not None else None,
            "sha256": sha256_bytes(raw) if raw is not None else None}
    return out


def baseline_damage(baseline):
    """基线损坏点名清单（空=完好）：error 缺键/非空、lines 形状坏、
    ids 形状坏不许造绿。非 dict 入参返回点名清单不抛（防御，CLI 已守卫）。"""
    if not isinstance(baseline, dict):
        return [f"baseline 不是对象（{type(baseline).__name__}）"]
    problems = []
    for section in ("state", "log", "outbox"):
        sec = baseline.get(section)
        if not isinstance(sec, dict):
            problems.append(f"baseline.{section} 不是对象")
            continue
        if "error" not in sec:
            problems.append(f"baseline.{section} 缺 error 键"
                            "（snapshot 恒写，缺键即手改/异源损坏）")
        elif sec.get("error") is not None:
            problems.append(f"baseline.{section}.error={sec.get('error')!r}"
                            " 非 null")
        if "lines" in sec:
            lines = sec["lines"]
            if not isinstance(lines, int) or isinstance(lines, bool) \
                    or lines < 0:
                problems.append(f"baseline.{section}.lines={lines!r} "
                                "不是非负整数（0.0/False 等不放过）")
        if sec.get("missing") is True and sec.get("lines") not in (0, None):
            problems.append(f"baseline.{section}.missing=true 但 lines="
                            f"{sec.get('lines')!r} 非零")
        if "bytes" in sec and sec["bytes"] is not None:
            nbytes = sec["bytes"]
            if not isinstance(nbytes, int) or isinstance(nbytes, bool) \
                    or nbytes < 0:
                problems.append(f"baseline.{section}.bytes={nbytes!r} "
                                "不是非负整数")
        if "sha256" in sec and sec["sha256"] is not None:
            sha = sec["sha256"]
            if not isinstance(sha, str) or len(sha) != 64 \
                    or any(c not in "0123456789abcdef" for c in sha):
                problems.append(f"baseline.{section}.sha256 不是 "
                                "64 位小写 hex")
        if "bad_lines" in sec:
            bad = sec["bad_lines"]
            if not isinstance(bad, list) or not all(
                    isinstance(b, dict)
                    and isinstance(b.get("line"), int)
                    and not isinstance(b.get("line"), bool)
                    and b.get("line", 0) >= 1
                    and isinstance(b.get("sha256"), str)
                    and len(b.get("sha256", "")) == 64
                    and all(c in "0123456789abcdef"
                            for c in b.get("sha256", ""))
                    for b in bad):
                problems.append(f"baseline.{section}.bad_lines 形状坏"
                                "（须行号>=1+64位hex hash 列表）")
            else:
                lines_seen = [b["line"] for b in bad]
                if len(lines_seen) != len(set(lines_seen)):
                    problems.append(f"baseline.{section}.bad_lines "
                                    "行号重复")
                if sec.get("missing") is True and bad:
                    problems.append(f"baseline.{section}.missing=true "
                                    "但 bad_lines 非空")
    outbox = baseline.get("outbox")
    if isinstance(outbox, dict):
        ids = outbox.get("ids")
        if not isinstance(ids, list) \
                or not all(isinstance(i, str) and i for i in ids):
            problems.append(f"baseline.outbox.ids={ids!r} 不是非空字符串"
                            "列表")
        else:
            if len(ids) != len(set(ids)):
                problems.append("baseline.outbox.ids 有重复")
            if outbox.get("missing") is True and ids:
                problems.append("baseline.outbox.missing=true 但 ids 非空")
            if "lines" in outbox:
                lines = outbox["lines"]
                if not isinstance(lines, int) or isinstance(lines, bool) \
                        or lines != len(ids):
                    problems.append(f"baseline.outbox.lines={lines!r} 与 "
                                    f"ids {len(ids)} 条不一致")
    return problems


def cmd_snapshot(args):
    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        print("用法错误：--now 不是合法 ISO 时间", file=sys.stderr)
        return 2
    paths = paths_of(args)
    ev = collect(paths)
    doc = {
        "schema": SCHEMA_BASELINE,
        "captured_at": now.astimezone(timezone.utc).isoformat(),
        "note": "只读基线；verify 前须 captured_at 早于当日窗口起点，"
                "窗口前可重跑 snapshot 刷新基线（只读不改生产）",
        "state": {"last_daily_date": (ev["state"]["doc"] or {}).get(
                      "last_daily_date"),
                  "sha256": ev["state"]["sha256"],
                  "error": ev["state"]["error"]},
        "log": {"lines": ev["log"]["lines"], "bytes": ev["log"]["bytes"],
                "sha256": ev["log"]["sha256"],
                "missing": ev["log"]["missing"],
                "bad_lines": ev["log"]["bad_lines"],
                "error": None if ev["log"]["missing"]
                else ev["log"]["error"]},
        "outbox": {"lines": ev["outbox"]["lines"],
                   "bytes": ev["outbox"]["bytes"],
                   "sha256": ev["outbox"]["sha256"],
                   "missing": ev["outbox"]["missing"],
                   "bad_lines": ev["outbox"]["bad_lines"],
                   "ids": [e.get("id") for e in ev["outbox"]["entries"]],
                   "error": None if ev["outbox"]["missing"]
                   else ev["outbox"]["error"]},
        "live_sha256": {k: v["sha256"] for k, v in ev["live"].items()},
    }
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return 0


def cmd_verify(args):
    tz = ZoneInfo(args.tz)
    try:
        target = datetime.strptime(args.date, "%Y-%m-%d").date()
        hh, mm = (int(x) for x in args.daily_at.split(":"))
        window = datetime.combine(target, dtime(hh, mm), tzinfo=tz)
    except (ValueError, KeyError) as exc:
        print(f"用法错误：--date/--daily-at/--tz 不合法（{exc}）",
              file=sys.stderr)
        return 2
    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        print("用法错误：--now 不是合法 ISO 时间", file=sys.stderr)
        return 2
    checks = []

    def check(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    if now < window:
        check("window_due", False,
              f"未到每日窗口 {window.isoformat()}，now={now.isoformat()}"
              "，不提前判通过/失败，等窗口后第一轮自然 tick 再验")
        print(json.dumps({"ok": False, "verdict": "not_due",
                          "date": args.date, "checks": checks},
                         ensure_ascii=False, indent=2))
        return 3
    check("window_due", True, f"已过窗口 {window.isoformat()}")

    baseline = None
    captured = None
    if args.baseline:
        raw, err, _missing = read_file(Path(args.baseline).expanduser())
        if raw is not None:
            try:
                baseline = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError) as exc:
                err = f"基线不是合法 JSON（{exc}）"
        if not isinstance(baseline, dict) \
                or baseline.get("schema") != SCHEMA_BASELINE:
            check("baseline", False,
                  f"基线不可用（{err or 'schema 不是 ' + SCHEMA_BASELINE}），"
                  "窗口前重跑 snapshot")
            baseline = None
        else:
            captured = parse_ts(baseline.get("captured_at"))
            damage = baseline_damage(baseline)
            check("baseline",
                  captured is not None and captured < window and not damage,
                  f"captured_at={baseline.get('captured_at')} 须早于窗口"
                  f" {window.isoformat()}"
                  + (f"；基线损坏：{'；'.join(damage)}，窗口前重跑 "
                     "snapshot" if damage else ""))
            if damage:
                baseline = None  # 损坏基线不参与 delta 对账，不凭空称恰新增
    else:
        check("baseline", False,
              "未给 --baseline：无法证明「恰新增一张」，窗口前先跑 "
              "snapshot 落基线再 verify")

    ev = collect(paths_of(args))
    state = ev["state"]["doc"] or {}
    first = state.get("daily_first_attempt") or {}
    first_at = parse_ts(first.get("at"))
    delivered_at_state = parse_ts(state.get("last_daily_delivered_at"))
    check("state_last_daily_date",
          ev["state"]["error"] is None
          and state.get("last_daily_date") == args.date,
          f"last_daily_date={state.get('last_daily_date')!r} 期望 "
          f"{args.date!r}" + (f"；{ev['state']['error']}"
                              if ev["state"]["error"] else ""))
    check("state_first_attempt",
          first.get("date") == args.date and first_at is not None
          and first_at >= window,
          f"daily_first_attempt={first!r} 须当日且不早于窗口")
    check("state_delivered_at",
          delivered_at_state is not None and first_at is not None
          and delivered_at_state >= first_at,
          f"last_daily_delivered_at="
          f"{state.get('last_daily_delivered_at')!r}")

    # log：当日 daily_ran 行全查 caller，窗口后须有成功行；坏行按
    # 相邻好行区间归属（相关区间=目标日，审查修复3）
    day_lo = datetime.combine(target, dtime(0, 0), tzinfo=tz)
    day_hi = day_lo + timedelta(days=1)
    log_timed = [(ln, parse_ts(e.get("at")))
                 for ln, e in ev["log"]["rows"]]
    base_log = (baseline or {}).get("log") or {}
    log_suspect, log_outside, log_vanished = bad_line_attribution(
        log_timed, ev["log"]["bad_lines"], day_lo, day_hi,
        base_log.get("bad_lines") or [], captured)
    # log 基线前缀：append-only 台账，基线 bytes 前缀 hash 须不变
    prefix_bad = None
    if baseline is not None and base_log.get("missing") is not True \
            and isinstance(base_log.get("bytes"), int) \
            and isinstance(base_log.get("sha256"), str):
        cur_raw = ev["log"]["raw"] or b""
        if len(cur_raw) < base_log["bytes"] or sha256_bytes(
                cur_raw[:base_log["bytes"]]) != base_log["sha256"]:
            prefix_bad = (f"log 基线前缀不符（基线 {base_log['bytes']} "
                          f"字节 sha256={base_log['sha256'][:12]}…，现文件 "
                          f"{len(cur_raw)} 字节），append-only 台账被"
                          "改写/截断，fail-closed")
    day_rows = []
    bad_at_daily = []  # at 不可解析的 daily_ran 行：同按区间归属
    for (ln, e), (_ln2, at) in zip(ev["log"]["rows"], log_timed):
        if at is None:
            if e.get("daily_ran"):
                bad_at_daily.append((ln, e.get("at"), e.get("caller")))
        elif at.astimezone(tz).date() == target:
            day_rows.append((at, e))
    # 坏 at 行自身时刻未知：以相邻好行区间判（不含自身），全在目标
    # 日外明标不降级，无法排除属目标日 fail（刑部条件2 不放松尾行）
    bad_at_suspect, bad_at_outside = [], []
    for ln, raw_at, caller in bad_at_daily:
        pseudo = [{"line": ln, "sha256": ""}]
        rows_wo = [(l2, at2) for l2, at2 in log_timed if l2 != ln]
        s, o, _v = bad_line_attribution(rows_wo, pseudo, day_lo, day_hi)
        (bad_at_suspect if s else bad_at_outside).append(
            (ln, raw_at, caller))
    daily_rows = [(at, e) for at, e in day_rows if e.get("daily_ran")]
    bad_caller = [(at.isoformat(), e.get("caller"))
                  for at, e in daily_rows
                  if e.get("caller") != "watchdog-cron"]
    log_bad_detail = bad_line_detail("log", log_suspect, log_outside,
                                     log_vanished)
    check("log_daily_caller",
          ev["log"]["error"] is None and bool(daily_rows) and not bad_caller
          and not bad_at_suspect and not log_suspect
          and not log_vanished and prefix_bad is None,
          f"当日 daily_ran 行 {len(daily_rows)} 行，首行 "
          f"{daily_rows[0][0].isoformat() if daily_rows else '无'} "
          f"caller={daily_rows[0][1].get('caller') if daily_rows else None!r}"
          + (f"；非 watchdog-cron 行 {bad_caller}（手动补跑不算定时证据）"
             if bad_caller else "")
          + (f"；at 不可解析的 daily_ran 行 {len(bad_at_suspect)} 行"
             f"（行号/at/caller {bad_at_suspect}，无法排除属目标日，"
             "坏时间戳不许藏匿手动行）" if bad_at_suspect else "")
          + (f"；at 不可解析的 daily_ran 历史行 {len(bad_at_outside)} 行"
             f"（行号/at/caller {bad_at_outside}，相邻区间全在目标日外，"
             "明标不降级）" if bad_at_outside else "")
          + (f"；{log_bad_detail}" if log_bad_detail else "")
          + (f"；{prefix_bad}" if prefix_bad else "")
          + (f"；{ev['log']['error']}" if ev["log"]["error"] else ""))
    window_ok = [(at, e) for at, e in daily_rows
                 if at >= window and e.get("ok") is True
                 and e.get("caller") == "watchdog-cron"]
    check("log_window_success", bool(window_ok),
          "窗口后首个 daily_ran 成功行 "
          + (window_ok[0][0].isoformat() if window_ok else "无")
          + f"；当日 ok=false 行 "
            f"{sum(1 for _, e in day_rows if e.get('ok') is False)} 行"
            "（失败轮留痕、重试成功不误判）")

    # outbox：每日卡以 first_attempt 时刻锚定，恰一张且已投递
    entries = ev["outbox"]["entries"]
    ids = [e.get("id") for e in entries]
    # outbox 坏行归属：相关区间=[窗口,∞)，基线已存坏行 captured<窗口
    # 为上界故历史坏行不毒化；窗后坏行无法排除是额外卡 fail-closed
    outbox_timed = [(ln, parse_ts(e.get("created_at")))
                    for ln, e in ev["outbox"]["rows"]]
    base_outbox = (baseline or {}).get("outbox") or {}
    ob_suspect, ob_outside, ob_vanished = bad_line_attribution(
        outbox_timed, ev["outbox"]["bad_lines"], window, None,
        base_outbox.get("bad_lines") or [], captured)
    ob_bad_detail = bad_line_detail("outbox", ob_suspect, ob_outside,
                                    ob_vanished)
    check("outbox_parse",
          ev["outbox"]["error"] is None and len(ids) == len(set(ids))
          and not ob_suspect and not ob_vanished,
          f"outbox {len(entries)} 行，id 重复 "
          f"{len(ids) - len(set(ids))} 个"
          + (f"；{ob_bad_detail}" if ob_bad_detail else "")
          + (f"；{ev['outbox']['error']}" if ev["outbox"]["error"] else ""))
    daily_cards = [e for e in entries
                   if first_at is not None
                   and parse_ts(e.get("created_at")) == first_at]
    card = daily_cards[0] if len(daily_cards) == 1 else None
    check("outbox_daily_card_exactly_one", card is not None,
          f"created_at==daily_first_attempt.at 的卡 {len(daily_cards)} 张"
          + (f"，id={card.get('id')}" if card else ""))
    if card is not None:
        card_delivered_at = parse_ts(card.get("delivered_at"))
        check("outbox_daily_delivered",
              card.get("delivered") is True
              and card.get("delivery_status") == "delivered"
              and card_delivered_at is not None
              and card_delivered_at >= first_at
              and bool(card.get("delivery_evidence_hash")),
              f"delivered={card.get('delivered')!r} "
              f"delivery_status={card.get('delivery_status')!r} "
              f"delivered_at={card.get('delivered_at')!r}；未投递即失败"
              "保持未投递，本校验器只读不标送达")
    if baseline is not None:
        base_ids = list((baseline.get("outbox") or {}).get("ids") or [])
        vanished = [i for i in base_ids if i not in ids]
        new_entries = [e for e in entries if e.get("id") not in base_ids]
        new_after = [e for e in new_entries
                     if (parse_ts(e.get("created_at")) or window) >= window]
        intervening = [e.get("id") for e in new_entries
                       if e not in new_after]
        check("outbox_baseline_delta",
              not vanished and card is not None
              and [e.get("id") for e in new_after] == [card.get("id")],
              f"基线 {len(base_ids)} 张→现 {len(entries)} 张；窗口后新增 "
              f"{[e.get('id') for e in new_after]}（须恰每日卡一张）；"
              f"窗口前 intervening 新增 {intervening}（immediate 升级卡"
              f"明标，不冒充每日卡）；基线卡消失 {vanished}")

    # live 三处 sha 一致 + 与每日卡证据 hash 对账
    shas = {k: v["sha256"] for k, v in ev["live"].items()}
    live_errors = {k: v["error"] for k, v in ev["live"].items()
                   if v["error"] is not None}
    live_ok = len(set(shas.values())) == 1 and None not in shas.values() \
        and not live_errors
    check("live_three_sha_equal", live_ok,
          f"三处 sha256={shas}"
          + (f"；live 损坏 {live_errors}（三处同坏 sha 一致也不算通过，"
             "superseded 不豁免损坏）" if live_errors else ""))
    live_doc = ev["live"]["live_backend"]["doc"] or {}
    live_ids = (live_doc.get("delivery") or {}).get("outbox_ids")
    evidence = card.get("delivery_evidence_hash") if card else None
    superseded = not (card and isinstance(live_ids, list)
                      and card.get("id") in live_ids
                      and shas.get("live_backend") == evidence)
    check("live_matches_daily_card",
          not live_errors
          and ((not superseded) or args.allow_live_superseded),
          f"live outbox_ids={live_ids!r}，每日卡 id="
          f"{card.get('id') if card else None!r}，证据 hash 与 live sha "
          f"{'一致' if shas.get('live_backend') == evidence else '不一致'}"
          + (f"；live 损坏 {live_errors}，superseded 只豁免 ids/证据 "
             "hash 不一致、不豁免损坏" if live_errors else
             "；live 已被其后发布覆盖（明标放行）"
             if superseded and args.allow_live_superseded else
             "；不一致且未放行 superseded 即 fail，窗口后尽快验可避开"))

    ok = all(c["ok"] for c in checks)
    print(json.dumps({
        "ok": ok, "verdict": "pass" if ok else "fail",
        "date": args.date, "window": window.isoformat(),
        "daily_card_id": card.get("id") if card else None,
        "checks": checks,
        "note": "只读校验，未跑 tick/daily、未改 state/log/outbox/cron；"
                "delivered≠用户已看到，空间入口另验",
    }, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def build_parser():
    parser = argparse.ArgumentParser(
        description="每日汇总卡只读校验器（snapshot 基线 / verify 对账，"
                    "永不写生产、永不跑 tick）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn, help_text in (
            ("snapshot", cmd_snapshot, "只读采集基线 JSON 到 stdout"),
            ("verify", cmd_verify, "窗口后对账当日每日卡")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--now", help="当前时间 ISO（可测）")
        p.add_argument("--data-dir", help="backend/data 目录（默认仓库内）")
        p.add_argument("--state", help="alarm-schedule-state.json 路径")
        p.add_argument("--log", help="alarm-schedule-log.jsonl 路径")
        p.add_argument("--outbox", help="alarm-outbox.jsonl 路径")
        p.add_argument("--public-dir", help="public 根（默认仓库 public）")
        p.add_argument("--dist-dir", help="dist 根（默认仓库 dist）")
        if name == "verify":
            p.add_argument("--date", required=True,
                           help="目标日期 YYYY-MM-DD（本地时区）")
            p.add_argument("--baseline", help="snapshot 基线 JSON 路径")
            p.add_argument("--daily-at", default="09:05",
                           help="每日窗口起点 HH:MM（默认 09:05）")
            p.add_argument("--tz", default="Asia/Shanghai",
                           help="窗口时区（默认 Asia/Shanghai）")
            p.add_argument("--allow-live-superseded", action="store_true",
                           help="live 已被其后一轮发布覆盖时明标放行"
                                "（三处 sha 一致仍必查）")
        p.set_defaults(fn=fn)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        ZoneInfo(getattr(args, "tz", "Asia/Shanghai"))
    except KeyError as exc:
        print(f"用法错误：--tz 不合法（{exc}）", file=sys.stderr)
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
