import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

try:
    import acp_console_client as client
except ModuleNotFoundError:
    from backend.orca import acp_console_client as client


class AcpConsoleInboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "inbox"

    def _console(self, hold=1):
        console = client.AcpConsole.__new__(client.AcpConsole)
        console.hold = hold
        console.cards = []
        console._id = 0
        sent = []
        console.send = sent.append
        return console, sent

    @staticmethod
    def _permission_message():
        return {
            "jsonrpc": "2.0",
            "id": 17,
            "method": "session/request_permission",
            "params": {
                "sessionId": "session-test",
                "toolCall": {"title": "write file"},
                "options": [
                    {"kind": "allow_once", "optionId": "allow-once"},
                    {"kind": "reject_once", "optionId": "reject-once"},
                ],
            },
        }

    def test_private_directories_and_atomic_records_ignore_permissive_umask(self):
        old_umask = os.umask(0)
        try:
            with patch.object(client, "INBOX", self.root):
                with client._private_inbox_dirs() as dirs:
                    self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
                    for path in (self.root / "pending", self.root / "decisions", self.root / "done"):
                        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
                    client._atomic_json_at(dirs["pending"], "card.json", {"ok": True})
                    record = self.root / "pending" / "card.json"
                    self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
                    self.assertEqual(client._read_json_at(dirs["pending"], "card.json"), {"ok": True})
        finally:
            os.umask(old_umask)

    def test_symlink_state_directory_fails_closed_without_writing_outside(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        self.root.mkdir(mode=0o700)
        (self.root / "pending").symlink_to(outside, target_is_directory=True)
        console, sent = self._console(hold=0)
        with patch.object(client, "INBOX", self.root):
            console.on_permission(self._permission_message())
        result = sent[-1]["result"]["outcome"]
        self.assertEqual(result, {"outcome": "selected", "optionId": "reject-once"})
        self.assertFalse(console.cards[-1]["authorized"])
        self.assertFalse(console.cards[-1]["storageReady"])
        self.assertEqual(list(outside.iterdir()), [])

    def test_symlink_in_inbox_root_path_is_rejected_before_creation(self):
        real_parent = Path(self.temp.name) / "real-parent"
        real_parent.mkdir()
        linked_parent = Path(self.temp.name) / "linked-parent"
        linked_parent.symlink_to(real_parent, target_is_directory=True)
        with patch.object(client, "INBOX", linked_parent / "inbox"):
            with self.assertRaises(OSError):
                with client._private_inbox_dirs():
                    self.fail("symlinked root path must not be opened")
        self.assertFalse((real_parent / "inbox").exists())

    def test_decision_symlink_and_oversize_are_rejected(self):
        target = Path(self.temp.name) / "outside.json"
        target.write_text('{"approver":"用户","kind":"allow"}', encoding="utf-8")
        with patch.object(client, "INBOX", self.root):
            with client._private_inbox_dirs() as dirs:
                (self.root / "decisions" / "linked.json").symlink_to(target)
                with self.assertRaises(OSError):
                    client._read_json_at(dirs["decisions"], "linked.json")
                oversized = self.root / "decisions" / "large.json"
                oversized.write_bytes(b"x" * (client.MAX_INBOX_RECORD_BYTES + 1))
                with self.assertRaises(ValueError):
                    client._read_json_at(dirs["decisions"], "large.json")
                fifo = self.root / "decisions" / "blocked.json"
                os.mkfifo(fifo)
                with self.assertRaises(ValueError):
                    client._read_json_at(dirs["decisions"], "blocked.json")
                hardlink_target = Path(self.temp.name) / "linked-target.json"
                hardlink_target.write_text('{"approver":"用户","kind":"allow"}',
                                           encoding="utf-8")
                os.link(hardlink_target, self.root / "decisions" / "hardlinked.json")
                with self.assertRaises(ValueError):
                    client._read_json_at(dirs["decisions"], "hardlinked.json")

    def test_non_string_approver_is_never_authorized(self):
        options = [{"kind": "allow_once", "optionId": "allow-once"},
                   {"kind": "reject_once", "optionId": "reject-once"}]
        choice = client._permission_selection(
            {"approver": ["用户"], "kind": "allow"}, options, True)
        self.assertFalse(choice["authorized"])
        self.assertEqual(choice["outcome"],
                         {"outcome": "selected", "optionId": "reject-once"})

    def test_malformed_provider_options_cancel_without_raising(self):
        decision = {"approver": "用户", "kind": "allow"}
        malformed = (
            {"kind": "reject_once", "optionId": "reject-once"},
            [None],
            [{"kind": "reject_once"}],
            [{"kind": "reject_once", "optionId": "x" * 1025}],
        )
        for options in malformed:
            with self.subTest(options=type(options).__name__):
                choice = client._permission_selection(decision, options, True)
                self.assertEqual(choice["outcome"], {"outcome": "cancelled"})

    def test_permission_decision_is_read_safely_archived_and_applied(self):
        console, sent = self._console(hold=1)
        message = self._permission_message()
        failure = []

        def answer_when_card_is_visible():
            try:
                deadline = time.time() + 2
                while time.time() < deadline:
                    pending = list((self.root / "pending").glob("*.json")) if (self.root / "pending").exists() else []
                    if pending:
                        rid = pending[0].stem
                        decision = self.root / "decisions" / f"{rid}.json"
                        decision.write_text(json.dumps({"approver": "用户", "kind": "allow"}),
                                            encoding="utf-8")
                        return
                    time.sleep(0.01)
                failure.append("pending permission card did not appear")
            except Exception as exc:
                failure.append(str(exc))

        responder = threading.Thread(target=answer_when_card_is_visible)
        with patch.object(client, "INBOX", self.root):
            responder.start()
            console.on_permission(message)
            responder.join(timeout=3)
        self.assertFalse(responder.is_alive())
        self.assertEqual(failure, [])
        self.assertEqual(sent[-1]["result"]["outcome"],
                         {"outcome": "selected", "optionId": "allow-once"})
        self.assertTrue(console.cards[-1]["authorized"])
        done = list((self.root / "done").glob("*.json"))
        self.assertEqual(len(done), 1)
        receipt = json.loads(done[0].read_text(encoding="utf-8"))
        self.assertTrue(receipt["authorized"])
        self.assertEqual(receipt["appliedOptionKind"], "allow_once")
        self.assertFalse(list((self.root / "pending").glob("*.json")))
        self.assertEqual(stat.S_IMODE(done[0].stat().st_mode), 0o600)

    def test_corrupt_decision_is_archived_but_never_authorizes(self):
        console, sent = self._console(hold=1)
        failure = []

        def write_corrupt_decision():
            deadline = time.time() + 2
            while time.time() < deadline:
                pending = list((self.root / "pending").glob("*.json")) if (self.root / "pending").exists() else []
                if pending:
                    (self.root / "decisions" / pending[0].name).write_text("{", encoding="utf-8")
                    return
                time.sleep(0.01)
            failure.append("pending permission card did not appear")

        responder = threading.Thread(target=write_corrupt_decision)
        with patch.object(client, "INBOX", self.root):
            responder.start()
            console.on_permission(self._permission_message())
            responder.join(timeout=3)
        self.assertFalse(responder.is_alive())
        self.assertEqual(failure, [])
        self.assertEqual(sent[-1]["result"]["outcome"],
                         {"outcome": "selected", "optionId": "reject-once"})
        self.assertFalse(console.cards[-1]["authorized"])
        receipt = json.loads(next((self.root / "done").glob("*.json")).read_text(encoding="utf-8"))
        self.assertIsNone(receipt["decision"])
        self.assertFalse(receipt["authorized"])
        self.assertEqual(receipt["appliedOptionKind"], "reject_once")

    def test_pending_cleanup_failure_archives_and_applies_rejection(self):
        console, sent = self._console(hold=1)
        failure = []

        def write_approval():
            deadline = time.time() + 2
            while time.time() < deadline:
                pending = list((self.root / "pending").glob("*.json")) if (self.root / "pending").exists() else []
                if pending:
                    (self.root / "decisions" / pending[0].name).write_text(
                        json.dumps({"approver": "用户", "kind": "allow"}), encoding="utf-8")
                    return
                time.sleep(0.01)
            failure.append("pending permission card did not appear")

        responder = threading.Thread(target=write_approval)
        real_unlink = client._unlink_at

        def unlink_then_fail(dir_fd, filename):
            real_unlink(dir_fd, filename)
            raise OSError("injected directory fsync failure")

        with patch.object(client, "INBOX", self.root), \
             patch.object(client, "_unlink_at", side_effect=unlink_then_fail):
            responder.start()
            console.on_permission(self._permission_message())
            responder.join(timeout=3)
        self.assertFalse(responder.is_alive())
        self.assertEqual(failure, [])
        self.assertEqual(sent[-1]["result"]["outcome"],
                         {"outcome": "selected", "optionId": "reject-once"})
        self.assertFalse(console.cards[-1]["authorized"])
        receipts = list((self.root / "done").glob("*.json"))
        self.assertEqual(len(receipts), 1)
        receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
        self.assertIsNone(receipt["decision"])
        self.assertFalse(receipt["authorized"])
        self.assertEqual(receipt["appliedOptionKind"], "reject_once")
        self.assertEqual(receipt["storageError"], "pending_cleanup_failed")


if __name__ == "__main__":
    unittest.main()
