#!/usr/bin/env python3
"""真相链新鲜度探针 (P0, 2026-12-18): 入口数据断没断, 一查便知, 断了大声报。

查什么 (端到端, 不是只看一个文件):
  sessions/feed/镜像/快照/已发布快照/snapshot_loop 心跳 的生成时间年龄
  (默认 >120 秒 = alarm, 未来时间戳 = alarm);
  三处人数对不对得上 (sessions counts.running vs feed dataStatus.running
  vs 快照 working.sessionsRunning);
  sessions 是不是旧链版式 (缺 unverified/active 字段 = 旧 collector 抢写污染,
  时间戳再新也 alarm——2026-12-18 14:01Z 旧链复活就是这样骗过过期明标的);
  单写者: /proc 里 collector.py --watch 进程数 (>1 alarm, 旧路径 alarm,
  0 个 warn——数据马上会过期);
  workers 登记真源: running/expired/finished 计数, 过期未 finish 的 warn 点名;
  quota/context 供给年龄 (>600 秒 warn, 这两条靠 refresh/watchdog 供给,
  停更不等于干活链断, 但要看得见)。

用法:
  freshness_probe.py              # JSON 输出 + 写 backend/data/freshness-live.json
  freshness_probe.py --human      # 人话版
  freshness_probe.py --max-age 120
  freshness_probe.py --selftest   # 临时夹具自测, 不动真数据
退出码: 0 全好 / 1 有 warn / 2 有 alarm。尚书巡检/宿主定时调用它,
退出码非 0 就是报警; 本脚本自己不常驻、不改任何数据 (只写自己的探针结果,
该文件在 backend/data/ 下, 已被 .gitignore 排除, 不入公开仓)。
路径口径与 refresh.py 一致, 同一组环境变量覆盖
(CONSOLE_DATA_DIR / CONSOLE_SPACE_WORK / CONSOLE_SPACE_SESSIONS /
 CONSOLE_SPACE_FEED / WORKERS_LIVE)。
"""
import argparse, json, os, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
SPACE_WORK = Path(os.environ.get("CONSOLE_SPACE_WORK",
    str(Path.home() / "workspace/goals/second-chance/work")))
SPACE_SESSIONS = Path(os.environ.get("CONSOLE_SPACE_SESSIONS",
    SPACE_WORK / "orca-trial/sessions-live.json"))
SPACE_FEED = Path(os.environ.get("CONSOLE_SPACE_FEED",
    SPACE_WORK / "u05-space-feed.json"))


def default_paths():
    return {
        "sessions": SPACE_SESSIONS,
        "feed": SPACE_FEED,
        "mirror": DATA / "sessions-live.json",
        "snapshot": DATA / "console-snapshot.json",
        "published": BACKEND.parent / "public/console-snapshot.json",
        "snapshotLoop": DATA / "snapshot-loop-live.json",
        "workers": Path(os.environ.get("WORKERS_LIVE", DATA / "workers-live.json")),
        "quota": DATA / "quota-live.json",
        "context": DATA / "context-live.json",
    }


