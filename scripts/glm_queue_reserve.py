"""GLM queue reserve assessment helpers.

Reserve semantics (刑部审稳定收口5 改法3, 2026-12-19): reserve need is
judged by the *dispatchable* pool, not the nominal pending pool.  A
pending item that is hard-blocked (quota/family precheck, dependency,
write lock, review capacity, active claim, paused, pending approval)
is not a usable reserve; counting it made reserve_needed a false
negative (待派全被额度挡时仍报不缺储备).

Backward compatibility: ``dispatchable_pool_count`` is an optional
keyword on both assessors.  When omitted (legacy callers with no
precheck facts), the nominal pending count is used and the result is
explicitly marked ``reserve_basis="nominal_pending"`` so nobody
mistakes it for the dispatchable basis; refill-plan (which runs the
family/quota precheck) is authoritative in that case.
"""


def _check_bool(name: str, value) -> None:
    """Raise ValueError unless value is a bool."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be bool, got {type(value).__name__}")


def _check_count(name: str, value) -> None:
    """Raise ValueError unless value is a non-negative int (not bool)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be int, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value}")


def _result(reserve_needed: bool, dispatchable_pool_count=None,
            reserve_blocked: bool = False,
            reserve_basis: str = "nominal_pending") -> dict:
    """Build the standard assessment result."""
    return {
        "reserve_needed": reserve_needed,
        "action": "generate_reserve" if reserve_needed else "none",
        "dispatchable_pool_count": dispatchable_pool_count,
        "reserve_blocked": reserve_blocked,
        "reserve_basis": reserve_basis,
    }


def assess_queue(goal_done: bool, running: int, pending: int,
                 blocked: int, paused: int,
                 dispatchable_pool_count=None) -> dict:
    """Decide whether a reserve generation run is needed from queue state.

    ``pending`` is the nominal pending pool.  When
    ``dispatchable_pool_count`` is given it (not ``pending``) decides
    reserve need, and ``reserve_blocked`` reports "nominal pool
    non-empty but nothing in it is dispatchable".
    """
    _check_bool("goal_done", goal_done)
    for name, val in (("running", running), ("pending", pending),
                      ("blocked", blocked), ("paused", paused)):
        _check_count(name, val)
    if dispatchable_pool_count is not None:
        _check_count("dispatchable_pool_count", dispatchable_pool_count)
    effective = pending if dispatchable_pool_count is None \
        else dispatchable_pool_count
    reserve_needed = (not goal_done) and running == 0 and effective == 0
    reserve_blocked = bool(
        not goal_done and dispatchable_pool_count == 0 and pending > 0)
    return _result(
        reserve_needed,
        dispatchable_pool_count=dispatchable_pool_count,
        reserve_blocked=reserve_blocked,
        reserve_basis=("nominal_pending" if dispatchable_pool_count is None
                       else "dispatchable"))


def assess_from_counts(unfinished: int, only_unknown: bool,
                       ledger_pending: int, ledger_running: int,
                       dispatchable_pool_count=None,
                       nominal_pool_count=None) -> dict:
    """Decide reserve need from ledger counts, honoring only_unknown exception.

    ``ledger_running`` counts only 有账在跑 lanes (fresh worker
    heartbeat matched to a ledger 在跑 commitment; 稳定收口10
    盲区二).  Unledgered running lanes must be excluded by the
    caller and marked separately — they must not suppress
    ``reserve_needed``.
    ``ledger_pending`` is the nominal pending count (legacy basis).
    Callers that know which pending items are actually dispatchable
    pass ``dispatchable_pool_count`` (and optionally
    ``nominal_pool_count`` when their nominal pool is wider than
    ``ledger_pending``, e.g. including 封驳返工/暂停/待批准 items) so
    reserve need follows the dispatchable pool and ``reserve_blocked``
    can name the all-blocked case.  Omitting them keeps the legacy
    nominal semantics, marked via ``reserve_basis``.
    """
    _check_count("unfinished", unfinished)
    _check_bool("only_unknown", only_unknown)
    _check_count("ledger_pending", ledger_pending)
    _check_count("ledger_running", ledger_running)
    if dispatchable_pool_count is not None:
        _check_count("dispatchable_pool_count", dispatchable_pool_count)
    if nominal_pool_count is not None:
        _check_count("nominal_pool_count", nominal_pool_count)
    nominal = ledger_pending if nominal_pool_count is None \
        else nominal_pool_count
    base = assess_queue(goal_done=unfinished == 0, running=ledger_running,
                        pending=nominal, blocked=0, paused=0,
                        dispatchable_pool_count=dispatchable_pool_count)
    reserve_needed = base["reserve_needed"] and not only_unknown
    reserve_blocked = base["reserve_blocked"] and not only_unknown
    return _result(reserve_needed,
                   dispatchable_pool_count=dispatchable_pool_count,
                   reserve_blocked=reserve_blocked,
                   reserve_basis=base["reserve_basis"])
