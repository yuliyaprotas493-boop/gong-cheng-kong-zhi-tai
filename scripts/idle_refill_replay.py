#!/usr/bin/env python3
"""idle_refill_replay.py — 空闲补派影子日志只读回放核对（2026-12-20）。

闭空闲补派2残余「would_dispatch 回放核对未做」：逐行回放
backend/data/idle-refill-shadow.jsonl，只核日志自身一致性，
不重跑 refill_plan、不读账本、不写任何文件、不真派发。
日志与真派发是否对上仍靠人工/验收对照，本程序不冒充。

逐行核（坏行点名行号+原因，不崩、后续行照核）：
  schema=idle-refill-shadow/v1、必备字段齐且类型对（bool 不冒充
  int、缺字段不默认通过）；idle_stuck ⟺ gap>0 且
  recommend_count>0；idle_stuck 时 would_dispatch 条数=
  recommend_count 且 id 非空唯一、逐条 id/负责席/审查席/下一动作
  齐，非 idle_stuck 时 would_dispatch 必空（assess 语义：gap=0
  而 recommend>0 时 would 本就为空，不按条数=recommend 误报）；
  shadow_only=not live_allowed，shadow_only 时 dispatch_list
  必空；mode=shadow 时 live_allowed 必假、acceptance 必 None；
  live_allowed 须 mode=live 且 acceptance 为对象、ok=true、
  conclusion=pass、sha256 为 64 位十六进制，live 被挡
  （mode=live 且未放行）须 live_blocked 非空且 acceptance
  ok=false；live 放行且 idle_stuck 时 dispatch_list 与
  would_dispatch 同 id 同序且逐条带 claim→dispatch-prepare
  入口，放行无卡死时 dispatch_list 必空；落盘行
  logged=true/deduped=false（append_log 真实副本口径）；
  fingerprint 16 位十六进制且按行内字段复算一致（迁移截止
  双口径：新指纹含 recommend_count、旧指纹不含；按行 at 判——
  截止时刻（补派4 落地 2026-12-20T02:12:00+08:00）前存量行
  双认不误报，at>=截止只认新口径，旧指纹行（含 recommend_count
  篡改靠旧口径蒙混、生产者回归旧口径）点名；at 无时区/不可
  解析不享旧口径（fail-closed）；两预检参
  review_capacity/daily_spawn_limit 同在或同缺——同缺为补派2
  返工前旧行口径，复算不带两参；只缺一参即不一致点名）；
  相邻记录指纹不重复（去重生效证据，非相邻复发同指纹允许）；
  at 可解析，时刻倒退只警告不判坏（--now 手工跑可 legit
  乱序）。未知附加字段放行（向前兼容）。

用法：
  python3 scripts/idle_refill_replay.py [--log 路径] [--json]
退出码：0 全行一致；1 有不一致/坏行/空日志（无记录不假绿）；
2 用法错误/日志读不了（不存在、是目录、无权限）。
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_LOG = REPO / "backend" / "data" / "idle-refill-shadow.jsonl"
SCHEMA = "idle-refill-shadow/v1"
HEX16 = re.compile(r"^[0-9a-f]{16}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REQUIRED = ("schema", "at", "mode", "live_allowed", "shadow_only",
            "idle_stuck", "target_running", "running_count", "gap",
            "recommend_count", "would_dispatch", "dispatch_list",
            "live_blocked", "acceptance", "suspected_stuck_members",
            "suspected_stuck_note", "fingerprint", "deduped",
            "logged", "note")
# 指纹迁移截止（空闲补派4 刑部 conditional 唯一条件返工，二选一
# 选按行 at 设截止）：2026-12-20T02:12+08:00 为补派4 施工交卷
# 时点（assess 指纹加 recommend_count 自此落地，生产 02:20 新行
# 已是新指纹实证），取整分。截止前存量行（生产 00:21/00:52 两
# 行旧指纹）双认不误报；at>=截止只认新口径，旧口径不再永久
# 有效——截止后旧指纹行 recommend_count 漂移/生产者回归旧口径
# 回放必点名。截止取落地时点而非返工时点，不延长盲区窗口。
FINGERPRINT_MIGRATION_CUTOFF = datetime(
    2026, 12, 20, 2, 12, 0,
    tzinfo=timezone(timedelta(hours=8)))


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _parse_at(v):
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return datetime.fromisoformat(v.strip())
    except ValueError:
        return None


def recompute_fingerprint(row, include_recommend_count=True):
    """按 idle_refill_shadow.assess 同公式用行内字段复算指纹。
    include_recommend_count=True 为补派4 新口径（默认）；
    False 为补派4 前旧口径，仅供存量行兼容复算。
    两预检参同缺=旧行口径不带两参；只缺一参返回 None（不一致）。"""
    has_rc = "review_capacity" in row
    has_dl = "daily_spawn_limit" in row
    if has_rc != has_dl:
        return None
    acc = row.get("acceptance")
    src = {
        "target": row.get("target_running"), "gap": row.get("gap"),
        "running": row.get("running_count"),
        "recommend": row.get("would_dispatch"), "mode": row.get("mode"),
        "idle_stuck": row.get("idle_stuck"),
        "live_allowed": row.get("live_allowed"),
        "live_blocked": row.get("live_blocked"),
        "acceptance_sha256": acc.get("sha256")
        if isinstance(acc, dict) else None,
        "stuck": sorted(str(m.get("member_id"))
                        for m in row.get("suspected_stuck_members") or []
                        if isinstance(m, dict)),
    }
    if include_recommend_count:
        src["recommend_count"] = row.get("recommend_count")
    if has_rc:
        src["review_capacity"] = row.get("review_capacity")
        src["daily_spawn_limit"] = row.get("daily_spawn_limit")
    return hashlib.sha256(json.dumps(
        src, ensure_ascii=False, sort_keys=True,
    ).encode("utf-8")).hexdigest()[:16]


def legacy_fingerprint_allowed(row):
    """行 at 是否在迁移截止前（享旧口径双认）。at 须带时区且
    严格早于截止；at==截止、截止后、无时区、不可解析一律
    False（fail-closed，旧口径不靠含糊时刻蒙混）。"""
    at = _parse_at(row.get("at"))
    return at is not None and at.tzinfo is not None \
        and at < FINGERPRINT_MIGRATION_CUTOFF


def acceptable_fingerprints(row):
    """行内指纹可接受集；参数对不一致返回 None。截止前存量行
    新/旧双认（不误报旧指纹存量），截止后只认新口径（含
    recommend_count），旧指纹行点名 fingerprint_recompute。"""
    new = recompute_fingerprint(row, include_recommend_count=True)
    if new is None:
        return None
    if legacy_fingerprint_allowed(row):
        return {new, recompute_fingerprint(
            row, include_recommend_count=False)}
    return {new}


def check_row(row, lineno):
    """单行一致性核，返回 [(code, detail), ...]，不抛异常。"""
    bad = []

    def flag(code, detail):
        bad.append((code, detail))

    missing = [f for f in REQUIRED if f not in row]
    if missing:
        flag("missing_fields", f"缺必备字段 {'、'.join(missing)}")
    if row.get("schema") != SCHEMA:
        flag("schema", f"schema={row.get('schema')!r} ≠ {SCHEMA}")
    if _parse_at(row.get("at")) is None:
        flag("at", f"at={row.get('at')!r} 非 ISO 时刻")
    mode = row.get("mode")
    if mode not in ("shadow", "live"):
        flag("mode", f"mode={mode!r} 非 shadow/live")
    for f in ("live_allowed", "shadow_only", "idle_stuck",
              "logged", "deduped"):
        if not isinstance(row.get(f), bool):
            flag("field_type", f"{f}={row.get(f)!r} 非 bool")
    for f in ("target_running", "running_count", "gap",
              "recommend_count"):
        if not _is_int(row.get(f)) or row[f] < 0:
            flag("field_type", f"{f}={row.get(f)!r} 非非负整数")
    for f in ("review_capacity", "daily_spawn_limit"):
        if f in row and (not _is_int(row[f]) or row[f] < 0):
            flag("field_type", f"{f}={row[f]!r} 非非负整数")
    if ("review_capacity" in row) != ("daily_spawn_limit" in row):
        flag("params_pair", "review_capacity/daily_spawn_limit 只缺一参")
    for f in ("live_blocked", "suspected_stuck_note", "note"):
        if not isinstance(row.get(f), str):
            flag("field_type", f"{f} 非字符串")
    would = row.get("would_dispatch")
    dispatch = row.get("dispatch_list")
    stuck_members = row.get("suspected_stuck_members")
    if not isinstance(would, list):
        flag("field_type", "would_dispatch 非 list")
        would = []
    if not isinstance(dispatch, list):
        flag("field_type", "dispatch_list 非 list")
        dispatch = []
    if not isinstance(stuck_members, list) or any(
            not isinstance(m, dict) or not m.get("member_id")
            for m in stuck_members if isinstance(stuck_members, list)):
        flag("field_type", "suspected_stuck_members 非成员对象 list")

    live_allowed = row.get("live_allowed") is True
    shadow_only = row.get("shadow_only") is True
    idle_stuck = row.get("idle_stuck") is True
    if isinstance(row.get("live_allowed"), bool) and \
            isinstance(row.get("shadow_only"), bool) and \
            shadow_only == live_allowed:
        flag("shadow_only", "shadow_only 须 = not live_allowed")
    if mode == "shadow":
        if live_allowed:
            flag("shadow_live", "mode=shadow 却 live_allowed=true")
        if row.get("acceptance") is not None:
            flag("shadow_acceptance", "mode=shadow 却带 acceptance")
        if row.get("live_blocked"):
            flag("shadow_blocked", "mode=shadow 却带 live_blocked")
    if shadow_only and dispatch:
        flag("shadow_dispatch",
             f"shadow_only 却 dispatch_list {len(dispatch)} 条非空")

    gap, rec = row.get("gap"), row.get("recommend_count")
    if _is_int(gap) and _is_int(rec) and \
            isinstance(row.get("idle_stuck"), bool):
        expect = gap > 0 and rec > 0
        if idle_stuck != expect:
            flag("idle_stuck",
                 f"idle_stuck={idle_stuck} 与 gap={gap}/"
                 f"recommend_count={rec} 不一致（须 gap>0 且推荐>0）")
    if idle_stuck:
        if _is_int(rec) and len(would) != rec:
            flag("would_count",
                 f"would_dispatch {len(would)} 条 ≠ "
                 f"recommend_count={rec}")
    elif would:
        flag("would_not_stuck",
             f"非 idle_stuck 却 would_dispatch {len(would)} 条非空")
    ids = []
    for i, w in enumerate(would):
        if not isinstance(w, dict):
            flag("would_entry", f"would_dispatch[{i}] 非对象")
            continue
        for f in ("id", "负责席", "审查席", "下一动作"):
            if not isinstance(w.get(f), str):
                flag("would_entry", f"would_dispatch[{i}].{f} 非字符串")
        if not (w.get("id") or "").strip():
            flag("would_id", f"would_dispatch[{i}].id 空")
        if not (w.get("负责席") or "").strip() or \
                not (w.get("下一动作") or "").strip():
            flag("would_entry",
                 f"would_dispatch[{i}] 负责席/下一动作空")
        ids.append(w.get("id"))
    if len(ids) != len(set(ids)):
        flag("would_id_dup", f"would_dispatch id 重复：{ids}")

    acc = row.get("acceptance")
    if live_allowed:
        if mode != "live":
            flag("live_mode", "live_allowed 却 mode 非 live")
        if not isinstance(acc, dict):
            flag("live_acceptance", "live_allowed 却无 acceptance 对象")
        else:
            if acc.get("ok") is not True:
                flag("live_acceptance", "live_allowed 却 acceptance.ok≠true")
            if str(acc.get("conclusion") or "").strip().lower() != "pass":
                flag("live_acceptance",
                     f"live_allowed 却 acceptance.conclusion="
                     f"{acc.get('conclusion')!r} 非 pass")
            if not HEX64.match(str(acc.get("sha256") or "")):
                flag("live_acceptance",
                     "live_allowed 却 acceptance.sha256 非 64 位十六进制")
        if row.get("live_blocked"):
            flag("live_blocked", "live_allowed 却带 live_blocked")
        if idle_stuck:
            dids = [d.get("id") if isinstance(d, dict) else None
                    for d in dispatch]
            if dids != ids:
                flag("dispatch_ids",
                     f"dispatch_list id {dids} 与 would_dispatch {ids} "
                     "不同序/不同集")
            for i, d in enumerate(dispatch):
                if not isinstance(d, dict) or \
                        "claim→dispatch-prepare" not in \
                        str(d.get("派发入口") or ""):
                    flag("dispatch_entry",
                         f"dispatch_list[{i}] 缺 claim→dispatch-prepare 入口")
        elif dispatch:
            flag("dispatch_not_stuck",
                 "live 放行无卡死却 dispatch_list 非空")
    elif mode == "live":
        if not (row.get("live_blocked") or "").strip():
            flag("live_blocked_missing",
                 "mode=live 未放行却 live_blocked 空，未明标被挡原因")
        if not isinstance(acc, dict) or acc.get("ok") is not False:
            flag("live_acceptance",
                 "mode=live 未放行却 acceptance 非 ok=false 对象")
        if dispatch:
            flag("live_blocked_dispatch",
                 "live 被挡却 dispatch_list 非空")

    if row.get("logged") is not True or row.get("deduped") is not False:
        flag("logged",
             f"落盘行须 logged=true/deduped=false，实 "
             f"logged={row.get('logged')!r}/deduped={row.get('deduped')!r}")
    fp = row.get("fingerprint")
    if not isinstance(fp, str) or not HEX16.match(fp):
        flag("fingerprint", f"fingerprint={fp!r} 非 16 位十六进制")
    else:
        acceptable = acceptable_fingerprints(row)
        if acceptable is not None and fp not in acceptable:
            scope = "截止前新/旧双口径" \
                if legacy_fingerprint_allowed(row) else \
                "截止后只认新口径（含 recommend_count）"
            flag("fingerprint_recompute",
                 f"指纹复算 {sorted(acceptable)} ≠ 行内 {fp}"
                 f"（迁移截止 "
                 f"{FINGERPRINT_MIGRATION_CUTOFF.isoformat()}，"
                 f"{scope}），疑手改/字段漂移/生产者回归旧口径")
    return bad


def verify_bytes(raw):
    """回放核整份日志字节，返回报告 dict，不抛异常、不写文件。"""
    violations, warnings = [], []
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()  # 文件尾换行非空行
    rows = bad_lines = idle_rows = would_total = live_rows = 0
    prev_fp, prev_lineno, prev_at = None, None, None
    for lineno, blob in enumerate(lines, 1):
        if not blob.strip():
            violations.append({"line": lineno, "code": "blank_line",
                               "detail": "空行（append 日志不应有空行）"})
            bad_lines += 1
            continue
        try:
            text = blob.decode("utf-8")  # strict，坏字节点名不洗
        except UnicodeDecodeError as e:
            violations.append({"line": lineno, "code": "bad_utf8",
                               "detail": f"非 UTF-8 字节：{e}"})
            bad_lines += 1
            continue
        try:
            row = json.loads(text)
        except (ValueError, RecursionError) as e:
            violations.append({"line": lineno, "code": "bad_json",
                               "detail": f"JSON 解析失败：{e}"})
            bad_lines += 1
            continue
        if not isinstance(row, dict):
            violations.append({"line": lineno, "code": "not_object",
                               "detail": f"行非 JSON 对象：{type(row).__name__}"})
            bad_lines += 1
            continue
        rows += 1
        for code, detail in check_row(row, lineno):
            violations.append({"line": lineno, "code": code,
                               "detail": detail})
        if row.get("idle_stuck") is True:
            idle_rows += 1
            if isinstance(row.get("would_dispatch"), list):
                would_total += len(row["would_dispatch"])
        if row.get("live_allowed") is True:
            live_rows += 1
        fp = row.get("fingerprint")
        if isinstance(fp, str) and fp == prev_fp:
            violations.append({
                "line": lineno, "code": "adjacent_fingerprint_dup",
                "detail": f"与上一条（第{prev_lineno}行）同指纹 {fp}，"
                          "去重未生效/重复落盘"})
        if isinstance(fp, str):
            prev_fp, prev_lineno = fp, lineno
        at = _parse_at(row.get("at"))
        if at is not None and prev_at is not None:
            try:
                if at < prev_at:
                    warnings.append({
                        "line": lineno, "code": "at_out_of_order",
                        "detail": f"at={row.get('at')} 早于上一条，"
                                  "手工 --now 跑可乱序，仅警告"})
            except TypeError:
                warnings.append({
                    "line": lineno, "code": "at_tz_mix",
                    "detail": "at 时区口径与上一条不一致，仅警告"})
        if at is not None:
            prev_at = at
    if rows == 0 and bad_lines == 0:
        violations.append({"line": 0, "code": "empty_log",
                           "detail": "日志无记录，无证据不假绿"})
    return {
        "schema": "idle-refill-replay/v1",
        "fingerprint_migration_cutoff":
            FINGERPRINT_MIGRATION_CUTOFF.isoformat(),
        "ok": not violations,
        "rows": rows, "bad_lines": bad_lines,
        "idle_stuck_rows": idle_rows, "would_dispatch_total": would_total,
        "live_allowed_rows": live_rows,
        "violations": violations, "warnings": warnings,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="空闲补派影子日志只读回放核对（不写文件不派发）")
    ap.add_argument("--log", default=str(DEFAULT_LOG),
                    help="影子日志路径（默认 backend/data/"
                         "idle-refill-shadow.jsonl）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    p = Path(args.log).expanduser()
    try:
        raw = p.read_bytes()
    except OSError as e:
        print(f"影子日志读不了：{p}（{type(e).__name__}: {e}）",
              file=sys.stderr)
        return 2
    report = verify_bytes(raw)
    report["log"] = str(p)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"空闲补派回放核对 {p}：记录 {report['rows']} 行、"
              f"坏行 {report['bad_lines']}、idle_stuck "
              f"{report['idle_stuck_rows']} 行、would_dispatch 合计 "
              f"{report['would_dispatch_total']} 条、live 放行 "
              f"{report['live_allowed_rows']} 行")
        for v in report["violations"]:
            where = f"第{v['line']}行" if v["line"] else "整份日志"
            print(f"  ✗ {where} [{v['code']}] {v['detail']}")
        for w in report["warnings"]:
            print(f"  · 第{w['line']}行 [{w['code']}] {w['detail']}")
        print("回放核对通过：逐行一致（只核日志自洽，"
              "与真派发对照仍靠验收）" if report["ok"] else
              f"回放核对不通过：{len(report['violations'])} 项不一致")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
