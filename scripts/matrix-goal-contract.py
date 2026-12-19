#!/usr/bin/env python3
"""goal_contract pure-function matrix: Python oracle vs Rust console-core.

Each case is evaluated twice: through backend/channels/goal_contract Python
原判定 _*_python (oracle; 薄壳切换后公共名已是 Rust 单判定, oracle 不得
走公共名自比造绿) and piped to `console-core goal-contract-check --stdin`.
Protocol: stdin {"cases":[...]}; stdout {"ok":true,"results":[...]}.
Each result: {"status":"ok","value":v} or {"status":"error","errorType":t,"error":m}.
Kinds: validate(contract,permits) / allows_subscription(contract) / accepted(task)
/ repair_due(task,limit) / manual_repair_due(task,limit) / key_match(value).
Digest is not migrated to Rust: digest cases are explicitly marked and excluded.
--quick runs a deterministic subset. The command is wired in production and
CI runs --quick after cargo build; if the binary is missing or the command
is not wired, the run reports SKIP (明标未接通) and exits nonzero, never
fabricating green (刑部审加速Rust4条件2返工).
"""
import copy,hashlib,itertools,json,math,os,random,subprocess,sys;from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"backend"/"channels"));import goal_contract as gc
fails=[]
def check(label,py,rust):
    if py!=rust:
        fails.append((label,py,rust))
        if len(fails)<=20:
            print("MISMATCH",label,"py=",repr(py),"rust=",repr(rust))
def _int_repr(v):
    # 与 backend/channels/goal_contract.py _int_repr 同口径(返工补,非GLM段):
    # 超 Python digit 上限大整数分块保真,不抛 digit-limit ValueError
    try:
        return str(v)
    except ValueError:
        pass
    n=int(v)
    if n==0:
        return "0"
    sign="-" if n<0 else ""
    n=abs(n);chunks=[]
    while n:
        n,rem=divmod(n,10**1000);chunks.append(rem)
    return sign+str(chunks.pop())+"".join(f"{c:01000d}" for c in reversed(chunks))
def enc(v):
    if v is None or isinstance(v,(bool,str)):
        return v
    if isinstance(v,int):
        return {"__pnum":True,"kind":"int","repr":_int_repr(v)}
    if isinstance(v,float):
        d={"__pnum":True,"kind":"float","repr":str(v)}
        if math.isfinite(v):
            d["value"]=v
        else:
            d["value"]=0
            d["special"]="nan" if math.isnan(v) else ("inf" if v>0 else "-inf")
        return d
    if isinstance(v,list):
        return [enc(x) for x in v]
    if isinstance(v,tuple):
        return {"__tuple":[enc(x) for x in v]}
    if isinstance(v,dict):
        return {"__dict":[[enc(k),enc(x)] for k,x in v.items()]}
    return {"__other_type":type(v).__name__}

def oracle(c):
    try:
        k = c["kind"]
        if k == "validate":
            spec = c["permits"]
            if isinstance(spec, list):
                allowed = set(map(tuple, spec))
            def fn(seat, action):
                if spec == "all":
                    return True
                if spec == "none":
                    return False
                return (seat, action) in allowed
            gc._validate_python(c["contract"], fn)
            value = True
        elif k == "allows_subscription":
            value = gc._allows_subscription_python(c["contract"])
        elif k == "accepted":
            value = gc._accepted_python(c["task"])
        elif k == "repair_due":
            value = gc._repair_due_python(c["task"], c["limit"])
        elif k == "manual_repair_due":
            value = gc._manual_repair_due_python(c["task"], c["limit"])
        elif k == "key_match":
            v = c["value"]
            value = bool(gc.KEY.fullmatch(v)) if isinstance(v, str) else False
        else:
            raise ValueError("unknown kind: %r" % (k,))
        return ("ok", value)
    except Exception as e:
        return ("exc", type(e).__name__, str(e))

