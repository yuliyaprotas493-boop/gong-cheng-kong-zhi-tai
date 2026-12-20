"""execution_loop_selftest_stable13.py — _selftest 第二十四刀抽出的
稳定收口13 update-fields 主题簇（外审修复31，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第1958-2382行，起于注释「# ---- 稳定收口13 update-fields
原地更新」，止于返工3最后一个 check 结束）：update-fields 原地
更新 + 刑部返工/返工2/返工3 变体规范化探针，共23条 check。段内
赋值变量段后不再使用，UF 条目段后零引用。函数体除统一去4空格
缩进（原8空格→函数体4空格）外零改写，切片脚本留档
frontend-20261218/外审修复31-切片.py，段 sha 对账见施工报告。
原位置只留一行同序调用。

与指南16-18簇不同，本簇跑 _selftest 共享临时账本（依赖前段已入账
的 T-dep-done/WELD-TEST-paused 等条目，UF 条目留账供后段——实测
后段零引用），故 ledger/base/now 随参传入同一对象，段内不重绑
这些名字；同序调用保证账本状态演进与拆前逐字一致。

参数注入理由：check 必须传 _selftest 原闭包（ok 状态靠它 nonlocal
累积，新建 check 会丢失败计数）；refused/state_of/prepare/
make_running/unregister 是 _selftest 内闭包（捕获共享账本/workers/
wstate 等夹具），传同一闭包对象，make_running/unregister 对 wstate
的变更照常回传；base/now/ledger 是 _selftest 局部量，随参传入
同一对象。本模块禁止 import execution_loop_selftest（对方 import
本模块，反向即循环）也禁止 import execution_loop。其余自由名
（add_item/claim_item/release_claim/update_fields/update_status
← execution_loop_ledger_write，fmt_time/is_paused
← execution_loop_helpers，read_ledger
← execution_loop_ledger_read）本模块自行从兄弟模块 import 同一
对象，timedelta 为 stdlib。已知边界：monkeypatch/重绑
execution_loop_selftest 上的上述名字不影响本模块内部引用（函数
__globals__ 指向本模块），日后打桩须打本模块路径；经参数注入的
闭包/对象本身被打桩仍生效。
"""
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_helpers import fmt_time, is_paused  # noqa: E402
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    add_item, claim_item, release_claim, update_fields, update_status,
)


