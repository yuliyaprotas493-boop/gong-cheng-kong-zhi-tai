#!/usr/bin/env python3
"""ensure 持续看护（零模型、只读）。

判定最近若干个 cron 定时轮（每 15 分钟，锚点 …:01:52/:16:52/:31:52/:46:52 CST）
在 ensure-loops.jsonl 中是否恰好新增 1 行 mode=ensure、at 对齐锚点窗口。
trigger=event-wake 的事件触发行不计入恰+1（2026-12-20 深夜分片B：
daemon 秒级触发 ensure 是设计行为，不是 cron 重复；但事件行在窗口内
>10 判风暴报警，防自触发失控被分口径掩盖）。无 trigger 的历史行与
manual/cron 行照旧计数——cron 断行仍会被抓，不因事件行存在而漏报。
断行/跳步/重复/未对齐时输出报警结论与处置路；不写任何文件、不改 cron。

退出码：0=正常或尚在宽限窗内待判定；1=报警；2=入参/读文件错误。
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))
DEFAULT_JSONL = Path(__file__).resolve().parent.parent / "backend/data/ensure-loops.jsonl"
REMEDY = (
    "处置路：先核 cron.runs 该轮是否 succeeded 且摘要是否称 already-running（跳步特征）；"
    "确认跳步/断行后走 cron.update 加固第1步表述——第1步 ensure 单命令不可跳过、"
    "不得以 watchdog ensure already-running 代替、执行后须核 ensure-loops.jsonl 恰+1 再继续；"
    "加固后等下一真轮复核恰+1，未复核前不报持续可靠。不手动补跑 ensure 冒充真轮行。"
)


def parse_at(s):
    if not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def anchors_before(now, count):
    """now 之前（含）最近 count 个锚点，升序。锚点 CST 分钟 1/16/31/46、秒 52。"""
    local = now.astimezone(CST)
    base = local.replace(second=52, microsecond=0)
    # 向下对齐到分钟 ≡1 (mod 15)
    base -= timedelta(minutes=(base.minute - 1) % 15)
    if base > local:
        base -= timedelta(minutes=15)
    return [(base - timedelta(minutes=15 * i)).astimezone(timezone.utc)
            for i in range(count - 1, -1, -1)]


def evaluate(lines, now, anchor_count=4, before_sec=60, after_sec=300):
    rows, bad = [], 0
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            bad += 1
            continue
        at = parse_at(obj.get("at"))
        if at is not None:
            rows.append((at, obj))
    rows.sort(key=lambda r: r[0])
    checks, alarms = [], []
    for anchor in anchors_before(now, anchor_count):
        lo, hi = anchor - timedelta(seconds=before_sec), anchor + timedelta(seconds=after_sec)
        hit = [(at, o) for at, o in rows
               if lo <= at <= hi and o.get("mode") == "ensure"
               and o.get("trigger") != "event-wake"]
        wake_hit = [(at, o) for at, o in rows
                    if lo <= at <= hi and o.get("mode") == "ensure"
                    and o.get("trigger") == "event-wake"]
        deadline_passed = now > hi
        entry = {
            "anchor_cst": anchor.astimezone(CST).isoformat(),
            "window_cst": [lo.astimezone(CST).isoformat(), hi.astimezone(CST).isoformat()],
            "ensure_lines_in_window": len(hit),
            "ats": [at.astimezone(CST).isoformat() for at, _ in hit],
            "offset_sec": [round((at - anchor).total_seconds(), 1) for at, _ in hit],
            "event_wake_lines_in_window": len(wake_hit),
        }
        if len(wake_hit) > 10:  # 冷却60s下窗口6min至多~6行,>10=风暴/自触发
            entry["verdict"] = "alarm:event-wake行风暴(>10/窗口)"
            alarms.append(entry)
            checks.append(entry)
            continue
        if len(hit) == 1 and hit[0][1].get("ok") is True:
            entry["verdict"] = "ok恰+1"
        elif len(hit) == 1:
            entry["verdict"] = "alarm:恰+1但ok非true"
            alarms.append(entry)
        elif len(hit) > 1:
            entry["verdict"] = "alarm:窗口内多于1行(重复/手动混入),非恰+1"
            alarms.append(entry)
        elif deadline_passed:
            entry["verdict"] = "alarm:断行/跳步(宽限窗已过,窗口内0行)"
            alarms.append(entry)
        else:
            entry["verdict"] = "pending:尚在宽限窗内,待判定"
        checks.append(entry)
    last = rows[-1] if rows else None
    return {
        "schema": "ensure-watch/v1",
        "checked_at_cst": now.astimezone(CST).isoformat(),
        "total_lines": len(lines),
        "unparseable_lines": bad,
        "last_at_cst": last[0].astimezone(CST).isoformat() if last else None,
        "last_mode": last[1].get("mode") if last else None,
        "anchors": checks,
        "alarm": bool(alarms),
        "verdict": ("报警:ensure断行/跳步或非恰+1,见anchors" if alarms
                    else "正常:已判定锚点均恰+1(pending轮待宽限窗后复查)"),
        "remedy": REMEDY if alarms else None,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jsonl", default=str(DEFAULT_JSONL))
    ap.add_argument("--anchors", type=int, default=2,
                    help="回看锚点数(默认2=上一轮+最近轮;历史跳步会随回看窗报警,巡检勿放大)")
    ap.add_argument("--before-sec", type=int, default=60)
    ap.add_argument("--after-sec", type=int, default=300,
                    help="锚点后宽限秒数,过此仍0行判断行(默认300)")
    ap.add_argument("--now", help="判定时刻 ISO(默认当前时间;自测用)")
    args = ap.parse_args(argv)
    now = parse_at(args.now) if args.now else datetime.now(timezone.utc)
    if now is None or args.anchors < 1:
        print(json.dumps({"alarm": True, "verdict": "入参错误"}, ensure_ascii=False))
        return 2
    try:
        lines = Path(args.jsonl).read_text(encoding="utf-8").splitlines()
    except OSError as e:
        print(json.dumps({"alarm": True, "verdict": f"读不到jsonl:{e}",
                          "remedy": REMEDY}, ensure_ascii=False))
        return 2
    out = evaluate(lines, now, args.anchors, args.before_sec, args.after_sec)
    out["jsonl"] = args.jsonl
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if out["alarm"] else 0


if __name__ == "__main__":
    sys.exit(main())
