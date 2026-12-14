import json, tempfile, unittest
from pathlib import Path
import agentctl as A

class T(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.c = A.db(str(Path(self.dir)/"t.db"))
    def test_fact_supersede(self):
        A.fact_add(self.c, "preset", "model", "gemini-3.8-flash", source="old")
        A.fact_add(self.c, "preset", "model", "minimax-m3.1-flash", source="2026-12-14")
        cur = A.fact_search(self.c, "preset")
        self.assertEqual(len(cur), 1); self.assertEqual(cur[0]["object"], "minimax-m3.1-flash")
        self.assertEqual(len(A.fact_search(self.c, "preset", True)), 2)
    def test_scan(self):
        A.task_add(self.c, "overdue thing", due_days=-1)
        A.task_add(self.c, "fine thing", due_days=5)
        hits = A.proactive_scan(self.c)
        self.assertEqual(len(hits), 1); self.assertIn("overdue", hits[0]["reasons"])
    def test_route(self):
        self.assertEqual(A.route(A.DEFAULT_MODELS)["model"], "free-flash")
        self.assertEqual(A.route(A.DEFAULT_MODELS, "mid", need=["tools"])["model"], "minimax-m3.1-flash")
        self.assertIsNone(A.route(A.DEFAULT_MODELS, "high", max_cost=1.0)["model"])
        self.assertIsNone(A.route(A.DEFAULT_MODELS, spent=6, budget=6)["model"])
    def test_eval(self):
        r = A.eval_cases([{"name":"a","output":"hello world","assert":[{"type":"contains","value":"hello"}]},
                          {"name":"b","output":"x","assert":[{"type":"min_len","value":5}]}])
        self.assertEqual((r["passed"], r["total"]), (1, 2))
    def test_skill(self):
        p = A.skill_scaffold("demo-skill", "does demo things reliably", self.dir)
        self.assertTrue(A.skill_validate(p)["valid"])
    def test_reflect_promote(self):
        self.assertFalse(A.reflect(self.c, "captcha", "换IP先行")["promoted"])
        self.assertTrue(A.reflect(self.c, "captcha again", "换IP先行")["promoted"])
    def test_checkpoint(self):
        A.checkpoint_save(self.c, "g1", {"step": 3, "items": ["a"]})
        self.assertEqual(A.checkpoint_load(self.c, "g1")["step"], 3)

if __name__ == "__main__":
    unittest.main()

class T2(unittest.TestCase):
    def test_redact(self):
        import base64
        s = "sk-secret123"
        out = A.redact(f"key {s} b64 {base64.b64encode(s.encode()).decode()}", [s])
        self.assertNotIn(s, out); self.assertNotIn(base64.b64encode(s.encode()).decode(), out)
    def test_budget_guard(self):
        self.assertEqual(A.budget_guard(5, 10), "continue")
        self.assertEqual(A.budget_guard(9.5, 10), "deliver_only")
        self.assertEqual(A.budget_guard(10, 10), "stop")
