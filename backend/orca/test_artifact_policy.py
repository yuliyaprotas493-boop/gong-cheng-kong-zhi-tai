"""artifact_policy Rust 单判定薄壳测试 (加速并行路2-A)。

全量矩阵 (策略组合+全 Unicode 码点) 见仓内
scripts/matrix-artifact-policy.py (冻结共享码点表, 任意 Python
版本应 exit 0; CI 跑 --quick 抽样档), 不进日常单测。
"""
import unittest
from pathlib import Path

import artifact_policy


class ArtifactPolicyRustTest(unittest.TestCase):
    def test_engine_and_constants(self):
        # 日常环境须先 cargo build --release; 回滚档明标降级
        self.assertIn(artifact_policy.ENGINE, ("rust", "python"))
        self.assertEqual(artifact_policy.DEGRADED,
                         artifact_policy.ENGINE == "python")
        self.assertTrue({"pdf", "png", "jpg", "jpeg", "md", "txt"}
                        <= artifact_policy.ATTACHMENT_EXTENSIONS)
        self.assertTrue({"md", "txt"}
                        <= artifact_policy.TEXT_PREVIEW_EXTENSIONS)

    def test_valid_names(self):
        for name in ("summary.JSON", "report.PDF", "a-b_c.txt", "报告.md"):
            self.assertTrue(artifact_policy.valid_attachment_name(name), name)
        for name in ("payload.zip", "../summary.json", "a/b.txt", ".txt",
                     "a..txt", "", "noext", "😀.txt", "é.txt",
                     None, 123, True, ["a.txt"]):
            self.assertFalse(artifact_policy.valid_attachment_name(name),
                             repr(name))

    def test_frozen_word_table_probes(self):
        # 高端审查 F4: Unicode 14 未分配码点在冻结表 (U15) 内,
        # Python 回滚与 Rust 生产判定两侧同放; 组合记号同拒。
        for name in ("\U000319cc.txt", "\U00031a31.txt"):
            self.assertTrue(
                artifact_policy._valid_python(
                    name, artifact_policy.ATTACHMENT_EXTENSIONS), name)
            self.assertTrue(artifact_policy.valid_attachment_name(name), name)
        self.assertFalse(artifact_policy._valid_python(
            "e\u0301.txt", artifact_policy.ATTACHMENT_EXTENSIONS))

    def test_batch_and_surrogate(self):
        self.assertEqual(
            artifact_policy.valid_attachment_names(
                ["a.txt", "b.zip", None, "\ud800.txt"]),
            [True, False, False, False])

    def test_policy_invalid_error_matches_python(self):
        bad = {"attachmentExtensions": ["pdf"],
               "textPreviewExtensions": ["md", "txt"]}
        with self.assertRaises(RuntimeError) as py_ctx:
            artifact_policy._validate_policy_python(bad)
        if artifact_policy.ENGINE == "rust":
            with self.assertRaises(RuntimeError) as rust_ctx:
                artifact_policy._run_rust(bad, [])
            self.assertEqual(str(rust_ctx.exception), str(py_ctx.exception))

    def test_rust_unavailable_fail_closed(self):
        if artifact_policy.ENGINE != "rust":
            self.skipTest("回滚档无 Rust fail-closed 面")
        original = artifact_policy._console_core_bin
        artifact_policy._console_core_bin = lambda: Path("/nonexistent-xyz")
        try:
            self.assertFalse(artifact_policy.valid_attachment_name("a.txt"))
            self.assertIn("binary_missing", artifact_policy.LAST_RUST_ERROR)
        finally:
            artifact_policy._console_core_bin = original


if __name__ == "__main__":
    unittest.main()
