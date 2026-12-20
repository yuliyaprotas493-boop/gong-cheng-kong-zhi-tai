"""Refresh failure must invalidate previously published quota evidence."""
import contextlib
import datetime
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import refresh
import watchdog


class RefreshQuota(unittest.TestCase):
    def test_unchanged_source_not_republished_after_success_exit(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            src, live = root/"quota.json", root/"quota-live.json"
            old={"fetched_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),
                 "providers":[{"provider":"glm","ok":True,"lanes":[]}]}
            src.write_text(json.dumps(old))
            live.write_text(json.dumps(old))
            def run_step(name, cmd, **kwargs):
                if name=="bot_quota":
                    self.assertEqual(kwargs["env"]["QUOTA_SRC"],str(live))
                    self.assertTrue(json.loads(live.read_text())["refreshFailed"])
                return {"step":name,"ok":True,"rc":0,"sec":0,"out":"","err":""}
            with patch.object(refresh,"QUOTA_SRC",src),patch.object(refresh,"QUOTA_LIVE",live), \
                 patch.object(refresh,"run_step",side_effect=run_step), \
                 patch.object(refresh,"daemon_pid",return_value=None), \
                 patch.object(refresh,"console_wire",side_effect=lambda ok:{"step":"wire","ok":ok}), \
                 patch.object(refresh,"status",return_value={}),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(refresh.refresh(),1)
            self.assertIsNone(json.loads(live.read_text())["fetched_at"])
            self.assertEqual(json.loads(src.read_text()),old)

    def test_overwrite_guard_rejects_old_chain_mirror(self):
        # 条件1b: 旧链镜像 fetched_at 更新鲜但缺 antigravity 行 -> 拒绝;
        # 同集更新/失效态放行; fetched_at 更旧拒绝。
        with tempfile.TemporaryDirectory() as d:
            dst = Path(d) / "quota-live.json"
            now = datetime.datetime.now(datetime.timezone.utc)
            cur = {"fetched_at": now.isoformat(), "stale": False, "providers": [
                {"provider": "glm", "ok": True},
                {"provider": "antigravity", "ok": True}]}
            dst.write_text(json.dumps(cur))
            old_chain = {"fetched_at": (now + datetime.timedelta(minutes=5)).isoformat(),
                         "stale": False,
                         "providers": [{"provider": "glm", "ok": True}]}
            ok, err = refresh.quota_overwrite_guard(dst, old_chain)
            self.assertFalse(ok)
            self.assertIn("antigravity", err)
            same = {"fetched_at": (now + datetime.timedelta(minutes=5)).isoformat(),
                    "stale": False, "providers": cur["providers"]}
            self.assertTrue(refresh.quota_overwrite_guard(dst, same)[0])
            older = {"fetched_at": (now - datetime.timedelta(hours=1)).isoformat(),
                     "stale": False, "providers": cur["providers"]}
            self.assertFalse(refresh.quota_overwrite_guard(dst, older)[0])
            invalid = {"fetched_at": None, "stale": True, "refreshFailed": True,
                       "providers": []}
            self.assertTrue(refresh.quota_overwrite_guard(dst, invalid)[0])

    def test_missing_queue_not_reported_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(watchdog,"QUEUE",Path(d)/"missing"):
                self.assertEqual(watchdog.queue_backlog(),(None,None))


class QuotaHistoryAutoRegister(unittest.TestCase):
    """指南落地25: quota 同步成功后自动登记 quota-history, fail-soft。
    全临时目录: BACKEND 指 tmp (core_bin 不在走 Python 同步分支,
    登记目录 BACKEND/data=tmp/data), run_step 只 mock quota/bot_quota
    等外部步, register_quota_history 跑真 scripts/quota_history.py。"""

    def _chain(self, root, fetched, history_py=None):
        data = root / "data"; data.mkdir(parents=True, exist_ok=True)
        src = root / "quota.json"
        src.write_text(json.dumps({"fetched_at": fetched, "providers": [
            {"provider": "glm", "ok": True,
             "lanes": [{"remain_week_pct": 42}]}]}))
        def fake_run_step(name, cmd, **kwargs):
            # 登记步不许被 mock 吞掉: 它应真跑 quota_history.py
            self.assertNotEqual(name, "quota-history")
            return {"step": name, "ok": True, "rc": 0, "sec": 0,
                    "out": "", "out_full": "", "err": ""}
        # register_quota_history 内部用 run_step 跑登记子进程: 登记步走
        # 真 run_step, 其余外部步 mock。保存真函数分流。
        real_run_step = refresh.run_step
        def dispatch(name, cmd, **kwargs):
            if name in ("quota-history", "quota-history-alarm",
                        "quota-history-alarm-list",
                        "quota-history-alarm-resolve"):
                return real_run_step(name, cmd, **kwargs)
            return fake_run_step(name, cmd, **kwargs)
        patches = [patch.object(refresh, "BACKEND", root),
                   patch.object(refresh, "QUOTA_HISTORY_ALARM_STORE",
                                str(root / "data/learning/alarms.jsonl")),
                   patch.object(refresh, "QUOTA_SRC", src),
                   patch.object(refresh, "QUOTA_LIVE", data / "quota-live.json"),
                   patch.object(refresh, "SESSIONS", root / "no-sessions.json"),
                   patch.object(refresh, "daemon_pid", return_value=None),
                   patch.object(refresh, "run_step", side_effect=dispatch)]
        if history_py is not None:
            patches.append(patch.object(refresh, "QUOTA_HISTORY_PY", history_py))
        for p in patches:
            p.start()
        try:
            return refresh._quota_chain(None)
        finally:
            for p in reversed(patches):
                p.stop()

    def test_sync_success_appends_then_skipped_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(datetime.timezone.utc).isoformat()
            steps = self._chain(root, fetched)
            quota = steps[0]
            self.assertTrue(quota["ok"])
            self.assertEqual(quota["quotaHistory"]["status"], "appended")
            self.assertTrue(quota["quotaHistory"]["ok"])
            hist = root / "data/quota-history.jsonl"
            lines = hist.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["fetched_at"], fetched)
            # 同 fetched_at 再刷一轮: 同步照常成功, 登记幂等 skipped 不重复
            steps = self._chain(root, fetched)
            self.assertTrue(steps[0]["ok"])
            self.assertEqual(steps[0]["quotaHistory"]["status"], "skipped")
            self.assertEqual(
                len(hist.read_text(encoding="utf-8").splitlines()), 1)
            # 登记成功不写报警
            self.assertFalse(
                (root / "data/learning/alarms.jsonl").exists())

    def test_register_failure_fail_soft_not_blocking(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(datetime.timezone.utc).isoformat()
            steps = self._chain(root, fetched,
                                history_py=root / "no-such-quota_history.py")
            quota = steps[0]
            # 登记失败明标但 quota 步仍 ok, 后续步照跑 (不阻断主链/不假绿)
            self.assertTrue(quota["ok"])
            self.assertFalse(quota["quotaHistory"]["ok"])
            self.assertEqual(quota["quotaHistory"]["status"], "failed")
            self.assertIn("不在", quota["quotaHistory"]["reason"])
            self.assertTrue(quota["quotaHistory"]["alarm"]["ok"])
            self.assertIn("bot_quota", [s["step"] for s in steps])
            self.assertFalse((root / "data/quota-history.jsonl").exists())

    def test_chain_success_resolves_prior_failure_alarm(self):
        # 指南落地31 接线: quota 链登记失败 emit, 下轮登记成功
        # 自动 resolve 旧条并明标 alarmResolve, quota 步照常 ok
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            steps = self._chain(
                root, fetched,
                history_py=root / "no-such-quota_history.py")
            self.assertTrue(steps[0]["quotaHistory"]["alarm"]["ok"])
            store = root / "data/learning/alarms.jsonl"
            self.assertEqual(
                json.loads(store.read_text().splitlines()[0])["status"],
                "open")
            steps = self._chain(root, fetched)
            quota = steps[0]
            self.assertTrue(quota["ok"])
            self.assertEqual(quota["quotaHistory"]["status"], "appended")
            self.assertEqual(quota["quotaHistory"]["alarmResolve"],
                             {"ok": True,
                              "probe": "quota-history-register",
                              "resolved": 1})
            rec = json.loads(store.read_text().splitlines()[0])
            self.assertEqual(rec["status"], "resolved")

    def test_register_rejected_snapshot_reason_marked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "quota-live.json").write_text(json.dumps(
                {"fetched_at": "garbage", "providers": []}))
            r = refresh.register_quota_history(data_dir=root)
            self.assertFalse(r["ok"])
            self.assertEqual(r["status"], "rejected")
            self.assertEqual(r["rc"], 2)
            self.assertIn("fetched_at", r["reason"])
            self.assertFalse((root / "quota-history.jsonl").exists())


