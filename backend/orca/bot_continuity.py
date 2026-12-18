"""Local seat workspaces and short-lived evidence for roster changes."""
import hashlib
import json
import os
from pathlib import Path
import time


def workspace(root, seat):
    import organization
    if seat not in organization.SEATS:
        raise ValueError("unknown seat")
    base = Path(root).resolve()
    for name in ("bot-workspaces", seat):
        base = base / name
        base.mkdir(mode=0o700, exist_ok=True)
        if base.is_symlink() or not base.is_dir() or base.stat().st_uid != os.getuid():
            raise ValueError("unsafe seat workspace")
        if base.stat().st_mode & 0o077:
            raise ValueError("workspace must be private")
    return base


def evidence(root, seat, binding, source):
    key = hashlib.sha256(json.dumps([binding, source], sort_keys=True).encode()).hexdigest()
    return Path(root) / "bot-health" / seat / (key + ".json")


def prefer_healthy(root, seat, bindings, index, now):
    """Keep host order except for recent failures on this exact seat and route."""
    checked = now()
    def failed(binding):
        source = index.get(binding["sourceId"])
        if not source:
            return False
        try:
            health = json.loads(evidence(root, seat, binding, source).read_text())
            return (health["completed"] is False and type(health["at"]) in (int, float)
                    and 0 <= checked - health["at"] < 300)
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return sorted(bindings, key=failed)


def observe(runtime, root, seat, binding, source, ok, *, action=None, invocation=None):
    path = evidence(root, seat, binding, source)
    runtime.atomic_json(path, {"at": time.time(), "completed": ok, "invocation": invocation})
    if seat != "menxia.1":
        record_duty(runtime, root, seat, binding, source, action, invocation, ok)


def record_duty(runtime, root, seat, binding, source, action, invocation, ok, decision=None):
    if action and invocation and runtime.identifier(invocation):
        suffix = hashlib.sha256(json.dumps([action,binding,source],sort_keys=True).encode()).hexdigest()
        runtime.atomic_json(Path(root) / "bot-duty" / seat / (suffix + ".json"),
                            {"at":time.time(),"completed":ok,"action":action,"invocation":invocation,"decision":decision})


def coverage(root, runtime, registry, index, now=time.time):
    rows = []
    for key, label, _, _ in runtime.org.GROUPS:
        configured, recent = [], []
        for seat, row in registry["seats"].items():
            if seat.split(".")[0] != key:
                continue
            routes = runtime.goal_bindings(row["bindings"], index, True)
            mapped = any(index[b["sourceId"]].get("quotaProvider") for b in routes)
            for b in routes:
                source = index[b["sourceId"]]
                if mapped and not source.get("quotaProvider") and source["funding"] != "free":
                    continue
                if "text" not in source["models"].get(b["model"], {}).get("capabilities", []):
                    continue
                if seat not in configured:
                    configured.append(seat)
                try:
                    proof = json.loads(evidence(root, seat, b, source).read_text())
                    if proof["completed"] is not True or not 0 <= now() - proof["at"] <= 900:
                        continue
                    invocation = proof.get("invocation")
                    if runtime.identifier(invocation) and invocation.startswith("probe-"):
                        probe = json.loads((Path(root)/"resource-receipts"/(invocation+".json")).read_text())
                        if (probe["state"] != "completed" or probe["seat"] != seat
                                or probe["invocation"] != invocation or str(probe["output"]).strip() != "READY"):
                            continue
                    pool = Path(root) / "resource-pools" / (source["quotaPool"] + ".json")
                    if pool.exists() and json.loads(pool.read_text())["until"] > now():
                        continue
                    if runtime.goal_quota_wait(root, index, [b], True):
                        continue
                except (OSError, ValueError, TypeError, KeyError):
                    continue
                recent.append(seat)
                break
        rows.append(dict(department=label, configured=configured, recent=recent,
                         state="recent_success" if recent else "unverified" if configured else "unbound"))
    return rows


def protect(before, after):
    for old, new in zip(before, after, strict=True):
        for field in ("configured", "recent"):
            if old[field] and not new[field]:
                raise ValueError("last_department_route:" + old["department"] + ":" + field)


def councils(root, runtime, registry, index, allowed, subscription):
    """Freeze eligible independent pairs when Muse first receives a request."""
    pairs = {}
    for row in coverage(root, runtime, registry, index):
        pools = {}
        for seat in row["recent"]:
            if seat not in allowed:
                continue
            routes = runtime.goal_bindings(registry["seats"][seat]["bindings"], index, subscription)
            if not routes:
                continue
            # Only count recent success on the primary authorized route.
            single = {"seats": {seat: {"bindings": routes[:1]}}}
            if any(r["recent"] for r in coverage(root, runtime, single, index)):
                pools[seat] = {index[b["sourceId"]]["quotaPool"] for b in routes}
        for lead in sorted(pools):
            for peer in sorted(pools):
                if pools[lead].isdisjoint(pools[peer]):
                    pairs[lead] = peer
                    break
    return pairs


