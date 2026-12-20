"""execution_loop_selftest_refillgate.py — _selftest 第三十刀抽出的
补满+条件7/4/8 主题簇（外审修复37，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第645-827行，起于注释「# ---- 补满 + 条件7 写锁变体」，
止于条件8子进程超时 check、第828行家族/额度预检注释之前）：
补满算数与写锁冲突不并行推荐、条件7写锁 ./绝对/父目录/大小写/
子路径/待审占用全拦、依赖未满足/待批准不推荐、kill switch 只
告警不推荐、单日 spawn 上限与审查席容量满不推荐、条件4 kill
拦 dispatch-prepare 与迁在跑（解除后通）、单日上限满拦 prepare
与迁在跑、heartbeat-minutes 超10拒绝不洗白、--now 演练明标
（人读+JSON）、条件8同id准备中 claim 拒绝不双清单、收尾复检
状态已变拒绝覆盖、并发同id只一清单、子进程超时标阻塞写明，
共16条 check。函数体除统一去4空格缩进（原8空格→函数体4空格）
外零改写，切片脚本留档 frontend-20261218/外审修复37-切片.py，
段 sha 对账见施工报告。原位置只留一行同序调用。

泄漏口径（本簇风险面，亲核定版）：段内 Name Store 名29个（symtable local 非参31含嵌套 def 名），段后首个
事件仅 _/err/it/k/out/plan/r/rc/s/skipped/t/kill 12名命中且全
为先写后读、推导式变量或 kwarg 名（kill_switch），其余段后零
引用；推导式变量自有作用域不泄漏。故本函数无返回值回填、不改
语义。threading 并发同id claim 与 contextlib.redirect_stdout
为进程级共享状态、与拆前同一对象同一时序。共享账本
ledger/workers 夹具同序调用保状态演进与拆前逐字一致。

参数注入理由（15名）：check 必须传 _selftest 原闭包（ok 状态靠
它 nonlocal 累积）；refused/register/unregister/state_of/prepare
是 _selftest 内闭包（捕获 ledger/workers/quota_live/
seat_bindings/good 夹具），传同一闭包对象；main 是
execution_loop_selftest 模块级函数，本模块禁止反向 import 它
（对方 import 本模块，反向即循环），故注入；base/now/td/ledger/
workers/good/quota_live/seat_bindings 是 _selftest 局部量，随参
传入同一对象，段内对15参零重绑（base 只经 {**base, ...} 展开
不改本体）。本模块禁止 import execution_loop_selftest 也禁止
import execution_loop。其余自由名本模块自行从兄弟模块 import
同一对象：DAILY_SPAWN_HARD_CAP/_tz/file_sha256/fmt_time
← execution_loop_helpers，find_item
← execution_loop_record_guard，_finalize_prepare/add_item/
mutate_ledger/update_status ← execution_loop_ledger_write，
reconcile ← execution_loop_reconcile，refill_plan
← execution_loop_batch_gate；REPO 同式重算（HERE.parent，与
execution_loop_selftest 等值 Path）；contextlib/io/json/threading
为 stdlib。已知边界：monkeypatch/重绑 execution_loop_selftest
上的上述 import 名不影响本模块内部引用（函数 __globals__ 指向
本模块），日后打桩须打本模块路径；经参数注入的闭包/对象本身
被打桩仍生效。
"""
import contextlib
import io
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_batch_gate import refill_plan  # noqa: E402
from execution_loop_helpers import (  # noqa: E402
    DAILY_SPAWN_HARD_CAP, _tz, file_sha256, fmt_time,
)
from execution_loop_ledger_write import (  # noqa: E402
    _finalize_prepare, add_item, mutate_ledger, update_status,
)
from execution_loop_reconcile import reconcile  # noqa: E402
from execution_loop_record_guard import find_item  # noqa: E402


