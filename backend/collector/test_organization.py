import json
import tempfile
import unittest
from pathlib import Path

import organization as org


def binding(source="one", platform="OpenCode", model="example", lo="low", hi="high"):
    return dict(sourceId=source, platform=platform, model=model, minEffort=lo, maxEffort=hi)


def live(b, pool="pool-a", **kw):
    return {**b, "quotaPool": pool, "status": "ready", "paid": False,
            "effortLevels": ["low", "medium", "high"], "capabilities": ["tools"], **kw}


class OrganizationTests(unittest.TestCase):
    def test_fixed_seats_and_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            first = org.load_or_initialize(d)
            p = Path(d) / "organization.json"
            self.assertEqual(len(first["seats"]), 14)
            self.assertEqual(set(first["seats"]), set(org.SEATS))
            self.assertEqual(org.public_roster(first)["readyCount"], 0)
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            mtime = p.stat().st_mtime_ns
            self.assertEqual(first, org.load_or_initialize(d))
            self.assertEqual(mtime, p.stat().st_mtime_ns)

    def test_repair_preserves_profile_and_routes(self):
        raw = {"version": 1, "seats": {"menxia.1": {"role": "old", "actions": ["implement"],
            "profileRef": "existing-profile", "displayName": "审查员", "bindings": [binding()]}}}
        new = org.reconcile(raw)
        v = new["seats"]["menxia.1"]
        self.assertEqual(len(new["seats"]), 14)
        self.assertEqual(v["profileRef"], "existing-profile")
        self.assertEqual(v["displayName"], "审查员")
        self.assertEqual(v["bindings"], [binding()])
        self.assertEqual(v["actions"], ["review", "reject"])
        self.assertEqual(org.public_roster(new)["seats"][4]["status"], "unverified")

    def test_unknown_or_corrupt_never_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "organization.json"
            for raw in ('bad json', json.dumps({"version": 2, "seats": {}}),
                        json.dumps({"version": 1, "seats": {"old-group": {}}})):
                p.write_text(raw)
                with self.assertRaises(ValueError):
                    org.load_or_initialize(d)
                self.assertEqual(p.read_text(), raw)

    def test_role_policy(self):
        self.assertFalse(org.permits("menxia.1", "implement"))
        self.assertFalse(org.permits("menxia.1", "review", author_seat="menxia.1"))
        self.assertFalse(org.permits("menxia.1", "review"))
        self.assertTrue(org.permits("menxia.1", "review", author_seat="gong.1"))
        self.assertFalse(org.permits("fake", "dispatch"))
        self.assertTrue(org.permits("shangshu.1", "dispatch"))

    def test_route_fallback_and_effort_bounds(self):
        a, b = binding(), binding("two", "Codex", "other", "medium", "high")
        inventory = [live(a), live(b, "pool-b")]
        self.assertEqual(org.select_binding([a, b], inventory)["sourceId"], "one")
        picked = org.select_binding([a, b], inventory, blocked_pools={"pool-a"}, required={"tools"})
        self.assertEqual(picked["sourceId"], "two")
        self.assertEqual(picked["allowedEfforts"], ["medium", "high"])
        self.assertIsNone(org.select_binding([a, b], inventory, blocked_pools={"pool-a", "pool-b"}))

    def test_unknown_or_invalid_routes_fail_closed(self):
        a = binding()
        for inventory in ([], [live(a, status="unknown")], [live(a, paid=True)],
                          [live(a, effortLevels=["medium"])], [live(a), live(a)]):
            self.assertIsNone(org.select_binding([a], inventory))
        self.assertIsNone(org.select_binding([binding(lo="high", hi="low")], [live(a)]))
        self.assertIsNone(org.select_binding([a], [live(a)], required={"vision"}))
        with self.assertRaises(ValueError):
            org.validate_bindings([a, a])
        with self.assertRaises(ValueError):
            org.validate_bindings([{**a, "apiKey": "not-allowed"}])


if __name__ == "__main__":
    unittest.main()
