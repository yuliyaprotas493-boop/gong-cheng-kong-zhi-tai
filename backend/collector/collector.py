#!/usr/bin/env python3
"""统一审批/提问/会话实时态收集器 (HUD 移植 E/E2, Apache-2.0 设计参考 jazzenchen/agent-hud-open, 代码自写).
只读本机各 Agent 日志/DB/注册表 + hook-inbox, 产出控制台可读 JSON. 不读任何凭据文件.
2026-12-17 工部加实时溢出侦听 (机制借鉴 scherff, 不搬代码不引依赖): 逐家解析时识别
额度耗尽错误形态, 命中即去重落 quota-hit-live.json + waitingForYou 出换通道告警卡,
不等 300s 额度轮询; --watch 期间另以 --listen 步长快侦听转写本指纹, 一落盘提前全扫.
用法: collector.py [--out sessions-live.json] [--watch 秒] [--listen 秒] [--max-age-hours 168]
"""
import argparse, hashlib, json, os, re, sqlite3, sys, time, stat
from datetime import datetime
from collections import Counter

import quota_evidence as qe
from pathlib import Path

HOME = Path.home()
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hud"))
try:
    import bots_map  # 席位↔BOT档案↔cwd 映射 (同仓模块, 只读)
except Exception:
    bots_map = None
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
INBOX = Path(os.environ.get("CONSOLE_HOOK_INBOX", DATA / "hook-inbox"))
QODER_CN_DIR = Path(os.environ.get("QODERCN_CONFIG_DIR", HOME / ".qoder-cn"))
NOW = lambda: int(time.time() * 1000)

def iso(ms):
    if not ms: return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000))

def trunc(s, n=160):
    if not isinstance(s, str): return None
    s = " ".join(s.split())
    return s[:n] + ("…" if len(s) > n else "")

def recent_files(glob, max_age_h, limit=12):
    cutoff = time.time() - max_age_h * 3600
    fs = []
    for p in HOME.glob(glob):
        try:
            st = p.stat()
            if stat.S_ISREG(st.st_mode) and st.st_mtime >= cutoff:
                fs.append((st.st_mtime, p))
        except OSError:
            continue  # rotating logs must not abort the entire scan
    return [p for _, p in sorted(fs, key=lambda x: x[0], reverse=True)[:limit]]


def read_jsonl(p, tail_bytes=6_000_000):
    """Stream records within the existing tail window instead of materializing a list."""
    try:
        with p.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size > tail_bytes:
                offset = size - tail_bytes
                f.seek(offset - 1)
                if f.read(1) != b"\n":
                    f.readline()
            for raw in f:
                try:
                    row = json.loads(raw)
                    if isinstance(row, dict):
                        yield row
                except (ValueError, UnicodeDecodeError):
                    continue
    except OSError:
        return


def timestamp_ms(ts):
    """Honor timezone offsets and subsecond precision; naive timestamps stay local."""
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, TypeError, OverflowError, OSError):
        return 0

def state_from_age(last_ms, completed=False):
    if completed: return "idle", "completion-event"
    if not last_ms: return "unknown", "no-timestamp"
    age = NOW() - last_ms
    if age < 120_000: return "running", "activity<2m(inferred)"
    if age < 1_800_000: return "unverified", "quiet 2-30m(HUD rule)"
    return "idle", "quiet>30m(HUD rule)"

def plan_norm(todos):
    if not isinstance(todos, list) or not todos: return None
    steps = []
    for t in todos:
        if isinstance(t, dict):
            steps.append({"content": trunc(t.get("content") or t.get("step") or t.get("title"), 120),
                          "status": t.get("status") or ("completed" if t.get("completed") else "pending")})
    if not steps: return None
    done = sum(1 for s in steps if s["status"] in ("completed", "done"))
    cur = next((i + 1 for i, s in enumerate(steps) if s["status"] in ("in_progress", "running")), None)
    return {"total": len(steps), "done": done, "current": cur, "steps": steps}

def jump(agent, sid, cwd):
    cmds = {
        "claude-code": f"claude --resume {sid}",
        "codex": f"codex resume {sid}",
        "opencode": f"opencode --session {sid}",
        "qoder": f"qodercli --resume {sid}",
        "qoder-cn": f"QODERCN_CONFIG_DIR={QODER_CN_DIR} qoderclicn --resume {sid}",
    }
    if agent in cmds:
        return {"kind": "command", "command": cmds[agent], "cwd": cwd, "verified": agent in ("opencode", "qoder")}
    return {"kind": "none", "command": None, "cwd": cwd, "verified": False,
            "note": "zcode --help 本机无输出, 跳回命令未核实, 只给 sessionId"}

