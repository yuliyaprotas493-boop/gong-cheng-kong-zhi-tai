#!/usr/bin/env python3
"""日志轮转 + health 聚合 (2026-12-15 低风险升级)。

轮转: collector-watch.log / watchdog-daemon.log / context-worker.log /
watchdog-log.jsonl / context-log.jsonl 超上限才轮转 (copytruncate:
先复制到 .1 并顺移 .2/.3, 再原地截断; 常驻进程持有的 append fd 不断,
不删近期——截断前内容完整保存在 .1)。messages.jsonl / cost-ledger.jsonl
是数据账本, 永不轮转。
聚合: health-live.json 一份看全——各线年龄/触发线/最近失败/一句话结论。
用法: health.py [--rotate] [--show]  (聚合写入由 watchdog 每轮调用 write_health)
"""
import argparse, json, os, shutil, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import snapshot_guard  # noqa: E402

HERE = Path(__file__).resolve().parent
HEALTH = HERE / "health-live.json"
# 日志 -> 上限字节 (超了才轮转, 保留 3 代)
LOG_CAPS = {"collector-watch.log": 2 * 1024 * 1024,
            "watchdog-daemon.log": 1024 * 1024,
            "context-worker.log": 512 * 1024,
            "watchdog-log.jsonl": 1024 * 1024,
            "context-log.jsonl": 512 * 1024,
            "sse-server.log": 512 * 1024}
KEEP_GENS = 3
LINE_FILES = {"collector": "sessions-live.json", "quota": "quota-live.json",
              "orca": "orca-live.json", "infra": "console-infra.json",
              "cost": "cost-live.json", "context": "context-live.json",
              "queue": "messages.jsonl", "backup": "backup-status.json"}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def rotate_one(path, cap, keep=KEEP_GENS):
    """超 cap 才 copytruncate 轮转。返回动作 dict (未超返回 rotated=False)。"""
    path = Path(path)
    try:
        size = path.stat().st_size
    except Exception:
        return {"log": path.name, "rotated": False, "bytes": None}
    if size <= cap:
        return {"log": path.name, "rotated": False, "bytes": size, "capBytes": cap}
    # 顺移旧代: .2->.3, .1->.2 (最老一代 .3 被覆盖, 那已是三代前的内容)
    for gen in range(keep - 1, 0, -1):
        src = Path(f"{path}.{gen}")
        if src.exists():
            os.replace(src, Path(f"{path}.{gen + 1}"))
    shutil.copyfile(path, Path(f"{path}.1"))  # 先完整复制, 成功后才截断
    with open(path, "r+") as f:  # 原地截断, 不换 inode, 常驻 append fd 继续可用
        f.truncate(0)
    return {"log": path.name, "rotated": True, "bytesBefore": size,
            "capBytes": cap, "keptGenerations": keep,
            "note": "copytruncate: 截断前内容在 .1, 近期不删"}


def rotate_logs(base=HERE, caps=None):
    base = Path(base)
    return [rotate_one(base / name, cap) for name, cap in (caps or LOG_CAPS).items()]


def log_sizes(base=HERE):
    out = {}
    for name, cap in LOG_CAPS.items():
        p = Path(base) / name
        out[name] = {"bytes": p.stat().st_size if p.exists() else None, "capBytes": cap}
    return out


def last_failures(base=HERE, tail=400):
    """从 watchdog-log.jsonl 尾部读各线最近一次失败 (daemon 重启也不丢)。"""
    p = Path(base) / "watchdog-log.jsonl"
    out = {}
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-tail:]
    except Exception:
        return out
    for ln in lines:
        try:
            ev = json.loads(ln)
        except Exception:
            continue
        line = ev.get("line")
        if not line:
            continue
        if ev.get("event") == "heal" and ev.get("ok") is False:
            out[line] = {"at": ev.get("ts"), "err": (ev.get("err") or "")[:200]}
        elif ev.get("event") in ("recovered",) or (ev.get("event") == "heal" and ev.get("ok")):
            out.pop(line, None)  # 已恢复的旧失败不再报
    return out


