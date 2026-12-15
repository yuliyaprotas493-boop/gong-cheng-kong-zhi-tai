#!/usr/bin/env python3
"""Orca 数据层刷新: 只读直读 data/orchestration.db -> orca-live.json。

约定:
- 只读打开 sqlite (mode=ro), 不起 Orca 服务, 不读 data/orca-runtime.json(令牌)。
- serverRunning 靠 /proc 进程表实测(orcad / orca-terminal-host), 没跑就如实 false;
  connected 与 serverRunning 同口径(指活服务连接, 不是 db 可读)。
- 输出形状与既有 orca-live.json 一致: readAt/connected/serverRunning/runCount/
  messageCount/terminalCount/gates/runs/tasks/messages/sixLines/note。
- sixLines 由 runs.objective='line:<line> cluster' + 该 run 下 sixline-*-smoke
  任务(无则取该 run 最新任务)的 status/completed_at 派生, 不编造。
- 原子写: 先写 .tmp 再 os.replace。
用法: python3 refresh_orca.py [--db PATH] [--out PATH]
"""
import argparse, json, os, sqlite3, sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
# 示例工作线: key 对应 runs.objective="line:<key> cluster", 改成自己的线名。
LINES = [("main", "示例项目主线"), ("research", "研究"), ("kernel", "内核"),
         ("stream", "流式界面"), ("console", "工程控制台"),
         ("infra", "工具/Orca/通道")]

def server_running():
    """实测进程表: cmdline 含 orcad/orca-terminal-host 且非本进程。"""
    me = str(os.getpid())
    try:
        for p in Path("/proc").iterdir():
            if not p.name.isdigit() or p.name == me:
                continue
            try:
                cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            except OSError:
                continue
            if "orca-terminal-host" in cmd or "/orcad" in cmd or " orcad" in cmd:
                if "refresh_orca" not in cmd and "grep" not in cmd:
                    return True
    except OSError:
        pass
    return False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ORCA_DB", str(DATA / "orchestration.db")))
    ap.add_argument("--out", default=str(DATA / "orca-live.json"))
    a = ap.parse_args()
    db, out = Path(a.db), Path(a.out)
    if not db.exists():
        print(json.dumps({"error": f"db missing: {db}"}, ensure_ascii=False)); return 1
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    runs = [dict(r) for r in con.execute(
        "SELECT id,objective,created_at,updated_at FROM runs ORDER BY created_at,id")]
    line_of_run = {}
    for r in runs:
        obj = r["objective"] or ""
        if obj.startswith("line:") and obj.endswith(" cluster"):
            line_of_run[r["id"]] = obj[5:-8]
    name_of = dict(LINES)
    tasks = []
    for t in con.execute(
            "SELECT id,run_id,task_title,status,spec,created_at,completed_at,result "
            "FROM tasks ORDER BY created_at,id"):
        t = dict(t); line = line_of_run.get(t.pop("run_id"))
        t["line"] = line; t["lineName"] = name_of.get(line) if line else None
        tasks.append(t)
    messages = [dict(m) for m in con.execute(
        "SELECT subject,type,created_at FROM messages ORDER BY sequence")]
    gates = [dict(g) for g in con.execute("SELECT * FROM decision_gates ORDER BY created_at")]
    terminal_count = con.execute(
        "SELECT count(DISTINCT terminal_handle) FROM worker_terminal_resources").fetchone()[0]
    con.close()

    six = []
    for line, name in LINES:
        lt = [t for t in tasks if t["line"] == line]
        smoke = [t for t in lt if t["task_title"] == f"sixline-{line}-smoke"]
        pick = (smoke or lt or [None])[-1]
        six.append({"line": line, "name": name,
                    "status": pick["status"] if pick else "unknown",
                    "completedAt": pick["completed_at"] if pick else None})
    running = server_running()
    read_at = datetime.now(timezone.utc).isoformat()
    done = sum(1 for s in six if s["status"] == "completed")
    data = {
        "readAt": read_at, "connected": running, "serverRunning": running,
        "runCount": len(runs), "messageCount": len(messages),
        "terminalCount": terminal_count, "gates": gates,
        "runs": runs, "tasks": tasks, "messages": messages, "sixLines": six,
        "note": (f"真实数据宿主直读 orchestration.db(refresh_orca.py 只读提取);"
                 f"Orca 服务{'在跑' if running else '未跑(按需启停,闲时不开)'};"
                 f"六线 smoke {done}/6 completed。"),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    print(json.dumps({"out": str(out), "readAt": read_at, "serverRunning": running,
                      "runCount": len(runs), "taskCount": len(tasks),
                      "messageCount": len(messages), "terminalCount": terminal_count,
                      "gates": len(gates),
                      "sixLines": {s["line"]: s["status"] for s in six}},
                     ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())