def deliberate(steps, record):
    # Keep downstream references to the lead's original key and reserve a retry.
    pairs = record.get("councils", {})
    if not pairs or "replanContext" in record:
        return steps
    limit = min(100, record["envelope"]["maxDispatches"] - 1)
    keys = {s["key"] for s in steps}
    result = []
    spare = limit - len(steps)
    for i, step in enumerate(steps):
        peer = pairs.get(step["seat"])
        names = [f"opinion_{i}_a", f"opinion_{i}_b"]
        if (spare >= 2 and step["effort"] == "max" and peer
                and step["action"] in record["eligible"].get(peer, [])
                and not keys.intersection(names)):
            for name, seat, focus in zip(names, [step["seat"], peer],
                                         ["提出首选方案并给出依据", "独立提出备选方案并检查失败风险"]):
                result.append({**step, "key": name, "seat": seat,
                               "instruction": focus + "。原任务如下\n" + step["instruction"]})
            step = {**step, "dependsOn": step["dependsOn"] + names,
                    "instruction": "比较两份意见，说明分歧与取舍，完成原任务。\n" + step["instruction"]}
            spare -= 2
        result.append(step)
    return result


def checkout(root, runtime, seat, repo, base):
    """Create a private local clone pinned to a commit; never reset a reused tree."""
    import engineering_artifact as artifact
    import subprocess
    import tempfile
    if seat not in runtime.org.SEATS or not artifact.COMMIT.fullmatch(base):
        raise ValueError("known seat and full commit required")
    source = Path(repo).resolve(strict=True)
    if Path(root).resolve().is_relative_to(source):
        raise ValueError("workspace data must be outside source repository")
    parent = workspace(root, seat)
    task = hashlib.sha256(os.fsencode(source) + b"\0" + base.encode()).hexdigest()
    target = parent / task
    env = dict(PATH=os.environ["PATH"], HOME=str(parent), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file",
               GIT_NO_LAZY_FETCH="1")

    def git(cwd, *args):
        return subprocess.run(["git", "--no-replace-objects", "-c", "core.hooksPath=/dev/null",
                               *args], cwd=cwd, env=env, timeout=120, capture_output=True,
                              check=True, text=True).stdout.strip()

    with runtime.lock(parent / (task + ".lock")):
        if target.is_symlink() or target.exists():
            raise ValueError("workspace exists; preserve existing changes")
        if git(source, "cat-file", "-t", base) != "commit":
            raise ValueError("invalid base")
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            tree = Path(tmp) / "checkout"
            git(tmp, "clone", "--no-local", "--no-checkout", "--template=", "--", str(source), str(tree))
            git(tree, "checkout", "--detach", base)
            git(tree, "remote", "remove", "origin")
            if git(tree, "rev-parse", "HEAD") != base:
                raise ValueError("base changed")
            tree.rename(target)
    return target


def duty_status(root, runtime, registry, index, now=time.time):
    """Role-specific evidence; configured routes and recent work are distinct."""
    result = []
    for seat, required in (("prince.1",("communicate","triage")),
                           ("shangshu.1",("dispatch","patrol")),
                           ("menxia.1",("review","reject"))):
        routes = registry["seats"][seat]["bindings"]
        duties = []
        for action in required:
            latest = None
            for binding in routes:
                source = index.get(binding["sourceId"])
                if not source:
                    continue
                suffix = hashlib.sha256(json.dumps([action,binding,source],sort_keys=True).encode()).hexdigest()
                try:
                    item = json.loads((Path(root)/"bot-duty"/seat/(suffix+".json")).read_text())
                    if item["action"] != action or item["completed"] is not True or not runtime.identifier(item["invocation"]):
                        continue
                    if item["invocation"].startswith("probe-"):
                        continue
                    receipt = json.loads((Path(root)/"resource-receipts"/(item["invocation"]+".json")).read_text())
                    if seat == "menxia.1":
                        decision = item.get("decision")
                        if (decision not in ("approve", "conditional", "reject")
                                or (action == "reject" and decision != "reject")
                                or json.loads(receipt["output"])["decision"] != decision):
                            continue
                    attempts = receipt["attempts"]
                    actual = attempts[-1]
                    if (receipt.get("purpose") == "route_probe" or receipt.get("invocation") != item["invocation"]
                            or receipt["state"] != "completed" or receipt["seat"] != seat or receipt.get("action") != ("review" if seat == "menxia.1" else action)
                            or receipt.get("temporary") or receipt.get("departmentWorker")
                            or actual["state"] != "response_received" or actual.get("stopReason") != "end_turn"
                            or any(actual[k] != binding[k] for k in ("sourceId", "platform", "model"))):
                        continue
                    age = now()-item["at"]
                    if not 0 <= age <= 900:
                        continue
                    candidate = {"action":action,"state":"recent_receipt","platform":actual["platform"],
                                 "model":actual["model"],"at":item["at"]}
                    if latest is None or candidate["at"] > latest["at"]:
                        latest = candidate
                except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
                    continue
            duties.append(latest or {"action":action,"state":"unverified"})
        result.append({"seat":seat,"configured":bool(routes),"duties":duties})
    return result
