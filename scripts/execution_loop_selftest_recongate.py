"""execution_loop_selftest_recongate.py — _selftest 第二十九刀抽出的
对账+稳定收口+条件2/5/1 主题簇（外审修复36，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第643-1055行，起于注释「# ---- 对账：说了没派/心跳
过期/登记无账」，止于条件6证据待补 check、第1056行补满+条件7
注释之前）：对账三抓（说了没派/心跳过期/登记无账）与过期未
收工、稳定收口17 finished 无账不自消、稳定收口19 开路即入账、
稳定收口20 同 id 换活 warning/并发8路首登记/mutate no-op 与
CAS、reconcile 自动入账不误报、条件2状态错位与超巡检全状态、
暂停条目超巡检不报、包装器拦截与条件5假席位目录/假名册/假
技能目录/TMPDIR 改道/生产账本伪造技能目录、条件1完成须审查
回执（空/坏 JSON/缺字段/封驳/绑定不符）与证据待补迁待审拒，
共40条 check。函数体除统一去4空格缩进（原8空格→函数体4空格）
外零改写，切片脚本留档 frontend-20261218/外审修复36-切片.py，
段 sha 对账见施工报告。原位置只留一行同序调用。

泄漏口径（本簇风险面，亲核定版）：段内局部名57个，段后首个
顶层事件仅 _/err/err1/err2/it/out/out2/rc/t 9名且全为先写
后读，其余段后零引用；推导式变量自有作用域不泄漏。故本函数
无返回值回填、不改语义。threading 并发8路首登记与 os.environ
TMPDIR 改道（try/finally 恢复 _old_tmpdir）为进程级共享状态、
与拆前同一对象同一时序。共享账本 ledger/workers/wstate 夹具
同序调用保状态演进与拆前逐字一致。

参数注入理由（21名）：check 必须传 _selftest 原闭包（ok 状态靠
它 nonlocal 累积）；refused/write_workers/register/unregister/
state_of/prepare/make_running 是 _selftest 内闭包（捕获
ledger/workers/wstate/quota_live/seat_bindings/skills_dir/
seats_dir/td 夹具），传同一闭包对象；_fake_seat 是
execution_loop_selftest 模块级函数，本模块禁止反向 import 它
（对方 import 本模块，反向即循环），故注入；base/now/td/
ledger/workers/wstate/good/receipt/quota_live/seat_bindings/
seats_dir/skills_dir 是 _selftest 局部量，随参传入同一对象，
段内对21参零重绑（base 只经 {**base, ...} 展开不改本体，
wstate 只 clear() 不重绑）。本模块禁止 import
execution_loop_selftest 也禁止 import execution_loop。其余自由名
本模块自行从兄弟模块 import 同一对象：reconcile
← execution_loop_reconcile，fmt_time/parse_time
← execution_loop_helpers，read_ledger
← execution_loop_ledger_read，LedgerNoOp/add_item/claim_item/
dispatch_prepare/ensure_worker_commitment/mutate_ledger/
update_status ← execution_loop_ledger_write；REPO 同式重算
（HERE.parent，与 execution_loop_selftest 等值 Path）；
json/os/threading/timedelta 为 stdlib。已知边界：monkeypatch/
重绑 execution_loop_selftest 上的上述 import 名不影响本模块
内部引用（函数 __globals__ 指向本模块），日后打桩须打本模块
路径；经参数注入的闭包/对象本身被打桩仍生效。
"""
import json
import os
import sys
import threading
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_helpers import fmt_time, parse_time  # noqa: E402
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    LedgerNoOp, add_item, claim_item, dispatch_prepare,
    ensure_worker_commitment, mutate_ledger, update_status,
)
from execution_loop_reconcile import reconcile  # noqa: E402


