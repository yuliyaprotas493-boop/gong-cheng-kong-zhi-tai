"""Evidence-bound source ranking for a fixed seat, without modifying credentials."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import uuid

import model_resources as runtime
import resource_config as config


def mark_path(root, seat, binding, source):
    raw=json.dumps([seat,binding,source],sort_keys=True,ensure_ascii=False).encode()
    return Path(root)/"seat-evaluations"/seat/(hashlib.sha256(raw).hexdigest()+".json")


def assess(root, seat, binding, invocation, quality, cost_per_million, *, now=time.time):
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



def probe(root, seat, position, *, expected_revision=None, allow_subscription=False, factory=runtime.open_client):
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

def recent_response(root, seat, binding, source, now=time.time):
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


def recommend(root, seat, minimum=0, *, now=time.time):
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
        response = recent_response(root, seat, binding, source, now)
        recent = response is not None
        external = public.candidate(data, seat, binding, source, now=now, response=response) if source else None
        qualifies=bool(external and recent and external["quality"]>=minimum)
        candidates.append(dict(binding=binding,eligible=qualifies,
            quality=external["quality"] if external else None,
            price=external["price"] if external else None,
            provenance=external, recent=recent, position=pos))
    # Published benchmark scores are independent evidence of ability. Account
    # pricing cannot be inferred from a model name, so unknown price stays
    # unknown and is never silently priced as zero.
    candidates.sort(key=lambda c:(not c["eligible"], -c["quality"] if c["eligible"] else 0,c["position"]))
    evidence_revision=hashlib.sha256(json.dumps([data,candidates],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {"revision":rev,"evidenceRevision":evidence_revision,"seat":seat,"minimum":minimum,"candidates":candidates}



def apply(root, seat, minimum, expected, evidence_expected=None):
    proposal=recommend(root,seat,minimum)
    if proposal["revision"]!=expected or evidence_expected != proposal["evidenceRevision"]:
        raise ValueError("configuration changed")
    if not any(c["eligible"] for c in proposal["candidates"]):
        raise ValueError("no measured candidate meets minimum")
    # Preserve the unmeasured / lower-quality routes as fallbacks, but never
    # silently delete a route or bypass the existing last-seat protection.
    ordered=[c["binding"] for c in proposal["candidates"]]
    return config.change(root,runtime,expected,seat=seat,bindings=ordered)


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
