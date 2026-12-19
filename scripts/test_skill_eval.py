#!/usr/bin/env python3
"""skill_eval 单测：隔离临时目录，不污染生产账本/基线/用例。

覆盖：新失败检出、删用例检出、改用例检出、hash 漂移检出、
吸收自审拒绝（单项与全量部分吸收）、无基线不假绿、
not_contains 命中 fail、零用例不假绿、通用检查失败拒吸收、
已知失败无明标拒绝/明标吸收留痕不重复拦截且非全绿、
author≠reviewer 自写自审拒绝、dependencies 非路径明标失败、
基线 fingerprint 手改/缺失拦截与 migrate 只补指纹、子集分两次吸收。
跑：python3 scripts/test_skill_eval.py（或 unittest discover）。
"""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import skill_eval  # noqa: E402


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Fixture:
    """两项技能：xingbu-audit(owner xingbu) + hubu-ledger(owner hubu)。"""

    def __init__(self, td):
        self.td = Path(td)
        self.bodies = {}
        self.sources = {}
        rows = []
        for name, owner, phrase in (
                ("xingbu-audit", "xingbu", "封驳给改法"),
                ("hubu-ledger", "hubu", "差异归因")):
            d = self.td / name
            (d / "references").mkdir(parents=True)
            body = (f"---\nname: {name}\ndescription: 夹具\n---\n\n"
                    f"# {name}\n\n" + f"{phrase}，逐项核对。" * 20 + "\n")
            src = d / "SKILL.md"
            src.write_text(body, encoding="utf-8")
            self.bodies[name] = body
            self.sources[name] = src
            rows.append(json.dumps({
                "event": "register", "name": name,
                "manifest": {
                    "name": name, "version": "1.0.0", "status": "试用",
                    "owner_seat": owner, "source": str(src),
                    "content_hash": sha(body), "permissions": [],
                    "dependencies": [str(d / "references") + "/（细分）"],
                    "eval_pointer": "test", "rollback_point": "test",
                    "last_verified": "2026-12-19"}},
                ensure_ascii=False))
        self.store = self.td / "skills.jsonl"
        self.store.write_text("\n".join(rows) + "\n", encoding="utf-8")
        self.cases = self.td / "skill_eval_cases.jsonl"
        self.case_rows = [
            {"id": "x-contains", "skill": "xingbu-audit",
             "check_type": "file_contains", "patterns": ["封驳给改法"],
             "scenario": "s", "source_event": "test",
             "expected": "含", "author_seat": "libu-li"},
            {"id": "x-not", "skill": "xingbu-audit",
             "check_type": "file_not_contains", "patterns": ["自审放行"],
             "scenario": "s", "source_event": "test",
             "expected": "不含", "author_seat": "libu-li"},
            {"id": "h-contains", "skill": "hubu-ledger",
             "check_type": "file_contains", "patterns": ["差异归因"],
             "scenario": "s", "source_event": "test",
             "expected": "含", "author_seat": "libu-li"}]
        self.write_cases(self.case_rows)
        self.baseline = self.td / "skill_eval_baseline.json"
        self.report_dir = self.td / "skill-eval"

    def write_cases(self, rows):
        self.cases.write_text(
            "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in rows),
            encoding="utf-8")

    def evaluate(self, only=None):
        return skill_eval.evaluate(
            self.store, self.cases, self.baseline, only)

    def absorb(self, reviewer, skills=None, reason="单测吸收", ack=False):
        class A:
            pass
        a = A()
        a.store, a.cases = str(self.store), str(self.cases)
        a.baseline, a.report_dir = str(self.baseline), str(self.report_dir)
        a.skills, a.no_report, a.json = skills, False, True
        a.reviewer_seat, a.reason, a.at = reviewer, reason, None
        a.acknowledge_known_failures = ack
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = skill_eval.cmd_absorb(a)
        return rc, json.loads(out.getvalue()), err.getvalue()

    def set_dependencies(self, name, deps):
        rows = []
        for line in self.store.read_text(encoding="utf-8").splitlines():
            ev = json.loads(line)
            if ev["name"] == name:
                if deps is None:
                    ev["manifest"].pop("dependencies", None)
                else:
                    ev["manifest"]["dependencies"] = deps
            rows.append(json.dumps(ev, ensure_ascii=False))
        self.store.write_text("\n".join(rows) + "\n", encoding="utf-8")

    def migrate(self, reviewer, reason="单测迁移"):
        class M:
            pass
        m = M()
        m.baseline, m.reason = str(self.baseline), reason
        m.reviewer_seat = reviewer
        out = io.StringIO()
        with redirect_stdout(out):
            rc = skill_eval.cmd_migrate_fingerprint(m)
        return rc, out.getvalue()

    def absorb_all_two_rounds(self):
        rc1, out1, _ = self.absorb("xingbu")          # 吸收 hubu，拒 xingbu
        rc2, out2, _ = self.absorb("menxia", skills="xingbu-audit")
        return (rc1, out1), (rc2, out2)


class SkillEvalTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.fx = Fixture(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_no_baseline_not_green(self):
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(sorted(r["no_baseline"]),
                         ["hubu-ledger", "xingbu-audit"])
        self.assertEqual(r["skills"]["xingbu-audit"]["conclusion"],
                         "无基线")

    def test_absorb_self_review_rejected(self):
        rc, out, _ = self.fx.absorb("xingbu", skills="xingbu-audit")
        self.assertEqual(rc, 1)
        self.assertEqual(out["absorbed"], [])
        self.assertIn("xingbu-audit", out["rejected"][0])
        self.assertFalse(self.fx.baseline.exists())

    def test_absorb_all_partial_then_subset(self):
        (rc1, out1), (rc2, out2) = self.fx.absorb_all_two_rounds()
        self.assertEqual(rc1, 1)                      # 冲突项拒绝点名
        self.assertEqual(out1["absorbed"], ["hubu-ledger"])
        self.assertIn("xingbu-audit", out1["rejected"][0])
        self.assertEqual(rc2, 0)
        self.assertEqual(out2["absorbed"], ["xingbu-audit"])
        r = self.fx.evaluate()
        self.assertTrue(r["ok"], r)
        for name in ("hubu-ledger", "xingbu-audit"):
            self.assertEqual(r["skills"][name]["conclusion"], "不退步")
            report = (self.fx.report_dir / f"{name}.md").read_text(
                encoding="utf-8")
            self.assertIn("基线 content_hash", report)
            self.assertIn("结论：**不退步**", report)

    def test_new_failure_and_not_contains(self):
        self.fx.absorb_all_two_rounds()
        body = self.fx.bodies["xingbu-audit"].replace("封驳给改法",
                                                      "自审放行")
        self.fx.sources["xingbu-audit"].write_text(body, encoding="utf-8")
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertIn("xingbu-audit:x-contains", r["new_failures"])
        self.assertIn("xingbu-audit:x-not", r["new_failures"])
        self.assertEqual(r["skills"]["xingbu-audit"]["conclusion"], "退步")

    def test_deleted_case_detected(self):
        self.fx.absorb_all_two_rounds()
        self.fx.write_cases(self.fx.case_rows[:2])    # 删 hubu 用例
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(r["deleted_cases"], ["hubu-ledger:h-contains"])

    def test_changed_case_detected(self):
        self.fx.absorb_all_two_rounds()
        rows = [dict(c) for c in self.fx.case_rows]
        rows[1]["patterns"] = ["别的禁词"]
        self.fx.write_cases(rows)
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(r["changed_cases"], ["xingbu-audit:x-not"])

    def test_new_case_detected(self):
        self.fx.absorb_all_two_rounds()
        rows = self.fx.case_rows + [
            {"id": "x-new", "skill": "xingbu-audit",
             "check_type": "file_contains", "patterns": ["逐项核对"],
             "scenario": "s", "source_event": "test",
             "expected": "含", "author_seat": "libu-li"}]
        self.fx.write_cases(rows)
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(r["new_cases"], ["xingbu-audit:x-new"])

    def test_hash_drift_detected(self):
        self.fx.absorb_all_two_rounds()
        src = self.fx.sources["hubu-ledger"]
        src.write_text(self.fx.bodies["hubu-ledger"] + "\n补一句。\n",
                       encoding="utf-8")
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(r["hash_drift"], ["hubu-ledger"])
        # 文件改了但用例仍全过：退步只因 hash 漂移未吸收
        self.assertEqual(r["skills"]["hubu-ledger"]["passed"], 1)

    def test_zero_cases_not_green_and_absorb_refused(self):
        self.fx.write_cases(self.fx.case_rows[:2])    # hubu 零用例
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(r["skills_without_cases"], ["hubu-ledger"])
        rc, out, _ = self.fx.absorb("xingbu", skills="hubu-ledger")
        self.assertEqual(rc, 1)
        self.assertIn("零语义用例", out["rejected"][0])

    def test_generic_failure_absorb_refused(self):
        src = self.fx.sources["hubu-ledger"]
        src.write_text("---\nname: wrong-name\n---\n\n" + "差异归因。" * 30,
                       encoding="utf-8")
        rc, out, _ = self.fx.absorb("xingbu", skills="hubu-ledger")
        self.assertEqual(rc, 1)
        self.assertIn("通用检查失败", out["rejected"][0])
        self.assertFalse(self.fx.baseline.exists())

    def test_known_failure_absorbed_explicitly(self):
        rows = [dict(c) for c in self.fx.case_rows]
        rows[2]["patterns"] = ["不存在的词"]          # hubu 用例先失败
        self.fx.write_cases(rows)
        # 无明标拒绝且不写基线
        rc, out, _ = self.fx.absorb("xingbu", skills="hubu-ledger",
                                    reason="已知失败吸收留痕")
        self.assertEqual(rc, 1)
        self.assertEqual(out["absorbed"], [])
        self.assertIn("--acknowledge-known-failures", out["rejected"][0])
        self.assertFalse(self.fx.baseline.exists())
        # 审查认明标后吸收留痕
        rc, out, err = self.fx.absorb("xingbu", skills="hubu-ledger",
                                      reason="已知失败吸收留痕", ack=True)
        self.assertEqual(rc, 0)
        self.assertIn("吸收失败", err)
        self.assertIn("h-contains", err)
        base = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        entry = base["skills"]["hubu-ledger"]
        self.assertEqual(entry["absorbed_failures"], ["h-contains"])
        self.assertEqual(entry["absorbed_by"], "xingbu")
        self.assertTrue(entry["acknowledged_known_failures"])
        self.assertEqual(base["fingerprint"],
                         skill_eval.baseline_fingerprint(base))
        r = self.fx.evaluate(["hubu-ledger"])
        self.assertEqual(r["known_failures"], ["hubu-ledger:h-contains"])
        self.assertEqual(r["new_failures"], [])
        self.assertTrue(r["ok"])              # known 不重复拦截 exit
        self.assertFalse(r["all_green"])      # 但非全绿，机器可读
        self.assertEqual(r["skills"]["hubu-ledger"]["conclusion"],
                         "不退步（有已知失败）")
        report = (self.fx.report_dir / "hubu-ledger.md").read_text(
            encoding="utf-8")
        self.assertIn("⚠ **已知失败", report)
        self.assertIn("不得当全绿", report)

    def test_author_reviewer_conflict_rejected(self):
        # 用例 author 全 libu-li；libu-li 吸收 hubu-ledger（owner hubu
        # 不冲突）仍因自写自审拒绝
        rc, out, _ = self.fx.absorb("libu-li", skills="hubu-ledger")
        self.assertEqual(rc, 1)
        self.assertEqual(out["absorbed"], [])
        self.assertIn("自写自审", out["rejected"][0])
        self.assertFalse(self.fx.baseline.exists())
        # 他席吸收后 run 点名作者席、无自审风险
        rc, out, _ = self.fx.absorb("xingbu", skills="hubu-ledger")
        self.assertEqual(rc, 0)
        r = self.fx.evaluate(["hubu-ledger"])
        self.assertEqual(r["skills"]["hubu-ledger"]["author_seats"],
                         ["libu-li"])
        self.assertIsNone(r["skills"]["hubu-ledger"]["self_review_risk"])
        self.assertEqual(r["self_review_risks"], [])

    def test_nonpath_dependency_fails_generic(self):
        rows = []
        for line in self.fx.store.read_text(encoding="utf-8").splitlines():
            ev = json.loads(line)
            if ev["name"] == "hubu-ledger":
                ev["manifest"]["dependencies"] = ["杜撰技能名"]
            rows.append(json.dumps(ev, ensure_ascii=False))
        self.fx.store.write_text("\n".join(rows) + "\n", encoding="utf-8")
        r = self.fx.evaluate(["hubu-ledger"])
        dep = r["skills"]["hubu-ledger"]["generic"]["dependencies_exist"]
        self.assertFalse(dep["pass"])
        self.assertIn("不可判定为路径", dep["detail"])
        self.assertFalse(r["ok"])
        # 通用检查失败 → absorb 拒绝，不把杜撰依赖洗成基线
        rc, out, _ = self.fx.absorb("xingbu", skills="hubu-ledger",
                                    ack=True)
        self.assertEqual(rc, 1)
        self.assertIn("通用检查失败", out["rejected"][0])

    def test_baseline_fingerprint_tamper_and_migrate(self):
        self.fx.absorb_all_two_rounds()
        doc = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        self.assertEqual(doc["fingerprint"],
                         skill_eval.baseline_fingerprint(doc))
        # 手改吸收人 → 指纹不符 fail-closed
        doc["skills"]["hubu-ledger"]["absorbed_by"] = "libu-li"
        self.fx.baseline.write_text(json.dumps(doc, ensure_ascii=False),
                                    encoding="utf-8")
        with self.assertRaises(skill_eval.Reject) as cm:
            self.fx.evaluate()
        self.assertIn("fingerprint 不符", str(cm.exception))
        # 恢复内容、删指纹 → 缺失拦截；migrate 只补指纹恢复
        doc["skills"]["hubu-ledger"]["absorbed_by"] = "xingbu"
        skills_before = skill_eval._canon_sha(doc["skills"])
        del doc["fingerprint"]
        self.fx.baseline.write_text(json.dumps(doc, ensure_ascii=False),
                                    encoding="utf-8")
        with self.assertRaises(skill_eval.Reject) as cm:
            self.fx.evaluate()
        self.assertIn("缺 fingerprint", str(cm.exception))

        # 无审查席/与吸收人同席（xingbu/menxia）迁移拒绝不落盘
        before_bytes = self.fx.baseline.read_bytes()
        for reviewer in (None, "", "xingbu", "menxia", "刑部"):
            with self.assertRaises(skill_eval.Reject):
                self.fx.migrate(reviewer)
        self.assertEqual(self.fx.baseline.read_bytes(), before_bytes)
        rc, out = self.fx.migrate("gongbu")
        self.assertEqual(rc, 0)
        self.assertIn("迁移完成", out)
        after = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        self.assertEqual(skill_eval._canon_sha(after["skills"]),
                         skills_before)
        self.assertEqual(after["updated_at"], doc["updated_at"])
        audit = after["fingerprint_migrations"][-1]
        self.assertEqual(audit["reviewer_seat"], "gongbu")
        self.assertEqual(audit["reason"], "单测迁移")
        self.assertEqual(audit["migration_kind"], "missing_fingerprint")
        self.assertEqual(audit["skills_sha256_before"], skills_before)
        self.assertEqual(after["fingerprint"],
                         skill_eval.baseline_fingerprint(after))
        r = self.fx.evaluate()
        self.assertTrue(r["ok"] and r["all_green"])
        self.assertTrue(r["baseline_fingerprint_ok"])
        # 已有指纹相符再迁：明标无需迁移 exit 0，不追加审计
        rc, out = self.fx.migrate("gongbu")
        self.assertEqual(rc, 0)
        self.assertIn("无需迁移", out)
        again = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        self.assertEqual(len(again["fingerprint_migrations"]), 1)

    def test_dependency_impersonation_probes_fail(self):
        # 刑部审 §2 六探针+平凡/尾随变体+空列表/缺失，全 FAIL 且
        # absorb 拒绝不落基线
        probes = [
            ["并非无外部依赖：依赖杜撰技能x"],
            ["无外部依赖（实际依赖杜撰技能x）"],
            ["无外部依赖性检查的杜撰技能"],
            ["/"], ["./"], ["../"],
            ["~/workspace（杜撰依赖藏括号后）"],
            ["scripts/skill_eval.py 杜撰依赖"],
            [], None,
        ]
        for deps in probes:
            with self.subTest(deps=deps):
                self.fx.set_dependencies("hubu-ledger", deps)
                r = self.fx.evaluate(["hubu-ledger"])
                dep = r["skills"]["hubu-ledger"]["generic"][
                    "dependencies_exist"]
                self.assertFalse(dep["pass"], dep)
                self.assertFalse(r["ok"])
                rc, out, _ = self.fx.absorb(
                    "xingbu", skills="hubu-ledger", ack=True)
                self.assertEqual(rc, 1)
                self.assertIn("通用检查失败", out["rejected"][0])
                self.assertFalse(self.fx.baseline.exists())

    def test_dependency_legit_forms_pass(self):
        legit = [
            ["无外部依赖"],
            ["无外部依赖（单文件技能）"],
            ["scripts/skill_eval.py"],               # 相对按仓库根解析
            ["scripts/skill_eval.py（运行器本体）"],
            [str(self.fx.td / "hubu-ledger" / "references") + "/（细分）"],
        ]
        for deps in legit:
            with self.subTest(deps=deps):
                self.fx.set_dependencies("hubu-ledger", deps)
                r = self.fx.evaluate(["hubu-ledger"])
                dep = r["skills"]["hubu-ledger"]["generic"][
                    "dependencies_exist"]
                self.assertTrue(dep["pass"], dep)

    def test_fingerprint_full_payload_and_wash_probe(self):
        self.fx.absorb_all_two_rounds()
        doc = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        # 手改 updated_at/新增顶层字段 → run 拦截（全 payload）
        for mutate in (
                lambda d: d.update(updated_at="2000-01-01T00:00:00+00:00"),
                lambda d: d.update(extra_top="藏改动")):
            tampered = json.loads(json.dumps(doc))
            mutate(tampered)
            self.fx.baseline.write_text(
                json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(skill_eval.Reject):
                self.fx.evaluate()
            # 指纹不符时 migrate 亦拒绝洗白（他席也不行）
            with self.assertRaises(skill_eval.Reject):
                self.fx.migrate("gongbu")
        # 洗白探针：手改 absorbed_* 后删 fingerprint
        washed = json.loads(json.dumps(doc))
        washed["skills"]["hubu-ledger"]["absorbed_by"] = "hubu"
        washed["skills"]["hubu-ledger"]["absorbed_failures"] = [
            "h-contains"]
        del washed["fingerprint"]
        self.fx.baseline.write_text(
            json.dumps(washed, ensure_ascii=False), encoding="utf-8")
        before = self.fx.baseline.read_bytes()
        with self.assertRaises(skill_eval.Reject):
            self.fx.migrate(None, reason="任意理由")   # 无审查席拒绝
        with self.assertRaises(skill_eval.Reject):
            self.fx.migrate("hubu")                    # 与手改吸收人同席
        with self.assertRaises(skill_eval.Reject):
            self.fx.migrate("menxia")                  # 与另一吸收人同席
        self.assertEqual(self.fx.baseline.read_bytes(), before)
        # 他席迁移：审计落盘且被指纹覆盖，改审计即拦截
        rc, _ = self.fx.migrate("gongbu", reason="他席审查迁移")
        self.assertEqual(rc, 0)
        after = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        self.assertEqual(after["fingerprint_migrations"][-1]
                         ["reviewer_seat"], "gongbu")
        self.assertEqual(after["fingerprint"],
                         skill_eval.baseline_fingerprint(after))
        after["fingerprint_migrations"][-1]["reason"] = "改审计"
        self.fx.baseline.write_text(
            json.dumps(after, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(skill_eval.Reject):
            self.fx.evaluate()

    def test_legacy_payload_migrate_upgrades(self):
        self.fx.absorb_all_two_rounds()
        doc = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        doc.pop("fingerprint_migrations", None)
        doc["fingerprint"] = skill_eval._legacy_baseline_fingerprint(doc)
        self.fx.baseline.write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(skill_eval.Reject):
            self.fx.evaluate()          # 旧 payload 指纹新口径不符拦截
        skills_before = skill_eval._canon_sha(doc["skills"])
        rc, _ = self.fx.migrate("gongbu", reason="旧 payload 升级")
        self.assertEqual(rc, 0)
        after = json.loads(self.fx.baseline.read_text(encoding="utf-8"))
        self.assertEqual(after["fingerprint_migrations"][-1]
                         ["migration_kind"], "legacy_payload")
        self.assertEqual(skill_eval._canon_sha(after["skills"]),
                         skills_before)
        self.assertTrue(self.fx.evaluate()["all_green"])

    def test_missing_cases_file_not_green(self):
        self.fx.cases.unlink()
        r = self.fx.evaluate()
        self.assertTrue(r["cases_missing"])
        self.assertFalse(r["ok"])
        self.assertEqual(sorted(r["skills_without_cases"]),
                         ["hubu-ledger", "xingbu-audit"])

    def test_invalid_case_listed_not_crash(self):
        with open(self.fx.cases, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "bad", "skill": "nope"}) + "\n")
            fh.write("{not json\n")
        r = self.fx.evaluate()
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["invalid_cases"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
