import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import mobile_goal as mobile
import terminal_session as session
import test_mobile_goal as fixture


class Terminal(unittest.TestCase):
    setUp = fixture.MobileTests.setUp
    owner = fixture.MobileTests.owner
    call = fixture.MobileTests.call

    def launch(self):
        actions = self.root / "actions.json"
        actions.write_text(json.dumps({"next": "step", "check": "progress"}))
        child = subprocess.Popen([sys.executable, "-I", "-B", session.__file__, str(self.file),
            self.id, str(actions), sys.executable, "-u", "-c",
            'import sys; print("ready"); exec("for i,s in enumerate(sys.stdin): print(i,s.strip())")'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        def cleanup():
            child.stdin.close()
            child.wait(timeout=4)
        self.addCleanup(cleanup)
        return child

    def launch_context_program(self):
        actions = self.root / "context-actions.json"
        actions.write_text(json.dumps({"next": "step"}))
        module_dir = str(Path(session.__file__).parent)
        program = ("import sys,time\n"
                   f"sys.path.insert(0, {module_dir!r})\n"
                   "import terminal_context\n"
                   "print('context-ready', flush=True)\n"
                   "seen=0\n"
                   "while True:\n"
                   " item=terminal_context.read_request()\n"
                   " if item and item['sequence']>seen:\n"
                   "  terminal_context.write_reply(item['sequence'], 'processed: '+item['text'])\n"
                   "  seen=item['sequence']\n"
                   " time.sleep(.01)\n")
        child = subprocess.Popen([sys.executable, "-I", "-B", session.__file__, str(self.file),
            self.id, str(actions), sys.executable, "-u", "-c", program],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        def cleanup():
            child.stdin.close()
            child.wait(timeout=4)
        self.addCleanup(cleanup)
        return child

    def wait_for(self, text):
        for _ in range(100):
            try:
                view = self.owner("terminal")
                if text in view["text"]:
                    return view
            except (FileNotFoundError, ConnectionRefusedError):
                pass
            time.sleep(.025)
        self.fail("terminal did not produce expected output")

    def test_cross_device_and_revocation(self):
        child = self.launch()
        view = self.wait_for("ready")
        self.call("terminal", False)
        with self.assertRaises(ValueError):
            self.owner("terminal-send " + view["token"] + " unknown")
        child.stdin.write(b"local\n")
        child.stdin.flush()
        next_view = self.wait_for("0 local")
        with self.assertRaises(ValueError):
            self.owner("terminal-send " + view["token"] + " next")
        command = "terminal-send " + next_view["token"] + " next"
        def send(_):
            try:
                return self.owner(command)
            except ValueError:
                return None
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(send, range(2)))
        self.assertCountEqual(replies,[{"inputWritten":"next"},None])
        self.wait_for("1 step")
        cfg = json.loads(self.file.read_text())
        cfg["goals"] = []
        self.file.write_text(json.dumps(cfg))
        self.assertEqual(child.wait(timeout=4),0)
        self.assertFalse(session.endpoint(cfg,self.digest).exists())

    def test_context_handoff_is_private_data_and_returns_bound_reply(self):
        self.call("terminal-context " + "a"*32 + " unauthorized", False)
        config = mobile.wake.read_config(self.file)
        oversized = "x" * (session.terminal_context.MAX_TEXT_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "too large"):
            session.request(config, self.digest,
                            "terminal-context " + "a"*32 + " " + oversized)
        child = self.launch_context_program()
        view = self.wait_for("context-ready")
        message = "请审阅这个上下文\n第二行"
        sent = self.owner("terminal-context " + view["token"] + " " + message)
        self.assertEqual(sent["sequence"], 1)
        self.assertEqual(sent["bytes"], len(message.encode("utf-8")))
        self.assertTrue(sent["contextSent"])
        with self.assertRaises(ValueError):
            self.owner("terminal-context " + view["token"] + " replay")
        reply = None
        for _ in range(100):
            reply = self.owner("terminal")
            if reply.get("contextReply"):
                break
            time.sleep(.025)
        self.assertEqual(reply["contextReply"], {
            "sequence": 1, "text": "processed: " + message})
        self.assertNotIn(message, reply["text"])
        address = session.endpoint(mobile.wake.read_config(self.file), self.digest)
        context_inbox = address.with_name(address.name + ".context-in.json")
        context_outbox = address.with_name(address.name + ".context-out.json")
        child.stdin.close()
        child.wait(timeout=4)
        self.assertFalse(address.exists())
        self.assertFalse(context_inbox.exists())
        self.assertFalse(context_outbox.exists())

    def test_bounded_screen_and_control_chars(self):
        screen = session.Screen({"check":"progress"})
        screen.append(b"x"*9000+b"\x1b[31mred\r\n")
        result = screen.handle("terminal",None)
        self.assertTrue(result["truncated"])
        self.assertNotIn("\x1b", result["text"])
        with self.assertRaises(ValueError):
            session.Screen({"bad":"one\ntwo"})

    def test_client_does_not_resend_on_disconnect(self):
        import mobile_terminal
        import contextlib
        import io
        calls = []
        def remote(profile, cmd):
            calls.append(cmd)
            if cmd == "terminal":
                return dict(token="a"*32, actions=["check"], text="ok", truncated=False)
            raise subprocess.TimeoutExpired("ssh", 20)
        keys = iter(["1","q"])
        with contextlib.redirect_stdout(io.StringIO()):
            mobile_terminal.interact("phone",remote,lambda _:next(keys))
        self.assertEqual(calls,["terminal","terminal-send "+"a"*32+" check","terminal"])

    def test_mobile_context_timeout_refreshes_without_resending(self):
        import mobile_terminal
        import contextlib
        import io
        calls = []
        views = iter([
            dict(token="a"*32, actions=[], text="ready", truncated=False),
            dict(token="b"*32, actions=[], text="ready", truncated=False),
        ])
        def remote(profile, cmd):
            calls.append(cmd)
            if cmd == "terminal":
                return next(views)
            raise subprocess.TimeoutExpired("ssh", 20)
        prompts = iter(["c", "handoff text", ".", "q"])
        with contextlib.redirect_stdout(io.StringIO()):
            mobile_terminal.interact("phone", remote, lambda _: next(prompts))
        self.assertEqual(calls, ["terminal", "terminal-context " + "a"*32 + " handoff text", "terminal"])
