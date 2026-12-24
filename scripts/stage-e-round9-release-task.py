#!/usr/bin/env python3
"""Stage E Round 9 · 全新未参与调优的真实复杂任务：服务发布与依赖上线审计（Release Audit）。

生成 services.json（45 个微服务：版本约束、区域、CPU 预算、依赖）与 release_plan.jsonl（约 200 条上线事件），
并用独立参考实现计算 release_audit.json 的确定性基准；check 子命令供宿主在 bwrap 中逐字段精确比对。
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

REGIONS = {"cn-north": 40, "cn-east": 36, "ap-south": 30}


def vt(v: str) -> tuple:
    return tuple(int(x) for x in str(v).split("."))


def satisfies(version: str, constraint: str) -> bool:
    try:
        v = vt(version)
    except ValueError:
        return False
    for part in constraint.split():
        op = ">=" if part.startswith(">=") else "<=" if part.startswith("<=") else part[0]
        rhs = vt(part[len(op):])
        if op == ">=" and not v >= rhs:
            return False
        if op == "<=" and not v <= rhs:
            return False
        if op == "<" and not v < rhs:
            return False
        if op == ">" and not v > rhs:
            return False
        if op == "=" and not v == rhs:
            return False
    return True


def build_release_dataset(seed: int = 20261225) -> tuple[dict[str, str], dict]:
    rng = random.Random(seed)
    names = [f"svc-{i:02d}" for i in range(1, 46)]
    services = []
    for i, n in enumerate(names):
        major = rng.choice([1, 2, 3])
        deps = sorted(rng.sample(names[:i], k=min(i, rng.choice([0, 1, 1, 2]))))
        services.append({"name": n, "region": rng.choice(list(REGIONS)), "cpu": rng.randint(2, 9),
                         "allowedVersions": f">={major}.0.0 <{major + 1}.0.0", "dependsOn": deps,
                         "_major": major})
    by = {s["name"]: s for s in services}
    # 注入两个依赖环：svc-12 -> svc-30 -> svc-12；svc-05 -> svc-21 -> svc-38 -> svc-05
    by["svc-12"]["dependsOn"] = sorted(set(by["svc-12"]["dependsOn"]) | {"svc-30"})
    by["svc-30"]["dependsOn"] = sorted(set(by["svc-30"]["dependsOn"]) | {"svc-12"})
    by["svc-05"]["dependsOn"] = sorted(set(by["svc-05"]["dependsOn"]) | {"svc-21"})
    by["svc-21"]["dependsOn"] = sorted(set(by["svc-21"]["dependsOn"]) | {"svc-38"})
    by["svc-38"]["dependsOn"] = sorted(set(by["svc-38"]["dependsOn"]) | {"svc-05"})
    events = []
    order = names[:]
    rng.shuffle(order)
    for rnd in range(4):
        for n in order:
            if rng.random() < (0.25 if rnd else 0.05):
                continue
            s = by[n]
            m = s["_major"]
            ver = f"{m}.{rng.randint(0, 9)}.{rng.randint(0, 9)}"
            if rng.random() < 0.12:
                ver = f"{m + 1}.{rng.randint(0, 3)}.0"
            events.append({"service": n, "version": ver, "region": s["region"]})
    events = events[:200]
    while len(events) < 200:
        n = rng.choice(names)
        events.append({"service": n, "version": f"{by[n]['_major']}.1.0", "region": by[n]["region"]})
    for i, e in enumerate(events, 1):
        e["seq"] = i
        if rng.random() < 0.06:
            e["region"] = rng.choice([r for r in REGIONS if r != e["region"]])
    clean = [{k: v for k, v in s.items() if k != "_major"} for s in services]
    files = {"services.json": json.dumps({"regions": {r: {"cpuCapacity": c} for r, c in REGIONS.items()},
                                          "services": clean}, ensure_ascii=False, indent=1) + "\n",
             "release_plan.jsonl": "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)}
    return files, reference_audit(files)


def reference_audit(files: dict[str, str]) -> dict:
    spec = json.loads(files["services.json"])
    svc = {s["name"]: s for s in spec["services"]}
    caps = {r: c["cpuCapacity"] for r, c in spec["regions"].items()}
    events = [json.loads(x) for x in files["release_plan.jsonl"].splitlines() if x.strip()]
    # 依赖环：Tarjan SCC，大小 > 1 或自环
    index, low, stack, on, sccs, counter = {}, {}, [], set(), [], [0]

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in svc[v]["dependsOn"]:
            if w not in svc:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    sys.setrecursionlimit(10000)
    for n in svc:
        if n not in index:
            strong(n)
    cycles = sorted(sorted(c) for c in sccs if len(c) > 1 or svc[c[0]]["name"] in svc[c[0]]["dependsOn"])
    cyclic = {n for c in cycles for n in c}
    blocked = set(cyclic)
    changed = True
    while changed:
        changed = False
        for n, s in svc.items():
            if n not in blocked and any(d in blocked for d in s["dependsOn"]):
                blocked.add(n)
                changed = True
    free = set(svc) - blocked
    order, done = [], set()
    while len(done) < len(free):
        ready = sorted(n for n in free - done if all(d in done for d in svc[n]["dependsOn"] if d in svc))
        order.append(ready[0])
        done.add(ready[0])
    deployed, usage = set(), {r: 0 for r in caps}
    version_conflicts, out_of_order, capacity, valid = [], [], [], 0
    for e in events:
        s = svc.get(e["service"])
        if s is None:
            continue
        bad = False
        if not satisfies(e["version"], s["allowedVersions"]):
            version_conflicts.append({"seq": e["seq"], "service": e["service"], "version": e["version"],
                                      "allowedVersions": s["allowedVersions"]})
            bad = True
        missing = sorted(d for d in s["dependsOn"] if d not in deployed)
        if missing or e["service"] in cyclic:
            out_of_order.append({"seq": e["seq"], "service": e["service"], "missingDependencies": missing})
            bad = True
        region = e.get("region") or s["region"]
        if e["service"] not in deployed and usage.get(region, 0) + s["cpu"] > caps.get(region, 0):
            capacity.append({"seq": e["seq"], "service": e["service"], "region": region,
                             "usedCpu": usage.get(region, 0), "requestedCpu": s["cpu"], "capacity": caps.get(region, 0)})
            bad = True
        if region != s["region"] and not bad:
            pass
        if not bad:
            valid += 1
            if e["service"] not in deployed:
                deployed.add(e["service"])
                usage[region] = usage.get(region, 0) + s["cpu"]
    return {"totalEvents": len(events), "validReleases": valid, "invalidReleases": len(events) - valid,
            "cycles": cycles, "versionConflicts": version_conflicts, "outOfOrderReleases": out_of_order,
            "capacityViolations": capacity, "safeRolloutOrder": order, "blockedServices": sorted(blocked),
            "finalRegionCpu": usage}


GOAL_RELEASE = (
    "当前工作区有两份发布数据：services.json（regions 给出各区域 cpuCapacity；services 列出每个微服务的 name、region、cpu、"
    "allowedVersions 版本约束、dependsOn 依赖）和 release_plan.jsonl（按 seq 顺序的上线事件，每行含 seq、service、version、region）。\n"
    "请审计发布计划并输出 release_audit.json（合法 JSON 对象，且只能包含下列顶层键）：\n"
    "规则：\n"
    "1. 版本约束 allowedVersions 由空格分隔的比较子句组成（如 \">=2.0.0 <3.0.0\"），按语义化版本逐段数值比较；不满足即为版本冲突。\n"
    "2. 依赖环：在 services 的 dependsOn 图中，找出所有处于环中的服务（强连通分量大小>1 或自依赖）。cycles 为环列表，每个环内服务名升序，环列表按各自第一个服务名升序。\n"
    "3. 逐条按 seq 顺序处理事件。一条事件有效当且仅当：版本满足约束；该服务不在任何依赖环中，且其 dependsOn 中每个依赖服务此前已至少有一次有效上线；"
    "并且若该服务此前尚未有效上线，则事件 region 的已占用 CPU 加上该服务 cpu 不超过该区域 cpuCapacity（已上线服务重复上线不再占用 CPU）。"
    "只要违反任一条即无效；无效事件不改变已上线集合与区域占用。事件 region 与服务声明 region 不同不影响判定，只按事件 region 计算容量。\n"
    "4. versionConflicts 列出所有版本冲突事件 {seq, service, version, allowedVersions}；outOfOrderReleases 列出所有依赖未就绪或服务处于环中的事件 "
    "{seq, service, missingDependencies}（missingDependencies 为尚未有效上线的依赖名升序，可为空列表）；capacityViolations 列出所有容量超限事件 "
    "{seq, service, region, usedCpu, requestedCpu, capacity}（usedCpu 为该事件处理前该区域已占用 CPU，requestedCpu 为服务 cpu）。三个列表均按 seq 升序，"
    "同一事件可同时出现在多个列表。\n"
    "5. blockedServices：环中服务，以及（传递地）依赖任何被阻塞服务的服务，名称升序。safeRolloutOrder：其余服务的安全上线顺序，依赖在前；"
    "每一步在依赖均已排入的可选服务中取名称最小者。\n"
    "6. finalRegionCpu：全部事件处理后各区域已占用 CPU 的对象。\n"
    "顶层键：totalEvents, validReleases, invalidReleases, cycles, versionConflicts, outOfOrderReleases, capacityViolations, "
    "safeRolloutOrder, blockedServices, finalRegionCpu。所有计数与列表必须精确。"
)


def check(report: Path, truth: dict) -> dict:
    try:
        got = json.loads(report.read_text("utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"passed": False, "matchedFields": f"0/{len(truth)}", "reason": f"cannot read report: {e}"}
    if not isinstance(got, dict):
        return {"passed": False, "matchedFields": f"0/{len(truth)}", "reason": "report is not an object"}
    bad = [k for k, v in truth.items() if got.get(k) != v]
    extra = sorted(set(got) - set(truth))
    return {"passed": not bad and not extra, "matchedFields": f"{len(truth) - len(bad)}/{len(truth)}",
            "mismatches": bad, "extra": extra}


if __name__ == "__main__":
    if sys.argv[1] == "check":
        files = {"services.json": Path("services.json").read_text("utf-8"),
                 "release_plan.jsonl": Path("release_plan.jsonl").read_text("utf-8")}
        truth = reference_audit(files)
        res = check(Path("release_audit.json"), truth)
        print("RELEASE", "OK" if res["passed"] else "FAIL", json.dumps(res, ensure_ascii=False))
        for k in res.get("mismatches") or []:
            print(" field", k, "expected", json.dumps(truth[k], ensure_ascii=False)[:300])
        sys.exit(0 if res["passed"] else 1)
    files, truth = build_release_dataset()
    print(json.dumps({k: (v if not isinstance(v, list) or len(v) < 4 else f"<{len(v)} items>") for k, v in truth.items()},
                     ensure_ascii=False))
