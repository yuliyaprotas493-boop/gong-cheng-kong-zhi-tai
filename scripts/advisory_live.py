#!/usr/bin/env python3
"""advisory_live.py — advisory 附加核对供给生成器（DeepSeek编码5）。

把批4/MiniMax编码4 接进判定链的 advisory 字段组装成前端可读的
backend/data/advisory-live.json（advisory-live/v1），经 publish_web
唯一写者同源双发 public 与已存在的 dist，前端总览横幅接读显示
「附加核对·非批准」。advisory 永不改既有判定/exit/wake/emit/
resolve，本生成器也不参与任何判定，只读组装：

- deepseek_reserve / isolated_queue_plan：子进程跑
  succession_probe.py --no-trace（纯只读，exit 0/1 都是业务输出
  照解析 stdout，exit 2=账本损坏/用法错转 degraded 不吞成空结果），
  取 queue 两 advisory 段 + 权威 queue 摘要（reserve_needed 等，
  供前端对照明标不一致，不冒充判定）。
- deepseek_freshness / isolated_health_summary：import
  alarm_schedule 只读字段函数（_deepseek_freshness_field /
  _isolated_health_field，只读 data_dir 源文件年龄，不 emit）。
- deepseek_dedup：直读告警 store 原始记录（learning_alarms.
  load_records 只读校验，不取锁——取锁会建 .lock 文件；writer
  整文件原子替换，无半行竞态；坏行整文件 Reject 转 degraded，
  不忽略末行洗白损坏）后调 _deepseek_dedup_field。绝不跑会写
  store 的 alarm tick/probe-tick。

fail-closed：任一源读不到/形状坏/异常（含 SystemExit）该段转
degraded 明标（consistent=None 表示未核成，不是核过、也不是
不一致），整档 state=degraded + reasons 点名，不编数、不假报
正常；consistent=false 是「与权威不一致」warning，不是 degraded。
供给剥 ranked_top 任务 id（只留计数）、duplicate_fingerprints
只留计数、字符串内本机绝对路径相对化，运行态数据不带私密细节。

用法：
  python3 scripts/advisory_live.py [--data-dir backend/data]
      [--out <advisory-live.json>] [--store <alarms.jsonl>]
      [--now ISO] [--timeout 秒]
退出码：0 state=ok；1 state=degraded（档已写，明标照发）；
2 用法错/写档失败。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

SCHEMA = "advisory-live/v1"
DEFAULT_DATA_DIR = REPO / "backend" / "data"
SECTIONS = ("deepseek_reserve", "isolated_queue_plan",
            "deepseek_freshness", "deepseek_dedup",
            "isolated_health_summary")
NOTE = ("附加核对·非批准：advisory 只与既有判定交叉核对，永不改"
        "exit/wake/reserve_needed/emit/resolve；不一致以既有判定"
        "为准，consistent=null 表示未核成/不直比，不是核过。")


def _scrub(value):
    """字符串内本机绝对路径相对化（仓根/家目录前缀剥掉）。"""
    if isinstance(value, str):
        for prefix in (str(REPO) + "/", str(Path.home()) + "/"):
            value = value.replace(prefix, "")
        return value
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _degraded_section(warning):
    return {"advisory_only": True, "ok": False, "degraded": True,
            "consistent": None, "warning": warning}


def _check_section(name, raw):
    """形状严校验：坏形状转 degraded 段 + reason，不原样透传。"""
    if not isinstance(raw, dict):
        return _degraded_section(
            f"{name} 形状不对（不是对象），核对未做成"), f"{name} 形状不对"
    if raw.get("advisory_only") is not True \
            or type(raw.get("ok")) is not bool \
            or type(raw.get("degraded")) is not bool:
        return _degraded_section(
            f"{name} 形状不对（缺 advisory_only/ok/degraded 布尔），"
            "核对未做成"), f"{name} 形状不对"
    consistent = raw.get("consistent", None)
    if consistent is not None and type(consistent) is not bool:
        return _degraded_section(
            f"{name} consistent 不是 true/false/null，核对未做成"), \
            f"{name} consistent 形状不对"
    warning = raw.get("warning", "")
    if not isinstance(warning, str):
        return _degraded_section(
            f"{name} warning 不是字符串，核对未做成"), \
            f"{name} warning 形状不对"
    if raw["ok"] and raw["degraded"]:
        return _degraded_section(
            f"{name} ok 与 degraded 同真自相矛盾，核对未做成"), \
            f"{name} ok/degraded 矛盾"
    # ok=false 只合法伴 degraded=true（未核成）或 consistent=null
    # （不适用）；ok=false 却声称 consistent true/false（已比出
    # 一致/不一致）自相矛盾，含 ok=false/degraded=false/
    # consistent=true 假绿形——转 degraded+consistent=null，
    # 不计一致、不原样透传（刑部审DeepSeek编码5条件1返工，
    # 12 组合矩阵：合法形仅 (ok,¬degraded,*)、(¬ok,degraded,
    # null)、(¬ok,¬degraded,null)）。
    if not raw["ok"] and consistent is not None:
        return _degraded_section(
            f"{name} ok=false 却 consistent={str(consistent).lower()}"
            "自相矛盾，核对未做成"), \
            f"{name} ok/consistent 矛盾"
    out = dict(raw)
    out["consistent"] = consistent
    out["warning"] = warning
    # 供给面剥细节：ranked_top 带任务 id、指纹列表无显示需要。
    if isinstance(out.get("ranked_top"), list):
        out["ranked_top_count"] = len(out.pop("ranked_top"))
    if isinstance(out.get("duplicate_fingerprints"), list):
        out.pop("duplicate_fingerprints")
    return _scrub(out), None


def _probe_sections(probe_cmd, timeout):
    """跑 succession_probe --no-trace 只读，取两段 + 权威摘要。"""
    try:
        proc = subprocess.run(probe_cmd, capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"succession_probe 跑不起来（{e}）")
    if proc.returncode not in (0, 1):
        tail = (proc.stderr or proc.stdout or "").strip()[-200:]
        raise RuntimeError(
            f"succession_probe exit={proc.returncode}（账本损坏/用法错，"
            f"不吞成空结果）：{tail}")
    try:
        doc = json.loads(proc.stdout)
    except ValueError as e:
        raise RuntimeError(f"succession_probe 输出不是 JSON（{e}）")
    queue = doc.get("queue") if isinstance(doc, dict) else None
    if not isinstance(queue, dict):
        raise RuntimeError("succession_probe 输出缺 queue 对象")
    authoritative = {
        "wake_agent": doc.get("wake_agent")
        if type(doc.get("wake_agent")) is bool else None,
        "probe_at": doc.get("at") if isinstance(doc.get("at"), str) else None,
        "reserve_needed": queue.get("reserve_needed")
        if type(queue.get("reserve_needed")) is bool else None,
        "reserve_blocked": queue.get("reserve_blocked")
        if type(queue.get("reserve_blocked")) is bool else None,
        "dispatchable_pool_count": queue.get("dispatchable_pool_count")
        if type(queue.get("dispatchable_pool_count")) is int else None,
        "nominal_pool_count": queue.get("nominal_pool_count")
        if type(queue.get("nominal_pool_count")) is int else None,
        "ledger_running_counted": queue.get("ledger_running_counted")
        if type(queue.get("ledger_running_counted")) is int else None,
    }
    return ({"deepseek_reserve": queue.get("deepseek_reserve"),
             "isolated_queue_plan": queue.get("isolated_queue_plan")},
            authoritative, proc.returncode)


def _alarm_sections(data_dir, store, at):
    """alarm_schedule 只读字段函数 + store 原始记录 dedup，不写 store。"""
    import alarm_schedule as als
    import learning_alarms as la
    sections = {
        "deepseek_freshness": als._deepseek_freshness_field(data_dir, at),
        "isolated_health_summary": als._isolated_health_field(data_dir, at),
    }
    store_path = la.resolve_store(str(store) if store else None,
                                  "alarms.jsonl")
    if not store_path.is_file():
        sections["deepseek_dedup"] = _degraded_section(
            "告警 store 不存在，dedup 核对未做成（不编 0 条冒充无重复）")
    else:
        records = la.load_records(store_path)  # 只读校验，坏行 Reject
        sections["deepseek_dedup"] = als._deepseek_dedup_field(records)
    return sections


def collect(at, data_dir, store=None, probe_cmd=None, timeout=60,
            probe_fn=None, alarm_fn=None):
    """组装 advisory-live/v1 文档。probe_fn/alarm_fn 供单测注入。"""
    reasons = []
    raw_sections = {}
    authoritative = None
    sources = {}
    try:
        if probe_fn is not None:
            got, authoritative, rc = probe_fn()
        else:
            cmd = probe_cmd or [sys.executable,
                                str(HERE / "succession_probe.py"),
                                "--no-trace"]
            got, authoritative, rc = _probe_sections(cmd, timeout)
        raw_sections.update(got)
        sources["succession_probe"] = {"ok": True, "exit": rc}
    except (Exception, SystemExit) as e:  # 不捕 KeyboardInterrupt
        msg = f"succession_probe 源读不到：{type(e).__name__}: {e}"
        reasons.append(msg)
        sources["succession_probe"] = {"ok": False, "error": msg}
        for name in ("deepseek_reserve", "isolated_queue_plan"):
            raw_sections[name] = _degraded_section(msg + "，核对未做成")
    try:
        got = alarm_fn() if alarm_fn is not None else \
            _alarm_sections(data_dir, store, at)
        raw_sections.update(got)
        sources["alarm"] = {"ok": True}
    except (Exception, SystemExit) as e:
        msg = f"alarm advisory 源读不到：{type(e).__name__}: {e}"
        reasons.append(msg)
        sources["alarm"] = {"ok": False, "error": msg}
        for name in ("deepseek_freshness", "deepseek_dedup",
                     "isolated_health_summary"):
            raw_sections.setdefault(
                name, _degraded_section(msg + "，核对未做成"))
    sections = {}
    for name in SECTIONS:
        section, reason = _check_section(name, raw_sections.get(name))
        sections[name] = section
        if reason:
            reasons.append(reason)
        elif section["degraded"]:
            reasons.append(f"{name} degraded：{section['warning'][:120]}")
    degraded = any(s["degraded"] for s in sections.values())
    return _scrub({
        "schema": SCHEMA,
        "generatedAt": at.astimezone(timezone.utc).isoformat(),
        "state": "degraded" if degraded else "ok",
        "degraded": degraded,
        "reasons": reasons,
        "advisory_only": True,
        "note": NOTE,
        "authoritative": authoritative,
        "sources": sources,
        **sections,
    })


def atomic_write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    ap.add_argument("--out", default=None,
                    help="输出路径（默认 <data-dir>/advisory-live.json）")
    ap.add_argument("--store", default=None,
                    help="告警 store（默认 learning_alarms 口径）")
    ap.add_argument("--now", default=None, help="评估时刻 ISO（测试用）")
    ap.add_argument("--timeout", type=float, default=60)
    args = ap.parse_args(argv)
    if args.now:
        try:
            at = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        except ValueError:
            print(f"--now 不可解析：{args.now}", file=sys.stderr)
            return 2
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
    else:
        at = datetime.now(timezone.utc)
    data_dir = Path(args.data_dir).expanduser()
    out = Path(args.out).expanduser() if args.out \
        else data_dir / "advisory-live.json"
    doc = collect(at, data_dir, store=args.store, timeout=args.timeout)
    try:
        atomic_write_json(out, doc)
    except OSError as e:
        print(f"advisory-live 写档失败：{e}", file=sys.stderr)
        return 2
    print(json.dumps({"state": doc["state"], "degraded": doc["degraded"],
                      "reasons": doc["reasons"],
                      "generatedAt": doc["generatedAt"]},
                     ensure_ascii=False))
    return 1 if doc["degraded"] else 0


if __name__ == "__main__":
    sys.exit(main())
