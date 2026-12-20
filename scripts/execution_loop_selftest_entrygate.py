"""execution_loop_selftest_entrygate.py — _selftest 第三十一刀抽出的
条件6/1/5/3 入账迁移主题簇（外审修复38，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第557-644行，起于注释「# ---- 条件6 入账必填」，止于
正路 check、第645行 recongate 调用之前）：条件6无授权来源拒绝
入账/空核心字段逐条点名/巡检时间不可解析拒绝/证据可后补明标
待补、账本字段齐全+写锁入账规范化、条件1未 prepare 迁在跑
拒绝账本不变/非法迁移拒绝/阻塞直跳待审拒绝、条件5标准席位
路径好任务书双过放行、条件3重复 prepare 幂等不双清单/
--force 重备才再出清单、条件1登记未真在跑迁在跑拒绝、条件3
任务书改动后可派失效迁在跑拒绝/指纹条目收尾阻塞、正路
prepare→登记→回账在跑通，共15条 check。函数体除统一去4空格
缩进（原8空格→函数体4空格）外零改写，切片脚本留档
frontend-20261218/外审修复38-切片.py，段 sha 对账见施工报告。
原位置只留一行同序调用。

泄漏口径（本簇风险面，亲核定版）：段内 Name Store 名9个
（a/err/fp_task/it/item/k/out/rc/rep），段后首个事件仅
rc/out/err/item/rep 先写后读、k 为推导式变量（自有作用域），
a/fp_task/it 段后零引用。故本函数无返回值回填、不改语义。
共享账本 ledger/workers 夹具同序调用保状态演进与拆前逐字
一致（T-evidence/T1/T-blocked/T-fingerprint 条目与 route-t1
登记终态为后续段既有前提）。

参数注入理由（11名）：check 必须传 _selftest 原闭包（ok 状态靠
它 nonlocal 累积）；refused/register/unregister/state_of/prepare
是 _selftest 内闭包（捕获 ledger/workers/quota_live/
seat_bindings/good 等夹具），传同一闭包对象；base/now/td/
ledger/workers 是 _selftest 局部量，随参传入同一对象，段内对
11参零重绑（base 只经 {**base, ...} 展开不改本体）。本模块
禁止 import execution_loop_selftest 也禁止 import
execution_loop。其余自由名本模块自行从兄弟模块 import 同一
对象：REQUIRED_FIELDS/_good_task
← execution_loop_pure_facts，add_item/update_status
← execution_loop_ledger_write，find_item
← execution_loop_record_guard，read_ledger
← execution_loop_ledger_read，reconcile
← execution_loop_reconcile。已知边界：monkeypatch/重绑
execution_loop_selftest 上的上述 import 名不影响本模块内部
引用（函数 __globals__ 指向本模块），日后打桩须打本模块
路径；经参数注入的闭包/对象本身被打桩仍生效。
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import add_item, update_status  # noqa: E402
from execution_loop_pure_facts import REQUIRED_FIELDS, _good_task  # noqa: E402
from execution_loop_reconcile import reconcile  # noqa: E402
from execution_loop_record_guard import find_item  # noqa: E402


def run_entrygate_checks(check, refused, base, now, td, ledger, workers,
                         register, unregister, state_of, prepare):
    # ---- 条件6 入账必填
    err = refused(lambda: add_item(
        ledger, {**base, "id": "T-noauth", "授权来源": "  "}, now))
    check("无授权来源拒绝入账", "授权来源" in err
          and (not ledger.exists()
               or find_item(read_ledger(ledger), "T-noauth") is None))
    err = refused(lambda: add_item(
        ledger, {"id": "T-empty", "目标": "x", "授权来源": "y"}, now))
    check("条件6空核心字段拒绝并逐条点名",
          all(k in err for k in ("根目标及版本", "验收", "负责席",
                                 "审查席", "巡检时间"))
          and find_item(read_ledger(ledger), "T-empty") is None, f" err={err}")
    err = refused(lambda: add_item(
        ledger, {**base, "id": "T-badpatrol", "巡检时间": "明天"}, now))
    check("条件6巡检时间不可解析拒绝", "巡检时间" in err)
    add_item(ledger, {**base, "id": "T-evidence", "证据路径": ""}, now)
    check("条件6证据可后补且明标待补",
          state_of("T-evidence")["证据待补"] is True)
    update_status(ledger, "T-evidence", "阻塞", now, reason="自测暂置")
    add_item(ledger, {**base, "id": "T1", "优先级": 1,
                      "登记id": "route-t1",
                      "写锁": ["./scripts/held.py"]}, now)
    item = state_of("T1")
    check("账本字段齐全+写锁入账规范化",
          all(k in item for k in REQUIRED_FIELDS)
          and item["写锁"] == ["scripts/held.py"])
    # ---- 条件1 未过包装器不许迁在跑；阻塞不许直跳待审
    err = refused(lambda: update_status(
        ledger, "T1", "在跑", now, workers_path=workers))
    check("条件1未prepare迁在跑拒绝账本不变",
          "dispatch-prepare" in err and state_of("T1")["状态"] == "待派")
    err = refused(lambda: update_status(ledger, "T1", "完成", now))
    check("非法迁移拒绝(待派→完成)", bool(err)
          and state_of("T1")["状态"] == "待派")
    add_item(ledger, {**base, "id": "T-blocked", "状态": "阻塞"}, now)
    err = refused(lambda: update_status(ledger, "T-blocked", "待审", now))
    check("条件1阻塞直跳待审拒绝", bool(err)
          and state_of("T-blocked")["状态"] == "阻塞")
    # ---- 条件5 标准路径不回归 + 条件3 幂等/指纹
    rc, out = prepare("T1")
    it = state_of("T1")
    check("条件5标准席位路径好任务书双过放行",
          rc == 0 and it["状态"] == "待派" and it["可派"]
          and "可 spawn" in out and "workers.py register" in out
          and bool(it["任务书指纹"]) and it["准备席位"] == ["gongbu-1", "xingbu"],
          "" if rc == 0 else f" rc={rc} out尾={out[-300:]}")
    rc, out = prepare("T1")
    check("条件3重复prepare幂等不双清单",
          rc == 0 and "幂等" in out and "可 spawn" not in out)
    rc, out = prepare("T1", force=True)
    check("条件3--force重备才再出清单", rc == 0 and "可 spawn" in out)
    err = refused(lambda: update_status(
        ledger, "T1", "在跑", now, workers_path=workers,
        worker_id="route-t1"))
    check("条件1登记未真在跑迁在跑拒绝",
          "真在跑" in err and state_of("T1")["状态"] == "待派")
    add_item(ledger, {**base, "id": "T-fingerprint",
                      "登记id": "route-fp"}, now)
    fp_task = td / "指纹任务书.md"
    fp_task.write_text(_good_task(now.date().isoformat()), encoding="utf-8")
    rc, out = prepare("T-fingerprint", task=fp_task)
    fp_task.write_text(fp_task.read_text(encoding="utf-8")
                       + "\n<!-- prepare后改坏 -->\n", encoding="utf-8")
    register("route-fp")
    err = refused(lambda: update_status(
        ledger, "T-fingerprint", "在跑", now, workers_path=workers,
        worker_id="route-fp"))
    rep = reconcile(ledger, workers, now)
    check("条件3任务书改动后可派失效迁在跑拒绝",
          rc == 0 and "指纹" in err
          and state_of("T-fingerprint")["状态"] == "待派"
          and any(a["type"] == "可派失效" and a["id"] == "T-fingerprint"
                  for a in rep["alerts"]))
    unregister("route-fp")
    # 收尾防崩（稳定收口7）：prepare 若已把条目标阻塞，重复迁
    # 阻塞→阻塞会被 transition 单判定拒绝并崩掉整个自测、掩盖
    # 后续检查；已阻塞直接收尾，未阻塞才迁，并断言终态。
    if state_of("T-fingerprint")["状态"] != "阻塞":
        update_status(ledger, "T-fingerprint", "阻塞", now,
                      reason="自测收尾")
    check("条件3指纹条目收尾阻塞",
          state_of("T-fingerprint")["状态"] == "阻塞")
    # 正路：登记真在跑后回账在跑
    register("route-t1")
    update_status(ledger, "T1", "在跑", now, workers_path=workers,
                  worker_id="route-t1")
    check("正路prepare→登记→回账在跑通",
          state_of("T1")["状态"] == "在跑" and state_of("T1")["曾在跑"])
