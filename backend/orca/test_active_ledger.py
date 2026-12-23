"""Integrity and differential checks for the working set of one elastic tick."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from channel_tasks import (BlockedError, ChannelTasks, RevisionConflictError,
                           StoreCorruptError)
import channel_tasks_offsets as offsets
import channel_tasks_projection as projection
import channel_tasks_window as window
import goal_runner as runner
import goal_wakeup as wake
from orca import window_writer
import task_text
import test_channel_projections as fixture


class ActiveLedger(unittest.TestCase):
    enlarge = fixture.ProjectionTests.enlarge

    def setUp(self):
        fixture.ProjectionTests.setUp(self)
        self.enlarge()

    def open(self):
        return window.open_for_tick(ChannelTasks, self.db, self.goal)

    def active(self):
        store = self.open()
        self.assertFalse(store._store.full_read)
        self.assertEqual(set(store._data["tasks"]), {self.goal, *self.case.ids.values()})
        return store

    def begin(self, store):
        return store.begin_text(self.task, seat="bing.1", action="research", effort="min",
            scope=task_text.scope_of(self.case.root), expected_revision=store.get_task(self.task)["revision"],
            allow_subscription=False, dispatch_generation="d"*64)[0]

    def receive(self, store, claimed):
        return store.apply_text_receipt(self.task, {"state":"completed", "seat":"bing.1", "output":"审查 🚀",
            "action": "research", "dispatchGeneration": "d"*64,
            "invocation": claimed["textExecution"]["invocation"]}, expected_revision=claimed["revision"])

    def test_wrong_action_does_not_advance_active_receipt(self):
        store = self.active()
        claimed = self.begin(store)
        receipt = dict(state="completed", seat="bing.1", output="wrong action", action="review",
                       dispatchGeneration="d"*64, invocation=claimed["textExecution"]["invocation"])
        store.apply_text_receipt(self.task, receipt, expected_revision=claimed["revision"])
        run = ChannelTasks(self.db).get_task(self.task)["textExecution"]
        self.assertEqual(run["status"], "reconciliation_required")
        self.assertNotIn("outputDigest", run)

    def test_step_invocation_is_stable_per_ledger_even_in_an_active_window(self):
        from channel_tasks_goal import step_invocation
        reference = self.db.with_name("full.json")
        reference.write_bytes(self.db.read_bytes())
        original = ChannelTasks(self.db)
        contract = original.get_task(self.goal)["goalContract"]["contract"]
        task = original.get_task(self.task)
        expected = step_invocation(self.db, contract, task)
        self.assertEqual(self.begin(self.active())["textExecution"]["invocation"], expected)
        self.assertNotEqual(self.begin(ChannelTasks(reference))["textExecution"]["invocation"], expected)
        self.assertNotEqual(step_invocation(self.db, contract, task, review=True), expected)

    def test_same_bytes_as_full_commit_and_persisted_offsets(self):
        # Hold the time and invocation fixed while comparing the two serializers.
        reference = self.db.with_name("full.json")
        reference.write_bytes(self.db.read_bytes())
        full, active = ChannelTasks(reference), self.active()
        with patch("channel_tasks_ops._now", return_value="2026-12-23T00:01:00+00:00"), \
                patch("channel_tasks_goal.step_invocation", return_value="task-" + "7"*32):
            claimed = self.begin(full)
            self.assertEqual(claimed, self.begin(active))
            self.assertEqual(self.db.read_bytes(), reference.read_bytes())
            with patch.object(window, "_project", side_effect=AssertionError("unexpected cold read")):
                hot = self.active()
                self.assertEqual(self.receive(hot, claimed), self.receive(full, claimed))
                self.assertEqual(self.db.read_bytes(), reference.read_bytes())
                self.assertEqual(runner.status(self.db, self.goal), runner.status(reference, self.goal))
                self.assertEqual(self.active()._data, hot._data)
        self.assertEqual(len(ChannelTasks(self.db)._data["tasks"]), 203)

    def test_compact_unicode_reordered_sections_and_unrelated_text_are_preserved(self):
        data = json.loads(self.db.read_text())
        tasks = data["tasks"]
        first = tasks["other-0"]
        first["instruction"] = "多字节🌲" * 37000 + '"\\\nend'
        # The task body precedes selected values, splits UTF-8 boundaries
        # and spans several reads. Keep its unusual whitespace verbatim.
        data = {key:data[key] for key in reversed(data)}
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        token = json.dumps(first, ensure_ascii=False, separators=(",", ":")).encode()
        marker = b" \t" + token + b"     "
        self.db.write_bytes(raw.replace(token, marker))
        store = self.active()
        self.receive(store, self.begin(store))
        self.assertIn(marker, self.db.read_bytes())
        actual = ChannelTasks(self.db)
        self.assertEqual(actual.get_task("other-0"), first)
        self.assertEqual(actual.get_task(self.task)["textExecution"]["status"], "review_required")
        self.assertEqual(self.active().get_task(self.task), actual.get_task(self.task))

    def test_read_only_ranges_are_not_accepted_as_writer_proof(self):
        ChannelTasks.goal_view(self.db, self.goal)
        self.assertIn(self.key, offsets._recent)
        with patch.object(window, "_project", wraps=window._project) as scan:
            self.active()
            self.assertEqual(scan.call_count, 1)
            self.active()
            self.assertEqual(scan.call_count, 1)
            rev, rows, _ = offsets._recent[self.key]
            moved = rows[:-1]
            offsets._recent[self.key] = rev, moved, offsets._checksum(self.key, rev, moved)
            self.active()
            self.assertEqual(scan.call_count, 2)

    def test_single_enrolled_goal_has_one_validated_scan_before_advancing(self):
        primary = ChannelTasks(self.db).get_task(self.goal)
        row = dict(id=self.goal, authorizationDigest=wake.authorization_digest(self.db, primary),
                   autoReview=False, repairLimit=0)
        path = self.db.with_name("single-autorun.json")
        path.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.case.root), goals=[row],
            elastic=dict(perSeat=8, reserveMiB=1024, workerMiB=192), stepParallelism=8)))
        advanced = []
        def advance(*args):
            store = self.active()
            advanced.append(store.get_task(self.goal))
            return {"actions": [{"state": "waiting"}]}
        with (patch.object(window, "_project", wraps=window._project) as scan,
              patch.object(projection, "_project", wraps=projection._project) as readonly):
            result = wake.cycle(path, clock=lambda: 100, advance=advance)
            readonly.assert_not_called()
            self.assertEqual(result, {"state": "action_processed", "goalId": self.goal})
            self.assertEqual(advanced, [primary])
            self.assertEqual(scan.call_count, 1)

    def test_candidate_view_cannot_mutate_or_authorize_stale_steps(self):
        view = window.inspect_for_tick(ChannelTasks, self.db, self.goal)
        self.assertIn(self.key, offsets._complete)
        self.assertFalse(hasattr(view, "save"))
        view.get_task(self.task)["state"] = "completed"
        writer = ChannelTasks(self.db)
        writer.add_attention("approval", "new decision", task_id=self.task)
        with patch.object(window, "_project", wraps=window._project) as scan:
            active = self.active()
            self.assertEqual(scan.call_count, 1)
            self.assertNotEqual(active.get_task(self.task)["state"], "completed")
            with self.assertRaises(BlockedError):
                self.begin(active)

    def test_read_only_fallback_does_not_manufacture_writer_proof(self):
        with patch.dict(os.environ, CONSOLE_ACTIVE_LEDGER="0"):
            view = window.inspect_for_tick(ChannelTasks, self.db, self.goal)
        self.assertNotIn(self.key, offsets._complete)
        self.assertEqual(view.get_task(self.goal), ChannelTasks(self.db).get_task(self.goal))
        data = json.loads(self.db.read_text())
        data["otherTable"] = {}
        self.db.write_text(json.dumps(data))
        view = window.inspect_for_tick(ChannelTasks, self.db, self.goal)
        self.assertNotIn(self.key, offsets._complete)
        self.assertFalse(hasattr(view, "save"))
        self.assertTrue(self.open()._store.full_read)

    def test_new_external_approval_invalidates_both_revisions(self):
        active = self.active()
        other = ChannelTasks(self.db)
        other.add_attention("approval", "pause", task_id=self.task)
        committed = self.db.read_bytes()
        with self.assertRaises(RevisionConflictError):
            self.begin(active)
        with self.assertRaises(BlockedError):
            self.begin(active)
        self.assertEqual(self.db.read_bytes(), committed)
        self.assertTrue(self.active()._decision_pending(self.task))

    def test_foreign_edit_with_preserved_length_and_time_survives_retry(self):
        active = self.active()
        stat = self.db.stat()
        original = self.db.read_bytes()
        updated = original.replace(b"other brief", b"fresh brief")
        self.assertNotEqual(original, updated)
        self.db.write_bytes(updated)
        os.utime(self.db, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with self.assertRaises(RevisionConflictError):
            self.begin(active)
        self.begin(active)
        self.assertEqual(ChannelTasks(self.db).get_channel("other")["instructions"], "fresh brief")

    def test_corrupted_index_and_missing_proof_cannot_replace_the_ledger(self):
        for what in ("index", "proof"):
            store = self.active()
            raw = self.db.read_bytes()
            if what == "index":
                store._store._segments = store._store._segments[:-1]
            else:
                store._store.baseline = None
            with self.assertRaises(StoreCorruptError):
                self.begin(store)
            self.assertEqual(self.db.read_bytes(), raw)

    def test_rust_failure_or_wrong_plan_leaves_original_intact(self):
        original = window_writer._plan
        def wrong(*args):
            plan = original(*args)
            plan["transfers"][0][0] = "1"
            return plan
        for error in (ValueError("layout unavailable"), wrong):
            raw = self.db.read_bytes()
            with patch.object(window_writer, "_plan", side_effect=error), self.assertRaises(StoreCorruptError):
                self.begin(self.active())
            self.assertEqual(self.db.read_bytes(), raw)
            self.assertFalse(list(self.db.parent.glob(self.db.name+".*.tmp")))

    def test_scope_rejects_channel_membership_contract_and_task_mutations(self):
        def add(data):
            data["tasks"]["other"] = dict(id="other", root=self.goal, parent=self.goal)
        def rename(data):
            data["tasks"][self.task]["instruction"] = "changed"
        def root(data):
            data["tasks"][self.goal]["goalContract"]["contract"]["objective"] = "unrelated"
        def foreign(data):
            data["channels"]["other"]["instructions"] = "wrong scope"
        for edit in (add, rename, root, foreign):
            store = self.active()
            raw = self.db.read_bytes()
            edit(store._data)
            store._touch(store._task_ref(self.task))
            with self.subTest(edit=edit.__name__), self.assertRaises(StoreCorruptError):
                store.save()
            self.assertEqual(self.db.read_bytes(), raw)

    def test_foreign_root_cannot_hide_an_unsettled_grandchild(self):
        other = ChannelTasks(self.db)
        other._task_ref("other-0")["parent"] = self.task
        other.save()
        store = self.open()
        self.assertTrue(store._store.full_read)
        with self.assertRaises(BlockedError):
            self.begin(store)

    def test_duplicate_top_level_or_unknown_shape_falls_back_before_edit(self):
        raw = self.db.read_bytes()
        for leading in (b'{"tasks":{},', b'{"goalReplanning":{},'):
            self.db.write_bytes(leading + raw[1:])
            store = self.open()
            self.assertTrue(store._store.full_read)
            self.assertEqual(len(store._data["tasks"]), 203)
            self.begin(store)
            self.assertEqual(len(ChannelTasks(self.db)._data["tasks"]), 203)

    def test_too_many_fixed_rows_disables_cache_only(self):
        store = ChannelTasks(self.db)
        channel = store.get_channel("other")
        for i in range(280):
            key = f"channel-{i}"
            store._data["channels"][key] = dict(channel, id=key)
        store.save()
        active = self.active()
        self.assertFalse(active._store.cacheable)
        self.begin(active)
        self.assertEqual(len(ChannelTasks(self.db)._data["channels"]), 282)

    def test_switches_restore_full_reader_and_unrelated_corruption_fails_closed(self):
        for flag in ("BATCH_RUST_CHECK", "CONSOLE_WAVE_LEDGER", "CONSOLE_ACTIVE_LEDGER"):
            with patch.dict(os.environ, {flag:"0"}):
                self.assertEqual(len(self.open()._data["tasks"]), 203)
        data = json.loads(self.db.read_text())
        data["mobile_events"]["bad"] = {"seq": -1}
        self.db.write_text(json.dumps(data))
        with self.assertRaises(StoreCorruptError):
            self.open()

    def test_queue_can_scan_several_active_roots_without_retaining_history(self):
        full = ChannelTasks(self.db)
        second = full.create_goal("work", dict(self.case.contract, requestId="second"))["id"]
        full.add_attention("approval", "waiting", task_id=self.task)
        view = ChannelTasks.scan_goals(self.db, [self.goal, second])
        self.assertFalse(hasattr(view, "save"))
        self.assertEqual(len(view._reader._data["tasks"]), 6)
        for key in (self.goal, second):
            self.assertEqual(view.mobile_events_since(key), full.mobile_events_since(key))
            self.assertEqual(runner.snapshot_status(full, key, runner.load_goal(full, key)),
                             runner.snapshot_status(view, key, runner.load_goal(view, key)))

    def test_resume_between_candidate_inspections_is_visible_this_cycle(self):
        store = ChannelTasks(self.db)
        second = store.create_goal("work", dict(self.case.contract, requestId="second"))["id"]
        store.pause(self.goal)
        store.pause(second)
        goals = [dict(id=key, authorizationDigest=wake.authorization_digest(self.db, store.get_task(key)),
                      autoReview=False, repairLimit=0) for key in (self.goal, second)]
        path = self.db.with_name("autorun.json")
        path.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.case.root), goals=goals)))
        original = wake.inspection_stamp

        def resumed(config, row):
            if row["id"] == second:
                store.resume(second)
            return original(config, row)

        with patch.object(wake, "inspection_stamp", resumed):
            result = wake.cycle(path, clock=lambda: 100, advance=lambda *_: {"actions": [{"state": "waiting"}]})
        self.assertEqual(result, {"state": "action_processed", "goalId": second})

    def test_large_mobile_event_rollover_and_extensions_stay_byte_equivalent(self):
        store = ChannelTasks(self.db)
        extra = {"extras": ["🦊", 1, True, 1.0, None, -0.0, {"large": 10**19}]}
        store._data["counters"]["extension"] = extra
        store._task_ref(self.goal)["extra"] = extra
        for n in range(220):
            store._append_mobile_event(self.goal, self.task, "task_updated", at="test-" + str(n))
        store.save()
        path = self.db.with_name("control.json")
        path.write_bytes(self.db.read_bytes())
        reference = ChannelTasks(path)
        with patch("channel_tasks_ops._now", return_value="2026-12-23T00:01:00+00:00"):
            for _ in range(6):
                active = self.active()
                for writer in (reference, active):
                    writer._touch(writer._task_ref(self.task))
                    writer.save()
                self.assertEqual(self.db.read_bytes(), path.read_bytes())

    def test_exit_around_rename_preserves_complete_version_and_releases_locks(self):
        # Kill only this isolated local test writer. Never inject errors into
        # the parent, its Rust worker or a configured agent process.
        before = self.db.read_bytes()
        script = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from channel_tasks import ChannelTasks
from channel_tasks_window import open_for_tick
import task_text
db, goal, step, phase = sys.argv[1:]
store = open_for_tick(ChannelTasks, db, goal)
assert not store._store.full_read
target = "orca.task_snapshot.sync_directory" if phase == "after" else "orca.task_snapshot.os.replace"
with patch(target, side_effect=lambda *_: os._exit(71)):
    store.begin_text(step, seat="bing.1", action="research", effort="min", allow_subscription=False,
        scope=task_text.scope_of(Path(db).parent), expected_revision=store.get_task(step)["revision"],
        dispatch_generation="a"*64)
"""
        for phase in ("before", "after"):
            result = subprocess.run([sys.executable, "-B", "-c", script, str(self.db), self.goal, self.task, phase],
                cwd=Path(__file__).parent, timeout=15,
                env={"HOME": str(self.db.parent), "PATH": os.defpath, "CONSOLE_DATA_DIR": str(self.db.parent)})
            self.assertEqual(result.returncode, 71)
            if phase == "before":
                self.assertEqual(self.db.read_bytes(), before)
            else:
                claimed = self.active().get_task(self.task)
                self.assertEqual(claimed["textExecution"]["status"], "claimed")
                self.assertEqual(self.case.tick()["dispatchCount"], 1)
                self.assertEqual(self.case.prompts(), [])
                self.assertEqual(self.case.task("a")["textExecution"]["reconciliationReason"], "receipt_missing")
            self.assertEqual(len(ChannelTasks(self.db)._data["tasks"]), 203)
