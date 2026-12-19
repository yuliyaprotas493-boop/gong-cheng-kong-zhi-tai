#!/usr/bin/env python3
"""外审修复11 特征化测试：储备扫描簇拆前锁定现行为（拆后同绿）。

覆盖 _family_key 别名、全角归一、外部动作命中/不命中、规范模板
判定、厂商家族组、建议子项、白名单放行/保守拒绝。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import execution_loop as el  # noqa: E402


class ReserveScanCharacterization(unittest.TestCase):
    def test_family_key_aliases(self):
        self.assertEqual(el._family_key("反重力"), "antigravity")
        self.assertEqual(el._family_key("Muse"), "muse-host")
        self.assertEqual(el._family_key(None), "")

    def test_reserve_normalize_fullwidth(self):
        self.assertEqual(el._reserve_normalize("ＡＢＣ　只读核查"),
                         "abc只读核查")

    def test_external_action_hit(self):
        self.assertTrue(el._external_action_hit(
            {"目标": "等部署完成后继续"}))

    def test_external_action_no_hit(self):
        self.assertIsNone(el._external_action_hit(
            {"目标": "只读核查清单"}))

    def test_canonical_template(self):
        self.assertEqual(el._canonical_template_type(
            {"下一动作": "现在可独立做：只读核查"}), "只读核查")
        self.assertIsNone(el._canonical_template_type(
            {"下一动作": "随便做点什么"}))

    def test_vendor_family_group(self):
        self.assertEqual(el._vendor_family_group("glm"), "glm")
        self.assertEqual(el._vendor_family_group("unknown-chan"),
                         "unknownchan")

    def test_suggested_subtask_types(self):
        out = el._suggested_subtask_types(["只读核查"])
        self.assertEqual(out[0]["type"], "只读核查")
        self.assertFalse(out[0]["depends_on_glm_coding"])

    def test_splittable_whitelist_pass(self):
        types, reason = el._splittable_whitelist(
            {"下一动作": "现在可独立做：只读核查", "目标": "核查"})
        self.assertEqual(types, ["只读核查"])
        self.assertEqual(reason, "")

    def test_splittable_whitelist_conservative_reject(self):
        types, reason = el._splittable_whitelist(
            {"下一动作": "等部署后做", "目标": "部署"})
        self.assertEqual(types, [])
        self.assertIn("不可拆", reason)


if __name__ == "__main__":
    unittest.main()
