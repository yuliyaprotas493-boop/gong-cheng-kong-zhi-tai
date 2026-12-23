"""Offline professional judgement. Inputs are trusted, versioned assessments,
never personal history. All weights in basis points, both scores on one scale.
No budget reservation, council creation, dispatch or authority here.
"""
from dataclasses import dataclass
from fractions import Fraction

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
                  excluded=[c.name for c in candidates if c not in allowed])
    if not allowed:
        return dict(result, reason="blocked")
    if any(c.long is None or c.short is None for c in allowed):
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
    if left is None or left != right:
        if left and right:
            a, b = rank(low)[0], rank(high)[0]
            result['crossover'] = str(Fraction(a.short-b.short, a.short-b.short+b.long-a.long))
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
    """A shadow plan for at most one additional question. A pending council
    already addresses this inquiry even when its independence is unproven.
    """
    if type(inquiry) is not Inquiry or type(budget) is not CallBudget:
        raise ValueError("invalid inquiry or budget")
    if any(type(o) is not Opinion for o in opinions):
        raise ValueError("invalid opinion")
    eligible = set(result.get("frontier", ()))
    families = {o.family for o in opinions if o.inquiry == inquiry
                and o.recommendation in eligible and o.alternative in eligible}
    reusable = families.difference(_strings(independent_of))
    available = budget.available() - _integer(planned)
    reason = ("stable" if result["reason"] != "sensitive" else
              "covered" if reusable else
              "pending" if planned else
              "no_change" if changes_action is not True else
              "unauthorized" if authorized is not True else
              "limit" if available < 1 else "check")
    return dict(extra=int(reason == "check"), reason=reason,
                independent_families=len(reusable), planned=planned)


def council_count(steps, record, step_key):
    """Count the existing planner's proposed additions, without activating them."""
    from bot_continuity import deliberate
    expanded = deliberate(steps, record)
    before = next(s for s in steps if s["key"] == step_key)
    after = next(s for s in expanded if s["key"] == step_key)
    return len(set(after["dependsOn"]).difference(before["dependsOn"]))
