import unittest
from glm_receipt_check import validate_receipt_doc

SCHEMA = "console-receipt/v1"


def full(**over):
    doc = {
        "schema": SCHEMA,
        "result": "pass",
        "task_id": "T-001",
        "seat": "工位A",
        "evidence": ["照片1.jpg"],
        "conditions": ["外观无破损"],
    }
    doc.update(over)
    return doc


class TestValidateReceiptDoc(unittest.TestCase):

    def test_valid(self):
        cases = [
            ("full", full()),
            ("result_pass", full(result="pass")),
            ("result_cn", full(result="封驳返工")),
            ("no_optional", {"schema": SCHEMA, "result": "ok"}),
            ("conditions_empty", full(conditions=[])),
        ]
        for name, doc in cases:
            with self.subTest(name=name):
                self.assertEqual(validate_receipt_doc(doc), [])

    def test_invalid(self):
        cases = [
            ("not_dict", [SCHEMA]),
            ("schema_wrong", full(schema="other/v2")),
            ("result_missing", {"schema": SCHEMA}),
            ("result_empty", full(result="")),
            ("result_int", full(result=1)),
            ("task_id_empty", full(task_id="")),
            ("seat_int", full(seat=1)),
            ("evidence_empty", full(evidence=[])),
            ("evidence_str", full(evidence="照片.jpg")),
            ("evidence_has_empty", full(evidence=["a", ""])),
            ("conditions_str", full(conditions="外观无破损")),
            ("conditions_has_empty", full(conditions=[""])),
        ]
        for name, doc in cases:
            with self.subTest(name=name):
                errs = validate_receipt_doc(doc)
                self.assertIsInstance(errs, list)
                self.assertTrue(len(errs) > 0)

    def test_multiple_errors(self):
        doc = {"schema": "bad", "result": "", "task_id": "", "seat": 2,
               "evidence": [], "conditions": "x"}
        errs = validate_receipt_doc(doc)
        self.assertIsInstance(errs, list)
        self.assertGreaterEqual(len(errs), 3)


if __name__ == "__main__":
    unittest.main()
