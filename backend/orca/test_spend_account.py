"""Real SQLite, task store and Rust core. All model calls are offline fixtures."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import goal_runner as gr
import model_resources as mr
import resource_config as cfg
import spend_account as account
import test_goal_runner as goals
import test_model_resources as models
from channel_tasks import ChannelTasks


def policy(cap=1_000_000, reserve=800_000):
    return {"unit": "CNY", "capMicros": cap, "routes": [
        {"sourceId": source, "model": model, "funding": "free", "reserveMicros": reserve}
        for source, model in (("oc", "oc/model"), ("cx", "codex-model"))]}


class SharedAccount(unittest.TestCase):
    setUp = models.ResourceTests.setUp
    factory = models.ResourceTests.factory
    run_job = models.ResourceTests.run_job
    prompts = models.ResourceTests.prompts

    def enable(self, **kwargs):
        return account.configure(self.root, policy(**kwargs), expected_revision=0)

    def test_absence_does_not_invent_money_or_open_new_billing(self):
        self.assertEqual(account.status(self.root), {"enabled": False})
        self.index["oc"]["funding"] = "metered"
        self.index["cx"]["funding"] = "subscription"
        self.enable()
        self.assertEqual(self.run_job()["state"], "resource_waiting")
        self.assertEqual(self.clients, [])
        self.assertEqual(account.status(self.root)["heldMicros"], 0)

    def test_replay_never_creates_or_releases_another_hold(self):
        self.enable()
        first = self.run_job()
        self.assertEqual(first["state"], "completed")
        self.assertEqual(first["budget"], {"revision": 1, "unit": "CNY", "reservedMicros": 800_000})
        self.assertEqual(self.run_job(), first)
        self.assertEqual(self.run_job("job2")["waitingReason"], "budget_exhausted")
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(account.status(self.root)["availableMicros"], 200_000)
        paid = account.settle(self.root, "job", 100_000, "a" * 64)
        self.assertEqual(paid["availableMicros"], 900_000)
        self.assertEqual(account.settle(self.root, "job", 100_000, "a" * 64), paid)
        with self.assertRaises(account.BudgetError):
            account.settle(self.root, "job", 0, "a" * 64)
        self.assertEqual(self.run_job("job2")["state"], "completed")
        with self.assertRaises(account.BudgetError):
            account.settle(self.root, "job2", 0, "a" * 64)
        self.assertEqual(account.status(self.root)["heldMicros"], 800_000)
        over = account.settle(self.root, "job2", 1_200_000, "b" * 64)
        self.assertEqual((over["spentMicros"], over["overrunMicros"]), (1_300_000, 300_000))
        self.assertEqual(self.run_job("job3")["waitingReason"], "budget_exhausted")
        self.assertEqual(len(self.prompts()), 2)
        new = account.configure(self.root, policy(cap=3_000_000), expected_revision=1)
        self.assertEqual((new["revision"], new["availableMicros"]), (2, 1_700_000))

    def test_transport_unknown_and_receipt_loss_do_not_replay(self):
        self.enable(cap=4_000_000)
        self.behaviors["oc"] = {"raise_after_prompt": True}
        rec = self.run_job()
        self.assertEqual(rec["state"], "needs_review")
        (self.root / "resource-receipts/job.json").unlink()
        replay = self.run_job()
        self.assertEqual(replay["state"], "needs_review")
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(account.status(self.root)["heldMicros"], 800_000)

    def test_crash_after_reservation_before_receipt_forbids_send(self):
        self.enable()
        real = mr.atomic_json

        def crash(path, rec):
            if rec.get("state") == "in_flight":
                raise SystemExit(12)
            return real(path, rec)

        with patch.object(mr, "atomic_json", side_effect=crash), self.assertRaises(SystemExit):
            self.run_job()
        self.assertEqual(account.status(self.root, pending=1)["pending"][0]["invocation"], "job")
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertEqual(len(self.prompts()), 0)

    def test_missing_receipt_and_manual_note_do_not_release_or_replay(self):
        self.enable()
        self.behaviors["oc"] = {"raise_after_prompt": True}
        self.assertEqual(self.run_job()["state"], "needs_review")
        path = self.root / "resource-receipts/job.json"
        fingerprint = json.loads(path.read_text())["fingerprint"]
        with mr.lock(path.with_suffix(".lock")):
            path.unlink()
            (self.root / "manual-note.txt").write_text("人工修复完成")
            with self.assertRaises(FileNotFoundError):
                account.withdraw_unsent(self.root, "job", fingerprint)
        self.bindings.reverse()  # Even switching the preferred model is not a new mandate.
        self.assertEqual(self.run_job()["state"], "needs_review")
        balance = account.status(self.root, pending=2)
        self.assertEqual((len(self.prompts()), len(balance["pending"]), balance["heldMicros"],
                          balance["spentMicros"]), (1, 1, 800_000, 0))

    def test_duplicate_reservation_event_preserves_the_only_hold(self):
        self.enable()
        invocation, fingerprint = "field-duplicate", "a" * 64
        binding = self.bindings[0]
        receipt = self.root / "resource-receipts" / (invocation + ".json")
        receipt.parent.mkdir(exist_ok=True)
        with mr.lock(receipt.with_suffix(".lock")):
            args = (self.root, binding, self.index[binding["sourceId"]], invocation, fingerprint)
            hold, reason = account.reserve(*args)
            self.assertIsNone(reason)
            self.assertEqual(hold["reservedMicros"], 800_000)
            before = account.status(self.root, pending=2)
            self.assertEqual(account.reserve(*args), (None, "reservation_exists"))
            self.assertEqual(account.status(self.root, pending=2), before)
        self.assertEqual((len(before["pending"]), before["heldMicros"], before["spentMicros"]),
                         (1, 800_000, 0))
        self.assertEqual(self.prompts(), [])

    def test_no_charge_on_preflight_and_price_can_change_during_preflight(self):
        self.enable()
        self.behaviors = {s: {"preflight": {"code": "bad"}} for s in ("oc", "cx")}
        self.assertEqual(self.run_job()["state"], "resource_waiting")
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        self.behaviors.clear()
        changed = False

        def lower():
            nonlocal changed
            if not changed:
                account.configure(self.root, policy(cap=0), expected_revision=1)
                changed = True
            return True

        result = self.run_job(before_prompt=lower)
        self.assertEqual(result["waitingReason"], "budget_exhausted")
        self.assertEqual(self.prompts(), [])
        self.assertEqual(account.status(self.root)["heldMicros"], 0)

    def test_unpriced_missing_or_damaged_accounts_do_not_open_clients(self):
        raw = policy()
        raw["routes"] = [dict(raw["routes"][0], sourceId="absent")]
        account.configure(self.root, raw, expected_revision=0)
        self.assertEqual(self.run_job()["waitingReason"], "budget_unpriced")
        path = self.root / account.ACCOUNT / "account.sqlite3"
        path.write_bytes(b"damaged")
        self.assertEqual(self.run_job()["waitingReason"], "budget_unavailable")
        path.unlink()
        self.assertEqual(self.run_job()["waitingReason"], "budget_unavailable")
        self.assertFalse(path.exists())
        self.assertEqual(self.clients, [])

    def test_disappeared_budget_directory_is_not_a_new_unlimited_account(self):
        self.enable()

        def detach():
            (self.root / account.ACCOUNT).rename(self.root / "moved")
            return True

        rec = self.run_job(before_prompt=detach)
        self.assertEqual(rec["state"], "resource_waiting")
        self.assertEqual(self.prompts(), [])
        with self.assertRaises((account.BudgetError, FileNotFoundError)):
            self.enable()

    def test_bad_policies_unit_or_stale_admin_changes(self):
        for raw in [policy(cap=True), policy(reserve=0), policy(reserve=1.2), policy(cap=-1),
                    dict(policy(), unit="mixed"), dict(policy(), routes=policy()["routes"] * 2)]:
            with self.assertRaises(account.BudgetError):
                account.configure(self.root, raw, expected_revision=0)
        self.enable()
        for raw, rev in [(policy(), 0), (policy(), 2), (dict(policy(), unit="USD"), 1)]:
            with self.assertRaises(account.BudgetError):
                account.configure(self.root, raw, expected_revision=rev)
        self.assertEqual(account.status(self.root)["revision"], 1)

    def test_dishonest_or_unavailable_core_fails_closed(self):
        self.enable()
        bad = {"status": "ok", "value": {"accepted": True, "held": "0", "spent": "0",
                                          "available": "1000000", "overrun": "0"}}
        with patch.object(mr.org.core_decisions.batch, "run_batch", return_value=[bad]):
            self.assertEqual(self.run_job()["waitingReason"], "budget_unavailable")
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        self.assertEqual(self.prompts(), [])

    def test_cli_rejects_duplicate_keys_and_returns_no_invoice_or_model_text(self):
        cli = [sys.executable, str(Path(__file__).with_name("spend_admin.py")), "--data-dir", str(self.root)]
        write = cli + ["configure", "--expected-revision", "0"]
        failed = subprocess.run(write, input='{"unit":"CNY","unit":"USD"}', text=True, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        subprocess.run(write, input=json.dumps(policy()), text=True, capture_output=True, check=True)
        self.run_job()
        out = subprocess.check_output(cli + ["status", "--pending", "5"], text=True)
        self.assertEqual(json.loads(out)["pending"][0]["reservedMicros"], 800000)
        self.assertNotIn("oc/model", out)
        out = subprocess.check_output(cli + ["settle", "--invocation", "job", "--actual-micros", "7",
                                            "--evidence-sha256", "f" * 64], text=True)
        self.assertEqual(json.loads(out)["spentMicros"], 7)
        self.assertNotIn("f" * 64, out)

    def test_competing_processes_only_reserve_one(self):
        self.enable()
        script = """import model_resources, spend_account as a, sys
