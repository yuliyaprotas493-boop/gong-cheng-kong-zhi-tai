#!/usr/bin/env python3
"""指南落地23：quota-history 写侧登记。

把 backend/data/quota-live.json 当前快照 append 到同目录
quota-history.jsonl 一行，供 guide_metrics.py 额度列起止双读数
读侧（指南落地22）使用。只登记当前真读数，不回填假历史。

口径与读侧对齐：
- 顶层须为对象、fetched_at 可解析 ISO、providers 为 list，
  否则拒绝写入 exit 2 明标原因，绝不写半行。
- provider 条目逐条校验：dict、provider strip 后非空字符串、
  ok 为 bool、lanes 为 list 或缺失/None；不合者剔除该条并
  计数明标，不整快照拒绝（真快照恒列多家 ok=false 条目，
  照常保留、lanes 归一为空列表不遍历不计 dropped_lanes，
  读侧忽略 ok 非 true）。provider 名含孤代理字符（写不进
  UTF-8）同剔条计数。
  全部条目被剔除（无一有效 provider）拒绝写入 exit 2。
- 只保留读侧需要的最小字段：fetched_at（原串 strip 后）、
  providers[].provider（strip 后）/ok/lanes；lane 只保留
  remain_week_pct/remain_pct 两键，不抄 endpoint/raw_keys/
  detail/status/needs 等可能含敏感/路径字段。
- lane 畸形剩余值（>100/负数/字符串/bool/None）原样保留，
  由读侧计数 gaps 明标，写侧不剔除不钳值；例外剔除该
  lane 并计数明标：dict/list 容器值（可整包带入 endpoint/
  raw_keys/路径，只许标量）、NaN/Inf（写不进合法 JSON）、
  超大 int（读侧 isfinite 溢出崩而非 gaps）、孤代理字符串
  （写不进 UTF-8）。非 dict lane、
  无 remain 键的 lane 读侧本就无读数，剔除计数。
- 幂等去重：按 fetched_at 解析后时刻比（异时区同刻同判），
  已存在则不重复 append，输出 status=skipped 明标 exit 0。
  历史文件已有畸形行不触碰、不参与去重（读侧计数 gaps）。
- 文件锁（quota-history.jsonl.lock flock 独占）防并发写坏；
  锁内读历史判重再 append 单行、flush+fsync；历史末行无
  换行时先补换行，不粘连坏行。

用法：python3 scripts/quota_history.py [--data-dir DIR]
      python3 scripts/quota_history.py --selftest
输出一行 JSON：status=appended/skipped + 计数；拒绝时
status=rejected + reason（stderr 同步明标）exit 2；IO 错 exit 1。
"""
import argparse
import fcntl
import json
import math
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TZ_PLUS8 = timezone(timedelta(hours=8))
REMAIN_KEYS = ("remain_week_pct", "remain_pct")


def _utf8_encodable(s):
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _remain_unwritable(v):
    """remain 值只许标量且下游可处理：dict/list 容器可整包
    带入 endpoint/raw_keys/路径；NaN/Inf 写不进合法 JSON；
    超大 int 读侧 isfinite 溢出崩；孤代理字符串写不进 UTF-8。
    其余标量（>100/负/字符串/bool/None）原样保留读侧 gaps。"""
    if isinstance(v, (dict, list)):
        return True
    if isinstance(v, str):
        return not _utf8_encodable(v)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        try:
            return not math.isfinite(v)
        except OverflowError:
            return True
    return False


def parse_ts(v):
    """同 guide_metrics.parse_ts：ISO -> aware datetime，naive 按 +08。"""
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=TZ_PLUS8)


def clean_snapshot(doc):
    """校验并裁剪快照。返回 (cleaned, dropped_providers,
    dropped_lanes)；顶层畸形或无有效 provider 返回 (None, 原因, 0)。"""
    if not isinstance(doc, dict):
        return None, "quota-live 非 JSON 对象", 0
    fetched = parse_ts(doc.get("fetched_at"))
    if fetched is None:
        return None, "fetched_at 缺失或不可解析 ISO", 0
    if not isinstance(doc.get("providers"), list):
        return None, "providers 非 list", 0
    kept, dropped_p, dropped_l = [], 0, 0
    for p in doc["providers"]:
        if not isinstance(p, dict) \
                or not isinstance(p.get("provider"), str) \
                or not p["provider"].strip() \
                or not _utf8_encodable(p["provider"]) \
                or not isinstance(p.get("ok"), bool) \
                or not (p.get("lanes") is None
                        or isinstance(p.get("lanes"), list)):
            dropped_p += 1
            continue
        lanes = []
        if p["ok"]:  # ok=false lanes 归一 []，不遍历不计 dropped_lanes
            for lane in p.get("lanes") or []:
                if not isinstance(lane, dict) \
                        or not any(k in lane for k in REMAIN_KEYS):
                    dropped_l += 1
                    continue
                slim = {k: lane[k] for k in REMAIN_KEYS if k in lane}
                if any(_remain_unwritable(v) for v in slim.values()):
                    dropped_l += 1
                    continue
                lanes.append(slim)
        kept.append({"provider": p["provider"].strip(),
                     "ok": p["ok"], "lanes": lanes})
    if not kept:
        return None, "无有效 provider 条目（全部畸形被剔除）", dropped_p
    cleaned = {"fetched_at": doc["fetched_at"].strip(), "providers": kept}
    return cleaned, dropped_p, dropped_l


