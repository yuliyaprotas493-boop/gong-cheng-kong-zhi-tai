#!/usr/bin/env python3
"""浏览器任务事件源: 约定落盘文件 + 监听/归一化。
事件文件(append-only jsonl): 数据目录 browser-events.jsonl (CONSOLE_DATA_DIR)
每行: {id, ts(UTC ISO), taskId, step, state: running|done|timeout|waiting_user|failed,
       url(可空,不带凭据/query密钥), note}
谁写: 真跑浏览器任务的执行者每步 append 一行(本脚本 emit 子命令);
      历史兜底: scan-comms 从 comms.jsonl 抠浏览器相关提及(标 source=comms-mention,
      不是步骤事件,不许冒充)。
控制台接线: privileged.readWorkspaceState 加读 browser-events.jsonl(同 commsJsonl 模式,
4MB cap), BrowserTaskCard 按 taskId 分组一步一行。文件不存在=明标未接,不编步骤。
用法: emit --task T --step 打开页面 --state done [--url ...] [--note ...]
      tail [--once] [--since-id ID]   # 监听新事件(轮询 mtime+偏移,无第三方依赖)
      scan-comms                     # 历史提及计数
"""
import argparse, hashlib, json, os, re, sys, time
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("CONSOLE_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
EVENTS = Path(os.environ.get("BROWSER_EVENTS", DATA / "browser-events.jsonl"))
COMMS = Path(os.environ.get("COMMS_JSONL", DATA / "comms.jsonl"))
STATES = {"running", "done", "timeout", "waiting_user", "failed"}

def emit(task, step, state, url="", note="", path=EVENTS):
    if state not in STATES:
        raise ValueError(f"state 只能是 {sorted(STATES)}")
    if re.search(r"(token|key|password|secret)=", url, re.I):
        raise ValueError("url 带疑似凭据参数,拒绝落盘")
    ts = datetime.now(timezone.utc).isoformat()
    rid = hashlib.sha1(f"{ts}|{task}|{step}|{state}".encode()).hexdigest()[:16]
    row = {"id": rid, "ts": ts, "taskId": task, "step": step, "state": state,
           "url": url, "note": note, "source": "browser-task"}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row

def read_events(path=EVENTS):
    if not path.exists():
        return [], "missing"
    rows, bad = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            assert r["state"] in STATES and r["taskId"] and r["step"]
            rows.append(r)
        except Exception:
            bad += 1
    return rows, f"ok bad_lines={bad}"

def tail(path=EVENTS, once=False, interval=2.0):
    seen = 0
    while True:
        rows, status = read_events(path)
        for r in rows[seen:]:
            print(json.dumps(r, ensure_ascii=False), flush=True)
        seen = max(seen, len(rows))
        if once:
            print(f"# status={status} total={len(rows)}", file=sys.stderr)
            return rows
        time.sleep(interval)

def scan_comms(path=COMMS):
    pat = re.compile(r"浏览器任务|browser-use|playwright|人机验证|captcha", re.I)
    hits = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if pat.search(str(r.get("text", ""))):
                hits.append({"ts": r.get("time") or r.get("ts"), "from": r.get("from"),
                             "kind": r.get("kind"), "source": "comms-mention",
                             "text": str(r.get("text", ""))[:160]})
    return hits

SNAPSHOTS = Path(os.environ.get("BROWSER_SNAPSHOTS", DATA / "browser-snapshots"))

def scan_snapshots(root=SNAPSHOTS):
    """真实事件源(已落盘): 每个 browser-task:<id>/ 下时间戳子目录=一步快照。
    只读目录名/mtime,不读页面内容。state 只能判 running(近5分钟有新步)/done-or-idle,
    分不清完成与卡住就明标 idle_unknown,不冒充 done。"""
    import time as _t
    out = []
    if not root.exists():
        return out
    for task_dir in sorted(root.glob("browser-task:*")):
        steps = sorted(d.name for d in task_dir.iterdir() if d.is_dir())
        if not steps:
            continue
        last_mtime = max((task_dir / s).stat().st_mtime for s in steps)
        age = _t.time() - last_mtime
        out.append({"taskId": task_dir.name.removeprefix("browser-task:"),
                    "steps": len(steps), "firstStep": steps[0], "lastStep": steps[-1],
                    "lastActivityAgeSec": int(age),
                    "state": "running" if age < 300 else "idle_unknown",
                    "source": "browser-snapshots"})
    return sorted(out, key=lambda r: r["lastActivityAgeSec"])

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("emit"); e.add_argument("--task", required=True)
    e.add_argument("--step", required=True); e.add_argument("--state", required=True)
    e.add_argument("--url", default=""); e.add_argument("--note", default="")
    t = sub.add_parser("tail"); t.add_argument("--once", action="store_true")
    sub.add_parser("scan-comms")
    sub.add_parser("scan-snapshots")
    a = ap.parse_args()
    if a.cmd == "emit":
        print(json.dumps(emit(a.task, a.step, a.state, a.url, a.note), ensure_ascii=False))
    elif a.cmd == "tail":
        tail(once=a.once)
    elif a.cmd == "scan-snapshots":
        rows = scan_snapshots()
        print(f"浏览器任务快照 {len(rows)} 个")
        for r in rows[:10]:
            print(json.dumps(r, ensure_ascii=False))
    else:
        hits = scan_comms(); print(f"comms 浏览器提及 {len(hits)} 条(非步骤事件)")
        for h in hits[-5:]:
            print(json.dumps(h, ensure_ascii=False))
