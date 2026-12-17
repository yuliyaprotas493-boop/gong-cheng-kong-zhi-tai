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
    return {r["provider"]: r for r in bot_quota.build_channels(QUOTA, stale)}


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
    def test_old_and_current_quota_do_not_certify_login(self):
        for stale in (None, "stale"):
            for row in rows(stale).values():
                self.assertEqual(row["status"], "unchecked")
                self.assertIsNone(row["verifiedAt"])
                self.assertEqual(row["statusBasis"], "historical_metadata")


class TestOutputShape(unittest.TestCase):
    def test_evaluate_v2_keeps_v1_keys_and_adds_channels(self):
        out = bot_quota.evaluate(QUOTA, {"seats": {}}, {})
        self.assertEqual(out["schema"], "bot-quota/v2")
        for k in ("checkedAt", "quotaFetchedAt", "lowWeekPct", "stale", "seats", "alerts"):
            self.assertIn(k, out)
        self.assertEqual(len(out["channels"]), len(bots_map.CHANNEL_LEDGER))
        self.assertEqual(set(out["channelTypeNotes"]), set(bots_map.CHANNEL_TYPE_LABELS))
        self.assertTrue(all(v.strip() for v in out["channelTypeNotes"].values()))
        self.assertTrue(out["channelTypeLabels"]["api_key_shell"])
        self.assertEqual(out["channelStatusLabels"]["no_quota"], "无额度")
        c = next(x for x in out["channels"] if x["provider"] == "codex")
        self.assertEqual(c["statusLabel"], "未核验")
        self.assertEqual(set(c["action"]), {"login", "fillKey", "rotateKey"})


class TestSwitchHintLedger(unittest.TestCase):
    def test_hint_keeps_text_to_and_adds_channel_fields(self):
        bq = {"stale": False,
              "seats": [{"seat": "太子", "boundProvider": "glm", "status": "auto_replaced"}]}
        h = bots_map.switch_hint(bq, "太子")
        self.assertIsNone(h["to"])
        self.assertEqual(h["channelStatus"], "unchecked")
        self.assertIn("glm", h["text"])
        self.assertIn("尚未核实", h["text"])
        self.assertIn("API密钥壳", h["text"])
        self.assertEqual(h["channelType"], "api_key_shell")
        self.assertEqual(set(h["action"]), {"login", "fillKey", "rotateKey"})

    def test_hint_without_channel_has_no_ledger_keys(self):
        h = bots_map.switch_hint({"stale": True}, "太子")
        self.assertNotIn("channelType", h)
        self.assertIsNone(h["to"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
