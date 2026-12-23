"""Two local projects, private approvals and a mock AG-UI transport, no remote access."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import handoff_exchange
import handoff_target
import model_resources as mr
import spend_account as account
import test_handoff_session as fixture


class Exchange(unittest.TestCase):
    def setup_exchange(self, *, fixed=True):
        c = self.session = fixture.Session()
        self.addCleanup(c.doCleanups)
        c.setUp()
        if fixed:
            c.src._fixed()
            c.grant = replace(c.grant, goal_id=c.src.id, snapshot=c.src.snapshot())
            c.write_grant()
        # Even a pre-existing permit from the local advisory tool must not
        # provide a second launch or access to the organizational reply.
        c.authorize()
        self.source, self.target = c.src.root, c.root
        for side in (c.grant.source, c.grant.target):
            mr.atomic_json(Path(side.environment) / "handoff-identity.json",
                           dict(version=1, owner=side.owner, project=side.project, ledger=side.ledger, epoch=1))
        self.key = handoff_target.scope(c.grant)[0]
        self.before = c.src.db.read_bytes(), c.db.read_bytes()

    def invoke(self, action):
        return handoff_exchange.main([action, str(self.session.control), "--channel", "other", "--seat", "bing.1"])

    def path(self, suffix):
        owner = self.source if suffix in ("offer", "accept", "accepted", "claim") else self.target
        return owner / (self.key + "." + suffix + ".json")

    def approve(self, action, suffix):
        template = self.invoke(action)
        path = self.path(suffix)
        self.assertFalse(path.exists())
        self.assertEqual(template["file"], path.name)
        self.assertNotIn("PRIVATE", json.dumps(template, ensure_ascii=False))
        mr.atomic_json(path, template["approval"])
        return template

    def enroll(self):
        self.approve("offer", "offer")
        self.approve("permit", "permit")

    def release(self):
        self.enroll()
        self.request = self.invoke("request")
        self.approve("target-review", "release")
        result = self.invoke("release")
        self.assertEqual(result, dict(state="source_review_required", receipt=self.request["receipt"]))
        return result

    def test_manual_host_grant_has_no_organizational_binding(self):
        self.setup_exchange(fixed=False)
        for command in ("offer", "permit", "request", "target-review", "accept"):
            with self.assertRaises(PermissionError):
                self.invoke(command)
        self.assertFalse(self.session.calls)
        self.assertEqual(account.status(self.target)["heldMicros"], 0)

    def test_one_call_separate_approvals_no_implicit_publication_or_goal_acceptance(self):
        self.setup_exchange()
        c = self.session
        with self.assertRaises(PermissionError):
            self.invoke("permit")
        self.enroll()
        self.assertEqual(self.invoke("status"), {"state": "not_requested"})
        for action in ("target-review", "release", "source-review", "accept"):
            with self.assertRaises(PermissionError):
                self.invoke(action)
        with self.assertRaises(PermissionError):
            c.invoke()
        self.assertFalse(c.calls)
        with ThreadPoolExecutor(2) as workers:
            first, again = workers.map(self.invoke, ["request", "request"])
        self.assertEqual(first, again)
        self.assertEqual(set(first), {"state", "receipt"})
        self.assertEqual(first["state"], "target_review_required")
        with self.assertRaises(PermissionError):
            self.invoke("source-review")
        publish = self.approve("target-review", "release")
        self.assertEqual(publish["advice"], "建议核对 研究 A")
        with self.assertRaises(PermissionError):
            self.invoke("source-review")
        self.assertEqual(self.invoke("release"), self.invoke("release"))
        adopt = self.approve("source-review", "accept")
        self.assertEqual(adopt["advice"], publish["advice"])
        self.assertNotEqual(adopt["approval"], publish["approval"])
        self.assertEqual(self.invoke("status")["state"], "source_review_required")
        self.assertEqual(self.invoke("accept"), dict(state="advice_accepted", receipt=first["receipt"]))
        for op in ("request", "status", "accept", "release"):
            self.assertEqual(self.invoke(op), dict(state="advice_accepted", receipt=first["receipt"]))
        with self.assertRaises(PermissionError):
            c.invoke()
        self.assertEqual((c.src.db.read_bytes(), c.db.read_bytes()), self.before)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(account.status(c.root)["heldMicros"], 10)
        for side in ("claim", "released", "accepted"):
            self.assertNotIn(adopt["advice"], self.path(side).read_text())

    def test_loss_of_host_checkpoint_cannot_trigger_another_target_call(self):
        self.setup_exchange()
        self.release()
        c = self.session
        for path in (c.control / (self.key + ".json"), c.root / "resource-receipts" / (self.key + ".json")):
            path.rename(path.with_suffix(".saved"))
        self.assertEqual(self.invoke("request"), dict(state="reconciliation_required"))
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(account.status(c.root)["heldMicros"], 10)

    def test_revocation_at_last_publication_check_sends_nothing(self):
        self.setup_exchange()
        import spend_intent
        self.enroll()
        original = spend_intent.publish

        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            mr.atomic_json(self.path("permit"), {})
            return result

        with patch.object(spend_intent, "publish", side_effect=revoke), self.assertRaises(PermissionError):
            self.invoke("request")
        self.assertFalse(self.session.calls)
        self.assertFalse(self.path("released").exists())

    def test_approved_advice_becomes_unavailable_if_either_party_changes(self):
        self.setup_exchange()
        self.release()
        self.approve("source-review", "accept")
        self.invoke("accept")
        before = self.path("accepted").read_bytes()
        for path in (self.source / "handoff-identity.json", self.target / "handoff-identity.json",
                     self.path("offer"), self.path("permit"), self.path("release"), self.path("accept")):
            with self.subTest(path=path.name):
                saved = path.read_bytes()
                mr.atomic_json(path, dict(json.loads(saved), epoch=2))
                for op in ("source-review", "request", "accept"):
                    with self.assertRaises(PermissionError):
                        self.invoke(op)
                path.write_bytes(saved)
        self.assertEqual(self.path("accepted").read_bytes(), before)
        self.assertEqual(self.invoke("status")["state"], "advice_accepted")
        ChannelTasks(self.session.db).update_channel("other", add_members=["menxia.1"])
        with self.assertRaises(PermissionError):
            self.invoke("source-review")
        self.assertEqual(len(self.session.calls), 1)

    def test_ambiguous_json_cannot_install_a_consent(self):
        self.setup_exchange()
        self.enroll()
        path = self.path("permit")
        path.write_text('{"action":"other",' + path.read_text()[1:])
        with self.assertRaises((ValueError, PermissionError)):
            self.invoke("request")
        self.assertFalse(self.session.calls)

    def test_interrupted_release_and_accept_require_explicit_retry(self):
        self.setup_exchange()
        self.enroll()
        self.invoke("request")
        permit = self.path("permit")
        held = permit.with_suffix(".held")
        write = mr.atomic_json
        for action, side, marker, expected in (
            ("release", "target", "released", "source_review_required"),
            ("accept", "source", "accepted", "advice_accepted"),
        ):
            self.approve(side + "-review", action)
            original = self.path(action).read_bytes()

            def revoke(path, *args, **kwargs):
                if path == self.path(marker):
                    permit.rename(held)
                return write(path, *args, **kwargs)

            with patch.object(mr, "atomic_json", side_effect=revoke), self.assertRaises(PermissionError):
                self.invoke(action)
            held.rename(permit)
            self.assertFalse(self.path(marker).with_suffix(".confirmed.json").exists())
            for op in ("status", "request"):
                self.assertEqual(self.invoke(op)["state"], action + "_pending")
            if action == "release":
                with self.assertRaises(PermissionError):
                    self.invoke("source-review")
            self.assertEqual(self.invoke(action)["state"], expected)
            self.assertEqual(self.invoke("status")["state"], expected)
            self.assertEqual(self.path(action).read_bytes(), original)
        self.assertEqual(len(self.session.calls), 1)