def run_stable13_checks(check, refused, base, now, ledger, state_of,
                        prepare, make_running, unregister):
    # ---- 稳定收口13 update-fields 原地更新（刑部条件4）
    add_item(ledger, {**base, "id": "UF-1", "优先级": 99}, now)
    update_status(ledger, "UF-1", "阻塞", now, reason="初始阻塞")
    uf_patrol = fmt_time(now + timedelta(hours=5))
    uf_out = update_fields(
        ledger, "UF-1", now, reason="阻塞条件变化",
        next_action="等额度重置后重跑 prepare", patrol=uf_patrol,
        block_reason="周额度耗尽")
    uf_item = state_of("UF-1")
    check("收口13阻塞条目原地改next/patrol/block-reason成功+留痕+changed",
          uf_item["状态"] == "阻塞"
          and uf_item["下一动作"] == "等额度重置后重跑 prepare"
          and uf_item["巡检时间"] == uf_patrol
          and uf_item["阻塞原因"] == "周额度耗尽"
          and uf_out["changed"]["下一动作"]
          == ["派发", "等额度重置后重跑 prepare"]
          and set(uf_out["changed"]) == {"下一动作", "巡检时间",
                                         "阻塞原因"}
          and uf_item["迁移留痕"][-1]["action"] == "update-fields"
          and "理由：阻塞条件变化" in uf_item["迁移留痕"][-1]["detail"]
          and "阻塞原因：'初始阻塞'→'周额度耗尽'"
          in uf_item["迁移留痕"][-1]["detail"]
          and uf_item["更新时间"] == fmt_time(now))
    uf_before = ledger.read_bytes()
    err_noreason = refused(lambda: update_fields(
        ledger, "UF-1", now, reason="  ", next_action="新动作"))
    err_nofield = refused(lambda: update_fields(
        ledger, "UF-1", now, reason="探针"))
    err_nochange = refused(lambda: update_fields(
        ledger, "UF-1", now, reason="探针",
        next_action="等额度重置后重跑 prepare"))
    check("收口13无reason/无字段/无实际变化拒绝账本不变",
          "须 --reason" in err_noreason and "至少给一个字段" in err_nofield
          and "无实际变化" in err_nochange
          and ledger.read_bytes() == uf_before)
    err_done = refused(lambda: update_fields(
        ledger, "T-dep-done", now, reason="探针", next_action="新动作"))
    err_unknown = refused(lambda: update_fields(
        ledger, "WELD-TEST-rust-unknown", now, reason="探针",
        next_action="新动作"))
    check("收口13完成/未知条目原地更新拒绝",
          state_of("T-dep-done")["状态"] == "完成" and "终态" in err_done
          and state_of("WELD-TEST-rust-unknown")["状态"] == "未知"
          and "只许 adjudicate" in err_unknown)
    uf_before = ledger.read_bytes()
    err_paused = refused(lambda: update_fields(
        ledger, "WELD-TEST-paused", now, reason="探针",
        next_action="新动作"))
    err_introduce = refused(lambda: update_fields(
        ledger, "UF-1", now, reason="探针",
        next_action="等种种恢复再派"))
    check("收口13暂停条目拒绝+改next引入暂停词拒绝账本不变",
          is_paused(state_of("WELD-TEST-paused"))
          and "暂停条目" in err_paused
          and "更新后将属暂停项目" in err_introduce
          and ledger.read_bytes() == uf_before
          and not is_paused(state_of("UF-1")))
    add_item(ledger, {**base, "id": "UF-8", "优先级": 99}, now)
    uf_rc, uf_prep_out = prepare("UF-8")
    uf_prepared = state_of("UF-8")["可派"] is True
    err_rev_nofam = refused(lambda: update_fields(
        ledger, "UF-8", now, reason="换审查席", reviewer="礼部"))
    err_rev_noch = refused(lambda: update_fields(
        ledger, "UF-8", now, reason="换审查席", reviewer="礼部",
        reviewer_family="Kimi"))
    uf_out = update_fields(
        ledger, "UF-8", now, reason="换审查席", reviewer="礼部",
        reviewer_family="Kimi", reviewer_channel="kimi")
    uf_item = state_of("UF-8")
    check("收口13改审查席缺家族/通道拒绝齐全成功且清可派绑定",
          uf_rc == 0 and uf_prepared
          and "同批给 --reviewer-family" in err_rev_nofam
          and "同批给 --reviewer-family" in err_rev_noch
          and uf_item["审查席"] == "礼部"
          and uf_item["审查家族"] == "Kimi"
          and uf_item["审查通道"] == "kimi"
          and uf_item["可派"] is False and uf_item["准备时刻"] == ""
          and uf_item["任务书指纹"] == "" and uf_item["准备席位"] == []
          and "须重跑 dispatch-prepare"
          in uf_item["迁移留痕"][-1]["detail"], f" prep={uf_prep_out[-200:]}")
    add_item(ledger, {**base, "id": "UF-9", "优先级": 99}, now)
    uf_run, uf_extra = make_running("UF-9", "route-uf9")
    update_fields(ledger, "UF-9", now, reason="在跑换审查席",
                  reviewer="礼部", reviewer_family="Kimi",
                  reviewer_channel="kimi")
    err_owner_running = refused(lambda: update_fields(
        ledger, "UF-9", now, reason="探针", owner="兵部",
        owner_family="DeepSeek", owner_channel="deepseek"))
    update_status(ledger, "UF-9", "阻塞", now, reason="自测暂置")
    unregister("route-uf9")
    err_owner_ran = refused(lambda: update_fields(
        ledger, "UF-9", now, reason="探针", owner="兵部",
        owner_family="DeepSeek", owner_channel="deepseek"))
    check("收口13在跑可改审查席但在跑/曾在跑改负责席拒绝",
          uf_run and state_of("UF-9")["审查席"] == "礼部"
          and "仅状态待派/阻塞可改" in err_owner_running
          and state_of("UF-9")["曾在跑"] is True
          and "曾在跑" in err_owner_ran
          and state_of("UF-9")["负责席"] == "工部", uf_extra)
    err_rev_review = refused(lambda: update_fields(
        ledger, "T-evidence", now, reason="探针", reviewer="礼部",
        reviewer_family="Kimi", reviewer_channel="kimi"))
    update_fields(ledger, "T-evidence", now, reason="待审更新巡检动作",
                  next_action="等审查回执")
    check("收口13待审改审查席拒绝但可原地改下一动作",
          state_of("T-evidence")["状态"] == "待审"
          and "仅状态待派/阻塞/在跑/封驳返工可改" in err_rev_review
          and state_of("T-evidence")["下一动作"] == "等审查回执")
    add_item(ledger, {**base, "id": "UF-11", "优先级": 99}, now)
    uf_before = ledger.read_bytes()
    err_block = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", block_reason="没阻塞"))
    err_patrol = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", patrol="明天"))
    err_empty = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", next_action="  "))
    err_samefam1 = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", reviewer_family="GLM"))
    err_samefam2 = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", owner_family="MiniMax"))
    err_codex1 = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", reviewer_channel="codex"))
    err_codex2 = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", owner_channel="codex-cli"))
    err_sameseat = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="探针", reviewer="工部",
        reviewer_family="Kimi", reviewer_channel="kimi"))
    check("收口13非阻塞改阻塞原因/坏巡检/空字段/同家族/codex/同席拒绝账本不变",
          "仅状态=阻塞时可改" in err_block
          and "巡检时间不可解析" in err_patrol
          and "须非空字符串" in err_empty
          and "同家族" in err_samefam1 and "同家族" in err_samefam2
          and "禁走 Codex" in err_codex1 and "禁走 Codex" in err_codex2
          and "不同席" in err_sameseat
          and ledger.read_bytes() == uf_before)
    err_owner_nofam = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="换负责席", owner="兵部"))
    err_owner_noch = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="换负责席", owner="兵部",
        owner_family="DeepSeek"))
    uf_claim = claim_item(ledger, "UF-11", "路UF", now, lease_seconds=60)
    err_owner_claim = refused(lambda: update_fields(
        ledger, "UF-11", now, reason="换负责席", owner="兵部",
        owner_family="DeepSeek", owner_channel="deepseek"))
    release_claim(ledger, "UF-11", uf_claim["claim_token"], now)
    update_fields(ledger, "UF-11", now, reason="换负责席", owner="兵部",
                  owner_family="DeepSeek", owner_channel="deepseek")
    check("收口13改负责席缺家族/通道/活跃claim拒绝齐全成功",
          "同批给 --owner-family" in err_owner_nofam
          and "同批给 --owner-family" in err_owner_noch
          and "活跃独占领取" in err_owner_claim
          and state_of("UF-11")["负责席"] == "兵部"
          and state_of("UF-11")["负责家族"] == "DeepSeek"
          and state_of("UF-11")["负责通道"] == "deepseek"
          and state_of("UF-11")["可派"] is False)
    add_item(ledger, {**base, "id": "UF-12", "优先级": 99,
                      "审查家族": ""}, now)
    err_emptyfam = refused(lambda: update_fields(
        ledger, "UF-12", now, reason="探针", owner_family="DeepSeek"))
    update_fields(ledger, "UF-12", now, reason="只改下一动作",
                  next_action="家族待补齐")
    check("收口13家族一边为空拒绝改席类但可改下一动作",
          "有一边为空" in err_emptyfam
          and state_of("UF-12")["下一动作"] == "家族待补齐"
          and state_of("UF-12")["负责家族"] == "GLM")
    uf_meta = read_ledger(ledger)["meta"]
    uf_before = ledger.read_bytes()
    err_cas_v = refused(lambda: update_fields(
        ledger, "UF-1", now, reason="CAS探针", next_action="CAS动作",
        expected_version=uf_meta["version"] + 999))
    err_cas_fp = refused(lambda: update_fields(
        ledger, "UF-1", now, reason="CAS探针", next_action="CAS动作",
        expected_fingerprint="0" * 64))
    uf_cas_ok = ledger.read_bytes() == uf_before
    update_fields(ledger, "UF-1", now, reason="CAS探针",
                  next_action="CAS动作",
                  expected_version=uf_meta["version"],
                  expected_fingerprint=uf_meta["fingerprint"])
    check("收口13CAS版本/指纹不符拒绝账本不变相符成功",
          "CAS 冲突" in err_cas_v and "CAS 冲突" in err_cas_fp
          and uf_cas_ok and state_of("UF-1")["下一动作"] == "CAS动作")
    # ---- 稳定收口13返工（刑部封驳）：变体强规范化 + 长reason双查
    add_item(ledger, {**base, "id": "UF-13", "优先级": 99}, now)
    uf_before = ledger.read_bytes()
    uf_ver = read_ledger(ledger)["meta"]["version"]
    uf_codex_errs = [refused(lambda ch=ch: update_fields(
        ledger, "UF-13", now, reason="探针", owner_channel=ch))
        for ch in ("Ｃｏｄｅｘ", "openai-codex", "ＣＯＤＥＸ-ＣＬＩ",
                   "codex_cli", "c o d e x", "Codex.Cli")]
    uf_codex_errs += [refused(lambda ch=ch: update_fields(
        ledger, "UF-13", now, reason="探针", reviewer_channel=ch))
        for ch in ("ＣＯＤＥＸ", "openai_codex", "my-codex-2")]
    uf_codex_errs.append(refused(lambda: update_fields(
        ledger, "UF-13", now, reason="探针", owner_family="Ｃｏｄｅｘ")))
    check("收口13返工codex通道全角/子串变体双向拒绝账本不变",
          all("禁走 Codex" in e for e in uf_codex_errs)
          and ledger.read_bytes() == uf_before
          and read_ledger(ledger)["meta"]["version"] == uf_ver)
    uf_fam_errs = [refused(lambda f=f: update_fields(
        ledger, "UF-13", now, reason="探针", reviewer_family=f))
        for f in ("ｇｌｍ", "智谱", "zai", "ＺＡＩ", "glm-5.3",
                  "GLM连接", "智谱GLM")]
    uf_fam_errs += [refused(lambda f=f: update_fields(
        ledger, "UF-13", now, reason="探针", owner_family=f))
        for f in ("ＭｉｎｉＭａｘ", "mini-max", "MiniMax家族",
                  "minimax_m4")]
    check("收口13返工同家族全角/别名变体拒绝账本不变",
          all("同家族" in e for e in uf_fam_errs)
          and ledger.read_bytes() == uf_before
          and read_ledger(ledger)["meta"]["version"] == uf_ver)
    uf_seat_errs = [refused(lambda s=s: update_fields(
        ledger, "UF-13", now, reason="探针", reviewer=s,
        reviewer_family="Kimi", reviewer_channel="kimi"))
        for s in ("gongbu-1", "工部一席", "ＧＯＮＧＢＵ－１",
                  "gongbu_2", "审美把关", " 工部 ")]
    uf_seat_errs += [refused(lambda s=s: update_fields(
        ledger, "UF-13", now, reason="探针", owner=s,
        owner_family="DeepSeek", owner_channel="deepseek"))
        for s in ("xingbu", "Ｘｉｎｇｂｕ", "Kimi")]
    check("收口13返工同席别名/全角变体拒绝账本不变",
          all("不同席" in e for e in uf_seat_errs)
          and ledger.read_bytes() == uf_before
          and read_ledger(ledger)["meta"]["version"] == uf_ver)
    add_item(ledger, {**base, "id": "UF-14", "优先级": 99}, now)
    update_fields(ledger, "UF-14", now, reason="负责家族换反重力系",
                  owner_family="antigravity")
    uf_before = ledger.read_bytes()
    uf_ver = read_ledger(ledger)["meta"]["version"]
    uf_agy_errs = [refused(lambda f=f: update_fields(
        ledger, "UF-14", now, reason="探针", reviewer_family=f))
        for f in ("反重力", "gemini", "Ｇｅｍｉｎｉ", "agy",
                  "Google Gemini（反重力）")]
    uf_agy_unchanged = ledger.read_bytes() == uf_before \
        and read_ledger(ledger)["meta"]["version"] == uf_ver
    add_item(ledger, {**base, "id": "UF-15", "优先级": 99}, now)
    update_fields(ledger, "UF-15", now, reason="审查家族换Kimi系",
                  reviewer_family="kimi")
    uf_before15 = ledger.read_bytes()
    uf_ver15 = read_ledger(ledger)["meta"]["version"]
    uf_kimi_errs = [refused(lambda f=f: update_fields(
        ledger, "UF-15", now, reason="探针", owner_family=f))
        for f in ("Moonshot", "月之暗面", "kimi-code", "ＫＩＭＩ")]
    check("收口13返工反重力/gemini与kimi别名同家族拒绝账本不变",
          all("同家族" in e for e in uf_agy_errs + uf_kimi_errs)
          and uf_agy_unchanged
          and state_of("UF-14")["负责家族"] == "antigravity"
          and state_of("UF-14")["审查家族"] == "MiniMax"
          and ledger.read_bytes() == uf_before15
          and read_ledger(ledger)["meta"]["version"] == uf_ver15)
    uf_before = ledger.read_bytes()
    uf_ver = read_ledger(ledger)["meta"]["version"]
    err_long_paused = refused(lambda: update_fields(
        ledger, "UF-13", now, reason="理" * 600 + "种种",
        next_action="长理由探针"))
    err_long_paused2 = refused(lambda: update_fields(
        ledger, "UF-13", now, reason="由" * 600 + "second-chance",
        next_action="长理由探针"))
    uf_long_ok = ledger.read_bytes() == uf_before
    update_fields(ledger, "UF-13", now, reason="理" * 600,
                  next_action="长理由合法更新")
    check("收口13返工长reason尾部暂停词拒绝账本不变合法长reason放行",
          "更新后将属暂停项目" in err_long_paused
          and "更新后将属暂停项目" in err_long_paused2
          and uf_long_ok
          and state_of("UF-13")["下一动作"] == "长理由合法更新"
          and len(state_of("UF-13")["迁移留痕"][-1]["detail"]) == 500)
    # ---- 稳定收口13返工2（刑部复审封驳）：繁体/不可见符/清言
    add_item(ledger, {**base, "id": "UF-16", "优先级": 99}, now)
    uf_before = ledger.read_bytes()
    uf_ver = read_ledger(ledger)["meta"]["version"]
    uf_trad_fam_errs = [refused(lambda f=f: update_fields(
        ledger, "UF-16", now, reason="探针", reviewer_family=f))
        for f in ("智譜", "智譜清言", "清言", "智譜連接", "清言家族",
                  "智\u2063譜", "清\u0301言", "智谱\u2064清言")]
    check("收口13返工2繁体家族智譜/智譜清言与清言别名同家族拒绝账本不变",
          all("同家族" in e for e in uf_trad_fam_errs)
          and ledger.read_bytes() == uf_before
          and read_ledger(ledger)["meta"]["version"] == uf_ver)
    uf_invis_errs = [refused(lambda ch=ch: update_fields(
        ledger, "UF-16", now, reason="探针", owner_channel=ch))
        for ch in ("co\u2063dex", "co\u0301dex", "códex",
                   "co\u2064dex", "co\u061cdex", "co\u200edex",
                   "co\u034fdex", "co\u0300dex", "co\x00dex",
                   "co\u3164dex", "co\u20dddex", "Ｃｏｄｅｘ連接")]
    uf_invis_errs += [refused(lambda ch=ch: update_fields(
        ledger, "UF-16", now, reason="探针", reviewer_channel=ch))
        for ch in ("cod\u2063ex", "code\u0301x", "co\u180edex")]
    uf_invis_errs.append(refused(lambda: update_fields(
        ledger, "UF-16", now, reason="探针",
        reviewer="工\u0301部", reviewer_family="Kimi",
        reviewer_channel="kimi")))
    uf_invis_errs.append(refused(lambda: update_fields(
        ledger, "UF-16", now, reason="探针",
        reviewer="工\u2063部", reviewer_family="Kimi",
        reviewer_channel="kimi")))
    check("收口13返工2不可见符U+2063与组合符U+0301拼codex及同席拒绝账本不变",
          all("禁走 Codex" in e for e in uf_invis_errs[:-2])
          and all("不同席" in e for e in uf_invis_errs[-2:])
          and ledger.read_bytes() == uf_before
          and read_ledger(ledger)["meta"]["version"] == uf_ver)
    uf_trad_seat_errs, uf_trad_unchanged = [], True
    for uf_owner, uf_rev_trad in (
            ("中书一席", "中書"), ("中书一席", "中書一席"),
            ("门下", "門下"), ("礼部", "禮部"), ("户部", "戶部"),
            ("尚书", "尚書"), ("工部", "審美把關")):
        if state_of("UF-16")["负责席"] != uf_owner:
            update_fields(ledger, "UF-16", now, reason="换负责席探针",
                          owner=uf_owner, owner_family="GLM",
                          owner_channel="glm")
        uf_b = ledger.read_bytes()
        uf_v = read_ledger(ledger)["meta"]["version"]
        uf_trad_seat_errs.append(refused(lambda s=uf_rev_trad:
            update_fields(ledger, "UF-16", now, reason="探针",
                          reviewer=s, reviewer_family="Kimi",
                          reviewer_channel="kimi")))
        uf_trad_unchanged = uf_trad_unchanged \
            and ledger.read_bytes() == uf_b \
            and read_ledger(ledger)["meta"]["version"] == uf_v
    check("收口13返工2繁体同席中書門下禮部戶部尚書審美把關拒绝账本不变",
          all("不同席" in e for e in uf_trad_seat_errs)
          and uf_trad_unchanged)
    add_item(ledger, {**base, "id": "UF-17", "优先级": 99}, now)
    update_fields(ledger, "UF-17", now, reason="合法繁体审查席",
                  reviewer="禮部", reviewer_family="Kimi",
                  reviewer_channel="kimi")
    add_item(ledger, {**base, "id": "UF-18", "优先级": 99}, now)
    update_fields(ledger, "UF-18", now, reason="合法一席",
                  owner="工部一席", owner_family="GLM",
                  owner_channel="glm")
    update_fields(ledger, "UF-18", now, reason="合法二席审查",
                  reviewer="工部二席", reviewer_family="MiniMax",
                  reviewer_channel="minimax")
    check("收口13返工2合法不误拦繁体禮部审查席与工部一席对二席放行原值落账",
          state_of("UF-17")["审查席"] == "禮部"
          and state_of("UF-17")["审查家族"] == "Kimi"
          and state_of("UF-18")["负责席"] == "工部一席"
          and state_of("UF-18")["审查席"] == "工部二席")
    # ---- 稳定收口13返工3（刑部再复审封驳）：席位后缀/异体字
    uf_suf_errs, uf_suf_unchanged = [], True
    for uf_i, (uf_owner, uf_rev) in enumerate((
            ("礼部", "礼部一席"), ("户部", "戶部一席"),
            ("礼部", "禮部一席"), ("门下", "門下一席"),
            ("尚书", "尚書一席"), ("刑部", "刑部一席"),
            ("吏部", "吏部一席"), ("工部", "審美把關席"),
            ("兵部一席", "反重力席"), ("中书一席", "星辰席"),
            ("工部二席", "Sonnet席"), ("太子", "太子席"),
            ("门下", "Opus席"), ("工部", "工部席"),
            ("刑部", "刑部席"), ("礼部", "禮部席"),
            ("户部", "戶部席"), ("中书一席", "中书席"),
            ("工部一席", "审美把关席"), ("工部二席", "工部二席席"))):
        uf_id = f"UF-S{uf_i}"
        add_item(ledger, {**base, "id": uf_id, "优先级": 99,
                          "负责席": uf_owner}, now)
        uf_b = ledger.read_bytes()
        uf_v = read_ledger(ledger)["meta"]["version"]
        uf_suf_errs.append(refused(lambda i=uf_id, s=uf_rev:
            update_fields(ledger, i, now, reason="探针",
                          reviewer=s, reviewer_family="Kimi",
                          reviewer_channel="kimi")))
        uf_suf_unchanged = uf_suf_unchanged \
            and ledger.read_bytes() == uf_b \
            and read_ledger(ledger)["meta"]["version"] == uf_v
    check("收口13返工3席位后缀一席/席同席礼部门下尚书刑吏审美反重力星辰拒绝账本不变",
          all("不同席" in e for e in uf_suf_errs)
          and uf_suf_unchanged)
    uf_var_errs, uf_var_unchanged = [], True
    for uf_i, (uf_owner, uf_rev) in enumerate((
            ("户部", "戸部"), ("工部", "審美把関"),
            ("门下", "闁下"), ("尚书", "尙書"),
            ("工部", "審美把闗"), ("礼部", "礼部一蓆"),
            ("户部", "戸部一席"), ("门下", "闁下一席"))):
        uf_id = f"UF-V{uf_i}"
        add_item(ledger, {**base, "id": uf_id, "优先级": 99,
                          "负责席": uf_owner}, now)
        uf_b = ledger.read_bytes()
        uf_v = read_ledger(ledger)["meta"]["version"]
        uf_var_errs.append(refused(lambda i=uf_id, s=uf_rev:
            update_fields(ledger, i, now, reason="探针",
                          reviewer=s, reviewer_family="Kimi",
                          reviewer_channel="kimi")))
        uf_var_unchanged = uf_var_unchanged \
            and ledger.read_bytes() == uf_b \
            and read_ledger(ledger)["meta"]["version"] == uf_v
    uf_b = ledger.read_bytes()
    uf_v = read_ledger(ledger)["meta"]["version"]
    uf_var_fam_errs = [refused(lambda: update_fields(
        ledger, "UF-V0", now, reason="探针", reviewer_family="淸言"))]
    uf_var_unchanged = uf_var_unchanged \
        and ledger.read_bytes() == uf_b \
        and read_ledger(ledger)["meta"]["version"] == uf_v
    add_item(ledger, {**base, "id": "UF-V8", "优先级": 99,
                      "负责家族": "kimi"}, now)
    uf_b = ledger.read_bytes()
    uf_v = read_ledger(ledger)["meta"]["version"]
    uf_var_fam_errs.append(refused(lambda: update_fields(
        ledger, "UF-V8", now, reason="探针",
        reviewer_family="月之闇面")))
    uf_var_unchanged = uf_var_unchanged \
        and ledger.read_bytes() == uf_b \
        and read_ledger(ledger)["meta"]["version"] == uf_v
    check("收口13返工3异体字戸関闁尙蓆同席与淸言月之闇面同家族拒绝账本不变",
          all("不同席" in e for e in uf_var_errs)
          and all("同家族" in e for e in uf_var_fam_errs)
          and uf_var_unchanged)
    add_item(ledger, {**base, "id": "UF-19", "优先级": 99}, now)
    update_fields(ledger, "UF-19", now, reason="合法后缀形审查席",
                  reviewer="礼部一席", reviewer_family="Kimi",
                  reviewer_channel="kimi")
    add_item(ledger, {**base, "id": "UF-20", "优先级": 99,
                      "负责席": "中书一席"}, now)
    update_fields(ledger, "UF-20", now, reason="合法二席后缀审查",
                  reviewer="大地席", reviewer_family="MiniMax",
                  reviewer_channel="minimax")
    add_item(ledger, {**base, "id": "UF-21", "优先级": 99,
                      "负责席": "吏部"}, now)
    update_fields(ledger, "UF-21", now, reason="合法礼部审查吏部",
                  reviewer="礼部一席", reviewer_family="Kimi",
                  reviewer_channel="kimi")
    check("收口13返工3合法不误拦礼部一席审查工部与大地席审查中书一席原值落账",
          state_of("UF-19")["负责席"] == "工部"
          and state_of("UF-19")["审查席"] == "礼部一席"
          and state_of("UF-20")["负责席"] == "中书一席"
          and state_of("UF-20")["审查席"] == "大地席"
          and state_of("UF-21")["负责席"] == "吏部"
          and state_of("UF-21")["审查席"] == "礼部一席")
