"""F04 private memory isolation. All owners, times and facts are synthetic."""
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
import unittest
from unittest.mock import patch

from scoped_memory import Fact, Scope, ScopedMemory


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.memory = ScopedMemory()
        self.scope = Scope("a", "project", "seat", "decision", 1)
        self.memory.grant(self.scope, expires_at=100)
        self.task = Fact("task", 1, "原文", "private-source")
        self.memory.put(self.scope, self.task)

    def read(self, scope=None, now=10, **kwargs):
        return self.memory.compile(scope or self.scope, required=("task",), now=now, **kwargs)

    def test_f04_acl_before_candidates_and_warm_cache(self):
        marker = "FORBIDDEN_74b13"
        capture = io.StringIO()
        for change in (dict(owner="b"), dict(project="other"), dict(seat="other"),
                       dict(purpose="other"), dict(visibility="personal")):
            foreign = replace(self.scope, **change)
            self.memory.grant(foreign, expires_at=100)
            self.memory.put(foreign, replace(self.task, text=marker))
            self.assertEqual(self.read(foreign).model_input, marker)
            with redirect_stdout(capture), redirect_stderr(capture):
                with patch.object(self.memory, "_select", wraps=self.memory._select) as select:
                    bundle = self.read()
                    self.assertIs(self.read(), bundle)
                    for call in select.call_args_list:
                        self.assertNotIn(marker, str([fact.text for fact in call.args[0]]))
                self.assertEqual(bundle.model_input, "原文")
                self.assertNotIn(marker, str((bundle.audit(), self.memory._cache[1].texts)))
                self.assertNotIn("private-source", str(bundle.audit()))
                self.assertNotIn("原文", repr(bundle))
        self.assertEqual(capture.getvalue(), "")

    def test_revoke_and_expiry_dominate_replay_and_warm_cache(self):
        self.read()
        with self.assertRaises(PermissionError):
            self.read(now=100, as_of=10)
        self.memory.revoke(self.scope)
        with patch.object(self.memory, "_select", side_effect=AssertionError):
            with self.assertRaises(PermissionError):
                self.read()
            with self.assertRaises(PermissionError):
                self.memory.grant(self.scope, expires_at=100)
        fresh = replace(self.scope, generation=2)
        self.memory.grant(fresh, expires_at=101)
        with self.assertRaises(ValueError):
            self.read(fresh)
        with self.assertRaises(PermissionError):
            self.read()

    def test_correction_and_retraction(self):
        first = self.read()
        updated = replace(self.task, version=2, text="新版", valid_from=12, known_at=15, valid_to=30)
        self.memory.put(self.scope, updated)
        self.memory.put(self.scope, updated)
        with self.assertRaises(ValueError):
            self.memory.put(self.scope, replace(updated, text="冲突"))
        self.assertEqual(self.read(now=20, as_of=14), first)
        self.assertEqual(self.read(now=20).refs, (("task", 2),))
        self.assertEqual(self.read(now=20).model_input, "新版")
        with self.assertRaises(ValueError):
            self.read(now=30)
        self.memory.withdraw(self.scope, "task")
        with self.assertRaises(ValueError):
            self.read(now=20, as_of=10)
        with self.assertRaises(ValueError):
            self.memory.put(self.scope, self.task)

    def test_required_bytes_and_optional_reasons(self):
        self.memory.put(self.scope, Fact("extra", 1, "A", "test"))
        self.memory.put(self.scope, Fact("future", 1, "B", "test", valid_from=17))
        with self.assertRaises(ValueError):
            self.read(max_bytes=5)
        bundle = self.read(max_bytes=8, optional=("extra", "future"))
        self.assertEqual(bundle.texts, ("原文",))
        self.assertEqual(bundle.used_bytes, 6)
        self.assertEqual(bundle.omitted, (("extra", "budget"), ("future", "unavailable")))
        self.assertEqual(self.read(max_bytes=9, optional=("extra",)).model_input, "原文\n\nA")

    def test_b2_source_withdrawal_survives_replay_and_new_generation(self):
        personal = replace(self.scope, visibility="personal")
        self.memory.grant(personal, expires_at=100)
        self.memory.put(personal, self.task)
        self.memory.put(personal, replace(self.task, source="derived", version=2, known_at=20))
        self.assertEqual(self.read(personal, now=25).refs, (("task", 2),))
        self.memory.withdraw_source(personal, self.task.source)
        for cutoff in (10, 25):
            with self.assertRaises(ValueError):
                self.read(personal, now=25, as_of=cutoff)
        self.assertEqual(self.read().refs, (("task", 1),))
        fresh = replace(personal, generation=2)
        self.memory.grant(fresh, expires_at=101)
        for fact in (replace(self.task, source="derived"), replace(self.task, ref="alias")):
            with self.assertRaises(ValueError):
                self.memory.put(fresh, fact)

    def test_b2_bound_and_summary(self):
        self.memory.put(self.scope, replace(self.task, version=2, kind="summary"))
        with self.assertRaises(ValueError):
            self.read()
        with self.assertRaises(ValueError):
            self.read(optional=tuple(map(str, range(256))))

    def test_invalid_or_ambiguous_input(self):
        for kwargs in (dict(now=True), dict(as_of=11), dict(max_bytes=-1),
                       dict(optional=("task",)), dict(optional="extra")):
            with self.assertRaises(ValueError):
                self.read(**kwargs)
        with self.assertRaises(ValueError):
            replace(self.scope, generation=True)
        with self.assertRaises(ValueError):
            replace(self.task, source=" ")


if __name__ == "__main__":
    unittest.main()
