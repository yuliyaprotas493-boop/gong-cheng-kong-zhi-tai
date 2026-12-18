#!/usr/bin/env python3
"""派活登记工具: 谁真在干活, 登记了 collector 才算数 (干活显示单链)。

collector.py 的 muse 源只认 backend/data/workers-live.json 里未结束且心跳
10 分钟内的登记为 running; 报告落盘只是活动证据, 不算人数。派活方负责:
  开工   workers.py register --id <路id> --name <中文名> --fn <部门> --task <任务> [--model Muse]
  干活中 workers.py heartbeat --id <路id>   (至少每 10 分钟一次, 否则过期不显示)
  收工   workers.py finish --id <路id>
  查看   workers.py list
登记表路径默认 backend/data/workers-live.json, 环境变量 WORKERS_LIVE 可覆盖。
写入走文件锁 + 原子替换, 多路并发登记不互相覆盖。--selftest 用临时文件
验证 register→heartbeat→finish 后 collector 口径的 running 变化, 不动真登记表。
"""
import argparse, fcntl, json, os, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT = HERE.parent / "data" / "workers-live.json"
HEARTBEAT_TTL_SEC = 600  # 与 collector.muse_sessions 的 10 分钟口径一致


def registry_path():
    return Path(os.environ.get("WORKERS_LIVE", DEFAULT))


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _load(path):
    if not path.exists():
        return {"workers": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("workers"), list):
            return doc
        raise ValueError("登记表形状不对 (缺 workers 列表)")
    except Exception as e:
        # 损坏不许静默吞掉再被下一次写入覆盖: 先备份原文件留证, 大声报,
        # 再以空表继续 (登记真源丢了要看得见, 不能装没人登记)。
        bak = path.with_name(path.name + ".corrupt-" +
                             time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        try:
            bak.write_bytes(path.read_bytes())
            where = str(bak)
        except OSError:
            where = "(备份失败)"
        print(f"workers.py 警告: 登记表损坏 ({e}), 原文件已备份到 {where}, "
              f"本次以空表继续", file=sys.stderr)
        return {"workers": []}


def _mutate(path, fn):
    """持锁读-改-原子写, 返回 fn(doc) 的返回值。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = _load(path)
        result = fn(doc)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return result


def _find(doc, wid):
    for w in doc["workers"]:
        if w.get("id") == wid:
            return w
    return None


def register(path, wid, name, fn, task, model="Muse", seat=0, cwd=""):
    def apply(doc):
        w = _find(doc, wid)
        if w is None:
            w = {"id": wid, "startedAt": now_iso()}
            doc["workers"].append(w)
        # 重登记同一路 = 续命并更新任务, startedAt 保留首次
        w.update({"name": name, "fn": fn, "task": task, "model": model,
                  "seat": seat, "cwd": cwd, "heartbeatAt": now_iso()})
        w.pop("finishedAt", None)
        return dict(w)
    return _mutate(path, apply)


def heartbeat(path, wid):
    def apply(doc):
        w = _find(doc, wid)
        if w is None:
            raise SystemExit(f"未登记的 id: {wid} (先 register)")
        if w.get("finishedAt"):
            raise SystemExit(f"已结束的 id: {wid} (重新开工请 register)")
        w["heartbeatAt"] = now_iso()
        return dict(w)
    return _mutate(path, apply)


def finish(path, wid):
    def apply(doc):
        w = _find(doc, wid)
        if w is None:
            raise SystemExit(f"未登记的 id: {wid}")
        w["finishedAt"] = now_iso()
        return dict(w)
    return _mutate(path, apply)


def status_of(w, now=None):
    if w.get("finishedAt"):
        return "finished"
    hb = w.get("heartbeatAt") or w.get("startedAt") or ""
    try:
        hb_ms = time.mktime(time.strptime(hb, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except Exception:
        return "expired"
    return "running" if (now or time.time()) - hb_ms <= HEARTBEAT_TTL_SEC else "expired"


def selftest():
    """隔离自测: 临时登记表 + 空工作区, 核 collector 口径 running 变化。"""
    with tempfile.TemporaryDirectory() as td:
        reg = Path(td) / "workers-live.json"
        os.environ["WORKERS_LIVE"] = str(reg)
        os.environ["MUSE_WORKSPACE"] = td  # 空目录, 无落盘活动干扰
        sys.path.insert(0, str(HERE))
        import collector

        def running_ids():
            sessions, _ = collector.muse_sessions()
            return [s["sessionId"] for s in sessions if s["state"] == "running"]

        assert running_ids() == [], "空登记表不应有 running"
        register(reg, "selftest", "自测路", "工部", "登记工具自测")
        assert running_ids() == ["muse:selftest"], running_ids()
        heartbeat(reg, "selftest")
        assert running_ids() == ["muse:selftest"]
        # 心跳过期 (改旧 11 分钟) -> 不再算 running
        doc = _load(reg)
        doc["workers"][0]["heartbeatAt"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 660))
        reg.write_text(json.dumps(doc), encoding="utf-8")
        assert running_ids() == [], "心跳过期不应算 running"
        heartbeat(reg, "selftest")  # 心跳续上恢复
        assert running_ids() == ["muse:selftest"]
        finish(reg, "selftest")
        assert running_ids() == [], "已结束不应算 running"
        w = _load(reg)["workers"][0]
        assert w["finishedAt"] and status_of(w) == "finished"
        # 登记表损坏: 必须备份原文件, 不许静默吞掉
        reg.write_text("{坏掉的json", encoding="utf-8")
        assert _load(reg) == {"workers": []}
        baks = list(Path(td).glob("workers-live.json.corrupt-*"))
        assert len(baks) == 1 and "坏掉" in baks[0].read_text(encoding="utf-8"), baks
    print("workers.py selftest OK: register→running, 心跳过期→不算, heartbeat→恢复, finish→不算")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--selftest", action="store_true", help="临时文件自测, 不动真登记表")
    sub = ap.add_subparsers(dest="cmd")
    for cmd in ("register", "heartbeat", "finish", "list"):
        p = sub.add_parser(cmd)
        if cmd != "list":
            p.add_argument("--id", required=True, help="路 id, 同一路固定不变")
        if cmd == "register":
            p.add_argument("--name", required=True, help="中文名, 界面上显示这个")
            p.add_argument("--fn", required=True, help="部门/职能, 如 工部")
            p.add_argument("--task", required=True, help="正在干的任务一句话")
            p.add_argument("--model", default="Muse")
            p.add_argument("--seat", type=int, default=0)
            p.add_argument("--cwd", default="")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    path = registry_path()
    if a.cmd == "register":
        print(json.dumps(register(path, a.id, a.name, a.fn, a.task, a.model, a.seat, a.cwd),
                         ensure_ascii=False))
    elif a.cmd == "heartbeat":
        print(json.dumps(heartbeat(path, a.id), ensure_ascii=False))
    elif a.cmd == "finish":
        print(json.dumps(finish(path, a.id), ensure_ascii=False))
    elif a.cmd == "list":
        doc = _load(path)
        for w in doc["workers"]:
            print(f"{status_of(w):8} {w.get('id')} {w.get('name')} [{w.get('fn')}] "
                  f"{w.get('task')} 心跳={w.get('heartbeatAt')}"
                  + (f" 结束={w['finishedAt']}" if w.get("finishedAt") else ""))
        if not doc["workers"]:
            print("(登记表为空)")
    else:
        ap.print_help()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
