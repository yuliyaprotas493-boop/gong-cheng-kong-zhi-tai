"""Only pool contention before entering a slot permits trying the next source."""
import json
import unittest
from unittest.mock import patch

import model_resources as mr
import test_model_resources as fixture


class ResourceReplayGuard(unittest.TestCase):
    setUp = fixture.ResourceTests.setUp
    factory = fixture.ResourceTests.factory
    run_job = fixture.ResourceTests.run_job
    prompts = fixture.ResourceTests.prompts

    def test_occupied_slot_allows_next_authorized_source(self):
        with mr.pool_capacity.acquire(self.root / "resource-pools/shared.json"):
            result = self.run_job()
        self.assertEqual(result["state"], "completed")
        self.assertEqual([attempt["sourceId"] for attempt in result["attempts"]], ["cx"])
        self.assertEqual([source for source, _ in self.prompts()], ["cx"])

    def test_blocked_receipt_after_send_never_tries_next_source(self):
        write = mr.atomic_json
        receipt = self.root / "resource-receipts/job.json"

        failures = []

        def blocked(path, row):
            # Both the result and the emergency uncertainty write fail.
            if path == receipt and len(failures) < 2 and row.get("state") in ("completed", "needs_review"):
                failures.append(row["state"])
                raise BlockingIOError("receipt unavailable")
            return write(path, row)

        with patch.object(mr, "atomic_json", blocked), self.assertRaises(BlockingIOError):
            self.run_job()
        self.assertEqual(failures, ["completed", "needs_review"])
        self.assertEqual([source for source, _ in self.prompts()], ["oc"])
        self.assertEqual(json.loads(receipt.read_text())["state"], "in_flight")
        recovered = self.run_job()
        self.assertEqual(recovered["state"], "needs_review")
        self.assertEqual(recovered["recoveryReason"], "previous_prompt_outcome_unknown")
        self.assertEqual(len(self.prompts()), 1)


if __name__ == "__main__":
    unittest.main()
