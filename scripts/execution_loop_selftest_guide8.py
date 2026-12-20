"""execution_loop_selftest_guide8.py — _selftest 第二十五刀抽出的
指南落地8主题簇（外审修复32，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第2245-2650行，起于注释「# ---- 指南落地8 三方互异」，
止于返工3最后一个 check 结束）：三方互异/核验覆盖/核验过期 +
刑部返工三条件探针，共18条 check。段内局部变量段后零引用。
函数体除统一去4空格缩进（原8空格→函数体4空格）外零改写，
切片脚本留档 frontend-20261218/外审修复32-切片.py，段 sha
对账见施工报告。原位置只留一行同序调用。

本簇跑 _selftest 共享临时账本（BATCH-8 系列批次留账，依赖前段
已入账的 B-m1/B-m2 等条目），非自有隔离账本；同序调用保证账本
状态演进与拆前逐字一致。与指南4段同名的 _batch/_bb 等均在段内
先赋值后使用，无跨段值流（symtable 亲核为段内 local）。

参数注入理由：check 必须传 _selftest 原闭包（ok 状态靠它 nonlocal
累积，新建 check 会丢失败计数）；refused/register/unregister 是
_selftest 内闭包（捕获 wstate 等夹具），传同一闭包对象，
register/unregister 对 wstate 的变更照常回传；now/ledger/workers
是 _selftest 局部量，随参传入同一对象，段内零重绑。本模块禁止
import execution_loop_selftest（对方 import 本模块，反向即循环）
也禁止 import execution_loop。其余自由名本模块自行从兄弟模块
import 同一对象：CHECK_FUTURE_TOLERANCE_SEC/batch_supervisor_alerts/
find_batch ← execution_loop_supervisor_alerts，_record_coverage
← execution_loop_coverage，find_item ← execution_loop_record_guard，
fmt_time ← execution_loop_helpers，read_ledger
← execution_loop_ledger_read，reconcile ← execution_loop_reconcile，
batch_close/batch_register/mutate_ledger/supervisor_handover/
supervisor_heartbeat ← execution_loop_ledger_write，timedelta 为
stdlib。已知边界：monkeypatch/重绑 execution_loop_selftest 上的
上述名字不影响本模块内部引用（函数 __globals__ 指向本模块），
日后打桩须打本模块路径；经参数注入的闭包/对象本身被打桩仍生效。
"""
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_coverage import _record_coverage  # noqa: E402
from execution_loop_helpers import fmt_time  # noqa: E402
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    batch_close, batch_register, mutate_ledger, supervisor_handover,
    supervisor_heartbeat,
)
from execution_loop_reconcile import reconcile  # noqa: E402
from execution_loop_record_guard import find_item  # noqa: E402
from execution_loop_supervisor_alerts import (  # noqa: E402
    CHECK_FUTURE_TOLERANCE_SEC, batch_supervisor_alerts, find_batch,
)


