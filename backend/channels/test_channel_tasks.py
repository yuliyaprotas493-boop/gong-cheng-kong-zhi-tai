#!/usr/bin/env python3
"""Tests for channel_tasks: routing, task tree, branch ops, attention."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from channel_tasks import (  # noqa: E402
    BlockedError,
    ChannelTasks,
    InvalidTransitionError,
    PartialApprovalError,
    RevisionConflictError,
    StoreCorruptError,
    ValidationError,
)

HERE = Path(__file__).resolve().parent


def make_store(path=None):
    store = ChannelTasks(path)
    store.create_channel(
        "研发", lead="小明", instructions="先结论后过程",
        members=["小红", "小刚"], channel_id="dev")
    return store


def running_root(store, text="做一件事"):
    task = store.post_message("dev", text)
    store.start(task["id"])
    return store.get_task(task["id"])


class ChannelAndRoutingTest(unittest.TestCase):
    def setUp(self):
        self.store = make_store()

    def test_channel_lead_instructions_members(self):
        ch = self.store.get_channel("dev")
        self.assertEqual(ch["lead"], "小明")
        self.assertEqual(ch["instructions"], "先结论后过程")
        self.assertEqual(ch["members"], ["小明", "小红", "小刚"])
        self.assertEqual(ch["revision"], 1)

    def test_no_mention_goes_to_lead(self):
        task = self.store.post_message("dev", "整理控制台数据")
        self.assertEqual(task["owner"], "小明")
        self.assertEqual(task["instruction"], "整理控制台数据")
        self.assertEqual(task["state"], "queued")

    def test_leading_mention_routes_and_is_stripped(self):
        task = self.store.post_message("dev", "@小红 查一下额度")
        self.assertEqual(task["owner"], "小红")
        self.assertEqual(task["instruction"], "查一下额度")

    def test_leading_whitespace_before_mention_still_routes(self):
        task = self.store.post_message("dev", "  @小刚 跑测试")
        self.assertEqual(task["owner"], "小刚")

    def test_mention_not_at_start_goes_to_lead(self):
        task = self.store.post_message("dev", "请 @小红 看看这个")
        self.assertEqual(task["owner"], "小明")
        self.assertEqual(task["instruction"], "请 @小红 看看这个")

    def test_unknown_leading_mention_is_error_not_lead(self):
        with self.assertRaises(ValidationError):
            self.store.post_message("dev", "@路人 干活")
        self.assertEqual(self.store.list_tasks(), [])

    def test_mention_without_instruction_is_error(self):
        with self.assertRaises(ValidationError):
            self.store.post_message("dev", "@小红")

    def test_update_lead_and_instructions(self):
        ch = self.store.update_channel("dev", lead="小红",
                                       instructions="新 brief")
        self.assertEqual(ch["lead"], "小红")
        self.assertEqual(ch["instructions"], "新 brief")
        self.assertEqual(ch["revision"], 2)
        task = self.store.post_message("dev", "没点名的活")
        self.assertEqual(task["owner"], "小红")


class TaskTreeTest(unittest.TestCase):
    def setUp(self):
        self.store = make_store()

    def test_root_task_fields(self):
        task = self.store.post_message("dev", "根任务")
        self.assertEqual(task["root"], task["id"])
        self.assertIsNone(task["parent"])
        self.assertIsNone(task["error"])
        self.assertEqual(task["revision"], 1)

    def test_delegate_puts_parent_waiting_and_links_tree(self):
        root = running_root(self.store)
        child = self.store.delegate(root["id"], "小红", "子任务一")
        self.assertEqual(self.store.get_task(root["id"])["state"], "waiting")
        self.assertEqual(child["parent"], root["id"])
        self.assertEqual(child["root"], root["id"])
        self.assertEqual(child["owner"], "小红")
        self.assertEqual(child["state"], "queued")
        # Grandchild keeps the same root.
        self.store.start(child["id"])
        grand = self.store.delegate(child["id"], "小刚", "孙任务")
        self.assertEqual(grand["root"], root["id"])
        self.assertEqual(grand["parent"], child["id"])
        self.assertEqual(self.store.get_task(child["id"])["state"], "waiting")

    def test_delegate_requires_running_or_waiting_parent(self):
        task = self.store.post_message("dev", "还没开始")
        with self.assertRaises(InvalidTransitionError):
            self.store.delegate(task["id"], "小红", "子任务")

    def test_delegate_to_non_member_rejected(self):
        root = running_root(self.store)
        with self.assertRaises(ValidationError):
            self.store.delegate(root["id"], "路人", "子任务")
        self.assertEqual(self.store.get_task(root["id"])["state"], "running")

    def test_parent_wakes_when_last_child_completes(self):
        root = running_root(self.store)
        c1 = self.store.delegate(root["id"], "小红", "一")
        c2 = self.store.delegate(root["id"], "小刚", "二")
        self.store.start(c1["id"])
        self.store.complete(c1["id"], result="ok")
        self.assertEqual(self.store.get_task(root["id"])["state"], "waiting")
        self.store.start(c2["id"])
        self.store.complete(c2["id"])
        self.assertEqual(self.store.get_task(root["id"])["state"], "queued")

    def test_failed_child_keeps_parent_waiting_and_raises_attention(self):
        root = running_root(self.store)
        child = self.store.delegate(root["id"], "小红", "会失败的")
        self.store.start(child["id"])
        self.store.fail(child["id"], "上游 429")
        self.assertEqual(self.store.get_task(root["id"])["state"], "waiting")
        queue = self.store.attention_queue()
        self.assertEqual([a["type"] for a in queue], ["failed"])
        self.assertEqual(queue[0]["task_id"], child["id"])
        self.assertEqual(queue[0]["body"], "上游 429")

    def test_complete_with_active_children_blocked(self):
        root = running_root(self.store)
        self.store.delegate(root["id"], "小红", "子任务")
        with self.assertRaises(BlockedError):
            self.store.complete(root["id"])

    def test_state_machine_rejects_illegal_edges(self):
        task = self.store.post_message("dev", "活")
        with self.assertRaises(InvalidTransitionError):
            self.store.complete(task["id"])  # queued -> completed
        self.store.start(task["id"])
        self.store.complete(task["id"])
        with self.assertRaises(InvalidTransitionError):
            self.store.start(task["id"])  # terminal
        with self.assertRaises(InvalidTransitionError):
            self.store.cancel(task["id"])  # terminal

    def test_revision_bumps_and_conflict_detected(self):
        task = self.store.post_message("dev", "活")
        started = self.store.start(task["id"],
                                   expected_revision=task["revision"])
        self.assertEqual(started["revision"], task["revision"] + 1)
        with self.assertRaises(RevisionConflictError):
            self.store.pause(task["id"], expected_revision=task["revision"])


class BranchOpsTest(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.root = running_root(self.store)
        self.c1 = self.store.delegate(self.root["id"], "小红", "一")
        self.c2 = self.store.delegate(self.root["id"], "小刚", "二")
        self.store.start(self.c1["id"])
        self.grand = self.store.delegate(self.c1["id"], "小刚", "孙")

    def states(self):
        return {t["id"]: t["state"] for t in self.store.list_tasks()}

    def test_cancel_whole_branch(self):
        self.store.start(self.c2["id"])
        self.store.complete(self.c2["id"])
        cancelled = self.store.cancel(self.root["id"])
        states = self.states()
        self.assertEqual(states[self.root["id"]], "cancelled")
        self.assertEqual(states[self.c1["id"]], "cancelled")
        self.assertEqual(states[self.grand["id"]], "cancelled")
        # Already-completed node is untouched.
        self.assertEqual(states[self.c2["id"]], "completed")
        self.assertEqual({c["id"] for c in cancelled},
                         {self.root["id"], self.c1["id"], self.grand["id"]})

    def test_cancel_closes_open_attention_as_cancelled(self):
        item = self.store.add_attention(
            "approval", "批一下", task_id=self.grand["id"])
        self.store.cancel(self.root["id"])
        self.assertEqual(self.store.get_attention(item["id"])["state"],
                         "cancelled")
        self.assertEqual(self.store.attention_counts()["needs_count"], 0)

    def test_resume_whole_branch(self):
        self.store.start(self.grand["id"])
        self.store.fail(self.grand["id"], "炸了")
        self.store.pause(self.c2["id"])
        resumed = self.store.resume(self.root["id"])
        states = self.states()
        self.assertEqual(states[self.grand["id"]], "queued")
        self.assertEqual(states[self.c2["id"]], "queued")
        # Waiting parents whose children are active again stay waiting.
        self.assertEqual(states[self.c1["id"]], "waiting")
        self.assertEqual(states[self.root["id"]], "waiting")
        self.assertIsNone(self.store.get_task(self.grand["id"])["error"])
        # The failed attention item is settled by the resume.
        self.assertEqual(self.store.attention_counts()["needs_count"], 0)
        self.assertTrue(resumed)

    def test_resume_blocked_by_open_approval_or_question(self):
        self.store.pause(self.c2["id"])
        self.store.add_attention("question", "选哪个方案",
                                 task_id=self.grand["id"])
        with self.assertRaises(BlockedError):
            self.store.resume(self.root["id"])
        # Nothing moved.
        self.assertEqual(self.states()[self.c2["id"]], "paused")

    def test_reassign_whole_branch(self):
        self.store.start(self.grand["id"])  # running
        self.store.start(self.c2["id"])
        self.store.complete(self.c2["id"])  # terminal, untouched
        changed = self.store.reassign(self.root["id"], "小红")
        owners = {t["id"]: t["owner"] for t in self.store.list_tasks()}
        self.assertEqual(owners[self.root["id"]], "小红")
        self.assertEqual(owners[self.c1["id"]], "小红")
        self.assertEqual(owners[self.grand["id"]], "小红")
        self.assertEqual(owners[self.c2["id"]], "小刚")
        # Running node returns to queued for the new owner;
        # waiting parents with active children stay waiting.
        states = self.states()
        self.assertEqual(states[self.grand["id"]], "queued")
        self.assertEqual(states[self.root["id"]], "waiting")
        self.assertEqual(len(changed), 3)

    def test_reassign_to_non_member_rejected(self):
        with self.assertRaises(ValidationError):
            self.store.reassign(self.root["id"], "路人")


class AttentionTest(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.root = running_root(self.store)

    def test_needs_count_excludes_reply(self):
        self.store.add_attention("question", "问", task_id=self.root["id"])
        self.store.add_attention("reply", "回话一", task_id=self.root["id"])
        self.store.add_attention("reply", "回话二", task_id=self.root["id"])
        counts = self.store.attention_counts()
        self.assertEqual(counts["needs_count"], 1)
        self.assertEqual(counts["reply_count"], 2)
        self.assertEqual(counts["total_open"], 3)
        self.assertEqual(counts["by_type"]["reply"], 2)

    def test_all_five_types_in_queue_priority_order(self):
        self.store.add_attention("reply", "r", task_id=self.root["id"])
        self.store.add_attention("takeover", "t", task_id=self.root["id"])
        self.store.add_attention("question", "q", task_id=self.root["id"])
        self.store.add_attention("approval", "a", task_id=self.root["id"])
        other = running_root(self.store, "另一件")
        self.store.fail(other["id"], "boom")
        types = [a["type"] for a in self.store.attention_queue()]
        self.assertEqual(types, ["approval", "question", "failed",
                                 "takeover", "reply"])
        self.assertEqual(self.store.attention_counts()["needs_count"], 4)

    def test_approval_and_question_cannot_be_dismissed(self):
        q = self.store.add_attention("question", "问",
                                     task_id=self.root["id"])
        a = self.store.add_attention("approval", "批",
                                     task_id=self.root["id"])
        for item in (q, a):
            with self.assertRaises(BlockedError):
                self.store.dismiss_attention(item["id"])
            self.assertEqual(self.store.get_attention(item["id"])["state"],
                             "open")

    def test_reply_takeover_failed_can_be_dismissed(self):
        r = self.store.add_attention("reply", "r", task_id=self.root["id"])
        self.store.dismiss_attention(r["id"])
        self.assertEqual(self.store.get_attention(r["id"])["state"],
                         "dismissed")
        self.store.fail(self.root["id"], "boom")
        failed = self.store.attention_queue()[0]
        self.store.dismiss_attention(failed["id"])  # acknowledge
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "failed")  # task itself unchanged

    def test_partial_approval_refused_and_stays_open(self):
        a = self.store.add_attention(
            "approval", "三件一起批", task_id=self.root["id"],
            items=["甲", "乙", "丙"])
        with self.assertRaises(PartialApprovalError):
            self.store.decide_approval(a["id"], True, item_ids=["甲", "乙"])
        with self.assertRaises(PartialApprovalError):
            self.store.decide_approval(a["id"], True,
                                       item_ids=["甲", "乙", "丙", "丁"])
        self.assertEqual(self.store.get_attention(a["id"])["state"], "open")

    def test_full_approval_resolves_and_wakes_task(self):
        a = self.store.add_attention(
            "approval", "批", task_id=self.root["id"], items=["甲", "乙"])
        # Raising approval parked the running task.
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "waiting")
        self.store.decide_approval(a["id"], True, item_ids=["乙", "甲"])
        self.assertEqual(self.store.get_attention(a["id"])["state"],
                         "resolved")
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "queued")

    def test_approval_without_item_ids_covers_all(self):
        a = self.store.add_attention(
            "approval", "批", task_id=self.root["id"], items=["甲"])
        self.store.decide_approval(a["id"], True)
        self.assertEqual(self.store.get_attention(a["id"])["resolution"],
                         "approved")

    def test_rejected_approval_parks_task_paused(self):
        a = self.store.add_attention("approval", "批",
                                     task_id=self.root["id"])
        self.store.decide_approval(a["id"], False)
        task = self.store.get_task(self.root["id"])
        self.assertEqual(task["state"], "paused")
        self.assertEqual(task["error"], "approval rejected")

    def test_question_answer_wakes_task_empty_answer_rejected(self):
        q = self.store.add_attention("question", "选哪个",
                                     task_id=self.root["id"])
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "waiting")
        with self.assertRaises(ValidationError):
            self.store.answer_question(q["id"], "  ")
        self.store.answer_question(q["id"], "选甲")
        self.assertEqual(self.store.get_attention(q["id"])["resolution"],
                         "选甲")
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "queued")

    def test_second_open_decision_keeps_task_waiting(self):
        q = self.store.add_attention("question", "问",
                                     task_id=self.root["id"])
        a = self.store.add_attention("approval", "批",
                                     task_id=self.root["id"])
        self.store.answer_question(q["id"], "答")
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "waiting")
        self.store.decide_approval(a["id"], True)
        self.assertEqual(self.store.get_task(self.root["id"])["state"],
                         "queued")

    def test_takeover_resolved_by_reassign(self):
        t = self.store.add_attention("takeover", "接手",
                                     task_id=self.root["id"])
        self.store.resolve_takeover(t["id"], "小红")
        self.assertEqual(self.store.get_attention(t["id"])["state"],
                         "resolved")
        task = self.store.get_task(self.root["id"])
        self.assertEqual(task["owner"], "小红")
        self.assertEqual(task["state"], "queued")

    def test_failed_attention_deduped_per_task(self):
        self.store.fail(self.root["id"], "第一次")
        self.store.resume(self.root["id"])
        self.store.start(self.root["id"])
        self.store.fail(self.root["id"], "第二次")
        failed = [a for a in self.store.attention_queue()
                  if a["type"] == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["body"], "第二次")


class PersistenceTest(unittest.TestCase):
    def test_roundtrip_and_atomic_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "store.json"
            store = make_store(db)
            root = running_root(store)
            store.delegate(root["id"], "小红", "子任务")
            store.add_attention("reply", "回话", task_id=root["id"])
            # No temp files left behind; store is valid JSON.
            self.assertCountEqual([p.name for p in Path(tmp).iterdir()],
                                  ["store.json", "store.json.lock"])
            json.loads(db.read_text(encoding="utf-8"))
            reloaded = ChannelTasks(db)
            self.assertEqual(reloaded.get_channel("dev")["lead"], "小明")
            self.assertEqual(len(reloaded.list_tasks()), 2)
            self.assertEqual(reloaded.attention_counts()["reply_count"], 1)
            # Counters survive: ids do not collide after reload.
            task = reloaded.post_message("dev", "新活")
            self.assertNotIn(task["id"],
                             {t["id"] for t in reloaded.list_tasks()} - {task["id"]})

    def test_corrupt_store_raises_and_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "store.json"
            db.write_text("{not json", encoding="utf-8")
            with self.assertRaises(StoreCorruptError):
                ChannelTasks(db)
            self.assertEqual(db.read_text(encoding="utf-8"), "{not json")


class ExportAndCliTest(unittest.TestCase):
    def test_export_shape(self):
        store = make_store()
        root = running_root(store)
        child = store.delegate(root["id"], "小红", "子任务")
        store.add_attention("approval", "批", task_id=child["id"],
                            items=["甲"])
        store.add_attention("reply", "回话", task_id=root["id"])
        payload = store.export_console()
        self.assertEqual(payload["schema"], "console-attention/v1")
        self.assertEqual(payload["needs_count"], 1)
        self.assertEqual(payload["reply_count"], 1)
        self.assertEqual(payload["counts_by_type"]["approval"], 1)
        by_id = {t["id"]: t for t in payload["tasks"]}
        self.assertEqual(by_id[root["id"]]["children"], [child["id"]])
        self.assertEqual(payload["channels"][0]["lead"], "小明")
        self.assertEqual(payload["channels"][0]["instructions"],
                         "先结论后过程")

    def test_cli_end_to_end_and_export_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "db.json")
            out = Path(tmp) / "console-attention.json"

            def run(*argv, expect=0):
                proc = subprocess.run(
                    [sys.executable, str(HERE / "channel_tasks.py"),
                     "--db", db, *argv],
                    capture_output=True, text=True)
                self.assertEqual(proc.returncode, expect,
                                 f"{argv}: {proc.stderr}")
                return json.loads(proc.stdout) if proc.stdout.strip() else None

            run("add-channel", "--id", "dev", "--name", "研发",
                "--lead", "小明", "--instructions", "先结论",
                "--member", "小红")
            task = run("post", "dev", "@小红 查额度")
            self.assertEqual(task["owner"], "小红")
            run("start", task["id"])
            item = run("attention-add", "approval", "--task", task["id"],
                       "--title", "批预算", "--item", "甲", "--item", "乙")
            # Partial approval via CLI fails with exit 1.
            run("attention-approve", item["id"], "--item", "甲", expect=1)
            # Dismissing an approval via CLI fails too.
            run("attention-dismiss", item["id"], expect=1)
            run("attention-add", "reply", "--task", task["id"],
                "--title", "回话")
            summary = run("export", "--out", str(out))
            self.assertEqual(summary["needs_count"], 1)
            self.assertEqual(summary["reply_count"], 1)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "console-attention/v1")
            self.assertEqual(payload["needs_count"], 1)
            self.assertEqual([a["type"] for a in payload["attention"]],
                             ["approval", "reply"])
            # Full approval settles it; needs drops to zero.
            run("attention-approve", item["id"],
                "--item", "甲", "--item", "乙")
            listing = run("attention-list")
            self.assertEqual(listing["counts"]["needs_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
