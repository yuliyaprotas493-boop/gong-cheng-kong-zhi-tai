"""Evidence-bound source ranking for a fixed seat, without modifying credentials.

判定单源 Rust（加速Rust20，工部施工待刑部独立审）：assess 五段门/
probe 门+author/recent_response 新鲜谓词/recommend qualifies+排序/
apply 门唯一来源 console-core seat-selection-check --stdin
（backend/core-rust/src/seat_selection.rs）。本模块只提取事实并保
oracle 访问/短路顺序：seat/binding/source/receipt/invocation/output
原文不入 stdin（相等/归属/真值只送布尔，action 内部枚举送原文），
数值保类型编码，env 仅 PATH。原判定留 *_python 作 oracle/回滚
（SEAT_SELECTION_RUST_CHECK=0 纯 Python 降级非等价明标，只许限时
应急）；二进制缺失/超时/畸形/假 verdict 全事实 expected 严格比对
拒绝时 fail-closed（assess/probe/recommend/apply 抛 ValueError
rust-unavailable 拒绝操作、recent 返回 None、authorized 返回
False，记 LAST_RUST_ERROR），不造绿。配置/回执 IO、锁、public
candidate、funding/binding_problem 结果布尔、run_bound 调用、
evidenceRevision 组装留 Python 明标未迁。
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import model_resources as runtime
import resource_config as config


def mark_path(root, seat, binding, source):
    raw=json.dumps([seat,binding,source],sort_keys=True,ensure_ascii=False).encode()
    return Path(root)/"seat-evaluations"/seat/(hashlib.sha256(raw).hexdigest()+".json")


# ---- oracle / 回滚（原判定逐字保留）----
def assess_python(root, seat, binding, invocation, quality, cost_per_million, *, now=time.time):
    """Record an operator's measured quality/cost only for an actual completed seat call."""
    if (seat not in runtime.org.SEATS or not runtime.identifier(invocation)
            or type(quality) is not int or not 0 <= quality <= 100
            or type(cost_per_million) not in (int,float) or not math.isfinite(cost_per_million)
            or not 0 <= cost_per_million <= 100000):
        raise ValueError("invalid evaluation")
    _, registry, index, rev = config.snapshot(root,runtime)
    if binding not in registry["seats"][seat]["bindings"] or config.binding_problem(binding,index):
        raise ValueError("route not bound")
    receipt=json.loads((Path(root)/"resource-receipts"/(invocation+".json")).read_text())
    if (receipt.get("seat") != seat or receipt.get("invocation") != invocation
            or receipt.get("state") != "completed" or receipt.get("temporary")
            or receipt.get("departmentWorker")):
        raise ValueError("formal seat receipt required")
    attempts=[a for a in receipt.get("attempts",[]) if a.get("state")=="response_received"]
    if len(attempts)!=1 or any(attempts[0].get(k)!=binding[k] for k in ("sourceId","platform","model")):
        raise ValueError("actual route mismatch")
    source=index[binding["sourceId"]]
    report=dict(version=1,seat=seat,binding=binding,sourceDigest=config.revision({"source":source},{}),
                invocation=invocation,quality=quality,costPerMillion=cost_per_million,measuredAt=now())
    with runtime.lock(Path(root)/".organization.lock"):
        current_sources,current_registry,_=config.read_locked(Path(root),runtime)
        if config.revision(current_sources,current_registry)!=rev:
            raise ValueError("configuration changed")
        runtime.atomic_json(mark_path(root,seat,binding,source),report)
    return report


def probe_python(root, seat, position, *, expected_revision=None, allow_subscription=False, factory=runtime.open_client):
    """Try one configured route with a bounded role-appropriate test."""
    if (seat not in runtime.org.SEATS or type(position) is not int or position < 0
            or type(allow_subscription) is not bool):
        raise ValueError("invalid test request")
    _, registry, index, revision=config.snapshot(root,runtime)
    bindings=registry["seats"][seat]["bindings"]
    if expected_revision is not None and revision != expected_revision:
        raise ValueError("configuration changed")
    if position >= len(bindings):
        raise ValueError("candidate not found")
    binding=bindings[position]
    if not runtime.goal_funding_allowed(index.get(binding["sourceId"],{}),allow_subscription):
        raise ValueError("candidate lacks funding authorization")
    action=runtime.org.SEATS[seat][1][0]
    # Independent-review roles require a distinct author seat.
    author = "muse.1" if action in ("review","reject","verify","compliance") else None
    def authorized():
        return config.snapshot(root,runtime)[3]==revision
    rec=runtime.run_bound(root,index,[binding],"probe-"+uuid.uuid4().hex,
        "请只回复 READY。此调用用于检查岗位线路是否能返回文本。",
        seat=seat,action=action,author=author,allow_subscription=allow_subscription,
        factory=factory,before_prompt=authorized)
    return {"state":rec["state"],"invocation":rec["invocation"],
            "platform":binding["platform"],"model":binding["model"]}