def append_snapshot(data_dir):
    """登记当前快照。返回 (exit_code, result_dict)。"""
    data_dir = Path(data_dir)
    live_path = data_dir / "quota-live.json"
    hist_path = data_dir / "quota-history.jsonl"
    try:
        doc = json.loads(live_path.read_text(encoding="utf-8"))
    except OSError as e:
        return 2, {"status": "rejected",
                   "reason": f"quota-live 读不到：{e.strerror or e}"}
    except ValueError:
        return 2, {"status": "rejected", "reason": "quota-live 非合法 JSON"}
    cleaned, dropped_p, dropped_l = clean_snapshot(doc)
    if cleaned is None:
        return 2, {"status": "rejected", "reason": dropped_p}
    fetched = parse_ts(cleaned["fetched_at"])
    line = json.dumps(cleaned, ensure_ascii=False, allow_nan=False)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with open(hist_path.with_suffix(".jsonl.lock"), "a+",
                  encoding="utf-8") as lock_f:
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            existing = ""
            if hist_path.exists():
                existing = hist_path.read_text(encoding="utf-8",
                                               errors="replace")
            for raw in existing.splitlines():
                if not raw.strip():
                    continue
                try:
                    old = json.loads(raw)
                except ValueError:
                    continue  # 畸形历史行不触碰、不参与去重
                if isinstance(old, dict) \
                        and parse_ts(old.get("fetched_at")) == fetched:
                    return 0, {"status": "skipped",
                               "reason": "同 fetched_at 时刻已登记，幂等不重复 append",
                               "fetched_at": cleaned["fetched_at"],
                               "providers_kept": len(cleaned["providers"]),
                               "dropped_providers": dropped_p,
                               "dropped_lanes": dropped_l}
            prefix = "\n" if existing and not existing.endswith("\n") else ""
            with open(hist_path, "a", encoding="utf-8") as f:
                f.write(prefix + line + "\n")
                f.flush()
                os.fsync(f.fileno())
    except OSError as e:
        return 1, {"status": "error", "reason": f"写历史失败：{e}"}
    return 0, {"status": "appended", "fetched_at": cleaned["fetched_at"],
               "providers_kept": len(cleaned["providers"]),
               "dropped_providers": dropped_p, "dropped_lanes": dropped_l}


