"""execution_loop_selftest_guide.py — _selftest 第二十三刀抽出的
指南落地16-18 主题簇（外审修复30，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第3293-3721行，起于注释「# ---- 指南落地16 送达/干预
登记」，止于落地18最后一个 check 结束）：送达/干预登记 +
guide_metrics 联动、落地17 送达收紧、落地18 干预幂等，全部跑
自有隔离账本 td/guide16/commitments.json，段内赋值变量段后不再
使用。函数体除统一去4空格缩进（原8空格→函数体4空格）外零改写，
切片脚本留档 frontend-20261218/外审修复30-切片.py，段 sha 对账
见施工报告。原位置只留一行同序调用。

参数注入理由：check 必须传 _selftest 原闭包（ok 状态靠它 nonlocal
累积，新建 check 会丢失败计数）；refused/base/now/td 是 _selftest
局部量，随参传入同一对象；main 必须传参注入——本模块禁止 import
execution_loop_selftest（对方 import 本模块，反向即循环）也禁止
import execution_loop（同理且 main 身份须与 CLI 入口同一对象）。
其余自由名（add_item/find_item/fmt_time/parse_time/read_ledger/
record_delivery/record_intervention/mutate_ledger）本模块自行从
兄弟模块 import 同一对象，contextlib/io/json/timedelta/timezone
为 stdlib。已知边界：monkeypatch/重绑 execution_loop_selftest
上的上述名字不影响本模块内部引用（函数 __globals__ 指向本模块），
日后打桩须打本模块路径；check/refused/main 经参数注入，打桩
_selftest 闭包/main 对象本身仍生效。
"""
import contextlib
import io
import json
import sys
from datetime import timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_helpers import fmt_time, parse_time  # noqa: E402
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    add_item, mutate_ledger, record_delivery, record_intervention,
)
from execution_loop_record_guard import find_item  # noqa: E402