def run_recongate_checks(check, refused, base, now, td, ledger, workers,
                         wstate, write_workers, register, unregister,
                         state_of, prepare, make_running, good, receipt,
                         quota_live, seat_bindings, seats_dir, skills_dir,
                         _fake_seat):
    # ---- 对账：说了没派/心跳过期/登记无账
    wstate.clear()
    write_workers()
    rep = reconcile(ledger, workers, now)
    check("说了没派对账抓出", not rep["ok"] and any(
        a["type"] == "说了没派-在跑无登记" and a["id"] == "T1"
        for a in rep["alerts"]))
    register("route-t1", ago=11)
    register("ghost-route")
    rep = reconcile(ledger, workers, now)
    check("心跳过期抓出", any(a["type"] == "心跳过期-在跑无活心跳"
                               for a in rep["alerts"]))
    check("登记无账抓出", any(a["type"] == "登记无账"
                               and a["id"] == "ghost-route"
                               for a in rep["alerts"]))
    # 盲区一：过期未收工无账路点名；在跑引用过期不重复报
    register("expired-ghost", ago=11)
    rep = reconcile(ledger, workers, now)
    check("登记过期未收工点名不漏报不重复",
          any(a["type"] == "登记过期未收工"
              and a["id"] == "expired-ghost" for a in rep["alerts"])
          and not any(a["type"] == "登记过期未收工"
                      and a["id"] == "route-t1"
                      for a in rep["alerts"])
          and "expired-ghost" in rep["workers_expired_unfinished"])
    unregister("expired-ghost")
    # ---- 稳定收口17：finished 无账不自消（24h 窗+负控）
    def _fin(wid, hours_ago, name=None, task="自测", fin_at=None):
        return {"id": wid, "name": name or wid, "fn": "工部",
                "task": task,
                "heartbeatAt": fmt_time(now - timedelta(hours=hours_ago)),
                "finishedAt": fin_at or fmt_time(
                    now - timedelta(hours=hours_ago))}
    workers.write_text(json.dumps({"workers": [
        _fin("fin-ghost", 1),
        _fin("route-t1", 1),          # T1 已引用=已补账不报
        _fin("fin-old", 25),          # 窗外只计数不逐条报
        _fin("backfill-x", 1, name="补登已交付·自测"),
        _fin("fin-marker-only", 1, name="补登已交付·自测"),
        _fin("backfill-nomarker", 1),
        _fin("fin-bad", 1, fin_at="not-a-time"),
    ]}), encoding="utf-8")
    rep = reconcile(ledger, workers, now)
    _fin_alerts = {a["id"] for a in rep["alerts"]
                   if a["type"] == "finished登记无账"}
    check("finished无账窗内不自消逐条报",
          _fin_alerts == {"fin-ghost", "fin-marker-only",
                          "backfill-nomarker", "fin-bad"}
          and set(rep["workers_finished_unledgered"]) == _fin_alerts)
    check("finished已补账/补登双条件/窗外不误报且计数明标",
          "route-t1" not in _fin_alerts
          and "backfill-x" not in _fin_alerts
          and "fin-old" not in _fin_alerts
          and rep["finished_unledgered_outside_window_count"] == 1
          and rep["finished_backfill_excluded_count"] == 1
          and rep["finished_unledgered_window_hours"] == 24)
    write_workers()
    # ---- 稳定收口19 开路即入账（ensure-worker 幂等/阻塞/不绕闸）
    out = ensure_worker_commitment(
        ledger, "auto-route", "自动路", "工部", "自测自动入账", now)
    auto_item = state_of("AUTO-auto-route")
    check("开路自动入账新建阻塞明标不造在跑",
          out["created"] and out["status"] == "阻塞"
          and auto_item["状态"] == "阻塞"
          and auto_item["开路自动入账"] is True
          and auto_item["登记id"] == "auto-route"
          and auto_item["负责席"] == "工部一席"
          and auto_item["审查席"] == "刑部"
          and "非新增授权" in auto_item["授权来源"]
          and "勿重复派发" in auto_item["阻塞原因"]
          and "勿重复派发" in auto_item["下一动作"]
          and not auto_item["可派"] and not auto_item["曾在跑"]
          and auto_item["负责家族"] == ""
          and abs((parse_time(auto_item["巡检时间"]) - now)
                  .total_seconds() - 24 * 3600) < 2)
    ver_before = read_ledger(ledger)["meta"]["version"]
    out2 = ensure_worker_commitment(
        ledger, "auto-route", "自动路", "工部", "自测自动入账", now)
    check("开路自动入账重复登记幂等不重复建不涨版",
          not out2["created"] and out2["existing"]
          and out2["commitment_id"] == "AUTO-auto-route"
          and read_ledger(ledger)["meta"]["version"] == ver_before
          and sum(1 for i in read_ledger(ledger)["commitments"]
                  if i["id"] == "AUTO-auto-route") == 1)
    out3 = ensure_worker_commitment(
        ledger, "route-t1", "已有路", "工部", "已有承诺", now)
    check("开路自动入账已有绑定承诺不重复建",
          not out3["created"] and out3["commitment_id"] == "T1")
    # ---- 稳定收口20 条件1 同 id 换活 warning / 条件2 并发不涨版
    check("同id同信息重登记无warning不误伤",
          "warning" not in out2 and "warning" not in out3)
    ver_before = read_ledger(ledger)["meta"]["version"]
    out_swap = ensure_worker_commitment(
        ledger, "auto-route", "新活路", "刑部", "完全不同的新活", now)
    auto_item = state_of("AUTO-auto-route")
    check("同id换task/fn重登记warning明标不新建不涨版",
          not out_swap["created"] and out_swap["existing"]
          and "旧快照「工部」vs 本次「刑部」" in out_swap.get(
              "warning", "")
          and "旧快照「自测自动入账」vs 本次「完全不同的新活」"
          in out_swap["warning"]
          and "换登记id" in out_swap["warning"]
          and "adjudicate" in out_swap["warning"]
          and auto_item["负责席"] == "工部一席"
          and auto_item["审查席"] == "刑部"
          and read_ledger(ledger)["meta"]["version"] == ver_before
          and sum(1 for i in read_ledger(ledger)["commitments"]
                  if i["id"] == "AUTO-auto-route") == 1)
    out_nonauto = ensure_worker_commitment(
        ledger, "route-t1", "别的名", "兵部", "别的活", now)
    check("非自动条目无快照不强比无warning",
          not out_nonauto["created"]
          and out_nonauto["commitment_id"] == "T1"
          and "warning" not in out_nonauto)
    conc_ledger = td / "并发首登记账本.json"
    barrier = threading.Barrier(8)
    conc_results, conc_errors = [], []

    def _conc_ensure():
        try:
            barrier.wait(timeout=10)
            conc_results.append(ensure_worker_commitment(
                conc_ledger, "conc-route", "并发路", "工部",
                "并发首登记", now))
        except Exception as e:  # noqa: BLE001 自测收集后断言
            conc_errors.append(repr(e))
    conc_threads = [threading.Thread(target=_conc_ensure)
                    for _ in range(8)]
    for t in conc_threads:
        t.start()
    for t in conc_threads:
        t.join(timeout=30)
    conc_doc = read_ledger(conc_ledger)
    check("并发8路首登记只建一条version只涨1",
          not conc_errors and len(conc_results) == 8
          and sum(1 for r in conc_results if r["created"]) == 1
          and sum(1 for r in conc_results if r["existing"]) == 7
          and len(conc_doc["commitments"]) == 1
          and conc_doc["meta"]["version"] == 1,
          f" errors={conc_errors} version="
          f"{conc_doc['meta'].get('version')}")
    out_seq = ensure_worker_commitment(
        conc_ledger, "conc-route", "并发路", "工部", "并发首登记", now)
    check("并发后顺序重复登记仍不涨版无warning",
          out_seq["existing"] and "warning" not in out_seq
          and read_ledger(conc_ledger)["meta"]["version"] == 1)
    noop_out = mutate_ledger(
        conc_ledger, lambda doc: LedgerNoOp({"noop": True}))
    cas_err = refused(lambda: mutate_ledger(
        conc_ledger, lambda doc: LedgerNoOp({"noop": True}),
        expected_version=999))
    check("mutate no-op不写不涨版且CAS照常拦截",
          noop_out == {"noop": True} and bool(cas_err)
          and "CAS 冲突" in cas_err
          and read_ledger(conc_ledger)["meta"]["version"] == 1)
    out4 = ensure_worker_commitment(
        ledger, "auto-xingbu", "审查路", "刑部", "自测审查入账", now)
    xb = state_of("AUTO-auto-xingbu")
    check("开路自动入账刑部施工审查换门下防自审",
          out4["created"] and xb["负责席"] == "刑部"
          and xb["审查席"] == "门下")
    err = refused(lambda: claim_item(
        ledger, "AUTO-auto-route", "自测领取", now))
    check("开路自动入账阻塞不可领取不重复派发",
          bool(err) and state_of("AUTO-auto-route")["状态"] == "阻塞")
    wstate.clear()
    register("auto-route")
    register("ghost-auto")
    rep = reconcile(ledger, workers, now)
    check("reconcile自动入账不误报登记无账且单独点名不洗错位",
          not any(a["type"] == "登记无账" and a["id"] == "auto-route"
                  for a in rep["alerts"])
          and any(a["type"] == "开路自动入账待prepare"
                  and a["id"] == "AUTO-auto-route"
                  for a in rep["alerts"])
          and any(a["type"] == "登记无账" and a["id"] == "ghost-auto"
                  for a in rep["alerts"])
          and "AUTO-auto-route"
          in rep["auto_ledger_pending_prepare_ids"]
          and rep["auto_ledger_pending_prepare_count"]
          == len(rep["auto_ledger_pending_prepare_ids"]) >= 1
          and not rep["ok"])
    workers.write_text(json.dumps({"workers": [
        _fin("auto-route", 1)]}), encoding="utf-8")
    rep = reconcile(ledger, workers, now)
    check("reconcile自动入账finished待处置不假清零",
          any(a["type"] == "开路自动入账待处置"
              and a["id"] == "AUTO-auto-route" for a in rep["alerts"])
          and not any(a["type"] == "finished登记无账"
                      and a["id"] == "auto-route"
                      for a in rep["alerts"]))
    wstate.clear()
    write_workers()
    # ---- 条件2 状态错位 + 超巡检全状态
    add_item(ledger, {**base, "id": "T-mismatch",
                      "登记id": "route-mismatch"}, now)
    register("route-mismatch")
    rep = reconcile(ledger, workers, now)
    check("条件2账本待派+登记真在跑报状态错位",
          not rep["ok"] and any(a["type"] == "状态错位"
                                and a["id"] == "T-mismatch"
                                for a in rep["alerts"]))
    unregister("route-mismatch")
    update_status(ledger, "T-mismatch", "阻塞", now, reason="自测收尾")
    past = fmt_time(now - timedelta(minutes=5))
    add_item(ledger, {**base, "id": "T-late", "巡检时间": past}, now)
    add_item(ledger, {**base, "id": "T-patrol-blocked", "状态": "阻塞",
                      "巡检时间": past}, now)
    add_item(ledger, {**base, "id": "T-patrol-review",
                      "巡检时间": past,
                      "写锁": ["scripts/review-held.py"]}, now)
    good_run, extra = make_running("T-patrol-review", "route-pr")
    update_status(ledger, "T-patrol-review", "待审", now)
    unregister("route-pr")
    add_item(ledger, {**base, "id": "T-patrol-rework",
                      "巡检时间": past}, now)
    good_run2, extra2 = make_running("T-patrol-rework", "route-pw")
    update_status(ledger, "T-patrol-rework", "待审", now)
    patrol_reject = td / "巡检封驳回执.json"
    patrol_reject.write_text(
        '{"schema":"console-receipt/v1","result":"封驳返工"}',
        encoding="utf-8")
    update_status(ledger, "T-patrol-rework", "封驳返工", now,
                  review_receipt=str(patrol_reject))
    unregister("route-pw")
    rep = reconcile(ledger, workers, now)
    types = {a["type"] for a in rep["alerts"]}
    check("条件2待派/阻塞/待审/封驳超巡检全告警",
          good_run and good_run2 and {"待派超巡检", "阻塞超巡检",
          "待审超巡检", "封驳返工超巡检"} <= types,
          f" types={sorted(types)} {extra}{extra2}")
    # 稳定收口15：暂停条目超巡检不报（不可处置），非暂停负控照报
    add_item(ledger, {**base, "id": "T-patrol-paused", "状态": "阻塞",
                      "巡检时间": past,
                      "范围/保留项": "不动种种只自测"}, now)
    rep = reconcile(ledger, workers, now)
    check("暂停条目超巡检不报且非暂停仍报",
          not any(a["id"] == "T-patrol-paused"
                  and a["type"].endswith("超巡检")
                  for a in rep["alerts"])
          and any(a["id"] == "T-patrol-blocked"
                  and a["type"] == "阻塞超巡检"
                  for a in rep["alerts"]))
    # ---- 包装器拦截 + 条件5 假目录/假名册
    add_item(ledger, {**base, "id": "T-bad"}, now)
    bad = td / "坏任务书.md"
    bad.write_text("# 一句话派活\n去干活。\n", encoding="utf-8")
    rc, out = prepare("T-bad", task=bad)
    it = state_of("T-bad")
    check("坏任务书包装器拦截标阻塞", rc != 0 and it["状态"] == "阻塞"
          and bool(it["阻塞原因"]) and not it["可派"])
    check("不过闸绝不输出可 spawn", "可 spawn" not in out)
    add_item(ledger, {**base, "id": "T-noseat"}, now)
    rc, out = prepare("T-noseat", seats=("no-such-seat",))
    check("注入失败不放行", rc != 0 and "可 spawn" not in out
          and state_of("T-noseat")["状态"] == "阻塞")
    fake_seats = td / "fake-bots"
    _fake_seat(fake_seats, "gongbu-1")
    _fake_seat(fake_seats, "xingbu")
    add_item(ledger, {**base, "id": "T-fake", "优先级": 98}, now)
    rc, out = dispatch_prepare(ledger, "T-fake", good,
                               ["gongbu-1", "xingbu"], fake_seats, now,
                               record_dir=td / "receipts")
    check("条件5假席位目录拒绝不双过账本不变",
          rc != 0 and "非白名单" in out and "可 spawn" not in out
          and state_of("T-fake")["状态"] == "待派"
          and not state_of("T-fake")["可派"])
    fake_roster = td / "fake-roster.json"
    fake_roster.write_text('{"agents":[]}', encoding="utf-8")
    rc, out = prepare("T-fake", roster=fake_roster)
    check("条件5假名册拒绝不双过账本不变",
          rc != 0 and "非白名单" in out and "可 spawn" not in out
          and state_of("T-fake")["状态"] == "待派")
    rc, out = prepare("T-fake", skills_dir=REPO)
    check("假技能目录非白名单拒绝不双过账本不变",
          rc != 0 and "非白名单技能来源" in out
          and "可 spawn" not in out
          and state_of("T-fake")["状态"] == "待派")
    # 刑部封驳负例1：TMPDIR 指向任意目录不洗白白名单（临时根钉死 /tmp）
    _old_tmpdir = os.environ.get("TMPDIR")
    os.environ["TMPDIR"] = str(REPO)
    try:
        rc, out = prepare("T-fake", skills_dir=REPO)
    finally:
        if _old_tmpdir is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = _old_tmpdir
    check("TMPDIR改道任意目录仍非白名单拒绝",
          rc != 0 and "非白名单技能来源" in out
          and state_of("T-fake")["状态"] == "待派")
    # 刑部封驳负例2：生产位置账本指临时伪造技能目录拒绝、账本不变
    _prod_ledger = REPO / "backend" / "data" / "commitments.json"
    _prod_before = (_prod_ledger.read_bytes()
                    if _prod_ledger.is_file() else None)
    rc, out = dispatch_prepare(
        _prod_ledger, "T-fake", good, ["gongbu-1", "xingbu"],
        seats_dir, now, record_dir=td / "receipts",
        quota_live=quota_live, seat_bindings=seat_bindings,
        skills_dir=skills_dir)
    check("生产账本指临时伪造技能目录拒绝账本不变",
          rc != 0 and "非白名单技能来源" in out
          and "可 spawn" not in out
          and (_prod_before is None
               or _prod_ledger.read_bytes() == _prod_before))
    add_item(ledger, {**base, "id": "T-noskill", "优先级": 97}, now)
    rc, out = prepare("T-noskill", skills_dir=td / "no-skills")
    check("临时技能目录缺文件注入拦截标阻塞不放行",
          rc != 0 and "技能文件缺失" in out
          and "可 spawn" not in out
          and state_of("T-noskill")["状态"] == "阻塞")
    # ---- 条件1 完成须审查回执；证据待补迁待审拒
    add_item(ledger, {**base, "id": "T-dep-done", "优先级": 1}, now)
    good_run, extra = make_running("T-dep-done", "route-dep")
    update_status(ledger, "T-dep-done", "待审", now)
    unregister("route-dep")
    err1 = refused(lambda: update_status(ledger, "T-dep-done", "完成", now))
    err2 = refused(lambda: update_status(
        ledger, "T-dep-done", "完成", now,
        review_receipt=str(td / "不存在的回执.json")))
    check("条件1无审查回执/回执不存在迁完成拒绝",
          good_run and "审查回执" in err1 and "审查回执" in err2
          and state_of("T-dep-done")["状态"] == "待审", extra)
    # ---- 刑部复审条件1：空回执/坏 JSON/缺字段拒绝且账本不变
    empty_receipt = td / "空回执.json"
    empty_receipt.write_text("", encoding="utf-8")
    bad_receipt = td / "坏回执.json"
    bad_receipt.write_text("{不是JSON", encoding="utf-8")
    ledger_before = ledger.read_bytes()
    err_empty = refused(lambda: update_status(
        ledger, "T-dep-done", "完成", now,
        review_receipt=str(empty_receipt)))
    err_bad = refused(lambda: update_status(
        ledger, "T-dep-done", "完成", now,
        review_receipt=str(bad_receipt)))
    check("复审条件1空回执/坏JSON迁完成拒绝账本不变",
          "空" in err_empty and "坏 JSON" in err_bad
          and state_of("T-dep-done")["状态"] == "待审"
          and ledger.read_bytes() == ledger_before,
          f" {err_empty} | {err_bad}")
    nofield = td / "缺字段回执.json"
    nofield.write_text('{"schema":"console-receipt/v1"}', encoding="utf-8")
    wrongschema = td / "错schema回执.json"
    wrongschema.write_text('{"schema":"别的/v9","result":"pass"}',
                           encoding="utf-8")
    err_nofield = refused(lambda: update_status(
        ledger, "T-dep-done", "封驳返工", now,
        review_receipt=str(nofield)))
    err_schema = refused(lambda: update_status(
        ledger, "T-dep-done", "完成", now,
        review_receipt=str(wrongschema)))
    check("复审条件1缺result/错schema回执拒绝账本不变",
          "result" in err_nofield and "schema" in err_schema
          and state_of("T-dep-done")["状态"] == "待审"
          and ledger.read_bytes() == ledger_before,
          f" {err_nofield} | {err_schema}")
    update_status(ledger, "T-dep-done", "完成", now,
                  review_receipt=str(receipt))
    check("条件1带审查回执迁完成通",
          state_of("T-dep-done")["状态"] == "完成"
          and state_of("T-dep-done")["审查回执"] == str(receipt))
    # ---- 焊账本刑部审条件1：迁完成/封驳验结论不只验格式 + 回执绑定
    add_item(ledger, {**base, "id": "T-receipt-verdict", "优先级": 99}, now)
    good_run, extra = make_running("T-receipt-verdict", "route-rv")
    update_status(ledger, "T-receipt-verdict", "待审", now)
    unregister("route-rv")
    reject_receipt = td / "封驳回执.json"
    reject_receipt.write_text(json.dumps(
        {"schema": "console-receipt/v1", "result": "封驳：不通过返工",
         "verdict": "封驳"}, ensure_ascii=False), encoding="utf-8")
    ledger_before = ledger.read_bytes()
    err_reject_done = refused(lambda: update_status(
        ledger, "T-receipt-verdict", "完成", now,
        review_receipt=str(reject_receipt)))
    check("返工条件1封驳回执迁完成拒绝账本不变",
          good_run and "receipt_not_passed" in err_reject_done
          and state_of("T-receipt-verdict")["状态"] == "待审"
          and ledger.read_bytes() == ledger_before, extra)
    err_pass_reject = refused(lambda: update_status(
        ledger, "T-receipt-verdict", "封驳返工", now,
        review_receipt=str(receipt)))
    check("返工条件1通过回执迁封驳拒绝账本不变",
          "未明示封驳" in err_pass_reject
          and state_of("T-receipt-verdict")["状态"] == "待审"
          and ledger.read_bytes() == ledger_before)
    other_receipt = td / "他人回执.json"
    other_receipt.write_text(json.dumps(
        {"schema": "console-receipt/v1", "result": "通过",
         "task_id": "T-别的条目", "seat": "刑部"},
        ensure_ascii=False), encoding="utf-8")
    err_bind = refused(lambda: update_status(
        ledger, "T-receipt-verdict", "完成", now,
        review_receipt=str(other_receipt)))
    check("附带观察回执绑定承诺id不符拒绝账本不变",
          "绑定不符" in err_bind
          and state_of("T-receipt-verdict")["状态"] == "待审"
          and ledger.read_bytes() == ledger_before)
    update_status(ledger, "T-receipt-verdict", "封驳返工", now,
                  review_receipt=str(reject_receipt))
    check("返工条件1真封驳回执迁封驳通+未绑定留痕明标",
          state_of("T-receipt-verdict")["状态"] == "封驳返工"
          and any("未完全绑定" in t.get("detail", "")
                  for t in state_of("T-receipt-verdict")["迁移留痕"]))
    update_status(ledger, "T-evidence", "待派", now)
    good_run, extra = make_running("T-evidence", "route-ev")
    err = refused(lambda: update_status(ledger, "T-evidence", "待审", now))
    update_status(ledger, "T-evidence", "待审", now,
                  evidence=str(td / "evidence.md"))
    unregister("route-ev")
    check("条件6证据待补迁待审拒绝补齐后通",
          good_run and "证据" in err
          and state_of("T-evidence")["状态"] == "待审"
          and state_of("T-evidence")["证据待补"] is False, extra)
