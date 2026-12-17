#!/usr/bin/env python3
"""Local agent infrastructure toolkit (stdlib only).

Extracted mechanisms, reimplemented small:
- mem0/graphiti/hindsight: temporal facts, supersede instead of overwrite, provenance
- litellm: model registry, tier/cost/health routing, budget ledger with hard cap
- promptfoo: declarative assertion evals
- langgraph: checkpoint save/resume of graph state
- skills/superpowers: skill scaffold + validation
- hermes/edict style: failure reflection -> rule promotion after recurrence
- proactive: stale/blocked/overdue task scanner
No network, no secrets, single SQLite file, delete file = full rollback.
"""
import argparse, json, os, re, sqlite3, sys, time, uuid
from pathlib import Path

DB_DEFAULT = Path(__file__).with_name("agent.db")

def db(path):
    c = sqlite3.connect(path); c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS facts(id TEXT PRIMARY KEY, subject TEXT, predicate TEXT, object TEXT,
      confidence REAL, source TEXT, valid_from REAL, valid_to REAL, superseded_by TEXT);
    CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, title TEXT, status TEXT, owner TEXT,
      created REAL, updated REAL, due REAL, note TEXT);
    CREATE TABLE IF NOT EXISTS ledger(id TEXT PRIMARY KEY, model TEXT, cost REAL, ts REAL, note TEXT);
    CREATE TABLE IF NOT EXISTS reflections(id TEXT PRIMARY KEY, failure TEXT, rule TEXT, count INTEGER, promoted INTEGER, ts REAL);
    CREATE TABLE IF NOT EXISTS checkpoints(id TEXT PRIMARY KEY, graph TEXT, state TEXT, ts REAL);
    """); return c

def now(): return time.time()
def uid(p): return p + uuid.uuid4().hex[:10]

# ---- memory ----
def fact_add(c, subject, predicate, obj, confidence=0.9, source="manual"):
    # supersede current fact with same subject+predicate (graphiti temporal invalidation)
    old = c.execute("SELECT id FROM facts WHERE subject=? AND predicate=? AND valid_to IS NULL",
                    (subject, predicate)).fetchall()
    fid = uid("f_")
    for r in old:
        c.execute("UPDATE facts SET valid_to=?, superseded_by=? WHERE id=?", (now(), fid, r["id"]))
    c.execute("INSERT INTO facts VALUES(?,?,?,?,?,?,?,NULL,NULL)",
              (fid, subject, predicate, obj, confidence, source, now()))
    c.commit(); return fid

def fact_search(c, q, include_history=False):
    sql = "SELECT * FROM facts WHERE (subject LIKE ? OR predicate LIKE ? OR object LIKE ?)"
    if not include_history: sql += " AND valid_to IS NULL"
    return [dict(r) for r in c.execute(sql + " ORDER BY valid_from DESC", (f"%{q}%",)*3)]

# ---- tasks / proactive scan ----
def task_add(c, title, owner="", due_days=None, status="open"):
    tid = uid("t_"); due = now() + due_days*86400 if due_days is not None else None
    c.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)", (tid, title, status, owner, now(), now(), due, ""))
    c.commit(); return tid

def task_update(c, tid, status=None, note=None):
    r = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not r: raise SystemExit(f"no task {tid}")
    c.execute("UPDATE tasks SET status=?, note=?, updated=? WHERE id=?",
              (status or r["status"], note if note is not None else r["note"], now(), tid)); c.commit()

def proactive_scan(c, stale_hours=24):
    out = []
    for r in c.execute("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled')"):
        reasons = []
        if r["due"] and r["due"] < now(): reasons.append("overdue")
        if now() - r["updated"] > stale_hours*3600: reasons.append(f"stale>{stale_hours}h")
        if r["status"] == "blocked": reasons.append("blocked")
        if reasons: out.append({**dict(r), "reasons": reasons})
    return out

# ---- model routing + budget (litellm-lite) ----
DEFAULT_MODELS = [
    {"name": "free-flash", "tier": "limited", "cost_per_mtok": 0.0, "healthy": True, "capabilities": ["text"]},
    {"name": "example-mid", "tier": "mid", "cost_per_mtok": 0.5, "healthy": True, "capabilities": ["text", "tools"]},
    {"name": "example-mid-2", "tier": "mid", "cost_per_mtok": 1.0, "healthy": True, "capabilities": ["text", "tools"]},
    {"name": "example-high", "tier": "high", "cost_per_mtok": 3.0, "healthy": True, "capabilities": ["text", "tools", "vision"]},
    {"name": "example-high-2", "tier": "high", "cost_per_mtok": 3.5, "healthy": True, "capabilities": ["text", "tools", "vision"]},
]
TIER_RANK = {"limited": 0, "mid": 1, "high": 2}

def route(models, min_tier="limited", max_cost=4.0, need=None, spent=0.0, budget=None):
    """Cheapest healthy model meeting tier/capability/cost cap; budget hard stop at the cap the caller sets (no personal figures here)."""
    if budget is not None and spent >= budget:
        return {"model": None, "reason": f"budget exhausted spent={spent} budget={budget}"}
    cands = [m for m in models if m.get("healthy", True)
             and TIER_RANK[m["tier"]] >= TIER_RANK[min_tier]
             and m["cost_per_mtok"] <= max_cost
             and (not need or set(need) <= set(m.get("capabilities", [])))]
    if not cands: return {"model": None, "reason": "no candidate under caps"}
    # prefer lowest sufficient tier, then cheapest (don't burn high tier on trivial work)
    cands.sort(key=lambda m: (TIER_RANK[m["tier"]], m["cost_per_mtok"]))
    return {"model": cands[0]["name"], "reason": f"tier={cands[0]['tier']} cost={cands[0]['cost_per_mtok']}"}

def spend(c, model, cost, note=""):
    c.execute("INSERT INTO ledger VALUES(?,?,?,?,?)", (uid("l_"), model, cost, now(), note)); c.commit()
    return c.execute("SELECT COALESCE(SUM(cost),0) s FROM ledger").fetchone()["s"]

# ---- eval (promptfoo-lite) ----
def eval_cases(cases):
    """cases: [{name, output, assert:[{type:contains|not_contains|regex|max_len|min_len, value}]}]"""
    results = []
    for case in cases:
        fails = []
        for a in case.get("assert", []):
            t, v, out = a["type"], a["value"], case.get("output", "")
            ok = (v in out if t == "contains" else v not in out if t == "not_contains"
                  else bool(re.search(v, out)) if t == "regex"
                  else len(out) <= v if t == "max_len"
                  else len(out) >= v if t == "min_len" else False)
            if not ok: fails.append(f"{t}:{v}")
        results.append({"name": case.get("name", "?"), "pass": not fails, "fails": fails})
    passed = sum(r["pass"] for r in results)
    return {"passed": passed, "total": len(results),
            "rate": passed/len(results) if results else 0, "results": results}

# ---- skill scaffold/validate ----
def skill_scaffold(name, description, out_dir):
    d = Path(out_dir) / name; d.mkdir(parents=True, exist_ok=True)
    p = d / "SKILL.md"
    p.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n## When to use\n\n## Steps\n\n## Verification\n")
    return str(p)

def skill_validate(path):
    text = Path(path).read_text(); errors = []
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    if not m: errors.append("missing frontmatter")
    else:
        if not re.search(r"^name:\s*\S+", m.group(1), re.M): errors.append("missing name")
        if not re.search(r"^description:\s*.{10,}", m.group(1), re.M): errors.append("description too short")
    for sec in ("## When to use", "## Steps", "## Verification"):
        if sec not in text: errors.append(f"missing {sec}")
    return {"valid": not errors, "errors": errors}

# ---- reflection -> rule promotion (self-correction) ----
def reflect(c, failure, rule, promote_at=2):
    r = c.execute("SELECT * FROM reflections WHERE rule=?", (rule,)).fetchone()
    if r:
        cnt = r["count"] + 1; promoted = int(cnt >= promote_at)
        c.execute("UPDATE reflections SET count=?, promoted=?, failure=? WHERE id=?",
                  (cnt, promoted, failure, r["id"])); c.commit()
        return {"rule": rule, "count": cnt, "promoted": bool(promoted)}
    c.execute("INSERT INTO reflections VALUES(?,?,?,?,0,?)", (uid("r_"), failure, rule, 1, now())); c.commit()
    return {"rule": rule, "count": 1, "promoted": False}

# ---- checkpoints (langgraph-lite) ----
def checkpoint_save(c, graph, state):
    cid = uid("c_")
    c.execute("INSERT INTO checkpoints VALUES(?,?,?,?)", (cid, graph, json.dumps(state, ensure_ascii=False), now()))
    c.commit(); return cid

def checkpoint_load(c, graph):
    r = c.execute("SELECT * FROM checkpoints WHERE graph=? ORDER BY ts DESC LIMIT 1", (graph,)).fetchone()
    return json.loads(r["state"]) if r else None

def main(argv=None):
    ap = argparse.ArgumentParser(prog="agentctl")
    ap.add_argument("--db", default=str(DB_DEFAULT))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fact-add"); p.add_argument("subject"); p.add_argument("predicate"); p.add_argument("object")
    p.add_argument("--confidence", type=float, default=0.9); p.add_argument("--source", default="manual")
    p = sub.add_parser("fact-search"); p.add_argument("query"); p.add_argument("--history", action="store_true")
    p = sub.add_parser("task-add"); p.add_argument("title"); p.add_argument("--owner", default=""); p.add_argument("--due-days", type=float)
    p = sub.add_parser("task-update"); p.add_argument("id"); p.add_argument("--status"); p.add_argument("--note")
    sub.add_parser("scan")
    p = sub.add_parser("route"); p.add_argument("--min-tier", default="limited"); p.add_argument("--max-cost", type=float, default=3.5)
    p.add_argument("--need", default=""); p.add_argument("--budget", type=float)
    p = sub.add_parser("spend"); p.add_argument("model"); p.add_argument("cost", type=float)
    p = sub.add_parser("eval"); p.add_argument("file")
    p = sub.add_parser("skill-new"); p.add_argument("name"); p.add_argument("description"); p.add_argument("--out", default=".")
    p = sub.add_parser("skill-validate"); p.add_argument("path")
    p = sub.add_parser("reflect"); p.add_argument("failure"); p.add_argument("rule")
    p = sub.add_parser("checkpoint"); p.add_argument("graph"); p.add_argument("state_json")
    p = sub.add_parser("resume"); p.add_argument("graph")
    a = ap.parse_args(argv); c = db(a.db)
    if a.cmd == "fact-add": print(fact_add(c, a.subject, a.predicate, a.object, a.confidence, a.source))
    elif a.cmd == "fact-search": print(json.dumps(fact_search(c, a.query, a.history), ensure_ascii=False, indent=1))
    elif a.cmd == "task-add": print(task_add(c, a.title, a.owner, a.due_days))
    elif a.cmd == "task-update": task_update(c, a.id, a.status, a.note); print("ok")
    elif a.cmd == "scan": print(json.dumps(proactive_scan(c), ensure_ascii=False, indent=1))
    elif a.cmd == "route":
        spent = c.execute("SELECT COALESCE(SUM(cost),0) s FROM ledger").fetchone()["s"]
        print(json.dumps(route(DEFAULT_MODELS, a.min_tier, a.max_cost,
                               [x for x in a.need.split(",") if x], spent, a.budget), ensure_ascii=False))
    elif a.cmd == "spend": print(spend(c, a.model, a.cost))
    elif a.cmd == "eval": print(json.dumps(eval_cases(json.loads(Path(a.file).read_text())), ensure_ascii=False, indent=1))
    elif a.cmd == "skill-new": print(skill_scaffold(a.name, a.description, a.out))
    elif a.cmd == "skill-validate": print(json.dumps(skill_validate(a.path), ensure_ascii=False))
    elif a.cmd == "reflect": print(json.dumps(reflect(c, a.failure, a.rule), ensure_ascii=False))
    elif a.cmd == "checkpoint": print(checkpoint_save(c, a.graph, json.loads(a.state_json)))
    elif a.cmd == "resume": print(json.dumps(checkpoint_load(c, a.graph), ensure_ascii=False))

if __name__ == "__main__":
    main()

# ---- extracted from browser-use (MIT mechanism, rewritten): secret redaction + budget guard ----
import base64, binascii
def redact(text, secrets):
    """Mask secret in raw/base64/hex/url-encoded forms before logging/reporting."""
    import urllib.parse
    out = text
    for s in secrets:
        if not s: continue
        forms = {s, base64.b64encode(s.encode()).decode(), s.encode().hex(),
                 urllib.parse.quote(s, safe="")}
        for f in forms:
            if f: out = out.replace(f, "[REDACTED]")
    return out

def budget_guard(spent, budget, deliver_at=0.9):
    """At >=90% budget: stop new work, delivery-only wrap-up (browser-use pattern)."""
    if budget <= 0: return "stop"
    r = spent / budget
    return "stop" if r >= 1 else "deliver_only" if r >= deliver_at else "continue"