def build_health(status, base=HERE, rotation=None):
    """status = watchdog cycle() 的 status dict。产出 health-live 聚合 dict。"""
    base = Path(base)
    failures = last_failures(base)
    lines = {}
    for name, h in (status.get("lines") or {}).items():
        fname = LINE_FILES.get(name)
        fpath = base / fname if fname else None
        fail = failures.get(name)
        if h.get("lastError"):
            fail = {"at": h.get("lastHealAt"), "err": str(h["lastError"])[:200]}
        lines[name] = {
            "ok": bool(h.get("ok")),
            "file": fname,
            "fileBytes": fpath.stat().st_size if fpath and fpath.exists() else None,
            "ageSec": h.get("fileAgeSec", h.get("snapshotAgeSec")),
            "triggerSec": h.get("limitSec"),
            "fails": h.get("fails", 0),
            "state": h.get("state"),
            "backoffSec": h.get("backoffSec"),
            "restartBudget": h.get("restartBudget"),
            "fatalAt": h.get("fatalAt"),
            "heartbeatAt": h.get("heartbeatAt"),
            "heartbeatAgeSec": h.get("heartbeatAgeSec"),
            "fakeAlive": h.get("fakeAlive"),
            "lastHealAt": h.get("lastHealAt"),
            "lastHealOk": h.get("lastHealOk"),
            "lastFailure": fail,
        }
        if name == "queue":
            lines[name]["backlog"] = h.get("backlog")
            lines[name]["oldestAgeSec"] = h.get("oldestAgeSec")
        if name == "backup":
            lines[name]["snapshot"] = h.get("snapshot")
        if name == "sse":  # 无数据文件, 年龄=heartbeat 年龄; 细节全带上
            lines[name].update({
                "pid": h.get("pid"), "processAlive": h.get("processAlive"),
                "url": h.get("url"), "healthzOk": h.get("healthzOk"),
                "healthzErr": h.get("healthzErr"),
                "healthzLatencySec": h.get("healthzLatencySec"),
                "seq": h.get("seq"), "seqStuckSec": h.get("seqStuckSec"),
                "seqStuckLimitSec": h.get("seqStuckLimitSec"),
                "scanAgeSec": h.get("scanAgeSec"),
                "heartbeatOk": h.get("heartbeatOk"),
                "heartbeatSaw": h.get("heartbeatSaw"),
                "channels": h.get("channels"), "uptimeSec": h.get("uptimeSec"),
                "fakeReasons": h.get("fakeReasons"),
            })
    bad = [n for n, v in lines.items() if not v["ok"]]
    ages = [(v["ageSec"], n) for n, v in lines.items() if isinstance(v.get("ageSec"), (int, float))]
    oldest = max(ages) if ages else (None, None)
    if bad:
        def _detail(n):
            v = lines[n]
            if n == "sse":
                why = ",".join(v.get("fakeReasons") or []) or \
                    ("healthz 不通" if not v.get("healthzOk") else "进程不在")
                s = f"sse 异常({why}, pid={v.get('pid')}, seq={v.get('seq')})"
            else:
                s = f"{n} 年龄 {v['ageSec']}s/触发 {v['triggerSec']}s"
            if v.get("lastFailure"):
                s += f", 最近失败 {v['lastFailure']['at']}"
            return s
        detail = "; ".join(_detail(n) for n in bad)
        conclusion = f"{len(bad)} 线异常: {detail}。watchdog 退避自愈中, 细节看 lines。"
    else:
        conclusion = (f"全部 {len(lines)} 线通畅; 最旧数据 {oldest[1]} {oldest[0]}s"
                      f" (触发线 {lines[oldest[1]]['triggerSec']}s), 无积压。")
    health = {"schema": "console-health/v1", "at": now_iso(), "ok": not bad,
            "conclusion": conclusion, "lines": lines,
            "logs": log_sizes(base),
            "rotation": [r for r in (rotation or []) if r.get("rotated")],
            "note": "ageSec=数据文件年龄, triggerSec=半衰期触发线 (超了 watchdog 立刻重刷); "
                    "日志超上限 copytruncate 轮转保留 3 代, messages/cost-ledger 不轮转。"}
    # 心跳: collector 线 heartbeatAt (watchdog 状态机带入) 优先, 无则生成时刻
    _hb = ((status.get("lines") or {}).get("collector") or {}).get("heartbeatAt")
    snapshot_guard.stamp(health, "health-live", base, heartbeat_at=_hb)
    return health


def write_health(status, base=HERE, rotation=None):
    health = build_health(status, base, rotation)
    tmp = Path(base) / "health-live.json.tmp"
    tmp.write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, Path(base) / "health-live.json")
    return health


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rotate", action="store_true")
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    if a.rotate:
        print(json.dumps({"rotation": rotate_logs(), "logs": log_sizes()},
                         ensure_ascii=False, indent=1))
        return 0
    if HEALTH.exists():
        print(HEALTH.read_text(encoding="utf-8"))
        return 0
    print(json.dumps({"ok": False, "note": "health-live.json 尚未生成, watchdog 跑一轮即有"},
                     ensure_ascii=False))
    return 1


if __name__ == "__main__":
    sys.exit(main())
