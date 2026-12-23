#!/usr/bin/env python3
"""离线升级回归。用两个历史版本的真实写入入口建临时账本，再由工作树读取。"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CORE = Path("backend/core-rust/target/release/console-core")
LEGACY = "7ecd519ba7fc4747370500e1e85153d22ecfcb9e"
BOUND = "d6f91200f4897cb62ab26c6bf5440c09dbbc21b6"


RESTORED = ("author_unknown", "author_completed", "review_unknown", "review_completed")


def archive(revision, dest):
    result = subprocess.run(["git", "archive", revision, "backend"], cwd=ROOT,
                            capture_output=True, env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))
    if result.returncode:
        raise SystemExit(f"无法导出历史版本 {revision}，升级检查需要本地完整历史。\n"
                         + result.stderr.decode(errors="replace"))
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as source:
        source.extractall(dest, filter="data")
    (dest / CORE).parent.mkdir(parents=True, exist_ok=True)
    (dest / CORE).symlink_to(ROOT / CORE)


def fixed(db, contract):
    from intent_entry import Grant, digest, submit
    from scoped_memory import Fact, Scope, ScopedMemory
    expires = int(contract["expiresAt"]) + 1
    scope = Scope("甲", "研究", "zhongshu.1", "decision", 1)
    memory = ScopedMemory()
    memory.grant(scope, expires_at=expires)
    memory.put(scope, Fact("task", 1, "private", "request"))
    grant = Grant("甲", "研究", str(db), "work", digest(contract), 1, expires)
    decision, row = submit(db, "work", contract, subject="甲", project="研究", mode="execute",
                           generation=1, grant=grant, materials=(memory, scope, ("task",)))
    if not row:
        raise AssertionError(decision["stop_reason"])
    return memory, scope


def restore_before_call(case, name):
    """旧程序真实发送到本地模拟客户。只还原任务文件，保留全部原始回执。"""
    review = name.startswith("review_")
    uncertain = name.endswith("_unknown")
    if review:
        case.tick()
    before = case.db.read_bytes()
    if uncertain:
        case.behaviors = {"cx" if review else "oc": {"raise_after_prompt": True}}
    case.tick()
    case.assertEqual([p[0] for p in case.prompts()], ["oc", "cx"] if review else ["oc"])
    run = case.task()["textExecution"]
    marker = run["autoReview"] if review else run
    case.assertEqual(marker["status"], "reconciliation_required" if uncertain else
                     "recorded" if review else "review_required")
    case.assertRegex(marker["invocation"], (r"^review-" if review else r"^task-") + r"[a-f0-9]{32}$")
    receipt = case.root / "resource-receipts" / (marker["invocation"] + ".json")
    case.assertEqual(json.loads(receipt.read_bytes())["state"], "needs_review" if uncertain else "completed")
    case.db.write_bytes(before)


def prepare(cases):
    """只加载归档版本的代码。保持原绝对路径，避免改变授权摘要。"""
    import goal_wakeup as wake
    import mobile_goal
    from test_delegated_goal import Mandate
    from test_goal_planner import GoalPlannerTests

    class BeforeAcceptance(Exception):
        pass

    execute = mobile_goal.execute

    def stop_before_accept(path, goal, digest, text, **kw):
        if text.startswith("accept "):
            raise BeforeAcceptance
        return execute(path, goal, digest, text, **kw)

    for name in cases:
        root = Path.cwd() / name
        root.mkdir()
        if name == "review_claim" or name in RESTORED:
            from test_goal_review import GoalReviewTests
            case = GoalReviewTests()
        else:
            case = GoalPlannerTests() if name in ("manual", "planned", "fixed", "materials") else Mandate()
        # 临时目录由主进程统一回收，允许升级进程原地打开。
        with patch.object(tempfile, "TemporaryDirectory",
                          return_value=SimpleNamespace(name=str(root), cleanup=lambda: None)):
            case.setUp()
        if name == "review_claim" or name in RESTORED:
            from channel_tasks import ChannelTasks
            original = dict(case.contract, requestId="request1", contextFiles={"bing.1/private.txt": "author only"})
            row = ChannelTasks(case.db).create_goal("work", original)
            case.id, case.ids = row["id"], row["goalContract"]["stepIds"]
            if name in RESTORED:
                restore_before_call(case, name)
            else:
                case.tick()
                with patch.object(ChannelTasks, "record_text_review", side_effect=BeforeAcceptance), case.assertRaises(BeforeAcceptance):
                    case.auto()
                case.assertEqual([p[0] for p in case.prompts()], ["oc", "cx"])
                case.assertIn("author only", str(case.prompts()[1][1]))
        elif name == "manual":
            from channel_tasks import ChannelTasks
            ChannelTasks(case.db).create_goal("work", dict(case.envelope, steps=case.steps))
        elif name in ("fixed", "materials"):
            fixed(case.db, dict(case.envelope, steps=case.steps))
        elif name == "planned":
            case.apply(case.plan()["proposalDigest"])
        elif name == "signed":
            case.test_delegation_to_independent_evidence()
        elif name == "reviewed":
            # 历史测试已检查独立审核、证据与待签收状态。在用户签收前截停。
            with patch.object(mobile_goal, "execute", stop_before_accept), case.assertRaises(BeforeAcceptance):
                case.test_delegation_to_independent_evidence()
        else:
            case.assertEqual(case.commission()["state"], "enrolled")
            case.assertEqual(len(case.prompts()), 1)
        if name in ("paused", "reviewed"):
            config = wake.read_config(case.path)
            config["goals"][0]["delegation"]["mode"] = "pause"
            case.path.write_text(json.dumps(config))
        case.doCleanups()


def verify():
    import goal_planner as gp
    import goal_runner as gr
    import goal_wakeup as wake
    from channel_tasks import BlockedError, ChannelTasks
    from test_goal_runner import GoalRunnerTests

    class Upgrade(unittest.TestCase):
        def setUp(self):
            self.client = GoalRunnerTests()
            self.client.clients, self.client.behavior, self.client.hook = [], {}, None
            self.factory = self.client.factory
            tick = gr.tick
            self.enterContext(patch.object(gr, "tick", lambda *a, **kw: tick(*a, factory=self.factory, **kw)))

        def load(self, name):
            self.client.clients.clear()
            self.root = Path.cwd() / name
            self.db = self.root / "tasks.json"
            self.path = self.root / "wake.json"
            self.store = ChannelTasks(self.db)
            self.row = gp.existing_goal(self.store, "request1")
            self.goal = self.row["id"]
            self.contract = self.row["goalContract"]
            self.assertEqual("delegationBinding" in self.contract, name in ("bound", "signed"))
            self.assertEqual("request1" in self.store._data.get("goalPlanning", {}), name not in ("manual", "fixed", "materials", "review_claim", *RESTORED))
            self.assertEqual("intentOwner" in self.contract, name in ("fixed", "materials"))
            self.assertEqual("intentMaterials" in self.contract, name == "materials")
            self.assertNotIn("originKind", self.contract)

        def test_inventory(self):
            import goal_origin_review as review
            for name, reason in [("paused", "legacy_plan_ambiguous"), ("planned", "legacy_plan_ambiguous"),
                                 ("fixed", "legacy_fixed_unproven"), ("manual", "manual"),
                                 ("signed", "acceptance_unproven"), ("bound", "delegated_bound")]:
                with self.subTest(name=name):
                    self.load(name)
                    before = self.db.read_bytes(), self.db.stat().st_mtime_ns
                    report = review.inventory(self.db, self.path if self.path.exists() else None)
                    self.assertEqual(report["summary"]["total"], 1)
                    self.assertIn(reason, report["items"][0]["reasons"])
                    if name in ("bound", "signed"):
                        self.assertIn("planning_receipt_unproven", report["items"][0]["reasons"])
                    self.assertEqual(report["items"][0]["fingerprint"], review.fingerprint(self.db, self.goal))
                    self.assertEqual((self.db.read_bytes(), self.db.stat().st_mtime_ns), before)

        def test_unbound(self):
            for name in ("paused", "active", "planned", "fixed"):
                with self.subTest(name=name):
                    self.load(name)
                    before = self.db.read_bytes()
                    if self.path.exists():
                        config = wake.read_config(self.path)
                        row = config["goals"][0]
                        self.assertEqual(wake.inspect_goal(config, row), "authorization_changed")
                        self.assertEqual(wake.cycle(self.path)["state"], "idle")
                        self.assertEqual(wake.advance_goal(config, row, config_path=self.path)
                                         ["actions"][0]["state"], "requires_recheck")
                    result = gr.tick(self.db, self.root, self.goal)
                    self.assertEqual(len(self.client.prompts()), 0, result["actions"])
                    self.assertEqual(result["actions"][0]["state"], "requires_recheck")
                    self.assertEqual(self.db.read_bytes(), before)

        def test_replan(self):
            self.load("replan")
            before = self.db.read_bytes()
            with self.assertRaises(BlockedError):
                gp.replan(self.db, self.root, self.goal, "change", factory=self.factory)
            self.assertFalse(self.client.clients)
            self.assertEqual(self.db.read_bytes(), before)

        def test_revise(self):
            self.load("revise")
            before = self.db.read_bytes()
            with self.assertRaises(BlockedError):
                self.store.revise_goal_plan(self.goal, steps=self.contract["contract"]["steps"][:1],
                                            evidence="change", expected_snapshot=gr.gc.plan_snapshot(self.store, self.row))
            self.assertEqual(self.db.read_bytes(), before)

        def test_accept(self):
            self.load("reviewed")
            self.assertEqual(gr.status(self.db, self.goal)["phase"], "blocked")
            before = self.db.read_bytes()
            self.assertTrue(all(gr.gc.accepted(self.store.get_task(step))
                                for step in self.contract["stepIds"].values()))
            with self.assertRaises(BlockedError):
                self.store.accept_goal(self.goal, expected_revision=self.row["revision"], evidence="offline test")
            self.assertEqual(self.db.read_bytes(), before)

        def test_manual(self):
            self.load("manual")
            self.assertNotIn("goalPlanning", self.store._data)
            result = gr.tick(self.db, self.root, self.goal)
            self.assertEqual(result["actions"][0]["receiptStatus"], "review_required")
            self.assertEqual(len(self.client.prompts()), 1)

        def test_materials(self):
            import intent_materials
            self.load("materials")
            with self.assertRaisesRegex(ValueError, "material grant"):
                intent_materials.require_current(self.db, self.contract)
            memory, scope = fixed(self.db, self.contract["contract"])
            result = gr.tick(self.db, self.root, self.goal)
            self.assertEqual(result["actions"][0]["receiptStatus"], "review_required")
            self.assertEqual(len(self.client.prompts()), 1)
            memory.withdraw(scope, "task")
            with self.assertRaisesRegex(ValueError, "material grant"):
                intent_materials.require_current(self.db, self.contract)

        def test_signed(self):
            import mobile_goal
            self.load("signed")
            row, = wake.read_config(self.path)["goals"]
            before = self.db.read_bytes()
            self.assertNotIn("acceptancePlanSnapshot", self.contract)
            for command in ("status", "results"):
                view = mobile_goal.execute(self.path, self.goal, row["authorizationDigest"], command, owner=True)
                self.assertEqual(view["acceptanceSnapshot"], self.contract["acceptanceSnapshot"])
                self.assertFalse(view["canAccept"])
                self.assertFalse(view["verified"])
            self.assertEqual(len(view["checks"]), 2)
            self.assertEqual(self.db.read_bytes(), before)

        def test_task_restore_keeps_orphaned_legacy_receipts(self):
            """旧施工或独审回执已存在，任务却没领取。不能改名重发或签收。"""
            for name in RESTORED:
                with self.subTest(name=name):
                    self.load(name)
                    original = self.db.read_bytes()

                    def evidence():
                        return {p: p.read_bytes() for directory in ("resource-receipts", "tasks.json.step-history")
                                for p in (self.root / directory).rglob("*.json")}

                    before = evidence()
                    self.assertEqual(len(before), 2 if name.startswith("review_") else 1)
                    for _ in range(2):
                        try:
                            gr.tick(self.db, self.root, self.goal, auto_review=True, limit=1)
                        except BlockedError:
                            pass
                        self.assertEqual(len(self.client.prompts()), 0, "legacy call was reissued")
                        self.assertEqual(evidence(), before)
                        self.assertEqual(self.db.read_bytes(), original)
                    store = ChannelTasks(self.db)
                    with self.assertRaises(BlockedError):
                        store.accept_goal(self.goal, expected_revision=self.row["revision"],
                                          evidence="offline check", data_dir=self.root)
                    self.assertEqual(self.db.read_bytes(), original)
                    self.assertEqual(evidence(), before)

        def test_review_claim(self):
            """旧版真实回执可在本地复核。不得以新版上下文重新发送。"""
            import goal_review as review
            self.load("review_claim")
            tid = self.contract["stepIds"]["a"]
            task = self.store.get_task(tid)
            marker = task["textExecution"]["autoReview"]
            self.assertNotIn("contextVersion", marker)
            self.assertRegex(marker["invocation"], r"^review-[a-f0-9]{32}$")
            self.assertEqual(marker["status"], "claimed")
            receipt = self.root / "resource-receipts" / (marker["invocation"] + ".json")
            original = receipt.read_bytes()
            with patch.object(gr.mr, "run_bound", side_effect=AssertionError("legacy resend")):
                recovered = review.review_step(self.db, self.root, tid, expected_revision=task["revision"], factory=self.factory)
            self.assertFalse(self.client.clients)
            self.assertEqual(recovered["state"], "review_recorded")
            store = ChannelTasks(self.db)
            review.verify_model_review(store, self.root, store.get_task(tid), "reply")
            self.assertEqual(receipt.read_bytes(), original)
            receipt.write_text(json.dumps(dict(json.loads(original), fingerprint="0" * 64)))
            with self.assertRaises(BlockedError):
                review.verify_model_review(store, self.root, store.get_task(tid), "reply")

        def test_bound(self):
            self.load("bound")
            self.assertEqual(gr.tick(self.db, self.root, self.goal)["actions"][0]["state"], "requires_recheck")
            self.assertFalse(self.client.clients)
            before = self.db.read_bytes()
            config = wake.read_config(self.path)
            row, = config["goals"]
            from delegated_goal import live
            self.assertTrue(live(config, row, self.row))
            self.assertNotIn("planningReceiptDigest", self.contract)
            self.assertEqual(wake.inspect_goal(config, row), "authorization_changed")
            self.assertEqual(wake.cycle(self.path)["state"], "idle")
            self.assertEqual(wake.advance_goal(config, row, config_path=self.path)
                             ["actions"][0]["state"], "requires_recheck")
            self.assertFalse(self.client.clients)
            self.assertEqual(self.db.read_bytes(), before)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Upgrade)
    return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


def main():
    if not os.access(ROOT / CORE, os.X_OK):
        raise SystemExit(f"缺少可执行的 Rust release 文件 {CORE}")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        env = dict(HOME=str(work), TMPDIR=str(work), PATH=os.environ["PATH"])
        python = [sys.executable, "-I", "-B", str(Path(__file__).resolve())]
        for revision, names in [(LEGACY, ["active", "paused", "planned", "manual", "reviewed", "replan", "revise", "fixed"]),
                                (BOUND, ["bound", "materials", "signed", "review_claim", *RESTORED])]:
            archive(revision, work / revision)
            subprocess.run([*python, "prepare", revision, *names], env=env, cwd=work, check=True)
        return subprocess.run([*python, "verify"], env=env, cwd=work).returncode


if __name__ == "__main__":
    if sys.argv[1:2] == ["prepare"]:
        sys.path.insert(0, str(Path.cwd() / sys.argv[2] / "backend/orca"))
        prepare(sys.argv[3:])
    elif sys.argv[1:] == ["verify"]:
        sys.path.insert(0, str(ROOT / "backend/orca"))
        sys.exit(not verify())
    else:
        sys.exit(main())