def recent_response_python(root, seat, binding, source, now=time.time):
    recent=False
    if source:
        try:
            import bot_continuity
            health=json.loads(bot_continuity.evidence(root,seat,binding,source).read_text())
            invocation=health.get("invocation")
            if not runtime.identifier(invocation):
                raise ValueError("no verified seat receipt")
            rec=json.loads((Path(root)/"resource-receipts"/(invocation+".json")).read_text())
            responses=[a for a in rec.get("attempts",[]) if a.get("state")=="response_received"]
            recent=(health["completed"] is True and type(health["at"]) in (int,float)
                    and 0<=now()-health["at"]<=900 and rec.get("seat")==seat
                    and rec.get("invocation")==invocation
                    and (not invocation.startswith("probe-") or str(rec.get("output","")).strip()=="READY")
                    and rec.get("state")=="completed" and not rec.get("temporary")
                    and not rec.get("departmentWorker") and len(responses)==1
                    and all(responses[0].get(k)==binding[k] for k in ("sourceId","platform","model")))
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            pass
    return responses[0] if recent else None


def recommend_python(root, seat, minimum=0, *, now=time.time):
    if seat not in runtime.org.SEATS or type(minimum) is not int or not 0 <= minimum <= 100:
        raise ValueError("invalid role or threshold")
    _, registry, index, rev = config.snapshot(root,runtime)
    routes=registry["seats"][seat]["bindings"]
    import public_model_data as public
    try:
        data=json.loads((Path(root)/"public-model-data.json").read_text())
    except (OSError,ValueError):
        data=None
    candidates=[]
    for pos,binding in enumerate(routes):
        source=index.get(binding["sourceId"])
        response = recent_response_python(root, seat, binding, source, now)
        recent = response is not None
        external = public.candidate(data, seat, binding, source, now=now, response=response) if source else None
        qualifies=bool(external and recent and external["quality"]>=minimum)
        candidates.append(dict(binding=binding,eligible=qualifies,
            quality=external["quality"] if external else None,
            price=external["price"] if external else None,
            provenance=external, recent=recent, position=pos))
    candidates.sort(key=lambda c:(not c["eligible"], -c["quality"] if c["eligible"] else 0,c["position"]))
    evidence_revision=hashlib.sha256(json.dumps([data,candidates],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {"revision":rev,"evidenceRevision":evidence_revision,"seat":seat,"minimum":minimum,"candidates":candidates}


def apply_python(root, seat, minimum, expected, evidence_expected=None):
    proposal=recommend_python(root,seat,minimum)
    if proposal["revision"]!=expected or evidence_expected != proposal["evidenceRevision"]:
        raise ValueError("configuration changed")
    if not any(c["eligible"] for c in proposal["candidates"]):
        raise ValueError("no measured candidate meets minimum")
    ordered=[c["binding"] for c in proposal["candidates"]]
    return config.change(root,runtime,expected,seat=seat,bindings=ordered)


# ---- Rust 单判定薄壳 ----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("SEAT_SELECTION_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[1] / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _int_repr(v):
    try:
        return str(v)
    except ValueError:
        pass
    n = int(v)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n)
    chunks = []
    while n:
        n, rem = divmod(n, 10 ** 1000)
        chunks.append(rem)
    head = str(chunks.pop())
    return sign + head + "".join(f"{c:01000d}" for c in reversed(chunks))


def _enc(v):
    """保类型数值编码：int 串/float repr/bool/other 类型名。"""
    if isinstance(v, bool):
        return {"t": "bool", "v": v}
    if isinstance(v, int):
        return {"t": "int", "v": _int_repr(v)}
    if isinstance(v, float):
        return {"t": "float", "v": repr(v)}
    return {"t": "other", "v": type(v).__name__}


def _dec(enc):
    t = enc["t"]
    if t == "int":
        return int(enc["v"])
    if t == "float":
        return float(enc["v"])
    if t == "bool":
        return enc["v"]
    return None


def _expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义独立复算。"""
    kind = case["kind"]
    if kind == "assess_input":
        q, c = _dec(case["quality"]), _dec(case["cost"])
        ok = (case["seatIn"] and case["identOk"]
              and case["quality"]["t"] == "int" and 0 <= q <= 100
              and case["cost"]["t"] in ("int", "float")
              and math.isfinite(c) and 0 <= c <= 100000)
        return _canon({"error": None if ok else "invalid evaluation"})
    if kind == "assess_route":
        ok = case["bindingIn"] and not case["problemTruthy"]
        return _canon({"error": None if ok else "route not bound"})
    if kind == "assess_receipt":
        ok = (case["seatEq"] and case["invEq"] and case["stateCompleted"]
              and not case["temporaryTruthy"] and not case["deptTruthy"])
        return _canon({"error": None if ok else "formal seat receipt required"})
    if kind == "assess_attempt":
        ok = _dec(case["count"]) == 1 and all(case["fieldEq"])
        return _canon({"error": None if ok else "actual route mismatch"})
    if kind == "revision":
        return _canon({"ok": case["eq"],
                       "error": None if case["eq"] else "configuration changed"})
    if kind == "probe_input":
        ok = (case["seatIn"] and case["position"]["t"] == "int"
              and _dec(case["position"]) >= 0
              and case["allowSub"]["t"] == "bool")
        return _canon({"error": None if ok else "invalid test request"})
    if kind == "probe_revision":
        ok = case["expectedNone"] or case["eq"] is True
        return _canon({"error": None if ok else "configuration changed"})
    if kind == "probe_position":
        ok = _dec(case["position"]) < _dec(case["count"])
        return _canon({"error": None if ok else "candidate not found"})
    if kind == "probe_funding":
        return _canon({"error": None if case["allowed"]
                       else "candidate lacks funding authorization"})
    if kind == "probe_author":
        author = "muse.1" if case["action"] in (
            "review", "reject", "verify", "compliance") else None
        return _canon({"author": author})
    if kind == "recent":
        at_ok = case["at"]["t"] in ("int", "float")
        age_ok = bool(case["completedIsTrue"] and at_ok
                      and 0 <= _dec(case["now"]) - _dec(case["at"]) <= 900)
        recent = bool(case["completedIsTrue"] and at_ok and age_ok
                      and case["seatEq"] and case["invEq"]
                      and (not case["invIsProbe"] or case["outputReady"])
                      and case["stateCompleted"]
                      and not case["temporaryTruthy"] and not case["deptTruthy"]
                      and _dec(case["count"]) == 1 and all(case["fieldEq"]))
        return _canon({"recent": recent})
    if kind == "recommend_input":
        ok = (case["seatIn"] and case["minimum"]["t"] == "int"
              and 0 <= _dec(case["minimum"]) <= 100)
        return _canon({"error": None if ok else "invalid role or threshold"})
    if kind == "recommend_candidates":
        minimum = _dec(case["minimum"])
        qualifies, keys = [], []
        for item in case["items"]:
            q = False
            if item["external"] and item["recent"]:
                quality = item["quality"]
                if quality["t"] not in ("int", "float"):
                    return _canon({"exc": ["TypeError",
                        f"'>=' not supported between instances of "
                        f"'{quality['v']}' and 'int'"]})
                q = _dec(quality) >= minimum
            qualifies.append(q)
            keys.append((not q, -_dec(item["quality"]) if q else 0,
                         _dec(item["position"])))
        order = sorted(range(len(keys)), key=lambda i: keys[i])
        return _canon({"qualifies": qualifies, "order": order})
    if kind == "apply_gate":
        if not case["revisionEq"] or not case["evidenceEq"]:
            error = "configuration changed"
        elif not case["anyEligible"]:
            error = "no measured candidate meets minimum"
        else:
            error = None
        return _canon({"error": error})
    raise ValueError(f"未知 kind: {kind}")


def _judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛 _RustUnavailable。"""
    global LAST_RUST_ERROR
    try:
        expected = _expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "seat-selection-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _RustUnavailable("malformed_result: verdict contradicts facts")
    LAST_RUST_ERROR = None
    return json.loads(verdict)


def _gate(case):
    """判定门：error 非空抛 ValueError（与 oracle 同文案）；
    Rust 不可用 fail-closed 抛 ValueError rust-unavailable。"""
    global LAST_RUST_ERROR
    try:
        verdict = _judge(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise ValueError(f"rust-unavailable: {exc}") from exc
    if verdict.get("error"):
        raise ValueError(verdict["error"])
    return verdict


def assess(root, seat, binding, invocation, quality, cost_per_million, *, now=time.time):
    if _rust_disabled():
        return assess_python(root, seat, binding, invocation, quality,
                             cost_per_million, now=now)
    seat_in = seat in runtime.org.SEATS
    _gate({"kind": "assess_input", "seatIn": seat_in,
           "identOk": bool(runtime.identifier(invocation)) if seat_in else False,
           "quality": _enc(quality), "cost": _enc(cost_per_million)})
    _, registry, index, rev = config.snapshot(root, runtime)
    binding_in = binding in registry["seats"][seat]["bindings"]
    _gate({"kind": "assess_route", "bindingIn": binding_in,
           "problemTruthy": bool(config.binding_problem(binding, index))
           if binding_in else False})
    receipt = json.loads((Path(root) / "resource-receipts" / (invocation + ".json")).read_text())
    _gate({"kind": "assess_receipt",
           "seatEq": receipt.get("seat") == seat,
           "invEq": receipt.get("invocation") == invocation,
           "stateCompleted": receipt.get("state") == "completed",
           "temporaryTruthy": bool(receipt.get("temporary")),
           "deptTruthy": bool(receipt.get("departmentWorker"))})
    attempts = [a for a in receipt.get("attempts", []) if a.get("state") == "response_received"]
    _gate({"kind": "assess_attempt", "count": _enc(len(attempts)),
           "fieldEq": [attempts[0].get(k) == binding[k]
                       for k in ("sourceId", "platform", "model")]
           if len(attempts) == 1 else None})
    source = index[binding["sourceId"]]
    report = dict(version=1, seat=seat, binding=binding,
                  sourceDigest=config.revision({"source": source}, {}),
                  invocation=invocation, quality=quality,
                  costPerMillion=cost_per_million, measuredAt=now())
    with runtime.lock(Path(root) / ".organization.lock"):
        current_sources, current_registry, _ = config.read_locked(Path(root), runtime)
        _gate({"kind": "revision",
               "eq": config.revision(current_sources, current_registry) == rev})
        runtime.atomic_json(mark_path(root, seat, binding, source), report)
    return report


def probe(root, seat, position, *, expected_revision=None, allow_subscription=False, factory=runtime.open_client):
    if _rust_disabled():
        return probe_python(root, seat, position,
                            expected_revision=expected_revision,
                            allow_subscription=allow_subscription, factory=factory)
    _gate({"kind": "probe_input", "seatIn": seat in runtime.org.SEATS,
           "position": _enc(position), "allowSub": _enc(allow_subscription)})
    _, registry, index, revision = config.snapshot(root, runtime)
    bindings = registry["seats"][seat]["bindings"]
    _gate({"kind": "probe_revision",
           "expectedNone": expected_revision is None,
           "eq": None if expected_revision is None else revision == expected_revision})
    _gate({"kind": "probe_position", "position": _enc(position),
           "count": _enc(len(bindings))})
    binding = bindings[position]
    _gate({"kind": "probe_funding",
           "allowed": bool(runtime.goal_funding_allowed(
               index.get(binding["sourceId"], {}), allow_subscription))})
    action = runtime.org.SEATS[seat][1][0]
    author = _gate({"kind": "probe_author", "action": action})["author"]

    def authorized():
        global LAST_RUST_ERROR
        eq = config.snapshot(root, runtime)[3] == revision
        try:
            return bool(_judge({"kind": "revision", "eq": eq})["ok"])
        except _RustUnavailable as exc:
            LAST_RUST_ERROR = str(exc)
            return False

    rec = runtime.run_bound(root, index, [binding], "probe-" + uuid.uuid4().hex,
        "请只回复 READY。此调用用于检查岗位线路是否能返回文本。",
        seat=seat, action=action, author=author,
        allow_subscription=allow_subscription,
        factory=factory, before_prompt=authorized)
    return {"state": rec["state"], "invocation": rec["invocation"],
            "platform": binding["platform"], "model": binding["model"]}


def recent_response(root, seat, binding, source, now=time.time):
    if _rust_disabled():
        return recent_response_python(root, seat, binding, source, now)
    global LAST_RUST_ERROR
    recent = False
    responses = []
    if source:
        try:
            import bot_continuity
            health = json.loads(bot_continuity.evidence(root, seat, binding, source).read_text())
            invocation = health.get("invocation")
            if not runtime.identifier(invocation):
                raise ValueError("no verified seat receipt")
            rec = json.loads((Path(root) / "resource-receipts" / (invocation + ".json")).read_text())
            responses = [a for a in rec.get("attempts", []) if a.get("state") == "response_received"]
            completed = health["completed"] is True
            at = health["at"]
            at_numeric = type(at) in (int, float)
            # oracle 短路：completed 非 True 或 at 非数值时不调 now()
            now_val = now() if completed and at_numeric else None
            inv_is_probe = invocation.startswith("probe-")
            case = {"kind": "recent", "completedIsTrue": completed,
                    "at": _enc(at),
                    "now": _enc(now_val) if now_val is not None else None,
                    "seatEq": rec.get("seat") == seat,
                    "invEq": rec.get("invocation") == invocation,
                    "invIsProbe": inv_is_probe,
                    "outputReady": str(rec.get("output", "")).strip() == "READY"
                    if inv_is_probe else False,
                    "stateCompleted": rec.get("state") == "completed",
                    "temporaryTruthy": bool(rec.get("temporary")),
                    "deptTruthy": bool(rec.get("departmentWorker")),
                    "count": _enc(len(responses)),
                    "fieldEq": [responses[0].get(k) == binding[k]
                                for k in ("sourceId", "platform", "model")]
                    if len(responses) == 1 else None}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None
        try:
            recent = bool(_judge(case)["recent"])
        except _RustUnavailable as exc:
            LAST_RUST_ERROR = str(exc)
            return None
    return responses[0] if recent else None


def recommend(root, seat, minimum=0, *, now=time.time):
    if _rust_disabled():
        return recommend_python(root, seat, minimum, now=now)
    _gate({"kind": "recommend_input", "seatIn": seat in runtime.org.SEATS,
           "minimum": _enc(minimum)})
    _, registry, index, rev = config.snapshot(root, runtime)
    routes = registry["seats"][seat]["bindings"]
    import public_model_data as public
    try:
        data = json.loads((Path(root) / "public-model-data.json").read_text())
    except (OSError, ValueError):
        data = None
    candidates, items = [], []
    for pos, binding in enumerate(routes):
        source = index.get(binding["sourceId"])
        response = recent_response(root, seat, binding, source, now)
        recent = response is not None
        external = public.candidate(data, seat, binding, source, now=now, response=response) if source else None
        candidates.append(dict(binding=binding, eligible=False,
            quality=external["quality"] if external else None,
            price=external["price"] if external else None,
            provenance=external, recent=recent, position=pos))
        items.append({"external": bool(external), "recent": recent,
                      "quality": _enc(external["quality"]) if external else None,
                      "position": _enc(pos)})
    verdict = _gate({"kind": "recommend_candidates",
                     "minimum": _enc(minimum), "items": items})
    if "exc" in verdict:
        raise TypeError(verdict["exc"][1])
    for cand, qualifies in zip(candidates, verdict["qualifies"]):
        cand["eligible"] = qualifies
    candidates = [candidates[i] for i in verdict["order"]]
    evidence_revision = hashlib.sha256(json.dumps([data, candidates], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"revision": rev, "evidenceRevision": evidence_revision,
            "seat": seat, "minimum": minimum, "candidates": candidates}


def apply(root, seat, minimum, expected, evidence_expected=None):
    if _rust_disabled():
        return apply_python(root, seat, minimum, expected, evidence_expected)
    proposal = recommend(root, seat, minimum)
    _gate({"kind": "apply_gate",
           "revisionEq": proposal["revision"] == expected,
           "evidenceEq": evidence_expected == proposal["evidenceRevision"],
           "anyEligible": any(c["eligible"] for c in proposal["candidates"])})
    ordered = [c["binding"] for c in proposal["candidates"]]
    return config.change(root, runtime, expected, seat=seat, bindings=ordered)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir",required=True)
    sub=ap.add_subparsers(dest="command",required=True)
    a=sub.add_parser("probe")
    a.add_argument("--seat",required=True)
    a.add_argument("--position",required=True,type=int)
    a.add_argument("--allow-subscription",action="store_true")
    a=sub.add_parser("assess")
    for name in ("seat","binding","invocation","quality","cost-per-million"):
        a.add_argument("--"+name,required=True)
    for cmd in ("recommend","apply"):
        a=sub.add_parser(cmd)
        a.add_argument("--seat",required=True)
        a.add_argument("--minimum",type=int,default=0)
        if cmd=="apply":
            a.add_argument("--revision",required=True)
            a.add_argument("--evidence-revision",required=True)
    args=ap.parse_args()
    if args.command=="probe":
        result=probe(args.data_dir,args.seat,args.position,allow_subscription=args.allow_subscription)
    elif args.command=="assess":
        result=assess(args.data_dir,args.seat,json.loads(Path(args.binding).read_text()),
                      args.invocation,int(args.quality),float(args.cost_per_million))
    elif args.command=="recommend":
        result=recommend(args.data_dir,args.seat,args.minimum)
    else:
        result={"revision":apply(args.data_dir,args.seat,args.minimum,args.revision,args.evidence_revision)}
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    main()
