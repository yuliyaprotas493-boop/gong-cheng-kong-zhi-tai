import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import terminal_context as context


class TerminalContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.inbox = self.root / "inbox.json"
        self.outbox = self.root / "outbox.json"
        self.session = "a" * 32
        self.env = patch.dict(os.environ, {
            "ORCA_TERMINAL_CONTEXT_SESSION": self.session,
            "ORCA_TERMINAL_CONTEXT_INBOX": str(self.inbox),
            "ORCA_TERMINAL_CONTEXT_OUTBOX": str(self.outbox),
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_round_trip_is_bound_to_current_request(self):
        self.assertEqual(context.write_request(self.inbox, self.session, 1, "请检查\n第二行"), 19)
        request = context.read_request()
        self.assertEqual(request, {"version": 1, "sessionId": self.session,
                                   "sequence": 1, "text": "请检查\n第二行"})
        self.assertEqual(context.write_reply(1, "已核对"), len("已核对".encode()))
        self.assertEqual(context.read_reply(self.inbox, self.outbox, self.session, 1),
                         {"sequence": 1, "text": "已核对"})
        self.assertIsNone(context.read_reply(self.inbox, self.outbox, self.session, 2))

    def test_stale_or_cross_session_reply_is_rejected(self):
        context.write_request(self.inbox, self.session, 2, "current")
        with self.assertRaisesRegex(ValueError, "stale"):
            context.write_reply(1, "old reply")
        context.write_reply(2, "current reply")
        with self.assertRaisesRegex(ValueError, "session"):
            context.read_reply(self.inbox, self.outbox, "b" * 32, 2)

    def test_text_is_bounded_and_control_characters_are_rejected(self):
        self.assertEqual(context.validate_text("x" * context.MAX_TEXT_BYTES),
                         context.MAX_TEXT_BYTES)
        for text in ("", "x" * (context.MAX_TEXT_BYTES + 1), "bad\x00text", "bad\x1btext"):
            with self.subTest(text=repr(text[:12])):
                with self.assertRaises(ValueError):
                    context.validate_text(text)

    def test_request_rejects_malformed_packet_and_insecure_files(self):
        self.inbox.write_text(json.dumps({"version": 1, "sessionId": self.session,
                                          "sequence": 1, "text": "ok", "extra": 1}))
        self.inbox.chmod(0o600)
        with self.assertRaises(ValueError):
            context.read_request()
        self.inbox.unlink()
        self.inbox.write_text(json.dumps({"version": 1, "sessionId": self.session,
                                          "sequence": 1, "text": "ok"}))
        self.inbox.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            context.read_request()

    def test_symlink_and_wrong_session_sequence_are_not_followed(self):
        target = self.root / "outside.json"
        target.write_text(json.dumps({"version": 1, "sessionId": self.session,
                                      "sequence": 1, "text": "secret"}))
        target.chmod(0o600)
        self.inbox.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            context.read_request()
        self.inbox.unlink()
        context.write_request(self.inbox, self.session, 1, "current")
        self.assertIsNone(context.read_reply(self.inbox, self.outbox, self.session, 2))


if __name__ == "__main__":
    unittest.main()
