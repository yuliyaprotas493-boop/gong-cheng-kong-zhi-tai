"""Filesystem approval tests. Session authorization and receipt checks are upstream."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import handoff_approval as approval
import model_resources as mr
from organization_handoff import Endpoint, Grant


class Approvals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.source, self.target, self.control = (self.home / name for name in ("src", "dst", "control"))
        self.control.mkdir(mode=0o700)

        def endpoint(path, owner):
            path.mkdir(mode=0o700)
            ledger = path / "task.json"
            mr.atomic_json(ledger, {})
            mr.atomic_json(path / "handoff-identity.json",
                           dict(version=1, epoch=1, owner=owner, project="说明", ledger=str(ledger)))
            return Endpoint(owner, "说明", str(ledger), str(path), "local")

        self.grant = Grant(endpoint(self.source, "甲"), endpoint(self.target, "乙"),
                           "goal", "write", "snapshot", 2, int(time.time()) + 600)
        self.goal = dict(originKind="fixed", intentBinding="verified", intentGeneration=2,
                         intentOwner=approval.intent_entry.digest(["甲", "说明"]))
        tasks = self.enterContext(patch.object(approval, "ChannelTasks"))
        tasks.return_value.get_task.return_value = {"goalContract": self.goal}
        self.permit = dict(seat="author", channel="other", unit="CNY", capMicros=10, reserveMicros=8,
                           target=asdict(self.grant.target), route="private_route")
        self.job = dict(action="document", instruction="写说明", evidence=[dict(text="private_proof")],
                        boundaries="只读", acceptance="逐项核对", session="private_session")
        self.ex = self.exchange()
        self.record = dict(state="completed", invocation=self.ex.invocation, output="private_advice")

    def exchange(self):
        return approval.Exchange(self.control, self.grant, self.permit, self.job)

    def path(self, action):
        root = self.source if action in ("offer", "accept", "accepted") else self.target
        return root / f"{self.ex.invocation}.{action}.json"

    def install(self, action, preview):
        self.assertEqual(preview["file"], self.path(action).name)
        self.assertFalse(self.path(action).exists())
        mr.atomic_json(self.path(action), preview["approval"])

    def authorize(self):
        self.install("offer", self.ex.preview("offer"))
        self.install("permit", self.ex.preview("permit"))
        self.ex.require()

    def finish(self, action):
        return self.ex.finish(action, self.record)

    def test_preview_is_scoped_and_source_first(self):
        with self.assertRaises(PermissionError):
            self.ex.preview("permit")
        self.authorize()
        preview = self.ex.preview("permit")
        self.assertEqual(preview["summary"]["instruction"], self.job["instruction"])
        self.assertEqual(preview["summary"]["capMicros"], 10)
        self.assertNotIn("private_", json.dumps(preview))
        self.assertNotIn(str(self.home), json.dumps(preview))
        self.assertEqual(self.finish("request")["state"], "target_review_required")
        for action in ("source-review", "accept", "release"):
            with self.assertRaises(PermissionError):
                self.finish(action)
        self.assertFalse(self.path("released").exists())

    def test_origin_required(self):
        self.goal.clear()
        with self.assertRaises(PermissionError):
            self.exchange()
        self.goal.update(delegationBinding=dict(subject="甲", project="说明", generation=2))
        with self.assertRaises(PermissionError):
            self.exchange()
        self.grant = replace(self.grant, enrollment_id="current")
        self.exchange().preview("offer")
        self.goal["delegationBinding"]["subject"] = "丙"
        with self.assertRaises(PermissionError):
            self.exchange()

    def test_binding_changed_or_expired(self):
        self.authorize()
        self.goal["intentBinding"] = "changed"
        with self.assertRaises(PermissionError):
            self.ex.require()
        self.goal["intentBinding"] = "verified"
        with patch.object(approval.time, "time", return_value=self.grant.expires):
            with self.assertRaises(PermissionError):
                self.ex.require()

    def test_private_independent_roots(self):
        for root in (self.source, self.target, self.control):
            root.chmod(0o710)
            with self.assertRaises(PermissionError):
                self.exchange()
            root.chmod(0o700)
        self.control = self.target / "nested"
        self.control.mkdir(mode=0o700)
        with self.assertRaises(PermissionError):
            self.exchange()
        self.control = self.home
        with self.assertRaises(PermissionError):
            self.exchange()

    def test_identity_rotation_and_invalid_types(self):
        self.authorize()
        path = self.target / "handoff-identity.json"
        raw = json.loads(path.read_text())
        for change in (dict(version=True), dict(epoch=True), dict(epoch=0), dict(epoch=1.0),
                       dict(ledger=self.grant.source.ledger), dict(owner="甲"), dict(extra=True)):
            mr.atomic_json(path, dict(raw, **change))
            with self.assertRaises(PermissionError):
                self.exchange()
        mr.atomic_json(path, dict(raw, epoch=2))
        self.assertNotEqual(self.exchange().identity, self.ex.identity)
        for ex in (self.ex, self.exchange()):
            with self.assertRaises(PermissionError):
                ex.require()
        path.chmod(0o400)
        with self.assertRaises(PermissionError):
            self.exchange()

    def test_session_only_is_ephemeral(self):
        self.authorize()
        self.job["session"] = "new"
        self.exchange().require()
        for values, key in ((self.job, "instruction"), (self.job, "action"), (self.permit, "route")):
            old = values[key]
            values[key] = "different"
            with self.assertRaises(PermissionError):
                self.exchange().require()
            values[key] = old
        self.control = self.home / "other"
        self.control.mkdir(mode=0o700)
        with self.assertRaises(PermissionError):
            self.exchange().require()

    def test_private_originals_only(self):
        self.authorize()
        path = self.path("offer")
        path.chmod(0o640)
        with self.assertRaises(PermissionError):
            self.ex.require()
        path.chmod(0o600)
        copy = path.with_suffix(".held")
        os.link(path, copy)
        with self.assertRaises(PermissionError):
            self.ex.require()
        path.unlink()
        path.symlink_to(copy)
        with self.assertRaises(PermissionError):
            self.ex.require()

    def test_original_authorizations_required_even_after_acceptance(self):
        self.authorize()
        for side, action, state in (("target", "release", "source_review_required"),
                                    ("source", "accept", "advice_accepted")):
            review = self.finish(side + "-review")
            self.assertEqual(review["advice"], self.record["output"])
            self.install(action, review)
            result = self.finish(action)
            self.assertEqual(result, dict(state=state, receipt=approval.digest(self.record)))
            self.assertEqual(result, self.finish("status"))
            self.assertEqual(result, self.finish("request"))
            self.assertEqual(result, self.finish(action))
        for name in ("offer", "permit", "release", "accept", "released", "accepted"):
            path = self.path(name)
            self.assertNotIn("private_", path.read_text())
            self.assertNotIn(str(self.home), path.read_text())
            if name in ("released", "accepted"):
                continue
            saved = path.with_suffix(".held")
            path.rename(saved)
            for action in ("request", "status", "source-review", "accept"):
                with self.assertRaises(PermissionError):
                    self.finish(action)
            saved.rename(path)
        self.record["output"] = "changed"
        with self.assertRaises(PermissionError):
            self.finish("source-review")

    def test_conflicting_record_never_overwritten(self):
        self.authorize()
        self.install("release", self.finish("target-review"))
        path = self.path("released")
        mr.atomic_json(path, dict(conflict=True))
        with self.assertRaises(PermissionError):
            self.finish("release")
        self.assertEqual(json.loads(path.read_text()), dict(conflict=True))

    def test_commit_interruption_is_visible_and_requires_explicit_retry(self):
        self.authorize()
        self.install("release", self.finish("target-review"))
        with patch.object(Path, "rename", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self.finish("release")
        self.assertEqual(self.exchange().finish("status", self.record)["state"], "release_pending")
        with self.assertRaises(PermissionError):
            self.finish("source-review")
        self.assertEqual(self.finish("release")["state"], "source_review_required")
        self.install("accept", self.finish("source-review"))
        self.assertEqual(self.finish("accept")["state"], "advice_accepted")
        seal = self.path("released").with_suffix(".confirmed.json")
        seal.rename(seal.with_suffix(".held"))
        for action in ("status", "release", "accept", "source-review"):
            with self.assertRaises(PermissionError):
                self.finish(action)