def selftest():
    checks = []

    def chk(name, cond):
        checks.append((name, bool(cond)))

    def live(td, doc):
        (td / "quota-live.json").write_text(
            doc if isinstance(doc, str) else json.dumps(doc),
            encoding="utf-8")

    def hist_lines(td):
        p = td / "quota-history.jsonl"
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    snap = {"fetched_at": "2026-12-19T19:15:19+00:00", "pending": [],
            "providers": [
                {"provider": " glm ", "ok": True,
                 "endpoint": "https://example.invalid/x",
                 "raw_keys": ["a"], "level": "lite",
                 "lanes": [{"remain_week_pct": 0, "type": "CREDIT",
                            "next_reset_time": 123},
                           {"remain_pct": 150},
                           {"remain_week_pct": "x"},
                           {"model": "general"},
                           "junk"]},
                {"provider": "minimax", "ok": True,
                 "lanes": [{"remain_week_pct": 0, "remain_5h_pct": 100}]},
                {"provider": "kimi", "ok": False, "status": "pending",
                 "detail": "secret-ish path /home/x", "needs": "填 key"},
                {"provider": "   ", "ok": True, "lanes": []},
                {"provider": "bad-ok", "ok": "yes", "lanes": []},
                {"provider": "bad-lanes", "ok": True, "lanes": {"a": 1}},
                "junk-entry",
            ]}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        live(td, snap)
        code, r = append_snapshot(td)
        lines = hist_lines(td)
        row = json.loads(lines[0]) if lines else {}
        chk("normal append one line exit0",
            code == 0 and r["status"] == "appended" and len(lines) == 1)
        chk("provider strip + kept count",
            [p["provider"] for p in row.get("providers", [])]
            == ["glm", "minimax", "kimi"]
            and r["providers_kept"] == 3)
        chk("malformed providers dropped counted",
            r["dropped_providers"] == 4)
        chk("field trimming no endpoint/detail/raw_keys/status",
            all(set(p) == {"provider", "ok", "lanes"}
                for p in row["providers"])
            and "endpoint" not in lines[0] and "detail" not in lines[0]
            and "raw_keys" not in lines[0] and "/home/x" not in lines[0]
            and set(row) == {"fetched_at", "providers"})
        chk("lane trimming keep remain keys only, malformed values kept",
            row["providers"][0]["lanes"] == [{"remain_week_pct": 0},
                                             {"remain_pct": 150},
                                             {"remain_week_pct": "x"}]
            and r["dropped_lanes"] == 2)
        chk("ok=false kept lanes empty",
            row["providers"][2] == {"provider": "kimi", "ok": False,
                                    "lanes": []})
        # 幂等：同串与异时区同刻都 skipped 不重复
        code, r = append_snapshot(td)
        chk("idempotent same fetched_at skipped",
            code == 0 and r["status"] == "skipped"
            and len(hist_lines(td)) == 1)
        live(td, dict(snap, fetched_at="2026-12-20T03:15:19+08:00"))
        code, r = append_snapshot(td)
        chk("idempotent same instant other offset skipped",
            code == 0 and r["status"] == "skipped"
            and len(hist_lines(td)) == 1)
        # 新时刻正常追加第二行
        live(td, dict(snap, fetched_at="2026-12-20T04:00:00+08:00"))
        code, r = append_snapshot(td)
        chk("new fetched_at appends second line",
            code == 0 and r["status"] == "appended"
            and len(hist_lines(td)) == 2)
        before = (td / "quota-history.jsonl").read_bytes()
        # 畸形 quota-live 拒绝且文件不变
        for label, doc in [
                ("bad json", "{not json"),
                ("non-object", "[1,2]"),
                ("fetched_at garbage",
                 {"fetched_at": "garbage", "providers": []}),
                ("providers non-list",
                 {"fetched_at": "2026-12-20T05:00:00+08:00",
                  "providers": {"glm": 1}}),
                ("all providers malformed",
                 {"fetched_at": "2026-12-20T05:00:00+08:00",
                  "providers": [{"provider": " ", "ok": True}]}),
        ]:
            live(td, doc)
            code, r = append_snapshot(td)
            chk(f"malformed rejected unchanged: {label}",
                code != 0 and r["status"] == "rejected" and r.get("reason")
                and (td / "quota-history.jsonl").read_bytes() == before)
        (td / "quota-live.json").unlink()
        code, r = append_snapshot(td)
        chk("missing quota-live rejected unchanged",
            code != 0 and r["status"] == "rejected"
            and (td / "quota-history.jsonl").read_bytes() == before)
        # NaN lane 剔除计数、行仍合法 JSON
        live(td, '{"fetched_at": "2026-12-20T06:00:00+08:00",'
                 ' "providers": [{"provider": "glm", "ok": true,'
                 ' "lanes": [{"remain_week_pct": NaN},'
                 ' {"remain_week_pct": 42}]}]}')
        code, r = append_snapshot(td)
        row = json.loads(hist_lines(td)[-1])
        chk("NaN lane dropped counted line valid",
            code == 0 and r["dropped_lanes"] == 1
            and row["providers"][0]["lanes"] == [{"remain_week_pct": 42}])
        # 历史末行无换行不粘连；畸形历史行不触碰
        (td / "quota-history.jsonl").write_text(
            "garbage-line-no-newline", encoding="utf-8")
        live(td, dict(snap, fetched_at="2026-12-20T07:00:00+08:00"))
        code, r = append_snapshot(td)
        lines = hist_lines(td)
        chk("no trailing newline prefix, malformed history untouched",
            code == 0 and lines[0] == "garbage-line-no-newline"
            and json.loads(lines[1])["fetched_at"]
            == "2026-12-20T07:00:00+08:00")
    # 封驳1：remain 嵌套 dict/list 整 lane 剔除计数，标量照留
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        live(td, {"fetched_at": "2026-12-20T08:00:00+08:00",
                  "providers": [{"provider": "glm", "ok": True, "lanes": [
                      {"remain_pct": {"endpoint": "https://nested.invalid",
                                      "raw_keys": ["K2"]}},
                      {"remain_pct": ["/home/x"]},
                      {"remain_week_pct": 42},
                      {"remain_pct": True},
                      {"remain_pct": "x"}]}]})
        code, r = append_snapshot(td)
        lines = hist_lines(td)
        row = json.loads(lines[0]) if lines else {}
        chk("nested dict/list remain lane dropped counted no leak",
            code == 0 and r["dropped_lanes"] == 2
            and row["providers"][0]["lanes"] == [{"remain_week_pct": 42},
                                                 {"remain_pct": True},
                                                 {"remain_pct": "x"}]
            and "endpoint" not in lines[0]
            and "raw_keys" not in lines[0]
            and "nested.invalid" not in lines[0]
            and "/home/x" not in lines[0])
    # 封驳2：ok=false 带 lanes（含嵌套值）归一 [] 不遍历不计数
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        live(td, {"fetched_at": "2026-12-20T08:05:00+08:00",
                  "providers": [
                      {"provider": "kimi", "ok": False, "lanes": [
                          {"remain_pct": 55},
                          {"remain_pct": {"endpoint":
                                           "https://nested.invalid"}}]},
                      {"provider": "glm", "ok": True,
                       "lanes": [{"remain_pct": 10}]}]})
        code, r = append_snapshot(td)
        lines = hist_lines(td)
        row = json.loads(lines[0]) if lines else {}
        chk("ok=false with lanes normalized empty not traversed",
            code == 0 and r["dropped_lanes"] == 0
            and row["providers"][0] == {"provider": "kimi", "ok": False,
                                        "lanes": []}
            and row["providers"][1]["lanes"] == [{"remain_pct": 10}]
            and "nested.invalid" not in lines[0])
    # 自查同类：超大 int remain 读侧 isfinite 溢出，剔 lane 计数
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        live(td, {"fetched_at": "2026-12-20T08:10:00+08:00",
                  "providers": [{"provider": "glm", "ok": True, "lanes": [
                      {"remain_pct": 10 ** 400},
                      {"remain_pct": 150}]}]})
        code, r = append_snapshot(td)
        row = json.loads(hist_lines(td)[0])
        chk("huge int remain lane dropped counted over100 kept",
            code == 0 and r["dropped_lanes"] == 1
            and row["providers"][0]["lanes"] == [{"remain_pct": 150}])
    # 自查同类：孤代理字符串 remain/provider 名写不进 UTF-8 剔除计数不崩
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        live(td, '{"fetched_at": "2026-12-20T08:15:00+08:00",'
                 ' "providers": ['
                 '{"provider": "bad\\ud800name", "ok": true,'
                 ' "lanes": [{"remain_pct": 1}]},'
                 '{"provider": "glm", "ok": true, "lanes": ['
                 '{"remain_pct": "\\ud800"}, {"remain_pct": 42}]}]}')
        code, r = append_snapshot(td)
        row = json.loads(hist_lines(td)[0])
        chk("lone surrogate remain/provider dropped counted no crash",
            code == 0 and r["dropped_providers"] == 1
            and r["dropped_lanes"] == 1
            and [p["provider"] for p in row["providers"]] == ["glm"]
            and row["providers"][0]["lanes"] == [{"remain_pct": 42}])
    # 并发：同快照多进程只 append 一行；异时刻并发全行完整
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        live(td, snap)
        procs = [subprocess.Popen(
            [sys.executable, __file__, "--data-dir", str(td)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for _ in range(8)]
        outs = [p.communicate(timeout=60) for p in procs]
        statuses = [json.loads(o[0])["status"] for o in outs]
        chk("concurrent same snapshot exactly one appended",
            all(p.returncode == 0 for p in procs)
            and statuses.count("appended") == 1
            and statuses.count("skipped") == 7
            and len(hist_lines(td)) == 1)
    with tempfile.TemporaryDirectory() as td:
        # 异时刻逐行完整性（并发锁已由上例同快照多进程证明）
        shared = Path(td) / "shared"
        shared.mkdir()
        for i in range(6):
            live(shared, dict(snap,
                              fetched_at=f"2026-12-20T0{i}:00:00+08:00"))
            append_snapshot(shared)
        rows = [json.loads(x) for x in hist_lines(shared)]
        chk("distinct fetched_at rows all parseable",
            len(rows) == 6
            and len({r["fetched_at"] for r in rows}) == 6)
    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'} {n}")
    print(f"selftest {len(checks) - len(failed)}/{len(checks)}")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="quota-live 快照登记到 quota-history.jsonl")
    ap.add_argument("--data-dir", default=str(ROOT / "backend/data"),
                    help="quota-live.json 所在目录（默认仓库 backend/data）")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    code, r = append_snapshot(a.data_dir)
    print(json.dumps(r, ensure_ascii=False))
    if code != 0:
        print(f"quota_history: {r.get('reason', r['status'])}",
              file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
