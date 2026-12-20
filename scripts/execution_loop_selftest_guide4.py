"""execution_loop_selftest_guide4.py — _selftest 第二十六刀抽出的
指南落地4主题簇（外审修复33，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第1961-2245行，起于注释「# ---- 指南落地4 监督入账本」，
止于返工3最后一个 check 结束、第2246行 run_guide8_checks 调用
之前）：批次同一记录/心跳/接替/收口/指纹 + 指南13指纹子段 +
指南4返工三条件，共18条 check。段内局部变量段后零引用。函数体
除统一去4空格缩进（原8空格→函数体4空格）外零改写，切片脚本
留档 frontend-20261218/外审修复33-切片.py，段 sha 对账见施工
报告。原位置只留一行同序调用。

本簇跑 _selftest 共享临时账本（往共享账本入 B-m1/B-m2/B-paused
并登记 BATCH-1/2、R1-R3 等批次，后段指南8依赖 B-m1/B-m2 已入账），
非自有隔离账本；同序调用保证账本状态演进与拆前逐字一致。

参数注入理由：check 必须传 _selftest 原闭包（ok 状态靠它 nonlocal
累积，新建 check 会丢失败计数）；refused/register/unregister 是
_selftest 内闭包（register/unregister 捕获 wstate 并写 workers
文件），传同一闭包对象，wstate 变更照常回传；base/now/ledger/
workers/td 是 _selftest 局部量，随参传入同一对象，段内零重绑
（base 只经 {**base, ...} 展开不改本体）。本模块禁止 import
execution_loop_selftest（对方 import 本模块，反向即循环）也禁止
import execution_loop。其余自由名本模块自行从兄弟模块 import
同一对象：fmt_time ← execution_loop_helpers，read_ledger
← execution_loop_ledger_read，add_item/batch_close/batch_register/
supervisor_handover/supervisor_heartbeat
← execution_loop_ledger_write，LedgerCorrupt/_ledger_fingerprint/
empty_ledger ← execution_loop_pure_facts，reconcile
← execution_loop_reconcile，find_item
← execution_loop_record_guard，find_batch
← execution_loop_supervisor_alerts，json/timedelta 为 stdlib。
已知边界：monkeypatch/重绑 execution_loop_selftest 上的上述名字
不影响本模块内部引用（函数 __globals__ 指向本模块），日后打桩须
打本模块路径；经参数注入的闭包/对象本身被打桩仍生效。
"""
import json
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_helpers import fmt_time  # noqa: E402
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    add_item, batch_close, batch_register, supervisor_handover,
    supervisor_heartbeat,
)
from execution_loop_pure_facts import (  # noqa: E402
    LedgerCorrupt, _ledger_fingerprint, empty_ledger,
)
from execution_loop_reconcile import reconcile  # noqa: E402
from execution_loop_record_guard import find_item  # noqa: E402
from execution_loop_supervisor_alerts import find_batch  # noqa: E402


