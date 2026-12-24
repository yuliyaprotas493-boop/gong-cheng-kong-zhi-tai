"""Offline professional judgement. Inputs are trusted, versioned assessments,
never personal history. All weights in basis points, both scores on one scale.
No budget reservation, council creation, dispatch or authority here.
"""
from dataclasses import asdict, dataclass
from fractions import Fraction
import unicodedata

from decision_record import _text, _strings


def _integer(value):
    if type(value) is not int or not 0 <= value <= 10**15:
        raise ValueError("invalid nonnegative quantity")
    return value


@dataclass(frozen=True)
class Candidate:
    name: str
    short: int | None
    long: int | None
    eligible: bool
    evidence: tuple[str, ...]
    failure: str
    reopen: str
    veto: str | None = None  # A confirmed counterexample, not a model vote.
    reversible: bool = False
    cost: int | None = None
    delay: int | None = None

    def __post_init__(self):
        for item in (self.name, self.failure, self.reopen):
            _text(item)
        if self.veto is not None:
            _text(self.veto)
        if type(self.eligible) is not bool or type(self.reversible) is not bool:
            raise ValueError("invalid feasibility")
        if type(self.evidence) is not tuple or not _strings(self.evidence):
            raise ValueError("missing professional evidence")
        for number in (self.short, self.long, self.cost, self.delay):
            if number is not None:
                _integer(number)


EVIDENCE_RULE = "explicit-source-v1"


def known_source(source):
    # These are declared absence markers, not a substitute for actual
    # provenance checks by the trusted provider of the professional assessment.
    label = unicodedata.normalize("NFKC", source).strip().casefold()
    return label not in ("待验证", "待核实", "未验证", "未核验", "未知", "unknown", "unverified")


def pending_sources(result):
    """Protect comparisons, including old immutable advice, without blaming
    an unknown source or silently removing a feasible alternative."""
    names = [c["name"] for c in result["assessments"]
             if not c["evidence"] or not all(known_source(s) for s in c["evidence"])]
    if not names:
        return result
    pending = set(names)
    result = dict(result, evidence_pending=names, assessments=[
        dict(c, short=None, long=None) if c["name"] in pending else c for c in result["assessments"]])
    if pending.intersection(result["feasible"]):
        result.update(recommendation=None, alternative=None, long_term=None,
                      reason="unknown", boundaries=[])
        for key in ("frontier", "endpoints", "crossover"):
            result.pop(key, None)
    return result


def compare(candidates, weights):
    """Check the entire interval. Pairwise margins are linear, so the same
    winner at both ends also wins inside. Unresolved ties remain unknown.
    """
    if not 1 <= len(candidates) <= 64 or any(type(c) is not Candidate for c in candidates):
        raise ValueError("invalid candidates")
    if len({c.name for c in candidates}) != len(candidates):
        raise ValueError("duplicate candidate")
    low, high = weights
    if not _integer(low) <= _integer(high) <= 10000:
        raise ValueError("invalid interval")
    allowed = [c for c in candidates if c.eligible and c.veto is None]
    result = dict(recommendation=None, long_term=None, weights=[low, high],
                  alternative=None, boundaries=[], feasible=[c.name for c in allowed],
                  assessments=[asdict(c) for c in candidates],
                  excluded=[c.name for c in candidates if c not in allowed])
    result = pending_sources(result)
    if not allowed:
        return dict(result, reason="blocked")
    if result.get("reason") == "unknown" or any(c.long is None or c.short is None for c in allowed):
        return dict(result, reason="unknown")
    frontier = [c for c in allowed if not any(
        d.short >= c.short and d.long >= c.long and (d.short, d.long) != (c.short, c.long)
        for d in allowed)]
    result['frontier'] = [c.name for c in frontier]

    def rank(weight):
        def key(c):
            return (c.short * (10000 - weight) + c.long * weight, c.reversible,
                    c.cost is not None, -(c.cost or 0), c.delay is not None, -(c.delay or 0))
        return sorted(frontier, key=key, reverse=True)

    def winner(weight):
        ranked = rank(weight)
        if len(ranked) > 1:
            a, b = ranked[:2]
            if ((a.short-b.short) * (10000-weight) == (b.long-a.long) * weight
                    and a.reversible == b.reversible and a.cost == b.cost and a.delay == b.delay):
                return None
        return ranked[0].name

    left, right = winner(low), winner(high)
    result.update(endpoints=[left, right], long_term=winner(10000))
    # Only report intersections on the upper envelope. A third option
    # can dominate at the crossing of the two endpoint winners.
    points = set()
    for a in frontier:
        lower, upper = Fraction(0), Fraction(1)
        for b in frontier:
            delta = a.short - b.short
            divisor = delta + b.long - a.long
            if divisor > 0:
                upper = min(upper, Fraction(delta, divisor))
            elif divisor < 0:
                lower = max(lower, Fraction(delta, divisor))
        if lower <= upper:
            points.update(p for p in (lower, upper) if 0 < p < 1)
    ordered = [0, *sorted(points), 1]
    for start, point, end in zip(ordered, ordered[1:], ordered[2:]):
        before, after = winner((start+point)*5000), winner((point+end)*5000)
        if before != after:
            result["boundaries"].append(dict(weight=str(point), before=before, after=after))
    if left is None or left != right:
        inside = [p for p in points if low <= p*10000 <= high]
        if len(inside) == 1:
            result["crossover"] = str(inside[0])
        return dict(result, reason="sensitive")
    ranked = rank(Fraction(low+high, 2))
    return dict(result, recommendation=left, reason="stable",
                alternative=ranked[1].name if len(ranked) > 1 else None)


