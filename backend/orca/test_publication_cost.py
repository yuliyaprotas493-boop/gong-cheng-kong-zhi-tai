"""Post-publication faults on temporary SQLite accounts and local fake transports."""
from contextlib import closing, contextmanager
import json
import sqlite3
import unittest
from unittest.mock import patch

import accepted_cost
import model_resources as mr
import spend_account as account
import spend_intent
import test_handoff_session as handoff
import test_real_councils as councils
import test_spend_limits as shared


@contextmanager
def restore_after_publish(root, published=None):
    publish = spend_intent.publish
    with closing(sqlite3.connect(":memory:")) as saved:
        with account._connection(root) as db:
            db.backup(saved)

        def overwrite(*args, **kwargs):
            ok = publish(*args, **kwargs)
            if not ok:
                raise AssertionError("expected a durable publication")
            with closing(sqlite3.connect(root / account.ACCOUNT / "account.sqlite3")) as db:
                if published is not None:
                    db.backup(published)
                saved.backup(db)
            return ok

        with patch.object(spend_intent, "publish", side_effect=overwrite) as observed:
            yield
            observed.assert_called_once()


class PublicationCost(unittest.TestCase):
    def prepare(self, fixture):
        case = fixture()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def test_handoff_rechecks_own_published_reservation_before_send(self):
        case = self.prepare(handoff.Session)
        case.authorize()
        with restore_after_publish(case.root):
            self.assertEqual(case.invoke(), {"state": "reconciliation_required"})
        self.assertEqual(case.invoke(), {"state": "reconciliation_required"})
        self.assertFalse(case.calls)
        self.assertEqual(account.status(case.root)["heldMicros"], 0)

    def test_acp_rechecks_own_hold_not_just_aggregate(self):
        case = self.prepare(shared.Limits)
        case.configure()
        case.reserve("different", case.b)
        published = self.enterContext(closing(sqlite3.connect(":memory:")))
        with restore_after_publish(case.root, published):
            failure = case.run_job(spend_scope=case.a)
        self.assertEqual((failure["state"], failure["recoveryReason"]), ("needs_review", "publication_changed"))
        self.assertEqual(case.run_job(spend_scope=case.a)["state"], "needs_review")
        self.assertEqual(account.status(case.root)["heldMicros"], 300000)
        self.assertFalse(case.prompts())
        self.assertEqual(case.run_job("fresh", spend_scope=case.a)["waitingReason"], "budget_unavailable")
        self.assertFalse(case.prompts())
        with closing(sqlite3.connect(case.root / account.ACCOUNT / "account.sqlite3")) as db:
            published.backup(db)
        self.assertNotIn("reconciliationRequired", account.status(case.root))
        account.settle(case.root, "job", 0, "b" * 64)
        self.assertEqual(case.run_job("fresh", spend_scope=case.a)["state"], "completed")
        self.assertEqual(len(case.prompts()), 1)

    def test_changed_budget_scope_or_disk_marker_after_publication(self):
        for fault in ("pricing", "scope", "published", "disk", "permission"):
            with self.subTest(fault=fault):
                case = self.prepare(shared.Limits)
                case.configure()
                original = spend_intent.publish
                active = True

                def change(root, path, *args, **kwargs):
                    nonlocal active
                    ok = original(root, path, *args, **kwargs)
                    if fault == "disk":
                        mr.atomic_json(path, dict(json.loads(path.read_bytes()), state="needs_review"))
                    elif fault == "permission":
                        active = False
                    elif fault == "pricing":
                        case.configure(revision=1)
                    else:
                        with account._connection(root, write=True) as db:
                            if fault == "published":
                                db.execute("UPDATE charges SET published=0")
                            else:
                                db.execute("UPDATE charges SET scope=?", (case.b,))
                    return ok

                with patch.object(spend_intent, "publish", side_effect=change) as changed:
                    result = case.run_job(spend_scope=case.a, before_prompt=lambda: active)
                    changed.assert_called_once()
                self.assertEqual(result["state"], "needs_review")
                self.assertEqual(result["recoveryReason"], "authorization_changed" if not active else "publication_changed")
                self.assertEqual(account.status(case.root)["heldMicros"], 300000)
                self.assertFalse(case.prompts())

    def test_no_missing_or_reassigned_group_charge_can_pass_signoff(self):
        case = self.prepare(councils.Councils)
        case.configure(groups=[dict(key="main", capMicros=12, steps=["a", "b"]),
                               dict(key="pair", capMicros=8, steps=["opinion_0_a", "opinion_0_b"])])
        case.verify("pending", 2)
        case.wake_to_delivery()
        status = lambda: case.api("command", command="results")
        before = status()
        self.assertTrue(before["canAccept"])
        with account._connection(case.root) as db:
            row = db.execute("SELECT * FROM charges WHERE stage='consult' LIMIT 1").fetchone()

        def assign(stage, step):
            with account._connection(case.root, write=True) as db:
                db.execute("UPDATE charges SET stage=?,step=? WHERE invocation=?", (stage, step, row["invocation"]))

        for stage, step in (("consult", None), (None, row["step"]), (None, None), ("consult", "a"),
                            ("consult", "unknown"), ("review", row["step"])):
            with self.subTest(stage=stage, step=step):
                assign(stage, step)
                result = status()
                self.assertFalse(result["verified"])
                self.assertFalse(result["canAccept"])
                with self.assertRaises(ValueError):
                    case.api("command", command="accept " + before["token"] + " rejected")
                with self.assertRaisesRegex(ValueError, "account attribution"):
                    accepted_cost.report(case.path, "CNY")
        assign(row["stage"], row["step"])
        # Even a route warmup outside the active step list consumed the same group budget.
        for stage, step in [("construction", None), ("construction", "opinion_0_a"), ("plan", None)]:
            with account._connection(case.root, write=True) as db:
                db.execute("UPDATE charges SET stage=?,step=? WHERE invocation='work-bing-1'", (stage, step))
            self.assertFalse(status()["canAccept"])
            with self.assertRaisesRegex(ValueError, "account attribution"):
                accepted_cost.report(case.path, "CNY")
        with account._connection(case.root, write=True) as db:
            db.execute("UPDATE charges SET stage='construction',step='a' WHERE invocation='work-bing-1'")
        self.assertEqual(before, status())
        case.api("command", command="accept " + before["token"] + " owner simulated approval")
        self.assertEqual(case.api("detail")["status"]["phase"], "user_accepted")

    def test_lost_or_unassigned_key_does_not_free_group_capacity(self):
        case = self.prepare(shared.Limits)
        groups = [dict(key="one", steps=["a", "b"], capMicros=300000)]
        case.configure(scopeLimits=dict(version=1, requests=[dict(scope=case.a, capMicros=600000, groups=groups)]))
        use = lambda step: account.stages.Allocation(case.a, "construction", step)
        self.assertIsNone(case.reserve("one", use("a"))[1])
        for replacement in (None, "other", "a"):
            with account._connection(case.root, write=True) as db:
                db.execute("UPDATE charges SET step=? WHERE invocation='one'", (replacement,))
            self.assertEqual(case.reserve("two", use("b"))[1],
                             "budget_exhausted" if replacement == "a" else "budget_unavailable")
        self.assertEqual(account.status(case.root)["heldMicros"], 300000)


if __name__ == "__main__":
    unittest.main()
