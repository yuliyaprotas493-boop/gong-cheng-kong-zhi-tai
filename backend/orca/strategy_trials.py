"""Fixed offline scheduling trials. No provider, live enrollment or policy writer."""
from collections import Counter
from dataclasses import asdict, dataclass
import argparse
import hashlib
import json
from pathlib import Path

from decision_learning import learning_loop, subtraction_gate
import elastic_schedule
import model_resources as mr
from review_families import independent


@dataclass(frozen=True)
class Scenario:
    name: str
    deps: tuple
    sizes: tuple
    memory: int
    budget: int


# Synthetic DAGs, ordered by generation. Each fixture is its own request,
# document and graph family. A size is a number of source records to count.
_DEV = (
    Scenario("fan-in", ((), (), (), (0, 1, 2)), (3, 5, 2, 2), 2048, 110),
    Scenario("fork", ((), (0,), (0,), (0,), (0,)), (2, 2, 5, 4, 1), 1536, 120),
    Scenario("chains", ((), (), (0,), (1,), (2,), (3,)), (4, 2, 3, 5, 2, 1), 2048, 150),
)
_HOLD = (
    Scenario("diamond", ((), (0,), (0,), (1, 2)), (6, 1, 3, 2), 1536, 100),
    Scenario("flat", ((), (), (), (), (), ()), (1, 4, 2, 3, 5, 3), 2048, 160),
    Scenario("tree", ((), (), (), (), (0, 1), (2, 3), (4, 5)), (2, 1, 5, 1, 2, 3, 4), 2048, 180),
    Scenario("serial", ((), (0,), (1,), (2,), (3,)), (3, 4, 1, 2, 2), 1024, 110),
    Scenario("uneven", ((), (), (), (1,), (0, 2), (3,)), (7, 1, 2, 4, 3, 1), 1536, 155),
    Scenario("join-fork", ((), (), (0, 1), (2,), (2,), (2,)), (3, 4, 5, 1, 2, 1), 2048, 155),
)
_LIMITS = dict(maxWorkers=3, perSeat=3, reserveMiB=512, workerMiB=512)
# Pool index is also a resource identity. Reviewers have separate pools.
_MODELS = tuple(dict(sourceId=str(i), platform="fixture", model=f"offline-{i}") for i in range(6))
_FAMILIES = {(str(i), "fixture", f"offline-{i}"): f"family-{i%3}" for i in range(6)}
# Simulated quote = setup plus input size. Simulated milliseconds = setup plus
# per-record duration. The solver only sees prices, never measured outcomes.
_QUOTES = (6, 4, 5, 5, 3, 4)
_TIMES = (5, 6, 4, 4, 3, 5)
_BASE = (1, 1, "first")
_POLICIES = tuple((batch, width, route) for batch in (1, 2) for width in (1, 2, 3)
                  for route in ("first", "match"))
_hash = learning_loop.fingerprint


def _routes(author, routing):
    pools = [p for p in range(3) if _routes(p, routing)] if author is None else [
        r for r in (3, 4, 5) if independent(_FAMILIES, _MODELS[author], _MODELS[r])]
    return pools[:1] if routing == "first" else pools


def _produce(source):
    return dict(Counter(source))


def _verify(source, output):
    # Different algorithm, checking each bin against the original source.
    return output == {key: source.count(key) for key in set(source)}


def _play(binary, case, policy):
    if policy not in _POLICIES or len(case.deps) != len(case.sizes) or not case.deps:
        raise ValueError("invalid trial")
    batch, width, routing = policy
    done, trace, spent, duration, peak = {}, [], 0, 0, 0
    remaining = set(range(len(case.deps)))

    def result(state):
        return dict(state=state, accepted=len(done), spent=spent, simulatedMs=duration,
                    peak=peak, waves=len(trace), trace=trace, output=_hash(done))

    while remaining:
        ready = sorted(i for i in remaining if set(case.deps[i]) <= done.keys())
        if not ready:
            return result("blocked-dependency")
        groups = [tuple(ready[i:i+batch]) for i in range(0, len(ready), batch)]
        available = _routes(None, routing)
        if not available:
            return result("no-independent-route")
        reviews = {p: _routes(p, routing) for p in available}
        # If a whole frontier cannot be guaranteed, commit to one affordable
        # author/reviewer pair. Finish its review before considering more work.
        worst = max(_QUOTES[p] + max(_QUOTES[r] for r in reviews[p]) for p in available)
        tight = sum(worst + 2 * sum(case.sizes[i] for i in g) for g in groups) > case.budget - spent
        if tight:
            price, author, reviewer = min((_QUOTES[p] + _QUOTES[r], p, r)
                                          for p in available for r in reviews[p])
            group = next((g for g in groups
                          if price + 2 * sum(case.sizes[i] for i in g) <= case.budget - spent), None)
            if group is None:
                return result("budget")
            groups, available, reviews = [group], [author], {author: [reviewer]}
        authors, outputs, sources = {}, {}, {}
        for group in groups:
            for i in group:
                # Downstream jobs consume only previously verified counts.
                offset = sum(sum(done[d].values()) for d in case.deps[i])
                sources[i] = tuple((offset + i + n) % 5 for n in range(case.sizes[i]))
        for review in (False, True):
            pending = list(groups)
            while pending:
                eligible = [reviews[authors[g]] if review else available for g in pending]
                sizes = [sum(case.sizes[i] for i in g) for g in pending]
                prices = [[_QUOTES[p] + size for p in edges] for size, edges in zip(sizes, eligible)]
                # Protect the cost of an independent review for every authored group.
                reserve = 0
                if not review:
                    for group in groups:
                        possible = [authors[group]] if group in authors else available
                        reserve += sum(case.sizes[i] for i in group) + max(
                            min(_QUOTES[r] for r in reviews[p]) for p in possible)
                balance = case.budget - spent - reserve
                if balance < 0:
                    return result("budget")
                rows = [[0, [], [[p, 0] for p in edges]] for edges in eligible]
                pairs = elastic_schedule.solve(binary, rows, width, _LIMITS, case.memory,
                                                budget=(balance, prices))
                if not pairs:
                    return result("resource-or-budget")
                wave, rejected = [], False
                for index, pool in pairs:
                    group, size = pending[index], sizes[index]
                    if pool not in eligible[index]:
                        raise ValueError("unapproved route")
                    spent += _QUOTES[pool] + size
                    if spent + reserve > case.budget:
                        raise ValueError("over budget")
                    if review:
                        if not independent(_FAMILIES, _MODELS[authors[group]], _MODELS[pool]):
                            raise ValueError("correlated review")
                        if not all(_verify(sources[i], outputs[i]) for i in group):
                            rejected = True
                        else:
                            done.update({i: outputs[i] for i in group})
                            remaining.difference_update(group)
                    else:
                        authors[group] = pool
                        outputs.update({i: _produce(sources[i]) for i in group})
                    wave.append((group, pool, 10 + _TIMES[pool] * size))
                trace.append(wave)
                peak = max(peak, len(wave))
                duration += max(call[2] for call in wave)
                if rejected:
                    return result("review-rejected")
                processed = {pending[index] for index, _ in pairs}
                pending = [g for g in pending if g not in processed]
    return result("verified")


