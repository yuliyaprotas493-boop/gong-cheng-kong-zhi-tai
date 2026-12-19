#!/usr/bin/env python3
"""dashboard 敏感规则回归（邮箱意见 B3 本地等价面）：
.git 目录段、.local-token、db.json、id_ed25519 须入隐私口径，
永不进可清理清单（旧 .log 也不行）。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dashboard as d


class SensitiveRuleTest(unittest.TestCase):
    def test_sensitive_names_and_parts(self):
        for parts in ([".git", "hooks", "old.log"], [".local-token"],
                      ["sub", "db.json"], ["id_ed25519"], [".env"],
                      [".ssh", "config"], ["x.pem"]):
            self.assertTrue(d.is_sensitive(parts), parts)
        for parts in (["src", "app.py"], ["notes.md"], ["data.json"]):
            self.assertFalse(d.is_sensitive(parts), parts)

    def test_uppercase_sensitive(self):
        # 大小写不敏感文件系统：大写名/目录段同样入隐私口径
        for parts in (["DB.JSON"], ["sub", "Db.Json"], [".GIT", "hooks", "old.log"],
                      [".SSH", "config"]):
            self.assertTrue(d.is_sensitive(parts), parts)

    def test_credential_file_names(self):
        for parts in ([".netrc"], ["home", ".npmrc"], [".pypirc"],
                      [".git-credentials"], [".pgpass"], [".gnupg", "pubring.kbx"]):
            self.assertTrue(d.is_sensitive(parts), parts)

    def test_empty_parts_not_sensitive_no_crash(self):
        self.assertFalse(d.is_sensitive([]))
        self.assertFalse(d.is_sensitive(()))

    def test_git_old_log_never_cleanable(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = time.time() - 30 * 86400
            for rel in (".git/hooks/old.log", "db.json", ".local-token",
                        "proj/old.log"):
                p = Path(tmp, rel)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
                os.utime(p, (old, old))
            orig = d.WORKSPACE
            d.WORKSPACE = tmp
            try:
                self.assertFalse(d.is_cleanable(".git/hooks/old.log"))
                self.assertTrue(d.is_cleanable("proj/old.log"))
                _tops, weights, clean_items, _to = d.scan_workspace(30)
            finally:
                d.WORKSPACE = orig
            listed = {i["path"] for i in clean_items}
            self.assertNotIn(os.path.join(".git", "hooks", "old.log"), listed)
            self.assertIn(os.path.join("proj", "old.log"), listed)
            # .git/old.log + db.json + .local-token 三件计隐私，不计可清理
            self.assertEqual(weights["privacy"]["count"], 3)
            self.assertEqual(weights["cleanable"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