b = {"sourceId":"oc","model":"oc/model"}
print(a.reserve(sys.argv[1], b, {"funding":"free"}, sys.argv[2], 'a'*64)[1])"""
        children = [subprocess.Popen([sys.executable, "-c", script, str(self.root), f"call-{idx}"],
                                     cwd=Path(__file__).parent, text=True, stdout=subprocess.PIPE)
                    for idx in range(6)]
        reasons = [p.communicate(timeout=10)[0].strip() for p in children]
        self.assertEqual(reasons.count("None"), 1)
        self.assertEqual(reasons.count("budget_exhausted"), 5)
        self.assertEqual(account.status(self.root)["heldMicros"], 800_000)


class GoalCompetition(unittest.TestCase):
    setUp = goals.GoalRunnerTests.setUp
    factory = goals.GoalRunnerTests.factory
    prompts = goals.GoalRunnerTests.prompts

    def test_real_two_goals_share_one_balance_not_one_pool(self):
        sources = {"version": 1, "sources": [models.policy("oc", "opencode", "pool", "oc/model"),
                                             models.policy("cx", "codex", "pool2", "codex-model")]}
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=sources)
        cfg.change(self.root, mr, rev, seat="li_ritual.1", bindings=[models.binding("cx", "codex", "codex-model")])
        account.configure(self.root, policy(), expected_revision=0)
        ids = [ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId=f"req-{n}",
               steps=[dict(step, dependsOn=[])]))["id"] for n, step in enumerate(self.contract["steps"])]
        barrier = threading.Barrier(2)
        real = account.reserve

        def synchronized(*args):
            barrier.wait(timeout=5)
            return real(*args)

        with patch.object(account, "reserve", side_effect=synchronized), ThreadPoolExecutor(2) as executor:
            reports = list(executor.map(lambda key: gr.tick(self.db, self.root, key, factory=self.factory), ids))
        self.assertEqual(len(self.prompts()), 1, reports)
        self.assertEqual(sorted(r["actions"][0]["receiptStatus"] for r in reports),
                         ["resource_waiting", "review_required"])
        self.assertEqual(account.status(self.root)["availableMicros"], 200_000)
        third = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId="req-third"))
        report = gr.tick(self.db, self.root, third["id"], factory=self.factory)
        self.assertFalse(report["actions"][0]["claimIssued"])
        self.assertEqual(report["actions"][0]["reason"], "budget_exhausted")
        self.assertEqual(report["dispatchCount"], 0)
        self.assertEqual(len(self.clients), 2)
