import json, tempfile, unittest
from pathlib import Path
import agentctl as A, console_wire as W

class Wire(unittest.TestCase):
    def test_dispatch_free_first(self):
        d = W.dispatch_for({"title": "资料整理统计", "owner": "小弟池", "status": "open"}, 0)
        self.assertEqual(d["模型"], "free-flash"); self.assertTrue(d["免费可派"])
    def test_dispatch_wait_user(self):
        d = W.dispatch_for({"title": "控制台真机验收", "owner": "用户", "status": "open"}, 0)
        self.assertIsNone(d["模型"])
    def test_dispatch_mid_not_free(self):
        d = W.dispatch_for({"title": "EGI修复", "owner": "EGI线", "status": "open"}, 0)
        self.assertEqual(d["模型"], "minimax-m3.1-flash")
        self.assertNotIn("free-flash", d["回退链"])  # 中档活不回退免费档硬凑
    def test_promote_dedupe(self):
        with tempfile.TemporaryDirectory() as td:
            rules = Path(td) / "R.md"; rules.write_text("# 守则\n")
            c = A.db(str(Path(td) / "t.db"))
            A.reflect(c, "f1", "先换IP再叫人"); A.reflect(c, "f2", "先换IP再叫人")
            self.assertEqual(W.promote_reflections(c, rules), ["先换IP再叫人"])
            self.assertEqual(W.promote_reflections(c, rules), [])  # 去重不重复写
            self.assertEqual(rules.read_text().count("先换IP再叫人"), 1)
    def test_build_shape(self):
        d = W.build()
        for k in ("待办", "主动提醒", "派活路由", "免费派活", "进化账本", "纠错规则"):
            self.assertIn(k, d)
        self.assertTrue(all("id" not in t for t in d["待办"]))  # 编号不露

if __name__ == "__main__":
    unittest.main()
