"""execution_loop_selftest_guide11.py — _selftest 第二十七刀抽出的
指南落地11主题簇（外审修复34，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第1964-2183行，起于注释「# ---- 指南落地11 批次事前
硬拦专例」，止于 unregister route-b1/route-b2、第2184行
run_guide16_18_checks 调用之前）：未入批 claim+prepare 硬拦/
refill+储备不计未入批/入批放行/存量不追溯/监督中断拦与恢复/
迁在跑同拦/封驳返工已收口须新批/返工1锁内幂等竞态/返工2收尾
清理落账文案，共9条 check。段内局部变量段后零引用。函数体除
统一去4空格缩进（原8空格→函数体4空格）外零改写，切片脚本留档
frontend-20261218/外审修复34-切片.py，段 sha 对账见施工报告。
原位置只留一行同序调用。

本簇用独立临时账本 td/guide11.json（不污染 _selftest 共享账本），
但 register/unregister 写共享 workers 夹具（route-g1/g2/g3 登记、
段末注销 route-g1/g3 与 sup-1/sup-2/route-b1/route-b2），同序
调用保证 workers 状态演进与拆前逐字一致。

开关与打桩语义（本簇风险面，逐项对齐）：段首把
_batch_gate_module._BATCH_GATE_SELFTEST_BYPASS 关回 False 真测
硬拦、段末恢复 True 供后段；返工1把
_ledger_write_module.mutate_ledger 打桩为 _race_mutate、try/
finally 恢复 _orig_mutate。两处均为模块属性赋值（非裸名赋值，
无须 global），本模块 import 的是同两个模块对象，赋值打到同一
模块属性；被测函数（claim_item/dispatch_prepare/update_status/
refill_plan/reserve_assessment 等）经各自 __globals__ 读开关/
mutate_ledger，查找路径与拆前完全一致。段内直调的 mutate_ledger
（返工2造数）是本模块 import 的同一函数对象，与拆前 selftest
import 名同义（打桩期间不直调，恢复后才直调）。

参数注入理由（16名）：check 必须传 _selftest 原闭包（ok 状态靠
它 nonlocal 累积）；refused/register/unregister 是 _selftest 内
闭包（register/unregister 捕获 wstate 并写 workers 文件），传
同一闭包对象，wstate 变更照常回传；base/now/td/workers/
_compass_dir/good/seats_dir/quota_live/seat_bindings/skills_dir/
receipt 是 _selftest 局部量、_reg_base 是 _selftest 内 import 的
compass_fingerprint.register_baseline，随参传入同一对象，段内
对16参零重绑（base 只经 {**base, ...} 展开不改本体）。本模块
禁止 import execution_loop_selftest（对方 import 本模块，反向即
循环）也禁止 import execution_loop。其余自由名本模块自行从兄弟
模块 import 同一对象：_batch_gate_module/refill_plan/
reserve_assessment ← execution_loop_batch_gate，
_ledger_write_module/_finalize_prepare/add_item/batch_close/
batch_register/claim_item/dispatch_prepare/mutate_ledger/
supervisor_handover/supervisor_heartbeat/update_status
← execution_loop_ledger_write，file_sha256/fmt_time
← execution_loop_helpers，read_ledger
← execution_loop_ledger_read，find_item
← execution_loop_record_guard，find_batch
← execution_loop_supervisor_alerts，timedelta 为 stdlib。
已知边界：monkeypatch/重绑 execution_loop_selftest 上的上述
import 名不影响本模块内部引用（函数 __globals__ 指向本模块），
日后打桩须打本模块路径；经参数注入的闭包/对象本身被打桩仍
生效；对 batch_gate/ledger_write 两模块属性的打桩（开关/
mutate_ledger）因同模块对象照常生效。
"""
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import execution_loop_batch_gate as _batch_gate_module  # noqa: E402 批次门开关唯一持有者，经模块属性重绑
from execution_loop_batch_gate import refill_plan, reserve_assessment  # noqa: E402
from execution_loop_helpers import file_sha256, fmt_time  # noqa: E402
from execution_loop_ledger_read import read_ledger  # noqa: E402
import execution_loop_ledger_write as _ledger_write_module  # noqa: E402 账本写簇持有者，竞态打桩经模块属性
from execution_loop_ledger_write import (  # noqa: E402
    _finalize_prepare, add_item, batch_close, batch_register,
    claim_item, dispatch_prepare, mutate_ledger, supervisor_handover,
    supervisor_heartbeat, update_status,
)
from execution_loop_record_guard import find_item  # noqa: E402
from execution_loop_supervisor_alerts import find_batch  # noqa: E402