def parse_ts(v):
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def load(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "文件不存在"
    except Exception as e:
        return None, f"读不了/形状不对: {e}"


def scan_writers():
    """活着的 collector --watch 进程 [(pid, cmdline)]。"""
    out = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit() or int(d.name) == os.getpid():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(
                "utf-8", "replace").strip()
        except OSError:
            continue
        if "collector.py" in cmd and "--watch" in cmd:
            out.append((int(d.name), cmd))
    return sorted(out)


def probe(paths, writers, now=None, max_age=120):
    now = time.time() if now is None else now
    checks = []

    def add(name, level, detail, **kw):
        checks.append({"name": name, "level": level, "detail": detail, **kw})

    def age_check(name, path, doc, ts_keys, alarm_age):
        """返回 (生成时间 epoch 或 None)。"""
        if doc is None:
            add(name, "alarm", f"{path} 读不到")
            return None
        ts = None
        for k in ts_keys:
            ts = parse_ts(doc.get(k))
            if ts is not None:
                break
        if ts is None:
            try:
                ts = Path(path).stat().st_mtime
                add(name, "warn", "文件里没有生成时间, 只能看 mtime", ageSec=round(now - ts, 1))
                return ts
            except OSError:
                add(name, "alarm", "没有生成时间且文件不存在")
                return None
        age = now - ts
        if age < -5:
            add(name, "alarm", f"生成时间在未来 {round(-age)} 秒, 时钟/版式有问题",
                ageSec=round(age, 1))
        elif age > alarm_age:
            add(name, "alarm", f"数据已过期 {round(age)} 秒 (上限 {alarm_age} 秒), 供给断了",
                ageSec=round(age, 1))
        else:
            add(name, "ok", f"新鲜, {round(age)} 秒前生成", ageSec=round(age, 1))
        return ts

    docs = {}
    for key in ("sessions", "feed", "mirror", "snapshot", "published",
                "snapshotLoop", "workers", "quota", "context"):
        docs[key], err = load(paths[key])
        if err and key in ("sessions", "feed"):
            docs[key] = None

    s_ts = age_check("sessions", paths["sessions"], docs["sessions"],
                     ["generatedAt"], max_age)
    f_ts = age_check("feed", paths["feed"], docs["feed"],
                     ["updatedAt", "generatedAt"], max_age)
    m_ts = age_check("mirror", paths["mirror"], docs["mirror"],
                     ["generatedAt"], max_age)
    age_check("snapshot", paths["snapshot"], docs["snapshot"],
              ["generatedAt"], max_age)
    age_check("published", paths["published"], docs["published"],
              ["generatedAt"], max_age)
    hb = docs["snapshotLoop"]
    if hb is None:
        add("snapshotLoop", "warn", "快照循环心跳读不到, 仓库版快照供给状态未知")
    else:
        age_check("snapshotLoop", paths["snapshotLoop"], hb,
                  ["lastOkAt", "lastCycleAt"], max_age)
        if hb.get("stale"):
            add("snapshotLoopStale", "alarm",
                f"快照循环自报 stale, lastError={hb.get('lastError')}")

    # 供给年龄 (warn 级): quota/context 靠 refresh/watchdog, 不是干活链本身
    for key, label in (("quota", "quota 供给"), ("context", "context 供给")):
        doc = docs[key]
        if doc is None:
            add(key, "warn", f"{label}文件读不到")
            continue
        ts = None
        for k in ("generatedAt", "updatedAt", "at"):
            ts = parse_ts(doc.get(k))
            if ts is not None:
                break
        if ts is None:
            try:
                ts = Path(paths[key]).stat().st_mtime
            except OSError:
                ts = None
        if ts is None:
            add(key, "warn", f"{label}没有时间可查")
        elif now - ts > 600:
            add(key, "warn", f"{label}已停更 {round(now - ts)} 秒 "
                             f"(靠 refresh/watchdog 供给, 需补刷)",
                ageSec=round(now - ts, 1))
        else:
            add(key, "ok", f"{label}新鲜, {round(now - ts)} 秒前",
                ageSec=round(now - ts, 1))

    # 版式与人数一致性
    counts = (docs["sessions"] or {}).get("counts") or {}
    s_run = counts.get("running")
    if docs["sessions"] is not None:
        if "unverified" not in counts or "active" not in counts:
            add("sessionsFormat", "alarm",
                "sessions 缺 unverified/active 字段 = 旧链版式, "
                "疑似旧 collector 抢写污染 (时间戳新也不可信)")
        else:
            add("sessionsFormat", "ok", "新链版式 (含 unverified/active)")
    feed_run = ((docs["feed"] or {}).get("dataStatus") or {}).get("running")
    if s_run is not None and feed_run is not None:
        same_round = (s_ts is not None and f_ts is not None
                      and abs(s_ts - f_ts) <= 35)
        if s_run == feed_run:
            add("runningConsistency", "ok",
                f"sessions 与 feed 在干人数一致 = {s_run}")
        elif same_round:
            add("runningConsistency", "alarm",
                f"同轮生成但人数对不上: sessions={s_run} feed={feed_run}")
        else:
            add("runningConsistency", "warn",
                f"人数暂不一致 sessions={s_run} feed={feed_run} "
                f"(生成时间差超过一轮, 下一轮再看)")
    snap_run = ((docs["snapshot"] or {}).get("working") or {}).get("sessionsRunning")
    if s_run is not None and snap_run is not None and snap_run != s_run:
        add("snapshotConsistency", "warn",
            f"快照在干人数 {snap_run} 与 sessions {s_run} 不一致 "
            f"(快照晚一轮属正常, 持续不一致才算断)")
    if s_ts is not None and m_ts is not None and abs(s_ts - m_ts) > 35:
        add("mirrorConsistency", "warn",
            f"镜像与 sessions 生成时间差 {round(abs(s_ts - m_ts))} 秒, 超过一轮")

    # 单写者
    if len(writers) > 1:
        add("singleWriter", "alarm",
            f"{len(writers)} 个 collector --watch 同时在写: "
            + "; ".join(f"pid{pid}" for pid, _ in writers))
    elif len(writers) == 1:
        pid, cmd = writers[0]
        if "console-attack" in cmd or "E-evidence" in cmd:
            add("singleWriter", "alarm",
                f"唯一写者是旧链 collector pid{pid}, 无 muse 源, 人数不可信")
        else:
            add("singleWriter", "ok", f"唯一写者 pid{pid}")
    else:
        add("singleWriter", "warn",
            "没有 collector 常驻在写, 数据将在 2 分钟内过期 "
            "(refresh.py --start-watch 拉起)")

    # workers 登记真源
    wdoc = docs["workers"]
    if wdoc is None or not isinstance(wdoc.get("workers"), list):
        add("workers", "alarm", "登记表读不到或形状不对, 在干人数真源断了")
    else:
        running, expired, finished = [], [], 0
        for w in wdoc["workers"]:
            if w.get("finishedAt"):
                finished += 1
                continue
            hb_ts = parse_ts(w.get("heartbeatAt") or w.get("startedAt"))
            if hb_ts is not None and now - hb_ts <= 600:
                running.append(w.get("name") or w.get("id"))
            else:
                expired.append(w.get("id"))
        add("workers", "ok" if not expired else "warn",
            f"登记真源: 在干 {len(running)} ({'、'.join(running) or '无'}), "
            f"心跳过期未收工 {len(expired)}"
            + (f" ({'、'.join(str(e) for e in expired)}, 派活方未 heartbeat/finish)"
               if expired else "")
            + f", 已收工 {finished}",
            running=running, expired=expired)
        # 两源对照 (刑部条件): 登记心跳 vs muse 会话口径不同可并存,
        # 但差值必须说出来, 不能长期对不上没人提。差>0 warn 不 alarm。
        if isinstance(s_run, int):
            diff = s_run - len(running)
            if diff == 0:
                add("workersVsSessions", "ok",
                    f"人数对照: sessions running={s_run} 与 workers 登记在干="
                    f"{len(running)} 一致",
                    sessionsRunning=s_run, workersRunning=len(running))
            else:
                add("workersVsSessions", "warn",
                    f"人数对照: sessions running={s_run} 与 workers 登记在干="
                    f"{len(running)} 差 {diff:+d} (口径不同: sessions 含外部真会话, "
                    f"workers 只认登记心跳; 差长期存在说明有路没登记/没心跳)",
                    sessionsRunning=s_run, workersRunning=len(running))

    level = ("alarm" if any(c["level"] == "alarm" for c in checks)
             else "warn" if any(c["level"] == "warn" for c in checks) else "ok")
    return {"schema": "freshness-probe/v1",
            "at": datetime.fromtimestamp(now, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "level": level, "maxAgeSec": max_age,
            "writers": [{"pid": p, "cmd": c} for p, c in writers],
            "checks": checks}


def selftest():
    now = time.time()
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")

    def fixture(td, *, age=10, old_format=False, feed_run=1, writers=None):
        td = Path(td)
        counts = {"sessions": 3, "running": 1, "waiting": 0}
        if not old_format:
            counts.update({"unverified": 0, "active": 2})
        files = {
            "sessions": {"generatedAt": iso(now - age), "counts": counts},
            "feed": {"updatedAt": iso(now - age),
                     "dataStatus": {"running": feed_run}},
            "mirror": {"generatedAt": iso(now - age), "counts": counts},
            "snapshot": {"generatedAt": iso(now - age),
                         "working": {"sessionsRunning": 1}},
            "published": {"generatedAt": iso(now - age)},
            "snapshotLoop": {"lastOkAt": iso(now - age), "stale": False},
            "workers": {"workers": [{"id": "a", "name": "甲",
                                     "heartbeatAt": iso(now - 60)}]},
            "quota": {"generatedAt": iso(now - age)},
            "context": {"generatedAt": iso(now - age)},
        }
        paths = {}
        for k, doc in files.items():
            p = td / f"{k}.json"
            p.write_text(json.dumps(doc), encoding="utf-8")
            paths[k] = p
        return paths, ([(111, "python3 backend/collector/collector.py --watch 30")]
                       if writers is None else writers)

    with tempfile.TemporaryDirectory() as td:
        p, w = fixture(td)
        r = probe(p, w, now=now)
        assert r["level"] == "ok", r
    with tempfile.TemporaryDirectory() as td:  # 过期 >2 分钟必须 alarm
        p, w = fixture(td, age=300)
        r = probe(p, w, now=now)
        assert r["level"] == "alarm", r
        assert any(c["name"] == "sessions" and c["level"] == "alarm"
                   for c in r["checks"])
    with tempfile.TemporaryDirectory() as td:  # 旧链版式时间戳新也 alarm
        p, w = fixture(td, old_format=True)
        r = probe(p, w, now=now)
        assert r["level"] == "alarm", r
        assert any(c["name"] == "sessionsFormat" and c["level"] == "alarm"
                   for c in r["checks"])
    with tempfile.TemporaryDirectory() as td:  # 双写者 alarm
        p, _ = fixture(td)
        r = probe(p, [(1, "collector.py --watch 30"),
                      (2, "collector.py --watch 30")], now=now)
        assert r["level"] == "alarm", r
    with tempfile.TemporaryDirectory() as td:  # 同轮人数对不上 alarm
        p, w = fixture(td, feed_run=0)
        r = probe(p, w, now=now)
        assert r["level"] == "alarm", r
    with tempfile.TemporaryDirectory() as td:  # 无写者 warn 不 alarm
        p, _ = fixture(td)
        r = probe(p, [], now=now)
        assert r["level"] == "warn", r
    with tempfile.TemporaryDirectory() as td:  # 登记0 vs sessions1 差 warn 点名
        p, w = fixture(td)
        p["workers"].write_text(json.dumps({"workers": []}), encoding="utf-8")
        r = probe(p, w, now=now)
        assert r["level"] == "warn", r
        c = [x for x in r["checks"] if x["name"] == "workersVsSessions"]
        assert c and c[0]["level"] == "warn" and c[0]["sessionsRunning"] == 1 \
            and c[0]["workersRunning"] == 0, r
    print("freshness_probe selftest OK: 新鲜=ok, 过期>120s=alarm, "
          "旧链版式=alarm, 双写者=alarm, 人数对不上=alarm, 无写者=warn, "
          "登记与会话人数差=warn")
    return 0


def main():
    ap = argparse.ArgumentParser(description="真相链新鲜度探针")
    ap.add_argument("--max-age", type=int, default=120, help="过期上限秒 (默认 120)")
    ap.add_argument("--human", action="store_true", help="人话版输出")
    ap.add_argument("--no-write", action="store_true",
                    help="不写 backend/data/freshness-live.json")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    result = probe(default_paths(), scan_writers(), max_age=a.max_age)
    if not a.no_write:
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            tmp = DATA / ".freshness-live.json.tmp"
            tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            os.replace(tmp, DATA / "freshness-live.json")
        except OSError as e:
            print(f"探针结果落盘失败: {e}", file=sys.stderr)
    if a.human:
        mark = {"ok": "好", "warn": "注意", "alarm": "报警"}
        print(f"真相链探针 {result['at']}: {mark[result['level']]}")
        for c in result["checks"]:
            print(f"  [{mark[c['level']]}] {c['name']}: {c['detail']}")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return {"ok": 0, "warn": 1, "alarm": 2}[result["level"]]


if __name__ == "__main__":
    sys.exit(main())
