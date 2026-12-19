#!/usr/bin/env python3
"""任务链真源生产者: 把真实任务记录持续派生成 feed.tasks + 三省账本。

2026-12-19 工部急修。病根: feed.tasks 是 12-15 旧任务池原样保留、
tasksStale 写死 True, 没有任何生产者写新任务; sansheng-ledger.json
缺失, 三省流转计数恒未知。任务页因此永远停在 12-15。

真源只认显式任务记录, 不拿落盘活动冒充任务:
1. workers-live.json 派活登记 (register/heartbeat/finish)
   - 未结束 + 心跳 <=10 分钟 -> RUNNING / executing
   - 未结束 + 心跳过期     -> 停滞/待输入 / executing (明标未核实, 不假装在跑)
   - 已 finish             -> DONE / done
2. console-receipt/v1 回执 (receipts/*.json)
   - result=done + review pass/conditional -> DONE / done
   - result=done + review pending/缺        -> VERIFYING / review
   - result=blocked                         -> BLOCKED / dispatch
   回执 at 可能是自填未来时间, 证据时刻取 min(at, 文件 mtime)。

每轮 collector (30s) 调用 derive_tasks() 重算, tasksUpdatedAt 随轮前进;
tasksStale 只由最新证据年龄决定 (>30 分钟或无证据才 stale), 不写死。
旧任务池条目保留为历史 (history 标记进 statusNote), 排在新任务之后,
不冒充现况。sansheng 账本只在缺失或本生产者所写时覆盖, 不动人工账本。
"""
import json
import os
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
HOME = Path.home()
RUNNING_WINDOW_MS = 600_000          # 与干活人数同一口径: 心跳 10 分钟
FRESH_WINDOW_MS = 1_800_000          # 最新证据 30 分钟内算任务链新鲜
MAX_TASKS = 200                      # 空间 taskSchema 上限


def _parse_ms(s):
    if not isinstance(s, str) or not s:
        return None
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return int(dt.timestamp() * 1000)
    except Exception:
        return None


def _iso(ms):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000)) if ms else ""


def _trunc(s, n):
    s = " ".join(str(s or "").split())
    return s[:n]


def _task(tid, title, status, stage, owner, evidence, note, last_ms, reviewer=""):
    return {
        "id": _trunc(tid, 80) or "task-unknown",
        "title": _trunc(title, 120),
        "status": status,
        "stage": stage,
        "owner": _trunc(owner, 80),
        "reviewer": _trunc(reviewer, 80),
        "dependsOn": [], "writePaths": [], "acceptance": "",
        "evidence": _trunc(evidence, 1000),
        "testCommands": [],
        "statusNote": _trunc(note, 1000),
        "lastActivityAt": _iso(last_ms),
    }