def run_guide11_checks(check, refused, base, now, td, workers, register,
                       unregister, _reg_base, _compass_dir, good,
                       seats_dir, quota_live, seat_bindings, skills_dir,
                       receipt):
    # ---- 指南落地11 批次事前硬拦专例（关回自测开关真测，
    # 独立临时账本，不污染既有夹具；结束恢复绕过供手改检出段）
    _batch_gate_module._BATCH_GATE_SELFTEST_BYPASS = False
    _gl = td / "guide11.json"
    _reg_base(_gl, _compass_dir, version="selftest",
              rulings=["每项必审"], registrar="尚书",
              confirmed_by="Muse")  # 检查12基准夹具（指南落地13）
    for _gid in ("G1", "G2", "G3"):
        add_item(_gl, {**base, "id": _gid, "优先级": 1,
                       "登记id": f"route-{_gid.lower()}"}, now)
    _gv = read_ledger(_gl)["meta"]["version"]
    _gerr = refused(lambda: claim_item(_gl, "G1", "路G", now))
    _grc, _gout = dispatch_prepare(
        _gl, "G1", good, ["gongbu-1", "xingbu"], seats_dir, now,
        record_dir=td / "receipts", quota_live=quota_live,
        seat_bindings=seat_bindings, skills_dir=skills_dir)
    check("落地11未入批claim+prepare硬拦点名batch-register账本不变",
          "G1" in _gerr and "batch-register" in _gerr
          and _grc == 1 and "batch-register" in _gout
          and read_ledger(_gl)["meta"]["version"] == _gv
          and find_item(read_ledger(_gl), "G1")["状态"] == "待派",
          f" err={_gerr} rc={_grc}")
    _gplan = refill_plan(_gl, workers, 2, now, quota_live=quota_live,
                         seat_bindings=seat_bindings)
    _gres = reserve_assessment(read_ledger(_gl), 0, now,
                               quota_live=quota_live,
                               seat_bindings=seat_bindings)
    check("落地11refill不推荐未入批+储备不计未入批明标skipped",
          not _gplan["recommend"]
          and any(x["id"] == "G1" and "batch-register" in x["reason"]
                  for x in _gplan["skipped"])
          and _gres["dispatchable_pool_count"] == 0
          and any(x["id"] == "G1" for x in _gres["skipped"]),
          f" plan={_gplan['recommend']} skipped={_gplan['skipped']}")
    _gfc = fmt_time(now + timedelta(minutes=30))
    batch_register(_gl, "BG1", ["G1"], "sup-g1", _gfc, "sup-g1b",
                   "升级尚书", now, shangshu="shang-g",
                   taizi="taizi-g")
    _gclaim = claim_item(_gl, "G1", "路G", now)
    _grc, _gout = dispatch_prepare(
        _gl, "G1", good, ["gongbu-1", "xingbu"], seats_dir, now,
        record_dir=td / "receipts", quota_live=quota_live,
        seat_bindings=seat_bindings, skills_dir=skills_dir,
        claim_token=_gclaim["claim_token"])
    register("route-g1")
    _grun = refused(lambda: update_status(
        _gl, "G1", "在跑", now, workers_path=workers,
        worker_id="route-g1", claim_token=_gclaim["claim_token"]))
    check("落地11入进行中批次claim+prepare+迁在跑放行",
          _grc == 0 and not _grun
          and find_item(read_ledger(_gl), "G1")["状态"] == "在跑",
          f" rc={_grc} err={_grun} out尾={_gout[-200:]}")
    # 存量不追溯：批次收口后在跑迁待审/完成不拦
    supervisor_heartbeat(_gl, "BG1", "sup-g1", "G1已开工落盘",
                         "继续盯", now)
    batch_close(_gl, "BG1", "sup-g1", "证据收齐送独审", now)
    _gerr = refused(lambda: update_status(_gl, "G1", "待审", now))
    _gerr2 = refused(lambda: update_status(
        _gl, "G1", "完成", now, review_receipt=str(receipt)))
    check("落地11存量在跑批次已收口迁待审完成不追溯拦",
          not _gerr and not _gerr2
          and find_item(read_ledger(_gl), "G1")["状态"] == "完成",
          f" err={_gerr} err2={_gerr2}")
    # 监督中断拦、接替心跳恢复放行
    batch_register(_gl, "BG2", ["G2"], "sup-g2", _gfc, "sup-g2b",
                   "升级尚书", now, shangshu="shang-g",
                   taizi="taizi-g")
    supervisor_handover(_gl, "BG2", "sup-g2b", "已对账原批次保留",
                        "原监督失联", now, next_successor="sup-g2c")
    _gerr = refused(lambda: claim_item(_gl, "G2", "路G", now))
    supervisor_heartbeat(_gl, "BG2", "sup-g2b", "G2已核待派",
                         "接替恢复监督", now)
    _gclaim2 = claim_item(_gl, "G2", "路G", now)
    check("落地11监督中断claim硬拦点名接替恢复+心跳恢复后放行",
          "监督中断" in _gerr and "supervisor-heartbeat" in _gerr
          and bool(_gclaim2["claim_token"]),
          f" err={_gerr}")
    # 迁在跑入口同拦：prepare 后监督中断，迁在跑拒绝账本不变；
    # 接替心跳恢复进行中后放行
    _grc, _gout = dispatch_prepare(
        _gl, "G2", good, ["gongbu-1", "xingbu"], seats_dir, now,
        record_dir=td / "receipts", quota_live=quota_live,
        seat_bindings=seat_bindings, skills_dir=skills_dir,
        claim_token=_gclaim2["claim_token"])
    register("route-g2")
    supervisor_handover(_gl, "BG2", "sup-g2c", "已对账原批次保留",
                        "接替人失联", now, next_successor="sup-g2d")
    _gv = read_ledger(_gl)["meta"]["version"]
    _gerr = refused(lambda: update_status(
        _gl, "G2", "在跑", now, workers_path=workers,
        worker_id="route-g2", claim_token=_gclaim2["claim_token"]))
    _gblocked = ("监督中断" in _gerr
                 and read_ledger(_gl)["meta"]["version"] == _gv
                 and find_item(read_ledger(_gl), "G2")["状态"] == "待派")
    supervisor_heartbeat(_gl, "BG2", "sup-g2c", "G2已核可派",
                         "接替恢复监督", now)
    _gerr2 = refused(lambda: update_status(
        _gl, "G2", "在跑", now, workers_path=workers,
        worker_id="route-g2", claim_token=_gclaim2["claim_token"]))
    check("落地11监督中断迁在跑硬拦账本不变+恢复进行中放行",
          _grc == 0 and _gblocked and not _gerr2
          and find_item(read_ledger(_gl), "G2")["状态"] == "在跑",
          f" rc={_grc} err={_gerr} err2={_gerr2}")
    unregister("route-g2")
    # 封驳返工批次已收口：prepare 拦、须新批重新登记后放行
    batch_register(_gl, "BG3", ["G3"], "sup-g3", _gfc, "sup-g3b",
                   "升级尚书", now, shangshu="shang-g",
                   taizi="taizi-g")
    _grc, _gout = dispatch_prepare(
        _gl, "G3", good, ["gongbu-1", "xingbu"], seats_dir, now,
        record_dir=td / "receipts", quota_live=quota_live,
        seat_bindings=seat_bindings, skills_dir=skills_dir)
    register("route-g3")
    update_status(_gl, "G3", "在跑", now, workers_path=workers,
                  worker_id="route-g3")
    update_status(_gl, "G3", "待审", now)
    _greject = td / "guide11-reject.json"
    _greject.write_text(
        '{"schema":"console-receipt/v1","result":"封驳"}',
        encoding="utf-8")
    update_status(_gl, "G3", "封驳返工", now,
                  review_receipt=str(_greject))
    supervisor_heartbeat(_gl, "BG3", "sup-g3", "G3已封驳返工",
                         "收口送返工", now)
    batch_close(_gl, "BG3", "sup-g3", "本批收口", now)
    _gv = read_ledger(_gl)["meta"]["version"]
    _grc, _gout = dispatch_prepare(
        _gl, "G3", good, ["gongbu-1", "xingbu"], seats_dir, now,
        record_dir=td / "receipts", quota_live=quota_live,
        seat_bindings=seat_bindings, skills_dir=skills_dir)
    _gblocked = (_grc == 1 and "已收口" in _gout
                 and "batch-register" in _gout
                 and read_ledger(_gl)["meta"]["version"] == _gv)
    batch_register(_gl, "BG3R", ["G3"], "sup-g3r", _gfc, "sup-g3rb",
                   "升级尚书", now, shangshu="shang-g",
                   taizi="taizi-g")
    _grc2, _gout2 = dispatch_prepare(
        _gl, "G3", good, ["gongbu-1", "xingbu"], seats_dir, now,
        record_dir=td / "receipts", quota_live=quota_live,
        seat_bindings=seat_bindings, skills_dir=skills_dir)
    check("落地11封驳返工批次已收口prepare硬拦+新批重新登记放行",
          _gblocked and _grc2 == 0
          and find_item(read_ledger(_gl), "G3")["可派"],
          f" rc={_grc} rc2={_grc2} out尾={_gout2[-200:]}")
    # 返工条件1：锁内幂等+批次已收口竞态——锁外预检 proceed 时
    # 批次进行中，首次 mutate（锁内 claim）前模拟并发路已
    # prepare 完成且批次恰收口，锁内 outcome 转幂等仍须先过
    # 批次闸，拒绝且账本不变、不回放「按原清单执行」。
    add_item(_gl, {**base, "id": "G4", "优先级": 1,
                   "登记id": "route-g4"}, now)
    batch_register(_gl, "BG4", ["G4"], "sup-g4", _gfc, "sup-g4b",
                   "升级尚书", now, shangshu="shang-g",
                   taizi="taizi-g")
    _grace = {}
    _orig_mutate = _ledger_write_module.mutate_ledger

    def _race_mutate(path, fn, **kw):
        if not _grace.get("done"):
            _grace["done"] = True

            def _concurrent(doc):
                _it = find_item(doc, "G4")
                _it["状态"] = "待派"
                _it["可派"] = True
                _it["任务书"] = str(good)
                _it["任务书指纹"] = file_sha256(good)
                _it["准备席位"] = ["gongbu-1", "xingbu"]
                _it["准备时刻"] = fmt_time(now)
                find_batch(doc, "BG4")["状态"] = "已收口"
            _orig_mutate(path, _concurrent)
            _grace["version"] = read_ledger(path)["meta"]["version"]
        return _orig_mutate(path, fn, **kw)
    _ledger_write_module.mutate_ledger = _race_mutate
    try:
        _grc, _gout = dispatch_prepare(
            _gl, "G4", good, ["gongbu-1", "xingbu"], seats_dir, now,
            record_dir=td / "receipts", quota_live=quota_live,
            seat_bindings=seat_bindings)
    finally:
        _ledger_write_module.mutate_ledger = _orig_mutate
    check("落地11返工1锁内幂等批次已收口prepare拒账本不变不回放",
          _grc == 1 and "已收口" in _gout
          and "batch-register" in _gout
          and "已准备（幂等）" not in _gout
          and read_ledger(_gl)["meta"]["version"]
          == _grace.get("version"),
          f" rc={_grc} out尾={_gout[-200:]}")
    # 返工条件2：收尾批次闸拒放行文案明标清理落账——prepare
    # 期间批次收口，_finalize 清准备 claim/可派置否落账
    # （version 涨），文案不称账本不变。
    add_item(_gl, {**base, "id": "G5", "优先级": 1,
                   "登记id": "route-g5"}, now)
    batch_register(_gl, "BG5", ["G5"], "sup-g5", _gfc, "sup-g5b",
                   "升级尚书", now, shangshu="shang-g",
                   taizi="taizi-g")

    def _prep_g5(doc):
        _it = find_item(doc, "G5")
        _it["准备中"] = {"token": "tok-g5", "pid": 0,
                         "at": fmt_time(now)}
        _it["可派"] = True
        find_batch(doc, "BG5")["状态"] = "已收口"
    mutate_ledger(_gl, _prep_g5)
    _gv = read_ledger(_gl)["meta"]["version"]
    _applied, _res = _finalize_prepare(
        _gl, "G5", "tok-g5", "待派", now, True, task_path=good,
        seats=["gongbu-1", "xingbu"],
        fingerprint=file_sha256(good))
    _g5 = find_item(read_ledger(_gl), "G5")
    check("落地11返工2收尾批次闸拒文案明标清理落账非账本不变",
          not _applied and "清理已落账" in _res
          and "非账本不变" in _res
          and "拒绝派发，账本不变" not in _res
          and read_ledger(_gl)["meta"]["version"] == _gv + 1
          and _g5["准备中"] == "" and _g5["可派"] is False,
          f" applied={_applied} res={_res}")
    unregister("route-g1"); unregister("route-g3")
    _batch_gate_module._BATCH_GATE_SELFTEST_BYPASS = True
    unregister("sup-1"); unregister("sup-2")
    unregister("route-b1"); unregister("route-b2")