def rust_results(cases):
    binp = Path(os.environ.get("CONSOLE_CORE_BIN") or ROOT / "backend/core-rust/target/release/console-core")
    if not binp.exists():
        return None, "binary missing: " + str(binp)
    enc_cases = [{k: (v if k in ("kind", "permits") else enc(v)) for k, v in c.items()} for c in cases]
    out = []
    for i in range(0, len(enc_cases), 500):
        chunk = enc_cases[i:i + 500]
        try:
            p = subprocess.run([str(binp), "goal-contract-check", "--stdin"],
                               input=json.dumps({"cases": chunk}),
                               capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return None, "timeout"
        except OSError as ex:
            return None, "os error: " + repr(ex)
        if p.returncode != 0:
            return None, "exit code %d: %s" % (p.returncode, p.stderr[:200])
        try:
            data = json.loads(p.stdout)
        except Exception as ex:
            return None, "stdout not json: " + repr(ex)
        if not isinstance(data, dict) or data.get("ok") is not True:
            return None, "ok is not true"
        res = data.get("results")
        if not isinstance(res, list) or len(res) != len(chunk):
            return None, "results not list or length mismatch"
        for r in res:
            if isinstance(r, dict) and r.get("status") == "ok" and type(r.get("value")) is bool:
                out.append(("ok", r.get("value")))
            elif isinstance(r, dict) and r.get("status") == "ok":
                # value 非 bool(如 1)与 oracle True 在 Python 相等会假绿,
                # 按畸形计 mismatch(返工全量自查补,同薄壳口径)
                out.append(("exc", "MalformedResult", repr(r)[:200]))
            elif isinstance(r, dict) and r.get("status") == "error":
                out.append(("exc", r.get("errorType"), r.get("error")))
            else:
                out.append(("exc", "MalformedResult", repr(r)[:200]))
    return out, None

def base_contract():
    return {
        "requestId": "req-1",
        "authorizationRef": "auth",
        "originalInput": "orig",
        "objective": "obj",
        "boundaries": "bnd",
        "acceptance": "acc",
        "expiresAt": 1893456000,
        "maxDispatches": 10,
        "retryDelaySec": 60,
        "steps": [
            {"key": "s1", "seat": "gongbu.1", "action": "plan", "instruction": "do", "effort": "low", "dependsOn": []},
            {"key": "s2", "seat": "bingbu.1", "action": "research", "instruction": "dig", "effort": "high", "dependsOn": ["s1"]},
        ],
    }

def base_task():
    out = "done text"
    d = hashlib.sha256(out.encode()).hexdigest()
    return {
        "state": "completed",
        "result": out,
        "textExecution": {
            "status": "accepted",
            "outputDigest": d,
            "review": {"approved": True, "outputDigest": d},
        },
    }

def repair_task(manual=False):
    if manual:
        review = {
            "approved": False,
            "outputDigest": "d1",
            "method": "operator",
            "reviewer": "op",
            "evidence": "see notes",
        }
        text_execution = {
            "status": "review_rejected",
            "repairRevision": 3,
            "outputDigest": "d1",
            "review": review,
        }
    else:
        review = {
            "approved": False,
            "outputDigest": "d1",
            "modelEvidence": {"decision": "reject", "invocation": "inv1"},
        }
        text_execution = {
            "status": "review_rejected",
            "repairRevision": 3,
            "outputDigest": "d1",
            "autoReview": {"status": "recorded", "invocation": "inv1"},
            "review": review,
        }
    return {
        "state": "paused",
        "revision": 3,
        "goalStep": {"key": "s1"},
        "textAttemptHistory": [],
        "textExecution": text_execution,
    }

def validate_cases_a():
    out=[]
    def add(l,c,p="all"):out.append((l,{"kind":"validate","contract":c,"permits":p}))
    for l,p in[("permits:all","all"),("permits:none","none"),
        ("permits:two-pairs",[["gongbu.1","plan"],["bingbu.1","research"]]),
        ("permits:one-pair",[["gongbu.1","plan"]]),("permits:empty-list",[]),
        ("permits:bad-seat",[["gongbu","plan"]])]:
        add(l,copy.deepcopy(base_contract()),p)
    for l,c in[("contract:None",None),("contract:list",[]),("contract:str","x"),
        ("contract:int",5),("contract:bool",True)]:
        add(l,c)
    for k in list(base_contract()):
        c=copy.deepcopy(base_contract());c.pop(k,None);add("missing:"+k,c)
    c=copy.deepcopy(base_contract());c["extra"]=1;add("extra:unknown-field",c)
    for l,v in[("requestId:empty",""),("requestId:space","a b"),("requestId:dot","a.b"),
        ("requestId:len64","a"*64),("requestId:len65","a"*65),("requestId:int",123),
        ("requestId:None",None),("requestId:bool",True),("requestId:dash-under","-_")]:
        c=copy.deepcopy(base_contract());c["requestId"]=v;add(l,c)
    for l,v in[("allowSub:True",True),("allowSub:False",False),("allowSub:int1",1),
        ("allowSub:int0",0),("allowSub:str","true"),("allowSub:None",None),
        ("allowSub:list",[])]:
        c=copy.deepcopy(base_contract());c["allowSubscription"]=v;add(l,c)
    return out

def validate_cases_b():
    def V(lbl, ov):
        c = copy.deepcopy(base_contract())
        c.update(copy.deepcopy(ov))
        return (lbl, {"kind": "validate", "contract": c, "permits": "all"})
    out = []
    for f, v in zip(("authorizationRef", "originalInput", "objective", "boundaries", "acceptance"), ("", "  ", 123, None, [])):
        out += [V(f"txt:{f}:rot", {f: v}), V(f"txt:{f}:empty", {f: ""})]
    for f, vs in (("expiresAt", (0, -1, 1.5, True, "x", None, math.inf, -math.inf, math.nan, 10**30)),
                  ("maxDispatches", (0, 1, 2, 10000, 10001, True, 1.0, "10", None)),
                  ("retryDelaySec", (29, 30, 86400, 86401, True, 60.0, "60", None))):
        out += [V(f"{f}={v!r}", {f: v}) for v in vs]
    out += [V(f"steps={v!r}", {"steps": v}) for v in ("x", None, {}, [])]
    st = lambda n: [{"key": f"s{i}", "seat": "gongbu.1", "action": "plan", "instruction": "x", "effort": "low", "dependsOn": []} for i in range(n)]
    out += [V("steps=1ok", {"steps": st(1)}),
            V("steps=100", {"steps": st(100), "maxDispatches": 10000}),
            V("steps=101", {"steps": st(101), "maxDispatches": 10000}),
            V("steps=2max1", {"steps": st(2), "maxDispatches": 1})]
    return out

def validate_cases_c():
    out = []

    def add(label, fn):
        c = copy.deepcopy(base_contract())
        fn(c)
        out.append((label, {"kind": "validate", "contract": c, "permits": "all"}))

    def set0(k, v):
        return lambda c: c["steps"][0].__setitem__(k, v)

    def set1(k, v):
        return lambda c: c["steps"][1].__setitem__(k, v)

    def rep0(v):
        return lambda c: c["steps"].__setitem__(0, v)

    def pop0(k):
        return lambda c: c["steps"][0].pop(k, None)

    for k in ("key", "seat", "action", "instruction", "effort", "dependsOn"):
        add("steps[0] no " + k, pop0(k))

    add("steps[0] extra=1", lambda c: c["steps"][0].__setitem__("extra", 1))

    for v in ("x", None, []):
        add("steps[0]=%r" % (v,), rep0(v))

    for f in ("key", "seat", "action", "instruction", "effort"):
        for v in ("", 123, None):
            add("steps[0].%s=%r" % (f, v), set0(f, v))

    add("steps[0].key 'a b'", set0("key", "a b"))
    add("steps[0].key len65", set0("key", "a" * 65))

    add("dup key", lambda c: c["steps"][1].__setitem__("key", c["steps"][0]["key"]))

    for v in ("execute", "Plan", 123):
        add("steps[0].action=%r" % (v,), set0("action", v))

    for a in ("strategy", "plan", "decompose", "research", "document",
              "communicate", "skills", "budget", "patrol",
              "risk_report", "operations_report"):
        add("action " + a, set0("action", a))

    for v in ("s1", [123], ["s1", "s1"], ["ghost"], None):
        add("steps[1].dependsOn=%r" % (v,), set1("dependsOn", v))

    add("self loop", lambda c: c["steps"][0].__setitem__("dependsOn", [c["steps"][0]["key"]]))
    add("double loop", lambda c: c["steps"][0].__setitem__("dependsOn", [c["steps"][1]["key"]]))

    return out

def validate_cases_d():
    cases=[]
    def add(label,**kw):
        c=copy.deepcopy(base_contract())
        c.update(kw)
        cases.append((label,{"kind":"validate","contract":c,"permits":"all"}))
    for l,v in[
        ("cf-empty",{}),
        ("cf-md",{"shared/note.md":"hi"}),
        ("cf-bad-dir",{"Bad/note.md":"hi"}),
        ("cf-bad-ext",{"shared/note.py":"hi"}),
        ("cf-non-str",{"shared/note.md":123}),
        ("cf-list",[]),
        ("cf-big",{"shared/big.md":"x"*65537}),
    ]:
        add(l,contextFiles=v)
    add("cf-17",contextFiles={f"shared/f{i:02d}.md":"hi" for i in range(17)})
    img={"id":"a"*32,"sha256":"b"*64,"mimeType":"image/png",
         "bytes":10,"width":2,"height":3}
    scope="c"*64
    def im(l,**kw):
        g=copy.deepcopy(img);g.update(kw)
        add(l,images=[g],imageScope=scope)
    add("img-scope-only",imageScope=scope)
    add("img-no-scope",images=[copy.deepcopy(img)])
    im("img-ok")
    im("img-id-short",id="a"*31)
    im("img-gif",mimeType="image/gif")
    im("img-bytes-0",bytes=0)
    im("img-bytes-bool",bytes=True)
    im("img-width-big",width=8193)
    add("img-dup-id",images=[copy.deepcopy(img),copy.deepcopy(img)],
        imageScope=scope)
    add("img-5",images=[dict(img,id=f"{i:032x}") for i in range(5)],
        imageScope=scope)
    add("img-bad-scope",images=[copy.deepcopy(img)],imageScope="xyz")
    return cases

def allows_cases():
    data = [
        ("empty", {}),
        ("true", {"allowSubscription": True}),
        ("false", {"allowSubscription": False}),
        ("one", {"allowSubscription": 1}),
        ("zero", {"allowSubscription": 0}),
        ("string_true", {"allowSubscription": "true"}),
        ("none", {"allowSubscription": None}),
        ("empty_list", {"allowSubscription": []}),
        ("list_true", {"allowSubscription": [True]}),
        ("base", copy.deepcopy(base_contract())),
    ]
    b = copy.deepcopy(base_contract())
    b["allowSubscription"] = True
    data.append(("base_true", b))
    return [(label, {"kind": "allows_subscription", "contract": contract}) for label, contract in data]

def key_cases():
    data = [
        ("lower", "a"),
        ("mixed", "A-9_z"),
        ("length_64", "a" * 64),
        ("length_65", "a" * 65),
        ("empty", ""),
        ("space", "a b"),
        ("dot", "a.b"),
        ("hyphen", "-"),
        ("underscore", "_"),
        ("integer", 123),
        ("none", None),
        ("boolean", True),
        ("empty_list", []),
        ("newline", "a\n"),
    ]
    return [(label, {"kind": "key_match", "value": value}) for label, value in data]

# --- 以下 accepted/repair/random/main 为 GLM 额度耗尽 (429) 后由工部补写, 非 GLM 产出 ---
def accepted_cases():
    out = []
    def add(label, fn):
        t = copy.deepcopy(base_task()); fn(t)
        out.append((label, {"kind": "accepted", "task": t}))
    add("ok", lambda t: None)
    for v in ("paused", "COMPLETED", None, 123):
        add(f"state={v!r}", lambda t, v=v: t.__setitem__("state", v))
    add("no-state", lambda t: t.pop("state"))
    for v in ("", "  ", None, 123, "other", []):
        add(f"result={v!r}", lambda t, v=v: t.__setitem__("result", v))
    for v in (None, {}, "x", [], 0):
        add(f"textExecution={v!r}", lambda t, v=v: t.__setitem__("textExecution", v))
    add("no-textExecution", lambda t: t.pop("textExecution"))
    for v in ("pending", None, "ACCEPTED"):
        add(f"status={v!r}", lambda t, v=v: t["textExecution"].__setitem__("status", v))
    add("no-status", lambda t: t["textExecution"].pop("status"))
    for v in ("0" * 64, None, 123):
        add(f"outputDigest={v!r}", lambda t, v=v: t["textExecution"].__setitem__("outputDigest", v))
    add("no-outputDigest", lambda t: t["textExecution"].pop("outputDigest"))
    for v in (None, {}, "x", []):
        add(f"review={v!r}", lambda t, v=v: t["textExecution"].__setitem__("review", v))
    add("no-review", lambda t: t["textExecution"].pop("review"))
    for v in (False, 1, "true", None):
        add(f"approved={v!r}", lambda t, v=v: t["textExecution"]["review"].__setitem__("approved", v))
    add("no-approved", lambda t: t["textExecution"]["review"].pop("approved"))
    add("review-digest-mismatch", lambda t: t["textExecution"]["review"].__setitem__("outputDigest", "0" * 64))
    add("review-no-digest", lambda t: t["textExecution"]["review"].pop("outputDigest"))
    return out


def repair_cases():
    out = []
    def add(kind, label, fn, limit=3, manual=False):
        t = copy.deepcopy(repair_task(manual)); fn(t)
        out.append((f"{kind}:{label}", {"kind": kind, "task": t, "limit": limit}))
    for kind, manual in (("repair_due", False), ("manual_repair_due", True)):
        add(kind, "ok", lambda t: None, manual=manual)
        for lim in (0, 1, 2, 3, 4, -1, True, 2.0, "2", None):
            add(kind, f"limit={lim!r}", lambda t: None, limit=lim, manual=manual)
        for v in ("completed", "queued", None):
            add(kind, f"state={v!r}", lambda t, v=v: t.__setitem__("state", v), manual=manual)
        add(kind, "no-state", lambda t: t.pop("state"), manual=manual)
        add(kind, "goalStep=None", lambda t: t.__setitem__("goalStep", None), manual=manual)
        add(kind, "no-goalStep", lambda t: t.pop("goalStep"), manual=manual)
        add(kind, "goalStep={}", lambda t: t.__setitem__("goalStep", {}), manual=manual)
        for n in (1, 2, 3, 5):
            add(kind, f"history={n}", lambda t, n=n: t.__setitem__("textAttemptHistory", [{}] * n), manual=manual)
        add(kind, "no-history", lambda t: t.pop("textAttemptHistory"), manual=manual)
        add(kind, "revision=4", lambda t: t.__setitem__("revision", 4), manual=manual)
        add(kind, "no-revision", lambda t: t.pop("revision"), manual=manual)
        for v in (None, {}, "x"):
            add(kind, f"textExecution={v!r}", lambda t, v=v: t.__setitem__("textExecution", v), manual=manual)
        add(kind, "status=accepted", lambda t: t["textExecution"].__setitem__("status", "accepted"), manual=manual)
        add(kind, "repairRevision=2", lambda t: t["textExecution"].__setitem__("repairRevision", 2), manual=manual)
        add(kind, "approved=True", lambda t: t["textExecution"]["review"].__setitem__("approved", True), manual=manual)
        add(kind, "approved=0", lambda t: t["textExecution"]["review"].__setitem__("approved", 0), manual=manual)
        add(kind, "review-digest-mismatch", lambda t: t["textExecution"]["review"].__setitem__("outputDigest", "zz"), manual=manual)
    # repair_due 专属: evidence/marker
    for v in ("conditional", "reject", "approve", None, 123):
        add("repair_due", f"decision={v!r}",
            lambda t, v=v: t["textExecution"]["review"]["modelEvidence"].__setitem__("decision", v))
    add("repair_due", "no-modelEvidence", lambda t: t["textExecution"]["review"].pop("modelEvidence"))
    add("repair_due", "modelEvidence=None", lambda t: t["textExecution"]["review"].__setitem__("modelEvidence", None))
    add("repair_due", "marker-status=pending", lambda t: t["textExecution"]["autoReview"].__setitem__("status", "pending"))
    add("repair_due", "marker-invocation-mismatch", lambda t: t["textExecution"]["autoReview"].__setitem__("invocation", "inv2"))
    add("repair_due", "no-autoReview", lambda t: t["textExecution"].pop("autoReview"))
    add("repair_due", "autoReview=None", lambda t: t["textExecution"].__setitem__("autoReview", None))
    # manual_repair_due 专属: method/reviewer/evidence/modelEvidence
    for v in ("operator", "model", None, "OPERATOR"):
        add("manual_repair_due", f"method={v!r}",
            lambda t, v=v: t["textExecution"]["review"].__setitem__("method", v), manual=True)
    add("manual_repair_due", "no-method", lambda t: t["textExecution"]["review"].pop("method"), manual=True)
    add("manual_repair_due", "with-modelEvidence",
        lambda t: t["textExecution"]["review"].__setitem__("modelEvidence", {"decision": "reject"}), manual=True)
    add("manual_repair_due", "no-method-with-modelEvidence",
        lambda t: (t["textExecution"]["review"].pop("method"),
                   t["textExecution"]["review"].__setitem__("modelEvidence", {"decision": "reject"})), manual=True)
    for v in ("", "  ", None, 123):
        add("manual_repair_due", f"evidence={v!r}",
            lambda t, v=v: t["textExecution"]["review"].__setitem__("evidence", v), manual=True)
    add("manual_repair_due", "no-evidence", lambda t: t["textExecution"]["review"].pop("evidence"), manual=True)
    for v in (None, 123, ""):
        add("manual_repair_due", f"reviewer={v!r}",
            lambda t, v=v: t["textExecution"]["review"].__setitem__("reviewer", v), manual=True)
    add("manual_repair_due", "no-reviewer", lambda t: t["textExecution"]["review"].pop("reviewer"), manual=True)
    return out


def random_cases(quick):
    rng = random.Random(20261219)
    out = []
    actions = sorted(gc.TEXT_ACTIONS) + ["execute", "", "Plan"]
    for i in range(300 if quick else 3000):
        c = copy.deepcopy(base_contract())
        c["maxDispatches"] = rng.choice([1, 2, 3, 10, 10000, 0, True])
        c["retryDelaySec"] = rng.choice([29, 30, 60, 86400, 86401])
        c["expiresAt"] = rng.choice([0, 1893456000, 1.5, math.inf, math.nan])
        if rng.random() < 0.5:
            c["allowSubscription"] = rng.choice([True, False, 1, None])
        steps = []
        for j in range(rng.randrange(0, 5)):
            steps.append({"key": rng.choice([f"s{j}", "s0", "bad key", ""]),
                          "seat": rng.choice(["gongbu.1", "bingbu.1", ""]),
                          "action": rng.choice(actions),
                          "instruction": rng.choice(["do", "", " x "]),
                          "effort": rng.choice(["low", "high", ""]),
                          "dependsOn": rng.choice([[], ["s0"], ["ghost"], [f"s{j}"]])})
        c["steps"] = steps
        spec = rng.choice(["all", "none", [["gongbu.1", "plan"]],
                           [["gongbu.1", a] for a in sorted(gc.TEXT_ACTIONS)]])
        out.append((f"random-validate-{i}", {"kind": "validate", "contract": c, "permits": spec}))
        t = copy.deepcopy(rng.choice([base_task(), repair_task(), repair_task(True)]))
        if rng.random() < 0.5:
            t["state"] = rng.choice(["completed", "paused", "queued", None])
        kind = rng.choice(["accepted", "repair_due", "manual_repair_due"])
        case = {"kind": kind, "task": t}
        if kind != "accepted":
            case["limit"] = rng.choice([0, 1, 2, 3, 4, True])
        out.append((f"random-{kind}-{i}", case))
    return out


def all_cases(quick):
    cases = (validate_cases_a() + validate_cases_b() + validate_cases_c()
             + validate_cases_d() + allows_cases() + key_cases()
             + accepted_cases() + repair_cases() + random_cases(quick))
    return cases[::3] if quick else cases


def main():
    quick = "--quick" in sys.argv
    cases = all_cases(quick)
    # digest 未迁 Rust: 明标排除, 不生成 digest 用例、不计入对照
    print("digest: EXCLUDED (not migrated to Rust, not compared)")
    results, err = rust_results([c for _, c in cases])
    if err is not None:
        # 命令已接通且 CI 在 cargo build 后跑 --quick:二进制缺失/接线
        # 断裂必须硬失败,不许 SKIP 绿过(刑部审加速Rust4条件2);
        # 本地无二进制的明标文案保留
        print(f"SKIP goal-contract-check 未接通: {err}")
        print(f"matrix-goal-contract {'quick' if quick else 'full'}: "
              f"{len(cases)} oracle cases generated, 0 compared, SKIP (not green)")
        return 1
    for (label, case), rust in zip(cases, results):
        check(label, oracle(case), rust)
    print(f"matrix-goal-contract {'quick' if quick else 'full'}: "
          f"{len(cases)} cases, {len(fails)} mismatches")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
