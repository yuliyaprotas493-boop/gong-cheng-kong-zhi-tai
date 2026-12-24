"""Round 5：原文文件块语法与 Repeat 条目引用归一化（零模型调用）。"""
import json
import unittest

from stage_e.model_bridge import extract_json
from stage_e.work_semantics import normalize_repeat_item_refs, parse_model_output, split_output


class FileBlockTests(unittest.TestCase):
    def test_plain_json_unchanged(self):
        doc, notes = parse_model_output('{"mode":"answer","answer":"你好"}', extract_json)
        self.assertEqual(doc["answer"], "你好")
        self.assertEqual(notes, [])

    def test_raw_code_block_keeps_content_verbatim(self):
        code = 'print("a\\nb")\nif x == "y":\n    pass'
        text = ('{"mode":"work","units":[{"id":"w","run":{"input":{"content":{"$block":"tool"}}}}]}'
                + chr(10) + "<<<FILE tool" + chr(10) + code + chr(10) + ">>>FILE")
        doc, notes = parse_model_output(text, extract_json)
        self.assertEqual(doc["units"][0]["run"]["input"]["content"], code)
        self.assertEqual(notes, [{"fileBlocks": ["tool"]}])
        self.assertIsNotNone(split_output(doc)[0])

    def test_missing_block_is_rejected(self):
        text = '{"units":[{"content":{"$block":"nope"}}]}' + chr(10) + "<<<FILE other" + chr(10) + "x" + chr(10) + ">>>FILE"
        doc, notes = parse_model_output(text, extract_json)
        self.assertIsNone(doc)
        self.assertIn({"missingFileBlocks": ["nope"]}, notes)


class RepeatRefTests(unittest.TestCase):
    def test_relative_item_fact_normalized_only_inside_repeat_item(self):
        decl = {"root": {"type": "Stack", "children": [
            {"type": "Text", "props": {"text": {"$fact": "kind"}}},
            {"type": "Repeat", "props": {"source": "kernel.units"}, "item": [
                {"type": "Text", "props": {"text": {"$fact": "kind"}}},
                {"type": "Text", "props": {"text": {"$fact": "statusLabel"}}}]}]}}
        out, fixed = normalize_repeat_item_refs(json.loads(json.dumps(decl)))
        self.assertEqual(out["root"]["children"][0]["props"]["text"]["$fact"], "kind")
        self.assertEqual(out["root"]["children"][1]["item"][0]["props"]["text"]["$fact"], "$item.kind")
        self.assertEqual(out["root"]["children"][1]["item"][1]["props"]["text"]["$fact"], "statusLabel")
        self.assertEqual(fixed, ["kind"])

    def test_source_bracket_refs_inside_matching_repeat(self):
        decl = {"root": {"type": "Repeat", "props": {"source": "decisions"}, "item": [
            {"type": "Notice", "props": {"text": {"$fact": "decisions[].prompt"}}}]}}
        out, fixed = normalize_repeat_item_refs(decl)
        self.assertEqual(out["root"]["item"][0]["props"]["text"]["$fact"], "$item.prompt")
        self.assertEqual(fixed, ["decisions[].prompt"])


if __name__ == "__main__":
    unittest.main()
