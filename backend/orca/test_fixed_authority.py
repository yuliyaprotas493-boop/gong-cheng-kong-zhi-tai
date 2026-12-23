"""Bind a fixed grant at dispatch, inspection and final acceptance."""
import copy
import unittest

from channel_tasks import BlockedError, ChannelTasks
import goal_origin_review
import goal_runner
import goal_wakeup as wake
import test_fixed_signoff as signed
import test_organization_handoff as handoff
import test_intent_acceptance_matrix as fixed
from test_goal_proof_projection import add_archive


class Authority(unittest.TestCase):
    setup_case = signed.SignedViews.setup_case
    enroll = signed.SignedViews.enroll
    command = signed.SignedViews.command

    def change(self, case, original, **changes):
        store = ChannelTasks(case.db)
        store._data['tasks'][self.gid]['goalContract'] = dict(original, **changes)
        store.save()

    def test_recheck_fixed_binding_before_first_call(self):
        case = self.setup_case(handoff.Handoff)
        case._fixed()
        self.enroll(case, case.id)
        cfg = wake.read_config(self.path)
        row = cfg["goals"][0]
        original = copy.deepcopy(ChannelTasks(case.db).get_task(case.id)["goalContract"])
        self.assertEqual(wake.inspect_goal(cfg, row), "ready")
        self.assertNotIn('inconsistent', goal_origin_review.inventory(case.db)['summary']['byReason'])
        for field, value in [('intentGeneration', 2), ('intentGeneration', True),
                             ('intentOwner', 'other'), ('intentChannel', 'other'), ('intentBinding', '0'*64)]:
            with self.subTest(field=field, value=value):
                self.change(case, original, **{field: value})
                self.assertEqual(wake.inspect_goal(cfg, row), "authorization_changed")
                self.assertEqual(case.tick(limit=1)['actions'][0]['state'], 'requires_recheck')
                self.assertFalse(case.clients)
                self.assertIn('inconsistent', goal_origin_review.inventory(case.db)['summary']['byReason'])
        self.change(case, original)
        self.assertEqual(wake.inspect_goal(cfg, row), "ready")
        case.tick(limit=1)
        self.assertEqual(len(case.clients), 1)

    def test_generation_change_invalidates_recovered_goal_and_issued_token(self):
        case = self.setup_case(fixed.FixedAcceptance)
        gid, revision, _ = case._ready()
        add_archive(case, 128)
        self.enroll(case, gid)
        token = self.command("results")["token"]
        original = ChannelTasks(case.db).get_task(gid)["goalContract"]
        self.change(case, original, intentGeneration=2)
        before = case.db.read_bytes()
        for cmd in ("status", "results", "accept " + token + " local"):
            with self.assertRaises(ValueError):
                self.command(cmd)
        self.assertEqual(goal_runner.status(case.db, gid)["phase"], "blocked")
        with self.assertRaises(BlockedError):
            ChannelTasks(case.db).accept_goal(gid, expected_revision=revision, evidence="isolated test")
        self.assertEqual(before, case.db.read_bytes())
        self.change(case, original)
        self.command("accept " + self.command("results")["token"] + " local")
        self.assertEqual(self.command("status")["phase"], "user_accepted")
        self.assertEqual(len(case.prompts()), 2)
