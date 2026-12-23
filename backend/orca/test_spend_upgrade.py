"""Isolated legacy fixtures. Real archived writers run in check_spend_upgrade.py."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import spend_account as account
import spend_upgrade as migration


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}))
        for key in ("SSH_ORIGINAL_COMMAND", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
            os.environ.pop(key, None)
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "original"
        self.root.mkdir(mode=0o700)
        self.marker = self.root / account.MARKER
        self.marker.write_text("1" * 32)
        self.witness = self.root / account.history.FILE
        private = self.root / account.ACCOUNT
        private.mkdir(mode=0o700)
        self.file = private / "account.sqlite3"
        with closing(sqlite3.connect(self.file)) as db:
            db.executescript(account.SCHEMA)
            db.execute("INSERT INTO balance VALUES(1,?,'CNY',1,100,0,6)", ("1" * 32,))
            db.execute("INSERT INTO prices VALUES(?,10)", ("a" * 64,))
            db.execute("INSERT INTO charges VALUES('job',?,?,NULL,1,10,20,6,?,21)",
                       ("b" * 64, "a" * 64, "c" * 64))
            db.commit()
        self.approval = base / "approval"
        self.approval.touch(mode=0o600)
        self.approve()

    def approve(self, **changes):
        obj = dict(identity="1" * 32, dataDir=str(self.root), offline=True, reconciled=True,
                   ledgerSha256=hashlib.sha256(self.file.read_bytes()).hexdigest())
        obj.update(changes)
        self.approval.write_text(json.dumps(obj))

    def migrate(self):
        migration.upgrade(self.root, self.approval)

    def denied(self):
        before = self.file.read_bytes(), self.marker.read_bytes(), self.witness.exists()
        with self.assertRaises((ValueError, OSError, sqlite3.Error)):
            self.migrate()
        self.assertEqual(before, (self.file.read_bytes(), self.marker.read_bytes(), self.witness.exists()))

    def test_require_explicit_confirmation(self):
        for changes in (dict(identity="2" * 32), dict(dataDir="/"), dict(ledgerSha256="f" * 64),
                        dict(offline=False), dict(reconciled=1), dict(extra=True)):
            self.approve(**changes)
            self.denied()
        self.approve()
        self.approval.write_text('{"offline":false,' + self.approval.read_text()[1:])
        self.denied()
        self.approval.unlink()
        self.denied()

    def test_local_private_approval_only(self):
        with patch.dict(os.environ, SSH_CLIENT="local"):
            self.denied()
        for path, mode in ((self.root, 0o755), (self.approval.parent, 0o750), (self.approval, 0o644)):
            original = path.stat().st_mode & 0o777
            path.chmod(mode)
            self.denied()
            path.chmod(original)
        original = self.approval.rename(self.approval.with_suffix(".orig"))
        self.approval.symlink_to(original)
        self.denied()
        self.approval.unlink()
        self.approval.hardlink_to(original)
        self.denied()
        self.approval.unlink()
        self.approval = original.rename(self.root / "approval")
        self.denied()

    def test_legacy_or_new_ledger_without_evidence_cannot_be_endorsed(self):
        self.witness.touch(mode=0o600)
        self.denied()
        self.witness.unlink()
        self.migrate()
        self.denied()
        self.witness.unlink()
        self.denied()

    def test_active_writer_and_incomplete_journal_are_blocked(self):
        with closing(sqlite3.connect(self.file)) as db:
            db.execute("BEGIN IMMEDIATE")
            self.denied()
        Path(str(self.file) + "-journal").touch()
        self.denied()

    def test_recheck_approval_inside_sqlite_lock(self):
        read = migration._approval

        def replace(*args):
            result = read(*args)
            self.approve(offline=False)
            return result

        with patch.object(migration, "_approval", side_effect=replace):
            self.denied()

    def test_invalid_balances_unresolved_and_missing_schema(self):
        for sql in ("UPDATE balance SET spent=0",
                    "UPDATE charges SET actual=NULL,evidence=NULL,settled=NULL",
                    "UPDATE balance SET held=10",
                    "UPDATE charges SET actual=6,evidence='invalid',settled=21",
                    "UPDATE balance SET held=0,spent=6",
                    "DROP INDEX pending"):
            with closing(sqlite3.connect(self.file, isolation_level=None)) as db:
                db.execute(sql)
            self.approve()
            self.denied()

    def test_equal_total_cannot_replace_previously_approved_rows(self):
        with closing(sqlite3.connect(self.file, isolation_level=None)) as db:
            db.execute("UPDATE charges SET invocation='other'")
        self.denied()

    def test_interrupted_before_publish_requires_same_approval(self):
        before = self.file.read_bytes()
        with patch.object(os, "rename", side_effect=OSError("power loss")), self.assertRaises(OSError):
            self.migrate()
        self.assertFalse(self.witness.exists())
        self.assertTrue(self.marker.read_text().startswith("upgrading:"))
        with self.assertRaises(account.BudgetError):
            account.status(self.root)
        original = self.approval.read_bytes()
        self.approval.write_bytes(original + b" ")
        self.denied()
        self.approval.write_bytes(original)
        self.migrate()
        self.assertEqual(before, self.file.read_bytes())
        self.assertEqual(account.status(self.root)["availableMicros"], 94)
        for path in (self.marker, self.witness):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def interrupt_after_publish(self):
        original = migration._replace

        def stop(root, work, value):
            if value.startswith(account.history.PREFIX):
                raise OSError("before activation")
            return original(root, work, value)

        with patch.object(migration, "_replace", side_effect=stop), self.assertRaises(OSError):
            self.migrate()
        self.assertTrue(self.witness.exists())

    def test_published_upgrade_can_finish_only_once(self):
        self.interrupt_after_publish()
        before = self.witness.read_bytes()
        self.migrate()
        self.assertEqual(self.witness.read_bytes(), before)
        self.assertEqual(account.status(self.root)["spentMicros"], 6)
        self.denied()

    def test_published_damage_cannot_be_rebuilt(self):
        self.interrupt_after_publish()
        with closing(sqlite3.connect(self.witness, isolation_level=None)) as db:
            db.execute("DELETE FROM events")
        self.denied()


if __name__ == "__main__":
    unittest.main()
