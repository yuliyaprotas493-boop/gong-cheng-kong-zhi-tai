"""Private owner correction and withdrawal across processes and scopes."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from owner_memory import change, import_item, list_items, recall
from scoped_memory import Scope, ScopedMemory


class OwnerMemory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "ledger"
        self.scope = Scope("owner", "project", "planner", "decision", 1, "personal")
        self.memory = ScopedMemory()
        self.expires = int(time.time())+600
        self.memory.grant(self.scope, expires_at=self.expires)
        self.data = dict(source="本人明确选择", scope="当前目标", text="只讨论", authorized=True,
                         audience=self.scope)

    def put(self, **changes):
        return import_item(self.db, "goal", "item", **(self.data | changes))

    def read(self, **changes):
        args = dict(memory=self.memory, scope=self.scope, now=int(time.time()), optional=("item",))
        return recall(self.db, "goal", **(args | changes))

    def test_empty_and_private(self):
        self.assertEqual(list_items(self.db, "goal"), [])
        self.assertEqual(self.read().texts, ())
        with self.assertRaises(PermissionError):
            self.put(authorized=1)
        self.assertEqual(list(self.db.parent.iterdir()), [])
        view = self.put(audience=None)
        self.assertEqual(set(view[0]), {"id", "source", "scope", "version", "text"})
        self.assertEqual(list_items(self.db, "different"), [])
        self.assertEqual(list_items(self.db.with_name("other"), "goal"), [])
        self.assertEqual(self.read().texts, ())
        with self.assertRaises(ValueError):
            change(self.db, "different", "item", 1)

    def test_restart_correction_and_withdraw(self):
        self.assertEqual(self.put(), self.put())
        self.assertEqual(self.read().texts, ("只讨论",))
        view = change(self.db, "goal", "item", 1, "仅建议")
        self.assertEqual((view[0]["text"], view[0]["version"]), ("仅建议", 2))
        self.assertEqual(self.read().texts, ("仅建议",))
        with self.assertRaises(ValueError):
            change(self.db, "goal", "item", 1, "旧版本")
        subprocess.run([sys.executable, "-c",
                        'import sys, owner_memory as m; m.change(sys.argv[1],"goal","item",2)',
                        str(self.db)], check=True, cwd=Path(__file__).parent)
        self.assertEqual(list_items(self.db, "goal"), [])
        self.assertEqual(self.read().texts, ())
        with self.assertRaises(ValueError):
            self.put()
        with self.assertRaises(ValueError):
            change(self.db, "goal", "item", 3, "旧版本")

    def test_scope_and_expiry(self):
        self.put()
        for change_scope in (dict(project="other"), dict(purpose="other"), dict(owner="other"),
                             dict(seat="other"), dict(generation=2)):
            scope = replace(self.scope, **change_scope)
            self.memory.grant(scope, expires_at=self.expires)
            self.assertEqual(self.read(scope=scope).texts, ())
        with self.assertRaises(PermissionError):
            self.read()
        with self.assertRaises(PermissionError):
            self.read(scope=scope, now=self.expires)
        self.memory.revoke(scope)
        with self.assertRaises(PermissionError):
            self.read(scope=scope)

    def test_compare_and_append(self):
        self.put()
        def edit(value):
            try:
                change(self.db, "goal", "item", 1, value)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(edit, ["A", "B"])), 1)
        for version, text in ((True, "A"), (2, ""), (2, "x"*1025)):
            with self.assertRaises(ValueError):
                change(self.db, "goal", "item", version, text)