def run_guide4_checks(check, refused, base, now, ledger, workers, td,
                      register, unregister):
    # ---- 指南落地4 监督入账本（批次同一记录/心跳/接替/收口/指纹）
    add_item(ledger, {**base, "id": "B-m1", "登记id": "route-b1"}, now)
    add_item(ledger, {**base, "id": "B-m2", "登记id": "route-b2"}, now)
    add_item(ledger, {**base, "id": "B-paused", "目标": "种种暂停项"}, now)
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: batch_register(
            ledger, "BATCH-X", ["B-m1"], "route-b1",
            fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
        refused(lambda: batch_register(
            ledger, "BATCH-X", ["B-m1"], "刑部",
            fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
        refused(lambda: batch_register(
            ledger, "BATCH-X", ["B-absent"], "sup-1",
            fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
        refused(lambda: batch_register(
            ledger, "BATCH-X", ["B-paused"], "sup-1",
            fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
        refused(lambda: batch_register(
            ledger, "BATCH-X", ["B-m1"], "sup-1",
            fmt_time(now + timedelta(minutes=30)), "sup-1", "升级尚书", now)),
    ]
    check("落地4批次登记兼任/成员不存在/暂停/接替同人拒绝账本不变",
          all(_errs) and "兼任" in _errs[0] and "兼任" in _errs[1]
          and "不在账本" in _errs[2] and "暂停" in _errs[3]
          and ledger.read_bytes() == _bb
          and find_batch(read_ledger(ledger), "BATCH-X") is None,
          f" errs={_errs}")
    _batch = batch_register(
        ledger, "BATCH-1", ["B-m1", "B-m2"], "sup-1",
        fmt_time(now + timedelta(minutes=30)), "sup-2",
        "心跳过期10分钟升级尚书接替", now)
    check("落地4批次登记入账本同一记录字段齐",
          _batch["状态"] == "进行中" and _batch["监督真id"] == "sup-1"
          and _batch["成员承诺ids"] == ["B-m1", "B-m2"]
          and _batch["首次检查期限"] and _batch["失联接替人"] == "sup-2"
          and _batch["升级条件"] and _batch["登记时刻"]
          and _batch["心跳时间戳"] == "" and _batch["逐路核验记录"] == []
          and len(_batch["处置记录"]) == 1
          and find_batch(read_ledger(ledger), "BATCH-1") is not None)
    _err = refused(lambda: batch_register(
        ledger, "BATCH-1", ["B-m1"], "sup-9",
        fmt_time(now + timedelta(minutes=30)), "sup-8", "升级", now))
    check("落地4批次重复登记拒绝", "已登记" in _err)
    # 首次检查逾期+监督无登记报警（now+31min 演练口径直调 reconcile）
    register("route-b1"); register("route-b2")
    _rep = reconcile(ledger, workers, now + timedelta(minutes=31))
    _types = {(a["type"], a["id"]) for a in _rep["alerts"]}
    check("落地4首次检查逾期无核验+监督无登记逐批报警",
          ("监督首次检查逾期", "BATCH-1") in _types
          and ("监督无登记", "BATCH-1") in _types
          and _rep["batches_open"] == ["BATCH-1"]
          and _rep["batch_supervisor_alert_count"] >= 2,
          f" types={sorted(t for t in _types if t[1] == 'BATCH-1')}")
    _bb = ledger.read_bytes()
    _err = refused(lambda: supervisor_heartbeat(
        ledger, "BATCH-1", "sup-冒名", "B-m1已开工", "", now))
    _err2 = refused(lambda: supervisor_heartbeat(
        ledger, "BATCH-1", "sup-1", "", "", now))
    check("落地4心跳冒名/空心跳拒绝账本不变",
          "不符" in _err and "空心跳" in _err2
          and ledger.read_bytes() == _bb)
    register("sup-1")
    _batch = supervisor_heartbeat(
        ledger, "BATCH-1", "sup-1", "B-m1已开工落盘;B-m2未开工",
        "催办B-m2", now)
    check("落地4心跳匹配追加核验处置同记录",
          _batch["心跳时间戳"] == fmt_time(now)
          and len(_batch["逐路核验记录"]) == 1
          and _batch["处置记录"][-1]["detail"] == "催办B-m2")
    _rep = reconcile(ledger, workers, now + timedelta(minutes=11))
    _types = {(a["type"], a["id"]) for a in _rep["alerts"]}
    check("落地4心跳过期>10分钟+监督登记过期报警",
          ("监督心跳过期", "BATCH-1") in _types
          and ("监督登记过期", "BATCH-1") in _types)
    _err = refused(lambda: supervisor_handover(
        ledger, "BATCH-1", "sup-2", "", "原监督失联", now))
    check("落地4接替无对账声明拒绝", "对账" in _err)
    _batch = supervisor_handover(
        ledger, "BATCH-1", "sup-2", "已对账原批次保留逐路核完",
        "原监督失联", now, next_successor="sup-3")
    _rep = reconcile(ledger, workers, now)
    _types = {(a["type"], a["id"]) for a in _rep["alerts"]}
    check("落地4接替留痕监督中断明标+报警",
          _batch["状态"] == "监督中断" and _batch["监督真id"] == "sup-2"
          and _batch["失联接替人"] == "sup-3"
          and _batch["心跳时间戳"] == ""
          and any("旧监督 sup-1" in d["detail"]
                  for d in _batch["处置记录"])
          and ("监督中断待恢复", "BATCH-1") in _types)
    _err = refused(lambda: supervisor_heartbeat(
        ledger, "BATCH-1", "sup-1", "旧监督残留心跳", "", now))
    register("sup-2")
    _batch = supervisor_heartbeat(
        ledger, "BATCH-1", "sup-2", "B-m1在跑;B-m2已催办", "", now)
    check("落地4旧监督心跳拒绝+接替人首心跳恢复进行中",
          "不符" in _err and _batch["状态"] == "进行中"
          and any(d["action"] == "接替恢复"
                  for d in _batch["处置记录"]))
    # 空核验批次不许收口；正常收口后不再报警
    batch_register(ledger, "BATCH-2", ["B-m1"], "sup-2",
                   fmt_time(now + timedelta(minutes=30)), "sup-3",
                   "升级尚书", now)
    _err = refused(lambda: batch_close(
        ledger, "BATCH-2", "sup-2", "想收口", now))
    _batch = batch_close(ledger, "BATCH-1", "sup-2",
                         "证据收齐送独审", now)
    _rep = reconcile(ledger, workers,
                     now + timedelta(minutes=60))
    check("落地4无核验收口拒绝+已收口不报警",
          "无逐路核验" in _err and _batch["状态"] == "已收口"
          and not any(a["id"] == "BATCH-1" for a in _rep["alerts"])
          and "BATCH-1" not in _rep["batches_open"])
    # 指纹含 batches：手改批次/删 batches 均检出
    _raw = json.loads(ledger.read_text(encoding="utf-8"))
    _raw["batches"][0]["监督真id"] = "手改监督"
    _tamper = td / "tamper-batches.json"
    _tamper.write_text(json.dumps(_raw, ensure_ascii=False),
                       encoding="utf-8")
    try:
        read_ledger(_tamper); _tamper_ok = False
    except LedgerCorrupt as e:
        _tamper_ok = "指纹不符" in str(e)
    _raw2 = json.loads(ledger.read_text(encoding="utf-8"))
    del _raw2["batches"]
    _del = td / "del-batches.json"
    _del.write_text(json.dumps(_raw2, ensure_ascii=False),
                    encoding="utf-8")
    try:
        read_ledger(_del); _del_ok = False
    except LedgerCorrupt as e:
        _del_ok = "指纹不符" in str(e)
    check("落地4指纹含batches手改/删batches检出拒绝",
          _tamper_ok and _del_ok)
    # 指南落地13：指纹含 compass_baseline，删基准/非对象检出；
    # empty_ledger 不预置基准（未登记明标由派发闸拦）
    _cbase = {"version": "v-test", "fingerprint": "0" * 64}
    _cdoc = {"schema": "console-commitments/v1",
             "meta": {"daily_spawn": {}, "version": 1},
             "commitments": [], "batches": [],
             "compass_baseline": _cbase}
    _cdoc["meta"]["fingerprint"] = _ledger_fingerprint(_cdoc)
    _cpath = td / "compass-ledger.json"
    _cpath.write_text(json.dumps(_cdoc, ensure_ascii=False),
                      encoding="utf-8")
    _c_ok = read_ledger(_cpath)["compass_baseline"] == _cbase
    _cdel = json.loads(json.dumps(_cdoc))
    del _cdel["compass_baseline"]
    _cdel_path = td / "compass-deleted.json"
    _cdel_path.write_text(json.dumps(_cdel, ensure_ascii=False),
                          encoding="utf-8")
    try:
        read_ledger(_cdel_path); _cdel_ok = False
    except LedgerCorrupt as e:
        _cdel_ok = "指纹不符" in str(e)
    _cbad = json.loads(json.dumps(_cdoc))
    _cbad["compass_baseline"] = "手改字符串"
    _cbad["meta"]["fingerprint"] = _ledger_fingerprint(_cbad)
    _cbad_path = td / "compass-badshape.json"
    _cbad_path.write_text(json.dumps(_cbad, ensure_ascii=False),
                          encoding="utf-8")
    try:
        read_ledger(_cbad_path); _cbad_ok = False
    except LedgerCorrupt as e:
        _cbad_ok = "compass_baseline 不是对象" in str(e)
    check("落地13指纹含compass_baseline删基准/非对象检出+空账不预置",
          _c_ok and _cdel_ok and _cbad_ok
          and "compass_baseline" not in empty_ledger())
    # 旧账兼容：无 batches 键+旧口径指纹载入，首次机制写入迁移
    _legacy = td / "legacy-nobatches.json"
    _ldoc = {"schema": "console-commitments/v1",
             "meta": {"daily_spawn": {}, "version": 3},
             "commitments": [dict(find_item(read_ledger(ledger), "B-m1"))]}
    _ldoc["meta"]["fingerprint"] = _ledger_fingerprint(_ldoc)
    _legacy.write_text(json.dumps(_ldoc, ensure_ascii=False),
                       encoding="utf-8")
    _lread = read_ledger(_legacy)
    add_item(_legacy, {**base, "id": "B-legacy-new"}, now)
    _lraw = json.loads(_legacy.read_text(encoding="utf-8"))
    check("落地4旧账无batches兼容载入+首次写入迁移重焊",
          len(_lread["commitments"]) == 1
          and _lraw.get("batches") == []
          and _lraw["meta"]["fingerprint"]
          == _ledger_fingerprint(_lraw)
          and read_ledger(_legacy)["batches"] == [])
    # ---- 指南落地4返工（刑部条件1-3）
    # 条件1：只处置新鲜心跳压不住首次逾期；有核验后不报
    batch_register(ledger, "BATCH-R1", ["B-m1"], "sup-r1",
                   fmt_time(now + timedelta(minutes=10)), "sup-r2",
                   "升级尚书", now)
    register("sup-r1")
    supervisor_heartbeat(ledger, "BATCH-R1", "sup-r1", "",
                         "只处置未核验", now + timedelta(minutes=9))
    _rep = reconcile(ledger, workers, now + timedelta(minutes=11))
    _r1 = [a for a in _rep["alerts"] if a["id"] == "BATCH-R1"]
    _r1_overdue = [a for a in _r1 if a["type"] == "监督首次检查逾期"]
    supervisor_heartbeat(ledger, "BATCH-R1", "sup-r1",
                         "B-m1已开工落盘", "",
                         now + timedelta(minutes=11))
    _rep = reconcile(ledger, workers, now + timedelta(minutes=12))
    check("落地4返工1只处置新鲜心跳压不住首次逾期+有核验后不报",
          len(_r1_overdue) == 1
          and "有心跳无核验" in _r1_overdue[0]["detail"]
          and not any(a["type"] == "监督心跳过期" for a in _r1)
          and not any(a["id"] == "BATCH-R1"
                      and a["type"] == "监督首次检查逾期"
                      for a in _rep["alerts"]),
          f" r1={[(a['type'], a['detail'][:40]) for a in _r1]}")
    unregister("sup-r1")
    # 条件2：任意新人绕登记/override 无理由/下一接替人=旧或现任
    # 监督一律拒绝账本不变；登记接替人成功；override 留痕成功
    batch_register(ledger, "BATCH-R2", ["B-m1"], "sup-a",
                   fmt_time(now + timedelta(minutes=30)), "sup-b",
                   "升级尚书", now)
    supervisor_heartbeat(ledger, "BATCH-R2", "sup-a",
                         "B-m1旧监督已核验", "", now)
    _bb = ledger.read_bytes()
    _errs = [
        refused(lambda: supervisor_handover(
            ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now)),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now,
            override_successor=True)),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now,
            override_reason="登记接替人也失联")),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-R2", "sup-b", "已对账", "失联", now,
            next_successor="sup-a")),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-R2", "sup-b", "已对账", "失联", now,
            next_successor="sup-b")),
        refused(lambda: supervisor_handover(
            ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now,
            next_successor="sup-a", override_successor=True,
            override_reason="登记接替人也失联")),
    ]
    check("落地4返工2任意新人绕登记/override缺件/下一接替人等于旧或现任拒绝账本不变",
          "不等于" in _errs[0] and "登记失联接替人" in _errs[0]
          and "override" in _errs[1] and "override" in _errs[2]
          and "下一接替人不得等于旧监督/现任监督" in _errs[3]
          and "下一接替人不得等于旧监督/现任监督" in _errs[4]
          and "下一接替人不得等于旧监督/现任监督" in _errs[5]
          and ledger.read_bytes() == _bb
          and find_batch(read_ledger(ledger), "BATCH-R2")["监督真id"]
          == "sup-a",
          f" errs={_errs}")
    _batch = supervisor_handover(
        ledger, "BATCH-R2", "sup-b", "已对账原批次保留",
        "原监督失联", now, next_successor="sup-c")
    batch_register(ledger, "BATCH-R3", ["B-m1"], "sup-d",
                   fmt_time(now + timedelta(minutes=30)), "sup-e",
                   "升级尚书", now)
    _batch3 = supervisor_handover(
        ledger, "BATCH-R3", "stranger-x", "已对账原批次保留",
        "原监督与登记接替人均失联", now, next_successor="sup-f",
        override_successor=True,
        override_reason="登记接替人 sup-e 同步失联，尚书改派")
    check("落地4返工2登记接替人接替成功+显式override理由入处置记录",
          _batch["监督真id"] == "sup-b" and _batch["状态"] == "监督中断"
          and _batch3["监督真id"] == "stranger-x"
          and any("override 接替留痕" in d["detail"]
                  and "登记失联接替人 sup-e" in d["detail"]
                  and "尚书改派" in d["detail"]
                  for d in _batch3["处置记录"]))
    # 条件3：监督中断凭旧核验收口拒绝；只处置心跳恢复进行中
    # 无接手后新核验仍拒绝；新核验后收口成功
    _bb = ledger.read_bytes()
    _err = refused(lambda: batch_close(
        ledger, "BATCH-R2", "sup-b", "想凭旧核验收口", now))
    _unchanged = ledger.read_bytes() == _bb
    supervisor_heartbeat(ledger, "BATCH-R2", "sup-b", "",
                         "接手只处置未核验", now)
    _bb = ledger.read_bytes()
    _err2 = refused(lambda: batch_close(
        ledger, "BATCH-R2", "sup-b", "恢复了想收口", now))
    _unchanged = _unchanged and ledger.read_bytes() == _bb
    supervisor_heartbeat(ledger, "BATCH-R2", "sup-b",
                         "B-m1接手后逐路核验", "", now)
    _batch = batch_close(ledger, "BATCH-R2", "sup-b",
                         "接手核验后收口", now)
    check("落地4返工3监督中断拒绝收口+无接手新核验拒绝+新核验后收口成功",
          "监督中断" in _err and "无接手后新逐路核验" in _err2
          and _unchanged and _batch["状态"] == "已收口",
          f" err={_err} err2={_err2}")
