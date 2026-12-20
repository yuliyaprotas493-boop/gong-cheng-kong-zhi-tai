"""execution_loop_selftest_rustdual.py — _selftest 第二十八刀抽出的
transition+prepare/refill Rust 单判定主题簇（外审修复35，施工完成
待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第1512-1906行，起于注释「# ---- transition-check 单判定
对照+生产探针（补位续批B）」，止于 prepare/refill 对照小矩阵
check、第1907行焊账本刑部审条件2注释之前）：transition 全矩阵
2304例 Python 纯判定 vs Rust 逐例比、回执结论校验、暂停/终态
拦截、transition 二进制缺失 fail-closed 与 TRANSITION_RUST_CHECK=0
回滚、prepare/refill 正常放行/幂等/非法状态、prepare/refill
二进制缺失 fail-closed 与 PREPARE/REFILL_RUST_CHECK=0 回滚、
prepare/refill 对照小矩阵，共21条 check。函数体除统一去4空格
缩进（原8空格→函数体4空格）外零改写，切片脚本留档
frontend-20261218/外审修复35-切片.py，段 sha 对账见施工报告。
原位置只留一行同序调用。

泄漏口径（本簇风险面，亲核定版）：段内 a/t/x 仅为推导式变量
（genexpr/dictcomp），Python3 推导式自有作用域、拆前即不泄漏；
段内其余局部名段后唯一再读的 err 在段后先写后读，其余段后
零引用，故本函数无返回值回填、不改语义。os.environ 两组开关
（CONSOLE_CORE_BIN/TRANSITION_RUST_CHECK 与 CONSOLE_CORE_BIN/
PREPARE_RUST_CHECK/REFILL_RUST_CHECK）经 try/finally 恢复
saved_env，为进程级共享状态、与拆前同一时序。共享账本
ledger/workers 夹具同序调用保状态演进与拆前逐字一致。

参数注入理由（14名）：check 必须传 _selftest 原闭包（ok 状态靠
它 nonlocal 累积）；refused/prepare/state_of 是 _selftest 内闭包
（prepare/state_of 捕获 ledger/quota_live/seat_bindings/
skills_dir/seats_dir/td 夹具），传同一闭包对象；base/now/td/
ledger/workers/good/quota_live/seat_bindings/pass_receipt/stale_q
是 _selftest 局部量，随参传入同一对象，段内对14参零重绑
（base 只经 {**base, ...} 展开不改本体）。本模块禁止 import
execution_loop_selftest（对方 import 本模块，反向即循环）也禁止
import execution_loop。其余自由名本模块自行从兄弟模块 import
同一对象：STATUSES/_rust_transition_check/
_transition_reject_reason ← execution_loop_transition，
_receipt_passes/_receipt_rejects ← execution_loop_receipt，
fmt_time/is_paused ← execution_loop_helpers，add_item/adjudicate/
claim_item/mutate_ledger/update_status
← execution_loop_ledger_write，refill_plan
← execution_loop_batch_gate，find_item
← execution_loop_record_guard，_prepare_decide/_prepare_facts/
_shared_precheck_facts ← execution_loop_prepare_facts，
_refill_decide/_refill_facts ← execution_loop_refill_facts，
_rust_prepare_check/_rust_refill_check
← execution_loop_rust_core，json/os/timedelta 为 stdlib。
已知边界：monkeypatch/重绑 execution_loop_selftest 上的上述
import 名不影响本模块内部引用（函数 __globals__ 指向本模块），
日后打桩须打本模块路径；经参数注入的闭包/对象本身被打桩仍
生效。
"""
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_batch_gate import refill_plan  # noqa: E402
from execution_loop_helpers import fmt_time, is_paused  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    add_item, adjudicate, claim_item, mutate_ledger, update_status,
)
from execution_loop_prepare_facts import (  # noqa: E402
    _prepare_decide, _prepare_facts, _shared_precheck_facts,
)
from execution_loop_receipt import _receipt_passes, _receipt_rejects  # noqa: E402
from execution_loop_record_guard import find_item  # noqa: E402
from execution_loop_refill_facts import _refill_decide, _refill_facts  # noqa: E402
from execution_loop_rust_core import (  # noqa: E402
    _rust_prepare_check, _rust_refill_check,
)
from execution_loop_transition import (  # noqa: E402
    STATUSES, _rust_transition_check, _transition_reject_reason,
)


