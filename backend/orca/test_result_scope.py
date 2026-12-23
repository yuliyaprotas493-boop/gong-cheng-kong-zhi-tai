"""Offline tests for quoted context in model prompts and read-only handoff."""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

import goal_review
import test_goal_review as reviews
import test_organization_handoff as handoffs
from channel_tasks import BlockedError, ChannelTasks
from test_model_resources import Fake

BING_CONTEXT_MARKER = "PRIVATE_BING_CONTEXT"
FILE = "bing.1/limited.txt"


def echo(method_body):
    call = Fake.call

    def reply(client, method, params, timeout):
        response = call(client, method, params, timeout)
        if method == "session/prompt":
            files = json.loads(params["prompt"][0]["text"])["goal"]["contextFiles"]
            client.text_parts = ["reply " + files[method_body]]
        return response

    return patch.object(Fake, "call", reply)


class Review(unittest.TestCase):
    def test_artifact_never_sent_or_rewritten(self):
        case = reviews.GoalReviewTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        contract = dict(case.contract, requestId="quoted", contextFiles={FILE: BING_CONTEXT_MARKER})
        row = ChannelTasks(case.db).create_goal("work", contract)
        case.id, case.ids = row["id"], row["goalContract"]["stepIds"]
        with echo(FILE):
            case.tick()
        before = case.task()
        with self.assertRaisesRegex(BlockedError, "restricted context"):
            case.auto()
        self.assertEqual(case.tick()["actions"][0]["state"], "requires_recheck")
        self.assertEqual(case.task(), before)
        self.assertEqual(len(case.clients), 1)
        self.assertEqual(goal_review.tt.read_output(case.root, before), "reply " + BING_CONTEXT_MARKER)

    def test_review_checks_dependencies_repair_and_instruction_against_contract(self):
        for original in ({"goal": {"dependencies": [{"output": "reply " + BING_CONTEXT_MARKER}]}},
                         {"goal": {}, "repair": {"previousOutput": BING_CONTEXT_MARKER}},
                         {"goal": {}, "repair": {"review": {"conditions": [BING_CONTEXT_MARKER]}}},
                         {"goal": {}, "instruction": "see " + FILE}):
            with self.subTest(original=original), self.assertRaises(BlockedError):
                goal_review.review_prompt(json.dumps(original), "reply", "digest", contract_files={FILE: BING_CONTEXT_MARKER})

    def test_shared_department_and_short_words_preserve_exact_output(self):
        files = {"shared/a.txt": "common file quotation", "xing/a.txt": "department detail",
                 FILE: "ok", "bing/b.txt": "是"}
        prompt = json.dumps({"goal": {"contextFiles": files}})
        output = "ok 是 common file quotation department detail"
        data = json.loads(goal_review.review_prompt(prompt, output, "digest", "xing.1"))
        self.assertEqual(data["artifact"]["output"], output)
        with self.assertRaises(BlockedError):
            goal_review.review_prompt(prompt, output, "digest", "menxia.1")

    def test_multiline_and_quoted_line(self):
        body = "heading\n" + BING_CONTEXT_MARKER + "\nend\n"
        author = json.dumps({"goal": {"contextFiles": {FILE: body}}})
        for quote in (body, BING_CONTEXT_MARKER):
            with self.assertRaises(BlockedError):
                goal_review.review_prompt(author, "prefix " + quote, "digest")


class Dependency(unittest.TestCase):
    def accepted(self, name):
        case = handoffs.Handoff()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.contract.update(requestId="quoted", contextFiles={name: BING_CONTEXT_MARKER})
        case.create()
        with echo(name):
            case.tick(limit=1)
        # A local operator attestation grants no additional forwarding rights.
        case.approve("a")
        case.tick(limit=1)
        self.assertEqual(case.task("a")["result"], "reply " + BING_CONTEXT_MARKER)
        digest = case.task("a")["textExecution"]["outputDigest"]
        case.grant = replace(case.grant, goal_id=case.id, snapshot=case.snapshot(),
                             step="b", evidence=(("a", digest),))
        return case

    def test_restricted_dependency_blocks_handoff_and_next_worker(self):
        case = self.accepted(FILE)
        with self.assertRaisesRegex(PermissionError, "restricted source context"):
            case.session()
        self.assertEqual(case.tick(limit=1)["actions"][0]["state"], "requires_recheck")
        self.assertFalse(case.task("b").get("textExecution"))
        self.assertEqual(len(case.clients), 1)

    def test_shared_dependency_stays_inside_source(self):
        case = self.accepted("shared/report.txt")
        with self.assertRaisesRegex(PermissionError, "restricted source context"):
            case.session()
        case.tick(limit=1)
        self.assertEqual(len(case.clients), 2)
        prompt = next(p for m, p in case.clients[-1].calls if m == "session/prompt")
        dep = json.loads(prompt["prompt"][0]["text"])["goal"]["dependencies"][0]
        self.assertEqual(dep["output"], "reply " + BING_CONTEXT_MARKER)


class Replan(unittest.TestCase):
    def test_replan_rejects_restricted_output_before_recording_a_request(self):
        import test_goal_replan
        case = test_goal_replan.ReplanTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.contract.update(requestId="quoted", contextFiles={FILE: BING_CONTEXT_MARKER})
        case.goal = ChannelTasks(case.db).create_goal("work", case.contract)
        case.id = case.goal["id"]
        case.output = "reply " + BING_CONTEXT_MARKER
        case.finish_a()
        before = case.db.read_bytes()
        for _ in range(2):
            with self.assertRaisesRegex(BlockedError, "restricted context"):
                case.replan()
        self.assertEqual(len(case.clients), 1)
        self.assertEqual(case.db.read_bytes(), before)
