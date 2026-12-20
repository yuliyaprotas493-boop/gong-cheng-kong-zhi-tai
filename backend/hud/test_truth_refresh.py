#!/usr/bin/env python3
"""ensure_truth_fresh 分支测试 (加速前端10): 新鲜不重跑/过期无档案跳过/关开关明标。"""
import datetime
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bot_quota as bq

NOW = datetime.datetime(2026, 12, 19, 12, 0, tzinfo=datetime.timezone.utc)


def write(d, name, doc):
    (pathlib.Path(d) / name).write_text(json.dumps(doc), encoding="utf-8")


class TruthRefresh(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(
            pathlib.Path(self.td.name) / "no-bots")
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        os.environ.pop("BOT_QUOTA_TRUTH_REFRESH", None)

    def seed(self, recon_fp=None, age_sec=None):
        # 新鲜夹具年龄须小于现行节流闸 (验收7闸3600->45后60秒已属过期)
        if age_sec is None:
            age_sec = max(1, bq.TRUTH_MAX_AGE_SEC // 2)
        gen = (NOW - datetime.timedelta(seconds=age_sec)).isoformat()
        # 真夹具 (指南落地12 返工): 新鲜轮每次全量重构建对账,
        # skipped 须三指纹相等; 旧自洽桩名册会被判漂移修复/失败,
        # 故真相源+org+名册须真能对账 (agent_roster 隔离夹具)。
        sys.path.insert(0, str(pathlib.Path(__file__).resolve()
                               .parents[2] / "scripts"))
        try:
            import agent_roster
            import seat_bindings
            bindings, org = agent_roster._fixture()
            bindings["generatedAt"] = gen
            bindings["fingerprint"] = seat_bindings.bindings_fingerprint(
                bindings)
            roster = agent_roster.build_roster(
                bindings, org, agent_roster.extract_seat_name_map(
                    agent_roster.DEFAULT_GATE))
        finally:
            sys.path.pop(0)
        write(self.td.name, "seat-bindings.json", bindings)
        write(self.td.name, "organization.json", org)
        write(self.td.name, "agent-roster.json", roster)
        write(self.td.name, "org-bindings-reconcile.json",
              {"schema": "org-bindings-reconcile/v1", "generatedAt": gen,
               "truthFingerprint": recon_fp or bindings["fingerprint"],
               "summary": {}, "seats": []})

    def test_fresh_no_refresh(self):
        self.seed()
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertTrue(r["ok"]); self.assertFalse(r["refreshed"])
        self.assertEqual(r["roster"]["status"], "skipped")
        self.assertTrue(r["roster"]["ok"])

    def test_fingerprint_mismatch_no_seats_skipped_not_overwrite(self):
        self.seed(recon_fp="old")
        before = (pathlib.Path(self.td.name) / "seat-bindings.json").read_text()
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertFalse(r["ok"]); self.assertTrue(r["skipped"])
        self.assertIn("不一致", r["reasons"][0])
        self.assertEqual(before, (pathlib.Path(self.td.name)
                                  / "seat-bindings.json").read_text())

    def test_stale_truth_reason(self):
        self.seed(age_sec=7200)
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertTrue(any("年龄" in x for x in r["reasons"]))

    def test_kill_switch(self):
        os.environ["BOT_QUOTA_TRUTH_REFRESH"] = "0"
        self.addCleanup(os.environ.pop, "BOT_QUOTA_TRUTH_REFRESH", None)
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertTrue(r["skipped"])




class TruthRefreshRework(unittest.TestCase):
    """刑部条件1-3 回归: 崩投影/垃圾目录/成功刷新/flock。"""
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = pathlib.Path(self.td.name)
        os.environ.pop("BOT_QUOTA_TRUTH_REFRESH", None)

    def test_data_dir_is_file_error_not_crash(self):
        seats = self.root / "bots" / "muse"; seats.mkdir(parents=True)
        (seats / "INSTRUCTION.md").write_text("x")
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(self.root / "bots")
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        f = self.root / "afile"; f.write_text("x")
        r = bq.ensure_truth_fresh(f, now=NOW)
        self.assertFalse(r["ok"]); self.assertIn("error", r)

    def test_garbage_seats_dir_skipped(self):
        seats = self.root / "bots"; seats.mkdir()
        (seats / "random.txt").write_text("x")
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(seats)
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        data = self.root / "data"; data.mkdir()
        r = bq.ensure_truth_fresh(data, now=NOW)
        self.assertTrue(r["skipped"])
        self.assertFalse((data / "seat-bindings.json").exists())

    def _seed_full_seats(self):
        """14 席夹具 (名册自动跟随需 claimedProvider/channelType 齐)。"""
        sys.path.insert(0, str(pathlib.Path(__file__).resolve()
                               .parents[2] / "scripts"))
        try:
            import seat_bindings as sb
            seats_meta = dict(sb.SEATS)
        finally:
            sys.path.pop(0)
        for slug in seats_meta:
            d = self.root / "bots" / slug; d.mkdir(parents=True)
            src = "Muse 本体" if slug == "muse" else "GLM连接"
            (d / "BOT.md").write_text(
                f"# x\n- 持续来源：{src}\n- 状态：2020-01-01 落位\n")
            (d / "INSTRUCTION.md").write_text("# x\n")
            (d / "MEMORY.md").write_text("# x\n")
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(self.root / "bots")
        os.environ["SEAT_BINDINGS_SKILLS_DIR"] = str(self.root / "skills")
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SKILLS_DIR", None)
        data = self.root / "data"; data.mkdir()
        write(data, "organization.json", {"version": 1, "seats": {
            v[0]: {"id": v[0], "role": v[1],
                   "displayName": f"{v[1]}·{v[0].rsplit('.', 1)[1]}",
                   "bindings": []} for v in seats_meta.values()}})
        write(data, "bot-quota-live.json",
              {"channels": [{"provider": "glm",
                             "channelType": "api_key_shell"}],
               "seats": []})
        return data

    def test_success_refresh_and_flock_skip(self):
        import fcntl
        data = self._seed_full_seats()
        r = bq.ensure_truth_fresh(data, now=NOW)
        self.assertTrue(r["ok"], r); self.assertTrue(r["refreshed"])
        self.assertTrue((data / "seat-bindings.json").exists())
        self.assertTrue((data / "org-bindings-reconcile.json").exists())
        # 名册同轮自动跟随 (指南落地12)
        self.assertEqual(r["roster"]["status"], "regenerated", r)
        roster = json.loads((data / "agent-roster.json").read_text())
        self.assertEqual(len(roster["agents"]), 58)
        self.assertEqual(roster["sources"]["seatBindings"]["fingerprint"],
                         r["truthFingerprint"])
        # 新鲜轮: 名册一致 skipped 可观测; 删名册 -> 自动修复 regenerated
        # (真相源 generatedAt 为真实时刻, 新鲜轮用真实 now)
        real_now = datetime.datetime.now(datetime.timezone.utc)
        r_fresh = bq.ensure_truth_fresh(data, now=real_now)
        self.assertTrue(r_fresh["ok"], r_fresh)
        self.assertEqual(r_fresh["roster"]["status"], "skipped")
        (data / "agent-roster.json").unlink()
        r_fix = bq.ensure_truth_fresh(data, now=real_now)
        self.assertTrue(r_fix["ok"], r_fix)
        self.assertEqual(r_fix["roster"]["status"], "regenerated")
        self.assertTrue((data / "agent-roster.json").exists())
        # 名册生成失败 (org role 漂移+名册缺失): ok=False 明标不造绿
        org = json.loads((data / "organization.json").read_text())
        org["seats"]["gong.1"]["role"] = "兵部"
        write(data, "organization.json", org)
        (data / "agent-roster.json").unlink()
        r_bad = bq.ensure_truth_fresh(data, now=real_now)
        self.assertFalse(r_bad["ok"], r_bad)
        self.assertEqual(r_bad["roster"]["status"], "failed")
        self.assertFalse((data / "agent-roster.json").exists())
        org["seats"]["gong.1"]["role"] = "工部"
        write(data, "organization.json", org)
        r_heal = bq.ensure_truth_fresh(data, now=real_now)
        self.assertTrue(r_heal["ok"], r_heal)
        self.assertEqual(r_heal["roster"]["status"], "regenerated")
        # 刑部审必改 (新鲜轮全量对账): 手改名册不动指纹字段 ->
        # regenerated 修复不报绿 skipped; org displayName 单独
        # 变更 (真相源未变) -> regenerated 新名入册
        roster = json.loads((data / "agent-roster.json").read_text())
        {a["name"]: a for a in roster["agents"]}["Muse"]["kind"] = "external"
        write(data, "agent-roster.json", roster)
        r_tamper = bq.ensure_truth_fresh(data, now=real_now)
        self.assertTrue(r_tamper["ok"], r_tamper)
        self.assertEqual(r_tamper["roster"]["status"], "regenerated")
        roster = json.loads((data / "agent-roster.json").read_text())
        self.assertEqual({a["name"]: a for a in roster["agents"]}
                         ["Muse"]["kind"], "native")
        org = json.loads((data / "organization.json").read_text())
        org["seats"]["gong.1"]["displayName"] = "工部·新名"
        write(data, "organization.json", org)
        r_rename = bq.ensure_truth_fresh(data, now=real_now)
        self.assertTrue(r_rename["ok"], r_rename)
        self.assertEqual(r_rename["roster"]["status"], "regenerated")
        roster = json.loads((data / "agent-roster.json").read_text())
        self.assertIn("工部·新名", {a["name"] for a in roster["agents"]})
        org["seats"]["gong.1"]["displayName"] = "工部·1"
        write(data, "organization.json", org)
        r_back = bq.ensure_truth_fresh(data, now=real_now)
        self.assertTrue(r_back["ok"], r_back)
        self.assertEqual(r_back["roster"]["status"], "regenerated")
        # 篡改对账指纹 + 持锁 -> 跳过明标不覆盖
        recon = json.loads((data / "org-bindings-reconcile.json").read_text())
        recon["truthFingerprint"] = "tampered"
        write(data, "org-bindings-reconcile.json", recon)
        lock = open(data / ".truth-refresh.lock", "a+")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            r2 = bq.ensure_truth_fresh(data, now=NOW)
        finally:
            lock.close()
        self.assertTrue(r2["skipped"]); self.assertIn("正在刷新", r2["reason"])

if __name__ == "__main__":
    unittest.main()
