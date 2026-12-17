#!/usr/bin/env python3
"""通道类型台账自测 (2026-12-17 工部).

验三件事: 台账静态口径完整 (类型/状态/操作入口齐且不编造)、bot-quota-live v2
channels 节按轮次正确合成 (真读刷状态 / 真读不通保留真测口径 / stale 不冒充本轮)、
switch_hint 引用台账时消费方形状不破坏。口径对照当天真测: GLM真读周剩56、
MiniMax周剩2、OpenCode可用但额度接口没接上、Qoder CN 403待注册、
Claude Code没登录/Gemini密钥失效/Codex无额度为手工真测通道。
跑法: cd backend/hud && python3 -m unittest test_channel_ledger -v
"""
import datetime
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bots_map  # noqa: E402
import bot_quota  # noqa: E402

TODAY = "2026-12-17"
# 形状照抄当天 hud/quota.json 真读结果 (minimax/glm ok, 其余 pending)
QUOTA = {
    "fetched_at": "2026-12-17T12:47:18.121066+08:00",
    "providers": [
        {"provider": "minimax", "ok": True,
         "lanes": [{"model": "general", "remain_5h_pct": 100, "remain_week_pct": 2}]},
        {"provider": "glm", "ok": True,
         "lanes": [{"type": "CREDIT_LIMIT", "unit": 6, "number": 1, "percentage": 44}]},
        {"provider": "opencode-go", "ok": False, "status": "pending_registration",
         "needs": "填 OpenCode 个人 API key", "detail": "authd HTTP 403"},
        {"provider": "qoder-cn", "ok": False, "status": "pending_registration",
         "needs": "填 Qoder PAT", "detail": "authd HTTP 403"},
        {"provider": "qoder", "ok": False, "status": "pending_registration"},
        {"provider": "zcode", "ok": False, "status": "pending_registration"},
        {"provider": "kimi", "ok": False, "status": "pending_registration"},
    ],
}


def rows(stale=None):
    providers = {p["provider"]: p for p in QUOTA["providers"]}
    return {r["provider"]: r for r in bot_quota.build_channels(QUOTA, providers, stale)}


