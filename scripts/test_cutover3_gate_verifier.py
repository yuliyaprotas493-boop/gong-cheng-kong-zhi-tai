#!/usr/bin/env python3
"""Adversarial tests for Cutover 3 (gate-complete + trusted_verifier HMAC + 14 prompts)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import trusted_verifier  # noqa: E402
import verifier_gate_bridge  # noqa: E402


def _load_gate_complete():
    spec = importlib.util.spec_from_file_location("gate_complete_mod", REPO_ROOT / "scripts" / "gate-complete.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestCutover3GateVerifier(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.gate = _load_gate_complete()
        self._old_key = os.environ.pop("VERIFIER_HMAC_KEY", None)

    def tearDown(self) -> None:
        if self._old_key is not None:
            os.environ["VERIFIER_HMAC_KEY"] = self._old_key
        else:
            os.environ.pop("VERIFIER_HMAC_KEY", None)
        self.tmp.cleanup()

    def _make_good_test(self) -> Path:
        t = self.root / "test_ok.py"
        t.write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        return t

    def test_production_rejects_missing_unsigned_tampered_and_symlink_receipts(self) -> None:
        good_t = self._make_good_test()
        v_unsigned = self.root / "unsigned.json"
        trusted_verifier.run_trusted_verification(
            verdict_path=v_unsigned, scan_targets=[good_t], test_files=[good_t], hmac_key=None
        )
        self.assertTrue(verifier_gate_bridge.verify_trusted_receipt_file(self.root, None, production=True, hmac_key="k"))
        errs = verifier_gate_bridge.verify_trusted_receipt_file(self.root, "unsigned.json", production=True, hmac_key="k")
        self.assertTrue(any("未通过生产验签" in e for e in errs))

        v_signed = self.root / "signed.json"
        trusted_verifier.run_trusted_verification(
            verdict_path=v_signed, scan_targets=[good_t], test_files=[good_t], hmac_key="k"
        )
        self.assertEqual(verifier_gate_bridge.verify_trusted_receipt_file(self.root, "signed.json", production=True, hmac_key="k"), [])
        self.assertTrue(verifier_gate_bridge.verify_trusted_receipt_file(self.root, "signed.json", production=True, hmac_key=None))

        doc = json.loads(v_signed.read_text(encoding="utf-8"))
        doc["elapsed_ms"] = 999999
        v_signed.write_text(json.dumps(doc), encoding="utf-8")
        self.assertTrue(verifier_gate_bridge.verify_trusted_receipt_file(self.root, "signed.json", production=True, hmac_key="k"))

        link = self.root / "link.json"
        os.symlink(v_unsigned, link)
        self.assertTrue(any("软链接" in e for e in verifier_gate_bridge.verify_trusted_receipt_file(self.root, "link.json", production=False)))

    def test_gate_complete_require_verifier_blocks_without_receipt(self) -> None:
        m_path = self.gate._mk(self.root)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.gate.run_check(m_path, self.root, strict_machine=False, require_verifier=True)
        self.assertEqual(rc, 1)
        self.assertIn("verifier_receipt", buf.getvalue())

    def test_all_14_seat_prompts_carry_hard_rules(self) -> None:
        pdir = REPO_ROOT / "prompts"
        seats = sorted(p for p in pdir.glob("*.md") if p.name != "INDEX.md")
        self.assertEqual(len(seats), 14)
        for p in seats:
            txt = p.read_text(encoding="utf-8")
            self.assertIn("## 交付与并发硬规矩", txt, f"Missing rule block in {p.name}")
            self.assertIn("Show proof", txt, f"Missing Show proof in {p.name}")


if __name__ == "__main__":
    unittest.main()
