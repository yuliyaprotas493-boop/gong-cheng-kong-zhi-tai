"""Crash recovery against a real active ledger, with only simulated ACP."""
import json
import os
import unittest
from unittest.mock import patch

import test_elastic_schedule as suite
import channel_tasks_window as window
from channel_tasks import ChannelTasks
import task_text as tt


POLICY = dict(suite.LIMITS, poolSlots={"pool": 4})


class RecoveryWindow(unittest.TestCase):
    setup_pool = suite.Elastic.setup_pool
    create = suite.Elastic.create
    factory = suite.Elastic.factory
    task = suite.Elastic.task
    prompts = suite.Elastic.prompts
    tick = suite.Elastic.tick

    def setUp(self):
        suite.Elastic.setUp(self)
        self.enterContext(patch.dict(os.environ, CONSOLE_ACTIVE_LEDGER="1",
                                     CONSOLE_WAVE_LEDGER="1", BATCH_RUST_CHECK="1"))
        ChannelTasks(self.db).post_message("work", "x" * 270000)
        self.contract["maxDispatches"] = 4
        self.setup_pool(4, shared=True)
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.tick(elastic=POLICY)
        self.assertEqual(len(self.prompts()), 4)
        self.claims = {k: self.task(k)["textExecution"] for k in self.ids}
        self.assertTrue(all(c["status"] == "claimed" for c in self.claims.values()))

    def receipt(self, key):
        return self.root / "resource-receipts" / (self.claims[key]["invocation"] + ".json")

    def recover(self, limit=4, writes=1):
        with patch.object(window.JsonSnapshot, "read", side_effect=AssertionError("full read")), \
                patch.object(tt, "run_task", side_effect=AssertionError("dispatch")), \
                patch.object(window, "splice", wraps=window.splice) as splice:
            report = self.tick(limit=limit, elastic=POLICY)
            self.assertEqual(splice.call_count, writes)
        self.assertEqual(report["dispatchCount"], 4)
        self.assertEqual([a["action"] for a in report["actions"]], ["ready_recover"] * limit)
        self.assertEqual(len(self.prompts()), 4)
        for k in self.ids:
            self.assertEqual(self.task(k)["textExecution"]["invocation"], self.claims[k]["invocation"])
        return report["actions"]

    def test_missing_corrupt_and_unverified_evidence_never_replayed(self):
        self.receipt("s0").unlink()
        self.receipt("s1").write_text("{")
        path = self.receipt("s2")
        path.write_text(json.dumps(dict(json.loads(path.read_text()), fingerprint="wrong")))
        actions = self.recover()
        self.assertEqual([a["receiptStatus"] for a in actions],
                         ["reconciliation_required"] * 3 + ["review_required"])
        self.assertEqual(self.task("s0")["textExecution"]["reconciliationReason"], "receipt_missing")
        self.assertTrue(all("claimIssued" not in a for a in actions))
        self.assertEqual(self.tick(elastic=POLICY)["actions"], [])
        self.assertEqual(len(self.prompts()), 4)

    def test_oversized_receipts_use_bounded_groups_with_no_extra_model_work(self):
        with patch("receipt_recovery._RECOVERY_GROUP_BYTES", 1):
            actions = self.recover(writes=4)
        self.assertEqual([a["receiptStatus"] for a in actions], ["review_required"] * 4)

    def test_unavailable_rust_never_adopts_or_resends(self):
        from receipt_recovery import _RustUnavailable
        import core_decisions
        original = core_decisions.judge
        def fail(binary, check, *args):
            if check == "receipt-recovery":
                raise _RustUnavailable("test interruption")
            return original(binary, check, *args)
        with patch.object(core_decisions, "judge", fail):
            actions = self.recover(writes=0)
        self.assertEqual([a["state"] for a in actions], ["requires_recheck"]*4)
        self.assertEqual([self.task(k)["textExecution"]["status"] for k in self.ids], ["claimed"]*4)
        self.recover()

    def test_limit_and_original_generation(self):
        self.assertEqual(self.recover(1)[0]["receiptStatus"], "review_required")
        config = self.root / "organization.json"
        config.write_bytes(config.read_bytes())
        self.recover(3)
        for k in ("s1", "s2", "s3"):
            self.assertEqual(self.task(k)["textExecution"]["reconciliationReason"], "authority_changed")

    def test_deadline_still_reconciles(self):
        with patch("time.time", return_value=self.contract["expiresAt"] + 1):
            self.recover()
        for k in self.ids:
            self.assertEqual(self.task(k)["textExecution"]["reconciliationReason"], "authority_changed")

    def test_approval_and_cancellation_after_receipt_read(self):
        original = tt.recover_claim
        writer = ChannelTasks(self.db)

        def change(*args, **kwargs):
            receipt = original(*args, **kwargs)
            if receipt["invocation"] == self.claims["s3"]["invocation"]:
                writer.cancel(self.ids["s0"])
                writer.add_attention("approval", "check", task_id=self.ids["s1"])
            return receipt
        with patch.object(tt, "recover_claim", change):
            actions = self.recover()
        self.assertEqual([a["state"] for a in actions], ["stale_receipt"] * 2 + ["waiting"] * 2)
        self.assertEqual(self.task("s0")["state"], "cancelled")
        self.assertEqual(self.task("s1")["textExecution"]["status"], "claimed")

    def test_cas_conflict_rechecks_approval_without_repeating_receipt_reads(self):
        writer = ChannelTasks(self.db)
        commit = window._Window.commit
        calls = []

        def intervene(store, *args, **kwargs):
            if not calls:
                writer.add_attention("approval", "stop", task_id=self.ids["s0"])
            calls.append(True)
            return commit(store, *args, **kwargs)

        with patch.object(window._Window, "commit", intervene), \
                patch.object(tt, "recover_claim", wraps=tt.recover_claim) as reads:
            actions = self.recover()
        self.assertEqual(len(calls), 2)
        self.assertEqual(reads.call_count, 4)
        self.assertEqual(actions[0]["state"], "stale_receipt")
        self.assertEqual(self.task("s0")["textExecution"]["status"], "claimed")
        self.assertEqual([a["receiptStatus"] for a in actions[1:]], ["review_required"] * 3)

    def test_claim_identity_and_receipt_generation_are_independent_checks(self):
        writer = ChannelTasks(self.db)
        writer._task_ref(self.ids["s0"])["textExecution"]["scope"] = "wrong"
        writer.save()
        path = self.receipt("s1")
        path.write_text(json.dumps(dict(json.loads(path.read_text()), dispatchGeneration="wrong")))
        actions = self.recover()
        self.assertEqual(actions[0]["state"], "requires_recheck")
        self.assertEqual(self.task("s0")["textExecution"]["status"], "claimed")
        self.assertEqual(self.task("s1")["textExecution"]["reconciliationReason"], "authority_changed")
        self.assertEqual([a["receiptStatus"] for a in actions[2:]], ["review_required"] * 2)

    def test_manual_repair_dispatch_stays_with_serial_policy(self):
        writer = ChannelTasks(self.db)
        for key in self.ids.values():
            writer._task_ref(key)["manualRepairAwaitingDispatch"] = True
        writer.save()
        with patch.object(tt, "recover_claim", side_effect=AssertionError("manual dispatch")):
            self.assertEqual(self.tick(elastic=POLICY)["actions"], [])
        self.assertEqual(len(self.prompts()), 4)