class TestLedgerIntegrity(unittest.TestCase):
    def test_every_channel_has_type_status_action(self):
        seen = set()
        for c in bots_map.CHANNEL_LEDGER:
            self.assertIn(c["channelType"], bots_map.CHANNEL_TYPE_LABELS, c["provider"])
            self.assertIn(c["status"], bots_map.CHANNEL_STATUS_LABELS, c["provider"])
            self.assertEqual(set(c["action"]), {"login", "fillKey", "rotateKey"}, c["provider"])
            for v in c["action"].values():
                self.assertTrue(v and v.strip(), f"{c['provider']} 操作入口有空项")
            self.assertRegex(c["verifiedAt"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertNotIn(c["provider"], seen, "provider 重复")
            seen.add(c["provider"])

    def test_user_brief_channels_all_covered(self):
        seen = {c["provider"] for c in bots_map.CHANNEL_LEDGER}
        for p in ("glm", "kimi", "minimax", "claude-code", "gemini-cli",
                  "qoder-cn", "codex", "antigravity", "opencode-go"):
            self.assertIn(p, seen)

    def test_types_split_per_brief(self):
        idx = bots_map.channel_index()
        for p in ("glm", "kimi", "minimax"):
            self.assertEqual(idx[p]["channelType"], "api_key_shell")
        for p in ("claude-code", "gemini-cli", "qoder-cn", "codex",
                  "antigravity", "opencode-go"):
            self.assertEqual(idx[p]["channelType"], "account_subscription")

    def test_today_statuses_recorded(self):
        idx = bots_map.channel_index()
        self.assertEqual(idx["claude-code"]["status"], "not_logged_in")
        self.assertEqual(idx["gemini-cli"]["status"], "key_expired")
        self.assertEqual(idx["codex"]["status"], "no_quota")
        self.assertEqual(idx["qoder-cn"]["status"], "pending_registration")
        # 没列入真测的通道明标未核验, 不编状态
        self.assertEqual(idx["antigravity"]["status"], "unchecked")
        for c in bots_map.CHANNEL_LEDGER:
            self.assertEqual(c["verifiedAt"], TODAY)


class TestChannelsSection(unittest.TestCase):
    def test_auto_read_ok_refreshes_status_and_week(self):
        r = rows()
        self.assertEqual(r["glm"]["status"], "usable")
        self.assertEqual(r["glm"]["weekRemainPct"], 56)
        self.assertTrue(r["glm"]["statusBasis"].startswith("quota_auto:"))
        self.assertEqual(r["minimax"]["weekRemainPct"], 2)
        self.assertIn("low_quota", r["minimax"]["flags"])  # 周剩2%低告警
        self.assertEqual(r["glm"]["quotaRead"], "ok")

    def test_quota_endpoint_gap_keeps_real_test_usable(self):
        r = rows()  # OpenCode 通道真测可用, 额度接口未注册不能把状态打成待注册
        self.assertEqual(r["opencode-go"]["status"], "usable")
        self.assertEqual(r["opencode-go"]["channelType"], "account_subscription")
        self.assertEqual(r["opencode-go"]["quotaRead"], "pending_registration")
        self.assertTrue(r["opencode-go"]["statusBasis"].startswith("real_test:"))
        self.assertIsNone(r["opencode-go"]["weekRemainPct"])  # 读不到不编数

    def test_untracked_channels_keep_manual_status(self):
        r = rows()
        self.assertEqual(r["claude-code"]["quotaRead"], "not_tracked")
        self.assertEqual(r["claude-code"]["status"], "not_logged_in")
        self.assertEqual(r["gemini-cli"]["status"], "key_expired")
        self.assertEqual(r["codex"]["status"], "no_quota")
        self.assertEqual(r["codex"]["flags"], [])

    def test_stale_round_does_not_masquerade_as_verified(self):
        stale = "额度数据已13000秒未更新，超过阈值900秒"
        r = rows(stale)
        g = r["glm"]
        self.assertEqual(g["status"], "usable")  # 台账 12-17 真测仍可用口径
        self.assertTrue(g["statusBasis"].startswith("real_test:"))  # 不冒充本轮 quota_auto
        self.assertIn("auto_read_stale", g["flags"])
        self.assertEqual(g["lastAutoRead"]["asOf"], QUOTA["fetched_at"])
        self.assertIsNone(g["weekRemainPct"])

    def test_fresh_round_has_no_stale_flag(self):
        for r in rows().values():
            self.assertNotIn("auto_read_stale", r["flags"])


class TestOutputShape(unittest.TestCase):
    def test_evaluate_v2_keeps_v1_keys_and_adds_channels(self):
        out = bot_quota.evaluate(QUOTA, None)
        self.assertEqual(out["schema"], "bot-quota/v2")
        for k in ("checkedAt", "quotaFetchedAt", "lowWeekPct", "stale", "seats", "alerts"):
            self.assertIn(k, out)
        self.assertEqual(len(out["channels"]), len(bots_map.CHANNEL_LEDGER))
        self.assertEqual(set(out["channelTypeNotes"]), set(bots_map.CHANNEL_TYPE_LABELS))
        self.assertTrue(all(v.strip() for v in out["channelTypeNotes"].values()))
        self.assertTrue(out["channelTypeLabels"]["api_key_shell"])
        self.assertEqual(out["channelStatusLabels"]["no_quota"], "无额度")
        c = next(x for x in out["channels"] if x["provider"] == "codex")
        self.assertEqual(c["statusLabel"], "无额度")
        self.assertEqual(set(c["action"]), {"login", "fillKey", "rotateKey"})


class TestSwitchHintLedger(unittest.TestCase):
    def test_hint_keeps_text_to_and_adds_channel_fields(self):
        bq = {"stale": False,
              "seats": [{"seat": "太子", "boundProvider": "glm", "status": "auto_replaced"}]}
        h = bots_map.switch_hint(bq, "太子")
        self.assertEqual(h["to"], "glm")
        self.assertIn("glm", h["text"])  # 旧消费方断言不受影响
        self.assertIn("API密钥壳", h["text"])
        self.assertEqual(h["channelType"], "api_key_shell")
        self.assertEqual(set(h["action"]), {"login", "fillKey", "rotateKey"})

    def test_hint_without_channel_has_no_ledger_keys(self):
        h = bots_map.switch_hint({"stale": True}, "太子")
        self.assertNotIn("channelType", h)
        self.assertIsNone(h["to"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