def _summary(results):
    return dict(verified=sum(r["state"] == "verified" for r in results),
                simulatedMs=sum(r["simulatedMs"] for r in results),
                simulatedCost=sum(r["spent"] for r in results), waves=sum(r["waves"] for r in results),
                peak=max(r["peak"] for r in results), traceDigest=_hash(results))


def _select(binary, development):
    trials = [(policy, _summary([_play(binary, case, policy) for case in development]))
              for policy in _POLICIES]
    eligible = [(s["simulatedMs"], s["simulatedCost"], p) for p, s in trials
                if s["verified"] == len(development)]
    if not eligible:
        raise ValueError("no eligible development policy")
    return min(eligible)[2], trials


def run(*, rollback=False):
    if type(rollback) is not bool:
        raise ValueError("invalid selection")
    binary = Path(mr.org._console_core_bin())
    fixtures = [asdict(c) for c in (*_DEV, *_HOLD)]
    if (len({c.name for c in (*_DEV, *_HOLD)}) != len(fixtures)
            or len({c.deps for c in (*_DEV, *_HOLD)}) != len(fixtures)):
        raise ValueError("repeated trial group")
    version = _hash([hashlib.sha256(p.read_bytes()).hexdigest() for p in
                     (binary, Path(__file__), Path(elastic_schedule.__file__))])
    frozen = _hash([version, fixtures, _BASE])
    if rollback:
        baseline = [_play(binary, c, _BASE) for c in _HOLD]
        old = _summary(baseline)
        if old["verified"] != len(_HOLD) or baseline != [_play(binary, c, _BASE) for c in _HOLD]:
            raise ValueError("baseline no longer reproducible")
        return dict(offline=True, active=False, manifest=frozen, version=version,
                    gate=dict(admit=False, reasons=["baseline-replay"]), development=[],
                    baseline=_BASE, candidate=None, selected=_BASE, selectedDigest=old["traceDigest"],
                    old=old, new=None, cases=[dict(name=c.name, baseline=a) for c, a in zip(_HOLD, baseline)],
                    note="仅回放本版本离线基线，未运行候选策略。耗时和费用均为模拟值。")
    candidate, development = _select(binary, _DEV)
    candidate_manifest = _hash([frozen, development, candidate])
    baseline = [_play(binary, c, _BASE) for c in _HOLD]
    trial = [_play(binary, c, candidate) for c in _HOLD]

    def record(policy, results):
        return dict(text=json.dumps(policy), holdout_pass=_summary(results)["verified"], holdout_total=len(results))

    gate = subtraction_gate.judge(record(_BASE, baseline), record(candidate, trial))
    for a, b in zip(baseline, trial):
        if a["state"] != "verified" or b["state"] != "verified" or a["output"] != b["output"]:
            gate["reasons"].append("incomplete-or-changed-output")
        if b["spent"] > a["spent"] or b["simulatedMs"] > a["simulatedMs"]:
            gate["reasons"].append("case-regression")
    old, new = _summary(baseline), _summary(trial)
    if new["simulatedMs"] >= old["simulatedMs"] and new["simulatedCost"] >= old["simulatedCost"]:
        gate["reasons"].append("no-improvement")
    gate["reasons"] = sorted(set(gate["reasons"]))
    gate["admit"] = not gate["reasons"]
    selected = candidate if gate["admit"] else None
    if selected is not None:
        replay = [_play(binary, c, selected) for c in _HOLD]
        if replay != trial:
            raise ValueError("selection changed on replay")
    return dict(offline=True, active=False, manifest=frozen, version=version, gate=gate,
                candidateManifest=candidate_manifest, development=development, baseline=_BASE, candidate=candidate, selected=selected,
                selectedDigest=_hash(replay) if selected is not None else None,
                old=old, new=new, cases=[dict(name=c.name, baseline=a, candidate=b)
                                         for c, a, b in zip(_HOLD, baseline, trial)],
                note="固定离线场景。策略依次为每批任务数、并行上限、路由方式。耗时和费用均为模拟值。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="运行本地固定调度样例，不接入线上配置。")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(rollback=args.rollback), ensure_ascii=False))