@dataclass(frozen=True)
class CallBudget:
    """Read-only snapshot. Each limit already includes settled and held calls."""
    total: int
    used: int
    decision_limit: int
    decision_used: int
    execution_remaining: int
    review_remaining: int
    retry_remaining: int

    def available(self):
        for value in vars(self).values():
            _integer(value)
        if self.decision_used > self.used:
            raise ValueError("inconsistent call counts")
        remaining = (self.total - self.used - self.execution_remaining
                     - self.review_remaining - self.retry_remaining)
        return max(0, min(remaining, self.decision_limit - self.decision_used))


@dataclass(frozen=True)
class Inquiry:
    question: str
    evidence_version: str
    purpose: str

    def __post_init__(self):
        for value in vars(self).values():
            _text(value)


@dataclass(frozen=True)
class Opinion:
    inquiry: Inquiry
    family: str
    recommendation: str
    alternative: str
    evidence: str
    unknown: str
    reconsider: str

    def __post_init__(self):
        if type(self.inquiry) is not Inquiry or self.recommendation == self.alternative:
            raise ValueError("invalid opinion")
        for value in (self.family, self.recommendation, self.alternative, self.evidence,
                      self.unknown, self.reconsider):
            _text(value)


def consult(result, *, inquiry, budget, authorized=False, changes_action=False,
            opinions=(), independent_of=(), planned=0):
    """One candidate question needs two slots. Only a registered council
    counts as planned, never a route or an uncommitted proposal.
    """
    if type(inquiry) is not Inquiry or type(budget) is not CallBudget:
        raise ValueError("invalid inquiry or budget")
    if (type(opinions) not in (list, tuple) or len(opinions) > 256
            or any(type(o) is not Opinion for o in opinions)):
        raise ValueError("invalid opinion")
    eligible = set(result.get("frontier", ()))
    families = {o.family.strip().casefold() for o in opinions if o.inquiry == inquiry
                and o.recommendation in eligible and o.alternative in eligible and known_source(o.evidence)}
    reusable = families.difference(f.strip().casefold() for f in _strings(independent_of))
    reusable.difference_update(("unknown", "unverified"))
    available = budget.available() - _integer(planned)
    if result["reason"] not in ("stable", "sensitive", "unknown", "blocked"):
        raise ValueError("invalid comparison")
    reason = (result["reason"] if result["reason"] != "sensitive" else
              "covered" if reusable else
              "no_change" if changes_action is not True else
              "unauthorized" if authorized is not True else
              "limit" if available < 0 else
              "pending" if planned else
              "limit" if available < 2 else "check")
    return dict(extra=int(reason == "check"), reason=reason,
                independent_families=len(reusable), planned=planned)


def opinion_pairs(steps):
    """Return complete opinion pairs associated with the original lead step."""
    from spend_stages import step_phase
    opinions = {s["key"]: s for s in steps if step_phase(s["key"]) == "consult"}
    leads = [s for s in steps if s["key"] not in opinions]
    pairs = []
    for i, lead in enumerate(leads):
        a, b = f"opinion_{i}_a", f"opinion_{i}_b"
        if not opinions.keys() & {a, b}:
            continue
        if (not {a, b} <= opinions.keys() or lead["dependsOn"][-2:] != [a, b]
                or opinions[a]["seat"] != lead["seat"] or opinions[b]["seat"] == lead["seat"]
                or any(opinions[key]["dependsOn"] != lead["dependsOn"][:-2]
                       or opinions[key]["action"] != lead["action"] for key in (a, b))):
            raise ValueError("invalid consultation pair")
        pairs.append((a, b))
    if len(opinions) != 2 * len(pairs):
        raise ValueError("unbound consultation steps")
    return pairs


def council_count(steps, record, step_key):
    """Count only pairs already present in the contract, never potential peers."""
    step = next(s for s in steps if s["key"] == step_key)
    return sum(2 for pair in opinion_pairs(steps) if set(pair) <= set(step["dependsOn"]))
