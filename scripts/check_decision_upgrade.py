#!/usr/bin/env python3
"""d6f9120 的真实私库写入与当前版本读取，在两个独立离线进程中完成。"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from check_goal_origin_upgrade import ROOT, CORE, BOUND, archive


def prepare(now):
    import test_decision_host as fixture

    for name in ("before", "same", "after", "blind", "withdraw", "correct"):
        root = Path.cwd() / name
        root.mkdir()
        case = fixture.Chain()
        with patch.object(tempfile, "TemporaryDirectory",
                          return_value=SimpleNamespace(name=str(root), cleanup=lambda: None)):
            case.setUp()
        with patch.object(time, "time", return_value=now):
            if name == "before":
                case.spec["mode"] = "suggest"
                case.assertIn("文化注解", str(case.intake("plan")["advice"]))
                case.spec["mode"] = "execute"
        with patch.object(time, "time", return_value=now + 2):
            case.begin()
            case.assertTrue(case.api("detail")["brain"]["rooms"]["blind"])
        with patch.object(time, "time", return_value=now + 4):
            if name == "correct":
                case.api("decision-reveal")
                note, = case.api("detail")["brain"]["memories"]
                case.api("memory-correct", ref=note["id"], version=1, text="旧版更正")
            elif name != "withdraw":
                case.api("decision-choice", once=False, choice="干净重建")
        if name in ("same", "after"):
            with patch.object(time, "time", return_value=now + (6 if name == "after" else 4)):
                case.spec["mode"] = "suggest"
                case.assertIn("professional", case.intake("plan")["advice"])
                case.spec["mode"] = "execute"
                case.policy_path.write_text(json.dumps(case.policy))
        case.assertEqual(len(case.prompts()), 1)
        (root / "input.json").write_text(json.dumps([case.version, case.envelope["originalInput"]]))
        case.doCleanups()


def verify(now):
    import decision_host as host
    import decision_samples as samples
    import goal_intake
    import goal_web
    import owner_memory

    class Upgrade(unittest.TestCase):
        def load(self, name):
            root = Path.cwd() / name
            self.path = root / "intake.json"
            self.policy = json.loads(self.path.read_text())
            self.rule = self.policy["decision"]["mandate"]
            self.db = Path(self.rule["ledger"])
            self.config = Path(self.policy["config"])
            self.goal = json.loads(self.config.read_text())["goals"][0]["id"]
            version, self.original = json.loads((root / "input.json").read_text())
            self.ids = host._ids(self.rule, version)
            with owner_memory._store(self.db, self.goal) as conn:
                self.assertFalse(conn.execute("SELECT 1 FROM sqlite_master WHERE name='cultural_sources'").fetchone())

        def api(self, action, **data):
            return goal_web.dispatch(self.config, self.path, dict(action=action, id=self.goal, **data))

        def test_choice_order(self):
            for name in ("before", "same", "after", "blind"):
                with self.subTest(name=name):
                    self.load(name)
                    self.assertEqual(host.ledger.advice_seen(self.db, **self.ids), name != "blind")
                    scope = host._scope(self.rule)
                    originally_blind = name in ("blind", "after")
                    for corrected in (False, True):
                        if corrected:
                            note = next(n for n in self.api("memory-list")["memories"] if n.get("options"))
                            self.api("memory-correct", ref=note["id"], version=note["version"], text="复用缓存")
                        same_second = len(samples.history(self.db, scope, now)[1])
                        count = len(samples.history(self.db, scope, now + 1)[1])
                        item, = samples.cases(self.db, scope, now)
                        with self.subTest(corrected=corrected):
                            # A personal correction can update preference history. It
                            # cannot prove another blind choice for the evaluation.
                            self.assertEqual(same_second, int(originally_blind and not corrected))
                            self.assertEqual(count, int(originally_blind))
                            self.assertEqual(item.corrected, corrected)
                            self.assertEqual(item.influenced, not originally_blind)
                            self.assertEqual(item.attributed, originally_blind and not corrected)
                            self.assertEqual(item.choice, "复用缓存" if corrected else "干净重建")
                    self.api("memory-withdraw", ref=note["id"], version=2)
                    self.assertFalse(samples.history(self.db, scope, now)[1])
                    self.assertFalse(samples.cases(self.db, scope, now))

        def test_legacy_culture(self):
            def no_client(*args):
                self.fail("unexpected model request")

            for name in ("withdraw", "correct"):
                with self.subTest(name=name):
                    self.load(name)
                    note, = self.api("memory-list")["memories"]
                    self.assertTrue(note["withdrawOnly"])
                    self.assertEqual(note["version"], 1 if name == "withdraw" else 2)
                    if name == "withdraw":
                        self.api("memory-withdraw", ref=note["id"], version=note["version"])
                        self.assertEqual(self.api("memory-list")["memories"], [])
                    for mode in ("suggest", "discuss"):
                        self.policy["decision"]["mode"] = mode
                        self.path.write_text(json.dumps(self.policy))
                        with self.subTest(mode=mode):
                            response = goal_intake.process(self.path, "plan", self.original, factory=no_client)
                            self.assertEqual(response["state"], "advice_only")
                            self.assertFalse("文化注解" in str(response), "旧注解被重新展示")
                            self.assertIsNone(response["advice"]["culture"], "未绑定来源不得重新展示")

    with patch.object(time, "time", return_value=now):
        return unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Upgrade)).wasSuccessful()


def child():
    _, _, checkout, action, timestamp = sys.argv
    sys.path[:0] = [str(Path(checkout) / subdir) for subdir in ("backend/orca", "scripts")]

    def offline(event, args):
        if (event in ("socket.connect", "socket.getaddrinfo", "os.system")
                or event == "subprocess.Popen" and Path(args[0]).resolve() != (ROOT / CORE).resolve()):
            raise RuntimeError("仅允许本地 release 核心")

    sys.addaudithook(offline)
    if action == "prepare":
        prepare(int(timestamp))
    else:
        sys.exit(not verify(int(timestamp) + 8))


def main():
    if not os.access(ROOT / CORE, os.X_OK):
        raise SystemExit(f"缺少可执行的 Rust release 文件 {CORE}")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        old = work / "old"
        archive(BOUND, old)
        data = subprocess.check_output(["git", "archive", BOUND, "scripts", "shared"], cwd=ROOT,
                                       env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))
        with tarfile.open(fileobj=io.BytesIO(data)) as files:
            files.extractall(old, filter="data")
        now = int(time.time())
        for checkout, action in ((old, "prepare"), (ROOT, "verify")):
            job = subprocess.run([sys.executable, "-IB", "-c",
                                  "import sys; sys.path.insert(0,sys.argv[1]); "
                                  "from check_decision_upgrade import child; child()",
                                  str(ROOT / "scripts"), str(checkout), action, str(now)], cwd=work,
                                 env=dict(HOME=str(work), TMPDIR=str(work), PATH=os.defpath))
            if job.returncode:
                return job.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