class QuotaHistoryStatusWhitelist(unittest.TestCase):
    """指南落地26①: 失败 status 白名单。假脚本五形 (appended/skipped
    却 rc!=0、未知 status、非字符串 status、真 rejected) + error
    配对 + reason 脱敏不泄漏敏感字段。"""

    def _fake(self, root, payload, rc):
        script = root / "fake_quota_history.py"
        script.write_text(
            "import json, sys\n"
            f"print(json.dumps({payload!r}))\n"
            f"sys.exit({rc})\n")
        return refresh.register_quota_history(data_dir=root, script=script)

    def test_failure_status_whitelist_five_shapes(self):
        secret_reason = ("endpoint=https://secret.example/x token=abc123 "
                         "raw_keys=['k'] detail=/home/someone/private")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for payload, rc in (
                    ({"status": "appended", "reason": secret_reason}, 1),
                    ({"status": "skipped", "reason": secret_reason}, 1),
                    ({"status": "mystery", "reason": secret_reason}, 1),
                    ({"status": {"endpoint": "https://secret.example"},
                      "reason": {"raw_keys": ["k"]}}, 1),
                    ({"status": "appended"}, 3)):
                r = self._fake(root, payload, rc)
                self.assertFalse(r["ok"], payload)
                self.assertEqual(r["status"], "failed", payload)
                self.assertEqual(r["rc"], rc)
                blob = json.dumps(r)
                for leak in ("secret.example", "abc123", "raw_keys",
                             "endpoint", "/home/someone"):
                    self.assertNotIn(leak, blob)
                self.assertIn("failed", r["reason"])
            # 真失败态配对保留: rejected rc2 / error rc1
            r = self._fake(root, {"status": "rejected",
                                  "reason": "fetched_at 不可解析"}, 2)
            self.assertEqual((r["ok"], r["status"], r["rc"]),
                             (False, "rejected", 2))
            self.assertIn("fetched_at", r["reason"])
            r = self._fake(root, {"status": "error",
                                  "reason": "写历史失败"}, 1)
            self.assertEqual((r["ok"], r["status"], r["rc"]),
                             (False, "error", 1))
            # 真失败态 rc 不配对归 failed (rejected 却 rc0 不假绿也不透传)
            r = self._fake(root, {"status": "rejected"}, 0)
            self.assertEqual((r["ok"], r["status"]), (False, "failed"))
            # 成功形照常: rc0 appended, 计数/时间戳类型校验后透传
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            r = self._fake(root, {"status": "appended",
                                  "fetched_at": fetched,
                                  "providers_kept": 3,
                                  "dropped_providers": {"endpoint": "x"},
                                  "reason": secret_reason}, 0)
            self.assertTrue(r["ok"])
            self.assertEqual(r["status"], "appended")
            self.assertEqual(r["providers_kept"], 3)
            self.assertNotIn("dropped_providers", r)
            self.assertNotIn("secret.example", json.dumps(r))

    def test_reason_redacts_quoted_keys_and_cookie_chain(self):
        # 指南落地26返工 (刑部封驳): 引号包键四形 + cookie 分号多对,
        # 值不得出现在结果 JSON 里; 诊断文本不误伤。
        shapes = (
            # JSON 双引号键
            ('{"token": "plainsecretvalue123"}', "plainsecretvalue123"),
            ('{"authorization": "plainsecretvalue456"}',
             "plainsecretvalue456"),
            ('{"detail": "plainsecretvaluejkl"}', "plainsecretvaluejkl"),
            # 单引号键 (字典 repr 形)
            ("{'token': 'plainsecretvalueabc'}", "plainsecretvalueabc"),
            # 引号键 + 等号
            ('"api_key" = plainsecretvaluedef', "plainsecretvaluedef"),
            ("'api_key' = plainsecretvalueghi", "plainsecretvalueghi"),
            # cookie 分号多对, 第二对不漏
            ("cookie: a=plainsecret1; b=plainsecret6", "plainsecret6"),
            ("cookie: a=plainsecret1;b=plainsecret6; c=plainsecret7",
             "plainsecret7"),
            # 同族: 键带空格/引号混排、转义引号、Bearer 短值、endpoint
            ('" token " : plainsecretvaluespc', "plainsecretvaluespc"),
            ('{\\"token\\": \\"plainsecretvalueesc\\"}',
             "plainsecretvalueesc"),
            ("authorization: Bearer shortsecret1", "shortsecret1"),
            ('{"endpoint": "https://secret.example/x"}', "secret.example"),
            # 返工2 (刑部复审窄封同族三形): 后缀复合键全族
            ('{"secret_key": "plainsecretvaluecj"}',
             "plainsecretvaluecj"),
            ('{"token_value": "plainsecretvaluetv"}',
             "plainsecretvaluetv"),
            ('{"password_hash": "plainsecretvalueph"}',
             "plainsecretvalueph"),
            ('{"api_key_value": "plainsecretvalueak"}',
             "plainsecretvalueak"),
            ('{"auth_token_value": "plainsecretvalueat"}',
             "plainsecretvalueat"),
            ("secret_key: plainsecretvaluesk", "plainsecretvaluesk"),
            # cookie 复数键 (JSON 形 + 裸形)
            ('{"cookies": "a=x1; b=plainsecretvaluech"}',
             "plainsecretvaluech"),
            ("cookies: a=x1; b=plainsecretvalueck",
             "plainsecretvalueck"),
            # cookie 分号链空格等号两形 (+ b =… 形)
            ("cookie: a=x1; b = plainsecretvaluece",
             "plainsecretvaluece"),
            ("cookie: a=x1; b= plainsecretvaluecf",
             "plainsecretvaluecf"),
            ("cookie: a=x1; b =plainsecretvaluecg",
             "plainsecretvaluecg"),
            # 同族自查: 紧贴后缀/复数/逗号链/反引号弯引号键/=>
            ("secretkey: plainsecretvaluesy", "plainsecretvaluesy"),
            ("tokens: plainsecretvaluets", "plainsecretvaluets"),
            ("cookie: a=x1, b=plainsecretvaluecm",
             "plainsecretvaluecm"),
            ("`token`: plainsecretvaluebt", "plainsecretvaluebt"),
            ("“token”: plainsecretvaluecq", "plainsecretvaluecq"),
            ("token => plainsecretvaluear", "plainsecretvaluear"),
        )
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for reason, leak in shapes:
                r = self._fake(root, {"status": "rejected",
                                      "reason": reason}, 2)
                self.assertEqual((r["ok"], r["status"]), (False, "rejected"),
                                 reason)
                self.assertNotIn(leak, json.dumps(r), reason)
            # 正常诊断文本保留, 不误伤
            r = self._fake(root, {"status": "rejected",
                                  "reason": "fetched_at 不可解析"}, 2)
            self.assertIn("fetched_at 不可解析", r["reason"])
            r = self._fake(root, {"status": "error",
                                  "reason": "写历史失败"}, 1)
            self.assertIn("写历史失败", r["reason"])
            # 后缀段不吃中文诊断: token 后半 fetched_at 诊断在场
            r = self._fake(
                root, {"status": "rejected",
                       "reason": "token 计数不一致 fetched_at 不可解析"},
                2)
            self.assertIn("fetched_at 不可解析", r["reason"])


