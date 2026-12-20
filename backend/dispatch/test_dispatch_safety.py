import unittest
from unittest.mock import patch
import subprocess
import dispatch


class DispatchSafety(unittest.TestCase):
    def test_sensitive_never_falls_back_to_unverified_retention(self):
        state = {'parked': {}, 'usage': {}}
        self.assertIsNone(dispatch.pick(['unknown-free'], state, True))
        self.assertEqual(dispatch.pick(['unknown-free'], state, False), 'unknown-free')
        verified = next(iter(dispatch.ZERO_RETENTION))
        self.assertEqual(dispatch.pick(['unknown-free', verified], state, True), verified)

    def run_batch(self, tasks, models, runner, state=None):
        state = state if state is not None else {'parked': {}, 'usage': {}}
        return dispatch.dispatch_batch(tasks, models, state, runner=runner, persist=lambda s: None, stagger=0), state

    def test_shared_limit_prevents_queued_calls(self):
        calls = []
        def runner(task, model):
            calls.append(task['id'])
            return {'id': task['id'], 'ok': False, 'limited': True}
        tasks = [{'id': str(i), 'prompt': 'test'} for i in range(5)]
        with patch.object(dispatch, 'OWN_BUCKET', set()):
            results, state = self.run_batch(tasks, ['a-free', 'b-free'], runner)
        self.assertEqual(calls, ['0'])
        self.assertEqual(results[0]['state'], 'needs_review')
        self.assertTrue(all(r['state'] == 'resource_waiting' for r in results[1:]))
        self.assertIn('shared', state['parked'])

    def test_safe_retry_uses_distinct_pool(self):
        calls = []
        def runner(task, model):
            calls.append(model)
            return {'id': task['id'], 'ok': model == 'b-free', 'limited': model == 'a-free'}
        with patch.object(dispatch, 'OWN_BUCKET', {'a-free'}):
            results, state = self.run_batch([{'id': '1', 'prompt': 'x', 'retry_safe': True}], ['a-free', 'b-free'], runner)
        self.assertEqual(calls, ['a-free', 'b-free'])
        self.assertEqual(results[0]['state'], 'completed')
        self.assertEqual(len(results[0]['attempts']), 2)
        self.assertIn('a-free', state['parked'])

    def test_no_replay_of_ambiguous_run(self):
        calls = []
        def runner(task, model):
            calls.append(model)
            return {'ok': False, 'limited': True}
        with patch.object(dispatch, 'OWN_BUCKET', {'a-free'}):
            results, _ = self.run_batch([{'id': '1', 'prompt': 'x'}], ['a-free', 'b-free'], runner)
        self.assertEqual(calls, ['a-free'])
        self.assertEqual(results[0]['state'], 'needs_review')

    def test_existing_cooldown_and_recovery(self):
        state = {'parked': {'shared': 200}, 'usage': {}}
        with patch.object(dispatch.time, 'time', return_value=100), patch.object(dispatch, 'OWN_BUCKET', set()):
            self.assertIsNone(dispatch.pick(['a-free'], state, False))
        with patch.object(dispatch.time, 'time', return_value=200), patch.object(dispatch, 'OWN_BUCKET', set()):
            self.assertEqual(dispatch.pick(['a-free'], state, False), 'a-free')

    def test_duplicate_ids_rejected_before_run(self):
        t = {'id': '1', 'prompt': 'x'}
        with self.assertRaises(ValueError):
            self.run_batch([t, t], ['a-free'], lambda *_: self.fail('should not run'))

    def test_successful_response_mentions_429(self):
        with patch.object(dispatch.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'HTTP 429 explanation', '')):
            result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
        self.assertTrue(result['ok'])
        self.assertFalse(result['limited'])

    def test_sensitive_retry_cannot_fallback_to_unknown(self):
        verified = next(iter(dispatch.ZERO_RETENTION))
        calls = []
        def runner(task, model):
            calls.append(model)
            return {'ok': False, 'limited': True}
        with patch.object(dispatch, 'OWN_BUCKET', {verified}):
            results, _ = self.run_batch([{'id': '1', 'prompt': 'x', 'sensitive': True, 'retry_safe': True}],
                                        [verified, 'unknown-free'], runner)
        self.assertEqual(calls, [verified])
        self.assertEqual(results[0]['state'], 'resource_waiting')

    def test_empty_content_is_failure_not_crash(self):
        # 邮箱意见P2 条目22：模型无输出 rc=0 记失败不崩、tail 明标。
        # 刑部复核维持条件：纯任一 Cf 类字符输出同样 empty 失败
        for stdout, stderr in [('', ''), ('  \n', ''), (None, None),
                               ('\u200b\ufeff', ''), (' \u200b ', ''),
                               ('\u200c', ''), ('\u200d', ''), ('\u2060', ''),
                               ('\u00ad', ''), ('\u180e', ''), ('\u2064', ''),
                               ('', ' \u2060\u00ad\n'), ('\u061c', '')]:
            cp = subprocess.CompletedProcess([], 0, stdout or '', stderr or '')
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertFalse(result['ok'])
            self.assertIn('empty content', result['tail'])

    def test_invisible_mn_lo_so_pure_output_is_empty(self):
        # 邮箱意见P3：纯 Mn/Lo/So 隐形输出同样 empty 失败
        for s in ('\u034f', '\ufe0f', '\u3164', '\u115f', '\uffa0',
                  '\u2800', '\ufffc', '\U000e0100', ' \u3164\ufe0f ',
                  '\x07'):
            cp = subprocess.CompletedProcess([], 0, s, '')
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertFalse(result['ok'], repr(s))
            self.assertIn('empty content', result['tail'], repr(s))

    def test_unassigned_cn_pure_output_is_empty(self):
        # 邮箱意见P4：纯 Cn 未分配码位输出同样 empty；Co 私用不删
        for s in ('\u0378', '\u038b', '\ufffe', '\U000e0002',
                  ' \u0378\uffff '):
            cp = subprocess.CompletedProcess([], 0, s, '')
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertFalse(result['ok'], repr(s))
            self.assertIn('empty content', result['tail'], repr(s))
        for prompt in ('\u0378', ' \ufffe '):
            with self.assertRaises(ValueError):
                self.run_batch([{'id': '1', 'prompt': prompt}], ['a-free'],
                               lambda *_: self.fail('should not run'))
        for s in ('\ue000', '\uf8ff真内容', 'cafe\u0301'):
            cp = subprocess.CompletedProcess([], 0, s, '')
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertTrue(result['ok'], repr(s))

    def test_confusable_text_not_empty(self):
        # 邮箱意见P5：同形字是可见文字，折叠副本判空不得误判
        # empty；café/中文/emoji 同样不误伤，tail 原文不改。
        for s in ('prob\u0435', '\u043f\u0440\u0438\u0432\u0435\u0442', 'caf\u00e9', '真内容\u2764\ufe0f'):
            cp = subprocess.CompletedProcess([], 0, s, '')
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertTrue(result['ok'], repr(s))
            self.assertIn(s, result['tail'])

    def test_diacritic_fold_parity_not_empty(self):
        # 邮箱意见P7：dispatch 判空副本与 score_ledger 同口径折叠
        # 带音标拉丁（prob\u00e9->probe/caf\u00e9->cafe），可见文字不误判
        # empty、tail 原文不改；\u00f8 无 NFD 分解不折。
        self.assertEqual(dispatch._fold_diacritics("prob\u00e9"), "probe")
        self.assertEqual(dispatch._fold_diacritics("caf\u00e9"), "cafe")
        self.assertEqual(dispatch._fold_diacritics("pr\u00f8be"), "pr\u00f8be")
        for s in ("prob\u00e9", "caf\u00e9", "r\u00e9sum\u00e9"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p8_confusable_expansion_parity_not_empty(self):
        # 邮箱意见P8：同形表扩充与 score_ledger 同口径（逐位字形
        # 形近集：西里尔/希腊/亚美尼亚/科普特/格鲁吉亚/切罗基），
        # dispatch 只动判空副本——折叠后仍可见文字不误判 empty、
        # tail 原文不改；真外来词/中文/café 不误伤。dispatch 无
        # 枚举判定，exact0 收窄/跨脚本守卫无对应分支（P7 复核同）。
        for src in ("\u0440\u0433\u043e\u044c\u0435",      # ргоье
                    "\u03c1\u03b3\u03bf\u03b2\u03b5",      # ργοβε
                    "\u0583\u0580\u0585\u0562\u0565",      # փրօբե
                    "\u2ca3\u2c85\u2c9f\u2c83\u2c89",      # ⲣⲅⲟⲃⲉ
                    "\u10de\u10e0\u10dd\u10d1\u10d4",      # პრობე
                    "\u13e2\u13d2\u13eb\u13cf\u13ac"):     # ᏢᏒᏫᏏᎬ
            self.assertEqual(dispatch._fold_confusables(src.lower()),
                             "probe", repr(src))
        for s in ("\u0562\u0561\u0580\u0587",   # բարև
                  "\u2c81\u2c83\u2c85\u2c87\u2c89",  # ⲁⲃⲅⲇⲉ
                  "caf\u00e9", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p9_stroke_glyph_fold_parity_not_empty(self):
        # 邮箱意见P9：拉丁扩展/IPA 划线钩转位字形同形表与
        # score_ledger 同口径同扩；dispatch 只动判空副本，折叠
        # 后仍可见文字不误判 empty、tail 原文不改。dispatch 无
        # 枚举判定，other 桶细分无对应分支（同 P8 口径）。
        self.assertEqual(
            dispatch._fold_confusables(
                "\u01a5\u027c\u0275\u0180\u0247"), "probe")  # ƥɼɵƀɇ
        self.assertEqual(
            dispatch._fold_confusables(
                "\u01ad\u027c\u0289\u025b"), "true")  # ƭɼʉɛ
        for s in ("\u01a5\u027c\u0275\u0180\u0247", "caf\u00e9", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p10_turned_glyph_fold_parity_not_empty(self):
        # 邮箱意见P10：IPA 转位/钩集成组同形表与 score_ledger
        # 同口径同扩（þɹɔɓɘ/ʇɹʉɛ）；dispatch 只动判空副本，
        # 折叠后仍可见文字不误判 empty、tail 原文不改。
        # dispatch 无枚举判定，_script_of 细分无对应分支。
        self.assertEqual(
            dispatch._fold_confusables(
                "\u00fe\u0279\u0254\u0253\u0258"), "probe")  # þɹɔɓɘ
        self.assertEqual(
            dispatch._fold_confusables(
                "\u0287\u0279\u0289\u025b"), "true")  # ʇɹʉɛ
        for s in ("\u00fe\u0279\u0254\u0253\u0258", "caf\u00e9", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p11_multi_reading_fold_parity_not_empty(self):
        # 邮箱意见P11：æ/ß 多读法表与连字展开/ʘǀǃ 字形折叠
        # 与 score_ledger 同口径同扩（AST 逐字一致亲核见施工
        # 报告）；dispatch 只动判空副本，折叠后仍可见文字不
        # 误判 empty、tail 原文不改。dispatch 无枚举判定，
        # _fold_matches/_script_of 无对应分支（同 P8-P10 口径）。
        self.assertEqual(dispatch._fold_confusables(
            "\u00fe\u0279\u0254\u00df\u0258"), "probe")  # þɹɔßɘ ß=b
        self.assertEqual(dispatch._fold_confusables(
            "\u02a3\u02a4\u02a5\u02a6\u02a7"), "dzdzdztsts")  # 连字展开
        self.assertEqual(dispatch._CONFUSABLE_MULTI["\u00e6"], ("a", "e"))
        self.assertEqual(dispatch._CONFUSABLE_MULTI["\u00df"], ("b", "s"))
        self.assertTrue(dispatch._fold_matches(
            "\u028f\u0258\u00df", "yes"))  # ʏɘß ß=s
        for s in ("\u00fe\u0279\u0254\u00df\u0258", "stra\u00dfe",
                  "\u01c3Kung", "caf\u00e9", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p12_stroke_and_small_cap_turned_fold_parity_not_empty(self):
        # 邮箱意见P12: 划线集+小体转位集与 score_ledger
        # 同口径同扩 (AST 逐字一致亲核见施工报告); 只动
        # 判空副本, 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables(
            "\u0142\u0167\u01e5\u2c65\u2c66\u0111\u0138"), "ltgatdk")
        self.assertEqual(dispatch._fold_confusables(
            "\u1d09\u1d7d\ua751\u1d03\u1d08\u1d0c\u1d0e\u1d10\u1d19\u1d77\u1d7b\u1d7e"), "ippbelnorgiu")
        self.assertEqual(dispatch._fold_confusables(
            "\u0111\u0138\u1d06\u1d91\ua741\ua745\ua793\ua799\ua757\u2c73\u1d23\u2c68"), "dkddkkcfqwzh")
        self.assertEqual(dispatch._CONFUSABLE_MULTI["\u1d01"], ("a", "e"))
        self.assertEqual(dispatch._CONFUSABLE_MULTI["\u1d02"], ("a", "e"))
        self.assertTrue(dispatch._fold_matches(
            "\u00fe\u0279\u0254\u0253\u1d01", "probe"))  # ᴁ=e
        for s in ("\u0142\u00f3d\u017a", "ma\u0142pa",
                  "\u0111i", "caf\u00e9", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p13_medieval_insular_stroke_fold_parity_not_empty(self):
        # 邮箱意见P13: 中世纪/岛体/斜划线集与 score_ledger
        # 同口径同扩 (AST 逐字一致亲核见施工报告); 只动判空
        # 副本, 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables(
            "\u2c71\ua7b5\ua7fa\ua7fc\ua7fe\ua74f\ua7b7\ua783\ua785\ua787"),
            "vbmpioorst")
        self.assertEqual(dispatch._fold_confusables(
            "\ua747\ua749\ua74b\ua74d\ua7a1\ua7a5\ua7a7\ua7a9\ua7c1\ua7ca\ua7d7\ua7d9\ua7d1"),
            "lloognrsosssg")
        self.assertEqual(dispatch._fold_confusables(
            "\ua77a\ua7c3\ua7c8\ua7f6"), "dwdh")
        self.assertTrue(dispatch._fold_matches(
            "\ua7fc\ua783\ua7c1\ua7b5\u0258", "probe"))
        for s in ("\u0142\u00f3d\u017a", "\u0141\u00f3d\u017a",
                  "ma\u0142pa", "\u0111akovo", "stra\u00dfe",
                  "caf\u00e9", "\u00feing", "\u01c3Kung",
                  "\u0153uvre", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p14_flourish_blackletter_midtilde_fold_parity_not_empty(self):
        # 邮箱意见P14: 花饰/尾饰/黑体/中划线/侧位集 38 字与
        # score_ledger 同口径同扩 (AST 逐字一致亲核见施工报告);
        # 只动判空副本, 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables(
            "\ua753\ua755\ua75b\ua75f\ua769\ua797\ua791\uab33\uab34\uab3a\uab3b\uab3d\uab3e"), "pprvvbneemnoo")
        self.assertEqual(dispatch._fold_confusables(
            "\uab3f\uab45\uab47\uab49\uab4b\uab4e\uab52\uab5a\u2c61\u2c74\u2c78\u2c7a\u1d11"), "orrrruuylveoo")
        self.assertEqual(dispatch._fold_confusables(
            "\u1d12\u1d6c\u1d6f\u1d70\u1d71\u1d74\u1d75\u1d79\ua76b\ua76d\uab62\uab63"), "obmnpstgtsoo")
        self.assertTrue(dispatch._fold_matches(
            "\u1d71\uab4b\uab63\ua797\u2c78", "probe"))
        for s in ("\u0142\u00f3d\u017a", "\u0141\u00f3d\u017a",
                  "ma\u0142pa", "\u0111akovo", "stra\u00dfe",
                  "caf\u00e9", "\u00feing", "\u01c3Kung",
                  "\u0153uvre", "真内容"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p15_blackletter_hooktail_fold_parity_not_empty(self):
        # 邮箱意见P15: 41 字+双读法多读法表+ẚ/ŀ/Ŀ 预映射与
        # score_ledger 同口径同扩 (AST 逐字一致亲核见施工报告);
        # 只动判空副本, 折叠/预映射后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables(
            "\uab32\u1d92\uab61\uab30\uab31\uab64\u1d8f\uab36\u1d83\uab37\uab38\uab39\u1d85\ua78e"), "eeieaaaagglllll")
        self.assertEqual(dispatch._fold_confusables(
            "\uab3c\u1d87\uab46\uab48\uab4c\u1d89\uab68\u1d16\u1d17\uab40\u2c77\uab4f\u1d1d\u1d8c"), "nnrrrrrroooeouuv")
        self.assertEqual(dispatch._fold_confusables(
            "\u1efd\ua761\u1d80\u1d88\u1d86\u1d1f\u1d96\ua7bd\u1d99\u1d8a\u1e9d\uab4d\u1eff"), "vvybpmmiiusssy")
        for c, tgt in (("\uab48", "rr"), ("\ua761", "vy"),
                       ("\uab40", "oe"), ("\uab61", "ie"),
                       ("\ua761", "y"), ("\uab40", "e"), ("\uab61", "i")):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(dispatch._pre_nfkc("\u1e9a\u0140\u013f"), "all")
        for s in ("\u0142\xf3d\u017a", "\u0141\xf3d\u017a", "ma\u0142pa", "\u0111akovo", "stra\xdfe", "caf\xe9", "\xfeing", "\u01c3Kung", "\u0153uvre", "\u017c\xf3\u0142ty", "paral\xb7lel", "\u1e9a", "\u0140", "\u771f\u5185\u5bb9"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p16_sideways_modifier_fold_parity_not_empty(self):
        # 邮箱意见P16: 18 字+双读法多读法表与 score_ledger
        # 同口径同扩 (AST 逐字一致亲核见施工报告); ᴯ/ᴻ
        # lower 不变形原形入表折 b/n; 只动判空副本, 折叠后
        # 可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables("\u1d1e\u1d2f\u1d3b\u1d4e\u1d73\u1d93\u1d94\u1d97\u1e9c"), "ubnireeos")
        self.assertEqual(dispatch._fold_confusables("\ua77f\ua7bb\ua7bf\ua7f7\uab43\uab44\uab4a\ua7fd\ua7ff"), "gauioeoerrmm")
        for c, tgt in (("\uab4a", "r"), ("\uab4a", "rr"), ("\uab43", "o"), ("\uab43", "e"), ("\uab43", "oe"), ("\uab44", "o"), ("\uab44", "e"), ("\uab44", "oe")):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for s in ("\u0142\xf3d\u017a", "\u0141\xf3d\u017a", "ma\u0142pa", "\u0111akovo", "stra\xdfe", "caf\xe9", "\xfeing", "\u01c3Kung", "\u0153uvre", "\u017c\xf3\u0142ty", "paral\xb7lel", "il\xb7lusi\xf3", "l\xb7l", "col\xb7lecci\xf3", "\uab4a\uab4a\uab4a", "\uab43\uab43\uab43", "\uab44\uab44\uab44", "\u771f\u5185\u5bb9"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p17_ligature_fold_parity_not_empty(self):
        # 邮箱意见P17: 18 合字+16 字双读法多读法表与
        # score_ledger 同口径同扩 (AST 逐字一致亲核见施工
        # 报告); 只动判空副本, 折叠后可见不误判 empty、
        # tail 原文不改。
        self.assertEqual(dispatch._fold_confusables("\uab41\uab42\uab50\uab51\u1d6b\ua79b\ua79d\ua79f\ua75d"), "oeoeuiuiueaeoeuer")
        self.assertEqual(dispatch._fold_confusables("\ua733\ua735\ua737\ua739\ua73d\ua7d3\ua7d5\u1d7a\u1d29"), "aaaoauavayppppthp")
        for c, tgt in (("\uab41", "o"), ("\uab41", "e"), ("\uab41", "oe"), ("\uab42", "o"), ("\uab42", "e"), ("\uab42", "oe"), ("\uab50", "u"), ("\uab50", "i"), ("\uab50", "ui"), ("\uab51", "u"), ("\uab51", "i"), ("\uab51", "ui"), ("\u1d6b", "u"), ("\u1d6b", "e"), ("\u1d6b", "ue"), ("\ua79b", "a"), ("\ua79b", "e"), ("\ua79b", "ae"), ("\ua79d", "o"), ("\ua79d", "e"), ("\ua79d", "oe"), ("\ua79f", "u"), ("\ua79f", "e"), ("\ua79f", "ue"), ("\ua733", "a"), ("\ua733", "aa"), ("\ua735", "a"), ("\ua735", "o"), ("\ua735", "ao"), ("\ua737", "a"), ("\ua737", "u"), ("\ua737", "au"), ("\ua739", "a"), ("\ua739", "v"), ("\ua739", "av"), ("\ua73d", "a"), ("\ua73d", "y"), ("\ua73d", "ay"), ("\ua7d3", "p"), ("\ua7d3", "pp"), ("\ua7d5", "p"), ("\ua7d5", "pp"), ("\u1d7a", "t"), ("\u1d7a", "th")):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (("\uab41", "a"), ("\uab50", "e"), ("\ua733", "ao"), ("\ua7d5", "b"), ("\u1d7a", "s"), ("\ua73d", "v")):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for s in ("\u0142\xf3d\u017a", "\u0141\xf3d\u017a", "ma\u0142pa", "\u0111akovo", "stra\xdfe", "caf\xe9", "\xfeing", "\u01c3Kung", "\u0153uvre", "\u017c\xf3\u0142ty", "s\u0142owo", "\u0111i", "paral\xb7lel", "il\xb7lusi\xf3", "l\xb7l", "col\xb7lecci\xf3", "\uab41\uab41\uab41", "\ua733\ua733\ua733", "\ua7d5\ua7d5\ua7d5", "\uab50\uab50\uab50", "\u771f\u5185\u5bb9"):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p18_abbrev_fold_parity_not_empty(self):
        # 邮箱意见P18: 18 字+12 字多读法 (含 ꝯ 合并读法/
        # ʍ (w,m)) 多读法表与 score_ledger 同口径同扩 (AST
        # 逐字一致亲核见施工报告); 只动判空副本, 折叠后
        # 可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('\ua73b\ua78c\u1d27\u1d28\u1d2a\u1d2b\ua770\ua772\ua773'), 'avylnyluslummum')
        self.assertEqual(dispatch._fold_confusables('\ua774\ua775\ua777\ua778\ua76f\ua729\uab60\uab67\uab69'), 'numrumtumumcontzetsm')
        for c, tgt in (('\ua73b', 'a'), ('\ua73b', 'v'), ('\ua73b', 'av'), ('\ua78c', 'y'), ('\u1d27', 'l'), ('\u1d28', 'n'), ('\u1d2a', 'y'), ('\u1d2b', 'l'), ('\ua770', 'u'), ('\ua770', 's'), ('\ua770', 'us'), ('\ua772', 'l'), ('\ua772', 'u'), ('\ua772', 'm'), ('\ua772', 'lum'), ('\ua773', 'm'), ('\ua773', 'u'), ('\ua773', 'mum'), ('\ua774', 'n'), ('\ua774', 'u'), ('\ua774', 'm'), ('\ua774', 'num'), ('\ua775', 'r'), ('\ua775', 'u'), ('\ua775', 'm'), ('\ua775', 'rum'), ('\ua777', 't'), ('\ua777', 'u'), ('\ua777', 'm'), ('\ua777', 'tum'), ('\ua778', 'u'), ('\ua778', 'm'), ('\ua778', 'um'), ('\ua76f', 'o'), ('\ua76f', 'c'), ('\ua76f', 'n'), ('\ua76f', 'u'), ('\ua76f', 's'), ('\ua76f', 'us'), ('\ua76f', 'con'), ('\ua729', 't'), ('\ua729', 'z'), ('\ua729', 'tz'), ('\uab60', 'e'), ('\uab67', 't'), ('\uab67', 's'), ('\uab67', 'ts'), ('\uab69', 'm'), ('\uab69', 'w'), ('\u028d', 'w'), ('\u028d', 'm')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\ua73b', 'o'), ('\ua770', 'o'), ('\ua772', 'a'), ('\ua76f', 'a'), ('\ua729', 's'), ('\uab67', 'z'), ('\uab69', 'a'), ('\uab60', 'a')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for s in ('\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', '\ua73b\ua73b\ua73b', '\ua772\ua772\ua772', '\ua770\ua770\ua770', '\uab69\uab69\uab69', '\u771f\u5185\u5bb9'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p19_residual_fold_parity_not_empty(self):
        # 邮箱意见P19: 18 字+Ʝ/ʝ 及合字/双义多读法 (含
        # ð/ɸ/ʃ 合并读法) 多读法表与 score_ledger 同口径
        # 同扩 (AST 逐字一致亲核见施工报告); 只动判空副本,
        # 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('\ua723\u1d9e\ua77c\u1efb\u1db2\u1db4\ua78f\ua771\ua776'), 'aosllstodumrum')
        self.assertEqual(dispatch._fold_confusables('\u1d9a\u1d26\ua763\ua72b\u1e9f\uab66\u1d90\u1d95\u1d98\ua7b2\u029d'), 'sggeodzaesjj')
        for c, tgt in (('\ua723', 'a'), ('\u1d9e', 'o'), ('\u1d9e', 'd'), ('\ua77c', 's'), ('\ua77c', 'f'), ('\u1efb', 'l'), ('\u1efb', 'll'), ('\u1db2', 's'), ('\u1db2', 'o'), ('\u1db4', 't'), ('\u1db4', 's'), ('\ua78f', 'o'), ('\ua771', 'd'), ('\ua771', 'u'), ('\ua771', 'm'), ('\ua771', 'dum'), ('\ua776', 'r'), ('\ua776', 'u'), ('\ua776', 'm'), ('\ua776', 'rum'), ('\u1d9a', 's'), ('\u1d26', 'g'), ('\ua763', 'g'), ('\ua763', 'z'), ('\ua72b', 'e'), ('\u1e9f', 'o'), ('\uab66', 'd'), ('\uab66', 'z'), ('\uab66', 'dz'), ('\u1d90', 'a'), ('\u1d95', 'e'), ('\u1d98', 's'), ('\ua7b2', 'j'), ('\ua7b2', 'y'), ('\u029d', 'j'), ('\u029d', 'y'), ('\xf0', 'd'), ('\xf0', 'o'), ('\u0278', 'o'), ('\u0278', 's'), ('\u0283', 's'), ('\u0283', 't')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\ua723', 'o'), ('\u1d9e', 'a'), ('\ua77c', 'o'), ('\u1efb', 'a'), ('\ua771', 'a'), ('\ua763', 'a'), ('\uab66', 'a'), ('\ua7b2', 'a'), ('\u029d', 'a'), ('\xf0', 'a'), ('\u0278', 'a'), ('\u0283', 'a'), ('\u1d26', 'a'), ('\ua72b', 'a')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for s in ('\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', 'ma\xf0ur', '\xfea\xf0', '\u0278\u0278\u0278', '\u0283\u0283\u0283', '\ua723\ua723\ua723', '\ua771\ua771\ua771', '\uab66\uab66\uab66', '\ua7b2\ua7b2\ua7b2', '\u771f\u5185\u5bb9'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p20_residual_fold_prenkfc_parity_not_empty(self):
        # 邮箱意见P20: 18 字及双读法 ꜥ/ᶋ/ꜿ 多读法表与
        # score_ledger 同口径同扩、ŉ 走 _PRE_NFKC 预映射
        # 双端同步 (AST 逐字一致亲核见施工报告); 只动判空
        # 副本, 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('\ua725\ua72d\ua72f\u1d8b\ua727\ua73f\ua743\ua759\ua794\ua795\ua7a3\uab53\uab35\u1d81\u1d82\u1d84\u1d8d\u1d8e'),
            'aeeshckqchkxfdfkxz')
        self.assertEqual(dispatch._pre_nfkc('\u0149'), "n")
        self.assertNotIn(0x0149, dispatch._CONFUSABLES)
        for c, tgt in (('\ua725', 'a'), ('\ua725', 'c'), ('\ua72d', 'e'), ('\ua72f', 'e'), ('\u1d8b', 's'), ('\u1d8b', 't'), ('\ua727', 'h'), ('\ua73f', 'c'), ('\ua73f', 'o'), ('\ua743', 'k'), ('\ua759', 'q'), ('\ua794', 'c'), ('\ua795', 'h'), ('\ua7a3', 'k'), ('\uab53', 'x'), ('\uab35', 'f'), ('\u1d81', 'd'), ('\u1d82', 'f'), ('\u1d84', 'k'), ('\u1d8d', 'x'), ('\u1d8e', 'z')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\ua725', 'o'), ('\ua72d', 'a'), ('\ua72f', 'a'), ('\u1d8b', 'a'), ('\ua727', 'a'), ('\ua73f', 'a'), ('\ua743', 'a'), ('\ua759', 'a'), ('\ua794', 'a'), ('\ua795', 'a'), ('\ua7a3', 'a'), ('\uab53', 'a'), ('\uab35', 'a'), ('\u1d81', 'a'), ('\u1d82', 'a'), ('\u1d84', 'a'), ('\u1d8d', 'a'), ('\u1d8e', 'a')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for s in ('\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', 'ma\xf0ur', '\xfea\xf0', '\u0149', '\u0149\u0149\u0149', 'k\u02bciche\u02bc', 'p\u02bcyat', '\ua725\ua725\ua725', '\u1d8b\u1d8b\u1d8b', '\ua73f\ua73f\ua73f', '\ua759\ua759\ua759', '\u1d8e\u1d8e\u1d8e', '\u771f\u5185\u5bb9'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p21_residual_fold_second_reading_parity_not_empty(self):
        # 邮箱意见P21: 23 字及第二读法 ꜧ/ꝙ/ꬵ/ƛ/ǣ/ǽ/ꭥ
        # 多读法表与 score_ledger 同口径同扩 (AST 逐字一致
        # 亲核见施工报告); 无基字母符号集不入表明标; 只动
        # 判空副本, 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('\u018d\u019b\u01bb\u01bd\u01e3\u01ef\u01fd\u1d24\u02ac\u1d6d\u1d6e\u1d76\ua7fb\uab54\uab55\uab56\uab57\uab58\uab59\uab65\u2c6a\u2c6c\u2c76'),
            'glssezeswdfzfxxxxxxokzh')
        for c, tgt in (('\u018d', 'g'), ('\u019b', 'l'), ('\u019b', 'y'), ('\u01bb', 's'), ('\u01bd', 's'), ('\u01e3', 'a'), ('\u01e3', 'e'), ('\u01ef', 'z'), ('\u01fd', 'a'), ('\u01fd', 'e'), ('\u1d24', 's'), ('\u02ac', 'w'), ('\u1d6d', 'd'), ('\u1d6e', 'f'), ('\u1d76', 'z'), ('\ua7fb', 'f'), ('\uab54', 'x'), ('\uab55', 'x'), ('\uab56', 'x'), ('\uab57', 'x'), ('\uab58', 'x'), ('\uab59', 'x'), ('\uab65', 'o'), ('\uab65', 'w'), ('\u2c6a', 'k'), ('\u2c6c', 'z'), ('\u2c76', 'h'), ('\ua727', 'h'), ('\ua727', 'n'), ('\ua759', 'q'), ('\ua759', 'g'), ('\uab35', 'f'), ('\uab35', 't')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\u018d', 'a'), ('\u019b', 'a'), ('\u01bb', 'a'), ('\u01bd', 'a'), ('\u01ef', 'a'), ('\u1d24', 'a'), ('\u02ac', 'a'), ('\u1d6d', 'a'), ('\u1d6e', 'a'), ('\u1d76', 'a'), ('\ua7fb', 'a'), ('\uab54', 'a'), ('\uab55', 'a'), ('\uab56', 'a'), ('\uab57', 'a'), ('\uab58', 'a'), ('\uab59', 'a'), ('\uab65', 'a'), ('\u2c6a', 'a'), ('\u2c6c', 'a'), ('\u2c76', 'a'), ('\u01e3', 'o'), ('\u01fd', 'o'), ('\ua727', 'a'), ('\ua759', 'a'), ('\uab35', 'a')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for c in '\u01be\u01c2\u0242\u0294\u0295\u0296\u02a1\u02a2\u02ad\u02b9\u02ba\u02bb\u02bd\u02be\u02bf\u1d25\ua788':
            self.assertNotIn(ord(c), dispatch._CONFUSABLES)
            self.assertNotIn(c, dispatch._CONFUSABLE_MULTI)
        for s in ('\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', 'ma\xf0ur', '\xfea\xf0', '\u0149', 'k\u02bciche\u02bc', 'p\u02bcyat', '\u018d\u018d\u018d', '\u019b\u019b\u019b', '\u01e3\u01e3\u01e3', '\u01fd\u01fd\u01fd', '\uab54\uab54\uab54', '\u2c6a\u2c6a\u2c6a', '\u2c76\u2c76\u2c76', '\ua7fb\ua7fb\ua7fb', '\u02ac\u02ac\u02ac', '\uab65\uab65\uab65', '\u0294a\u0294a', '\u01c2\u01c2\u01c2', '\u771f\u5185\u5bb9'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p22_expansion_fold_parity_not_empty(self):
        # 邮箱意见P22: 入表 32 字及双读法/合字 10 字
        # 多读法表与 score_ledger 同口径同扩 (AST 逐字
        # 一致亲核见施工报告); spacing modifier 16 字
        # 与 𝼎 无基字母明标不入; 只动判空副本,
        # 折叠后可见不误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('ⅎ𐞀𝼀𝼁𝼂𝼃𝼄𝼅𝼆𝼇𝼈𝼉𝼊𝼋𝼌𝼍𝼏𝼐𝼑𝼒𝼓𝼔𝼕𝼖𝼗𝼘𝼙𝼚𝼛𝼜𝼝𝼞'),
            'faafnggkllynrtisstckldzlnrrtszdziotscs')
        for c, tgt in (('ⅎ', 'f'), ('ⅎ', 'j'), ('𐞀', 'a'), ('𐞀', 'aa'), ('𝼀', 'f'), ('𝼀', 'n'), ('𝼀', 'fn'), ('𝼁', 'g'), ('𝼂', 'g'), ('𝼃', 'k'), ('𝼄', 'l'), ('𝼅', 'l'), ('𝼆', 'y'), ('𝼆', 'l'), ('𝼇', 'n'), ('𝼈', 'r'), ('𝼉', 't'), ('𝼊', 'i'), ('𝼋', 's'), ('𝼋', 't'), ('𝼌', 's'), ('𝼌', 't'), ('𝼍', 't'), ('𝼏', 'c'), ('𝼐', 'k'), ('𝼑', 'l'), ('𝼒', 'd'), ('𝼒', 'z'), ('𝼒', 'dz'), ('𝼓', 'l'), ('𝼔', 'n'), ('𝼕', 'r'), ('𝼖', 'r'), ('𝼗', 't'), ('𝼗', 's'), ('𝼗', 'ts'), ('𝼘', 'z'), ('𝼙', 'd'), ('𝼙', 'z'), ('𝼙', 'dz'), ('𝼚', 'i'), ('𝼛', 'o'), ('𝼜', 't'), ('𝼜', 's'), ('𝼜', 'ts'), ('𝼝', 'c'), ('𝼞', 's')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('ⅎ', 'a'), ('𐞀', 'o'), ('𝼀', 'a'), ('𝼁', 'a'), ('𝼂', 'a'), ('𝼃', 'a'), ('𝼄', 'a'), ('𝼅', 'a'), ('𝼆', 'a'), ('𝼇', 'a'), ('𝼈', 'a'), ('𝼉', 'a'), ('𝼊', 'a'), ('𝼋', 'a'), ('𝼌', 'a'), ('𝼍', 'a'), ('𝼏', 'a'), ('𝼐', 'a'), ('𝼑', 'a'), ('𝼒', 'a'), ('𝼓', 'a'), ('𝼔', 'a'), ('𝼕', 'a'), ('𝼖', 'a'), ('𝼗', 'a'), ('𝼘', 'a'), ('𝼙', 'a'), ('𝼚', 'a'), ('𝼛', 'a'), ('𝼜', 'a'), ('𝼝', 'a'), ('𝼞', 'a')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for c in 'ˀˁˆˇˈˉˊˋˌˍˎˏːˑˬˮ𝼎':
            self.assertNotIn(ord(c), dispatch._CONFUSABLES)
            self.assertNotIn(c, dispatch._CONFUSABLE_MULTI)
        for s in ('łódź', 'Łódź', 'małpa', 'đakovo', 'straße', 'café', 'þing', 'ǃKung', 'œuvre', 'żółty', 'słowo', 'đi', 'paral·lel', 'il·lusió', 'l·l', 'col·lecció', 'maður', 'það', 'ŉ', 'kʼicheʼ', 'pʼyat', 'ˈhəˈləʊ', 'ˌɪntəˈnæʃnəl', 'ʔaʔa', 'ǂǂǂ', '回执', 'բարև', 'пробе', 'ⅎⅎⅎ', '𐞀𐞀𐞀', '𝼀𝼀𝼀', '𝼁𝼁𝼁', '𝼂𝼂𝼂', '𝼃𝼃𝼃', '𝼄𝼄𝼄', '𝼅𝼅𝼅', '𝼆𝼆𝼆', '𝼇𝼇𝼇', '𝼈𝼈𝼈', '𝼉𝼉𝼉', '𝼊𝼊𝼊', '𝼋𝼋𝼋', '𝼌𝼌𝼌', '𝼍𝼍𝼍', '𝼏𝼏𝼏', '𝼐𝼐𝼐', '𝼑𝼑𝼑', '𝼒𝼒𝼒', '𝼓𝼓𝼓', '𝼔𝼔𝼔', '𝼕𝼕𝼕', '𝼖𝼖𝼖', '𝼗𝼗𝼗', '𝼘𝼘𝼘', '𝼙𝼙𝼙', '𝼚𝼚𝼚', '𝼛𝼛𝼛', '𝼜𝼜𝼜', '𝼝𝼝𝼝', '𝼞𝼞𝼞', 'ˀˀˀ', 'ˁˁˁ', 'ˆˆˆ', 'ˇˇˇ', 'ˈˈˈ', 'ˉˉˉ', 'ˊˊˊ', 'ˋˋˋ', 'ˌˌˌ', 'ˍˍˍ', 'ˎˎˎ', 'ˏˏˏ', 'ːːː', 'ˑˑˑ', 'ˬˬˬ', 'ˮˮˮ', '𝼎𝼎𝼎', '真内容'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p23_expansion_fold_parity_not_empty(self):
        # 邮箱意见P23: 入表 7 字 ↄ/𝼥-𝼪 与
        # score_ledger 同口径同扩 (AST 逐字一致
        # 亲核见施工报告); ↄ 形近 ɔ 双读法 (c,o)
        # 同 ꜿ 先例入 MULTI 104 (刑部封驳返工,
        # o 位关锁), 余 6 hook 字单读法维持明标;
        # tone modifier 9 字
        # U+A717-A71F 无基字母明标不入; 扫描口径
        # 扩至 1DF2A/A717-A71F/2184 仍非穷尽;
        # 只动判空副本, 折叠后可见不误判 empty、
        # tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('ↄ𝼥𝼦𝼧𝼨𝼩𝼪'), 'cdlnrst')
        for c, tgt in (('ↄ', 'c'), ('ↄ', 'o'), ('𝼥', 'd'), ('𝼦', 'l'), ('𝼧', 'n'), ('𝼨', 'r'), ('𝼩', 's'), ('𝼪', 't')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        self.assertTrue(dispatch._fold_matches("\u2183".lower(), "c"))
        self.assertTrue(dispatch._fold_matches("\u2183".lower(), "o"))
        self.assertEqual(len(dispatch._CONFUSABLES), 692)
        self.assertEqual(len(dispatch._CONFUSABLE_MULTI), 119)
        self.assertEqual(dispatch._CONFUSABLE_MULTI['ↄ'], ('c', 'o'))
        for c in '𝼥𝼦𝼧𝼨𝼩𝼪':
            self.assertNotIn(c, dispatch._CONFUSABLE_MULTI)
        for c, tgt in (('ↄ', 'a'), ('𝼥', 'a'), ('𝼦', 'a'), ('𝼧', 'a'), ('𝼨', 'a'), ('𝼩', 'a'), ('𝼪', 'a')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for c in 'ꜗꜘꜙꜚꜛꜜꜝꜞꜟ':
            self.assertNotIn(ord(c), dispatch._CONFUSABLES)
            self.assertNotIn(c, dispatch._CONFUSABLE_MULTI)
        for s in ('łódź', 'Łódź', 'małpa', 'đakovo', 'straße', 'café', 'þing', 'ǃKung', 'œuvre', 'żółty', 'słowo', 'đi', 'paral·lel', 'il·lusió', 'l·l', 'col·lecció', 'maður', 'það', 'ŉ', 'kʼicheʼ', 'pʼyat', 'ˈhəˈləʊ', 'ˌɪntəˈnæʃnəl', 'ʔaʔa', 'ǂǂǂ', '回执', 'բարև', 'пробе', 'ↄↄↄ', '𝼥𝼥𝼥', '𝼦𝼦𝼦', '𝼧𝼧𝼧', '𝼨𝼨𝼨', '𝼩𝼩𝼩', '𝼪𝼪𝼪', 'ꜗꜗꜗ', 'ꜘꜘꜘ', 'ꜙꜙꜙ', 'ꜚꜚꜚ', 'ꜛꜛꜛ', 'ꜜꜜꜜ', 'ꜝꜝꜝ', 'ꜞꜞꜞ', 'ꜟꜟꜟ', '真内容'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p24_latinlike_outside_audit_parity_not_empty(self):
        # 邮箱意见P24: 口径外 40 字 (modifier
        # small 33+连字 7) 与 score_ledger 同
        # 口径同扩 (AST 逐字一致亲核见施工
        # 报告) CONF 623 MULTI 105; ᶨ 继承
        # ʝ 双读法 (j,y), ᶿ/θ=o, 连字只入
        # 展开读法单字母分量不入; 扫描口径扩
        # 至 +1D80-1DBF+FB00-FB06 仍非穷尽
        # 明标; 只动判空副本, 折叠后可见不
        # 误判 empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('ᶛᶝᶟᶠᶡᶢᶣᶤᶥᶦᶧᶨᶩᶪᶫᶬᶭᶮᶯᶰᶱᶳᶵᶶᶷᶸᶹᶺᶻᶼᶽᶾᶿθ'), 'acefjghiiiijlllmmnnnostuuuvvzzzzoo')
        self.assertEqual(dispatch._fold_confusables('ﬀﬁﬂﬃﬄﬅﬆ'), 'fffiflffifflstst')
        for c, tgt in (('ᶛ', 'a'), ('ᶨ', 'j'), ('ᶨ', 'y'), ('ᶱ', 'o'), ('ᶿ', 'o'), ('θ', 'o'), ('ﬀ', 'ff'), ('ﬁ', 'fi'), ('ﬆ', 'st')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(len(dispatch._CONFUSABLES), 692)
        self.assertEqual(len(dispatch._CONFUSABLE_MULTI), 119)
        self.assertEqual(dispatch._CONFUSABLE_MULTI['ᶨ'], ('j', 'y'))
        for c, tgt in (('ᶛ', 'o'), ('θ', 'e'), ('ﬁ', 'f'), ('ﬁ', 'i'), ('ﬆ', 's'), ('ﬆ', 't')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for s in ('łódź', 'straße', 'café', 'paral·lel', 'œuvre', '回执', 'բարև', 'пробе', 'θεωρία', 'αθήνα', 'eﬀect', 'ﬁle', 'ﬂag', 'ﬆop', 'aᶿa', 'ﬀﬀﬀ', 'θθθ', 'ᶛᶛᶛ', 'ᶿᶿᶿ', 'ﬆﬆﬆ', '真内容'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_p25_greek_basic_audit_parity_not_empty(self):
        # 邮箱意见P25: 希腊基本区 0370-03FF
        # 逐字审计 57 字与 score_ledger 同
        # 口径同扩 (AST 逐字一致亲核见施工
        # 报告) 返工大写 12 字入表 CONF 692
        # MULTI 119; 双读法 λ/φ/ψ/ϕ/ϖ/ͻͼͽ
        # ϽϾϿ/Λ/Φ/Ψ, 字形≠小写读法大写走
        # _PRE_NFKC 预映射, 不入 28 字明标
        # (COPTIC 14 字不动等); 扫描
        # 口径扩至 0370-03FF 仍非穷尽明标;
        # 只动判空副本, 折叠后可见不误判
        # empty、tail 原文不改。
        self.assertEqual(dispatch._fold_confusables('άέήίόύώΐΰϊϋ'), 'aeniouwiuiu')
        self.assertEqual(dispatch._fold_confusables('ΆΈΉΊΌΎΪΫ'), 'AEHIOYIY')
        self.assertEqual(dispatch._fold_confusables('ϐϑϕϖϰϱϵϲϹϒϓϔ'), 'boonkpecCYYY')
        self.assertEqual(dispatch._fold_confusables('λφψζςͻͼͽϽϾϿϜϝͿϳϘϙϼϏϗϚϛϷϸϺϻ'), 'loyzccccCCCFfJjQqpKkCcPpMm')
        self.assertEqual(dispatch._fold_confusables('ΓΔΘΛΞΠΣΦΨΩΏϴ'), 'RAOLENEOYOOO')
        self.assertEqual(dispatch._pre_nfkc('ΣΞΔΩΏΜΝΗΉΥΎΫϒϓϔϹ'), 'ΕΕAΟΟϺΠHHΨΨΨΨΨΨϚ')
        for c, tgt in (('λ', 'l'), ('λ', 'y'), ('φ', 'o'), ('φ', 's'), ('ψ', 'y'), ('ψ', 'u'), ('ϖ', 'n'), ('ϖ', 'w'), ('ͻ', 'o'), ('Ͽ', 'c'), ('ϝ', 'f'), ('ϳ', 'j'), ('ϙ', 'q'), ('ϸ', 'p'), ('ϻ', 'm'), ('Γ', 'R'), ('Δ', 'A'), ('Θ', 'O'), ('Λ', 'L'), ('Λ', 'y'), ('Ξ', 'E'), ('Π', 'N'), ('Σ', 'E'), ('Φ', 's'), ('Ψ', 'u'), ('Ω', 'O'), ('Ώ', 'O'), ('ϴ', 'O')):
            self.assertTrue(dispatch._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(len(dispatch._CONFUSABLES), 692)
        self.assertEqual(len(dispatch._CONFUSABLE_MULTI), 119)
        self.assertEqual(dispatch._CONFUSABLE_MULTI['λ'], ('l', 'y'))
        self.assertEqual(dispatch._CONFUSABLE_MULTI['ψ'], ('y', 'u'))
        self.assertEqual(dispatch._CONFUSABLE_MULTI['Λ'], ('l', 'y'))
        self.assertEqual(dispatch._CONFUSABLE_MULTI['Φ'], ('o', 's'))
        self.assertEqual(dispatch._CONFUSABLE_MULTI['Ψ'], ('y', 'u'))
        for c, tgt in (('λ', 'a'), ('φ', 'e'), ('ζ', 's'), ('ς', 's'), ('Σ', 'a'), ('Ξ', 'o'), ('Δ', 'e'), ('Ω', 'e'), ('δ', 'd'), ('ϟ', 'z'), ('Ͱ', 'h')):
            self.assertFalse(dispatch._fold_matches(c, tgt), (c, tgt))
        for c in 'ͰͱͲͳʹͶͷͺδξϞϟϠϡϢϣϤϥϦϧϨϩϪϫϬϭϮϯ':
            self.assertNotIn(ord(c), dispatch._CONFUSABLES)
            self.assertNotIn(c, dispatch._CONFUSABLE_MULTI)
        for s in ('θεωρία', 'αθήνα', 'άλφα', 'ψυχή', 'κόσμος', 'ΑΘΗΝΑ', 'ΕΛΛΑΔΑ', 'ΘΕΩΡΙΑ', 'ΨΥΧΗ', 'ΣΧΟΛΕΙΟ', 'ΩΜΕΓΑ', 'πατέρας', 'σχολείο', 'αγάπη', 'θάλασσα', 'ήλιος', 'ψωμί', 'λόγος', 'łódź', 'straße', 'café', 'paral·lel', 'œuvre', '回执', 'բարև', 'пробе', 'λφψ', 'Ϝϝϳ', '真内容'):
            cp = subprocess.CompletedProcess([], 0, s, "")
            with patch.object(dispatch.subprocess, "run", return_value=cp):
                result = dispatch.run_one({"id": "1", "prompt": "x"}, "a-free")
            self.assertTrue(result["ok"], repr(s))
            self.assertIn(s, result["tail"])

    def test_unicode_version_drift_guard(self):
        # 邮箱意见P6 Cn 漂移守卫（与 score_ledger 同口径）：Unicode
        # 版本一变响亮失败，须重审 Cn 隐形集后才更新期望。
        import unicodedata
        self.assertEqual(
            unicodedata.unidata_version, "15.0.0",
            "Unicode 版本已变：重审 Cn 隐形集与同形字表后更新本期望")
        self.assertTrue(dispatch._is_invisible("\u0378"))
        self.assertFalse(dispatch._is_invisible("\ue000"))
        # 表外同形字可见文字不误判 empty、原文保留
        self.assertEqual(dispatch._fold_confusables("pr\u0585be"), "probe")
        self.assertEqual(dispatch._fold_confusables("\u1d18robe"), "probe")
        # P8 刑部审返工同口径：小体大写缺位 ᴜᴅꜰᴊꞯᴡᴢ 折叠
        self.assertEqual(
            dispatch._fold_confusables(
                "\u1d1c\u1d05\ua730\u1d0a\ua7af\u1d21\u1d22"),
            "udfjqwz")
        self.assertEqual(
            dispatch._fold_confusables("\u1d1b\u0280\u1d1c\u1d07"),
            "true")

    def test_normal_text_output_not_empty(self):
        # 不误伤：中文/英文/emoji(VS16/ZWJ)/组合音标真内容判 ok
        for s in ('真内容', 'hello', '\u2764\ufe0f',
                  '\U0001f468\u200d\U0001f469\u200d\U0001f467',
                  'cafe\u0301', 'r\u00e9sum\u00e9', '\u2801\u2802'):
            cp = subprocess.CompletedProcess([], 0, s, '')
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertTrue(result['ok'], repr(s))

    def test_invisible_only_prompt_rejected(self):
        for prompt in ('\u3164', '\ufe0f', ' \u2800 '):
            with self.assertRaises(ValueError):
                self.run_batch([{'id': '1', 'prompt': prompt}], ['a-free'],
                               lambda *_: self.fail('should not run'))

    def test_real_content_with_long_trailing_space_not_empty(self):
        # 刑部审条件2：真内容+5000空格，截断前判空不得误判失败
        for stdout, stderr in [('真内容' + ' ' * 5000, ''),
                               ('', '真内容' + ' \n' * 3000),
                               (' ' * 5000 + '真内容', ''),
                               ('\u2060真内容\u00ad', '')]:
            cp = subprocess.CompletedProcess([], 0, stdout, stderr)
            with patch.object(dispatch.subprocess, 'run', return_value=cp):
                result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
            self.assertTrue(result['ok'], (stdout[:10], stderr[:10]))
            self.assertIn('真内容', result['tail'])

    def test_empty_prompt_rejected_before_run(self):
        for prompt in ['', '   ', None]:
            with self.assertRaises(ValueError):
                self.run_batch([{'id': '1', 'prompt': prompt}], ['a-free'],
                               lambda *_: self.fail('should not run'))

    def test_record_once_per_task_no_duplicate(self):
        # 邮箱意见P2 条目16 行为断言：dispatch 重复只记一次。
        records = []
        def runner(task, model):
            return {'id': task['id'], 'ok': True, 'limited': False}
        tasks = [{'id': str(i), 'prompt': 'x'} for i in range(3)]
        with patch.object(dispatch, 'OWN_BUCKET', {'a-free', 'b-free', 'c-free'}):
            results, _ = dispatch.dispatch_batch(
                tasks, ['a-free', 'b-free', 'c-free'], {'parked': {}, 'usage': {}},
                runner=runner, persist=lambda s: None, stagger=0,
                record=records.append), None
        self.assertEqual(sorted(r['id'] for r in records), ['0', '1', '2'])
        self.assertTrue(all(r['state'] == 'completed' for r in results))


if __name__ == '__main__':
    unittest.main()