def run_refillgate_checks(check, refused, base, now, td, ledger, workers,
                          register, unregister, state_of, prepare, good,
                          quota_live, seat_bindings, main):
    # ---- 补满 + 条件7 写锁变体
    add_item(ledger, {**base, "id": "T-a", "优先级": 1,
                      "依赖": ["T-dep-done"],
                      "写锁": ["scripts/a.py"]}, now)
    add_item(ledger, {**base, "id": "T-b", "优先级": 2,
                      "写锁": ["scripts/a.py"]}, now)
    add_item(ledger, {**base, "id": "T-c", "优先级": 3,
                      "依赖": ["T-a"]}, now)
    add_item(ledger, {**base, "id": "T-d", "优先级": 4,
                      "待批准": True}, now)
    add_item(ledger, {**base, "id": "T-e", "优先级": 5}, now)
    add_item(ledger, {**base, "id": "T-f", "优先级": 6}, now)
    lock_variants = {
        "T-lock-dot": ["./scripts/held.py"],
        "T-lock-abs": [str(REPO / "scripts" / "held.py")],
        "T-lock-parent": ["scripts"],
        "T-lock-case": ["SCRIPTS/HELD.PY"],
        "T-lock-child": ["scripts/held.py/sub.py"],
        "T-lock-review": ["./scripts/review-held.py"],
    }
    for cid, locks in lock_variants.items():
        add_item(ledger, {**base, "id": cid, "优先级": 1,
                          "写锁": locks}, now)
    # 审查容量护栏另有专例；算数例放宽容量参数免待审存量干扰
    # 盲区二口径：gap 只认有账在跑，route-t1 续新鲜心跳对应
    # 账本 T1 在跑=有账1路；ghost-route 无账注销免干扰算数
    register("route-t1")
    unregister("ghost-route")
    plan = refill_plan(ledger, workers, 4, now, review_capacity=10,
                       kill_switch=td / "no.kill", quota_live=quota_live,
                       seat_bindings=seat_bindings)
    rec_ids = [r["id"] for r in plan["recommend"]]
    skipped = {s["id"]: s["reason"] for s in plan["skipped"]}
    check("补满算数对(有账真在跑1/约定4/应补3)",
          plan["running_count"] == 1 and plan["gap"] == 3
          and plan["recommend_count"] == 3, f" rec={rec_ids}")
    check("写锁冲突不并行推荐", "T-a" in rec_ids and "T-b" not in rec_ids
          and "写锁" in skipped.get("T-b", ""))
    check("条件7写锁./绝对/父目录/大小写/子路径/待审占用全拦",
          all(cid not in rec_ids and "写锁" in skipped.get(cid, "")
              for cid in lock_variants)
          and "待审" in skipped.get("T-lock-review", ""),
          f" skipped={ {k: skipped.get(k) for k in lock_variants} }")
    check("依赖未满足/待批准不推荐",
          "T-c" not in rec_ids and "T-d" not in rec_ids)
    kill = td / "execution-loop.kill"
    kill.write_text("stop\n", encoding="utf-8")
    plan = refill_plan(ledger, workers, 4, now, kill_switch=kill,
                       quota_live=quota_live,
                       seat_bindings=seat_bindings)
    check("kill switch 生效只告警不推荐",
          plan["kill_switch_on"] and plan["recommend_count"] == 0
          and bool(plan["alerts"]))
    plan = refill_plan(ledger, workers, 4, now, daily_spawn_limit=1,
                       kill_switch=td / "no.kill", quota_live=quota_live,
                       seat_bindings=seat_bindings)
    check("单日 spawn 上限超限不推荐",
          plan["spawned_today"] >= 2 and plan["recommend_count"] == 0
          and bool(plan["alerts"]))
    plan = refill_plan(ledger, workers, 4, now, review_capacity=1,
                       kill_switch=td / "no.kill", quota_live=quota_live,
                       seat_bindings=seat_bindings)
    check("审查席容量满不推荐同审查席",
          plan["recommend_count"] == 0
          and any("审查席" in s["reason"] for s in plan["skipped"]))
    # ---- 条件4 kill/单日上限拦 prepare 与迁在跑
    add_item(ledger, {**base, "id": "T-guard", "优先级": 97}, now)
    rc, out = prepare("T-guard")  # kill 文件尚在账本同目录（缺省路径）
    check("条件4kill拦dispatch-prepare",
          rc != 0 and "kill switch" in out and "可 spawn" not in out
          and state_of("T-guard")["状态"] == "待派")
    kill.unlink()
    rc, out = prepare("T-guard")
    register("route-guard")
    kill.write_text("stop\n", encoding="utf-8")
    err = refused(lambda: update_status(
        ledger, "T-guard", "在跑", now, workers_path=workers,
        worker_id="route-guard"))
    kill.unlink()
    update_status(ledger, "T-guard", "在跑", now, workers_path=workers,
                  worker_id="route-guard")
    unregister("route-guard")
    update_status(ledger, "T-guard", "阻塞", now, reason="自测收尾")
    check("条件4kill拦迁在跑解除后通",
          rc == 0 and "kill switch" in err
          and state_of("T-guard")["状态"] == "阻塞")
    add_item(ledger, {**base, "id": "T-daily", "优先级": 97}, now)
    add_item(ledger, {**base, "id": "T-daily2", "优先级": 97}, now)
    rc, out = prepare("T-daily2")
    register("route-daily")
    day = now.astimezone(_tz()).date().isoformat()

    def set_daily(n):
        def apply(doc):
            doc["meta"].setdefault("daily_spawn", {})[day] = n
        mutate_ledger(ledger, apply)
    set_daily(DAILY_SPAWN_HARD_CAP)
    rc2, out2 = prepare("T-daily")
    err = refused(lambda: update_status(
        ledger, "T-daily2", "在跑", now, workers_path=workers,
        worker_id="route-daily"))
    check("条件4单日上限满拦prepare与迁在跑",
          rc == 0 and rc2 != 0 and "单日" in out2
          and "可 spawn" not in out2 and "单日" in err
          and state_of("T-daily2")["状态"] == "待派")
    set_daily(0)
    update_status(ledger, "T-daily2", "在跑", now, workers_path=workers,
                  worker_id="route-daily")
    unregister("route-daily")
    update_status(ledger, "T-daily2", "阻塞", now, reason="自测收尾")
    # ---- 条件4 心跳封顶 + --now 演练明标
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), \
            contextlib.redirect_stderr(buf):
        rc_hb = main(["--ledger", str(ledger), "--workers", str(workers),
                      "reconcile", "--heartbeat-minutes", "99999"])
    err = refused(lambda: reconcile(ledger, workers, now,
                                    ttl_sec=99999 * 60))
    check("条件4heartbeat-minutes超10拒绝不洗白",
          rc_hb == 2 and "只许" in buf.getvalue() and bool(err))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["--ledger", str(ledger), "--workers", str(workers),
              "--now", fmt_time(now), "reconcile"])
    drill_text = buf.getvalue()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["--ledger", str(ledger), "--workers", str(workers),
              "--now", fmt_time(now), "refill-plan", "--target", "4",
              "--json"])
    try:
        drill_json = json.loads(buf.getvalue())
    except Exception:
        drill_json = {}
    check("条件4--now演练明标(人读+JSON)",
          "演练时刻" in drill_text
          and drill_json.get("演练时刻") == fmt_time(now))
    # ---- 条件8 claim/复检/并发/超时
    add_item(ledger, {**base, "id": "T-claim", "优先级": 97}, now)

    def set_claim(cid, token):
        def apply(doc):
            find_item(doc, cid)["准备中"] = {
                "token": token, "pid": 0, "at": fmt_time(now)}
        mutate_ledger(ledger, apply)
    set_claim("T-claim", "other-token")
    rc, out = prepare("T-claim")
    check("条件8同id准备中claim拒绝不双清单",
          rc != 0 and "claim" in out and "可 spawn" not in out
          and state_of("T-claim")["状态"] == "待派")
    set_claim("T-claim", "test-token")

    def set_pending(cid):
        def apply(doc):
            find_item(doc, cid)["待批准"] = True
        mutate_ledger(ledger, apply)
    set_pending("T-claim")
    applied, res = _finalize_prepare(
        ledger, "T-claim", "test-token", "待派", now, True,
        task_path=good, seats=["gongbu-1", "xingbu"],
        fingerprint=file_sha256(good))
    it = state_of("T-claim")
    check("条件8收尾复检状态已变拒绝覆盖",
          not applied and it["状态"] == "待派" and it["待批准"]
          and not it["可派"] and it["准备中"] == "")
    add_item(ledger, {**base, "id": "T-concurrent", "优先级": 97}, now)
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(prepare("T-concurrent")))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("条件8并发同id只一清单",
          sum(1 for _rc, o in results if "可 spawn" in o) == 1,
          f" rcs={[r for r, _o in results]}")
    add_item(ledger, {**base, "id": "T-timeout", "优先级": 97}, now)
    rc, out = prepare("T-timeout", timeout_sec=0.01)
    it = state_of("T-timeout")
    check("条件8子进程超时标阻塞写明",
          rc != 0 and it["状态"] == "阻塞" and "超时" in it["阻塞原因"]
          and "可 spawn" not in out)