class RustAllFinalQuotaHistory(unittest.TestCase):
    """指南落地26②: 早期 quota 失败、终局 all quota 段独成功且落盘
    对账成立时补登记; 不重复、登记失败 fail-soft、对账不成立不登记。
    全临时目录, run_step 只 mock rust-all-final, 登记跑真脚本。"""

    def _final(self, root, early_ok, quota_doc, live_doc,
               history_py=None):
        data = root / "data"; data.mkdir(parents=True, exist_ok=True)
        if live_doc is not None:
            (data / "quota-live.json").write_text(json.dumps(live_doc))
        gen = "2026-12-20T00:00:00+00:00"
        for name in ("ledger-live.json", "file-index-live.json"):
            (data / name).write_text(json.dumps(
                {"schema": "s/" + name, "generatedAt": gen}))
        doc = {"quota": quota_doc,
               "ledger": {"schema": "s/ledger-live.json",
                          "generatedAt": gen},
               "fileIndex": {"schema": "s/file-index-live.json",
                             "generatedAt": gen}}
        real_run_step = refresh.run_step
        def dispatch(name, cmd, **kwargs):
            if name in ("quota-history", "quota-history-alarm",
                        "quota-history-alarm-list",
                        "quota-history-alarm-resolve"):
                return real_run_step(name, cmd, **kwargs)
            if name == "quota-sync-restore":
                return {"step": name, "ok": True, "rc": 0, "sec": 0,
                        "out": "", "out_full": "", "err": ""}
            self.assertEqual(name, "rust-all-final")
            return {"step": name, "ok": True, "rc": 0, "sec": 0,
                    "out": "", "out_full": json.dumps(doc), "err": ""}
        patches = [patch.object(refresh, "BACKEND", root),
                   patch.object(refresh, "QUOTA_HISTORY_ALARM_STORE",
                                str(root / "data/learning/alarms.jsonl")),
                   patch.object(refresh, "DATA", data),
                   patch.object(refresh, "QUOTA_SRC", root / "quota.json"),
                   patch.object(refresh, "QUOTA_LIVE",
                                data / "quota-live.json"),
                   patch.object(refresh, "SCORE_LEDGER_LIVE",
                                data / "score-ledger.json"),
                   patch.object(refresh, "LEDGER_LIVE",
                                data / "ledger-live.json"),
                   patch.object(refresh, "FILE_INDEX_LIVE",
                                data / "file-index-live.json"),
                   patch.object(refresh, "run_step",
                                side_effect=dispatch)]
        if history_py is not None:
            patches.append(patch.object(refresh, "QUOTA_HISTORY_PY",
                                        history_py))
        for p in patches:
            p.start()
        try:
            return refresh._rust_all_final(None, False, early_ok)
        finally:
            for p in reversed(patches):
                p.stop()

    def _quota_doc(self, fetched):
        return {"ok": True, "syncIdentical": True,
                "secretHits": False, "fetched_at": fetched}

    def _live(self, fetched):
        return {"fetched_at": fetched, "generatedAt": fetched,
                "stale": False,
                "providers": [{"provider": "glm", "ok": True,
                               "lanes": [{"remain_week_pct": 42}]}]}

    def test_early_fail_final_quota_ok_registers_once(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            steps = self._final(root, False, self._quota_doc(fetched),
                                self._live(fetched))
            step = [s for s in steps if s["step"] == "quota-rust-all"]
            self.assertEqual(len(step), 1)
            self.assertTrue(step[0]["ok"])
            self.assertEqual(step[0]["quotaHistory"]["status"],
                             "appended")
            hist = root / "data/quota-history.jsonl"
            self.assertEqual(len(hist.read_text().splitlines()), 1)
            # 再跑同快照: 幂等 skipped 不重复 append
            steps = self._final(root, False, self._quota_doc(fetched),
                                self._live(fetched))
            step = [s for s in steps if s["step"] == "quota-rust-all"][0]
            self.assertEqual(step["quotaHistory"]["status"], "skipped")
            self.assertEqual(len(hist.read_text().splitlines()), 1)
            # 早期已成功 (已登记) 终局也成功: 不再登记、无 quota 步
            steps = self._final(root, True, self._quota_doc(fetched),
                                self._live(fetched))
            self.assertNotIn("quota-rust-all",
                             [s["step"] for s in steps])
            self.assertEqual(len(hist.read_text().splitlines()), 1)

    def test_final_register_failure_fail_soft(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            steps = self._final(root, False, self._quota_doc(fetched),
                                self._live(fetched),
                                history_py=root / "no-such.py")
            step = [s for s in steps
                    if s["step"] == "quota-rust-all"][0]
            # 登记失败明标但步 ok 不翻、其余步照常在场
            self.assertTrue(step["ok"])
            self.assertFalse(step["quotaHistory"]["ok"])
            self.assertEqual(step["quotaHistory"]["status"], "failed")
            self.assertTrue(step["quotaHistory"]["alarm"]["ok"])
            self.assertIn("ledger-rust", [s["step"] for s in steps])
            self.assertFalse(
                (root / "data/quota-history.jsonl").exists())

    def test_reconcile_mismatch_not_registered(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            other = (datetime.datetime.now(datetime.timezone.utc)
                     - datetime.timedelta(hours=1)).isoformat()
            steps = self._final(root, False, self._quota_doc(fetched),
                                self._live(other))
            step = [s for s in steps
                    if s["step"] == "quota-rust-all"][0]
            self.assertFalse(step["ok"])
            self.assertFalse(step["quotaHistory"]["ok"])
            self.assertEqual(step["quotaHistory"]["status"], "failed")
            self.assertIn("不一致", step["quotaHistory"]["reason"])
            # 对账不成立未登记同报警不漏报
            self.assertTrue(step["quotaHistory"]["alarm"]["ok"])
            self.assertFalse(
                (root / "data/quota-history.jsonl").exists())

    def test_restore_register_failure_alarms_fail_soft(self):
        # 指南落地29: restore 处 (三处调用点之一) 登记失败同报警
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            steps = self._final(
                root, True, {"ok": False, "fetched_at": fetched},
                self._live(fetched), history_py=root / "no-such.py")
            step = [s for s in steps
                    if s["step"] == "quota-rust-all"][0]
            self.assertTrue(step["ok"])
            self.assertFalse(step["quotaHistory"]["ok"])
            self.assertTrue(step["quotaHistory"]["alarm"]["ok"])
            store = root / "data/learning/alarms.jsonl"
            rec = json.loads(store.read_text().splitlines()[0])
            self.assertEqual(rec["probe"], "quota-history-register")
            self.assertIn(f"fetched_at={fetched}", rec["reading"])


class QuotaHistoryAlarm(unittest.TestCase):
    """指南落地29: 登记失败经 learning_alarms emit 主动报警留痕。
    全隔离临时 store (真 learning_alarms.py), 成功不写、去重
    同 fetched_at+status 只更新 count、报警写失败 fail-soft。"""

    def _fail(self, reason="quota_history.py 不在", status="failed"):
        return {"ok": False, "status": status, "rc": None,
                "reason": reason}

    def test_emit_dedup_and_sanitize(self):
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / "learning/alarms.jsonl"
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            secret = ("token=plainsecretvalue29 "
                      "endpoint=https://secret.example/x "
                      "detail=/home/someone/private")
            r = self._fail(reason=secret)
            a = refresh._alarm_quota_history_failure(
                r, fetched, store=str(store))
            self.assertTrue(a["ok"])
            self.assertFalse(a["duplicate"])
            lines = store.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["probe"], "quota-history-register")
            self.assertEqual(rec["category"], "quota")
            self.assertEqual(rec["severity"], "warning")
            self.assertEqual(rec["status"], "open")
            self.assertIn(f"fetched_at={fetched}", rec["reading"])
            blob = store.read_text(encoding="utf-8") + json.dumps(a)
            for leak in ("plainsecretvalue29", "secret.example",
                         "/home/someone", str(store)):
                self.assertNotIn(leak, blob)
            # 同 fetched_at+status 再报: 指纹去重只更新 count 不建新条
            r2 = self._fail()
            a2 = refresh._alarm_quota_history_failure(
                r2, fetched, store=str(store))
            self.assertTrue(a2["ok"])
            self.assertTrue(a2["duplicate"])
            lines = store.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["count"], 2)
            # 不同快照 fetched_at: 独立事实另建一条
            other = (datetime.datetime.now(datetime.timezone.utc)
                     + datetime.timedelta(hours=1)).isoformat()
            refresh._alarm_quota_history_failure(
                self._fail(), other, store=str(store))
            self.assertEqual(
                len(store.read_text(encoding="utf-8").splitlines()), 2)
            # fetched_at 非 ISO 不回显归 unknown 桶, 同 status 合并
            for bad in ("token=plainsecretvaluebad", None):
                refresh._alarm_quota_history_failure(
                    self._fail(), bad, store=str(store))
            lines = store.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 3)
            self.assertNotIn("plainsecretvaluebad",
                             store.read_text(encoding="utf-8"))
            unknown = [json.loads(x) for x in lines
                       if "fetched_at=unknown" in json.loads(x)["reading"]]
            self.assertEqual(unknown[0]["count"], 2)

    def test_success_no_alarm_and_alarm_failure_fail_soft(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = root / "alarms.jsonl"
            ok = {"ok": True, "status": "appended", "rc": 0}
            self.assertIsNone(refresh._alarm_quota_history_failure(
                ok, store=str(store)))
            self.assertFalse(store.exists())
            self.assertNotIn("alarm", ok)
            # 报警脚本不在: 明标 alarm ok=False 不抛错
            r = self._fail()
            a = refresh._alarm_quota_history_failure(
                r, script=root / "no-such-learning_alarms.py",
                store=str(store))
            self.assertFalse(a["ok"])
            self.assertIn("不在", a["reason"])
            self.assertFalse(store.exists())
            # emit 非0 且 stderr 带敏感串: 脱敏明标不崩不泄漏
            fake = root / "fake_alarms.py"
            fake.write_text(
                "import sys\n"
                "print('token=plainsecretvalueemit "
                "/home/someone/private', file=sys.stderr)\n"
                "sys.exit(1)\n")
            r = self._fail(status="mystery")
            a = refresh._alarm_quota_history_failure(
                r, script=fake, store=str(store))
            self.assertFalse(a["ok"])
            blob = json.dumps(a)
            self.assertNotIn("plainsecretvalueemit", blob)
            self.assertNotIn("/home/someone", blob)
            self.assertNotIn("mystery", blob)


class QuotaHistoryAlarmResolve(unittest.TestCase):
    """指南落地31: 登记成功自动 resolve 本 probe 旧告警。
    全隔离临时 store (真 learning_alarms.py): 失败 emit→成功
    resolve、只关本 probe 不关人工/其他 probe、resolve 失败
    fail-soft、成功无旧条不写垃圾。绝不碰真 store/outbox。"""

    def _records(self, store):
        return [json.loads(x) for x in
                store.read_text(encoding="utf-8").splitlines() if x.strip()]

    def _emit_other(self, store, probe="manual-probe"):
        r = subprocess.run(
            [sys.executable, str(refresh.LEARNING_ALARMS_PY), "emit",
             "--probe", probe, "--reading", "x=1", "--threshold", "x=0",
             "--category", "其他", "--needs", "人工处置",
             "--store", str(store)],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failure_then_success_resolves_only_own_probe(self):
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / "learning/alarms.jsonl"
            now = datetime.datetime.now(datetime.timezone.utc)
            # 两份不同快照登记失败: 两条本 probe 旧告警累积
            for delta in (0, 1):
                fetched = (now + datetime.timedelta(
                    hours=delta)).isoformat()
                refresh._alarm_quota_history_failure(
                    {"ok": False, "status": "failed", "rc": None,
                     "reason": "quota_history.py 不在"},
                    fetched, store=str(store))
            # 人工/其他 probe 告警一条, 绝不许被自动关
            self._emit_other(store)
            recs = self._records(store)
            self.assertEqual(len(recs), 3)
            self.assertTrue(all(r["status"] == "open" for r in recs))
            # 其中一条本 probe 先被人工 ack: 未处置仍应自动关
            own = [r for r in recs
                   if r["probe"] == "quota-history-register"]
            r = subprocess.run(
                [sys.executable, str(refresh.LEARNING_ALARMS_PY), "ack",
                 "--id", own[0]["id"], "--by", "hubu",
                 "--store", str(store)],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            # 登记恢复 (appended): 只关本 probe 两条
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, store=str(store))
            self.assertTrue(ok["ok"])
            self.assertEqual(a, {"ok": True,
                                 "probe": "quota-history-register",
                                 "resolved": 2})
            recs = self._records(store)
            self.assertEqual(len(recs), 3)  # 不新建条目
            for rec in recs:
                if rec["probe"] == "quota-history-register":
                    self.assertEqual(rec["status"], "resolved")
                    self.assertEqual(rec["resolved_by"],
                                     "refresh-quota-history")
                    self.assertIn("登记已恢复", rec["resolution"])
                else:
                    self.assertEqual(rec["status"], "open")
                    self.assertIsNone(rec["resolved_by"])
            # 再成功一轮 (skipped): 无未处置旧条, 不写垃圾不加字段
            before = store.read_bytes()
            ok2 = {"ok": True, "status": "skipped", "rc": 0}
            self.assertIsNone(refresh._resolve_quota_history_alarms(
                ok2, store=str(store)))
            self.assertNotIn("alarmResolve", ok2)
            self.assertEqual(store.read_bytes(), before)

    def test_success_no_old_alarm_no_garbage(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = root / "learning/alarms.jsonl"
            # store 不存在 (从未报警): 不报错、不建文件/目录/字段
            ok = {"ok": True, "status": "appended", "rc": 0}
            self.assertIsNone(refresh._resolve_quota_history_alarms(
                ok, store=str(store)))
            self.assertNotIn("alarmResolve", ok)
            self.assertFalse(store.exists())
            self.assertFalse(store.parent.exists())
            # store 只有他人告警: 不关、不改文件字节
            self._emit_other(store)
            before = store.read_bytes()
            ok = {"ok": True, "status": "skipped", "rc": 0}
            self.assertIsNone(refresh._resolve_quota_history_alarms(
                ok, store=str(store)))
            self.assertEqual(store.read_bytes(), before)
            self.assertEqual(self._records(store)[0]["status"], "open")
            # 登记失败/状态不在成功白名单: 绝不 resolve
            for bad in ({"ok": False, "status": "failed"},
                        {"ok": True, "status": "mystery"}):
                self.assertIsNone(
                    refresh._resolve_quota_history_alarms(
                        bad, store=str(store)))
            self.assertEqual(store.read_bytes(), before)

    def test_resolve_failure_fail_soft(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = root / "alarms.jsonl"
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            refresh._alarm_quota_history_failure(
                {"ok": False, "status": "failed", "rc": None,
                 "reason": "x"}, fetched, store=str(store))
            # 脚本不在: 明标 alarmResolve ok=False, 登记 ok 不翻
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, script=root / "no-such-learning_alarms.py",
                store=str(store))
            self.assertTrue(ok["ok"])
            self.assertFalse(a["ok"])
            self.assertEqual(a["resolved"], 0)
            self.assertIn("不在", a["reason"])
            self.assertEqual(self._records(store)[0]["status"], "open")
            # list 非0 且 stderr 带敏感串: 脱敏明标不崩不泄漏
            fake = root / "fake_alarms.py"
            fake.write_text(
                "import sys\n"
                "print('token=plainsecretvalueresolve "
                "/home/someone/private', file=sys.stderr)\n"
                "sys.exit(1)\n")
            ok = {"ok": True, "status": "skipped", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, script=fake, store=str(store))
            self.assertTrue(ok["ok"])
            self.assertFalse(a["ok"])
            blob = json.dumps(a)
            self.assertNotIn("plainsecretvalueresolve", blob)
            self.assertNotIn("/home/someone", blob)
            self.assertEqual(self._records(store)[0]["status"], "open")
            # 真脚本重试成功: 旧条终被关 (fail-soft 后可恢复)
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, store=str(store))
            self.assertTrue(a["ok"])
            self.assertEqual(a["resolved"], 1)
            self.assertEqual(
                self._records(store)[0]["status"], "resolved")

    def test_partial_resolve_failure_and_dir_store(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            # 目录形 store: 预检与 CLI 同口径取其下 alarms.jsonl
            store_dir = root / "learning"
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            refresh._alarm_quota_history_failure(
                {"ok": False, "status": "failed", "rc": None,
                 "reason": "x"}, fetched, store=str(store_dir))
            store = store_dir / "alarms.jsonl"
            self.assertTrue(store.exists())
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, store=str(store_dir))
            self.assertEqual(a["resolved"], 1)
            self.assertEqual(
                self._records(store)[0]["status"], "resolved")
            # 部分失败: list 给两条本 probe+一条他人, resolve 一成
            # 一败 -> ok=False 明标、resolved 照实计 1、他人不碰
            fake = root / "fake_partial.py"
            fake.write_text(
                "import json, sys\n"
                "if sys.argv[1] == 'list':\n"
                "    print(json.dumps({'ok': True, 'alarms': [\n"
                "        {'id': 'a1', 'probe': 'quota-history-register',"
                " 'status': 'open', 'count': 1,"
                " 'last_seen': '2026-12-20T01:00:00+08:00',"
                " 'reopen_count': 0},\n"
                "        {'id': 'a2', 'probe': 'quota-history-register',"
                " 'status': 'acked', 'count': 2,"
                " 'last_seen': '2026-12-20T02:00:00+08:00',"
                " 'reopen_count': 0},\n"
                "        {'id': 'b1', 'probe': 'manual-probe',"
                " 'status': 'open'},\n"
                "        {'id': 7, 'probe': 'quota-history-register',"
                " 'status': 'open'}]}))\n"
                "elif 'a1' in sys.argv:\n"
                "    assert '--expect-count' in sys.argv\n"
                "    print(json.dumps({'ok': True, 'changed': False,"
                " 'already_resolved': False}))\n"
                "else:\n"
                "    print('resolve boom', file=sys.stderr)\n"
                "    sys.exit(1)\n")
            ok = {"ok": True, "status": "skipped", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, script=fake, store=str(store))
            self.assertTrue(ok["ok"])  # 不翻登记 ok
            self.assertFalse(a["ok"])
            self.assertEqual(a["resolved"], 1)
            self.assertIn("resolve boom", a["reason"])
            # id 畸形的本 probe 条 fail-closed 计 skippedInvalid
            self.assertEqual(a["skippedInvalid"], 1)

    def test_cas_changed_and_malformed_snapshot(self):
        # 指南落地32: list 快照后同指纹新失败 (duplicate/reopen)
        # CAS changed 不误关不计 resolved; 快照字段畸形
        # fail-closed 明标 skippedInvalid 不无条件关
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            real = str(refresh.LEARNING_ALARMS_PY)

            def wrapper(store, mode):
                # list 先取真快照, 再注入窗内新失败, 回旧快照;
                # resolve 直通真脚本 (带 CAS 条件)
                p = root / f"wrap_{mode}.py"
                p.write_text(
                    "import json, subprocess, sys\n"
                    f"REAL={real!r}; STORE={str(store)!r}\n"
                    "def call(*a):\n"
                    "    return subprocess.run([sys.executable, REAL,"
                    " *a, '--store', STORE], capture_output=True,"
                    " text=True)\n"
                    "if sys.argv[1] == 'list':\n"
                    "    r = call('list'); snap = r.stdout\n"
                    "    aid = json.loads(snap)['alarms'][0]['id']\n"
                    + ("    call('emit', '--probe',"
                       " 'quota-history-register', '--reading',"
                       f" 'status=failed fetched_at={fetched}', '--threshold',"
                       " 'appended|skipped', '--category', '额度',"
                       " '--needs', '户部核')\n"
                       if mode == "duplicate" else
                       "    call('emit', '--probe',"
                       " 'quota-history-register', '--reading',"
                       f" 'status=failed fetched_at={fetched}', '--threshold',"
                       " 'appended|skipped', '--category', '额度',"
                       " '--needs', '户部核')\n"
                       "    call('resolve', '--id', aid, '--by',"
                       " 'hubu', '--resolution', '已处置')\n"
                       if mode == "both" else
                       "    call('resolve', '--id', aid, '--by',"
                       " 'hubu', '--resolution', '已处置')\n"
                       if mode == "already" else
                       "    call('resolve', '--id', aid, '--by',"
                       " 'hubu', '--resolution', '已处置')\n"
                       "    call('emit', '--probe',"
                       " 'quota-history-register', '--reading',"
                       f" 'status=failed fetched_at={fetched}', '--threshold',"
                       " 'appended|skipped', '--category', '额度',"
                       " '--needs', '户部核')\n")
                    + "    print(snap)\n"
                    "else:\n"
                    "    r = call(*sys.argv[1:])\n"
                    "    print(r.stdout); sys.exit(r.returncode)\n")
                return p

            for mode in ("duplicate", "reopen", "both", "already"):
                store = root / mode / "alarms.jsonl"
                refresh._alarm_quota_history_failure(
                    {"ok": False, "status": "failed", "rc": None,
                     "reason": "x"}, fetched, store=str(store))
                ok = {"ok": True, "status": "appended", "rc": 0}
                a = refresh._resolve_quota_history_alarms(
                    ok, script=wrapper(store, mode), store=str(store))
                rec = self._records(store)[0]
                if mode in ("duplicate", "reopen"):
                    # 全 changed: ok True (预期保护) 但 resolved=0
                    # 明标 skippedChanged+别名 skippedCasMismatch
                    # (指南39 消歧), 绝不报已关; 记录仍 open
                    self.assertEqual(a, {"ok": True,
                                         "probe":
                                             "quota-history-register",
                                         "resolved": 0,
                                         "skippedChanged": 1,
                                         "skippedCasMismatch": 1},
                                     mode)
                    self.assertEqual(rec["status"], "open", mode)
                    if mode == "duplicate":
                        self.assertEqual(rec["count"], 2)
                    else:
                        self.assertEqual(rec["reopen_count"], 1)
                    # 下轮成功以新快照重试: 正常关
                    ok = {"ok": True, "status": "skipped", "rc": 0}
                    a = refresh._resolve_quota_history_alarms(
                        ok, store=str(store))
                    self.assertEqual(a["resolved"], 1, mode)
                    self.assertNotIn("skippedChanged", a)
                    self.assertEqual(
                        self._records(store)[0]["status"],
                        "resolved")
                elif mode == "both":
                    # 指南39 双真: 单计不混 skippedChanged (不误示
                    # 仍 open 待重试), 不计 resolved 冒充本轮关
                    self.assertEqual(
                        a, {"ok": True,
                            "probe": "quota-history-register",
                            "resolved": 0,
                            "skippedChangedAlreadyResolved": 1,
                            "skippedCasMismatchAlreadyResolved": 1},
                        mode)
                    self.assertEqual(
                        (rec["status"], rec["resolved_by"]),
                        ("resolved", "hubu"))
                else:  # already: 仅他人已关明标, 不冒充 resolved
                    self.assertEqual(
                        a, {"ok": True,
                            "probe": "quota-history-register",
                            "resolved": 0,
                            "skippedAlreadyResolved": 1}, mode)
                    self.assertEqual(
                        (rec["status"], rec["resolved_by"]),
                        ("resolved", "hubu"))
            # 畸形快照字段 (缺 count/负 reopen/坏 last_seen):
            # fail-closed 不关、ok=False 明标 skippedInvalid
            store = root / "bad" / "alarms.jsonl"
            refresh._alarm_quota_history_failure(
                {"ok": False, "status": "failed", "rc": None,
                 "reason": "x"}, fetched, store=str(store))
            fake = root / "fake_bad_snap.py"
            fake.write_text(
                "import json, sys\n"
                "print(json.dumps({'ok': True, 'alarms': [\n"
                " {'id': 'x1', 'probe': 'quota-history-register',"
                "  'status': 'open', 'last_seen': '不是时间',"
                "  'reopen_count': -1},\n"
                " {'id': 'x2', 'probe': 'quota-history-register',"
                "  'status': 'acked', 'count': True,"
                "  'last_seen': '2026-12-20T01:00:00+08:00',"
                "  'reopen_count': 0}]}))\n")
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, script=fake, store=str(store))
            self.assertTrue(ok["ok"])
            self.assertFalse(a["ok"])
            self.assertEqual((a["resolved"], a["skippedInvalid"]),
                             (0, 2))
            self.assertIn("fail-closed", a["reason"])
            # 指南落地34: reason 脱敏不得把字段名打成 count[path]
            self.assertIn("count、last_seen、reopen_count", a["reason"])
            self.assertNotIn("[path]", a["reason"])
            self.assertEqual(
                self._records(store)[0]["status"], "open")

    def test_invalid_snapshot_escalation_alarm(self):
        # 指南落地37: skippedInvalid>0 须 emit invalid-snapshot
        # 升级告警 (去重), invalid 消失下轮一并自动关升级条。
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = root / "alarms.jsonl"
            fetched = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
            refresh._alarm_quota_history_failure(
                {"ok": False, "status": "failed", "rc": None,
                 "reason": "x"}, fetched, store=str(store))
            real = str(refresh.LEARNING_ALARMS_PY)
            wrap = root / "wrap_invalid.py"
            wrap.write_text(
                "import json, subprocess, sys\n"
                f"REAL={real!r}; STORE={str(store)!r}\n"
                "def call(*a):\n"
                "    return subprocess.run([sys.executable, REAL, *a,"
                " '--store', STORE], capture_output=True, text=True)\n"
                "if sys.argv[1] == 'list':\n"
                "    doc = json.loads(call('list').stdout)\n"
                "    for a in doc['alarms']:\n"
                "        if a.get('reading') != 'invalid-snapshot':\n"
                "            a['count'] = True\n"
                "    print(json.dumps(doc))\n"
                "else:\n"
                "    r = call(*sys.argv[1:])\n"
                "    print(r.stdout); sys.exit(r.returncode)\n")
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, script=wrap, store=str(store))
            self.assertTrue(ok["ok"])
            self.assertFalse(a["ok"])
            self.assertEqual(a["skippedInvalid"], 1)
            self.assertEqual(a["invalidEscalation"],
                             {"ok": True,
                              "probe": "quota-history-register",
                              "reading": "invalid-snapshot",
                              "duplicate": False})
            esc = [r for r in self._records(store)
                   if r["reading"] == "invalid-snapshot"]
            self.assertEqual((len(esc), esc[0]["status"],
                              esc[0]["severity"], esc[0]["count"]),
                             (1, "open", "critical", 1))
            # 持续 invalid: 去重 count=2 不建第二条
            ok = {"ok": True, "status": "appended", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, script=wrap, store=str(store))
            self.assertTrue(a["invalidEscalation"]["duplicate"])
            esc = [r for r in self._records(store)
                   if r["reading"] == "invalid-snapshot"]
            self.assertEqual((len(esc), esc[0]["count"]), (1, 2))
            # invalid 消失: 旧条与升级条一并自动关
            ok = {"ok": True, "status": "skipped", "rc": 0}
            a = refresh._resolve_quota_history_alarms(
                ok, store=str(store))
            self.assertEqual(a["resolved"], 2)
            self.assertNotIn("invalidEscalation", a)
            self.assertTrue(all(r["status"] == "resolved"
                                for r in self._records(store)))

    def test_invalid_escalation_malformed_meta_alarm(self):
        # 指南落地40: 升级条自身快照畸形须明标 ok=False+计数并发
        # 二级 meta (去重), 修复后一并关; meta 自身畸形明标不假
        # 绿不三级; invalid 并存时原条未 emit 原因明标。
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)

            def emit(store, reading):
                r = subprocess.run(
                    [sys.executable, str(refresh.LEARNING_ALARMS_PY),
                     "emit", "--probe", "quota-history-register",
                     "--reading", reading, "--threshold", "invalid=0",
                     "--category", "其他", "--severity", "critical",
                     "--immediate", "--needs", "核畸形",
                     "--store", str(store)],
                    capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

            def corrupt(store, reading, **kw):
                rows = self._records(store)
                for r in rows:
                    if r["reading"] == reading:
                        r.update(kw)
                store.write_text(
                    "".join(json.dumps(r, ensure_ascii=False) + "\n"
                            for r in rows), encoding="utf-8")

            def resolve(store):
                ok = {"ok": True, "status": "appended", "rc": 0}
                return refresh._resolve_quota_history_alarms(
                    ok, store=str(store))

            store = root / "alarms.jsonl"
            emit(store, "invalid-snapshot")
            corrupt(store, "invalid-snapshot", count="bad-count")
            a = resolve(store)
            self.assertIsNotNone(a)  # 不 return None 假绿
            self.assertFalse(a["ok"])
            self.assertEqual(a["skippedInvalidEscalation"], 1)
            self.assertNotIn("skippedInvalid", a)
            self.assertEqual(a["invalidEscalationMeta"],
                             {"ok": True,
                              "probe": "quota-history-register",
                              "reading": "invalid-snapshot-meta",
                              "duplicate": False})
            self.assertNotIn("bad-count",
                             json.dumps(a, ensure_ascii=False))
            meta = [r for r in self._records(store)
                    if r["reading"] == "invalid-snapshot-meta"]
            self.assertEqual((len(meta), meta[0]["status"],
                              meta[0]["severity"]),
                             (1, "open", "critical"))
            # 持续畸形: meta 去重 count=2 不建第二条
            a = resolve(store)
            self.assertFalse(a["ok"])
            self.assertTrue(a["invalidEscalationMeta"]["duplicate"])
            meta = [r for r in self._records(store)
                    if r["reading"] == "invalid-snapshot-meta"]
            self.assertEqual((len(meta), meta[0]["count"]), (1, 2))
            # 修复升级条: meta+升级条一并关、形状恢复正常
            corrupt(store, "invalid-snapshot", count=1)
            a = resolve(store)
            self.assertEqual(a, {"ok": True,
                                 "probe": "quota-history-register",
                                 "resolved": 2})
            self.assertTrue(all(r["status"] == "resolved"
                                for r in self._records(store)))
            # invalid + 升级条 reopen 字符串并存: 两计数明标、
            # 原条未 emit 原因明标、meta 照发不崩
            store = root / "both.jsonl"
            emit(store, "register-failed")
            corrupt(store, "register-failed", count=True)
            emit(store, "invalid-snapshot")
            corrupt(store, "invalid-snapshot", reopen_count="bad")
            a = resolve(store)
            self.assertFalse(a["ok"])
            self.assertEqual((a["skippedInvalid"],
                              a["skippedInvalidEscalation"]), (1, 1))
            self.assertFalse(a["invalidEscalation"]["ok"])
            self.assertIn("畸形", a["invalidEscalation"]["reason"])
            self.assertTrue(a["invalidEscalationMeta"]["ok"])
            self.assertEqual(
                [r for r in self._records(store)
                 if r["reading"] == "invalid-snapshot"][0]["count"],
                1)
            # meta 自身畸形: 明标 ok=False 不假绿、不三级新条
            store = root / "meta-bad.jsonl"
            emit(store, "invalid-snapshot-meta")
            corrupt(store, "invalid-snapshot-meta", count=-1)
            a = resolve(store)
            self.assertIsNotNone(a)
            self.assertFalse(a["ok"])
            self.assertEqual(a["skippedInvalidEscalationMeta"], 1)
            self.assertNotIn("skippedInvalid", a)
            self.assertEqual(len(self._records(store)), 1)
            self.assertEqual(self._records(store)[0]["status"],
                             "open")
