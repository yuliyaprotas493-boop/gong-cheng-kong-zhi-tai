#!/usr/bin/env python3
"""Free OpenCode dispatch; shared pools cool down before further assignment.

A limit observed during an Agent run does not prove that no tools ran. Only
explicitly retry_safe tasks may be replayed on a different authorized pool.
All other failed runs retain their result for inspection/checkpoint recovery.
No paid fallback or cross-platform execution is implied by this module.
"""
import json
import subprocess
import sys
import time
import pathlib
import concurrent.futures
import datetime
import os as _os
import fcntl
import tempfile
from collections import deque

HERE = pathlib.Path(__file__).parent
BIN = str(pathlib.Path.home() / ".opencode/bin/opencode")
ZERO_RETENTION = {"deepseek-v4.1-flash-free", "hy4-flash-free", "mimo-v2.6-flash-free"}
OWN_BUCKET = set(filter(None, _os.environ.get("DISPATCH_OWN_BUCKET", "").split(",")))
EXCLUDE = set(filter(None, _os.environ.get("DISPATCH_EXCLUDE", "").split(",")))
MAX_CONC, STAGGER = 3, 0.5


def free_models():
    p = subprocess.run(["curl", "-fsS", "-m", "20", "https://opencode.ai/zen/v1/models"],
                       capture_output=True, text=True, check=True)
    ids = [m["id"] for m in json.loads(p.stdout)["data"]]
    return list(dict.fromkeys(i for i in ids if isinstance(i, str) and i.endswith("-free") and i not in EXCLUDE))


def bucket(m):
    return m if m in OWN_BUCKET else "shared"


def load_state():
    p = HERE / "state.json"
    return json.loads(p.read_text()) if p.exists() else {"parked": {}, "usage": {}}


def atomic_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with _os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=1)
            out.flush()
            _os.fsync(out.fileno())
        _os.replace(tmp, path)
    finally:
        if _os.path.exists(tmp):
            _os.unlink(tmp)


def save_state(s):
    atomic_json(HERE / "state.json", s)


def pick(models, state, sensitive, excluded_pools=()):
    now = time.time()
    pool = [m for m in models if bucket(m) not in excluded_pools and state["parked"].get(bucket(m), 0) <= now]
    if sensitive:
        pool = [m for m in pool if m in ZERO_RETENTION]
    pool.sort(key=lambda m: (0 if m in OWN_BUCKET else 1, state["usage"].get(bucket(m), 0)))
    return pool[0] if pool else None


def run_one(task, model):
    t0 = time.time()
    try:
        p = subprocess.run([BIN, "run", "-m", f"opencode/{model}", task["prompt"]],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        out = (p.stdout + p.stderr)[-4000:]
        # Only classify a failed CLI invocation as quota-limited. Successful
        # model text may itself contain a discussion of HTTP 429.
        limited = p.returncode != 0 and ("429" in p.stderr or "FreeUsageLimit" in out or "FreeTierError" in out)
        return {"id": task["id"], "model": model, "bucket": bucket(model), "ok": p.returncode == 0 and not limited,
                "limited": limited, "secs": round(time.time() - t0, 1), "tail": out[-800:]}
    except Exception as e:
        return {"id": task["id"], "model": model, "bucket": bucket(model), "ok": False,
                "limited": False, "secs": round(time.time() - t0, 1), "tail": str(e)[:300]}


def next_reset():
    # Conservative historical default for this adapter only. Actual reset time
    # must be supplied by an authoritative provider adapter when available.
    return (datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            + datetime.timedelta(days=1)).timestamp()


def dispatch_batch(tasks, models, state, runner=run_one, persist=save_state, stagger=STAGGER, record=lambda result: None):
    """Bounded feedback-driven scheduling. At most one in-flight call per pool.

    Retain original result order and every attempt. Reserve/persist a slot
    before launch; park a limited pool before submitting more work. A task
    without an eligible pool remains explicitly resource-waiting.
    """
    if not isinstance(tasks, list) or any(not isinstance(t, dict) or not isinstance(t.get("id"), str)
            or not t["id"] or not isinstance(t.get("prompt"), str) for t in tasks):
        raise ValueError("tasks require nonempty string id and string prompt")
    if len({t["id"] for t in tasks}) != len(tasks):
        raise ValueError("duplicate task ID in batch")
    waiting = deque(range(len(tasks)))
    histories = [[] for _ in tasks]
    final = [None for _ in tasks]
    active = {}
    with concurrent.futures.ThreadPoolExecutor(MAX_CONC) as ex:
        while waiting or active:
            busy = {p for _, p in active.values()}
            for _ in range(len(waiting)):
                if len(active) >= MAX_CONC:
                    break
                i = waiting.popleft()
                t = tasks[i]
                tried = {r["bucket"] for r in histories[i]}
                m = pick(models, state, t.get("sensitive", False), tried | busy)
                if not m:
                    if pick(models, state, t.get("sensitive", False), tried):
                        waiting.append(i)
                    else:
                        final[i] = {"id": t["id"], "ok": False, "limited": bool(histories[i]),
                                    "state": "resource_waiting", "tail": "没有符合授权与额度条件的免费资源，等待恢复或其他平台接续",
                                    "attempts": histories[i]}
                    continue
                p = bucket(m)
                state["usage"][p] = state["usage"].get(p, 0) + 1
                persist(state)
                active[ex.submit(runner, t, m)] = (i, p)
                busy.add(p)
                if stagger:
                    time.sleep(stagger)
            if not active:
                continue
            done, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
            for f in done:
                i, p = active.pop(f)
                t = tasks[i]
                try:
                    result = f.result()
                except Exception as exc:
                    result = {"id": t["id"], "ok": False, "limited": False, "tail": str(exc)[:300]}
                result = {**result, "bucket": p}
                histories[i].append(result)
                record(result)
                if result.get("limited"):
                    state["parked"][p] = max(state["parked"].get(p, 0), next_reset())
                    persist(state)
                    if t.get("retry_safe") is True:
                        waiting.append(i)
                        continue
                final[i] = {**result, "state": "completed" if result.get("ok") else "needs_review",
                            "attempts": histories[i]}
    return final


def main():
    # One scheduler instance per local shared quota state; serialize competing
    # invocations to avoid lost cooldowns and oversubscription across processes.
    with open(HERE / ".dispatch.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        s = load_state()
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        if s.get("day") != today:
            s = {"day": today, "parked": s.get("parked", {}), "usage": {}}
        models = free_models()
        if sys.argv[1:2] == ["status"]:
            print(json.dumps({"free_models": models, "max_conc": MAX_CONC,
                              "parked": s["parked"], "usage_today": s["usage"],
                              "channels_file": "channels.json"}, ensure_ascii=False, indent=1))
            return
        tasks = json.loads(pathlib.Path(sys.argv[2]).read_text())
        with open(HERE / "ledger.jsonl", "a", encoding="utf-8") as fh:
            def record(result):
                fh.write(json.dumps({**result, "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}, ensure_ascii=False) + "\n")
                fh.flush()
                _os.fsync(fh.fileno())
            results = dispatch_batch(tasks, models, s, record=record)
        save_state(s)
        atomic_json(HERE / "status.json", {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "free_models": models, "results": results, "usage_today": s["usage"], "parked": s["parked"]})
        print(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