def run_guide16_18_checks(check, refused, base, now, td, main):
    # ---- 指南落地16 送达/干预登记 + guide_metrics 联动（隔离账本）
    g16_dir = td / "guide16"
    g16_dir.mkdir()
    g16 = g16_dir / "commitments.json"
    add_item(g16, {**base, "id": "G16-1", "优先级": 1}, now)
    (g16_dir / "r16.json").write_text(json.dumps(
        {"result": "pass",
         "at": fmt_time(now - timedelta(hours=1))}), encoding="utf-8")

    def _g16_done(doc):
        _it = find_item(doc, "G16-1")
        _it["状态"] = "完成"
        _it["审查回执"] = "r16.json"
        _it["创建时间"] = fmt_time(now - timedelta(hours=3))
        _it["迁移留痕"] = [
            {"at": fmt_time(now - timedelta(hours=2)),
             "action": "claim", "detail": "自测领取"},
            {"at": fmt_time(now - timedelta(minutes=30)),
             "action": "adjudicate 待审→完成", "detail": "自测完成"}]
    mutate_ledger(g16, _g16_done)
    import guide_metrics as _gm16
    _m_before = _gm16.compute(g16, g16_dir, g16_dir)
    check("落地16登记前合格/干预/交付unknown明标",
          _m_before["qualified_deliveries"]["value"] is None
          and _m_before["metrics"]["interventions"]["value"] is None
          and _m_before["metrics"]["delivery_time"]
          ["median_seconds"] is None)
    _iv1 = record_intervention(g16, "G16-1", "催办", "尚书",
                               "催一次落盘", now)
    _dl1 = record_delivery(
        g16, "G16-1", fmt_time(now - timedelta(minutes=10)),
        "主聊天", "evidence-g16.md", now, recorded_by="太子")
    _g16_item = find_item(read_ledger(g16), "G16-1")
    check("落地16完成终态补送达+干预登记成功字段同步留痕",
          _g16_item["状态"] == "完成"
          and _g16_item["送达时间"]
          == fmt_time(now - timedelta(minutes=10))
          and _g16_item["送达记录"][0]["channel"] == "主聊天"
          and _g16_item["送达记录"][0]["recorded_by"] == "太子"
          and _g16_item["干预次数"] == 1
          and len(_g16_item["干预记录"]) == 1
          and _g16_item["干预记录"][0]["kind"] == "催办"
          and [e["action"] for e in _g16_item["迁移留痕"][-2:]]
          == ["record-intervention", "record-delivery"]
          and _iv1["recorded"]["kind"] == "催办"
          and _dl1["recorded"]["evidence"] == "evidence-g16.md")
    record_intervention(g16, "G16-1", "改派", "尚书", "改派续跑",
                        now, at=fmt_time(now - timedelta(minutes=5)))
    _g16_item = find_item(read_ledger(g16), "G16-1")
    _m_after = _gm16.compute(g16, g16_dir, g16_dir)
    check("落地16登记后干预次数=len且指标从unknown变可算",
          _g16_item["干预次数"] == len(_g16_item["干预记录"]) == 2
          and _m_after["qualified_deliveries"]["value"] == 1
          and _m_after["qualified_deliveries"]["status"] == "known"
          and _m_after["metrics"]["interventions"]["value"] == 2
          and _m_after["metrics"]["interventions"]["status"] == "known"
          and _m_after["metrics"]["delivery_time"]
          ["median_seconds"] == 6600
          and _m_after["metrics"]["delivery_time"]["status"] == "known")
    _g16_before = g16.read_bytes()
    # 指南落地17：同值重复改幂等成功（16 原拒绝口径收紧修正）
    _dup17 = record_delivery(
        g16, "G16-1", fmt_time(now - timedelta(minutes=10)),
        "主聊天", "evidence-g16.md", now)
    _e_future = refused(lambda: record_delivery(
        g16, "G16-1", fmt_time(now + timedelta(hours=1)),
        "主聊天", "evidence-g16.md", now))
    _e_empty = refused(lambda: record_delivery(
        g16, "G16-1", fmt_time(now), "  ", "evidence-g16.md", now))
    _e_kind = refused(lambda: record_intervention(
        g16, "G16-1", "骂人", "尚书", "探针", now))
    _e_note = refused(lambda: record_intervention(
        g16, "G16-1", "催办", "尚书", "  ", now))
    _e_ivfuture = refused(lambda: record_intervention(
        g16, "G16-1", "催办", "尚书", "探针", now,
        at=fmt_time(now + timedelta(hours=1))))
    _e_noid = refused(lambda: record_delivery(
        g16, "G16-不存在", fmt_time(now), "主聊天", "e.md", now))
    _e_cas = refused(lambda: record_intervention(
        g16, "G16-1", "催办", "尚书", "探针", now,
        expected_version=999999))
    check("落地16同值幂等成功/未来at/空渠道/kind白名单/空note/"
          "干预未来/无id/CAS冲突拒绝账本不变",
          _dup17.get("idempotent") is True
          and "未来" in _e_future
          and "--channel" in _e_empty and "白名单" in _e_kind
          and "--note" in _e_note and "未来" in _e_ivfuture
          and "无此 id" in _e_noid and "CAS 冲突" in _e_cas
          and g16.read_bytes() == _g16_before)
    add_item(g16, {**base, "id": "G16-P", "目标": "种种暂停自测",
                   "优先级": 2}, now)
    _g16_before = g16.read_bytes()
    _e_paused_d = refused(lambda: record_delivery(
        g16, "G16-P", fmt_time(now), "主聊天", "e.md", now))
    _e_paused_i = refused(lambda: record_intervention(
        g16, "G16-P", "催办", "尚书", "探针", now))
    _e_intro = refused(lambda: record_intervention(
        g16, "G16-1", "其他", "尚书", "等种种恢复", now))
    check("落地16暂停条目两命令拒绝+登记文本引入暂停词拒绝账本不变",
          "暂停" in _e_paused_d and "暂停" in _e_paused_i
          and "暂停" in _e_intro
          and g16.read_bytes() == _g16_before)
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        _rc_cli = main(["--ledger", str(g16), "record-intervention",
                        "--id", "G16-1", "--kind", "补信息",
                        "--by", "太子", "--note", "CLI探针登记"])
        _rc_cli_bad = main(["--ledger", str(g16),
                            "record-delivery", "--id", "G16-1",
                            "--at", fmt_time(
                                now - timedelta(minutes=10)),
                            "--channel", "主聊天",
                            "--evidence", "evidence-g16.md"])
    _g16_item = find_item(read_ledger(g16), "G16-1")
    check("落地16 CLI两命令真跑(干预成功exit0/同值送达幂等exit0)",
          _rc_cli == 0 and _rc_cli_bad == 0
          and _g16_item["干预次数"] == 3
          and len(_g16_item["干预记录"]) == 3)
    # ---- 指南落地16返工（刑部conditional两条件）
    _iv_hist = {"at": fmt_time(now - timedelta(hours=1)),
                "kind": "催办", "by": "尚书", "note": "历史催办"}
    add_item(g16, {**base, "id": "G16-A", "优先级": 2}, now)
    add_item(g16, {**base, "id": "G16-A2", "优先级": 2}, now)
    add_item(g16, {**base, "id": "G16-A3", "优先级": 2}, now)

    def _g16_alias(doc):
        find_item(doc, "G16-A")["interventions"] = [
            dict(_iv_hist), dict(_iv_hist, kind="纠错")]
        _a2 = find_item(doc, "G16-A2")
        _a2["干预记录"] = [dict(_iv_hist)]
        _a2["干预次数"] = 1
        _a2["interventions"] = [dict(_iv_hist)]
        find_item(doc, "G16-A3")["interventions"] = "不是列表"
    mutate_ledger(g16, _g16_alias)
    _g16_before = g16.read_bytes()
    _e_alias = refused(lambda: record_intervention(
        g16, "G16-A", "催办", "尚书", "探针", now))
    _e_alias2 = refused(lambda: record_intervention(
        g16, "G16-A2", "催办", "尚书", "探针", now))
    _e_alias3 = refused(lambda: record_intervention(
        g16, "G16-A3", "催办", "尚书", "探针", now))
    check("落地16返工alias interventions在场拒绝先对账账本不变",
          "interventions" in _e_alias and "2 条" in _e_alias
          and "interventions" in _e_alias2
          and "interventions" in _e_alias3
          and "非列表" in _e_alias3
          and g16.read_bytes() == _g16_before,
          f" err={_e_alias} | {_e_alias2} | {_e_alias3}")
    add_item(g16, {**base, "id": "G16-G", "优先级": 2}, now)
    _g16_garbage = [
        [{"garbage": 1}],
        [dict(_iv_hist, at="不可解析")],
        [dict(_iv_hist, kind="骂人")],
        [dict(_iv_hist, kind=" 催办")],
        [dict(_iv_hist, by="  ")],
        [dict(_iv_hist, note=123)],
    ]
    _e_garbage = []
    _g16_garbage_unchanged = True
    for _bad in _g16_garbage:
        def _g16_set_bad(doc, _bad=_bad):
            _it = find_item(doc, "G16-G")
            _it["干预记录"] = _bad
            _it["干预次数"] = len(_bad)
        mutate_ledger(g16, _g16_set_bad)
        _snap = g16.read_bytes()
        _e_garbage.append(refused(lambda: record_intervention(
            g16, "G16-G", "催办", "尚书", "探针", now)))
        _g16_garbage_unchanged = _g16_garbage_unchanged \
            and g16.read_bytes() == _snap

    def _g16_normal(doc):
        _it = find_item(doc, "G16-G")
        _it["干预记录"] = [dict(_iv_hist)]
        _it["干预次数"] = 1
        _it["interventions"] = []
    mutate_ledger(g16, _g16_normal)
    record_intervention(g16, "G16-G", "纠错", "刑部", "正常续登",
                        now)
    _g16_item = find_item(read_ledger(g16), "G16-G")
    check("落地16返工垃圾dict等畸形条目拒绝不变+正常历史放行同步len",
          all("畸形" in _e for _e in _e_garbage)
          and _g16_garbage_unchanged
          and _g16_item["干预次数"]
          == len(_g16_item["干预记录"]) == 2
          and _g16_item["干预记录"][0] == _iv_hist,
          f" err={_e_garbage}")
    # ---- 指南落地17 送达收紧（仅完成/回执时序/幂等冲突/单侧）
    def _g17_add(cid, status="完成", receipt="r16.json", **extra):
        add_item(g16, {**base, "id": cid, "优先级": 3, **extra}, now)

        def _set(doc, cid=cid, status=status, receipt=receipt):
            _it = find_item(doc, cid)
            _it["状态"] = status
            _it["审查回执"] = receipt
        mutate_ledger(g16, _set)
    _g17_add("G17-1")
    _g17_before = g16.read_bytes()
    _e_early = refused(lambda: record_delivery(
        g16, "G17-1", fmt_time(now - timedelta(hours=2)),
        "主聊天", "e.md", now))
    check("落地17送达早于回执at拒绝账本不变",
          "早于审查回执" in _e_early
          and g16.read_bytes() == _g17_before, f" err={_e_early}")
    _dl17 = record_delivery(
        g16, "G17-1", fmt_time(now - timedelta(minutes=30)),
        "主聊天", None, now, reason="主聊天已送达报告")
    _g17_item = find_item(read_ledger(g16), "G17-1")
    check("落地17完成+reason留痕两处一致留痕action",
          _dl17.get("idempotent") is False
          and _g17_item["送达时间"]
          == fmt_time(now - timedelta(minutes=30))
          and _g17_item["送达记录"][0]["at"] == _g17_item["送达时间"]
          and _g17_item["送达记录"][0]["reason"] == "主聊天已送达报告"
          and _g17_item["迁移留痕"][-1]["action"] == "record-delivery"
          and "已核送达不早于回执"
          in _g17_item["迁移留痕"][-1]["detail"])
    _g17_before = g16.read_bytes()
    _dup17b = record_delivery(
        g16, "G17-1", fmt_time(now - timedelta(minutes=30)),
        "主聊天", None, now, reason="主聊天已送达报告")
    _e_conflict = refused(lambda: record_delivery(
        g16, "G17-1", fmt_time(now - timedelta(minutes=20)),
        "主聊天", "e2.md", now))
    _e_conflict2 = refused(lambda: record_delivery(
        g16, "G17-1", fmt_time(now - timedelta(minutes=30)),
        "邮件", None, now, reason="主聊天已送达报告"))
    check("落地17同值幂等账本不变/异值冲突拒绝账本不变",
          _dup17b.get("idempotent") is True
          and "异值冲突" in _e_conflict
          and "异值冲突" in _e_conflict2
          and g16.read_bytes() == _g17_before)
    _g17_add("G17-2", status="待派")
    _e_unfin = refused(lambda: record_delivery(
        g16, "G17-2", fmt_time(now), "主聊天", "e.md", now))

    def _g17_unknown(doc):
        find_item(doc, "G17-2")["状态"] = "未知"
    mutate_ledger(g16, _g17_unknown)
    _e_unknown = refused(lambda: record_delivery(
        g16, "G17-2", fmt_time(now), "主聊天", "e.md", now))
    _g17_add("G17-P", **{"目标": "种种暂停完成自测"})
    _e_paused_done = refused(lambda: record_delivery(
        g16, "G17-P", fmt_time(now), "主聊天", "e.md", now))
    check("落地17未完成/未知/暂停完成全拒绝",
          "非完成" in _e_unfin and "非完成" in _e_unknown
          and "暂停" in _e_paused_done)
    _g17_add("G17-3")
    _dl_future = record_delivery(
        g16, "G17-3", fmt_time(now + timedelta(seconds=30)),
        "主聊天", "e.md", now)
    _g17_item = find_item(read_ledger(g16), "G17-3")
    check("落地17容差内未来送达明标入记录与留痕",
          "未来容差明标" in _g17_item["送达记录"][0]
          and "容差明标" in _g17_item["迁移留痕"][-1]["detail"]
          and _dl_future["recorded"]["at"]
          == fmt_time(now + timedelta(seconds=30)))
    _g17_add("G17-5")
    _g17_add("G17-6")

    def _g17_partial(doc):
        find_item(doc, "G17-5")["送达时间"] = fmt_time(now)
        find_item(doc, "G17-6")["送达记录"] = [
            {"at": fmt_time(now), "channel": "主聊天",
             "evidence": "e.md"}]
    mutate_ledger(g16, _g17_partial)
    _g17_before = g16.read_bytes()
    _e_partial1 = refused(lambda: record_delivery(
        g16, "G17-5", fmt_time(now), "主聊天", "e.md", now))
    _e_partial2 = refused(lambda: record_delivery(
        g16, "G17-6", fmt_time(now), "主聊天", "e.md", now))
    check("落地17既有单侧送达字段拒绝洗白账本不变",
          "单侧" in _e_partial1 and "单侧" in _e_partial2
          and g16.read_bytes() == _g17_before)
    _g17_add("G17-7")
    _e_nochan = refused(lambda: record_delivery(
        g16, "G17-7", fmt_time(now), " ", "e.md", now))
    _e_noev = refused(lambda: record_delivery(
        g16, "G17-7", fmt_time(now), "主聊天", None, now))
    _e_badat = refused(lambda: record_delivery(
        g16, "G17-7", "明天", "主聊天", "e.md", now))
    _e_cas17 = refused(lambda: record_delivery(
        g16, "G17-7", fmt_time(now), "主聊天", "e.md", now,
        expected_version=999999))
    _dl17c = record_delivery(g16, "G17-7", fmt_time(now),
                             "主聊天", "e.md", now)
    check("落地17空渠道/无证据理由/坏at/CAS冲突拒绝后正规登记通",
          "--channel" in _e_nochan and "至少一" in _e_noev
          and "不可解析" in _e_badat and "CAS 冲突" in _e_cas17
          and _dl17c.get("idempotent") is False)
    _g17_add("G17-9", receipt="")
    record_delivery(g16, "G17-9", fmt_time(now), "主聊天",
                    "e.md", now)
    _g17_item = find_item(read_ledger(g16), "G17-9")
    check("落地17回执不可读明标未核不编时序",
          "时序未核" in _g17_item["迁移留痕"][-1]["detail"])
    # 指南落地17返工（刑部conditional1）：亚秒截断边界——容差/回执
    # 时序用截断前 raw_at 比较，归一秒只存储。
    _now_sub = parse_time(fmt_time(now))
    _g17_add("G17-10")
    _g17_add("G17-11")
    _g17_add("G17-12")
    _g17_before = g16.read_bytes()
    _e_sub_future = refused(lambda: record_delivery(
        g16, "G17-10",
        (_now_sub + timedelta(seconds=60.9)).isoformat(),
        "主聊天", "e.md", _now_sub))
    _e_sub_receipt = refused(lambda: record_delivery(
        g16, "G17-12",
        (parse_time(fmt_time(now - timedelta(hours=1)))
         - timedelta(seconds=0.5)).isoformat(),
        "主聊天", "e.md", _now_sub))
    _e_sub_iv = refused(lambda: record_intervention(
        g16, "G17-10", "催办", "尚书", "亚秒探针", _now_sub,
        at=(_now_sub + timedelta(seconds=60.9)).isoformat()))
    check("落地17返工亚秒now+60.9/回执at-0.5s/干预+60.9拒绝账本不变",
          "未来" in _e_sub_future
          and "早于审查回执" in _e_sub_receipt
          and "未来" in _e_sub_iv
          and g16.read_bytes() == _g17_before,
          f" err={_e_sub_future} | {_e_sub_receipt} | {_e_sub_iv}")
    _dl_sub60 = record_delivery(
        g16, "G17-11",
        (_now_sub + timedelta(seconds=60)).isoformat(),
        "主聊天", "e.md", _now_sub)
    _g17_item = find_item(read_ledger(g16), "G17-11")
    check("落地17返工now+60.0恰等容差明标放行存储归一秒",
          _dl_sub60.get("idempotent") is False
          and "未来容差明标" in _g17_item["送达记录"][0]
          and "约 60 秒" in _g17_item["送达记录"][0]["未来容差明标"]
          and _g17_item["送达时间"]
          == fmt_time(_now_sub + timedelta(seconds=60))
          and _g17_item["送达记录"][0]["at"] == _g17_item["送达时间"])
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        _rc17_cli = main(["--ledger", str(g16), "record-delivery",
                          "--id", "G17-1", "--at",
                          fmt_time(now - timedelta(minutes=30)),
                          "--channel", "主聊天",
                          "--reason", "主聊天已送达报告"])
        _rc17_bad = main(["--ledger", str(g16), "record-delivery",
                          "--id", "G17-2", "--at", fmt_time(now),
                          "--channel", "主聊天",
                          "--evidence", "e.md"])
    check("落地17 CLI幂等exit0/未知exit1",
          _rc17_cli == 0 and _rc17_bad == 1)
    # ---- 指南落地18 干预同值幂等/--force-new/时区口径
    add_item(g16, {**base, "id": "G18-1", "优先级": 3}, now)
    _g18_at = now - timedelta(minutes=10)
    _g18_aware = fmt_time(_g18_at)
    _g18_naive = _g18_aware[:19]
    _g18_z = _g18_at.astimezone(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")
    _iv18 = record_intervention(g16, "G18-1", "催办", " 尚书 ",
                                " 催落盘 ", now, at=_g18_naive)
    _g18_snap = g16.read_bytes()
    _g18_ver = read_ledger(g16)["meta"]["version"]
    _iv18_retry = record_intervention(g16, "G18-1", "催办", "尚书",
                                      "催落盘", now, at=_g18_aware)
    _iv18_z = record_intervention(g16, "G18-1", "催办", "尚书",
                                  "催落盘", now, at=_g18_z)
    _iv18_sub = record_intervention(
        g16, "G18-1", "催办", "尚书", "催落盘", now,
        at=_g18_naive + ".999")
    check("落地18同值幂等naive/+08/Z/亚秒归秒账本不变不涨版明标",
          _iv18.get("idempotent") is False
          and _iv18["recorded"]["at"] == _g18_aware
          and _iv18["recorded"]["by"] == "尚书"
          and _iv18_retry.get("idempotent") is True
          and "幂等" in _iv18_retry.get("note", "")
          and "--force-new" in _iv18_retry.get("note", "")
          and _iv18_z.get("idempotent") is True
          and _iv18_sub.get("idempotent") is True
          and g16.read_bytes() == _g18_snap
          and read_ledger(g16)["meta"]["version"] == _g18_ver
          and find_item(read_ledger(g16), "G18-1")["干预次数"] == 1)
    _iv18_diff = record_intervention(g16, "G18-1", "催办", "尚书",
                                     "再催一次", now, at=_g18_aware)
    _iv18_force = record_intervention(g16, "G18-1", "催办", "尚书",
                                      "催落盘", now, at=_g18_aware,
                                      force_new=True)
    _g18_item = find_item(read_ledger(g16), "G18-1")
    check("落地18异值照常追加+force-new同值真干预追加留痕明标",
          _iv18_diff.get("idempotent") is False
          and _iv18_force.get("idempotent") is False
          and _g18_item["干预次数"]
          == len(_g18_item["干预记录"]) == 3
          and "--force-new 同值真干预显式追加"
          in _g18_item["迁移留痕"][-1]["detail"])
    _g18_date = (now - timedelta(days=1)).date().isoformat()
    record_intervention(g16, "G18-1", "其他", "尚书", "纯日期干预",
                        now, at=_g18_date)
    _g18_snap = g16.read_bytes()
    _iv18_date = record_intervention(
        g16, "G18-1", "其他", "尚书", "纯日期干预", now,
        at=_g18_date + "T00:00:00+08:00")
    check("落地18纯日期午夜+08归一同值幂等",
          _iv18_date.get("idempotent") is True
          and _iv18_date["recorded"]["at"]
          == _g18_date + "T00:00:00+08:00"
          and g16.read_bytes() == _g18_snap)
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        _rc18_cli = main(["--ledger", str(g16), "record-intervention",
                          "--id", "G18-1", "--kind", "催办",
                          "--by", "尚书", "--note", "催落盘",
                          "--at", _g18_naive])
        _g18_cli_same = g16.read_bytes() == _g18_snap
        _rc18_force = main(["--ledger", str(g16),
                            "record-intervention",
                            "--id", "G18-1", "--kind", "催办",
                            "--by", "尚书", "--note", "催落盘",
                            "--at", _g18_naive, "--force-new"])
    check("落地18 CLI同值幂等exit0不变/--force-new exit0追加",
          _rc18_cli == 0 and _g18_cli_same and _rc18_force == 0
          and find_item(read_ledger(g16), "G18-1")["干预次数"] == 5)
    # 18返工刑部条件1：异值 force 留痕不谎称同值真干预。
    add_item(g16, {**base, "id": "G18-2", "优先级": 3}, now)
    _iv18_fdiff = record_intervention(
        g16, "G18-2", "催办", "尚书", "全新异值干预", now,
        at=_g18_aware, force_new=True)
    _g18_item2 = find_item(read_ledger(g16), "G18-2")
    _g18_fdetail = _g18_item2["迁移留痕"][-1]["detail"]
    check("落地18返工异值force-new留痕无同值条目不谎称同值",
          _iv18_fdiff.get("idempotent") is False
          and _g18_item2["干预次数"]
          == len(_g18_item2["干预记录"]) == 1
          and "--force-new 显式追加（无同值条目；" in _g18_fdetail
          and "同值真干预" not in _g18_fdetail)