def tasks_from_workers(doc, now_ms):
    out = []
    for w in (doc or {}).get("workers") or []:
        if not isinstance(w, dict):
            continue
        hb = _parse_ms(w.get("heartbeatAt") or w.get("startedAt") or "")
        fin = _parse_ms(w.get("finishedAt") or "")
        # 未来自填压回 now (刑部条件1): 不许未来心跳冒充在跑/假新鲜
        hb = min(hb, now_ms) if hb else hb
        fin = min(fin, now_ms) if fin else fin
        owner = w.get("name") or w.get("fn") or "未标"
        title = w.get("task") or w.get("id") or "未命名任务"
        if fin:
            out.append(_task(f"w-{w.get('id')}", title, "DONE", "done", owner,
                             "workers-live 派活登记已 finish",
                             f"登记结束于 {_iso(fin)}", fin))
        elif hb and now_ms - hb <= RUNNING_WINDOW_MS:
            out.append(_task(f"w-{w.get('id')}", title, "RUNNING", "executing", owner,
                             "workers-live 派活登记心跳",
                             f"心跳 {_iso(hb)} (10分钟内)", hb))
        elif hb:
            age_min = max(0, (now_ms - hb) // 60000)
            out.append(_task(f"w-{w.get('id')}", title, "停滞/待输入", "executing", owner,
                             "workers-live 派活登记心跳已过期",
                             f"心跳停在 {_iso(hb)} ({age_min}分钟前) 未收工, 状态未核实", hb))
    return out


def _receipt_task(doc, p, mtime_ms, now_ms):
    """单份回执 -> (task, task_id) 或 None。异常由调用方跳过计数 (条件A)。"""
    if not isinstance(doc, dict) or doc.get("schema") != "console-receipt/v1":
        return None
    tid = str(doc.get("task_id") or p.stem)
    at_ms = _parse_ms(doc.get("at") or "")
    ev_ms = min(at_ms, mtime_ms) if at_ms else mtime_ms
    ev_ms = min(ev_ms, now_ms)
    result, review = doc.get("result"), doc.get("review")
    raw_ev = doc.get("evidence")
    if isinstance(raw_ev, str):
        ev_list = [raw_ev]
    elif isinstance(raw_ev, list):
        ev_list = [x for x in raw_ev if isinstance(x, str)]
    else:
        ev_list = []
    ev = "、".join(ev_list) or p.name
    if result == "blocked":
        status, stage = "BLOCKED", "dispatch"
        note = _trunc(doc.get("note") or "回执标 blocked", 300)
    elif result == "done" and review in ("pass", "conditional"):
        status, stage, note = "DONE", "done", f"回执 done, 审查 {review}"
    elif result == "done":
        status, stage, note = "VERIFYING", "review", "回执 done, 审查未落结论"
    elif result in ("partial", "conditional"):
        status, stage = "VERIFYING", "review"
        note = f"回执 {result}: 部分完成/有条件, 待复核"
    else:
        return None
    t = _task(f"r-{tid}", tid, status, stage, doc.get("seat") or "未标",
              ev, note, ev_ms,
              reviewer="刑部" if review in ("pass", "conditional") else "")
    return t, tid


def tasks_from_receipts(receipt_dirs, now_ms):
    """返回 (tasks, skipped)。单份坏回执只跳过计数, 不拖垮整轮 (刑部条件3/5);
    跨目录同 task_id 取文件 mtime 最新者 (条件4/B)。"""
    cand, skipped = {}, 0
    for d in receipt_dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                mtime_ms = int(p.stat().st_mtime * 1000)
                t = _receipt_task(doc, p, mtime_ms, now_ms)
            except Exception:
                skipped += 1
                continue
            if t is None:
                skipped += 1
                continue
            prev = cand.get(t[1])
            if prev is None or mtime_ms >= prev[0]:  # 跨目录取 mtime 最新 (条件B口径)
                cand[t[1]] = (mtime_ms, t[0])
            continue
    return [t for _, t in cand.values()], skipped


def default_receipt_dirs():
    env = os.environ.get("CONSOLE_RECEIPTS_DIRS", "")
    if env:
        return [Path(x) for x in env.split(os.pathsep) if x]
    ws = Path(os.environ.get("MUSE_WORKSPACE", HOME / "workspace"))
    return sorted(ws.glob("frontend-*/receipts"))  # 不写死日期目录 (刑部条件4)


def derive_tasks(now_ms=None, workers_doc=None, receipt_dirs=None):
    """返回 (tasks, meta)。tasks 新证据在前; meta 含新鲜度判定。"""
    now_ms = now_ms or int(time.time() * 1000)
    if workers_doc is None:
        reg = Path(os.environ.get("WORKERS_LIVE", DATA / "workers-live.json"))
        try:
            workers_doc = json.loads(reg.read_text(encoding="utf-8")) if reg.exists() else {}
        except Exception:
            workers_doc = {}
    tasks = tasks_from_workers(workers_doc, now_ms)
    receipt_tasks, skipped = tasks_from_receipts(
        receipt_dirs if receipt_dirs is not None else default_receipt_dirs(), now_ms)
    tasks += receipt_tasks
    # 同 id 后到覆盖先到 (回执比登记更新时以回执为准), 再按证据时刻倒序
    by_id = {}
    for t in tasks:
        prev = by_id.get(t["id"])
        if prev is None or t["lastActivityAt"] >= prev["lastActivityAt"]:
            by_id[t["id"]] = t
    tasks = sorted(by_id.values(), key=lambda t: t["lastActivityAt"], reverse=True)
    newest_ms = max((_parse_ms(t["lastActivityAt"]) or 0 for t in tasks), default=0)
    stale = (not tasks) or (now_ms - newest_ms > FRESH_WINDOW_MS)
    meta = {
        "generatedAt": _iso(now_ms),
        "newestEvidenceAt": _iso(newest_ms),
        "stale": stale,
        "counts": {
            "total": len(tasks),
            "running": sum(1 for t in tasks if t["status"] == "RUNNING"),
            "verifying": sum(1 for t in tasks if t["status"] == "VERIFYING"),
            "blocked": sum(1 for t in tasks if t["status"] == "BLOCKED"),
            "stalled": sum(1 for t in tasks if t["status"] == "停滞/待输入"),
            "done": sum(1 for t in tasks if t["status"] == "DONE"),
        },
        "note": ("任务链真源: workers-live 派活登记 + console-receipt 回执, "
                 f"每30秒重算; 最新证据 {_iso(newest_ms) or '无'}"
                 + (" (超30分钟, 已过期明标)" if stale else "")
                 + (f"; 跳过坏回执 {skipped} 份" if skipped else "")),
    }
    return tasks, meta


_FIELD_LIMITS = {"id": 80, "title": 120, "owner": 80, "reviewer": 80,
                 "acceptance": 500, "evidence": 1000, "statusNote": 1000,
                 "lastActivityAt": 40, "branch": 200, "worktree": 400,
                 "diffSummary": 2000, "previewUrl": 500}
_HISTORY_CAP = 100


def merge_with_history(new_tasks, old_tasks):
    """新任务在前, 旧条目作历史保留: 全字段按空间 schema 截断、活跃状态
    降级、中性标记、限量防永久累积挤占上限 (刑部条件2)。"""
    new_ids = {t["id"] for t in new_tasks}
    history = []
    for t in old_tasks or []:
        if not isinstance(t, dict) or not isinstance(t.get("id"), str):
            continue
        if t["id"] in new_ids:
            continue
        t = dict(t)
        for k, v in list(t.items()):
            if k in _FIELD_LIMITS or k in ("status", "stage"):
                if v is None:
                    t[k] = ""
                elif not isinstance(v, str):
                    t[k] = str(v) if isinstance(v, (int, float)) else ""
        if isinstance(t.get("stage"), str):
            t["stage"] = t["stage"][:40]
        _la = _parse_ms(t.get("lastActivityAt") or "")
        if _la and _la > int(time.time() * 1000):
            t["lastActivityAt"] = _iso(int(time.time() * 1000))
        for k, lim in _FIELD_LIMITS.items():
            if isinstance(t.get(k), str):
                t[k] = t[k][:lim]
        for k in ("dependsOn", "writePaths", "testCommands", "filesModified"):
            if isinstance(t.get(k), list):
                t[k] = [str(x)[:400] for x in t[k][:30]]
        if t.get("status") in ("RUNNING", "VERIFYING", "MERGING"):
            t["status"] = "停滞/待输入"  # 历史条目不许冒充活跃
        cur = str(t.get("statusNote") or "")
        if "历史条目" not in cur:
            t["statusNote"] = ("历史条目(真源已无此记录, 状态未核实)"
                               + ("; " + cur if cur else ""))[:1000]
        history.append(t)
        if len(history) >= _HISTORY_CAP:
            break
    return (new_tasks + history)[:MAX_TASKS]


def write_sansheng_ledger(tasks, meta, ledger_path=None):
    """把派生任务写进三省账本供 sansheng.py 算流转计数。
    返回 (written, note)。人工账本 (dict 且 source 非 task_chain) 不覆盖;
    损坏/非 dict 账本备份改名后重写并明标, 不永不自愈 (刑部条件6)。"""
    ledger_path = Path(ledger_path or DATA / "sansheng-ledger.json")
    note = ""
    if ledger_path.exists():
        try:
            old = json.loads(ledger_path.read_text(encoding="utf-8"))
        except Exception:
            old = None
        if isinstance(old, dict) and old.get("source") != "task_chain":
            # 无 source 也按人工账本保护, 不静默覆盖 (刑部二轮条件D)
            return False, "三省账本非本生产者所写(人工账本), 未覆盖"
        if not isinstance(old, dict):
            bak = ledger_path.with_name(
                ledger_path.name + f".corrupt-{int(time.time())}")
            try:
                os.replace(ledger_path, bak)
                note = f"三省账本损坏已备份 {bak.name} 后重写"
            except OSError as e:
                return False, f"三省账本损坏且备份失败({type(e).__name__})"
    doc = {"schema": "sansheng-ledger/v1", "source": "task_chain",
           "generatedAt": meta["generatedAt"], "tasks": tasks}
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = ledger_path.with_name(ledger_path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ledger_path)
    return True, note


def selftest():
    now = _parse_ms("2026-12-19T00:10:00Z")
    workers = {"workers": [
        {"id": "a", "name": "工部", "task": "正在干", "heartbeatAt": "2026-12-19T00:09:00Z"},
        {"id": "b", "name": "工部", "task": "心跳过期", "heartbeatAt": "2026-12-18T20:00:00Z"},
        {"id": "c", "name": "刑部", "task": "已结束", "heartbeatAt": "2026-12-19T00:00:00Z",
         "finishedAt": "2026-12-19T00:05:00Z"},
    ]}
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "r1.json"
        rp.write_text(json.dumps({"schema": "console-receipt/v1", "task_id": "x1",
                                  "seat": "工部", "result": "done", "review": "pass",
                                  "evidence": ["x.md"], "at": "2027-01-01T00:00:00Z"}))
        os.utime(rp, (now / 1000 - 60, now / 1000 - 60))
        tasks, meta = derive_tasks(now, workers, [td])
        by = {t["id"]: t for t in tasks}
        assert by["w-a"]["status"] == "RUNNING" and by["w-a"]["stage"] == "executing"
        assert by["w-b"]["status"] == "停滞/待输入", by["w-b"]
        assert by["w-c"]["status"] == "DONE"
        assert by["r-x1"]["status"] == "DONE"
        assert by["r-x1"]["lastActivityAt"] <= _iso(now), "未来 at 必须被 mtime 压回"
        assert meta["stale"] is False and meta["counts"]["running"] == 1
        # 无证据 -> stale
        tasks2, meta2 = derive_tasks(now, {"workers": []}, [])
        assert tasks2 == [] and meta2["stale"] is True
        # 历史合并上限
        merged = merge_with_history(tasks, [{"id": f"old{i}", "status": "DONE"}
                                            for i in range(300)])
        assert len(merged) == len(tasks) + _HISTORY_CAP and "历史条目" in merged[-1]["statusNote"]
        # 账本: 缺失可写, 人工账本不覆盖
        lp = Path(td) / "sansheng-ledger.json"
        assert write_sansheng_ledger(tasks, meta, lp)[0] is True
        assert write_sansheng_ledger(tasks, meta, lp)[0] is True  # 自己的可覆盖
        lp.write_text(json.dumps({"tasks": [], "source": "human"}))
        assert write_sansheng_ledger(tasks, meta, lp)[0] is False
        # 条件6: 损坏/list 账本备份重写自愈
        lp.write_text("{坏了")
        ok, note = write_sansheng_ledger(tasks, meta, lp)
        assert ok and "损坏" in note and list(Path(td).glob("*.corrupt-*"))
        lp.write_text("[1,2]")
        assert write_sansheng_ledger(tasks, meta, lp)[0] is True
        # 条件1: 未来心跳/收工压回
        fut = {"workers": [
            {"id": "f1", "name": "工部", "task": "未来心跳",
             "heartbeatAt": "2026-12-19T05:10:00Z"},
            {"id": "f2", "name": "工部", "task": "未来收工",
             "heartbeatAt": "2026-12-19T00:09:00Z",
             "finishedAt": "2026-12-19T05:10:00Z"}]}
        ft, _ = derive_tasks(now, fut, [])
        assert all(t["lastActivityAt"] <= _iso(now) for t in ft), ft
        # 条件3+5: 坏 evidence/partial/坏JSON 不拖垮整轮
        rd = Path(td) / "receipts"; rd.mkdir()
        (rd / "bad-ev.json").write_text(json.dumps(
            {"schema": "console-receipt/v1", "task_id": "be", "seat": "工部",
             "result": "done", "review": "pass", "evidence": [123, "ok.md"]}))
        (rd / "partial.json").write_text(json.dumps(
            {"schema": "console-receipt/v1", "task_id": "pt", "seat": "工部",
             "result": "partial"}))
        (rd / "broken.json").write_text("{nope")
        rt, rmeta = derive_tasks(now, {"workers": []}, [rd])
        rby = {t["id"]: t for t in rt}
        assert rby["r-be"]["status"] == "DONE" and rby["r-pt"]["status"] == "VERIFYING"
        assert "跳过坏回执 1 份" in rmeta["note"], rmeta["note"]
        # 条件2: 历史超长截断+活跃降级+中性标记
        hist = merge_with_history([], [{"id": "h1", "title": "x" * 500,
                                        "owner": "y" * 200, "evidence": "z" * 3000,
                                        "status": "RUNNING"}])
        assert len(hist[0]["title"]) <= 120 and len(hist[0]["evidence"]) <= 1000
        assert hist[0]["status"] == "停滞/待输入" and "历史条目" in hist[0]["statusNote"]
        # 二轮A: evidence 非 list 不崩不乱码
        rd2 = Path(td) / "r2"; rd2.mkdir()
        (rd2 / "n.json").write_text(json.dumps(
            {"schema": "console-receipt/v1", "task_id": "ne", "result": "done",
             "review": "pass", "evidence": 123}))
        (rd2 / "s.json").write_text(json.dumps(
            {"schema": "console-receipt/v1", "task_id": "se", "result": "done",
             "review": "pass", "evidence": "report.md"}))
        at2, _ = derive_tasks(now, {"workers": []}, [rd2])
        aby = {t["id"]: t for t in at2}
        assert aby["r-ne"]["status"] == "DONE" and aby["r-se"]["evidence"] == "report.md"
        # 二轮B: 新日期目录可扫 + 跨目录同 id 取 mtime 最新
        ws = Path(td) / "ws"
        for day, res in (("frontend-20261218", "blocked"), ("frontend-20261219", "done")):
            dd = ws / day / "receipts"; dd.mkdir(parents=True)
            fp = dd / "same.json"
            fp.write_text(json.dumps({"schema": "console-receipt/v1",
                                      "task_id": "same", "result": res,
                                      "review": "pass", "at": "2026-12-18T00:00:00Z"}))
        os.utime(ws / "frontend-20261218/receipts/same.json", (now/1000-3600,)*2)
        os.utime(ws / "frontend-20261219/receipts/same.json", (now/1000-60,)*2)
        os.environ["MUSE_WORKSPACE"] = str(ws)
        try:
            bt, _ = derive_tasks(now, {"workers": []})  # 默认目录扫描, 不自刻 glob
        finally:
            del os.environ["MUSE_WORKSPACE"]
        assert len(bt) == 1 and bt[0]["status"] == "DONE", bt
        # 二轮C: 历史 stage/未来时间/int/id-list
        hist2 = merge_with_history([], [
            {"id": ["bad"], "status": "DONE"},
            {"id": "h2", "stage": "s" * 500, "owner": 123,
             "lastActivityAt": "2027-01-01T00:00:00Z", "status": "DONE"}])
        assert len(hist2) == 1 and len(hist2[0]["stage"]) <= 40
        assert hist2[0]["lastActivityAt"] <= _iso(int(time.time() * 1000))
        hist3 = merge_with_history([], [{"id": "h3", "stage": ["x"],
                                         "title": {"a": 1}, "evidence": ["e"],
                                         "status": "DONE"}])
        assert all(isinstance(hist3[0][k], str)
                   for k in ("stage", "title", "evidence")), hist3
        # 二轮D: 无 source dict 账本不覆盖
        lp.write_text(json.dumps({"tasks": [{"id": "human1"}]}))
        ok, note = write_sansheng_ledger(tasks, meta, lp)
        assert ok is False and "未覆盖" in note
    print("task_chain selftest ok")


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        selftest()
    else:
        tasks, meta = derive_tasks()
        print(json.dumps({"meta": meta, "tasks": tasks[:5]}, ensure_ascii=False, indent=1))
