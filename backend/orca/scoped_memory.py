"""Private per-ledger index for offline decisions, rebuilt from trusted inputs.

The host supplies the current scope, time (integer seconds), ACL and fact
history, never prompt fields. A bundle is a private snapshot, not authority:
compile again before reuse. Only audit() is suitable for public counters.
"""
from dataclasses import dataclass, field
from threading import Lock


def _number(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("invalid memory number")


def _identifier(value):
    if type(value) is not str or not value.strip() or len(value) > 512:
        raise ValueError("invalid memory identifier")


@dataclass(frozen=True, repr=False)
class Scope:
    owner: str
    project: str
    seat: str
    purpose: str
    generation: int
    visibility: str = "project"

    @property
    def partition(self):
        return self.owner, self.project, self.seat, self.purpose, self.visibility

    def __post_init__(self):
        _number(self.generation, 1)
        for value in self.partition:
            _identifier(value)


@dataclass(frozen=True, repr=False)
class Fact:
    ref: str
    version: int
    text: str
    source: str
    valid_from: int = 0
    known_at: int = 0
    valid_to: int | None = None
    kind: str = "original"
    condition: str = "scope"
    confidence: int = 100
    review: str = "unreviewed"

    def __post_init__(self):
        for value in (self.ref, self.source, self.kind, self.condition, self.review):
            _identifier(value)
        _number(self.version, 1)
        _number(self.valid_from)
        _number(self.known_at)
        _number(self.confidence)
        if self.valid_to is not None:
            _number(self.valid_to, self.valid_from + 1)
        if self.confidence > 100 or type(self.text) is not str or not self.text.strip():
            raise ValueError("invalid memory fact")


@dataclass(frozen=True, repr=False)
class Bundle:
    scope: Scope
    required: tuple[str, ...]
    optional: tuple[str, ...]
    refs: tuple[tuple[str, int], ...]
    texts: tuple[str, ...]
    omitted: tuple[tuple[str, str], ...]
    max_bytes: int
    used_bytes: int
    model_fields: tuple[str, ...] = field(default=("text",), init=False)

    @property
    def model_input(self):
        return "\n\n".join(self.texts)

    def audit(self):
        return {"required": len(self.required), "included": len(self.refs),
                "omitted": len(self.omitted), "bytes": self.used_bytes}


class ScopedMemory:
    """Exact lookup only. The single-entry cache never bypasses ACL or time checks."""

    def __init__(self):
        self._grants = {}
        self._facts = {}
        self._withdrawn = {}
        self._sources = {}
        self._cache = None
        self._lock = Lock()
        self._bindings = {}

    def watch(self, scope, token, required, invalidate):
        with self._lock:
            self._authorized(scope, 0)
            self._bindings[token] = (scope, tuple(required), invalidate)

    def check_binding(self, token, now):
        with self._lock:
            scope, required, _ = self._bindings[token]
        return self.compile(scope, required=required, now=now)

    def _invalidate(self, partition, ref=None):
        for token, (scope, required, invalidate) in tuple(self._bindings.items()):
            if scope.partition == partition and (ref is None or ref in required):
                invalidate()
                del self._bindings[token]

    def grant(self, scope, *, expires_at):
        _number(expires_at, 1)
        with self._lock:
            key = scope.partition
            prior = self._grants.get(key)
            if prior == (scope.generation, expires_at):
                return
            if prior and prior[0] >= scope.generation:
                raise PermissionError("stale memory grant")
            self._invalidate(key)
            self._grants[key] = scope.generation, expires_at
            self._facts[key] = {}
            self._withdrawn.setdefault(key, set())
            self._sources.setdefault(key, set())
            self._cache = None

    def _authorized(self, scope, now):
        generation, expiry = self._grants.get(scope.partition, (None, 0))
        if generation != scope.generation or now >= expiry:
            raise PermissionError("memory access denied")
        return self._facts[scope.partition]

    def revoke(self, scope):
        with self._lock:
            self._authorized(scope, 0)
            self._invalidate(scope.partition)
            self._grants[scope.partition] = scope.generation, 0
            self._facts.pop(scope.partition)
            self._cache = None

    def put(self, scope, fact):
        """Trusted ingest. Higher versions replace earlier ones for this ref."""
        with self._lock:
            records = self._authorized(scope, 0)
            if fact.ref in self._withdrawn[scope.partition] or fact.source in self._sources[scope.partition]:
                raise ValueError("withdrawn memory")
            history = records.setdefault(fact.ref, [])
            if history and history[-1].version >= fact.version:
                if fact in history:
                    return
                raise ValueError("conflicting memory version")
            if history and fact.known_at < history[-1].known_at:
                raise ValueError("out of order memory")
            self._invalidate(scope.partition, fact.ref)
            history.append(fact)
            self._cache = None

    def withdraw(self, scope, ref):
        """Keep a tombstone across replay, including for not-yet-indexed refs."""
        _identifier(ref)
        with self._lock:
            records = self._authorized(scope, 0)
            self._invalidate(scope.partition, ref)
            records.pop(ref, None)
            self._withdrawn[scope.partition].add(ref)
            self._cache = None

    def withdraw_source(self, scope, source):
        """Retire affected lineages, including corrections based on this source."""
        _identifier(source)
        with self._lock:
            records = self._authorized(scope, 0)
            self._sources[scope.partition].add(source)
            for ref, history in tuple(records.items()):
                if any(f.source == source for f in history):
                    self._invalidate(scope.partition, ref)
                    self._withdrawn[scope.partition].add(ref)
                    del records[ref]
            self._cache = None

    @staticmethod
    def _select(history, cutoff):
        # An expired correction must not resurrect an older version.
        for fact in reversed(history):
            if fact.valid_from <= cutoff and fact.known_at <= cutoff:
                if fact.valid_to is None or cutoff < fact.valid_to:
                    return fact
                break
        return None

    def compile(self, scope, *, required, now, optional=(), max_bytes=4096, as_of=None):
        """Trusted caller orders required originals, then optional facts by priority."""
        _number(now)
        _number(max_bytes, 1)
        cutoff = now if as_of is None else as_of
        _number(cutoff)
        if cutoff > now or not all(type(group) in (tuple, list) for group in (required, optional)):
            raise ValueError("invalid memory request")
        required, optional = tuple(required), tuple(optional)
        refs = required + optional
        if len(refs) > 256:
            raise ValueError("memory recall limit")
        for ref in refs:
            _identifier(ref)
        if len(set(refs)) != len(refs):
            raise ValueError("duplicate memory reference")
        with self._lock:
            records = self._authorized(scope, now)
            selected = tuple(self._select(records.get(ref) or (), cutoff) for ref in refs)
            versions = tuple(f.version if f else None for f in selected)
            key = scope, required, optional, versions, max_bytes
            if self._cache and self._cache[0] == key:
                return self._cache[1]
            included, texts, omitted = [], [], []
            used = 0
            for index, (ref, fact) in enumerate(zip(refs, selected)):
                mandatory = index < len(required)
                if not fact or (mandatory and fact.kind == "summary"):
                    if mandatory:
                        raise ValueError("required original unavailable")
                    omitted.append((ref, "unavailable"))
                    continue
                size = len(fact.text.encode("utf-8")) + (2 if texts else 0)
                if used + size > max_bytes:
                    if mandatory:
                        raise ValueError("required original exceeds memory budget")
                    omitted.append((ref, "budget"))
                    continue
                used += size
                included.append((ref, fact.version))
                texts.append(fact.text)
            bundle = Bundle(scope, required, optional, tuple(included), tuple(texts),
                            tuple(omitted), max_bytes, used)
            self._cache = key, bundle
            return bundle
