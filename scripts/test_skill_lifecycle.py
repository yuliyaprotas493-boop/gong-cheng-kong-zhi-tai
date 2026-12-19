#!/usr/bin/env python3
"""skill_lifecycle 单测：manifest 校验/状态流转/哈希对账/store 历史不删。

跑：python3 scripts/test_skill_lifecycle.py（unittest，隔离临时 store，
不碰 backend/data/learning/skills.jsonl 真账本）。
"""
import concurrent.futures
import hashlib
import os
import shutil
import stat
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import skill_lifecycle as sl  # noqa: E402

CONTENT = b"skill body v1\n"
HASH = hashlib.sha256(CONTENT).hexdigest()


def manifest(**over):
    m = {"name": "demo-skill", "version": "1.0.0", "status": "候选",
         "owner_seat": "gongbu-1", "source": "自研",
         "content_hash": HASH, "permissions": ["读仓库文件"],
         "dependencies": [], "eval_pointer": "backend/data/learning/eval_cases.jsonl",
         "rollback_point": "0.9.0 内部镜像", "last_verified": "2026-12-19 单测"}
    m.update(over)
    return m


class ManifestValidate(unittest.TestCase):
    def test_ok_and_alias_normalized(self):
        m = sl.validate_manifest(manifest(status="candidate",
                                          content_hash="sha256:" + HASH.upper()))
        self.assertEqual(m["status"], "候选")
        self.assertEqual(m["content_hash"], HASH)

    def test_missing_and_empty_fields_named(self):
        for bad in ({k: v for k, v in manifest().items() if k != "source"},
                    manifest(source="  "), manifest(eval_pointer="")):
            with self.assertRaises(sl.Reject):
                sl.validate_manifest(bad)

    def test_bad_version_status_hash(self):
        for over in ({"version": "1.0"}, {"version": "v1.0.0"},
                     {"status": "已上线"}, {"content_hash": "abc"},
                     {"name": "a/b"}, {"permissions": "读文件"},
                     {"last_verified": "昨天"}):
            with self.assertRaises(sl.Reject, msg=str(over)):
                sl.validate_manifest(manifest(**over))

    def test_owner_seat_normalized_and_fake_rejected(self):
        # 工部=gongbu 组、工部一=gongbu-1 同表归一；杜撰席拒
        self.assertEqual(sl.validate_manifest(
            manifest(owner_seat="工部"))["owner_seat"], "gongbu")
        self.assertEqual(sl.validate_manifest(
            manifest(owner_seat="工部一"))["owner_seat"], "gongbu-1")
        with self.assertRaises(sl.Reject):
            sl.validate_manifest(manifest(owner_seat="杜撰席"))

    def test_formal_needs_rollback(self):
        with self.assertRaises(sl.Reject):
            sl.validate_manifest(manifest(status="正式", rollback_point="无"))


class CliFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.store = d / "skills.jsonl"
        self.content = d / "SKILL.md"
        self.content.write_bytes(CONTENT)
        self.manifest = d / "manifest.json"
        self.review = d / "review-receipt.md"
        self.review.write_text("刑部独立审通过\n", encoding="utf-8")
        self.eval_file = d / "eval-result.md"
        self.eval_file.write_text("评测全过无退步\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv, cwd=None, store=None):
        return subprocess.run(
            [sys.executable, str(HERE / "skill_lifecycle.py"),
             "--store", str(store or self.store), *argv],
            capture_output=True, text=True, cwd=cwd)

    def write_manifest(self, **over):
        self.manifest.write_text(json.dumps(manifest(**over),
                                            ensure_ascii=False),
                                 encoding="utf-8")
        return str(self.manifest)

    def register(self, **over):
        return self.run_cli("register", "--manifest",
                            self.write_manifest(**over),
                            "--content", str(self.content))

    # 门槛定版 reason 全数值点（加速学习21 note 校验口径）
    def threshold_reason(self):
        return ("转正式门槛定版（定版≠达标）：每项≥3条真实记录且3个不同事件"
                "（证据互不相同）；≥2个日期（Asia/Shanghai自然日）；"
                "≥2种语义不同场景；near-miss全声明——未处置上限0、"
                "已处置上限2且处置后再积≥1条无复发、隐瞒清零重积；"
                "评测全量不退步；逐条人工核证据，校验器条数只作格式前置"
                f"不作转正式证据。依据：{self.review.name}。")

    def add_note(self, **over):
        kw = {"--name": "demo-skill", "--kind": "promotion-threshold",
              "--reason": self.threshold_reason(),
              "--evidence": str(self.review), "--reviewer": "xingbu"}
        kw.update(over)
        argv = ["note"]
        for k, v in kw.items():
            if v is not None:
                argv += [k, v]
        return self.run_cli(*argv)

    def test_register_hash_mismatch_rejected_no_write(self):
        self.content.write_bytes(b"tampered\n")
        r = self.register()
        self.assertEqual(r.returncode, 1)
        self.assertIn("哈希对账不符", r.stderr)
        self.assertFalse(self.store.exists())

    def test_register_formal_directly_rejected(self):
        r = self.register(status="正式")
        self.assertEqual(r.returncode, 1)
        self.assertIn("只许以候选/试用入册", r.stderr)

    def test_full_lifecycle_and_history_append_only(self):
        self.assertEqual(self.register().returncode, 0)
        # 重复同名同版、版本不递增均拒
        self.assertEqual(self.register().returncode, 1)
        self.assertEqual(self.register(version="0.9.0").returncode, 1)
        # 跳级 候选→正式 拒
        r = self.run_cli("transition", "--name", "demo-skill", "--to", "正式",
                         "--reviewer", "xingbu", "--review-evidence", str(self.review),
                         "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 1)
        self.assertIn("非法流转", r.stderr)
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "试用").returncode, 0)
        # 转正式缺证据 / 自审 均拒
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式").returncode, 1)
        r = self.run_cli("transition", "--name", "demo-skill", "--to", "正式",
                         "--reviewer", "gongbu-1", "--review-evidence", str(self.review),
                         "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 1)
        self.assertIn("自审", r.stderr)
        # 转正式无门槛 note 拒（加速学习21 前置），落 note 后才放行
        r = self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式",
            "--reviewer", "xingbu", "--review-evidence", str(self.review),
            "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 1)
        self.assertIn("缺门槛 note", r.stderr)
        self.assertEqual(self.add_note().returncode, 0)
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式",
            "--reviewer", "xingbu", "--review-evidence", str(self.review),
            "--eval-no-regression", str(self.eval_file)).returncode, 0)
        for to in ("观察", "归档"):
            self.assertEqual(self.run_cli(
                "transition", "--name", "demo-skill", "--to", to).returncode, 0)
        # 归档恢复须重审
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "候选").returncode, 1)
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "候选",
            "--reviewer", "xingbu", "--review-evidence", str(self.review)).returncode, 0)
        # 历史只追加：7 条事件（1 登记 + 1 note + 5 流转），旧行不删
        lines = self.store.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 7)
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t候选", r.stdout)
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0)
        self.assertIn("store 校验通过", r.stdout)

    def test_check_manifest_and_corrupt_store(self):
        r = self.run_cli("check", "--manifest", self.write_manifest(),
                         "--content", str(self.content))
        self.assertEqual(r.returncode, 0)
        self.assertIn("哈希对账一致", r.stdout)
        self.assertEqual(self.register().returncode, 0)
        with open(self.store, "a", encoding="utf-8") as fh:
            fh.write("not json\n")
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("第 2 行", r.stderr)


    # ---- 刑部审加速学习6 返工探针例（改法1-3+锁）----
    def to_trial(self, **over):
        self.assertEqual(self.register(**over).returncode, 0)
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "试用").returncode, 0)

    def to_formal(self):
        self.to_trial()
        self.assertEqual(self.add_note().returncode, 0)
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式",
            "--reviewer", "刑部", "--review-evidence", str(self.review),
            "--eval-no-regression", str(self.eval_file)).returncode, 0)

    def store_lines(self):
        return self.store.read_text(encoding="utf-8").splitlines()

    def rel_evidence(self, path):
        # 账本规范形式：相对 ROOT（加速学习22 起手写合法行亦须此形式，
        # 绝对形式属 legacy，check 明标拒绝、走迁移命令）
        import os
        return os.path.relpath(Path(path).resolve(), sl.ROOT)

    def bound_hash(self, path):
        # 加速学习23：合法手写行须带证据字节真哈希（内容驱动，
        # 不写死常量）；无哈希旧格式另有专例断言计数拒绝
        return "sha256:" + hashlib.sha256(
            Path(path).read_bytes()).hexdigest()

    def append_hand(self, event):
        with open(self.store, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")

    def test_alias_self_review_and_fake_evidence_rejected(self):
        # 探针原样：归属 gongbu-1，审查人填「工部」别名自审拒
        self.to_trial()
        before = self.store_lines()
        for reviewer in ("工部", "gongbu", "工部一", "gongbu-1"):
            r = self.run_cli(
                "transition", "--name", "demo-skill", "--to", "正式",
                "--reviewer", reviewer,
                "--review-evidence", str(self.review),
                "--eval-no-regression", str(self.eval_file))
            self.assertEqual(r.returncode, 1, reviewer)
            self.assertIn("自审", r.stderr)
        # 杜撰审查席拒
        r = self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式",
            "--reviewer", "杜撰席", "--review-evidence", str(self.review),
            "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 1)
        self.assertIn("不是登记席位", r.stderr)
        # 假证据文件 / 口头评测声明拒
        for review_ev, eval_ev in (
                ("不存在的回执.md", str(self.eval_file)),
                (str(self.review), "评测口头全过"),
                (str(self.review), "不存在的评测.md")):
            r = self.run_cli(
                "transition", "--name", "demo-skill", "--to", "正式",
                "--reviewer", "xingbu", "--review-evidence", review_ev,
                "--eval-no-regression", eval_ev)
            self.assertEqual(r.returncode, 1, (review_ev, eval_ev))
            self.assertIn("证据文件不存在", r.stderr)
        self.assertEqual(self.store_lines(), before)  # 全拒且不落盘
        # 真证据 + 他席中文别名 + 门槛 note 可过，账本存归一 id
        self.assertEqual(self.add_note().returncode, 0)
        r = self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式",
            "--reviewer", "刑部", "--review-evidence", str(self.review),
            "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 0, r.stderr)
        ev = json.loads(self.store_lines()[-1])
        self.assertEqual(ev["reviewer"], "xingbu")

    def test_check_replay_rejects_hand_edited_formal(self):
        # 手改账本追加无证据/别名自审/假证据转正式，check 重放点名行号拒
        cases = [
            ({"reviewer": "", "review_evidence": "",
              "eval_no_regression": ""}, "缺独立审证据"),
            ({"reviewer": "工部", "review_evidence": str(self.review),
              "eval_no_regression": str(self.eval_file)}, "自审"),
            ({"reviewer": "xingbu", "review_evidence": "不存在的回执.md",
              "eval_no_regression": str(self.eval_file)}, "证据文件不存在"),
            ({"reviewer": "xingbu", "review_evidence": str(self.review),
              "eval_no_regression": "不存在的评测.md"}, "证据文件不存在"),
            ({"reviewer": "杜撰席", "review_evidence": str(self.review),
              "eval_no_regression": str(self.eval_file)}, "不是登记席位"),
        ]
        for fields, needle in cases:
            if self.store.exists():
                self.store.unlink()
            self.to_trial()
            self.append_hand({"schema": sl.SCHEMA, "event": "transition",
                              "ts": "2026-12-19T00:00:00Z",
                              "name": "demo-skill", "from": "试用",
                              "to": "正式", **fields})
            r = self.run_cli("check")
            self.assertEqual(r.returncode, 1, fields)
            self.assertIn("第 3 行", r.stderr)
            self.assertIn(needle, r.stderr)

    def test_formal_upgrade_register_rejected_not_swallowed(self):
        self.to_formal()
        before = self.store_lines()
        r = self.register(version="2.0.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("正式态升版登记拒绝", r.stderr)
        self.assertIn("1.0.0", r.stderr)
        self.assertEqual(self.store_lines(), before)
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t正式", r.stdout)  # 正式版未被吞
        # 观察态同样拒；走完观察→归档后才可登记新版候选
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "观察").returncode, 0)
        r = self.register(version="2.0.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("观察态升版登记拒绝", r.stderr)
        self.assertEqual(self.run_cli(
            "transition", "--name", "demo-skill", "--to", "归档").returncode, 0)
        self.assertEqual(self.register(version="2.0.0").returncode, 0)
        r = self.run_cli("list")
        self.assertIn("demo-skill\t2.0.0\t候选", r.stdout)
        self.assertEqual(self.run_cli("check").returncode, 0)

    def test_check_replay_rejects_hand_register_swallow_and_formal(self):
        self.to_formal()
        self.append_hand({"schema": sl.SCHEMA, "event": "register",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "manifest": manifest(version="2.0.0")})
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("吞正式版", r.stderr)
        # 手改以正式入册同样在重放拒
        self.store.unlink()
        self.append_hand({"schema": sl.SCHEMA, "event": "register",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "manifest": manifest(status="正式")})
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("登记状态不合法", r.stderr)

    def test_concurrent_register_and_transition_single_winner(self):
        # 查写同锁：并发同名登记/同流转恰一个成功，账本重放无误
        self.write_manifest()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            rs = list(ex.map(lambda _: self.run_cli(
                "register", "--manifest", str(self.manifest),
                "--content", str(self.content)), range(8)))
        self.assertEqual([r.returncode for r in rs].count(0), 1, rs)
        self.assertEqual(len(self.store_lines()), 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            rs = list(ex.map(lambda _: self.run_cli(
                "transition", "--name", "demo-skill", "--to", "试用"),
                range(8)))
        self.assertEqual([r.returncode for r in rs].count(0), 1, rs)
        self.assertEqual(len(self.store_lines()), 2)
        self.assertEqual(self.run_cli("check").returncode, 0)

    # ---- 加速学习7返工：纠正流转 正式→试用（刑部封驳改法①）----
    def test_correction_formal_to_trial_legal_append_only(self):
        self.to_formal()
        before = self.store_lines()
        r = self.run_cli(
            "transition", "--name", "demo-skill", "--to", "试用",
            "--reviewer", "xingbu", "--review-evidence", str(self.review),
            "--reason", f"证据口径纠正：评测证据不够格，依审稿 {self.review.name} 降试用")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.store_lines()
        self.assertEqual(lines[:len(before)], before)  # append-only 旧行逐字保留
        self.assertEqual(len(lines), len(before) + 1)
        ev = json.loads(lines[-1])
        self.assertEqual((ev["from"], ev["to"]), ("正式", "试用"))
        self.assertEqual(ev["reviewer"], "xingbu")
        self.assertTrue(ev["correction"])
        self.assertIn(self.review.name, ev["reason"])
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t试用", r.stdout)
        self.assertEqual(self.run_cli("check").returncode, 0)  # check 重放认纠正流转

    def test_correction_requires_reviewer_reason_citing_review(self):
        self.to_formal()
        before = self.store_lines()
        cases = [
            # 无审查席/无审稿
            (["--reason", f"依 {self.review.name} 纠正"], "缺独立审证据"),
            (["--reviewer", "xingbu", "--reason", f"依 {self.review.name} 纠正"],
             "缺独立审证据"),
            # 自审（别名同席）
            (["--reviewer", "工部", "--review-evidence", str(self.review),
              "--reason", f"依 {self.review.name} 纠正"], "自审"),
            (["--reviewer", "gongbu-1", "--review-evidence", str(self.review),
              "--reason", f"依 {self.review.name} 纠正"], "自审"),
            # reason 缺失 / 未引审稿
            (["--reviewer", "xingbu", "--review-evidence", str(self.review)],
             "缺 reason"),
            (["--reviewer", "xingbu", "--review-evidence", str(self.review),
              "--reason", "证据不够格降一下"], "未引用审稿"),
            # 假审稿文件
            (["--reviewer", "xingbu", "--review-evidence", "不存在的审稿.md",
              "--reason", "依 不存在的审稿.md 纠正"], "证据文件不存在"),
        ]
        for extra, needle in cases:
            r = self.run_cli("transition", "--name", "demo-skill",
                             "--to", "试用", *extra)
            self.assertEqual(r.returncode, 1, extra)
            self.assertIn(needle, r.stderr, extra)
        self.assertEqual(self.store_lines(), before)  # 全拒不落盘
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t正式", r.stdout)

    def test_check_replay_correction_hand_edited(self):
        # 手改账本纠正流转：合法（他席+引审稿）重放过；缺证据/自审/无 reason 点名拒
        base = {"schema": sl.SCHEMA, "event": "transition",
                "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                "from": "正式", "to": "试用", "correction": True}
        good = {**base, "reviewer": "xingbu",
                "review_evidence": self.rel_evidence(self.review),
                "review_evidence_sha256": self.bound_hash(self.review),
                "reason": f"依审稿 {self.review.name} 证据口径纠正"}
        bad_cases = [
            ({**base, "reason": f"依 {self.review.name}"}, "缺独立审证据"),
            ({**base, "reviewer": "工部", "review_evidence": str(self.review),
              "reason": f"依 {self.review.name}"}, "自审"),
            ({**base, "reviewer": "xingbu",
              "review_evidence": str(self.review)}, "缺 reason"),
            ({**base, "reviewer": "xingbu",
              "review_evidence": str(self.review),
              "reason": "降试用"}, "未引用审稿"),
        ]
        for ev, needle in bad_cases:
            if self.store.exists():
                self.store.unlink()
            self.to_formal()
            self.append_hand(ev)
            r = self.run_cli("check")
            self.assertEqual(r.returncode, 1, ev)
            self.assertIn("第 5 行", r.stderr)  # 登记/试用/note/正式/手改
            self.assertIn(needle, r.stderr)
        if self.store.exists():
            self.store.unlink()
        self.to_formal()
        self.append_hand(good)
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t试用", r.stdout)

    # ---- 加速学习21：门槛 note 落账本 + 转正式前置 ----
    def test_note_legal_no_state_change_and_visible(self):
        self.to_trial()
        before = self.store_lines()
        r = self.run_cli("list", "--json")
        self.assertFalse(json.loads(r.stdout)[0]["promotion_threshold_note"])
        r = self.add_note()
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.store_lines()
        self.assertEqual(lines[:len(before)], before)  # append-only
        self.assertEqual(len(lines), len(before) + 1)
        ev = json.loads(lines[-1])
        self.assertEqual(ev["event"], "note")
        self.assertEqual(ev["kind"], "promotion-threshold")
        self.assertEqual(ev["reviewer"], "xingbu")
        self.assertEqual(ev["skill_version"], "1.0.0")
        # 状态/版本/哈希不变，list/check 明标门槛 note 有
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t试用", r.stdout)
        self.assertIn("门槛note=有(1条)", r.stdout)
        r = self.run_cli("list", "--json")
        item = json.loads(r.stdout)[0]
        self.assertTrue(item["promotion_threshold_note"])
        self.assertEqual(item["promotion_threshold_notes"], 1)
        self.assertEqual(item["content_hash"], HASH)
        self.assertEqual(len(item["notes"]), 1)
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("门槛note=有(1条)", r.stdout)

    def test_note_rejections_no_write(self):
        self.to_trial()
        self.assertEqual(self.add_note().returncode, 0)
        before = self.store_lines()
        cases = [
            ({}, "note 重复"),  # 同 kind+evidence+reason 防刷
            ({"--reason": self.threshold_reason().replace(
                "≥2种语义不同场景；", "")}, "门槛数值点缺项"),
            ({"--reason": "门槛见 review-receipt.md"}, "门槛数值点缺项"),
            ({"--reviewer": "gongbu-1"}, "自审"),
            ({"--reviewer": "工部"}, "自审"),  # 别名同席
            ({"--reviewer": None}, "缺 reviewer"),
            ({"--evidence": "不存在的审稿.md"}, "证据文件不存在"),
            ({"--evidence": None}, "evidence 为空"),
            ({"--kind": "free-note"}, "kind 不合法"),
            ({"--kind": None}, "kind 不合法"),
            ({"--name": "nope-skill"}, "未登记技能"),
            ({"--reason": self.threshold_reason().replace(
                "review-receipt.md", "别的审稿.md")}, "未引用证据文件"),
        ]
        for over, needle in cases:
            # 重复例用原 reason，其余改 reason 者已与已落 note 不同
            r = self.add_note(**over)
            self.assertEqual(r.returncode, 1, over)
            self.assertIn(needle, r.stderr, over)
        self.assertEqual(self.store_lines(), before)  # 全拒不落盘

    def test_check_replay_hand_edited_note_rejected(self):
        # 手改账本塞 note：无证据/自审/缺数值点/重复/未登记点名行号拒
        base = {"schema": sl.SCHEMA, "event": "note",
                "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                "kind": "promotion-threshold",
                "reason": self.threshold_reason(),
                "evidence": str(self.review), "reviewer": "xingbu"}
        cases = [
            ({**base, "evidence": "不存在的审稿.md"}, "证据文件不存在"),
            ({**base, "evidence": ""}, "evidence 为空"),
            ({**base, "reviewer": "工部"}, "自审"),
            ({**base, "reason": f"门槛见 {self.review.name}"},
             "门槛数值点缺项"),
            ({**base, "kind": "free-note"}, "kind 不合法"),
            ({**base, "name": "nope-skill"}, "note 未登记技能"),
        ]
        for ev, needle in cases:
            if self.store.exists():
                self.store.unlink()
            self.to_trial()
            self.append_hand(ev)
            r = self.run_cli("check")
            self.assertEqual(r.returncode, 1, ev)
            self.assertIn("第 3 行", r.stderr)
            self.assertIn(needle, r.stderr)
        # 合法手写 note（相对规范形式）重放过；再塞同 kind+evidence+reason 重复拒
        if self.store.exists():
            self.store.unlink()
        self.to_trial()
        base = {**base, "evidence": self.rel_evidence(self.review),
                "evidence_sha256": self.bound_hash(self.review)}
        self.append_hand(base)
        self.assertEqual(self.run_cli("check").returncode, 0)
        self.append_hand(base)
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("第 4 行", r.stderr)
        self.assertIn("note 重复", r.stderr)

    def test_replay_grandfather_formal_without_note(self):
        # 祖父条款：历史已正式无 note，replay/check 不追溯拒绝；
        # 无 note 不许新转正式只焊 cmd_transition（见全生命周期例）
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "transition",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "from": "试用", "to": "正式", "reviewer": "xingbu",
                          "review_evidence": self.rel_evidence(self.review),
                          "review_evidence_sha256":
                              self.bound_hash(self.review),
                          "eval_no_regression": self.rel_evidence(
                              self.eval_file),
                          "eval_no_regression_sha256":
                              self.bound_hash(self.eval_file)})
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("门槛note=无(0条)", r.stdout)
        r = self.run_cli("list")
        self.assertIn("demo-skill\t1.0.0\t正式", r.stdout)

    # ---- 加速学习22：证据相对路径/legacy迁移/逃逸拒 ----
    def test_evidence_stored_relative_outside_repo(self):
        # 仓外证据（临时目录）新写入存 ../ 相对段，不存本机绝对路径；
        # transition 的 review/eval 同口径；replay/check 按 ROOT 基准解析
        self.to_trial()
        self.assertEqual(self.add_note().returncode, 0)
        ev = json.loads(self.store_lines()[-1])
        self.assertTrue(ev["evidence"].startswith("../"), ev["evidence"])
        self.assertFalse(ev["evidence"].startswith("/"))
        r = self.run_cli(
            "transition", "--name", "demo-skill", "--to", "正式",
            "--reviewer", "xingbu", "--review-evidence", str(self.review),
            "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 0, r.stderr)
        ev = json.loads(self.store_lines()[-1])
        for f in ("review_evidence", "eval_no_regression"):
            self.assertTrue(ev[f].startswith("../"), (f, ev[f]))
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("legacy绝对0条", r.stdout)

    def test_evidence_moved_away_replay_rejected(self):
        self.to_trial()
        self.assertEqual(self.add_note().returncode, 0)
        self.review.rename(self.review.with_name("moved-away.md"))
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("第 3 行", r.stderr)
        self.assertIn("证据文件不存在", r.stderr)

    def test_duplicate_note_absolute_vs_relative_same_evidence(self):
        # 已落相对形式后，绝对/相对两种输入再落同 note 都按重复拒
        import os
        self.to_trial()
        self.assertEqual(self.add_note().returncode, 0)
        before = self.store_lines()
        rel = os.path.relpath(self.review.resolve(), sl.ROOT)
        for form in (str(self.review), rel):
            r = self.add_note(**{"--evidence": form})
            self.assertEqual(r.returncode, 1, form)
            self.assertIn("note 重复", r.stderr)
        self.assertEqual(self.store_lines(), before)
        # 存量 legacy 绝对形式已落时，相对形式输入同样按同一证据重复拒
        self.store.unlink()
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": str(self.review), "reviewer": "xingbu"})
        r = self.add_note(**{"--evidence": rel})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("note 重复", r.stderr)

    def test_migrate_legacy_absolute_paths(self):
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": str(self.review), "reviewer": "xingbu"})
        before = self.store_lines()
        # check 明标 legacy 计数并拒绝（replay 兼容读，list 仍可读）
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("legacy绝对1条", r.stdout)
        self.assertIn("migrate-evidence-paths", r.stderr)
        self.assertEqual(self.run_cli("list").returncode, 0)
        # dry-run 不写不备份
        r = self.run_cli("migrate-evidence-paths", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 个路径字段", r.stdout)
        self.assertEqual(self.store_lines(), before)
        self.assertEqual(list(self.store.parent.glob("skills.jsonl.bak-*")),
                         [])
        # 真迁移：备份原行、只改 evidence 表示、判定字段不变、check 过
        r = self.run_cli("migrate-evidence-paths")
        self.assertEqual(r.returncode, 0, r.stderr)
        backups = list(self.store.parent.glob("skills.jsonl.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8").splitlines(),
                         before)
        after = self.store_lines()
        self.assertEqual(len(after), len(before))
        self.assertEqual(after[:2], before[:2])  # 未改行逐字保留
        old_ev, new_ev = json.loads(before[-1]), json.loads(after[-1])
        self.assertTrue(new_ev["evidence"].startswith("../"))
        for k, v in old_ev.items():
            if k != "evidence":
                self.assertEqual(new_ev[k], v, k)
        # 路径迁完哈希仍未绑定（加速学习23）：check 明标无哈希
        # 旧条目1条仍拒不造绿，哈希迁移回填后才过
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("legacy绝对0条", r.stdout)
        self.assertIn("无哈希旧条目1条", r.stdout)
        self.assertEqual(
            self.run_cli("migrate-evidence-hashes").returncode, 0)
        after = self.store_lines()
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("legacy绝对0条", r.stdout)
        self.assertIn("已绑定1条", r.stdout)
        # 幂等：再迁移无变化、不新增备份
        r = self.run_cli("migrate-evidence-paths")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("无需迁移", r.stdout)
        self.assertEqual(self.store_lines(), after)
        self.assertEqual(len(list(self.store.parent.glob(
            "skills.jsonl.bak-*"))), 2)  # 路径+哈希各一份0600备份

    def test_migrate_refuses_missing_evidence_no_write(self):
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": str(self.review.with_name("gone.md")),
                          "reviewer": "xingbu"})
        before = self.store_lines()
        r = self.run_cli("migrate-evidence-paths")
        self.assertEqual(r.returncode, 1)
        self.assertIn("证据文件不存在", r.stderr)
        self.assertEqual(self.store_lines(), before)
        self.assertEqual(list(self.store.parent.glob("skills.jsonl.bak-*")),
                         [])

    def test_evidence_traversal_and_symlink_escape_rejected(self):
        self.to_trial()
        before = self.store_lines()
        # 穿越到系统目录 / 绝对系统路径：已存在文件也不许冒充证据
        for form in ("/etc/passwd", "../../../../etc/passwd"):
            r = self.add_note(**{"--evidence": form})
            self.assertEqual(r.returncode, 1, form)
            self.assertIn("证据位置不合理", r.stderr)
        # 符号链接逃逸：仓外临时目录内链接指向系统文件同样拒
        link = Path(self.tmp.name) / "escape-link.md"
        link.symlink_to("/etc/passwd")
        r = self.add_note(**{"--evidence": str(link)})
        self.assertEqual(r.returncode, 1)
        self.assertIn("证据位置不合理", r.stderr)
        self.assertEqual(self.store_lines(), before)  # 全拒不落盘
        # 手改账本塞穿越证据，replay 点名行号拒
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": "../../../../etc/passwd",
                          "reviewer": "xingbu"})
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("第 3 行", r.stderr)
        self.assertIn("证据位置不合理", r.stderr)

    # ---- 加速学习22返工：刑部4条件变异 ----
    def test_stored_relative_not_hijacked_by_cwd_cli_echoes(self):
        # 条件1：已存相对证据在 ROOT 位置不存在时，cwd 同名伪造文件
        # 不得劫持 replay/check；CLI 裸名新输入仍可用且回显规范路径
        self.to_trial()
        stored = "../onlyhere22-rework/evidence.md"
        self.assertFalse((sl.ROOT / stored).exists())
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason().replace(
                              self.review.name, "evidence.md"),
                          "evidence": stored, "reviewer": "xingbu"})
        fake = Path(self.tmp.name) / "fake-cwd" / "onlyhere22-rework"
        fake.mkdir(parents=True)
        (fake / "evidence.md").write_text("伪造审稿\n", encoding="utf-8")
        for cmd in ("check", "list"):
            r = self.run_cli(cmd, cwd=str(fake.parent))
            self.assertEqual(r.returncode, 1, (cmd, r.stdout, r.stderr))
            self.assertIn("只按仓库 ROOT 解析", r.stderr)
        # CLI 新输入：裸名在 cwd 命中可用，成功输出回显规范相对路径
        self.store.unlink()
        self.to_trial()
        bare = Path(self.tmp.name) / "bare-review.md"
        bare.write_text("真审稿\n", encoding="utf-8")
        r = self.run_cli(
            "note", "--name", "demo-skill", "--kind", "promotion-threshold",
            "--reason", self.threshold_reason().replace(
                self.review.name, "bare-review.md"),
            "--evidence", "bare-review.md", "--reviewer", "xingbu",
            cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        canonical = self.rel_evidence(bare)
        self.assertIn(f"evidence={canonical}", r.stdout)
        ev = json.loads(self.store_lines()[-1])
        self.assertEqual(ev["evidence"], canonical)

    def test_production_store_rejects_temp_and_sensitive(self):
        # 条件2：生产口径（store 在 ROOT 内）拒临时目录/敏感隐藏目录
        # 证据；隔离口径许临时证据但敏感目录任何口径均拒；符号链接
        # store 指向 ROOT 内仍生产口径，参数绕不过
        # 干净克隆无 backend/data/learning（运行态目录不入仓）：
        # 先建父目录再 mkdtemp；finally 只删本测试临时子目录，
        # 不删既有生产目录内容。
        learning_dir = sl.ROOT / "backend" / "data" / "learning"
        learning_dir.mkdir(parents=True, exist_ok=True)
        prod_dir = Path(tempfile.mkdtemp(
            prefix="learn22-rework-test-",
            dir=str(learning_dir)))
        try:
            prod_store = prod_dir / "skills.jsonl"
            self.assertTrue(sl.is_production_store(prod_store))
            self.assertFalse(sl.is_production_store(self.store))
            r = self.run_cli("register", "--manifest",
                             self.write_manifest(),
                             "--content", str(self.content),
                             store=prod_store)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.run_cli(
                "transition", "--name", "demo-skill", "--to", "试用",
                store=prod_store).returncode, 0)
            before = prod_store.read_text(encoding="utf-8").splitlines()
            # 临时目录证据写生产口径拒（隔离口径同证据可过，见既有例）
            r = self.run_cli(
                "note", "--name", "demo-skill",
                "--kind", "promotion-threshold",
                "--reason", self.threshold_reason(),
                "--evidence", str(self.review), "--reviewer", "xingbu",
                store=prod_store)
            self.assertEqual(r.returncode, 1)
            self.assertIn("生产证据不得落系统临时目录", r.stderr)
            # 敏感隐藏目录段证据拒（造假 .ssh 段，不碰真家目录私钥）
            ssh_dir = Path(self.tmp.name) / ".ssh"
            ssh_dir.mkdir()
            fake_key = ssh_dir / "id_fake"
            fake_key.write_text("not a real key\n", encoding="utf-8")
            for store in (prod_store, self.store):
                if store == self.store:
                    self.to_trial()
                r = self.run_cli(
                    "note", "--name", "demo-skill",
                    "--kind", "promotion-threshold",
                    "--reason", self.threshold_reason().replace(
                        self.review.name, "id_fake"),
                    "--evidence", str(fake_key), "--reviewer", "xingbu",
                    store=store)
                self.assertEqual(r.returncode, 1, store)
                self.assertIn("敏感隐藏目录", r.stderr)
            self.assertEqual(
                prod_store.read_text(encoding="utf-8").splitlines(), before)
            # 符号链接 store 指向生产口径文件：仍按生产口径拒临时证据
            link = Path(self.tmp.name) / "link-store.jsonl"
            link.symlink_to(prod_store)
            self.assertTrue(sl.is_production_store(link))
            r = self.run_cli(
                "note", "--name", "demo-skill",
                "--kind", "promotion-threshold",
                "--reason", self.threshold_reason(),
                "--evidence", str(self.review), "--reviewer", "xingbu",
                store=link)
            self.assertEqual(r.returncode, 1)
            self.assertIn("生产证据不得落系统临时目录", r.stderr)
            # 生产口径仓内证据可过且回显规范路径
            in_repo = sl.ROOT / "更新记录.md"
            r = self.run_cli(
                "note", "--name", "demo-skill",
                "--kind", "promotion-threshold",
                "--reason", self.threshold_reason().replace(
                    self.review.name, "更新记录.md"),
                "--evidence", str(in_repo), "--reviewer", "xingbu",
                store=prod_store)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("evidence=更新记录.md", r.stdout)
            self.assertEqual(self.run_cli(
                "check", store=prod_store).returncode, 0)
        finally:
            shutil.rmtree(prod_dir, ignore_errors=True)

    def test_register_home_abs_rejected_eval_pointer_migrated(self):
        # 条件3：register 自由文本含家目录绝对路径拒；存量
        # eval_pointer/source 内嵌家目录路径程序迁移相对化、其余不变
        home = str(Path.home())
        for field in ("eval_pointer", "source", "rollback_point"):
            with self.assertRaises(sl.Reject, msg=field):
                sl.validate_manifest(manifest(
                    **{field: f"{home}/workspace/x.md（说明）"}))
        r = self.register(eval_pointer=f"{home}/workspace/x.md（说明）")
        self.assertEqual(r.returncode, 1)
        self.assertIn("含家目录绝对路径", r.stderr)
        self.assertFalse(self.store.exists())
        # 存量手写行（迁移前形态）：check 明标残余拒、list 可读
        legacy = manifest(
            eval_pointer=f"{home}/some-evidence.md（落席说明）",
            source=f"自研，见 {home}/src-dir（仓外）")
        self.append_hand({"schema": sl.SCHEMA, "event": "register",
                          "ts": "2026-12-19T00:00:00Z",
                          "name": "demo-skill", "manifest": legacy})
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("全字段家目录绝对残余2处", r.stdout)
        self.assertEqual(self.run_cli("list").returncode, 0)
        r = self.run_cli("migrate-evidence-paths", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 个路径字段", r.stdout)
        self.assertIn(home, self.store.read_text(encoding="utf-8"))
        r = self.run_cli("migrate-evidence-paths")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.store.read_text(encoding="utf-8")
        self.assertNotIn(home, text)  # 全字段绝对残余清零
        man = json.loads(text.splitlines()[-1])["manifest"]
        self.assertTrue(man["eval_pointer"].endswith(
            "some-evidence.md（落席说明）"), man["eval_pointer"])
        self.assertFalse(man["eval_pointer"].startswith("/"))
        for k, v in legacy.items():
            if k not in ("eval_pointer", "source"):
                self.assertEqual(man[k], v, k)
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("全字段家目录绝对残余0处", r.stdout)
        # 幂等：再迁移无变化不新增备份
        r = self.run_cli("migrate-evidence-paths")
        self.assertIn("无需迁移", r.stdout)
        self.assertEqual(len(list(self.store.parent.glob(
            "skills.jsonl.bak-*"))), 1)

    def test_noncanonical_relative_check_rejects_migrate_backup_0600(self):
        # 条件4：非规范相对（./../）check 明标拒、迁移修规范；
        # 迁移备份权限 0600
        for form, want in (("../a/b.md", False), ("a/b.md", False),
                           ("./a", True), ("a/../b", True),
                           ("a//b", True), (".././a", True),
                           ("a/./b", True), ("a/", True),
                           ("/etc/passwd", False), ("~/x.md", False)):
            self.assertEqual(sl.is_noncanonical_relative(form), want, form)
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": "./" + self.rel_evidence(self.review),
                          "reviewer": "xingbu"})
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("非规范相对1条", r.stdout)
        self.assertEqual(self.run_cli("list").returncode, 0)
        r = self.run_cli("migrate-evidence-paths")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("清理期限", r.stdout)
        backups = list(self.store.parent.glob("skills.jsonl.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o600)
        ev = json.loads(self.store_lines()[-1])
        self.assertEqual(ev["evidence"], self.rel_evidence(self.review))
        # 路径迁完无哈希仍拒（学习23），哈希回填后 check 过
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("无哈希旧条目1条", r.stdout)
        self.assertEqual(
            self.run_cli("migrate-evidence-hashes").returncode, 0)
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("非规范相对0条", r.stdout)

    def test_write_entries_reject_residual_ledger_until_migrated(self):
        # 返工2（刑部复核唯一条件）：手塞 legacy 绝对证据账本 check
        # exit1，写入口 transition/register/note 落账前同拒并点名
        # migrate-evidence-paths，不得绕 check 转正式；供给 list
        # 兼容读保留；迁移清零后同 transition 可过
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": str(self.review), "reviewer": "xingbu"})
        before = self.store_lines()
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("legacy绝对1条", r.stdout)
        self.assertEqual(self.run_cli("list").returncode, 0)  # 供给兼容
        attempts = [
            ("transition", "--name", "demo-skill", "--to", "正式",
             "--reviewer", "xingbu", "--review-evidence", str(self.review),
             "--eval-no-regression", str(self.eval_file)),
            ("register", "--manifest",
             self.write_manifest(name="other-skill"),
             "--content", str(self.content)),
            ("note", "--name", "demo-skill", "--kind",
             "promotion-threshold",
             "--reason", self.threshold_reason() + "（补记）",
             "--evidence", str(self.review), "--reviewer", "xingbu"),
        ]
        for argv in attempts:
            r = self.run_cli(*argv)
            self.assertEqual(r.returncode, 1, (argv[0], r.stdout, r.stderr))
            self.assertIn("账本路径残余未清", r.stderr)
            self.assertIn("migrate-evidence-paths", r.stderr)
            self.assertEqual(self.store_lines(), before)  # 全拒不落盘
        # 三类残余判定直核：legacy/非规范/家目录任一 >0 均拒
        home = str(Path.home())
        for ev in ({"evidence": "/tmp/x.md"}, {"evidence": "./x.md"},
                   {"reason": f"见 {home}/x.md"}):
            with self.assertRaises(sl.Reject) as cm:
                sl.reject_if_residuals([ev], "transition")
            self.assertIn("migrate-evidence-paths", str(cm.exception))
        self.assertIsNone(sl.reject_if_residuals(
            [{"evidence": "../x.md", "reason": "相对形式",
              "evidence_sha256": "sha256:" + "0" * 64}], "note"))
        # 路径迁移后无哈希残余仍挡写入口（学习23），哈希回填
        # 清零后同 transition 转正式可过
        self.assertEqual(
            self.run_cli("migrate-evidence-paths").returncode, 0)
        r = self.run_cli("transition", "--name", "demo-skill", "--to",
                         "正式", "--reviewer", "xingbu",
                         "--review-evidence", str(self.review),
                         "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 1)
        self.assertIn("无哈希旧条目1条", r.stderr)
        self.assertIn("migrate-evidence-hashes", r.stderr)
        self.assertEqual(
            self.run_cli("migrate-evidence-hashes").returncode, 0)
        r = self.run_cli("transition", "--name", "demo-skill", "--to",
                         "正式", "--reviewer", "xingbu",
                         "--review-evidence", str(self.review),
                         "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_cli("check").returncode, 0)

    def test_no_public_append_backdoor_residual_new_event_rejected(self):
        # 返工3（刑部终复核唯一条件）：无业务校验公开 append_event
        # 已删除、共用落账助手私有化；干净账本上自带三类残余的新
        # 事件经私有助手落账前查 [*存量, 新event] 均拒、账本逐字
        # 不变；存量残余时干净新事件同样拒
        self.assertFalse(hasattr(sl, "append_event"))
        self.assertFalse(hasattr(sl, "write_event_locked"))
        self.to_trial()
        before = self.store.read_bytes()
        home = str(Path.home())
        bad_events = [
            {"schema": sl.SCHEMA, "event": "note", "name": "demo-skill",
             "evidence": str(self.review)},  # legacy 绝对证据
            {"schema": sl.SCHEMA, "event": "note", "name": "demo-skill",
             "evidence": "./x.md"},  # 非规范相对
            {"schema": sl.SCHEMA, "event": "note", "name": "demo-skill",
             "evidence": "../x.md", "reason": f"见 {home}/x.md"},  # 家目录
        ]
        for ev in bad_events:
            with sl.store_lock(self.store) as path:
                lines, _events = sl.read_events(path)
                with self.assertRaises(sl.Reject) as cm:
                    sl._write_event_locked(path, lines, ev, "note")
            self.assertIn("账本路径残余未清", str(cm.exception))
            self.assertIn("migrate-evidence-paths", str(cm.exception))
            self.assertEqual(self.store.read_bytes(), before)
        # 存量残余仍拒：手塞 legacy 行后干净新事件不落盘
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": str(self.review), "reviewer": "xingbu"})
        before = self.store.read_bytes()
        with sl.store_lock(self.store) as path:
            lines, _events = sl.read_events(path)
            with self.assertRaises(sl.Reject):
                sl._write_event_locked(
                    path, lines,
                    {"schema": sl.SCHEMA, "event": "note",
                     "name": "demo-skill", "evidence": "../x.md"}, "note")
        self.assertEqual(self.store.read_bytes(), before)

    # ---- 加速学习23：证据内容哈希绑定/篡改检出/存量回填 ----
    def test_evidence_hash_bound_new_writes_tamper_rejected(self):
        # 新写入 note/transition 三类证据同时存 <field>_sha256
        # =sha256:<字节哈希>；篡改证据/同名同大小替换/改账本
        # 哈希字段，replay/check/list fail-closed 点名行号字段
        self.to_formal()
        note_ev, trans_ev = (json.loads(x)
                             for x in self.store_lines()[-2:])
        self.assertEqual(note_ev["evidence_sha256"],
                         self.bound_hash(self.review))
        self.assertEqual(trans_ev["review_evidence_sha256"],
                         self.bound_hash(self.review))
        self.assertEqual(trans_ev["eval_no_regression_sha256"],
                         self.bound_hash(self.eval_file))
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("已绑定3条", r.stdout)
        self.assertIn("无哈希旧条目0条", r.stdout)
        # 篡改审稿内容：check/list 同拒点名（供给不造绿）
        orig = self.review.read_bytes()
        self.review.write_bytes(orig + b"tampered\n")
        for cmd in ("check", "list"):
            r = self.run_cli(cmd)
            self.assertEqual(r.returncode, 1, cmd)
            self.assertIn("证据内容哈希不符", r.stderr)
            self.assertIn("review-receipt.md", r.stderr)
        self.review.write_bytes(orig)
        self.assertEqual(self.run_cli("check").returncode, 0)
        # 同名同大小替换评测证据：字节不同哈希不符拒
        eval_orig = self.eval_file.read_bytes()
        self.eval_file.write_bytes(b"X" * len(eval_orig))
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("eval_no_regression", r.stderr)
        self.assertIn("证据内容哈希不符", r.stderr)
        self.eval_file.write_bytes(eval_orig)
        # 改账本哈希字段（合法格式错值）：拒且迁移不覆盖洗白
        lines = self.store_lines()
        ev = json.loads(lines[-1])
        ev["review_evidence_sha256"] = "sha256:" + "0" * 64
        lines[-1] = json.dumps(ev, ensure_ascii=False, sort_keys=True)
        self.store.write_text("\n".join(lines) + "\n", encoding="utf-8")
        before = self.store.read_bytes()
        for cmd in ("check", "migrate-evidence-hashes"):
            r = self.run_cli(cmd)
            self.assertEqual(r.returncode, 1, cmd)
            self.assertIn("哈希不符", r.stderr)
        self.assertEqual(self.store.read_bytes(), before)

    def test_old_unbound_check_counts_write_gate_migrate_idempotent(self):
        # 旧格式无哈希：replay/list 兼容读明标计数，check 拒
        # 不造绿，register/transition/note 写入口全挂闸拒；
        # 程序迁移 dry-run/回填/备份0600/判定不变/幂等
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "evidence": self.rel_evidence(self.review),
                          "reviewer": "xingbu"})
        before = self.store_lines()
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("已绑定0条", r.stdout)
        self.assertIn("无哈希旧条目1条", r.stdout)
        self.assertIn("migrate-evidence-hashes", r.stderr)
        r = self.run_cli("list")
        self.assertEqual(r.returncode, 0)  # 供给兼容读
        self.assertIn("无哈希旧条目1条", r.stderr)  # 明标不背书
        attempts = [
            ("transition", "--name", "demo-skill", "--to", "正式",
             "--reviewer", "xingbu", "--review-evidence", str(self.review),
             "--eval-no-regression", str(self.eval_file)),
            ("register", "--manifest",
             self.write_manifest(name="other-skill"),
             "--content", str(self.content)),
            ("note", "--name", "demo-skill", "--kind",
             "promotion-threshold",
             "--reason", self.threshold_reason() + "（补记）",
             "--evidence", str(self.review), "--reviewer", "xingbu"),
        ]
        for argv in attempts:
            r = self.run_cli(*argv)
            self.assertEqual(r.returncode, 1, (argv[0], r.stderr))
            self.assertIn("无哈希旧条目1条", r.stderr)
            self.assertIn("migrate-evidence-hashes", r.stderr)
            self.assertEqual(self.store_lines(), before)
        # dry-run 只报计数不写不备份
        r = self.run_cli("migrate-evidence-hashes", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("将回填 1 个证据哈希字段", r.stdout)
        self.assertEqual(self.store_lines(), before)
        self.assertEqual(list(self.store.parent.glob("skills.jsonl.bak-*")),
                         [])
        # 真迁移：备份0600原行、只加哈希字段、判定逐键不变
        r = self.run_cli("migrate-evidence-hashes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("已回填 1 个证据哈希字段", r.stdout)
        backups = list(self.store.parent.glob("skills.jsonl.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o600)
        self.assertEqual(backups[0].read_text(
            encoding="utf-8").splitlines(), before)
        after = self.store_lines()
        self.assertEqual(len(after), len(before))
        self.assertEqual(after[:2], before[:2])  # 未改行逐字保留
        old_ev, new_ev = json.loads(before[-1]), json.loads(after[-1])
        self.assertEqual(set(new_ev) - set(old_ev), {"evidence_sha256"})
        for k, v in old_ev.items():
            self.assertEqual(new_ev[k], v, k)
        self.assertEqual(new_ev["evidence_sha256"],
                         self.bound_hash(self.review))
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("已绑定1条", r.stdout)
        # 幂等：再迁移无变化、不新增备份；写入口恢复可过
        r = self.run_cli("migrate-evidence-hashes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("无需迁移", r.stdout)
        self.assertEqual(self.store_lines(), after)
        self.assertEqual(len(list(self.store.parent.glob(
            "skills.jsonl.bak-*"))), 1)
        r = self.run_cli("transition", "--name", "demo-skill", "--to",
                         "正式", "--reviewer", "xingbu",
                         "--review-evidence", str(self.review),
                         "--eval-no-regression", str(self.eval_file))
        self.assertEqual(r.returncode, 0, r.stderr)
        # 迁移后篡改证据仍检出
        self.review.write_text("迁移后篡改\n", encoding="utf-8")
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("证据内容哈希不符", r.stderr)

    def test_hash_invalid_orphan_migration_refuses_no_overwrite(self):
        # 格式坏（大写/无前缀/空/非字符串）与孤儿哈希：replay/
        # check 点名拒，迁移整批拒不覆盖不删、账本逐字不变
        cases = [
            ({"evidence_sha256": "sha256:" + "A" * 64}, "格式不合法"),
            ({"evidence_sha256": "0" * 64}, "格式不合法"),
            ({"evidence_sha256": ""}, "格式不合法"),
            ({"evidence_sha256": 123}, "格式不合法"),
        ]
        for extra, needle in cases:
            if self.store.exists():
                self.store.unlink()
            self.to_trial()
            self.append_hand({"schema": sl.SCHEMA, "event": "note",
                              "ts": "2026-12-19T00:00:00Z",
                              "name": "demo-skill",
                              "kind": "promotion-threshold",
                              "reason": self.threshold_reason(),
                              "evidence": self.rel_evidence(self.review),
                              "reviewer": "xingbu", **extra})
            before = self.store.read_bytes()
            for cmd in ("check", "list", "migrate-evidence-hashes"):
                r = self.run_cli(cmd)
                self.assertEqual(r.returncode, 1, (extra, cmd))
                self.assertIn(needle, r.stderr, (extra, cmd))
                self.assertIn("第 3 行", r.stderr, (extra, cmd))
            self.assertEqual(self.store.read_bytes(), before)
            self.assertEqual(list(self.store.parent.glob(
                "skills.jsonl.bak-*")), [])
        # 孤儿哈希：有哈希无证据（手塞 register 行亦验）
        if self.store.exists():
            self.store.unlink()
        self.to_trial()
        self.append_hand({"schema": sl.SCHEMA, "event": "note",
                          "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
                          "kind": "promotion-threshold",
                          "reason": self.threshold_reason(),
                          "reviewer": "xingbu",
                          "evidence_sha256": self.bound_hash(self.review)})
        before = self.store.read_bytes()
        for cmd in ("check", "migrate-evidence-hashes"):
            r = self.run_cli(cmd)
            self.assertEqual(r.returncode, 1, cmd)
            self.assertIn("孤儿哈希", r.stderr)
        self.assertEqual(self.store.read_bytes(), before)
        # 计数直核：bound/unbound/invalid/orphan 四类
        self.assertEqual(sl.evidence_hash_counts([
            {"evidence": "a.md", "evidence_sha256": "sha256:" + "0" * 64},
            {"evidence": "b.md"},
            {"evidence": "c.md", "evidence_sha256": "bad"},
            {"review_evidence_sha256": "sha256:" + "1" * 64},
            {"evidence": "", "evidence_sha256": "sha256:" + "2" * 64},
        ]), (1, 1, 1, 2))

    def test_read_degraded_direct_and_list_stderr_all_residuals(self):
        # 加速学习24：read_degraded 直核六类计数口径（复用既有
        # 三计数函数）；干净=false，任一残余>0=true 且 reasons
        # 中文点名含计数、仅列>0项
        clean = sl.read_degraded([
            {"evidence": "../x.md",
             "evidence_sha256": "sha256:" + "0" * 64},
            {"reason": "相对形式，无残余"}])
        self.assertEqual(clean, {
            "degraded": False, "reasons": [],
            "counts": {"legacy": 0, "noncanonical": 0,
                       "homeResidual": 0, "unbound": 0,
                       "invalid": 0, "orphan": 0}})
        self.assertFalse(sl.read_degraded([])["degraded"])
        home = str(Path.home())
        deg = sl.read_degraded([
            {"evidence": "/tmp/x.md"},                    # legacy+无哈希
            {"evidence": "./y.md"},                       # 非规范+无哈希
            {"reason": f"见 {home}/z.md"},                # 家目录残余
            {"evidence": "a.md", "evidence_sha256": "bad"},  # 格式坏
            {"review_evidence_sha256": "sha256:" + "1" * 64},  # 孤儿
        ])
        self.assertTrue(deg["degraded"])
        self.assertEqual(deg["counts"], {
            "legacy": 1, "noncanonical": 1, "homeResidual": 1,
            "unbound": 2, "invalid": 1, "orphan": 1})
        self.assertEqual(deg["reasons"], [
            "legacy绝对证据1条", "非规范相对证据1条",
            "全字段家目录绝对残余1处", "无哈希旧条目2条",
            "哈希格式不合法1条", "孤儿哈希1条"])
        # 单类残余只点名该类（不虚报其余）
        only = sl.read_degraded([{"evidence": "a.md"}])
        self.assertEqual(only["reasons"], ["无哈希旧条目1条"])
        self.assertTrue(only["degraded"])

        # list stderr 全残余明标：legacy+非规范+家目录+无哈希
        # 同册兼容读，stdout/JSON 供给面形状不变不污染
        self.to_trial()
        r = self.run_cli("list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")  # 干净账本不误报 degraded
        self.append_hand({  # legacy 绝对证据、无哈希
            "schema": sl.SCHEMA, "event": "note",
            "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
            "kind": "promotion-threshold",
            "reason": self.threshold_reason(),
            "evidence": str(self.review), "reviewer": "xingbu"})
        self.append_hand({  # 非规范相对证据、无哈希、reason 家目录残余
            "schema": sl.SCHEMA, "event": "note",
            "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
            "kind": "promotion-threshold",
            "reason": self.threshold_reason() + f"（补记，见 {home}/x.md）",
            "evidence": "./" + self.rel_evidence(self.review),
            "reviewer": "xingbu"})
        r = self.run_cli("list")
        self.assertEqual(r.returncode, 0, r.stderr)  # 兼容读不断
        for needle in ("degraded", "legacy绝对证据1条",
                       "非规范相对证据1条", "全字段家目录绝对残余1处",
                       "无哈希旧条目2条", "migrate-evidence-paths",
                       "migrate-evidence-hashes", "不背书"):
            self.assertIn(needle, r.stderr)
        self.assertIn("demo-skill\t1.0.0\t试用", r.stdout)
        self.assertNotIn("degraded", r.stdout)
        r = self.run_cli("list", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("degraded", r.stderr)
        out = json.loads(r.stdout)  # JSON 形状不变、可解析
        self.assertEqual([x["name"] for x in out], ["demo-skill"])
        self.assertNotIn("degraded", r.stdout)

    def test_home_path_in_dict_key_residual_all_gates(self):
        # 加速学习24返工（刑部条件2）：家目录路径藏字典键（顶层/
        # manifest/嵌套）与值同计残余；check 拒、list degraded
        # 点名、写闸拒落账、迁移点名拒绝不假清零账本不变
        home = str(Path.home())
        evs = [{f"{home}/x.md": 1,
                "manifest": {f"{home}/y.md": 2},
                "nested": [{"k": f"见 {home}/z.md"}]}]
        self.assertEqual(sl.home_residual_count(evs), 3)
        self.assertEqual(sl.home_key_residual_count(evs), 2)
        deg = sl.read_degraded(evs)
        self.assertTrue(deg["degraded"])
        self.assertEqual(deg["counts"]["homeResidual"], 3)
        self.assertIn("含字典键2处", deg["reasons"][0])

        self.to_trial()
        lines = self.store.read_text(encoding="utf-8").splitlines()
        reg = json.loads(lines[0])
        reg["manifest"][f"{home}/manifest-key.md"] = 1  # manifest 键
        lines[0] = json.dumps(reg, ensure_ascii=False)
        self.store.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.append_hand({  # 顶层键藏家目录，余字段合法带哈希
            "schema": sl.SCHEMA, "event": "note",
            "ts": "2026-12-19T00:00:00Z", "name": "demo-skill",
            "kind": "promotion-threshold",
            "reason": self.threshold_reason(),
            "evidence": self.rel_evidence(self.review),
            "evidence_sha256": self.bound_hash(self.review),
            "reviewer": "xingbu", f"{home}/top-key.md": 1})
        before = self.store.read_bytes()

        r = self.run_cli("check")  # check 不放行、点名键残余
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("字典键残余2处", r.stderr)
        self.assertIn("含字典键2处", r.stdout)

        r = self.run_cli("list")  # 兼容读不断，stderr degraded 点名
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("degraded", r.stderr)
        self.assertIn("含字典键2处", r.stderr)
        self.assertNotIn("degraded", r.stdout)

        r = self.add_note(**{"--reason": self.threshold_reason()
                             + "（补记二）"})  # 写闸拒落账
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("字典键残余2处", r.stderr)
        self.assertEqual(self.store.read_bytes(), before)

        for argv in (("migrate-evidence-paths",),
                     ("migrate-evidence-paths", "--dry-run")):
            r = self.run_cli(*argv)  # 迁移点名拒绝、不假清零
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("藏字典键残余2处", r.stderr)
            self.assertIn("不假清零", r.stderr)
            self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(
            list(self.store.parent.glob(self.store.name + ".bak-*")), [])

    def test_transition_unknown_skill(self):
        r = self.run_cli("transition", "--name", "nope", "--to", "试用")
        self.assertEqual(r.returncode, 1)
        self.assertIn("未登记", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
