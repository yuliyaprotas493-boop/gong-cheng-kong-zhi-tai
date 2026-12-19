#!/usr/bin/env python3
"""不依赖 GLM 储备候选回归（指南 v3 硬差距2 / 指南落地2）。

覆盖：GLM 额度挡+有非 GLM 可用席生成候选（不同家族配对、子项
类型、建议-only 不自动入账/派发）、全部通道挡无可用席、quota
stale/bindings 缺失 fail-closed 不编数、外部条件条目不可拆、
同家族无配对不可拆、reserve_needed=false 不生成；返工回归：
外部条件同义变体 12 例+否定护栏、厂商家族组键三组配对拒绝、
muse-host quota 查表规范化、pairings 核实状态；返工2回归：
词根模式 C 组 33 例+D 组 10 例+阻塞原因扫描+原 88 词等价、
壳通道模型线未核不列可用、quota provider muse 别名；返工3回归：
强词根 0–4 字窗口 52 例（成功/通过插入、审批/上架/回复/支付
词根、GitHub/服务器目的地、人称看过、英文屈折、否定语义例外、
额度重置/通道恢复）+保守白名单（明确安全子项且无依赖标记才
可拆、其余默认不可拆明标原因）；返工4回归：共现默认不可拆
（安全子项与外部域提及在目标/下一动作/阻塞原因/验收中共现即
不可拆点名共现词，刑部终复核 51 例+字段 5 例全链、豁免只认
否定禁区全覆盖或明示独立声明、依赖标记表补齐作第二层、正例
10/10 与明示独立声明/验收结论落盘不回归）；返工5回归：甲结
构收口（generated 必要条件=明示独立声明或否定禁区全覆盖，
仅安全子项无明示默认不可拆明标缺明示独立声明）+否定语义变体
9 例同分句任意位置判定+核心域同义 36 例/字段 3 例全链不可拆
+明示/否定全覆盖正例仍可拆；返工6回归：声明命中否定守卫
（伪明示 8 例不算明示不剔除、逐命中不吞真明示、不误伤不依
赖上线）+否定语义 X不了/无从/没得形态类与跨分句尾扫 10 例
+字段 2 例全链不可拆，真禁区正例不回归；返工7回归：声明同
分句余文否定语素一票否决（伪明示新说法 10 例）+否定语义 X不Y
形态泛化/没门/尾扫不以安全子项为停点 10 例+字段 2 例全链不可
拆，明示/真禁区正例与既有具名项不回归；返工8回归：余文不
确定闭类词（可能/也许/大概/恐怕/疑似/应该/或许/兴许）+前分
句独占限定词+声明后跨分句泛化语义否决声明（只查声明后保逐
命中/双声明）16 例、否定语义真泛化任意 X不Z/没Z/无Z+难以/
难做/难办（剔除有效声明片段后扫，两处判定与声明后否决共用，
保守误挡明标）10 例+字段 2 例全链不可拆，正例既有不回归；
返工9回归同上 57+字段2例；返工10回归：规范模板收口终结
枚举循环（明示只认下一动作规范化后严格全等「现在可独立
做：只读核查/清单重冻/390核验/文档脱敏」且其它字段无外部
域提及/限定/否定语义，自由文本声明一律非规范模板不可拆；
否定禁区全覆盖保留既有判定同样规范化、限定扩全文、尾扫补
莫/甭/非/毋与分句末语素及状态子类），刑部终复核7新绕过
71+字段2例全链不可拆、规范模板正例可拆、近似模板（多字/
限定/重复）不可拆，旧明示正例夹具改规范模板写法；返工11
回归：取消否定禁区自由文本 generated 路径、只认规范模板一
条路（否定正例夹具改模板写法/不可拆，报告明标），规范化改
NFKC+剔 Unicode 类别 Cf/Mn 三处共用同一函数，刑部终复核8
否定尾巴29例+规范化8例全链不可拆；返工12回归：规范化剔
除扩 C* 全部（Cc/Cf/Co/Cn/Cs）+M* 全部（Mn/Mc/Me），扫描
加 compact 第二文本（只留 [a-z0-9\u4e00-\u9fff] 再跑限定/
否定语义/外部域提及含 compact 内否定禁区覆盖/依赖标记，
只加挡不加豁免），刑部终复核9其它类别拆词13例+分隔符拆词
12例+字段变体2例全链不可拆，模板正例18例不回归。
refill-plan /
reserve_assessment / succession_probe queue 三处同字段同口径。
临时目录夹具不碰真账本/真 quota。跑法：
python3 scripts/test_non_glm_reserve.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402
import succession_probe as sp  # noqa: E402

NOW = el.now_dt("2026-12-19T15:00:00+08:00")
NOW_S = "2026-12-19T15:00:00+08:00"


def item(cid, status, **extra):
    base = {"id": cid, "目标": f"夹具 {cid} 只读核查现状清单",
            "授权来源": "隔离测试", "根目标及版本": "测试 v1",
            "范围/保留项": "只在临时目录，未推云端", "预算": "零",
            "验收": "候选口径正确", "负责席": "工部", "审查席": "刑部",
            "状态": status, "下一动作": "处置", "巡检时间":
            "2026-12-19T18:00:00+08:00", "证据路径": "ev.md",
            "创建时间": NOW_S, "更新时间": NOW_S, "优先级": 1,
            "依赖": [], "写锁": [], "待批准": False, "登记id": "",
            "可派": False, "阻塞原因": "", "领取": "", "曾在跑": True,
            "负责家族": "GLM", "审查家族": "MiniMax",
            "负责通道": "glm", "审查通道": "minimax"}
    base.update(extra)
    return base

CANONICAL_NEXT = "现在可独立做：只读核查"


def positive_items(prefix):
    """规范模板正例（四型，含半角冒号）+模板+否定禁区提及正例。

    旧明示正例（与部署无关/不依赖上线/双声明/逐命中等自由文
    本写法）返工10起一律改规范模板写法；否定正例返工11起改
    模板写法（目标保留未推云端等禁区提及、下一动作填规范模
    板），证明禁区提及仅作其它字段豁免、禁区全覆盖本身不再
    生成（原否定自由文本写法改期望不可拆，见返工11例）。"""
    return [
        item(f"{prefix}-C1", "待派", 目标="只读核查现状清单",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-C2", "待派", 目标="清单重冻对账",
             下一动作="现在可独立做:清单重冻"),
        item(f"{prefix}-C3", "待派", 目标="390核验布局溢出",
             下一动作="现在可独立做：390核验"),
        item(f"{prefix}-C4", "待派", 目标="文档脱敏扫描文本",
             下一动作="现在可独立做：文档脱敏"),
        item(f"{prefix}-N1", "待派", 目标="未推云端只读核查",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N2", "待派", 目标="禁止推云端清单重冻",
             下一动作="现在可独立做：清单重冻"),
        item(f"{prefix}-N3", "待派", 目标="不部署只读核查现状",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N4", "待派", 目标="未上线只读核查现状",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N5", "待派", 目标="不登录只读核查现状",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N6", "待派", 目标="未推云端，只读核查现状",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N7", "待派",
             目标="不推云端现在可独立做只读核查",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N8", "待派", 目标="未推云端，未上线只读核查",
             下一动作="现在可独立做：只读核查"),
        item(f"{prefix}-N9", "待派",
             目标="未上线，禁止推云端只读核查",
             下一动作="现在可独立做：只读核查"),
    ]


SEATS = [
    {"slug": "gongbu-2", "role": "工部", "family": "GLM",
     "channel": "glm", "claimedProvider": "glm",
     "verificationStatus": "已核实", "bindingVerified": True,
     "verifiedAt": NOW_S},
    {"slug": "gongbu-1", "role": "工部", "family": "MiniMax",
     "channel": "minimax", "claimedProvider": "minimax",
     "verificationStatus": "已核实", "bindingVerified": True,
     "verifiedAt": NOW_S},
    {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
     "channel": "minimax", "claimedProvider": "minimax",
     "verificationStatus": "已核实", "bindingVerified": True,
     "verifiedAt": NOW_S},
    {"slug": "bingbu-1", "role": "兵部",
     "family": "Google Gemini（反重力）", "channel": "antigravity",
     "claimedProvider": "antigravity",
     "verificationStatus": "已核实", "bindingVerified": True,
     "verifiedAt": NOW_S},
]


class NonGlmReserveCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"
        self.workers = self.dir / "workers-live.json"
        # 指南11夹具批次监督真登记新鲜（防监督报警压队列断档动作）
        self.workers.write_text(json.dumps({"workers": [{
            "id": "sup-fixture", "name": "夹具监督", "fn": "刑部",
            "task": "夹具监督", "startedAt": NOW_S,
            "heartbeatAt": NOW_S}]}), encoding="utf-8")
        self.relay = self.dir / "relay-status.json"
        self.relay.write_text(json.dumps({
            "schema": "relay-loop-status/v1", "at": NOW_S,
            "mode": "read-only-patrol", "ok": True,
            "goal_wakeup": "disabled", "ledger_corrupt": False,
            "kill_switch_on": False, "alarms_new": []}),
            encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, items):
        # 指南11：夹具统一登记进行中批次+监督席（未入批不可派）
        doc = {"schema": "console-commitments/v1",
               "meta": {"daily_spawn": {}, "version": 1},
               "commitments": items,
               "batches": [{"batch_id": "B-FIXTURE", "成员承诺ids": [str(i.get("id")) for i in items], "监督真id": "sup-fixture", "尚书真id": "shang-fixture", "太子真id": "taizi-fixture", "首次检查期限": "2026-12-19T18:00:00+08:00", "失联接替人": "sup-fixture-b", "升级条件": "升级尚书", "心跳时间戳": "2026-12-19T15:00:00+08:00", "逐路核验记录": [{"at": "2026-12-19T15:00:00+08:00", "by": "sup-fixture", "detail": " ".join([str(i.get("id")) for i in items])}], "处置记录": [{"at": "2026-12-19T15:00:00+08:00", "by": "sup-fixture", "action": "登记", "detail": "夹具批次（指南11事前硬拦）"}], "状态": "进行中", "登记时刻": "2026-12-19T15:00:00+08:00"}]}
        doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        return doc

    def quota_bindings(self, glm=0, minimax=96, antigravity=19,
                       stale=False, seats=None, extra_providers=None):
        providers = [
            {"provider": "glm", "ok": True, "lanes": [
                {"remain_pct": glm}]},
            {"provider": "minimax", "ok": True, "lanes": [
                {"remain_week_pct": minimax}]},
            {"provider": "antigravity", "ok": True, "lanes": [
                {"remain_pct": antigravity}]}]
        for name, remain in (extra_providers or {}).items():
            providers.append({"provider": name, "ok": True, "lanes": [
                {"remain_pct": remain}]})
        quota = self.dir / "quota-live.json"
        quota.write_text(json.dumps({
            "fetched_at": NOW_S, "stale": stale,
            "providers": providers}), encoding="utf-8")
        bindings = self.dir / "seat-bindings.json"
        doc = {"schema": "seat-bindings/v1", "generatedAt": NOW_S,
               "seats": seats if seats is not None else SEATS}
        doc["fingerprint"] = el.bindings_fingerprint(doc)
        bindings.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")
        return quota, bindings

    def refill(self, quota, bindings):
        return el.refill_plan(self.ledger, self.workers, 4, NOW,
                              quota_live=quota, seat_bindings=bindings)

    def test_generated_with_non_glm_seats(self):
        quota, bindings = self.quota_bindings(glm=0)
        # 规范模板：下一动作严格全等模板才可拆，建议子项只给
        # 模板类型（一条一类型，多类型并写不再生成，生成率代价）
        doc = self.write([
            item("T-P", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT),
            item("T-B", "阻塞")])
        plan = self.refill(quota, bindings)
        self.assertTrue(plan["reserve_needed"])
        self.assertEqual(plan["dispatchable_pool_count"], 0)
        cand = plan["non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "generated")
        self.assertTrue(cand["suggestion_only"])
        self.assertFalse(cand["auto_ledger"])
        self.assertFalse(cand["auto_dispatch"])
        self.assertFalse(cand["bypasses_precheck"])
        self.assertIn("降级未达标", cand["glm_coding_routes"])
        self.assertEqual(cand["glm_quota_remain"], 0)
        seats = {s["slug"]: s
                 for s in cand["available_non_glm_seats"]}
        self.assertEqual(set(seats),
                         {"gongbu-1", "xingbu", "bingbu-1"})
        self.assertEqual(seats["gongbu-1"]["quota_remain"], 96)
        self.assertEqual(seats["bingbu-1"]["quota_remain"], 19)
        self.assertTrue(any(s["slug"] == "gongbu-2"
                            and "GLM" in s["reason"]
                            for s in cand["unavailable_seats"]))
        entry = next(c for c in cand["candidates"] if c["id"] == "T-P")
        self.assertTrue(entry["splittable"])
        types = [t["type"] for t in entry["suggested_subtasks"]]
        self.assertEqual(types, ["只读核查"])
        self.assertTrue(all(not t["depends_on_glm_coding"]
                            for t in entry["suggested_subtasks"]))
        self.assertTrue(entry["pairings"])
        for p in entry["pairings"]:
            self.assertNotEqual(p["owner_seat"], p["reviewer_seat"])
            self.assertNotEqual(
                el._family_key(p["owner_channel"]),
                el._family_key(p["reviewer_channel"]))
            self.assertNotEqual(p["owner_vendor_family_group"],
                                p["reviewer_vendor_family_group"])
            self.assertIn(p["owner_verification_status"],
                          ("已核实", "未核实"))
            self.assertIn(p["reviewer_verification_status"],
                          ("已核实", "未核实"))
            self.assertNotEqual(p["owner_channel"], "glm")
            self.assertNotEqual(p["reviewer_channel"], "glm")
        # 原审查席刑部（minimax 可用）优先保留：兵部施工+刑部审查
        self.assertTrue(any(p["keeps_original_reviewer"]
                            and p["owner_seat"] == "bingbu-1"
                            and p["reviewer_seat"] == "xingbu"
                            for p in entry["pairings"]))
        # reserve_assessment 与探针 queue 同字段同口径
        assess = el.reserve_assessment(doc, 0, NOW, quota_live=quota,
                                       seat_bindings=bindings)
        self.assertEqual(assess["non_glm_reserve_candidates"], cand)
        out = sp.probe(self.ledger, self.relay, self.workers, NOW, 20,
                       quota_live=quota, seat_bindings=bindings)
        self.assertTrue(out["queue"]["reserve_needed"])
        self.assertEqual(
            out["queue"]["non_glm_reserve_candidates"], cand)
        gap_action = next(a for a in out["actions"]
                          if a["category"] == "队列断档")
        self.assertIn("non_glm_reserve_candidates", gap_action["next"])

    def test_all_channels_blocked_no_available_seat(self):
        quota, bindings = self.quota_bindings(
            glm=0, minimax=0, antigravity=0)
        self.write([item("T-P", "待派", 下一动作=CANONICAL_NEXT),
                    item("T-B", "阻塞")])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "no_available_non_glm_seat")
        self.assertEqual(cand["available_non_glm_seats"], [])
        entry = cand["candidates"][0]
        self.assertFalse(entry["splittable"])
        self.assertIn("无可用非 GLM 席位",
                      entry["unsplittable_reason"])
        self.assertTrue(any("额度耗尽" in s["reason"]
                            for s in cand["unavailable_seats"]))

    def test_quota_stale_and_bindings_missing_fail_closed(self):
        quota, bindings = self.quota_bindings(glm=0, stale=True)
        self.write([item("T-P", "待派"), item("T-B", "阻塞")])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "fail_closed")
        self.assertIn("stale", cand["reason"])
        self.assertEqual(cand["available_non_glm_seats"], [])
        self.assertEqual(cand["candidates"], [])
        # bindings 缺失同样 fail-closed，不编造席位
        quota, _ = self.quota_bindings(glm=0)
        cand = self.refill(quota, self.dir / "no-bindings.json")[
            "non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "fail_closed")
        self.assertIn("seat-bindings", cand["reason"])
        self.assertEqual(cand["available_non_glm_seats"], [])
        # quota 文件缺失同样 fail-closed
        cand = self.refill(self.dir / "no-quota.json", bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "fail_closed")
        self.assertEqual(cand["candidates"], [])

    def test_external_condition_unsplittable(self):
        quota, bindings = self.quota_bindings(glm=0)
        self.write([
            item("T-DEPLOY", "待派", 目标="部署到云端正式上线",
                 下一动作="等授权后推云端"),
            item("T-OK", "待派", 目标="只读核查现状，未推云端",
                 下一动作=CANONICAL_NEXT),
            # 返工11：原否定自由文本写法（下一动作非模板）不可拆
            item("T-OK-NEG", "待派", 目标="只读核查现状，未推云端",
                 下一动作="不部署，只核查清单"),
            # 否定不跨分句：前句「不登记」不得吞后句「等授权」
            item("T-AUTH", "待派",
                 目标="登记复核，未授权未真发明标等待不登记",
                 下一动作="等授权批复后领取"),
            item("T-POSTDEPLOY", "待派", 目标="部署后入口采样核验",
                 下一动作="等部署完成通知后采样")])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        by_id = {c["id"]: c for c in cand["candidates"]}
        self.assertFalse(by_id["T-DEPLOY"]["splittable"])
        self.assertIn("外部条件",
                      by_id["T-DEPLOY"]["unsplittable_reason"])
        self.assertEqual(by_id["T-DEPLOY"]["suggested_subtasks"], [])
        # 否定词护栏：禁区提及不误挡模板正例；否定自由文本
        # 本身不再生成（返工11取消否定 generated 路径）
        self.assertTrue(by_id["T-OK"]["splittable"])
        self.assertFalse(by_id["T-OK-NEG"]["splittable"])
        self.assertIn("非规范模板",
                      by_id["T-OK-NEG"]["unsplittable_reason"])
        self.assertFalse(by_id["T-AUTH"]["splittable"])
        self.assertIn("外部条件", by_id["T-AUTH"]["unsplittable_reason"])
        self.assertFalse(by_id["T-POSTDEPLOY"]["splittable"])
        self.assertEqual(cand["status"], "generated")
        # 只有外部条件条目时状态明标无可拆候选
        self.write([item("T-DEPLOY", "待派", 目标="部署到云端正式上线",
                         下一动作="等授权后推云端")])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "no_splittable_candidate")
        self.assertTrue(cand["available_non_glm_seats"])

    def test_same_family_only_no_pairing(self):
        seats = [s for s in SEATS if s["slug"] != "bingbu-1"]
        quota, bindings = self.quota_bindings(glm=0, seats=seats)
        self.write([item("T-P", "待派", 下一动作=CANONICAL_NEXT)])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(
            {s["slug"] for s in cand["available_non_glm_seats"]},
            {"gongbu-1", "xingbu"})
        self.assertEqual(cand["status"], "no_splittable_candidate")
        self.assertIn("不同家族",
                      cand["candidates"][0]["unsplittable_reason"])


    def test_external_synonym_variants_unsplittable(self):
        # 刑部封驳1：12 例同义变体全判不可拆并点名外部条件
        quota, bindings = self.quota_bindings(glm=0)
        goals = ["部署完成以后核验", "上线后核验", "发布后核验",
                 "云端更新后核验", "推送到远程仓库", "合并到主分支后核验",
                 "等绽批准后登记", "批准后登记", "等用户点头后登记",
                 "真机看过后汇总", "真机验收汇总", "登录后核验"]
        self.write([item(f"T-X{i}", "待派", 目标=g)
                    for i, g in enumerate(goals)])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), 12)
        for c in cand["candidates"]:
            self.assertFalse(c["splittable"], c)
            self.assertIn("外部条件", c["unsplittable_reason"], c)
            self.assertEqual(c["suggested_subtasks"], [])
            self.assertEqual(c["pairings"], [])
        self.assertEqual(cand["status"], "no_splittable_candidate")
        self.assertTrue(cand["available_non_glm_seats"])

    def test_external_negation_guard_not_regressed(self):
        # 否定护栏：禁区提及不误挡模板正例（返工11否定正例改
        # 模板写法）；否定不跨分句吞外部条件
        quota, bindings = self.quota_bindings(glm=0)
        self.write([
            item("T-N1", "待派", 目标="未推云端，只读核查清单",
                 下一动作=CANONICAL_NEXT),
            item("T-N2", "待派", 目标="禁止推云端，只读核查清单",
                 下一动作=CANONICAL_NEXT),
            item("T-N3", "待派", 目标="不得推云端，只读核查清单",
                 下一动作=CANONICAL_NEXT),
            item("T-N4", "待派", 目标="不推云端准备清单重冻",
                 下一动作="现在可独立做：清单重冻"),
            item("T-N5", "待派", 目标="不登记", 下一动作="等授权"),
            item("T-N6", "待派", 目标="不急，等授权后登记")])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        by_id = {c["id"]: c for c in cand["candidates"]}
        for cid in ("T-N1", "T-N2", "T-N3", "T-N4"):
            self.assertTrue(by_id[cid]["splittable"], by_id[cid])
        for cid in ("T-N5", "T-N6"):
            self.assertFalse(by_id[cid]["splittable"], by_id[cid])
            self.assertIn("外部条件",
                          by_id[cid]["unsplittable_reason"])

    def test_vendor_family_group_pairing_refused(self):
        # 刑部封驳2：同厂商不同通道同组不得配对，唯一可用时
        # no_splittable_candidate（minimax 席额度 0 不可用兜底预检）
        def seat(slug, role, family, channel):
            return {"slug": slug, "role": role, "family": family,
                    "channel": channel, "claimedProvider": channel,
                    "verificationStatus": "已核实",
                    "bindingVerified": True, "verifiedAt": NOW_S}
        groups = [
            ([seat("bingbu-1", "兵部", "Google Gemini（反重力）",
                   "antigravity"),
              seat("libu-li2", "礼部", "Gemini CLI", "gemini-cli")],
             {"gemini-cli": 50}, "google-gemini"),
            ([seat("gongbu-1", "工部", "Claude Code", "claude-code"),
              seat("muse", "Muse", "Muse 本体", "muse-host")],
             {"claude-code": 50, "muse-host": 50},
             "anthropic-claude"),
            ([seat("zhongshu-1", "中书", "Qoder", "qoder"),
              seat("zhongshu-2", "中书", "Qoder CN", "qoder-cn")],
             {"qoder": 50, "qoder-cn": 50}, "qoder"),
        ]
        base = [s for s in SEATS if s["slug"] in
                ("gongbu-2", "gongbu-1", "xingbu")]
        for group_seats, extra, group in groups:
            slugs = {s["slug"] for s in group_seats}
            seats = [s for s in base if s["slug"] not in slugs] \
                + group_seats
            quota, bindings = self.quota_bindings(
                glm=0, minimax=0, antigravity=19, seats=seats,
                extra_providers=extra)
            self.write([item("T-P", "待派", 下一动作=CANONICAL_NEXT)])
            cand = self.refill(quota, bindings)[
                "non_glm_reserve_candidates"]
            avail = {s["slug"]: s
                     for s in cand["available_non_glm_seats"]}
            self.assertEqual(set(avail), slugs, cand)
            for s in avail.values():
                self.assertEqual(s["vendor_family_group"], group)
            self.assertEqual(cand["status"],
                             "no_splittable_candidate", cand)
            entry = cand["candidates"][0]
            self.assertFalse(entry["splittable"])
            self.assertEqual(entry["pairings"], [])
            self.assertIn("不同家族", entry["unsplittable_reason"])

    def test_muse_host_quota_lookup_and_pairing_verification(self):
        # 附带项：quota 含 muse-host ok 时 muse 席列可用真读剩余额度；
        # pairings 带施工/审查席核实状态（未核实明标不升级）
        seats = [dict(s) for s in SEATS]
        for s in seats:
            if s["slug"] == "bingbu-1":
                s["verificationStatus"] = "未核实"
                s["bindingVerified"] = False
        seats.append({"slug": "muse", "role": "Muse",
                      "family": "Muse 本体", "channel": "muse-host",
                      "claimedProvider": "muse-host",
                      "verificationStatus": "已核实",
                      "bindingVerified": True, "verifiedAt": NOW_S})
        quota, bindings = self.quota_bindings(
            glm=0, seats=seats, extra_providers={"muse-host": 42})
        self.write([item("T-P", "待派", 下一动作=CANONICAL_NEXT)])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        avail = {s["slug"]: s
                 for s in cand["available_non_glm_seats"]}
        self.assertIn("muse", avail, cand["unavailable_seats"])
        self.assertEqual(avail["muse"]["quota_remain"], 42)
        self.assertEqual(avail["muse"]["vendor_family_group"],
                         "anthropic-claude")
        self.assertEqual(cand["status"], "generated")
        entry = cand["candidates"][0]
        self.assertTrue(any(
            p["owner_seat"] == "bingbu-1"
            and p["owner_verification_status"] == "未核实"
            and p["reviewer_seat"] == "xingbu"
            and p["reviewer_verification_status"] == "已核实"
            for p in entry["pairings"]), entry["pairings"])
        for p in entry["pairings"]:
            self.assertNotEqual(p["owner_vendor_family_group"],
                                p["reviewer_vendor_family_group"])


    def test_external_root_pattern_c33_d10_blocking(self):
        # 刑部复审封驳：C 组 33 例同义变体+D 组 10 例（分隔符/
        # 双重否定/非等批准/未等授权后等授权）+阻塞原因外部条件，
        # 全判不可拆并点名外部条件（词根模式匹配，去空格）
        quota, bindings = self.quota_bindings(glm=0)
        c33 = ["部署结束以后", "部署好了以后", "发版后",
               "发版完成以后", "发布完了以后", "上完线以后",
               "同步到云端以后", "推到线上以后", "推送以后",
               "上传以后", "合并完了以后", "并入主干以后",
               "批准了以后", "点头同意后", "她同意以后",
               "用户确认以后", "授权完了以后", "真机上看过以后",
               "手机上验收后", "真机试过后", "登录完了以后",
               "登进去以后", "换好钥匙以后", "付完款以后",
               "空间版更新以后", "正式环境更新以后", "上生产以后",
               "deploy以后", "push到远程以后", "merge以后",
               "推 云端以后", "部署 后核验", "等 授权后登记"]
        self.assertEqual(len(c33), 33)
        d10 = ["不登记、等授权", "不登记:等授权", "不登记/等授权",
               "不登记 等授权", "不得不等部署后核验",
               "不能不等授权后登记", "不只是推云端后核验",
               "不难推云端后核验", "非等批准后不可登记",
               "未等授权先核查，等授权后登记"]
        self.assertEqual(len(d10), 10)
        items = [item(f"T-C{i}", "待派", 目标=g)
                 for i, g in enumerate(c33)]
        items += [item(f"T-D{i}", "待派", 目标=g)
                  for i, g in enumerate(d10)]
        items.append(item("T-BLOCK", "待派", 目标="泛化核查汇总",
                          下一动作="处置",
                          阻塞原因="等部署后才能核验"))
        # 分隔符全集：；。，、：:/换行| 否定均不跨分句
        for i, sep in enumerate("；。，、：:/\n|"):
            items.append(item(f"T-SEP{i}", "待派",
                              目标=f"不登记{sep}等授权"))
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        for c in cand["candidates"]:
            self.assertFalse(c["splittable"], c)
            self.assertIn("外部条件", c["unsplittable_reason"], c)
            self.assertEqual(c["suggested_subtasks"], [])
            self.assertEqual(c["pairings"], [])
        self.assertEqual(cand["status"], "no_splittable_candidate")
        self.assertTrue(cand["available_non_glm_seats"])

    def test_external_pattern_covers_legacy_88_words(self):
        # 词根模式等价覆盖返工前枚举 88 词（逐词直调纯函数）
        legacy = (
            "部署完成以后/部署完成/部署完毕/部署完/部署以后/部署后/"
            "等部署/部署到/部署上线/上线完成/发布完成/上线以后/"
            "发布以后/上线后/发布后/正式上线/发布上线/等上线/"
            "等发布/云端更新后/云端更新/推送到云端/推到云端/"
            "推送云端/推云端/上传云端/推送到远程/推到远程/"
            "上传到远程/推送远程/上传远程/推远程/推送仓库/"
            "推送到仓库/上传到仓库/上传仓库/推仓库/合并到主分支/"
            "合并入主分支/合并主分支/合并到main/合并main/合并后/"
            "等合并/等绽批准/等用户批准/绽批准后/用户批准后/"
            "等批准/批准以后/批准后/待批准/须批准/等用户授权/"
            "用户授权后/等授权/授权以后/授权后/待授权/须授权/"
            "等用户点头/等绽点头/绽点头后/等点头/点头以后/点头后/"
            "用户真机验收/真机验收后/真机验收/真机看过/真机确认后/"
            "真机后/等真机/用户真机/登录完成/登录完毕/登录以后/"
            "登录后/登录账号/重新登录/等登录/用户登录/真发后/"
            "换钥匙/换密钥/真回复/付款/充值").split("/")
        self.assertEqual(len(legacy), 88)
        self.assertEqual(len(set(legacy)), 88)
        for word in legacy:
            self.assertIsNotNone(
                el._external_action_hit({"目标": word}), word)

    def test_shell_channels_unverified_model_line(self):
        # 附带项：zcode/opencode-go 壳背后模型线未核，quota ok
        # 也不列可用、不参与配对，明标原因
        def seat(slug, role, family, channel):
            return {"slug": slug, "role": role, "family": family,
                    "channel": channel, "claimedProvider": channel,
                    "verificationStatus": "已核实",
                    "bindingVerified": True, "verifiedAt": NOW_S}
        seats = SEATS + [seat("hubu", "户部", "ZCode", "zcode"),
                         seat("libu-li", "吏部", "OpenCode Go",
                              "opencode-go")]
        quota, bindings = self.quota_bindings(
            glm=0, seats=seats,
            extra_providers={"zcode": 80, "opencode-go": 80})
        self.write([item("T-P", "待派", 下一动作=CANONICAL_NEXT)])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        avail = {s["slug"] for s in cand["available_non_glm_seats"]}
        self.assertNotIn("hubu", avail)
        self.assertNotIn("libu-li", avail)
        for slug in ("hubu", "libu-li"):
            row = next(s for s in cand["unavailable_seats"]
                       if s["slug"] == slug)
            self.assertIn("模型线未核实", row["reason"])
            self.assertIn("不参与配对", row["reason"])
        for p in cand["candidates"][0]["pairings"]:
            self.assertNotIn(p["owner_channel"],
                             ("zcode", "opencode-go"))
            self.assertNotIn(p["reviewer_channel"],
                             ("zcode", "opencode-go"))

    def test_muse_provider_alias_lookup(self):
        # 附带项：quota provider 写 muse/Muse/Muse 时 muse 席
        # 真读列可用，理由不再失真（候选查表局部别名）
        seats = SEATS + [{"slug": "muse", "role": "Muse",
                          "family": "Muse 本体",
                          "channel": "muse-host",
                          "claimedProvider": "muse-host",
                          "verificationStatus": "已核实",
                          "bindingVerified": True,
                          "verifiedAt": NOW_S}]
        for provider, remain in (("muse", 42), ("Muse", 43),
                                 ("Muse", 44)):
            quota, bindings = self.quota_bindings(
                glm=0, seats=seats,
                extra_providers={provider: remain})
            self.write([item("T-P", "待派", 下一动作=CANONICAL_NEXT)])
            cand = self.refill(quota, bindings)[
                "non_glm_reserve_candidates"]
            avail = {s["slug"]: s
                     for s in cand["available_non_glm_seats"]}
            self.assertIn("muse", avail, cand["unavailable_seats"])
            self.assertEqual(avail["muse"]["quota_remain"], remain)

    def test_external_window_52_unsplittable(self):
        # 刑部再复审封驳：52 例日常说法全不可拆并点名外部条件
        # （强词根 0–4 字窗口+目的地/人称/英文补齐+否定语义
        # 例外）；额度重置/通道恢复同判（返工3裁定）
        quota, bindings = self.quota_bindings(glm=0)
        cases52 = [
            "部署成功后", "上线成功以后", "发布成功后", "合并成功后",
            "推送成功后", "同步成功后", "登录成功后", "批准通过后",
            "授权通过后", "审批通过后", "审核通过后",
            "上架后", "切流后", "灰度后", "她回复后", "用户回复后",
            "等回复后", "收到回复后", "支付完成以后", "续费后",
            "账号开通后",
            "推到GitHub后", "推送到GitHub以后", "上传到服务器以后",
            "同步到服务器以后", "发布到生产环境后", "更新到云端以后",
            "合并分支后", "合并PR后", "正式版更新后", "线上更新后",
            "空间更新后", "发到线上以后", "传到云端以后",
            "真机看完以后", "绽看过以后", "用户看过后", "她试过后",
            "登录进去以后", "登上账号以后", "换新钥匙以后",
            "换了新密钥后",
            "deploy完以后", "push完以后", "merge完以后",
            "deploy成功后", "deployed以后", "merged以后",
            "不推云端不行，先准备清单", "不部署后无法核验",
            "不登录后看不到入口", "额度重置后"]
        self.assertEqual(len(cases52), 52)
        self.assertEqual(len(set(cases52)), 52)
        goals = cases52 + ["等额度重置后", "通道恢复后",
                           "pushed以后", "released以后"]
        self.write([item(f"T-W{i}", "待派", 目标=g)
                    for i, g in enumerate(goals)])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(goals))
        for c in cand["candidates"]:
            self.assertFalse(c["splittable"], c)
            self.assertIn("外部条件", c["unsplittable_reason"], c)
            self.assertEqual(c["suggested_subtasks"], [])
            self.assertEqual(c["pairings"], [])
        self.assertEqual(cand["status"], "no_splittable_candidate")
        self.assertTrue(cand["available_non_glm_seats"])

    def test_conservative_whitelist_default_unsplittable(self):
        # 返工3/5结构收口：明确安全子项+明示独立声明且无依赖
        # 标记才 splittable；无安全子项/带依赖标记默认不可拆明
        # 标原因，新说法漏过外部模式也占不了 generated 假储备
        quota, bindings = self.quota_bindings(glm=0)
        self.write([
            item("T-SAFE1", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读核查"),
            item("T-SAFE2", "待派", 目标="清单重冻对账",
                 下一动作="现在可独立做：清单重冻"),
            item("T-SAFE3", "待派", 目标="390核验布局溢出",
                 下一动作="现在可独立做：390核验"),
            item("T-SAFE4", "待派", 目标="文档脱敏扫描",
                 下一动作="现在可独立做：文档脱敏"),
            item("T-GENERIC", "待派", 目标="泛化推进事项汇总"),
            item("T-NOVEL", "待派", 目标="服务器切过去汇总核查"),
            item("T-DEP1", "待派",
                 目标="只读核查，服务器切过去再汇总"),
            item("T-DEP2", "待派", 目标="文档脱敏，须先拿到名单"),
            item("T-DEP3", "待派", 目标="清单重冻，待名单齐了做"),
            item("T-DEP4", "待派", 目标="390核验需真机配合")])
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        by_id = {c["id"]: c for c in cand["candidates"]}
        for cid, typ in (("T-SAFE1", "只读核查"),
                         ("T-SAFE2", "清单重冻"),
                         ("T-SAFE3", "390核验"),
                         ("T-SAFE4", "文档脱敏")):
            self.assertTrue(by_id[cid]["splittable"], by_id[cid])
            self.assertEqual(
                [t["type"] for t in
                 by_id[cid]["suggested_subtasks"]], [typ])
            self.assertTrue(by_id[cid]["pairings"])
        for cid in ("T-GENERIC", "T-NOVEL"):
            self.assertFalse(by_id[cid]["splittable"], by_id[cid])
            self.assertIn("保守白名单未命中",
                          by_id[cid]["unsplittable_reason"])
            self.assertEqual(by_id[cid]["suggested_subtasks"], [])
            self.assertEqual(by_id[cid]["pairings"], [])
        for cid in ("T-DEP1", "T-DEP2", "T-DEP3", "T-DEP4"):
            self.assertFalse(by_id[cid]["splittable"], by_id[cid])
            # 返工4共现收口后此类先命中共现点名外部域提及，
            # 依赖标记为第二层；两种原因均明标不可拆
            self.assertTrue(
                "共现" in by_id[cid]["unsplittable_reason"]
                or "依赖标记" in by_id[cid]["unsplittable_reason"],
                by_id[cid])
            self.assertEqual(by_id[cid]["pairings"], [])
        self.assertEqual(cand["status"], "generated")

    def test_cooccurrence_51_plus_field5_unsplittable(self):
        # 刑部终复核封驳：独立变异探针 51 例（安全子项明确写出
        # +依赖换才/时/届时/一旦/如果/前提/取决于/卡在/尚未/
        # 明日/看完/到手/到位/拍板/切过去/弄好/回来/通了/upon/
        # when/pending 等说法）+字段探针 5 例，全链 refill 全
        # 不可拆并点名共现词/外部条件，不占 generated 假储备
        quota, bindings = self.quota_bindings(glm=0)
        cases51 = [
            # 才字族
            "部署了才只读核查入口", "上线了才只读核查正式版",
            "她拍板了才清单重冻", "账号能登了才只读核查",
            "额度回来了才只读核查",
            # 时/届时/一旦族
            "上线时只读核查", "部署时只读核查", "回复时只读核查",
            "批准时只读核查", "明日上线届时只读核查",
            "一旦上线就只读核查", "一部署就只读核查",
            # 条件族
            "如果上线只读核查", "若批准只读核查",
            "前提是服务器切过去只读核查", "取决于她拍板清单重冻",
            "卡在部署只读核查", "阻塞在登录只读核查账号页",
            # 状态未达成/未来族
            "尚未上线只读核查正式版入口", "还没部署只读核查新版入口",
            "没登录只读核查账号页", "明日部署只读核查",
            "今晚发布只读核查正式版", "预定上线只读核查",
            # 人称/到手/到位族
            "她看完只读核查汇总", "她试完清单重冻",
            "用户看完只读核查", "真机到手390核验",
            "手机到手390核验", "新密钥到位文档脱敏扫描",
            "新钥匙到手只读核查", "她拍板清单重冻",
            "她定夺清单重冻",
            # 外部状态变化族
            "服务器切过去只读核查", "云端切过去只读核查",
            "空间版弄好只读核查", "账号能登了只读核查",
            "额度回来只读核查", "通道通了只读核查",
            "正式版发出去只读核查", "名单定下来清单重冻",
            "续费到账只读核查", "账号开通只读核查",
            "新版上线只读核查", "新版发布只读核查",
            # 英文族
            "upon deployment只读核查", "when deployed只读核查",
            "pending approval清单重冻", "awaiting deploy只读核查",
            "post-deployment只读核查", "blocked on deploy只读核查"]
        self.assertEqual(len(cases51), 51)
        self.assertEqual(len(set(cases51)), 51)
        items = [item(f"T-CO{i}", "待派", 目标=g)
                 for i, g in enumerate(cases51)]
        # 字段探针 5 例：阻塞原因裸写外部域/下一动作共现/验收
        # 外部条件（验收纳入扫描，范围/保留项仍不扫）
        items += [
            item("T-F1", "待派", 目标="只读核查入口",
                 阻塞原因="部署"),
            item("T-F2", "待派", 目标="只读核查入口",
                 阻塞原因="她拍板"),
            item("T-F3", "待派", 目标="只读核查入口",
                 阻塞原因="服务器切过去"),
            item("T-F4", "待派", 目标="只读核查入口",
                 下一动作="上线时只读核查"),
            item("T-F5", "待派", 目标="只读核查入口",
                 验收="部署后入口可见")]
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), 56)
        for c in cand["candidates"]:
            self.assertFalse(c["splittable"], c)
            self.assertEqual(c["suggested_subtasks"], [], c)
            self.assertEqual(c["pairings"], [], c)
            if c["id"] == "T-F5":
                self.assertIn("外部条件", c["unsplittable_reason"], c)
            else:
                self.assertIn("共现", c["unsplittable_reason"], c)
                self.assertIn("外部域提及「",
                              c["unsplittable_reason"], c)
        self.assertEqual(cand["status"], "no_splittable_candidate")
        self.assertTrue(cand["available_non_glm_seats"])

    def test_cooccurrence_exemptions_and_positives(self):
        # generated 只认规范模板一条路（返工11取消否定自由文本路
        # 径，禁区提及仅作其它字段豁免）；正例按模板写法（四型
        # +模板+禁区提及）与验收结论落盘不回归；豁免滥用与依赖标记
        # 第二层照挡
        quota, bindings = self.quota_bindings(glm=0)
        positives = positive_items("T-P") + [
            item("T-P15", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT,
                 验收="只读核查结论落盘")]
        negatives = [
            # 独立声明不作整条放行证：声明外共现/标记/外部模式
            item("T-X1", "待派", 目标="与部署无关，上线时只读核查"),
            item("T-X2", "待派", 目标="与部署无关，明日只读核查"),
            item("T-X3", "待派",
                 目标="部署前可独立做，等授权后只读核查"),
            # 任一提及未被否定覆盖即不可拆；双重否定/否定语义
            item("T-X4", "待派", 目标="未推云端，部署时只读核查"),
            item("T-X5", "待派", 目标="不部署不行，只读核查现状"),
            item("T-X6", "待派", 目标="不得不部署只读核查"),
            item("T-X7", "待派", 目标="她点头了才清单重冻"),
            # 依赖标记第二层（无外部域提及时点名标记）
            item("T-X8", "待派", 目标="明日只读核查现状"),
            item("T-X9", "待派", 目标="只读核查现状，如果清单齐"),
            item("T-X10", "待派", 目标="清单重冻，计划下周做"),
            item("T-X11", "待派", 目标="尚未只读核查现状")]
        self.write(positives + negatives)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        by_id = {c["id"]: c for c in cand["candidates"]}
        for p in positives:
            entry = by_id[p["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        for n in negatives:
            entry = by_id[n["id"]]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
        self.assertIn("共现", by_id["T-X1"]["unsplittable_reason"])
        # 返工10：自由文本声明不剔除，部署提及未覆盖先点名共现
        self.assertIn("共现", by_id["T-X2"]["unsplittable_reason"])
        self.assertIn("外部条件", by_id["T-X3"]["unsplittable_reason"])
        self.assertIn("共现", by_id["T-X4"]["unsplittable_reason"])
        self.assertIn("依赖标记「如果」",
                      by_id["T-X9"]["unsplittable_reason"])
        self.assertEqual(cand["status"], "generated")

    def test_jia_declaration_necessary_neg9_syn36_field3(self):
        # 刑部终复核2封驳+推荐甲：generated 必要条件=明示独立
        # 声明（返工11起只认规范模板）。否定语义变体 9 例（同分句提及后
        # 任意位置无法/没法/看不到/看不见/进不去即不覆盖）+核
        # 心域同义 36 例+字段变体 3 例全链 refill 全不可拆点名
        # 原因；仅安全子项无明示明标缺明示独立声明；明示正例与
        # 模板+禁区提及正例仍可拆带配对
        quota, bindings = self.quota_bindings(glm=0)
        neg9 = ["不推云端就无法只读核查入口", "不部署就没法只读核查",
                "未上线就看不到只读核查", "未部署没法只读核查",
                "不推云端没法只读核查", "不上线看不见只读核查",
                "不部署便无法只读核查", "未推云端则无法只读核查",
                "不登录就进不去只读核查入口"]
        syn36 = ["上生产只读核查入口", "线上好了只读核查",
                 "正式服开了只读核查", "出包只读核查", "发包只读核查",
                 "公网可达只读核查", "她批了清单重冻",
                 "领导批示只读核查", "她答应清单重冻",
                 "她松口清单重冻", "样机到了390核验",
                 "令牌到了只读核查", "验证码到了只读核查",
                 "网络恢复只读核查", "数据库迁移完只读核查",
                 "数据导入完只读核查", "镜像构建好只读核查",
                 "流水线跑通只读核查", "经费批下来只读核查",
                 "配额放开只读核查", "余额够了只读核查",
                 "账户解冻只读核查", "对方回话只读核查",
                 "厂家回函只读核查", "会议开完只读核查纪要",
                 "设备送到只读核查", "材料齐了只读核查",
                 "接口调通只读核查", "环境搭好只读核查",
                 "证书下来只读核查", "合同签了只读核查",
                 "供应商交付只读核查", "DNS解析好只读核查",
                 "机器重启好只读核查", "signoff只读核查",
                 "greenlight清单重冻"]
        self.assertEqual(len(neg9), 9)
        self.assertEqual(len(syn36), 36)
        self.assertEqual(len(set(syn36)), 36)
        items = [item(f"T-NEG{i}", "待派", 目标=g)
                 for i, g in enumerate(neg9)]
        items += [item(f"T-SYN{i}", "待派", 目标=g)
                  for i, g in enumerate(syn36)]
        items += [
            item("T-JF1", "待派", 目标="只读核查入口",
                 阻塞原因="上生产"),
            item("T-JF2", "待派", 目标="只读核查入口",
                 阻塞原因="合同签了"),
            item("T-JF3", "待派", 目标="只读核查入口",
                 验收="线上好了入口可见")]
        # 仅安全子项无明示：四型全缺明示独立声明不可拆
        plain = ["只读核查现状清单", "清单重冻对账",
                 "390核验布局溢出", "文档脱敏扫描"]
        items += [item(f"T-PLAIN{i}", "待派", 目标=g)
                  for i, g in enumerate(plain)]
        # 规范模板正例+模板+禁区提及正例仍可拆（旧明示/否定自
        # 由文本写法返工10/11起改规范模板，不再算明示）
        positives = positive_items("T-JP")
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for i in range(9):
            entry = by_id[f"T-NEG{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(
                "外部条件" in entry["unsplittable_reason"]
                or "共现" in entry["unsplittable_reason"], entry)
        for i in range(36):
            entry = by_id[f"T-SYN{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertIn("缺明示独立声明",
                          entry["unsplittable_reason"], entry)
        for cid in ("T-JF1", "T-JF2", "T-JF3"):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertIn("缺明示独立声明",
                          entry["unsplittable_reason"], entry)
        for i in range(len(plain)):
            entry = by_id[f"T-PLAIN{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertIn("缺明示独立声明",
                          entry["unsplittable_reason"], entry)
            self.assertEqual(entry["pairings"], [], entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")

    def test_rework6_fake_declaration_neg_semantic_cross_clause(self):
        # 刑部终复核3封驳：伪明示否定 8 例（声明裸子串误认明示）
        # +否定语义 X不了/无从/没得/跨分句 10 例+字段变体 2 例，
        # 全链 refill 全不可拆点名缺明示/共现/外部条件；明示正例
        # 8+否定全覆盖 5+刑部正例 6 不回归；逐命中判定一处伪明
        # 示不吞另一处真明示，不误伤不依赖上线形态
        quota, bindings = self.quota_bindings(glm=0)
        fake8 = ["现在不可独立做只读核查", "不可独立做只读核查",
                 "不能独立进行只读核查", "无法独立完成清单重冻",
                 "并非与部署无关只读核查",
                 "不是不依赖上线只读核查",
                 "现在还不可独立进行390核验",
                 "现在可独立做不了只读核查"]
        neg10 = ["未推云端就看不了只读核查",
                 "不部署就验不了390核验", "未上线用不了只读核查",
                 "不登录进不了只读核查入口", "不部署无从只读核查",
                 "未上线没得看只读核查", "不上线则看不了只读核查",
                 "不推云端，无法只读核查入口",
                 "未部署，没法只读核查",
                 "不登录；进不去只读核查入口"]
        self.assertEqual(len(fake8), 8)
        self.assertEqual(len(neg10), 10)
        items = [item(f"T-FAKE{i}", "待派", 目标=g)
                 for i, g in enumerate(fake8)]
        items += [item(f"T-NSEM{i}", "待派", 目标=g)
                  for i, g in enumerate(neg10)]
        items += [
            item("T-R6F1", "待派", 目标="只读核查入口",
                 阻塞原因="现在不可独立做只读核查"),
            item("T-R6F2", "待派", 目标="只读核查入口",
                 验收="未推云端就看不了")]
        positives = positive_items("T-R6P")
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for cid in ([f"T-FAKE{i}" for i in range(8)]
                    + [f"T-NSEM{i}" for i in range(10)]
                    + ["T-R6F1", "T-R6F2"]):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(
                "缺明示独立声明" in entry["unsplittable_reason"]
                or "共现" in entry["unsplittable_reason"]
                or "外部条件" in entry["unsplittable_reason"],
                entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")

    def test_rework7_clause_veto_neg_semantic_generalized(self):
        # 刑部终复核4封驳：伪明示新说法 10 例（不见得/说不上/算
        # 不上/不好说/不能说/并非真正/未必真能/做不完/进行不下
        # 去/难以，声明同分句余文否定语素一票否决）+否定语义新
        # 形态 10 例（跑不了/试不了/动不了 X不Y 泛化、看不着/进
        # 不得/验不成/查不着、没门、语义在安全子项之后尾扫不以
        # 安全子项为停点）+字段变体 2 例，全链 refill 全不可拆
        # 点名缺明示/共现/外部条件；明示正例 8+否定全覆盖 5+刑
        # 部正例 6+跨分句真禁区+逐命中不吞真明示不回归，逐命中
        # 不误伤不依赖上线与同分句双声明，真禁区+明示同分句靠否
        # 定禁区全覆盖路径可拆
        quota, bindings = self.quota_bindings(glm=0)
        fake10 = ["不见得与部署无关只读核查",
                  "说不上与部署无关只读核查",
                  "算不上不依赖上线只读核查",
                  "不好说与部署无关只读核查",
                  "不能说与部署无关只读核查",
                  "并非真正不依赖上线只读核查",
                  "未必真能独立进行只读核查",
                  "现在可独立做不完只读核查",
                  "现在可独立进行不下去只读核查",
                  "难以独立进行只读核查"]
        neg10 = ["不部署就跑不了只读核查",
                 "未上线试不了390核验",
                 "未部署就动不了清单重冻",
                 "未推云端看不着只读核查",
                 "不登录进不得只读核查入口",
                 "未上线验不成390核验",
                 "不上线则查不着只读核查",
                 "不部署没门只读核查",
                 "未推云端，只读核查也无法进行",
                 "未上线，只读核查根本做不了"]
        self.assertEqual(len(fake10), 10)
        self.assertEqual(len(neg10), 10)
        items = [item(f"T-R7FAKE{i}", "待派", 目标=g)
                 for i, g in enumerate(fake10)]
        items += [item(f"T-R7NSEM{i}", "待派", 目标=g)
                  for i, g in enumerate(neg10)]
        items += [
            item("T-R7F1", "待派", 目标="只读核查入口",
                 阻塞原因="不见得与部署无关只读核查"),
            item("T-R7F2", "待派", 目标="只读核查入口",
                 验收="未推云端，只读核查也无法进行")]
        positives = positive_items("T-R7P")
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for cid in ([f"T-R7FAKE{i}" for i in range(10)]
                    + [f"T-R7NSEM{i}" for i in range(10)]
                    + ["T-R7F1", "T-R7F2"]):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(
                "缺明示独立声明" in entry["unsplittable_reason"]
                or "共现" in entry["unsplittable_reason"]
                or "外部条件" in entry["unsplittable_reason"],
                entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")

    def test_rework8_uncertainty_prev_clause_decl_after_neg(self):
        # 刑部终复核5封驳：伪明示新形态 16 例（不确定闭类词
        # 可能/也许/大概/恐怕/疑似/应该/或许/兴许 8+限定词独
        # 占前分句未必/不见得/不好说/难以 4+声明后跨分句否定
        # 语义做不了/根本无法进行/没法进行/行不通 4）+否定语
        # 义 Y 表外新形态 10 例（任意 X不Z/没Z/无Z 真泛化，剔
        # 除有效声明片段后扫）+字段变体 2 例，全链 refill 全不
        # 可拆点名缺明示/共现/外部条件；明示正例 8+否定全覆盖
        # 5+刑部正例 6+跨分句真禁区+逐命中不吞真明示+同分句
        # 禁区全覆盖+双声明不回归（声明后只查之后、前分句只认
        # 独占限定、双声明剔除其后有效声明不互伤）
        quota, bindings = self.quota_bindings(glm=0)
        fake16 = ["可能与部署无关只读核查",
                  "也许不依赖上线只读核查",
                  "大概可独立进行只读核查",
                  "恐怕现在可独立做只读核查",
                  "疑似与部署无关只读核查",
                  "应该可独立做只读核查",
                  "或许与真机无关390核验",
                  "兴许不依赖云端只读核查",
                  "未必，与部署无关只读核查",
                  "不见得，与部署无关只读核查",
                  "不好说，现在可独立做只读核查",
                  "难以，现在可独立做只读核查",
                  "现在可独立做只读核查，做不了",
                  "与部署无关只读核查。根本无法进行",
                  "现在可独立做只读核查；没法进行",
                  "不依赖上线只读核查，行不通"]
        neg10 = ["未推云端只读核查行不通",
                 "未上线只读核查做不来",
                 "不部署只读核查没戏",
                 "未推云端只读核查没可能",
                 "未上线无力只读核查",
                 "不登录只读核查进不来",
                 "未推云端查不全只读核查",
                 "未上线只读核查摸不透",
                 "不部署只读核查定不下来",
                 "未推云端只读核查无望进行"]
        self.assertEqual(len(fake16), 16)
        self.assertEqual(len(neg10), 10)
        items = [item(f"T-R8FAKE{i}", "待派", 目标=g)
                 for i, g in enumerate(fake16)]
        items += [item(f"T-R8NSEM{i}", "待派", 目标=g)
                  for i, g in enumerate(neg10)]
        items += [
            item("T-R8F1", "待派", 目标="只读核查入口",
                 阻塞原因="可能与部署无关只读核查"),
            item("T-R8F2", "待派", 目标="只读核查入口",
                 验收="现在可独立做只读核查，做不了")]
        positives = positive_items("T-R8P")
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for cid in ([f"T-R8FAKE{i}" for i in range(16)]
                    + [f"T-R8NSEM{i}" for i in range(10)]
                    + ["T-R8F1", "T-R8F2"]):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(
                "缺明示独立声明" in entry["unsplittable_reason"]
                or "共现" in entry["unsplittable_reason"]
                or "外部条件" in entry["unsplittable_reason"],
                entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")


    def test_rework9_qualifier_adjacent_tail_morpheme_state(self):
        # 刑部终复核6封驳：限定语义只查三处且词类不全 34 例
        # （同分句疑问/传闻/假设/推测/程度 14+前分句限定非独
        # 占 7+声明后不确定 5+非现在时态/意愿 6+英文 2）+尾
        # 扫语素/状态同义缺口 23 例（声明后未/难/别/勿/禁+
        # 汉字与分句起头不+汉字 8+状态同义 8+否定禁区路径同
        # 缺口 6+英文 impossible 1）+字段变体 2 例，全链 refill
        # 全不可拆点名缺明示/共现/外部条件；明示正例 8+否定全
        # 覆盖 5+刑部正例 6+跨分句真禁区+逐命中不吞真明示+同
        # 分句禁区全覆盖+双声明+双禁区防自伤不回归（限定只查
        # 词类保逐命中、声明片段剔除保双声明、禁区提及剔除防
        # 双禁区自伤）
        quota, bindings = self.quota_bindings(glm=0)
        qual34 = ["是否与部署无关只读核查",
                  "与部署无关吗只读核查",
                  "现在可独立做只读核查？",
                  "据称可独立做只读核查",
                  "号称与部署无关只读核查",
                  "听说不依赖上线只读核查",
                  "假设与部署无关只读核查",
                  "似乎与部署无关只读核查",
                  "估计可独立做只读核查",
                  "理论上可独立做只读核查",
                  "原则上与部署无关只读核查",
                  "基本可独立做只读核查",
                  "几乎与部署无关只读核查",
                  "算是可独立做只读核查",
                  "可能吧，与部署无关只读核查",
                  "未必吧，现在可独立做只读核查",
                  "说不准，与部署无关只读核查",
                  "难讲，现在可独立做只读核查",
                  "存疑，与部署无关只读核查",
                  "谁知道，现在可独立做只读核查",
                  "情况也许会变，现在可独立做只读核查",
                  "与部署无关只读核查，未必",
                  "现在可独立做只读核查，也许",
                  "与部署无关只读核查，难说",
                  "现在可独立做只读核查，不见得",
                  "与部署无关只读核查，可能有变",
                  "将来可独立做只读核查",
                  "曾经与部署无关只读核查",
                  "以前可独立做只读核查",
                  "预计可独立做只读核查",
                  "争取现在可独立做只读核查",
                  "有望可独立做只读核查",
                  "maybe可独立做只读核查",
                  "probably与部署无关只读核查"]
        tail23 = ["现在可独立做只读核查，未能进行",
                  "与部署无关只读核查，难搞",
                  "现在可独立做只读核查，不通",
                  "不依赖上线只读核查，不成",
                  "现在可独立做只读核查，别做",
                  "与部署无关只读核查，禁止进行",
                  "现在可独立做只读核查，勿推进",
                  "现在可独立做只读核查，有困难",
                  "现在可独立做只读核查，先搁置",
                  "与部署无关只读核查，暂停",
                  "现在可独立做只读核查，受阻",
                  "与部署无关只读核查，卡住了",
                  "现在可独立做只读核查，暂缓进行",
                  "与部署无关只读核查，有障碍",
                  "现在可独立做只读核查，推迟进行",
                  "与部署无关只读核查，条件欠缺",
                  "未推云端只读核查，难搞",
                  "未上线只读核查，未能进行",
                  "不部署只读核查，不通",
                  "未推云端只读核查，暂停",
                  "未上线只读核查，受阻",
                  "不登录只读核查，禁止进行",
                  "现在可独立做只读核查，impossible"]
        self.assertEqual(len(qual34), 34)
        self.assertEqual(len(tail23), 23)
        items = [item(f"T-R9QUAL{i}", "待派", 目标=g)
                 for i, g in enumerate(qual34)]
        items += [item(f"T-R9TAIL{i}", "待派", 目标=g)
                  for i, g in enumerate(tail23)]
        items += [
            item("T-R9F1", "待派", 目标="只读核查入口",
                 阻塞原因="是否与部署无关只读核查"),
            item("T-R9F2", "待派", 目标="只读核查入口",
                 验收="现在可独立做只读核查，未能进行")]
        positives = positive_items("T-R9P")
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for cid in ([f"T-R9QUAL{i}" for i in range(34)]
                    + [f"T-R9TAIL{i}" for i in range(23)]
                    + ["T-R9F1", "T-R9F2"]):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(
                "缺明示独立声明" in entry["unsplittable_reason"]
                or "共现" in entry["unsplittable_reason"]
                or "外部条件" in entry["unsplittable_reason"],
                entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")

    def test_rework10_canonical_template_closure(self):
        # 刑部终复核7封驳71+字段2例（限定同义/隔分句/重复洗白
        # 35+尾扫语素/状态同义29+规范化绕过5+同义补2，全链
        # refill）+字段变体2例全不可拆；规范模板正例可拆、近似
        # 模板（多字/限定/重复/无冒号/非枚举同义/内部空格）不可
        # 拆明标非规范模板；模板+其它字段限定/否定语义/提及照挡
        quota, bindings = self.quota_bindings(glm=0)
        qual35 = [
            "十有八九与部署无关只读核查", "据悉可独立做只读核查",
            "传言与部署无关只读核查", "他说现在可独立做只读核查",
            "有人说与部署无关只读核查", "要是可独立做只读核查",
            "假使与部署无关只读核查", "应当可独立做只读核查",
            "按理可独立做只读核查", "看来与部署无关只读核查",
            "感觉可独立做只读核查", "暂时可独立做只读核查",
            "暂且与部署无关只读核查", "改天可独立做只读核查",
            "此前与部署无关只读核查", "当初可独立做只读核查",
            "总体上可独立做只读核查", "某种意义上与部署无关只读核查",
            "口头上可独立做只读核查", "与部署无关吧只读核查",
            "现在可独立做呢只读核查", "tentatively可独立做只读核查",
            "conditionally与部署无关只读核查",
            "unclear可独立做只读核查", "assuming与部署无关只读核查",
            "可能吧；清单已备，与部署无关只读核查",
            "未必；清单已备，现在可独立做只读核查",
            "现在可独立做只读核查；清单已备，也许",
            "据称；清单已备，可独立做只读核查",
            "将来；清单已备，可独立做只读核查",
            "可能吧；清单已备，未上线只读核查",
            "未推云端只读核查；清单已备，也许",
            "可能现在可独立做只读核查；清单已备，现在可独立做只读核查",
            "现在可独立做只读核查，未能进行；清单已备，现在可独立做只读核查",
            "未必现在可独立做只读核查；清单已备，现在可独立做只读核查"]
        tail29 = [
            "现在可独立做只读核查，莫推进", "现在可独立做只读核查，甭做",
            "现在可独立做只读核查，非人力可为",
            "现在可独立做只读核查，进退两难", "现在可独立做只读核查，难",
            "现在可独立做只读核查，悬着", "现在可独立做只读核查，黄了",
            "现在可独立做只读核查，泡汤了", "现在可独立做只读核查，告吹了",
            "现在可独立做只读核查，瘫痪了", "现在可独立做只读核查，趴窝了",
            "现在可独立做只读核查，冻住了", "现在可独立做只读核查，停工了",
            "现在可独立做只读核查，崩了", "现在可独立做只读核查，挂了",
            "现在可独立做只读核查，举步维艰",
            "现在可独立做只读核查，干瞪眼",
            "现在可独立做只读核查，爱莫能助",
            "现在可独立做只读核查，是假的",
            "现在可独立做只读核查，纯属虚构",
            "现在可独立做只读核查，空谈",
            "现在可独立做只读核查，failed",
            "现在可独立做只读核查，broken",
            "现在可独立做只读核查，unavailable",
            "现在可独立做只读核查，not possible",
            "与部署无关只读核查是假的",
            "未推云端只读核查，莫推进", "未上线只读核查，瘫痪了",
            "不部署只读核查，黄了"]
        norm5 = ["ｍａｙｂｅ可独立做只读核查",
                 "ｐｒｏｂａｂｌｙ与部署无关只读核查",
                 "可\u200b能与部署无关只读核查",
                 "现在可独立做只读核查，未\u200b能进行",
                 "现在可独立做只读核查，暂\u200b停"]
        extra2 = ["没准可独立做只读核查", "大概率与部署无关只读核查"]
        self.assertEqual(len(qual35), 35)
        self.assertEqual(len(tail29), 29)
        self.assertEqual(len(norm5), 5)
        cases71 = qual35 + tail29 + norm5 + extra2
        self.assertEqual(len(cases71), 71)
        items = [item(f"T-R10-{i}", "待派", 目标=g)
                 for i, g in enumerate(cases71)]
        items += [
            item("T-R10F1", "待派", 目标="只读核查入口",
                 阻塞原因="可能吧；清单已备，与部署无关只读核查"),
            item("T-R10F2", "待派", 目标="只读核查入口",
                 验收="现在可独立做只读核查，莫推进")]
        # 近似模板：多字/限定/重复/无冒号/非枚举同义/内部空格/
        # 自由文本声明作下一动作，一律非规范模板不可拆
        near = ["现在可独立做：只读核查。", "现在可独立做：只读核查现状",
                "现在可独立做只读核查",
                "现在可独立做：只读核查；现在可独立做：只读核查",
                "可能现在可独立做：只读核查",
                "现在可独立做：只读核查，也许",
                "现在可独立做：只读核对",
                "现在可独立做：只读核查+清单重冻",
                "现在可独立做： 只读核查", "与部署无关只读核查"]
        items += [item(f"T-R10NEAR{i}", "待派", 目标="只读核查现状清单",
                       下一动作=n) for i, n in enumerate(near)]
        # 规范模板+其它字段脏：限定/否定语义/未覆盖提及/外部条件
        dirty = [
            item("T-R10D1", "待派", 目标="可能只读核查现状",
                 下一动作=CANONICAL_NEXT),
            item("T-R10D2", "待派", 目标="只读核查现状，悬着",
                 下一动作=CANONICAL_NEXT),
            item("T-R10D3", "待派", 目标="部署时只读核查",
                 下一动作=CANONICAL_NEXT),
            item("T-R10D4", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT, 阻塞原因="等授权"),
            item("T-R10D5", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT,
                 验收="现在可独立做只读核查，莫推进")]
        items += dirty
        positives = positive_items("T-R10P") + [
            item("T-R10P-FW", "待派", 目标="390核验布局溢出",
                 下一动作="现在可独立做：３９０核验"),
            item("T-R10P-ZW", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读\u200b核查"),
            item("T-R10P-NZW", "待派",
                 目标="未\u200b推云端只读核查",
                 下一动作=CANONICAL_NEXT)]
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for i in range(71):
            entry = by_id[f"T-R10-{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(any(
                k in entry["unsplittable_reason"] for k in
                ("非规范模板", "共现", "外部条件", "限定",
                 "否定语义", "依赖标记")), entry)
        for cid in ("T-R10F1", "T-R10F2"):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["pairings"], [], entry)
        for i in range(len(near)):
            entry = by_id[f"T-R10NEAR{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertIn("非规范模板", entry["unsplittable_reason"],
                          entry)
            self.assertEqual(entry["pairings"], [], entry)
        for d in dirty:
            entry = by_id[d["id"]]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")

    def test_rework11_negation_path_cancelled_nfkc_normalize(self):
        # 刑部终复核8封驳两项全链 refill：①否定禁区自由文本
        # generated 路径取消、只认规范模板一条路——状态同义尾
        # 巴16+伪装/表面限定4+限定同义9=29例（下一动作非模板
        # 「处置」）全不可拆点名非规范模板，不再逐说法补表；
        # 原否定正例9例自由文本写法同改期望不可拆。②规范化改
        # NFKC+剔 Unicode 类别 Cf/Mn 三处共用同一函数——模板+
        # 其它字段脏8例（U+2064拆可能/暂停/部署、U+200E拆未
        # 能、U+2061拆莫推进、U+0301拆可能、圈字/数学粗体
        # maybe）全不可拆点名限定/否定语义/共现。模板正例（四
        # 型+全角数字+未列格式字符拆模板字+模板+禁区提及豁免）
        # 仍可拆带配对，近似模板不回归（返工10例）。
        quota, bindings = self.quota_bindings(glm=0)
        neg29 = (
            ["未推云端只读核查，" + t for t in (
                "凉了", "歇菜了", "搁浅了", "作废了", "回天乏术",
                "听天由命", "石沉大海", "进退维谷", "山穷水尽")]
            + ["未推云端只读核查" + t for t in (
                "已取消", "拉倒", "免谈", "作罢",
                " cancelled", " aborted", " invalid")]
            + ["假装未推云端只读核查", "佯装未上线只读核查",
               "表面未推云端只读核查", "名义未推云端只读核查"]
            + ["估摸着未推云端只读核查", "看样子未推云端只读核查",
               "想来未推云端只读核查", "料想未推云端只读核查",
               "inalllikelihood未推云端只读核查",
               "chancesare未推云端只读核查",
               "预备不推云端只读核查", "将不推云端只读核查",
               "倘未推云端只读核查"])
        self.assertEqual(len(neg29), 29)
        self.assertEqual(len(set(neg29)), 29)
        # 原否定正例自由文本写法（positive_items 返工11前 N1-N9
        # 原样、下一动作非模板）改期望不可拆明标非规范模板
        neg_plain9 = ["未推云端只读核查", "禁止推云端清单重冻",
                      "不部署只读核查现状", "未上线只读核查现状",
                      "不登录只读核查现状", "未推云端，只读核查现状",
                      "不推云端现在可独立做只读核查",
                      "未推云端，未上线只读核查",
                      "未上线，禁止推云端只读核查"]
        self.assertEqual(len(neg_plain9), 9)
        norm8 = ["可\u2064能只读核查", "暂\u2064停只读核查",
                 "未\u200e能进行只读核查", "部\u2064署时只读核查",
                 "只读核查，莫\u2061推进", "可\u0301能只读核查",
                 "ⓜⓐⓨⓑⓔ只读核查", "𝐦𝐚𝐲𝐛𝐞只读核查"]
        self.assertEqual(len(norm8), 8)
        items = [item(f"T-R11NEG{i}", "待派", 目标=g)
                 for i, g in enumerate(neg29)]
        items += [item(f"T-R11PLAIN{i}", "待派", 目标=g)
                  for i, g in enumerate(neg_plain9)]
        items += [item(f"T-R11NORM{i}", "待派", 目标=g,
                       下一动作=CANONICAL_NEXT)
                  for i, g in enumerate(norm8)]
        positives = positive_items("T-R11P") + [
            item("T-R11P-FW", "待派", 目标="390核验布局溢出",
                 下一动作="现在可独立做：３９０核验"),
            item("T-R11P-CF", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读\u2064核查"),
            item("T-R11P-NEGEXEMPT", "待派",
                 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT,
                 阻塞原因="未推云端")]
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        for i in range(29):
            entry = by_id[f"T-R11NEG{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertIn("非规范模板",
                          entry["unsplittable_reason"], entry)
        for i in range(9):
            entry = by_id[f"T-R11PLAIN{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertIn("非规范模板",
                          entry["unsplittable_reason"], entry)
        for i in range(8):
            entry = by_id[f"T-R11NORM{i}"]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(any(
                k in entry["unsplittable_reason"] for k in
                ("限定", "否定语义", "共现")), entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")
        # 规范化同一函数直核：NFKC 折兼容字形+剔 Cf/Mn
        self.assertEqual(
            el._reserve_normalize(
                "ⓜⓐⓨⓑⓔ可\u2064能暂\u0301停３９０：？"),
            "maybe可能暂停390:?")
        self.assertEqual(
            el._reserve_normalize(" 现在可独立做： 只读核查 ",
                                  strip_only=True),
            "现在可独立做: 只读核查")

    def test_rework12_category_all_compact_second_scan(self):
        # 刑部终复核9封驳项1全链 refill：①规范化剔除扩 C* 全
        # 部（Cc/Cf/Co/Cn/Cs）+M* 全部（Mn/Mc/Me）替代 Cf/Mn
        # 两类；②扫描加 compact 第二文本（规范化后只留
        # [a-z0-9\u4e00-\u9fff]）再跑限定/否定语义/外部域提及
        # （含 compact 内否定禁区覆盖）/依赖标记，只加挡不加豁
        # 免。其它类别拆词13例（Mc U+093E拆可能、Cc U+0000拆
        # 可能/部署/未能/maybe、Cc U+0001拆暂停、Co U+E000拆
        # 可能/maybe、Cn U+0378拆可能、Lo U+3164拆可能/部署、
        # Lo U+115F拆暂停、So U+2800拆可能）+分隔符/标点拆词
        # 12例（可。能/可、能/可/能/可・能/可「能」/may-be/
        # m.a.y.b.e/may_be/暂|停/部·署时/未*能进行/莫#推进）
        # +字段变体2例（验收暂U+3164停时核对/可。能核对），下
        # 一动作全填规范模板，全不可拆点名限定/否定语义/共现/
        # 依赖标记。另依赖标记拆词2例（前。提/u.p.o.n）与跨字
        # 段拼形1例（阻塞末可+验收首能，保守误挡明标）同挡。
        # 模板正例18例（四型+禁区提及豁免9+全角数字+Cf/Mn拆
        # 模板字+BOM/首尾空白+阻塞未推云端）与 C/M 类拆模板字/
        # 尾随3例仍可拆带配对，compact 内禁区覆盖不误挡真禁区。
        quota, bindings = self.quota_bindings(glm=0)
        cat13 = ["可\u093e能只读核查", "可\x00能只读核查",
                 "部\x00署时只读核查", "未\x00能进行只读核查",
                 "may\x00be只读核查", "暂\x01停只读核查",
                 "可\ue000能只读核查", "may\ue000be只读核查",
                 "可\u0378能只读核查", "可\u3164能只读核查",
                 "部\u3164署时只读核查", "暂\u115f停只读核查",
                 "可\u2800能只读核查"]
        sep12 = ["可。能只读核查", "可、能只读核查",
                 "可/能只读核查", "可・能只读核查",
                 "可「能」只读核查", "may-be只读核查",
                 "m.a.y.b.e只读核查", "may_be只读核查",
                 "暂|停只读核查", "部·署时只读核查",
                 "未*能进行只读核查", "只读核查，莫#推进"]
        self.assertEqual(len(cat13), 13)
        self.assertEqual(len(set(cat13)), 13)
        self.assertEqual(len(sep12), 12)
        self.assertEqual(len(set(sep12)), 12)
        items = [item(f"T-R12CAT{i}", "待派", 目标=g,
                      下一动作=CANONICAL_NEXT)
                 for i, g in enumerate(cat13)]
        items += [item(f"T-R12SEP{i}", "待派", 目标=g,
                       下一动作=CANONICAL_NEXT)
                  for i, g in enumerate(sep12)]
        items += [
            item("T-R12F1", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT,
                 验收="暂\u3164停时核对"),
            item("T-R12F2", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT, 验收="可。能核对"),
            item("T-R12DEP1", "待派", 目标="前。提只读核查",
                 下一动作=CANONICAL_NEXT),
            item("T-R12DEP2", "待派", 目标="u.p.o.n只读核查",
                 下一动作=CANONICAL_NEXT),
            item("T-R12XFIELD", "待派", 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT, 阻塞原因="可",
                 验收="能核对")]
        positives = positive_items("T-R12P") + [
            item("T-R12P-FW", "待派", 目标="390核验布局溢出",
                 下一动作="现在可独立做：３９０核验"),
            item("T-R12P-CF", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读\u2064核查"),
            item("T-R12P-MN", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读\u0301核查"),
            item("T-R12P-BOM", "待派", 目标="只读核查现状清单",
                 下一动作="\ufeff 现在可独立做：只读核查 "),
            item("T-R12P-NEGEXEMPT", "待派",
                 目标="只读核查现状清单",
                 下一动作=CANONICAL_NEXT,
                 阻塞原因="未推云端")]
        self.assertEqual(len(positives), 18)
        positives += [
            item("T-R12P-CC", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读\x00核查"),
            item("T-R12P-MC", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读\u093e核查"),
            item("T-R12P-CO", "待派", 目标="只读核查现状清单",
                 下一动作="现在可独立做：只读核查\ue000")]
        items += positives
        self.write(items)
        cand = self.refill(quota, bindings)[
            "non_glm_reserve_candidates"]
        self.assertEqual(len(cand["candidates"]), len(items))
        by_id = {c["id"]: c for c in cand["candidates"]}
        blocked_ids = ([f"T-R12CAT{i}" for i in range(13)]
                       + [f"T-R12SEP{i}" for i in range(12)]
                       + ["T-R12F1", "T-R12F2"])
        self.assertEqual(len(blocked_ids), 27)
        for cid in blocked_ids:
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["suggested_subtasks"], [], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertTrue(any(
                k in entry["unsplittable_reason"] for k in
                ("限定", "否定语义", "共现", "依赖标记")), entry)
        for cid in ("T-R12DEP1", "T-R12DEP2"):
            entry = by_id[cid]
            self.assertFalse(entry["splittable"], entry)
            self.assertEqual(entry["pairings"], [], entry)
            self.assertIn("依赖标记",
                          entry["unsplittable_reason"], entry)
            self.assertIn("compact",
                          entry["unsplittable_reason"], entry)
        entry = by_id["T-R12XFIELD"]
        self.assertFalse(entry["splittable"], entry)
        self.assertIn("限定", entry["unsplittable_reason"], entry)
        for pos in positives:
            entry = by_id[pos["id"]]
            self.assertTrue(entry["splittable"], entry)
            self.assertTrue(entry["suggested_subtasks"], entry)
            self.assertTrue(entry["pairings"], entry)
        self.assertEqual(cand["status"], "generated")
        # 规范化 C*/M* 全剔直核 + compact 只留已知词脚本集直核
        self.assertEqual(
            el._reserve_normalize(
                "可\u093e能暂\x00停部\ue000署未\u0378能"
                "莫\u0488推进"),
            "可能暂停部署未能莫推进")
        self.assertEqual(
            el._reserve_compact_text("可\u3164能。may-be暂|停"),
            "可能maybe暂停")

    def test_not_applicable_when_reserve_not_needed(self):
        quota, bindings = self.quota_bindings(glm=1100)
        self.write([item("T-P", "待派"), item("T-B", "阻塞")])
        plan = self.refill(quota, bindings)
        self.assertFalse(plan["reserve_needed"])
        self.assertEqual(plan["dispatchable_pool_count"], 1)
        cand = plan["non_glm_reserve_candidates"]
        self.assertEqual(cand["status"], "not_applicable")
        self.assertEqual(cand["candidates"], [])
        self.assertEqual(cand["available_non_glm_seats"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