def run_guide8_checks(check, refused, now, ledger, workers, register,
                      unregister):
    # ---- 指南落地8 三方互异/核验覆盖/核验过期（待刑部审）
    _fc8 = fmt_time(now + timedelta(minutes=30))
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
            "升级", now, shangshu="sup-8", taizi="taizi-1")),
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
            "升级", now, shangshu="shang-1", taizi="sup-8")),
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
            "升级", now, shangshu="same-1", taizi="same-1")),
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "shang-1",
            "升级", now, shangshu="shang-1", taizi="taizi-1")),
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
            "升级", now, shangshu="route-b1", taizi="taizi-1")),
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
            "升级", now, shangshu="shang-1", taizi="刑部")),
        refused(lambda: batch_register(
            ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
            "升级", now, shangshu="shang-1")),
    ]
    check("落地8三方同人/接替撞尚书/尚书太子兼任成员审查/只给一方拒绝账本不变",
          all("三方互异" in e for e in _errs[:4])
          and "兼任" in _errs[4] and "兼任" in _errs[5]
          and "须同给" in _errs[6]
          and ledger.read_bytes() == _bb
          and find_batch(read_ledger(ledger), "BATCH-8X") is None,
          f" errs={_errs}")
    _batch = batch_register(
        ledger, "BATCH-8", ["B-m1", "B-m2"], "sup-8", _fc8,
        "sup-9", "核验过期10分钟升级尚书接替", now,
        shangshu="shang-1", taizi="taizi-1")
    check("落地8三方真id入同一批次记录字段齐",
          _batch["尚书真id"] == "shang-1"
          and _batch["太子真id"] == "taizi-1"
          and "三方互异已核" in _batch["处置记录"][0]["detail"])
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8", "B-m1已核", "", now)),
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8",
            "B-m10已核；未覆盖：B-m2", "", now)),
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8", "B-m1已核；未覆盖：无",
            "", now)),
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8", "B-m1已核", "", now,
            uncovered_members=["B-m1"])),
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8", "逐路核完", "", now,
            checked_members=["B-m1", "B-absent"])),
    ]
    check("落地8核验未覆盖未明标/子串冒充/未覆盖无伪造/声明不符/非成员拒绝账本不变",
          "未覆盖全部成员且未明标" in _errs[0]
          and "B-m2" in _errs[0]
          and "未明标" in _errs[1] and "B-m1" in _errs[1]
          and "未明标" in _errs[2]
          and "不符" in _errs[3] and "非本批成员" in _errs[4]
          and ledger.read_bytes() == _bb,
          f" errs={_errs}")
    _batch = supervisor_heartbeat(
        ledger, "BATCH-8", "sup-8", "B-m1已核落盘；未覆盖：B-m2",
        "催办B-m2", now)
    _rec = _batch["逐路核验记录"][-1]
    _bb = ledger.read_bytes()
    _err = refused(lambda: batch_close(
        ledger, "BATCH-8", "sup-8", "想凭部分核验收口", now))
    check("落地8部分覆盖明标入账落覆盖未覆盖字段+最近核验未全覆盖拒绝收口账本不变",
          _rec["覆盖成员"] == ["B-m1"]
          and _rec["未覆盖成员"] == ["B-m2"]
          and "最近核验未覆盖全成员" in _err and "B-m2" in _err
          and ledger.read_bytes() == _bb)
    register("sup-8")
    supervisor_heartbeat(ledger, "BATCH-8", "sup-8", "",
                         "只处置保鲜心跳", now + timedelta(minutes=11))
    _rep = reconcile(ledger, workers, now + timedelta(minutes=12))
    _b8 = [a for a in _rep["alerts"] if a["id"] == "BATCH-8"]
    check("落地8核验过期>10分钟报警且只处置新鲜心跳压不住",
          any(a["type"] == "监督核验过期" for a in _b8)
          and not any(a["type"] == "监督心跳过期" for a in _b8)
          and not any(a["type"] == "批次三方未登记" for a in _b8),
          f" b8={[(a['type'], a['detail'][:40]) for a in _b8]}")
    _batch = supervisor_heartbeat(
        ledger, "BATCH-8", "sup-8", "逐路核完", "",
        now + timedelta(minutes=12),
        checked_members=["B-m1", "B-m2"])
    _batch = batch_close(ledger, "BATCH-8", "sup-8",
                         "全覆盖核验后收口", now + timedelta(minutes=12))
    _rep = reconcile(ledger, workers, now + timedelta(minutes=60))
    check("落地8结构化全覆盖核验后收口成功+已收口核验过期不报",
          _batch["状态"] == "已收口"
          and _batch["逐路核验记录"][-1]["覆盖成员"]
          == ["B-m1", "B-m2"]
          and not any(a["id"] == "BATCH-8" for a in _rep["alerts"]))
    unregister("sup-8")
    # 接替三方防塌陷：override 接替人=尚书/下一接替人=太子拒绝
    batch_register(ledger, "BATCH-8B", ["B-m1"], "sup-8b", _fc8,
                   "sup-9b", "升级尚书", now,
                   shangshu="shang-1", taizi="taizi-1")
    supervisor_heartbeat(ledger, "BATCH-8B", "sup-8b",
                         "B-m1已核", "", now)
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: supervisor_handover(
            ledger, "BATCH-8B", "shang-1", "已对账", "失联", now,
            override_successor=True,
            override_reason="登记接替人失联")),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-8B", "sup-9b", "已对账", "失联", now,
            next_successor="taizi-1")),
    ]
    _unchanged8 = ledger.read_bytes() == _bb
    _batch = supervisor_handover(
        ledger, "BATCH-8B", "sup-9b", "已对账原批次保留",
        "原监督失联", now, next_successor="sup-10b")
    supervisor_heartbeat(ledger, "BATCH-8B", "sup-9b",
                         "B-m1接手全覆盖核验", "", now)
    _batch = batch_close(ledger, "BATCH-8B", "sup-9b",
                         "接替全覆盖后收口", now)
    check("落地8接替人撞尚书/下一接替人撞太子拒绝账本不变+正常接替收口",
          all("三方塌陷" in e for e in _errs) and _unchanged8
          and _batch["状态"] == "已收口")
    # 旧批次兼容：无尚书/太子字段+旧核验无覆盖字段不判损坏，
    # 三方未登记明标报警；恰10分钟核验不报过期；时刻垃圾报异常
    _legacy_doc = {"commitments": [dict(
        find_item(read_ledger(ledger), "B-m1"))],
        "batches": [{"batch_id": "BATCH-OLD",
                     "成员承诺ids": ["B-m1"],
                     "监督真id": "sup-old",
                     "首次检查期限": fmt_time(now),
                     "失联接替人": "sup-old2",
                     "升级条件": "升级尚书",
                     "心跳时间戳": fmt_time(now),
                     "逐路核验记录": [
                         {"at": fmt_time(now - timedelta(minutes=10)),
                          "by": "sup-old", "detail": "B-m1已核"}],
                     "处置记录": [], "状态": "进行中"}]}
    _types = {a["type"] for a in batch_supervisor_alerts(
        _legacy_doc, {"sup-old": {"id": "sup-old",
                                  "heartbeatAt": fmt_time(now)}},
        now)}
    _legacy_doc["batches"][0]["逐路核验记录"][0]["at"] = "垃圾时刻"
    _types2 = {a["type"] for a in batch_supervisor_alerts(
        _legacy_doc, {"sup-old": {"id": "sup-old",
                                  "heartbeatAt": fmt_time(now)}},
        now)}
    check("落地8旧批次无三方字段明标未登记不判损坏+恰10分钟不报核验过期+时刻不可解析报异常",
          "批次三方未登记" in _types
          and "监督核验过期" not in _types
          and "批次记录畸形" not in _types
          and "监督核验时刻不可解析" in _types2
          and "监督核验过期" not in _types2,
          f" types={_types} types2={_types2}")
    # 监督存活规格：成员心跳新鲜+自报在干但实际动作久远 ->
    # 批次成员疑似卡死（文案点名心跳不救/自报不算/最后动作/
    # 安静时长/阈值/基线样本）；已收口同成员不报。
    _lv_member = dict(find_item(read_ledger(ledger), "B-m1"))
    _lv_member.update({"状态": "在跑", "登记id": "route-b1",
                       "负责席": "工部一席", "证据路径": "",
                       "更新时间": fmt_time(now - timedelta(hours=3)),
                       "目标": "自报在干马上交"})
    _lv_batch = {"batch_id": "BATCH-LV", "成员承诺ids": ["B-m1"],
                 "监督真id": "sup-lv", "尚书真id": "shang-1",
                 "太子真id": "taizi-1",
                 "首次检查期限": fmt_time(now + timedelta(minutes=30)),
                 "失联接替人": "sup-lv2", "升级条件": "升级尚书",
                 "心跳时间戳": fmt_time(now),
                 "逐路核验记录": [{"at": fmt_time(now), "by": "sup-lv",
                                   "detail": "B-m1已核"}],
                 "处置记录": [], "状态": "进行中"}
    _lv_workers = {"sup-lv": {"id": "sup-lv", "fn": "尚书",
                              "heartbeatAt": fmt_time(now)},
                   "route-b1": {"id": "route-b1", "fn": "工部",
                                "task": "正在干活",
                                "startedAt": fmt_time(
                                    now - timedelta(hours=3)),
                                "heartbeatAt": fmt_time(now)}}
    _lv_alerts = batch_supervisor_alerts(
        {"commitments": [_lv_member], "batches": [_lv_batch]},
        _lv_workers, now)
    _lv_stuck = [a for a in _lv_alerts
                 if a["type"] == "批次成员疑似卡死"]
    _lv_closed = batch_supervisor_alerts(
        {"commitments": [_lv_member],
         "batches": [dict(_lv_batch, 状态="已收口")]},
        _lv_workers, now)
    check("监督存活成员心跳新鲜无实际动作报疑似卡死+文案齐",
          len(_lv_stuck) == 1
          and "心跳新鲜不救" in _lv_stuck[0]["detail"]
          and "自报不算" in _lv_stuck[0]["detail"]
          and "最后实际动作=" in _lv_stuck[0]["detail"]
          and "安静 10800 秒超阈值 1800 秒" in _lv_stuck[0]["detail"]
          and "基线=insufficient" in _lv_stuck[0]["detail"]
          and "样本 0 条" in _lv_stuck[0]["detail"],
          f" alerts={_lv_alerts}")
    check("监督存活已收口批次不报成员卡死",
          not any(a["type"] == "批次成员疑似卡死"
                  for a in _lv_closed))
    # 旧批次三方补登记处置入口：空缺借接替补齐，已登记不许改人
    batch_register(ledger, "BATCH-8C", ["B-m1"], "sup-8c", _fc8,
                   "sup-9c", "升级尚书", now)
    supervisor_heartbeat(ledger, "BATCH-8C", "sup-8c",
                         "B-m1已核", "", now)
    _err = refused(lambda: supervisor_handover(
        ledger, "BATCH-8C", "sup-9c", "已对账", "失联", now,
        shangshu="sup-9c", taizi="taizi-1"))
    _batch = supervisor_handover(
        ledger, "BATCH-8C", "sup-9c", "已对账原批次保留",
        "原监督失联", now, next_successor="sup-10c",
        shangshu="shang-1", taizi="taizi-1")
    _bb = ledger.read_bytes()
    _err2 = refused(lambda: supervisor_handover(
        ledger, "BATCH-8C", "sup-10c", "已对账", "再失联", now,
        shangshu="shang-2", taizi="taizi-1"))
    check("落地8旧批次三方借接替补登记+补登记撞新监督拒绝+已登记不许改人账本不变",
          "补登记三方互异" in _err
          and _batch["尚书真id"] == "shang-1"
          and _batch["太子真id"] == "taizi-1"
          and any("三方补登记" in d["detail"]
                  for d in _batch["处置记录"])
          and "不许借接替改人" in _err2
          and ledger.read_bytes() == _bb,
          f" err={_err} err2={_err2}")
    # ---- 指南落地8返工（刑部三条件，待复核）
    # 条件1：矛盾未覆盖相交拒绝（文本/checked/否定紧贴）账本
    # 不变；否定形不算覆盖明标入账；旧记录矛盾复算拒收口。
    batch_register(ledger, "BATCH-8D", ["B-m1", "B-m2"], "sup-8d",
                   _fc8, "sup-9d", "升级尚书", now,
                   shangshu="shang-1", taizi="taizi-1")
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8D", "sup-8d",
            "B-m1已核 B-m2已核；未覆盖：B-m2", "", now)),
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8D", "sup-8d", "未覆盖：B-m2", "",
            now, checked_members=["B-m1", "B-m2"])),
        refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-8D", "sup-8d",
            "B-m1已核 B-m2已核 B-m2未核", "", now)),
    ]
    check("落地8返工1矛盾未覆盖文本/checked/否定紧贴相交拒绝账本不变",
          all("核验覆盖矛盾" in e and "B-m2" in e for e in _errs)
          and ledger.read_bytes() == _bb,
          f" errs={_errs}")
    _batch = supervisor_heartbeat(
        ledger, "BATCH-8D", "sup-8d", "B-m1已核 B-m2未核",
        "催办B-m2", now)
    _rec = _batch["逐路核验记录"][-1]
    _batch = supervisor_heartbeat(
        ledger, "BATCH-8D", "sup-8d", "B-m1没检查 B-m2已核",
        "催办B-m1", now)
    _rec2 = _batch["逐路核验记录"][-1]
    check("落地8返工1未核/没检查否定紧贴形不算覆盖明标入账",
          _rec["覆盖成员"] == ["B-m1"]
          and _rec["未覆盖成员"] == ["B-m2"]
          and _rec2["覆盖成员"] == ["B-m2"]
          and _rec2["未覆盖成员"] == ["B-m1"])
    def _forge_old_check(doc):
        _b = find_batch(doc, "BATCH-8D")
        _b.setdefault("逐路核验记录", []).append(
            {"at": fmt_time(now), "by": "sup-8d",
             "detail": "B-m1已核 B-m2已核；未覆盖：B-m2",
             "覆盖成员": ["B-m1", "B-m2"], "未覆盖成员": []})
        _b.setdefault("逐路核验记录", []).append(
            {"at": fmt_time(now), "by": "sup-8d",
             "detail": "B-m1已核 B-m2已核；未覆盖：B-m2"})
        return dict(_b)
    mutate_ledger(ledger, _forge_old_check)
    _bb = ledger.read_bytes()
    _err = refused(lambda: batch_close(
        ledger, "BATCH-8D", "sup-8d", "想凭矛盾旧记录收口", now))
    _old_cov = _record_coverage(
        ["B-m1", "B-m2"],
        {"detail": "B-m1已核 B-m2已核；未覆盖：B-m2",
         "覆盖成员": ["B-m1", "B-m2"]})
    _unchanged8 = ledger.read_bytes() == _bb
    supervisor_heartbeat(ledger, "BATCH-8D", "sup-8d",
                         "B-m1已核 B-m2已核", "", now)
    _batch = batch_close(ledger, "BATCH-8D", "sup-8d",
                         "真全覆盖后收口", now)
    check("落地8返工1旧记录矛盾复算以未覆盖为准拒收口账本不变+真全覆盖收口",
          "最近核验未覆盖全成员" in _err and "B-m2" in _err
          and _unchanged8
          and _old_cov == (["B-m1"], ["B-m2"])
          and _batch["状态"] == "已收口")
    # 条件2：接替人=尚书旧账报警、半登记同人报警、半登记
    # 补齐空缺放行+改已登记值拒绝。
    def _alert_types(batch):
        _doc = {"commitments": [dict(find_item(
            read_ledger(ledger), "B-m1"))], "batches": [batch]}
        return {a["type"] for a in batch_supervisor_alerts(
            _doc, {"sup-old": {"id": "sup-old",
                               "heartbeatAt": fmt_time(now)}},
            now)}
    _base_old = {"batch_id": "BATCH-OLD2",
                 "成员承诺ids": ["B-m1"],
                 "监督真id": "sup-old",
                 "首次检查期限": fmt_time(now),
                 "升级条件": "升级尚书",
                 "心跳时间戳": fmt_time(now),
                 "逐路核验记录": [{"at": fmt_time(now),
                                   "by": "sup-old",
                                   "detail": "B-m1已核"}],
                 "处置记录": [], "状态": "进行中"}
    _t_succ = _alert_types(dict(
        _base_old, 尚书真id="shang-1", 太子真id="taizi-1",
        失联接替人="shang-1"))
    _t_half = _alert_types(dict(
        _base_old, 尚书真id="sup-old", 太子真id="",
        失联接替人="sup-old2"))
    _t_placeholder = _alert_types(dict(
        _base_old, 尚书真id="shang-1", 太子真id="taizi-1",
        失联接替人="待尚书另行登记"))
    check("落地8返工2接替人等于尚书旧账报三方同人+半登记同人照报+占位接替不误报",
          "批次三方同人" in _t_succ
          and "批次三方未登记" not in _t_succ
          and "批次三方同人" in _t_half
          and "批次三方未登记" in _t_half
          and "批次三方同人" not in _t_placeholder,
          f" succ={_t_succ} half={_t_half}")
    batch_register(ledger, "BATCH-8E", ["B-m1"], "sup-8e", _fc8,
                   "sup-9e", "升级尚书", now)
    def _make_half(doc):
        _b = find_batch(doc, "BATCH-8E")
        _b["尚书真id"] = "shang-1"
        _b["太子真id"] = ""
        return dict(_b)
    mutate_ledger(ledger, _make_half)
    supervisor_heartbeat(ledger, "BATCH-8E", "sup-8e",
                         "B-m1已核", "", now)
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: supervisor_handover(
            ledger, "BATCH-8E", "sup-9e", "已对账", "失联", now,
            shangshu="shang-2", taizi="taizi-1")),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-8E", "sup-9e", "已对账", "失联", now,
            shangshu="shang-1")),
    ]
    _unchanged8 = ledger.read_bytes() == _bb
    _batch = supervisor_handover(
        ledger, "BATCH-8E", "sup-9e", "已对账原批次保留",
        "原监督失联", now, next_successor="sup-10e",
        taizi="taizi-1")
    check("落地8返工2半登记只给空缺补齐放行留痕+改已登记值/只给已登记方拒绝账本不变",
          "不许借接替改人" in _errs[0]
          and "须同给" in _errs[1] and _unchanged8
          and _batch["尚书真id"] == "shang-1"
          and _batch["太子真id"] == "taizi-1"
          and any("三方补登记补齐空缺" in d["detail"]
                  for d in _batch["处置记录"]),
          f" errs={_errs}")
    batch_register(ledger, "BATCH-8F", ["B-m1"], "sup-8f", _fc8,
                   "sup-9f", "升级尚书", now)
    def _make_half2(doc):
        _b = find_batch(doc, "BATCH-8F")
        _b["尚书真id"] = ""
        _b["太子真id"] = "taizi-1"
        return dict(_b)
    mutate_ledger(ledger, _make_half2)
    _batch = supervisor_handover(
        ledger, "BATCH-8F", "sup-9f", "已对账原批次保留",
        "原监督失联", now, shangshu="shang-1", taizi="taizi-1")
    check("落地8返工2半登记同给两方已登记全等补齐空缺放行",
          _batch["尚书真id"] == "shang-1"
          and _batch["太子真id"] == "taizi-1"
          and any("三方补登记补齐空缺" in d["detail"]
                  for d in _batch["处置记录"]))
    # 条件3：未来核验时刻超容差报异常且不压过期；恰容差不误报。
    _t_future = _alert_types(dict(
        _base_old, 尚书真id="shang-1", 太子真id="taizi-1",
        失联接替人="sup-old2",
        逐路核验记录=[
            {"at": fmt_time(now - timedelta(minutes=11)),
             "by": "sup-old", "detail": "B-m1已核"},
            {"at": fmt_time(now + timedelta(hours=2)),
             "by": "sup-old", "detail": "B-m1已核"}]))
    _t_tol = _alert_types(dict(
        _base_old, 尚书真id="shang-1", 太子真id="taizi-1",
        失联接替人="sup-old2",
        逐路核验记录=[
            {"at": fmt_time(now + timedelta(
                seconds=CHECK_FUTURE_TOLERANCE_SEC)),
             "by": "sup-old", "detail": "B-m1已核"}]))
    _t_future_only = _alert_types(dict(
        _base_old, 尚书真id="shang-1", 太子真id="taizi-1",
        失联接替人="sup-old2",
        逐路核验记录=[
            {"at": fmt_time(now + timedelta(hours=2)),
             "by": "sup-old", "detail": "B-m1已核"}]))
    check("落地8返工3未来核验时刻报异常不压过期+恰容差60秒不误报+全未来不报过期不可解析",
          "监督核验时刻在未来" in _t_future
          and "监督核验过期" in _t_future
          and "监督核验时刻在未来" not in _t_tol
          and "监督核验过期" not in _t_tol
          and "监督核验时刻在未来" in _t_future_only
          and "监督核验过期" not in _t_future_only
          and "监督核验时刻不可解析" not in _t_future_only,
          f" future={_t_future} tol={_t_tol}")