def run_rustdual_checks(check, refused, prepare, state_of, base, now, td,
                        ledger, workers, good, quota_live, seat_bindings,
                        pass_receipt, stale_q):
    # ---- transition-check 单判定对照+生产探针（补位续批B）
    # 同输入同输出全矩阵：入口2×起态8(含乱态)×止态8(含乱态)×回执结论9
    # (含条件1五串未通过/没通过/不予通过/尚未通过/有条件通过)
    # ×字段2(普通/暂停变体)=2304 例，Python 纯判定机器码 vs Rust 逐例比。
    tc_cases = 0
    tc_mismatch = []
    for tc_mode in ("update-status", "adjudicate"):
        for tc_from in STATUSES + ["乱态"]:
            for tc_to in STATUSES + ["乱态"]:
                for tc_verdict in (None, "通过", "封驳: 不通过", "有条件",
                                   "未通过", "没通过", "不予通过",
                                   "尚未通过", "有条件通过"):
                    for tc_fields in ([["目标", "普通目标"]],
                                      [["目标", "種 種 暂停探针"]]):
                        tc_cases += 1
                        py = _transition_reject_reason(
                            tc_mode, tc_from, tc_to, tc_fields, tc_verdict)
                        py_code = py[0] if py else "ok"
                        rust, rust_reject = _rust_transition_check(
                            tc_mode, tc_from, tc_to, tc_fields, tc_verdict)
                        rust_code = rust_reject[0] \
                            if rust == "rejected" else rust
                        if py_code != rust_code:
                            tc_mismatch.append(
                                (tc_mode, tc_from, tc_to, tc_verdict,
                                 tc_fields, py_code, rust_code))
    check(f"transition单判定对照全矩阵{tc_cases}例零不一致",
          tc_cases == 2304 and not tc_mismatch,
          f" mismatch={tc_mismatch[:5]}")
    # 暂停变体额外字段形（键名/标识/全角）对照同拒 paused。
    tc_paused_ok = True
    for tc_fields in ([["種種项目", "x"]], [["project", "Zhong-Zhong"]],
                      [["目标", "second chance 续作"]],
                      [["目标", "ｓｅｃｏｎｄｃｈａｎｃｅ"]]):
        for tc_mode, tc_from, tc_to in (
                ("update-status", "待派", "阻塞"),
                ("adjudicate", "未知", "待派")):
            py = _transition_reject_reason(
                tc_mode, tc_from, tc_to, tc_fields, None)
            rust, rust_reject = _rust_transition_check(
                tc_mode, tc_from, tc_to, tc_fields, None)
            if not (py and py[0] == "paused" and rust == "rejected"
                    and rust_reject[0] == "paused"):
                tc_paused_ok = False
    check("transition暂停变体键名/标识/全角对照同拒", tc_paused_ok)
    # 生产路径：非法迁移 Rust 拒绝账本不变。
    before = ledger.read_bytes()
    err = refused(lambda: update_status(
        ledger, "WELD-TEST-rust", "完成", now,
        review_receipt=str(pass_receipt)))
    check("Rust拒绝非法迁移账本不变",
          "Rust transition-check 拒绝" in err
          and "illegal_transition" in err
          and ledger.read_bytes() == before, f" {err}")
    # 生产路径：暂停全拦+关闭出口（条件2 方案ii）：update 全拦、
    # adjudicate 迁待派拦、迁阻塞无通过回执拒，账本不变。
    before = ledger.read_bytes()
    err1 = refused(lambda: update_status(
        ledger, "WELD-TEST-paused", "阻塞", now, reason="暂停探针"))
    err2 = refused(lambda: adjudicate(
        ledger, "WELD-TEST-paused", "待派", now, reason="暂停探针",
        evidence=str(td / "evidence.md")))
    err3 = refused(lambda: adjudicate(
        ledger, "WELD-TEST-paused", "阻塞", now, reason="暂停探针",
        evidence=str(td / "evidence.md")))
    check("暂停项目update全拦/adjudicate非出口拦/出口无回执拒账本不变",
          "paused" in err1 and "paused" in err2
          and "receipt_not_passed" in err3
          and ledger.read_bytes() == before,
          f" {err1} | {err2} | {err3}")
    # 条件1 原回执校验：否定/条件结论不得迁完成，未封驳不得迁封驳。
    def verdict_receipt(name, verdict):
        rp = td / name
        rp.write_text(json.dumps(
            {"schema": "console-receipt/v1", "result": verdict},
            ensure_ascii=False), encoding="utf-8")
        return str(rp)
    tc_receipt_ok = True
    for v in ("未通过", "没通过", "不予通过", "尚未通过", "有条件通过",
              "有条件", "封驳", "不通过", "conditional pass",
              "not passed", "password", "暂缓通过", "暫緩通過",
              "暂缓", "延期通过", "待定", "待复审", "deferred",
              "pending pass", "on hold"):
        if not _receipt_passes(verdict_receipt("v-receipt.json", v)):
            tc_receipt_ok = False
    for v in ("通过", "无条件通过", "pass", "PASS", "ＰＡＳＳ"):
        if _receipt_passes(verdict_receipt("v-receipt.json", v)):
            tc_receipt_ok = False
    for v in ("未封驳", "尚未封驳", "有条件通过", "通过",
              "not rejected", "暂缓通过", "暂缓", "延期", "待定",
              "deferred", "pending"):
        if not _receipt_rejects(verdict_receipt("v-receipt.json", v)):
            tc_receipt_ok = False
    for v in ("封驳", "不通过", "未通过", "reject", "fail"):
        if _receipt_rejects(verdict_receipt("v-receipt.json", v)):
            tc_receipt_ok = False
    check("条件1原回执校验否定/条件/未封驳变体同口径", tc_receipt_ok)
    # 条件1 定向对照：变体结论迁完成/封驳双侧同码。
    tc_verdict_ok = True
    for v in ("未通过", "有条件通过", "不通过", "封驳", "通过",
              "无条件通过", "未封驳", "conditional pass",
              "not passed", "not rejected", "ＰＡＳＳ", "password",
              "暂缓通过", "暂缓", "延期通过", "待定", "deferred"):
        for tc_to in ("完成", "封驳返工"):
            py = _transition_reject_reason(
                "update-status", "待审", tc_to,
                [["目标", "普通目标"]], v)
            py_code = py[0] if py else "ok"
            rust, rust_reject = _rust_transition_check(
                "update-status", "待审", tc_to,
                [["目标", "普通目标"]], v)
            rust_code = rust_reject[0] if rust == "rejected" else rust
            if py_code != rust_code:
                tc_verdict_ok = False
    check("条件1回执变体对照同码(完成/封驳)", tc_verdict_ok)
    # 条件2 五入口同拦暂停变体（全角/繁体/空格）：claim/prepare/
    # refill/update/adjudicate 非出口全拦，is_paused 单一实现。
    add_item(ledger, {**base, "id": "WELD-TEST-paused-fw",
                      "优先级": 99,
                      "目标": "ｓｅｃｏｎｄｃｈａｎｃｅ 续作"}, now)
    fw_item = state_of("WELD-TEST-paused-fw")
    err_claim = refused(lambda: claim_item(
        ledger, "WELD-TEST-paused-fw", "路A", now))
    rc_fw, out_fw = prepare("WELD-TEST-paused-fw")
    plan_fw = refill_plan(ledger, workers, 50, now,
                          review_capacity=10,
                          kill_switch=td / "no.kill",
                          quota_live=quota_live,
                          seat_bindings=seat_bindings)
    fw_skipped = {x["id"]: x["reason"] for x in plan_fw["skipped"]}
    err_update = refused(lambda: update_status(
        ledger, "WELD-TEST-paused-fw", "阻塞", now, reason="全角探针"))
    err_adj = refused(lambda: adjudicate(
        ledger, "WELD-TEST-paused-fw", "待派", now, reason="全角探针",
        evidence=str(td / "evidence.md")))
    check("条件2全角暂停五入口同拦(claim/prepare/refill/update/adjudicate)",
          is_paused(fw_item)
          and is_paused({"目标": "種 種 探针"})
          and is_paused({"目标": "second chance"})
          and "暂停" in err_claim and rc_fw != 0 and "暂停" in out_fw
          and "WELD-TEST-paused-fw" not in
          [r["id"] for r in plan_fw["recommend"]]
          and "暂停" in fw_skipped.get("WELD-TEST-paused-fw", "")
          and "paused" in err_update and "paused" in err_adj,
          f" {err_claim} | {out_fw[-120:]} | {err_update} | {err_adj}")
    # 条件2 关闭出口真走：全角暂停条目 adjudicate 迁阻塞须
    # 理由+证据+通过回执，有条件通过回执拒、通过回执放行留痕。
    cond_receipt = verdict_receipt("cond-receipt.json", "有条件通过")
    before = ledger.read_bytes()
    err_cond = refused(lambda: adjudicate(
        ledger, "WELD-TEST-paused-fw", "阻塞", now,
        reason="历史暂停条目关闭", evidence=str(td / "evidence.md"),
        review_receipt=cond_receipt))
    adjudicate(ledger, "WELD-TEST-paused-fw", "阻塞", now,
               reason="历史暂停条目关闭",
               evidence=str(td / "evidence.md"),
               review_receipt=str(pass_receipt))
    fw_after = state_of("WELD-TEST-paused-fw")
    check("条件2暂停关闭出口迁阻塞(有条件拒/通过放行+留痕)",
          "receipt_not_passed" in err_cond
          and fw_after["状态"] == "阻塞"
          and any("暂停关闭出口" in t["detail"]
                  for t in fw_after["迁移留痕"]))
    # 出口迁完成同口径：暂停条目有条件通过拒、通过放行关闭。
    add_item(ledger, {**base, "id": "WELD-TEST-paused-done",
                      "优先级": 99, "目标": "种种历史条目"}, now)
    err_cond2 = refused(lambda: adjudicate(
        ledger, "WELD-TEST-paused-done", "完成", now,
        reason="历史关闭", evidence=str(td / "evidence.md"),
        review_receipt=cond_receipt))
    adjudicate(ledger, "WELD-TEST-paused-done", "完成", now,
               reason="历史关闭", evidence=str(td / "evidence.md"),
               review_receipt=str(pass_receipt))
    check("条件2暂停关闭出口迁完成(有条件拒/通过放行)",
          bool(err_cond2)
          and state_of("WELD-TEST-paused-done")["状态"] == "完成")
    # 生产路径：终态不可迁（update 与 adjudicate 都拦）。
    before = ledger.read_bytes()
    err1 = refused(lambda: update_status(
        ledger, "WELD-TEST-self", "待派", now))
    err2 = refused(lambda: adjudicate(
        ledger, "WELD-TEST-self", "待派", now, reason="终态探针",
        evidence=str(td / "evidence.md")))
    check("终态update/adjudicate不可迁账本不变",
          "terminal" in err1 and "terminal" in err2
          and ledger.read_bytes() == before, f" {err1} | {err2}")
    # 二进制缺失 fail-closed + TRANSITION_RUST_CHECK=0 回滚明标。
    saved_env = {k: os.environ.get(k) for k in
                 ("CONSOLE_CORE_BIN", "TRANSITION_RUST_CHECK")}
    try:
        os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
        os.environ.pop("TRANSITION_RUST_CHECK", None)
        before = ledger.read_bytes()
        err = refused(lambda: update_status(
            ledger, "WELD-TEST-rust", "阻塞", now, reason="缺失探针"))
        check("transition二进制缺失fail-closed账本不变明标回滚",
              "fail-closed" in err and "TRANSITION_RUST_CHECK=0" in err
              and ledger.read_bytes() == before, f" {err}")
        os.environ["TRANSITION_RUST_CHECK"] = "0"
        rolled = update_status(ledger, "WELD-TEST-rust", "阻塞", now,
                               reason="回滚探针")
        check("TRANSITION_RUST_CHECK=0回滚纯Python明标disabled降级",
              rolled.get("rustCheck") == "disabled"
              and rolled.get("engine") == "python"
              and rolled.get("degraded") is True
              and any("disabled" in tr["detail"]
                      for tr in state_of("WELD-TEST-rust")["迁移留痕"]))
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    back = update_status(ledger, "WELD-TEST-rust", "待派", now)
    check("transition单判定正常迁移rustCheck=ok/engine=rust",
          back.get("rustCheck") == "ok"
          and back.get("engine") == "rust"
          and back.get("degraded") is False
          and state_of("WELD-TEST-rust")["状态"] == "待派")
    # ---- prepare/refill Rust 单判定生产探针+对照小矩阵（补位续批B）
    add_item(ledger, {**base, "id": "T-dual", "优先级": 96}, now)
    rc, out = prepare("T-dual")
    check("prepare单判定正常放行明标rust单判定",
          rc == 0 and "prepare判定=rust单判定" in out
          and "可 spawn" in out, f" rc={rc} out尾={out[-200:]}")
    rc, out = prepare("T-dual")
    check("prepare单判定幂等明标不双清单",
          rc == 0 and "幂等" in out and "rust单判定" in out
          and "可 spawn" not in out)
    add_item(ledger, {**base, "id": "T-dual-badstatus",
                      "优先级": 96}, now)

    def _set_status(cid, status):
        def apply(doc):
            find_item(doc, cid)["状态"] = status
        mutate_ledger(ledger, apply)
    _set_status("T-dual-badstatus", "乱态")
    before = ledger.read_bytes()
    rc, out = prepare("T-dual-badstatus")
    check("prepare非法状态单判定拒绝账本不变",
          rc != 0 and "状态=乱态" in out and "可 spawn" not in out
          and ledger.read_bytes() == before, f" {out[-200:]}")
    _set_status("T-dual-badstatus", "阻塞")
    plan_dual = refill_plan(ledger, workers, 99, now,
                            review_capacity=99, daily_spawn_limit=99,
                            kill_switch=td / "no.kill",
                            quota_live=quota_live,
                            seat_bindings=seat_bindings)
    check("refill单判定正常计划rustCheck=ok/engine=rust",
          plan_dual.get("rustCheck") == "ok"
          and "refill判定=rust单判定" in plan_dual["note"]
          and plan_dual.get("engine") == "rust"
          and plan_dual.get("degraded") is False)
    saved_env = {k: os.environ.get(k) for k in
                 ("CONSOLE_CORE_BIN", "PREPARE_RUST_CHECK",
                  "REFILL_RUST_CHECK")}
    try:
        os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
        os.environ.pop("PREPARE_RUST_CHECK", None)
        os.environ.pop("REFILL_RUST_CHECK", None)
        add_item(ledger, {**base, "id": "T-dual-missing",
                          "优先级": 96}, now)
        before = ledger.read_bytes()
        rc, out = prepare("T-dual-missing")
        check("prepare二进制缺失fail-closed账本不变明标回滚",
              rc != 0 and "fail-closed" in out
              and "PREPARE_RUST_CHECK=0" in out
              and "可 spawn" not in out
              and ledger.read_bytes() == before, f" {out[-200:]}")
        plan_missing = refill_plan(
            ledger, workers, 99, now, review_capacity=99,
            daily_spawn_limit=99, kill_switch=td / "no.kill",
            quota_live=quota_live, seat_bindings=seat_bindings)
        check("refill二进制缺失fail-closed不推荐明标",
              plan_missing.get("rustCheck") == "fail_closed"
              and plan_missing.get("degraded") is True
              and plan_missing["recommend"] == []
              and any("fail-closed" in a
                      for a in plan_missing["alerts"]))
        os.environ.pop("CONSOLE_CORE_BIN", None)
        os.environ["PREPARE_RUST_CHECK"] = "0"
        os.environ["REFILL_RUST_CHECK"] = "0"
        rc, out = prepare("T-dual-missing")
        plan_off = refill_plan(
            ledger, workers, 99, now, review_capacity=99,
            daily_spawn_limit=99, kill_switch=td / "no.kill",
            quota_live=quota_live, seat_bindings=seat_bindings)
        check("PREPARE/REFILL_RUST_CHECK=0回滚纯Python明标disabled降级",
              rc == 0 and "prepare判定=disabled" in out
              and "降级非等价" in out
              and plan_off.get("rustCheck") == "disabled"
              and plan_off.get("engine") == "python"
              and plan_off.get("degraded") is True
              and "降级非等价" in plan_off["note"])
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    # 对照小矩阵（全量矩阵见推进-A-矩阵测试.py）：prepare 状态×
    # 领取×guard×阶段、precheck 通道×额度、refill 合成场景，
    # Python 纯判定机器码 vs Rust 逐例比。
    dual_mismatch = []
    dual_cases = 0
    shared_facts = _shared_precheck_facts(quota_live, seat_bindings,
                                          now)
    for d_status in STATUSES + ["乱态"]:
        for d_claim in ("none", "active-mismatch", "expired"):
            for d_guard in ("ok", "kill", "full"):
                for d_phase in ("pre", "claim"):
                    d_item = {**base, "id": "T-matrix",
                              "状态": d_status}
                    if d_claim != "none":
                        d_item["领取"] = {
                            "holder": "路A", "token_hash": "h",
                            "expires_at": fmt_time(
                                now + timedelta(seconds=600)
                                if d_claim == "active-mismatch"
                                else now - timedelta(seconds=1))}
                    d_doc = {"meta": {"daily_spawn": {
                        now.date().isoformat():
                        50 if d_guard == "full" else 0}},
                        "commitments": [d_item]}
                    kill_path = td / "matrix.kill"
                    if d_guard == "kill":
                        kill_path.write_text("x", encoding="utf-8")
                    elif kill_path.exists():
                        kill_path.unlink()
                    d_facts = _prepare_facts(
                        d_phase, d_item, d_doc, ledger, good,
                        ["gongbu-1", "xingbu"], now,
                        kill_switch=kill_path, shared=shared_facts)
                    py_outcome, py_code, py_coded = \
                        _prepare_decide(d_facts)
                    _rc, rust_outcome, rust_code, rust_pq = \
                        _rust_prepare_check(d_facts)
                    dual_cases += 1
                    if (py_outcome, py_code,
                            [c for c, _m in py_coded]) != \
                            (rust_outcome, rust_code, rust_pq):
                        dual_mismatch.append(
                            (d_status, d_claim, d_guard, d_phase,
                             py_code, rust_code))
    if (td / "matrix.kill").exists():
        (td / "matrix.kill").unlink()
    for d_channel in ("glm", "codex", "kimi", ""):
        for d_quota in (quota_live, td / "no-quota.json", stale_q):
            d_item = {**base, "id": "T-matrix", "负责通道": d_channel}
            d_shared = _shared_precheck_facts(d_quota, seat_bindings,
                                              now)
            d_facts = _prepare_facts(
                "pre", d_item, {"meta": {"daily_spawn": {}}},
                ledger, good, ["gongbu-1", "xingbu"], now,
                shared=d_shared)
            py_outcome, py_code, py_coded = _prepare_decide(d_facts)
            _rc, rust_outcome, rust_code, rust_pq = \
                _rust_prepare_check(d_facts)
            dual_cases += 1
            if (py_outcome, py_code, [c for c, _m in py_coded]) != \
                    (rust_outcome, rust_code, rust_pq):
                dual_mismatch.append((d_channel, str(d_quota),
                                      py_code, rust_code))
    refill_cases = 0
    for d_target, d_kill, d_cap in (
            (0, False, 3), (2, False, 3), (9, False, 1),
            (9, True, 3), (9, False, 0)):
        d_doc = {"meta": {"daily_spawn": {}}, "commitments": [
            {**base, "id": "M-run", "状态": "在跑",
             "写锁": ["scripts/a.py"]},
            {**base, "id": "M-1", "状态": "待派", "优先级": 1},
            {**base, "id": "M-2", "状态": "待派", "优先级": 2,
             "写锁": ["scripts"]},
            {**base, "id": "M-3", "状态": "封驳返工", "优先级": 3,
             "依赖": ["M-1"]},
            {**base, "id": "M-4", "状态": "待派", "优先级": 4,
             "待批准": True},
            {**base, "id": "M-5", "状态": "待审", "优先级": 5},
        ]}
        d_facts = _refill_facts(
            d_doc, 1, d_target, now, review_capacity=d_cap,
            daily_spawn_limit=50, kill_on=d_kill,
            shared=shared_facts)
        py_plan = _refill_decide(d_facts)
        _rc, rust_plan = _rust_refill_check(d_facts)
        refill_cases += 1
        if (py_plan["gap"], py_plan["want"], py_plan["recommend"],
                [(s["id"], s["code"]) for s in py_plan["skipped"]]) != \
                (rust_plan["gap"], rust_plan["want"],
                 rust_plan["recommend"],
                 [(s["id"], s["code"]) for s in rust_plan["skipped"]]):
            dual_mismatch.append((d_target, d_kill, d_cap,
                                  py_plan, rust_plan))
    check(f"prepare/refill单判定对照小矩阵{dual_cases}+{refill_cases}例零不一致",
          not dual_mismatch, f" mismatch={dual_mismatch[:3]}")
