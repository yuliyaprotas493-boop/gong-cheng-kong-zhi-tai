import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from glm_queue_reserve import assess_from_counts


class TestGlmQueueReserveIntegration(unittest.TestCase):
    def test_equivalence_exhaustive(self):
        count = 0
        for unfinished in range(5):
            for only_unknown in (False, True):
                for ledger_pending in range(4):
                    for ledger_running in range(4):
                        expected = bool(
                            unfinished
                            and not only_unknown
                            and not ledger_pending
                            and not ledger_running
                        )
                        result = assess_from_counts(
                            unfinished, only_unknown, ledger_pending, ledger_running
                        )
                        self.assertEqual(
                            result,
                            {
                                "reserve_needed": expected,
                                "action": "generate_reserve" if expected else "none",
                                # 旧签名无可派数：名义口径明标（改法3）
                                "dispatchable_pool_count": None,
                                "reserve_blocked": False,
                                "reserve_basis": "nominal_pending",
                            },
                        )
                        count += 1
        self.assertEqual(count, 160)

    def test_integration_lock(self):
        probe_path = Path(__file__).resolve().parent / "succession_probe.py"
        text = probe_path.read_text(encoding="utf-8")
        self.assertIn("from glm_queue_reserve import assess_from_counts", text)
        self.assertIn("assess_from_counts(", text)
        self.assertIn("len(unfinished), only_unknown", text)
        # 盲区二：储备只认有账在跑计数，无账在跑不传判定、单独明标
        self.assertIn(
            'queue["ledger_pending"], queue["ledger_running_counted"]',
            text)
        self.assertIn("unledgered_running_ids", text)
        # 稳定收口7条件1：探针传 refill 预检真可派数（额度事实
        # 同源同步），不再是名义口径
        self.assertIn("el.reserve_assessment(", text)
        self.assertIn(
            'dispatchable_pool_count=_reserve["dispatchable_pool_count"]',
            text)
        self.assertIn("dispatchable_refill_precheck", text)
        self.assertNotIn("nominal_claim_no_quota_facts_", text)
        self.assertNotIn("unfinished and not only_unknown", text)


if __name__ == "__main__":
    unittest.main()