# ---------- 实时溢出侦听 (机制借鉴 scherff transcript tail→usage_limit_reached 即出卡;
# 只借机制, 逐家形态实测为准; 认不出的形状宁可不判, 瞬时限速≠额度耗尽不误报掉席) ----------
USAGE_LIMIT_RES = [
    ("usage_limit_reached", re.compile(r"usage[\s_-]?limit[\s_-]?(reached|exceeded)", re.I)),
    ("limit_reached_usage", re.compile(r"limit[\s_-]?(reached|exceeded)[\s_-]*.{0,40}usage", re.I)),
    ("billing_window_limit", re.compile(r"reached\s+(your\s+)?(weekly|monthly|five[\s-]?hour|5[\s-]?hour|session|usage|billing)[\s_-]{0,12}(usage)?\s*limit", re.I)),
    ("quota_exhausted", re.compile(r"quota[\s_-]?(exceeded|exhausted|depleted)", re.I)),
    ("current_quota_exceeded", re.compile(r"exceeded\s+your\s+current\s+quota", re.I)),
    ("insufficient_balance", re.compile(r"insufficient\s+(quota|balance|credits)", re.I)),
    ("window_quota", re.compile(r"(weekly|5h|five[\s-]?hour|monthly)\s+(window\s+)?(quota|limit)", re.I)),
    ("quota_cn", re.compile(r"(额度|配额)(已|)(耗尽|用完|超限|不足)")),
    ("limit_reached_cn", re.compile(r"已(达到|触达|超出).{0,8}(使用|额度|配额)(上限|限额)")),
]
# 只有这些弱匹配且没有强形态时不判 (瞬时 429/限速稍后自愈, 不该触发换席)
USAGE_WEAK_RES = [re.compile(r"\b429\b"), re.compile(r"rate[\s_-]?limit", re.I)]

def usage_limit_kind(blob):
    """错误形态归因: 命中返回口径标签, 未命中返回 None (调用方不判不误报)。"""
    if not blob:
        return None
    t = str(blob)
    for label, rx in USAGE_LIMIT_RES:
        if rx.search(t):
            return label
    return None

def _claude_like_api_hit(o):
    """claude 同构 transcript 的溢出行: isApiErrorMessage + error/displayErrorCode/errorDetails."""
    if not isinstance(o, dict) or not o.get("isApiErrorMessage"):
        return None
    blob = " ".join(str(o.get(k) or "") for k in ("error", "displayErrorCode", "errorDetails"))
    kind = usage_limit_kind(blob) or usage_limit_kind(str(o.get("apiError") or ""))
    if not kind:
        return None
    return {"uuid": o.get("uuid") or f"ts-{o.get('timestamp')}", "ts": o.get("timestamp"),
            "kind": kind, "text": " ".join(blob.split())[:200]}

def _codex_event_hit(pl):
    """codex rollout: task_complete 带 error / error 事件的 usage limit 消息."""
    t = (pl or {}).get("type")
    err = (pl or {}).get("error")
    msg = str((err or {}).get("message") if isinstance(err, dict) else err or pl.get("message") or "")
    if t not in ("task_complete", "error") or not msg:
        return None
    kind = usage_limit_kind(msg)
    if not kind:
        return None
    return {"uuid": pl.get("id") or f"ts-{t}-{abs(hash(msg))%10**8}", "ts": None,
            "kind": kind, "text": " ".join(msg.split())[:200]}

def _db_error_hit(blob, uuid):
    kind = usage_limit_kind(blob)
    if not kind:
        return None
    return {"uuid": uuid, "ts": None, "kind": kind, "text": " ".join(str(blob).split())[:200]}

def _err_hash(s):
    """DB 行没有稳定 id 时用内容哈希做去重键 (同文错误合并, 不逐轮虚增告警)。"""
    return "h" + hashlib.sha1(str(s).encode("utf-8", "replace")).hexdigest()[:12]


# ---------- Claude / Qoder 同构 transcript ----------
def parse_claude_like(agent, p):
    rows = read_jsonl(p)
    sid = cwd = model = title = None
    last_ms = 0; tokens = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    credits = 0.0; cost = None; changed = {}; plan = None
    calls = {}; results = set(); completed = False; last_tool = None
    quota_hits = []
    for o in rows:
        if not isinstance(o, dict): continue
        sid = o.get("sessionId") or sid; cwd = o.get("cwd") or cwd
        ts = o.get("timestamp")
        if isinstance(ts, (int, float)): last_ms = max(last_ms, int(ts))
        elif isinstance(ts, str):
            last_ms = max(last_ms, timestamp_ms(ts))
        hit = _claude_like_api_hit(o)
        if hit:
            quota_hits.append({**hit, "ts": ts}); quota_hits = quota_hits[-5:]
        if o.get("type") == "last-prompt" and o.get("lastPrompt"): title = trunc(o["lastPrompt"], 120)
        if o.get("type") == "cost-state": cost = o.get("totalCostUSD")
        if o.get("type") == "runtime-config" and o.get("model"): model = o["model"]
        m = o.get("message") or {}
        if not isinstance(m, dict): continue
        if m.get("model") and m["model"] != "<synthetic>": model = m["model"]
        u = m.get("usage") or {}
        if isinstance(u, dict):
            tokens["input"] += u.get("input_tokens") or 0
            tokens["output"] += u.get("output_tokens") or 0
            tokens["cacheRead"] += u.get("cache_read_input_tokens") or 0
            tokens["cacheWrite"] += u.get("cache_creation_input_tokens") or 0
            credits += u.get("credits") or 0
        c = m.get("content")
        if isinstance(c, str) and m.get("role") == "user" and not title: title = trunc(c, 120)
        if isinstance(c, list):
            for b in c:
                if not isinstance(b, dict): continue
                if b.get("type") == "tool_result": results.add(b.get("tool_use_id"))
                if b.get("type") == "tool_use":
                    name, inp = b.get("name"), b.get("input") or {}
                    calls[b.get("id")] = (name, inp); last_tool = name; completed = False
                    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") and isinstance(inp, dict):
                        fp = inp.get("file_path") or inp.get("notebook_path")
                        if fp: changed[fp] = name.lower()
                    if name == "TodoWrite" and isinstance(inp, dict):
                        plan = plan_norm(inp.get("todos")) or plan
        if o.get("type") == "assistant" and m.get("stop_reason") == "end_turn": completed = True
    if not sid: sid = p.stem
    if not last_ms: last_ms = int(p.stat().st_mtime * 1000)
    pending = []
    for cid, (name, inp) in calls.items():
        if cid in results or name not in ("AskUserQuestion", "ExitPlanMode"): continue
        kind = "question" if name == "AskUserQuestion" else "plan"
        answerable = agent == "claude-code" or (agent == "zcode" and kind == "question")
        pending.append({
            "id": f"{agent}:{sid}:{cid}", "kind": kind, "agent": agent, "sessionId": sid,
            "summary": trunc((inp.get("questions") or [{}])[0].get("question") if kind == "question"
                             else (inp.get("plan") or "").split("\n")[0], 200),
            "questions": inp.get("questions") if kind == "question" else None,
            "plan": trunc(inp.get("plan"), 4000) if kind == "plan" else None,
            "createdAt": iso(last_ms), "answerable": answerable,
            "answerHow": "hook PermissionRequest 回写(需装 hook_receiver)" if answerable
                         else "HUD 标 unanswerable: 只能回原客户端答, 用 jump 命令跳回",
            "evidence": "transcript tool_use 无 tool_result"})
    state, ev = ("waiting", "unresolved AskUserQuestion/ExitPlanMode") if pending else state_from_age(last_ms, completed)
    return {"agent": agent, "sessionId": sid, "title": title, "cwd": cwd, "model": model,
            "state": state, "stateEvidence": ev, "lastActivityAt": iso(last_ms), "lastActivityMs": last_ms,
            "ageSec": max(0, (NOW() - last_ms) // 1000), "plan": plan,
            "changedFiles": [{"path": k, "op": v} for k, v in list(changed.items())[-30:]],
            "tokens": {**tokens, "total": tokens["input"] + tokens["output"], "costUsd": cost,
                       "credits": round(credits, 4) if credits else None},
            "lastTool": last_tool, "pending": pending, "jump": jump(agent, sid, cwd),
            "quotaHits": quota_hits, "sourceFile": str(p)}

def claude_registry():
    """sessions/<pid>.json: status waiting/busy/idle + pid 存活 (HUD 同法). 不读 .key."""
    out = {}
    d = HOME / ".claude/sessions"
    if not d.exists(): return out
    for p in d.glob("*.json"):
        try:
            o = json.loads(p.read_text()); pid = int(o.get("pid") or p.stem)
            alive = True
            try: os.kill(pid, 0)
            except Exception: alive = False
            if o.get("sessionId"): out[o["sessionId"]] = {"pid": pid, "alive": alive, "status": o.get("status")}
        except Exception: pass
    return out

# ---------- Codex rollout ----------
def parse_codex(p):
    rows = read_jsonl(p)
    sid = cwd = model = title = None; last_ms = 0
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cacheRead": 0, "total": 0}
    rate_limits = None; changed = {}; plan = None; completed = False; last_tool = None
    calls = {}; outputs = set(); quota_hits = []
    for o in rows:
        ts = o.get("timestamp")
        if isinstance(ts, str):
            last_ms = max(last_ms, timestamp_ms(ts))
        pl = o.get("payload") or {}
        if o.get("type") == "session_meta":
            sid = pl.get("id") or sid; cwd = pl.get("cwd") or cwd
        if o.get("type") == "turn_context":
            model = pl.get("model") or model; cwd = pl.get("cwd") or cwd
        if o.get("type") == "event_msg":
            t = pl.get("type")
            if t == "user_message" and not title: title = trunc(pl.get("message"), 120)
            if t in ("task_complete", "turn_aborted"): completed = True
            if t == "task_started": completed = False
            hit = _codex_event_hit(pl)
            if hit:
                hit["ts"] = ts; quota_hits.append(hit); quota_hits = quota_hits[-5:]
            if t == "token_count":
                info = pl.get("info") or {}
                tot = info.get("total_token_usage") or {}
                tokens = {"input": tot.get("input_tokens") or 0, "output": tot.get("output_tokens") or 0,
                          "reasoning": tot.get("reasoning_output_tokens") or 0,
                          "cacheRead": tot.get("cached_input_tokens") or 0,
                          "total": tot.get("total_tokens") or 0, "costUsd": None}
                if pl.get("rate_limits"): rate_limits = pl["rate_limits"]
            if t == "patch_apply_end":
                for fp in (pl.get("changes") or {}): changed[fp] = "patch"
        if o.get("type") == "response_item":
            if pl.get("type") in ("function_call", "custom_tool_call"):
                name = pl.get("name"); last_tool = name; completed = False
                calls[pl.get("call_id")] = (name, pl.get("arguments") or pl.get("input") or "")
                arg = pl.get("arguments") or pl.get("input") or ""
                if isinstance(arg, str):
                    for fp in re.findall(r"\*\*\* (?:Update|Add|Delete) File: ([^\n]+)", arg):
                        changed[fp.strip()] = "patch"
                    if name == "update_plan":
                        try: plan = plan_norm(json.loads(arg).get("plan")) or plan
                        except Exception: pass
            if pl.get("type") in ("function_call_output", "custom_tool_call_output"):
                outputs.add(pl.get("call_id"))
    if not sid:
        m = re.search(r"-([0-9a-f-]{36})\.jsonl$", p.name); sid = m.group(1) if m else p.stem
    if not last_ms: last_ms = int(p.stat().st_mtime * 1000)
    pending = []
    for cid, (name, arg) in calls.items():
        if cid in outputs or name not in ("request_user_input", "request_permissions"): continue
        pending.append({"id": f"codex:{sid}:{cid}", "kind": "question" if name == "request_user_input" else "permission",
                        "agent": "codex", "sessionId": sid, "summary": trunc(str(arg), 300),
                        "questions": None, "plan": None, "createdAt": iso(last_ms),
                        "answerable": False,
                        "answerHow": "request_permissions 不进 PermissionRequest hook(HUD 实证); 回原客户端答",
                        "evidence": "rollout function_call 无 output"})
    state, ev = ("waiting", "unresolved request_* call") if pending else state_from_age(last_ms, completed)
    s = {"agent": "codex", "sessionId": sid, "title": title, "cwd": cwd, "model": model,
         "state": state, "stateEvidence": ev, "lastActivityAt": iso(last_ms), "lastActivityMs": last_ms,
         "ageSec": max(0, (NOW() - last_ms) // 1000), "plan": plan,
         "changedFiles": [{"path": k, "op": v} for k, v in list(changed.items())[-30:]],
         "tokens": tokens, "lastTool": last_tool, "pending": pending,
         "quotaHits": quota_hits, "jump": jump("codex", sid, cwd), "sourceFile": str(p)}
    return s, rate_limits

# ---------- OpenCode / ZCode DB ----------
def db_sessions(agent, db_path, v2):
    sessions = []
    if not db_path.exists(): return sessions, "db missing"
    con = None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        table = "session_v2" if v2 else "session"
        cols = [r[1] for r in con.execute(f"pragma table_info({table})")]
        want = [c for c in ("id", "parent_id", "directory", "title", "summary_additions", "summary_deletions",
                            "summary_files", "cost", "tokens_input", "tokens_output", "tokens_reasoning",
                            "tokens_cache_read", "tokens_cache_write", "agent", "model", "time_created",
                            "time_updated", "time_busy", "time_idle", "idle_outcome", "last_outcome") if c in cols]
        rows = con.execute(f"select {','.join(want)} from {table} order by time_updated desc limit 15").fetchall()
        for r in rows:
            d = dict(r); sid = d["id"]; last_ms = d.get("time_updated") or 0
            model = d.get("model")
            try: model = json.loads(model).get("id") if isinstance(model, str) and model.startswith("{") else model
            except Exception: pass
            # tool parts: plan / changed / pending question
            plan = None; changed = {}; pending = []; last_tool = None
            try:
                if v2:
                    parts = con.execute("select type,data,time_updated from session_part where session_id=? "
                                        "order by time_updated desc limit 200", (sid,)).fetchall()
                else:
                    parts = con.execute("select data,time_updated from part where session_id=? "
                                        "order by time_updated desc limit 200", (sid,)).fetchall()
                    parts = [(None, x[0], x[1]) for x in parts]
                for typ, data, tms in parts:
                    try: o = json.loads(data)
                    except Exception: continue
                    if (typ or o.get("type")) != "tool": continue
                    name = o.get("name") or o.get("tool"); st = o.get("state") or {}
                    inp = st.get("input") or o.get("input") or {}
                    if last_tool is None: last_tool = name
                    if name in ("todowrite", "todo_write") and plan is None:
                        plan = plan_norm(inp.get("todos"))
                    if name in ("edit", "write", "patch", "apply_patch"):
                        fp = inp.get("path") or inp.get("filePath") or inp.get("file_path")
                        if fp and fp not in changed: changed[fp] = name
                    if name == "question" and st.get("status") in ("pending", "running"):
                        pending.append({"id": f"{agent}:{sid}:{o.get('id') or o.get('callID')}",
                                        "kind": "question", "agent": agent, "sessionId": sid,
                                        "summary": trunc(json.dumps(inp, ensure_ascii=False), 300),
                                        "questions": inp.get("questions"), "plan": None,
                                        "createdAt": iso(tms), "answerable": agent == "opencode",
                                        "answerHow": "OpenCode plugin 监听 question.asked + API 回写(见 plugin)" if agent == "opencode" else "回原客户端答",
                                        "evidence": "db tool part status=" + str(st.get("status"))})
            except Exception as e:
                pass
            if not v2:  # zcode todo / usage / presence
                try:
                    todos = [{"content": x[0], "status": x[1]} for x in con.execute(
                        "select content,status from todo where session_id=? order by position", (sid,))]
                    plan = plan_norm(todos) or plan
                except Exception: pass
            # 溢出侦听 (逐家形态实测口径): opencode assistant error / zcode model_usage error;
            # 表结构不认识就整段跳过不判, 绝不影响采集主链。
            quota_hits = []
            if v2:
                try:
                    for (mdata,) in con.execute(
                            "select data from session_message where session_id=? and type='assistant' "
                            "order by seq desc limit 3", (sid,)).fetchall():
                        try: md = json.loads(mdata)
                        except Exception: continue
                        err = md.get("error")
                        if not err: continue
                        blob = json.dumps(err, ensure_ascii=False)[:1500]
                        hit = _db_error_hit(blob, md.get("id") or _err_hash(blob))
                        if hit: quota_hits.append(hit)
                except Exception:
                    pass
            else:
                try:
                    for er in con.execute(
                            "select error_type, error_message from model_usage where session_id=? "
                            "order by started_at desc limit 3").fetchall():
                        blob = f"{er[0] or ''} {er[1] or ''}".strip()
                        if not blob: continue
                        hit = _db_error_hit(blob, _err_hash(blob))
                        if hit: quota_hits.append(hit)
                except Exception:
                    pass
            if pending:
                state, ev = "waiting", "pending question tool part"
            elif d.get("time_busy") and not d.get("time_idle"):
                state, ev = "running", "session_v2.time_busy set, time_idle null(DB verified)"
            elif d.get("time_idle"):
                state, ev = "idle", f"time_idle set outcome={d.get('idle_outcome')}"
            elif d.get("last_outcome"):
                state, ev = ("error" if d["last_outcome"] == "error" else "idle"), f"last_outcome={d['last_outcome']}"
            else:
                state, ev = state_from_age(last_ms)
            sessions.append({"agent": agent, "sessionId": sid, "title": trunc(d.get("title"), 120),
                             "cwd": d.get("directory"), "model": model, "state": state, "stateEvidence": ev,
                             "lastActivityAt": iso(last_ms), "lastActivityMs": last_ms,
                             "ageSec": max(0, (NOW() - last_ms) // 1000), "plan": plan,
                             "changedFiles": [{"path": k, "op": v} for k, v in list(changed.items())[:30]],
                             "summaryFiles": d.get("summary_files"), "summaryAdditions": d.get("summary_additions"),
                             "summaryDeletions": d.get("summary_deletions"),
                             "tokens": {"input": d.get("tokens_input") or 0, "output": d.get("tokens_output") or 0,
                                        "reasoning": d.get("tokens_reasoning") or 0,
                                        "cacheRead": d.get("tokens_cache_read") or 0,
                                        "cacheWrite": d.get("tokens_cache_write") or 0,
                                        "total": (d.get("tokens_input") or 0) + (d.get("tokens_output") or 0),
                                        "costUsd": d.get("cost")},
                             "lastTool": last_tool, "pending": pending, "quotaHits": quota_hits[-5:],
                             "jump": jump(agent, sid, d.get("directory")), "sourceFile": str(db_path)})
        return sessions, f"{table} rows={len(sessions)}"
    except Exception as e:
        return sessions, f"db error: {e}"
    finally:
        if con is not None: con.close()

def hook_inbox():
    cards, events = [], []
    pend = INBOX / "pending"
    if pend.exists():
        for p in sorted(pend.glob("*.json")):
            try:
                o = json.loads(p.read_text())
                if o.get("expiresAtMs") and o["expiresAtMs"] < NOW(): continue
                o["decisionFile"] = str(INBOX / "decisions" / (p.stem + ".json"))
                cards.append(o)
            except Exception: pass
    ev = INBOX / "events.jsonl"
    try:
        # Read the final 200 physical lines in bounded blocks rather than
        # loading an unbounded event history. Preserve incomplete/invalid-line behavior.
        with ev.open("rb") as f:
            pos = f.seek(0, os.SEEK_END)
            chunks, lines = [], 0
            while pos and lines <= 200:
                size = min(pos, 65536)
                pos -= size
                f.seek(pos)
                block = f.read(size)
                lines += block.count(b"\n")
                chunks.append(block)
            for line in b"".join(reversed(chunks)).decode("utf-8", "ignore").splitlines()[-200:]:
                try: events.append(json.loads(line))
                except (ValueError, TypeError): pass
    except OSError:
        pass
    return cards, events

CAPABILITIES = {
    "claude-code": {"permission": True, "question": True, "plan": True, "writeback": "hook PermissionRequest decision{behavior,updatedInput,updatedPermissions} (HUD Reply::HookSpecificOutput)", "installed": "未装(本机无 ~/.claude/settings.json); install_hooks.py --apply 可装"},
    "codex": {"permission": True, "question": False, "plan": False, "writeback": "hook PermissionRequest 同上; 需 approvals_reviewer=user 且用户在 Codex 里 Review hooks 放行新命令; request_permissions 不进 hook", "installed": "未装(现有 hooks 全是 Orca 的, 不动)"},
    "opencode": {"permission": True, "question": True, "plan": False, "writeback": "plugin 事件 permission.asked/question.asked 落 pending; 回写走 OpenCode server API(需 server 在跑, 未实测) 或跳回 TUI 答", "installed": "未装(现有 plugin 是 Orca 的, 不动); console-approval-plugin.js 待放 ~/.config/opencode/plugins/"},
    "qoder": {"permission": True, "question": False, "plan": False, "writeback": "hook PermissionRequest; AskUserQuestion/ExitPlanMode HUD 标 unanswerable", "installed": "未装(现有 hooks 全是 Orca 的)"},
    "qoder-cn": {"permission": True, "question": False, "plan": False, "writeback": "同 qoder; 配置目录由 QODERCN_CONFIG_DIR 指定", "installed": "未装"},
    "zcode": {"permission": True, "question": True, "plan": False, "writeback": "hook PermissionRequest(嵌套 hooks.events 布局); ExitPlanMode unanswerable", "installed": "未装(现有 hook 是 Orca 的 zcode-hook.sh)"},
}

# ---------- 额度溢出实时台账 (2026-12-17 工部, 机制借鉴 scherff transcript tail→即时出卡;
# 不搬代码不引依赖): collector 本轮扫到的命中与既有台账按 id 去重合并, 新命中才告警;
# 落 quota-hit-live.json (控制台/rollover 消费) + usage-limit-hits.jsonl (追加账). ----------
HITS_OUT = DATA / "quota-hit-live.json"
HITS_LEDGER = DATA / "usage-limit-hits.jsonl"
HITS_CAP = 200
CARD_TTL_MS = 48 * 3600_000  # 告警卡出屏 48h, 之后只留台账不刷屏 waitingForYou
LISTEN_STATS = {"polledFiles": 0, "earlyScans": 0}  # 快侦听计数, main 循环维护

def gather_detections(sessions):
    """把 session 行的 quotaHits 摊平成检测列表 (id=agent:sid:错误uuid, 跨轮去重键)。"""
    det = []
    for s in sessions:
        for h in s.get("quotaHits") or []:
            det.append({**h, "id": f'{s["agent"]}:{s["sessionId"]}:{h["uuid"]}',
                        "agent": s["agent"], "sessionId": s["sessionId"],
                        "title": s.get("title"), "cwd": s.get("cwd"),
                        "model": s.get("model"), "sourceFile": s.get("sourceFile")})
    return det

def _err_ts_ms(ts):
    if isinstance(ts, (int, float)): return int(ts)
    if isinstance(ts, str): return timestamp_ms(ts)
    return 0

def update_hits(prior, detections, now_ms, botquota=None):
    """与既有台账合并: 同 id 只更新 lastSeen/seenCount (不重复告警), 新 id 进台账。
    席位按 cwd 解析 (bots_map); 认不出明标 unmatched, 额度数据缺失明标需人工, 不编。"""
    hits = {}
    for h in (prior or {}).get("hits") or []:
        if isinstance(h, dict) and h.get("id"):
            hits[h["id"]] = h
    new = []
    seat_map = bots_map.load_seat_map() if bots_map else {}
    for d in detections:
        seat, seat_dir = (None, None)
        if bots_map and d.get("cwd"):
            seat, seat_dir = bots_map.seat_for_cwd(d["cwd"], seat_map)
        cur = hits.get(d["id"])
        if cur:
            cur["lastSeenAtMs"] = now_ms
            cur["lastSeenAt"] = iso(now_ms)
            cur["seenCount"] = (cur.get("seenCount") or 1) + 1
            continue
        row = {"id": d["id"], "agent": d["agent"], "sessionId": d["sessionId"],
               "title": d.get("title"), "cwd": d.get("cwd"), "model": d.get("model"),
               "errorKind": d["kind"], "errorText": d["text"],
               "errorAt": (iso(_err_ts_ms(d.get("ts"))) if d.get("ts") else None),
               "firstSeenAtMs": now_ms, "firstSeenAt": iso(now_ms),
               "lastSeenAtMs": now_ms, "lastSeenAt": iso(now_ms), "seenCount": 1,
               "sourceFile": d.get("sourceFile"),
               "seat": seat, "seatSource": "cwd" if seat else "unmatched"}
        if seat and bots_map:
            row["switchHint"] = bots_map.switch_hint(botquota, seat)
        hits[d["id"]] = row
        new.append(row)
    ordered = sorted(hits.values(), key=lambda h: -(h.get("lastSeenAtMs") or 0))[:HITS_CAP]
    doc = {"schema": "console-quota-hit/v1", "generatedAt": iso(now_ms), "generatedAtMs": now_ms,
           "counts": {"hits": len(ordered), "newThisScan": len(new),
                      "byAgent": dict(Counter(h["agent"] for h in ordered))},
           "watch": dict(LISTEN_STATS), "hits": ordered,
           "note": "额度溢出实时台账: 转写本/DB 出现已知 usage-limit 错误形态即写, 不等 300s "
                   "额度轮询; 认不出的形状宁可不判, 瞬时429限速不算耗尽; 同 id 跨轮去重不重复告警; "
                   "换道与迁移由人定, 本文件只提示不执行。"}
    return doc, new

def hit_cards(doc, now_ms):
    """溢出告警卡进 waitingForYou: 一条命中一张卡 (id 稳定, 控制台可折叠/隐藏)。"""
    cards = []
    for h in doc.get("hits") or []:
        if now_ms - (h.get("lastSeenAtMs") or 0) > CARD_TTL_MS:
            continue
        hint = (h.get("switchHint") or {}).get("text") if h.get("switchHint") else None
        seat = f"席位{h['seat']}" if h.get("seat") else "席位未定位(cwd不在BOT档案目录下)"
        summary = (f"额度溢出(实时侦听): {h['agent']} 会话「{trunc(h.get('title'), 60)}」报 "
                   f"{h.get('errorKind')}: {str(h.get('errorText') or '')[:80]}; {seat}; "
                   + (hint or "换通道由 bot_quota 席位判定, 迁移用 rollover 提案"))
        cards.append({
            "id": f"quota-hit:{h['id']}", "kind": "usage-limit",
            "agent": h["agent"], "sessionId": h["sessionId"],
            "title": h.get("title"), "cwd": h.get("cwd"),
            "summary": summary,
            # 兼容前端消费形状: snapshot 卡带 text/questions/plan, rust translate 拼
            # summary+title+text; 缺 questions 键会让渲染 .map 直接崩, 必须给空数组。
            "text": summary, "questions": [], "plan": None, "partial": False,
            "jumpCommand": "", "toolName": None, "detail": str(h.get("sourceFile") or ""),
            "createdAt": h.get("firstSeenAt"), "answerable": False,
            "answerHow": ("席位换绑已由 bot_quota 判定; 活会话迁移跑 backend/orca/rollover.py --cycle "
                          "生成提案 → 人 approve → execute 注入目标BOT档案; 切换动作始终由人执行"),
            "evidence": "transcript/DB 额度溢出错误形态命中(非额度轮询推测)"})
    return cards

def load_json_file(p, default=None):
    try:
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        return d if isinstance(d, (dict, list)) else default
    except Exception:
        return default

def publish_hits(doc, new_hits):
    tmp = HITS_OUT.with_name(HITS_OUT.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, HITS_OUT)
    if new_hits:
        try:
            with open(HITS_LEDGER, "a", encoding="utf-8") as f:
                for h in new_hits:
                    f.write(json.dumps({"event": "usage-limit-hit", **h}, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 台账落不下不影响实时态主链, 下轮仍会重报新命中

def load_botquota():
    return load_json_file(Path(os.environ.get("BOT_QUOTA_LIVE", DATA / "bot-quota-live.json")), {})

def quota_block(rate, hits_doc=None):
    """Read quota projections without resurrecting stale decisions."""
    quota = {"codexRateLimits": rate}
    qf = Path(os.environ.get("QUOTA_JSON", DATA / "quota-live.json"))
    q = qe.read_json(qf)
    invalid = qe.freshness(q)
    if q:
        quota["hudPortQuota"] = {"fetchedAt": q.get("fetched_at"),
                                 "providers": [] if invalid else q.get("providers"),
                                 "pending": q.get("pending"), "stale": bool(invalid),
                                 "staleReason": invalid,
                                 "note": "额度源, 本收集器只引用不重跑"}
    bf = Path(os.environ.get("BOT_QUOTA_LIVE", DATA / "bot-quota-live.json"))
    b = qe.read_json(bf)
    if b:
        age = qe.age_seconds(b.get("checkedAt"))
        stale = bool(invalid or b.get("stale") or age is None or
                     not 0 <= age <= qe.max_age() or
                     b.get("quotaFetchedAt") != q.get("fetched_at") or
                     b.get("bindingVerified") is not False)
        quota["botQuota"] = {
            "checkedAt": b.get("checkedAt"), "quotaFetchedAt": b.get("quotaFetchedAt"),
            "stale": stale, "staleReason": invalid or b.get("staleReason") or
            ("projection_expired_or_incompatible" if stale else None),
            "channelTypeLabels": b.get("channelTypeLabels"), "channelTypeNotes": b.get("channelTypeNotes"),
            "channelStatusLabels": b.get("channelStatusLabels"), "channels": b.get("channels"),
            "bindingVerified": False, "seats": [] if stale else b.get("seats"),
            "alerts": [] if stale else b.get("alerts"),
            "note": "BOT额度只读投影，候选不等于已换绑"}
    if hits_doc:
        quota["usageLimitHits"] = {"generatedAt": hits_doc.get("generatedAt"),
                                   "counts": hits_doc.get("counts"),
                                   "recent": (hits_doc.get("hits") or [])[:20],
                                   "watch": hits_doc.get("watch"),
                                   "note": "溢出实时台账(本收集器产出), 换道由人定"}
    rf = Path(os.environ.get("ROLLOVER_LIVE", DATA / "rollover-live.json"))
    if rf.exists():
        try:
            r = json.loads(rf.read_text())
            quota["rollover"] = {"updatedAt": r.get("updatedAt"), "counts": r.get("counts"),
                                 "proposals": (r.get("proposals") or [])[:20],
                                 "note": "会话迁移提案账(rollover.py 产出), 提案自动、批准与执行由人"}
        except Exception: pass
    return quota


def collect(max_age_h=168):
    sessions, sources = [], {}
    reg = claude_registry()
    _qcn = QODER_CN_DIR.name if QODER_CN_DIR.parent == HOME else ".qoder-cn"
    for agent, glob in [("claude-code", ".claude/projects/*/*.jsonl"),
                        ("qoder", ".qoder/projects/*/*.jsonl"),
                        ("qoder-cn", f"{_qcn}/projects/*/*.jsonl")]:
        fs = recent_files(glob, max_age_h)
        got = []
        for p in fs:
            try: got.append(parse_claude_like(agent, p))
            except Exception as e: pass
        if agent == "claude-code":
            for s in got:
                r = reg.get(s["sessionId"])
                if r and r["alive"]:
                    s["process"] = r
                    if r["status"] == "waiting": s["state"], s["stateEvidence"] = "waiting", "registry pid alive status=waiting"
                    elif r["status"] == "busy" and s["state"] != "waiting":
                        s["state"], s["stateEvidence"] = "running", "registry pid alive status=busy"
        sessions += got
        sources[agent] = {"ok": bool(fs), "method": f"transcript poll ~/{glob} + registry" if agent == "claude-code" else f"transcript poll ~/{glob}",
                          "files": len(fs), "sessions": len(got)}
    rate = None
    fs = recent_files(".codex/sessions/*/*/*/*.jsonl", max_age_h)
    got = []
    for p in fs:
        try:
            s, rl = parse_codex(p); got.append(s)
            if rl and rate is None: rate = rl
        except Exception: pass
    sessions += got
    sources["codex"] = {"ok": bool(fs), "method": "rollout poll ~/.codex/sessions + token_count.rate_limits", "files": len(fs), "sessions": len(got)}
    for agent, db, v2 in [("opencode", HOME / ".local/share/opencode/opencode.db", True),
                          ("zcode", HOME / ".zcode/cli/db/db.sqlite", False)]:
        got, note = db_sessions(agent, db, v2)
        sessions += got
        sources[agent] = {"ok": bool(got), "method": f"sqlite ro poll {db} ({note})", "sessions": len(got)}
    cards, events = hook_inbox()
    # hook 事件叠加状态(最新一条为准, 5 分钟内)
    by_key = {(s["agent"], s["sessionId"]): s for s in sessions}
    for e in events:
        s = by_key.get((e.get("agent"), e.get("sessionId")))
        if s and NOW() - (e.get("atMs") or 0) < 300_000 and e.get("state"):
            s["state"], s["stateEvidence"] = e["state"], f"hook event {e.get('event')}"
    sessions.sort(key=lambda s: -s["lastActivityMs"])
    waiting = []
    for s in sessions:
        for c in s["pending"]:
            waiting.append({**c, "title": s["title"], "cwd": s["cwd"], "jump": s["jump"]})
    for c in cards:
        s = by_key.get((c.get("agent"), c.get("sessionId")))
        waiting.append({**c, "title": s["title"] if s else None, "jump": s["jump"] if s else jump(c.get("agent"), c.get("sessionId"), c.get("cwd"))})
        if s: s["state"], s["stateEvidence"] = "waiting", "hook pending request"
    # 溢出实时侦听: 命中→去重台账→告警卡(不等 300s 额度轮询)
    hits_doc, new_hits = update_hits(load_json_file(HITS_OUT, {}),
                                     gather_detections(sessions), NOW(), botquota=load_botquota())
    publish_hits(hits_doc, new_hits)
    waiting += hit_cards(hits_doc, NOW())
    quota = quota_block(rate, hits_doc)
    by_agent = Counter(s["agent"] for s in sessions)
    return {"schema": "console-sessions-live/v1", "generatedAt": iso(NOW()), "generatedAtMs": NOW(),
            "sources": sources, "capabilities": CAPABILITIES,
            "waitingForYou": waiting, "sessions": sessions, "quota": quota,
            "hookEventsRecent": events[-20:],
            "counts": {"sessions": len(sessions), "waiting": len(waiting),
                       "running": sum(1 for s in sessions if s["state"] == "running"),
                       "quotaHits": (hits_doc.get("counts") or {}).get("hits", 0),
                       "byAgent": {a: by_agent[a] for a in sources}}}

def tails_snapshot(data):
    """本轮读过的会话转写本指纹 (path, mtime_ns, size), 供快侦听比对。"""
    out = []
    for s in data.get("sessions") or []:
        p = s.get("sourceFile") or ""
        if not p.endswith(".jsonl"):
            continue
        try:
            st = os.stat(p)
            out.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            continue  # 轮转/删掉的下一轮重扫自然剔除
    return out

def tails_changed(snaps):
    """任一被盯转写本变了即 True (文件消失不算, 下轮全扫兜底)。"""
    for p, mt, sz in snaps:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_mtime_ns != mt or st.st_size != sz:
            return True
    return False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DATA / "sessions-live.json"))
    ap.add_argument("--watch", type=float, default=0, help="轮询间隔秒, 0=单次")
    ap.add_argument("--listen", type=float, default=float(os.environ.get("CONSOLE_LISTEN_SEC", 2)),
                    help="常驻期转写本快侦听步长秒")
    ap.add_argument("--max-age-hours", type=float, default=168)
    a = ap.parse_args()
    while True:
        t0 = time.time(); data = collect(a.max_age_hours)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        tmp = a.out + ".tmp"
        Path(tmp).write_text(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, a.out)
        qh = data["quota"].get("usageLimitHits") or {}
        print(f"{data['generatedAt']} sessions={data['counts']['sessions']} waiting={data['counts']['waiting']} "
              f"running={data['counts']['running']} byAgent={data['counts']['byAgent']} "
              f"quotaHits={data['counts']['quotaHits']}(+{qh.get('newThisScan', 0) if qh else 0}新) "
              f"collectSec={round(time.time()-t0,2)} out={a.out}", flush=True)
        if qh.get("newThisScan"):
            for h in (qh.get("recent") or [])[:qh.get("newThisScan")]:
                print(f"QUOTA-HIT {h['id']} {h['errorKind']} seat={h.get('seat') or '未定位'} "
                      f"{h['errorText'][:80]}", flush=True)
        if not a.watch: break
        # 快侦听: watch 间隔内盯已见转写本, 一落盘立即提前全扫, 溢出不等下一轮
        snaps = tails_snapshot(data)
        LISTEN_STATS["polledFiles"] = len(snaps)
        deadline = time.monotonic() + a.watch
        while time.monotonic() < deadline:
            time.sleep(min(max(a.listen, 0.2), max(0.2, deadline - time.monotonic())))
            if tails_changed(snaps):
                LISTEN_STATS["earlyScans"] += 1
                print(f"{iso(NOW())} 转写本变化提前扫描 (earlyScans={LISTEN_STATS['earlyScans']})", flush=True)
                break

if __name__ == "__main__":
    main()
