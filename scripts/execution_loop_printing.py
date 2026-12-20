"""execution_loop_printing.py — execution_loop.py 第十三刀抽出的打印输出簇（外审修复20）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_printing.py 先锁定现行为）：print_reconcile
对账结果输出、print_refill 补满计划输出（人读行 + JSON 全文，
as_json=True 时只打 JSON）。依赖仅 stdlib json，不读可变全局、无
账本写、无文件写，只向 stdout 打印。批次门簇本刀仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，整簇
搬走后重绑只改 execution_loop 命名空间、新模块内部仍读 False，
行为漂移（隔离实验实证）；干净处理须改 selftest 重绑接线，超出
纯结构搬家口径，留待后续刀专项处理。execution_loop import
re-export 全部 2 名，原入口与外部 import 路径不变。本模块不反向
import execution_loop，无循环导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响
main 内调用以外的内部互调（本簇两函数互不调用）；全仓 grep 零
此类打桩/重绑点（外部引用仅原文件 main 两处调用，同前十二刀
口径）。日后打桩须打本模块路径并断言补丁生效。
"""
import json


def print_reconcile(rep, as_json):
    if not as_json:
        print(f"对账 {rep['at']}：账本承诺 {rep['commitments']} 条，"
              f"账本在跑 {rep['ledger_running'] or '无'}，"
              f"登记真在跑 {rep['workers_running'] or '无'}")
        if rep["ok"]:
            print("✓ 对账无告警：承诺与登记对得上。")
        for a in rep["alerts"]:
            print(f"  ✗ [{a['type']}] {a['detail']}")
        print(rep["note"])
    print(json.dumps(rep, ensure_ascii=False, indent=1))


def print_refill(plan, as_json):
    if not as_json:
        print(f"补满计划 {plan['at']}：约定在跑 {plan['target_running']} 路，"
              f"有账真在跑 {plan['running_count']} 路 "
              f"{plan.get('ledger_running_worker_ids') or ''}，"
              f"登记真在跑 {plan['workers_running'] or '无'}"
              f"（无账 {plan.get('unledgered_running_ids') or '无'}），"
              f"应补 {plan['gap']} 路，推荐 {plan['recommend_count']} 路")
        for r in plan["recommend"]:
            print(f"  → 补派 {r['id']}「{r['目标']}」负责 {r['负责席']} "
                  f"审查 {r['审查席']}（{r['下一动作']}）")
        for s in plan["skipped"]:
            print(f"  · 未推荐 {s['id']}：{s['reason']}")
        for a in plan["alerts"]:
            print(f"  ✗ 告警：{a}")
        if plan.get("warning"):
            print(f"  ⚠ 警告：{plan['warning']}")
        if plan.get("reserve_blocked"):
            print(f"  · 储备全被挡：名义待派池 {plan.get('nominal_pool_count')} "
                  f"条、可派 {plan.get('dispatchable_pool_count')} 条"
                  f"（reserve_action：{plan.get('reserve_action')}）")
        cand = plan.get("non_glm_reserve_candidates") or {}
        if cand.get("status") not in (None, "not_applicable"):
            seats = "、".join(
                f"{s['slug']}({s['channel']} 剩{s['quota_remain']})"
                for s in cand.get("available_non_glm_seats") or [])
            print(f"  · 不依赖GLM储备候选[{cand['status']}]："
                  f"{cand.get('reason')}"
                  + (f"；可用非GLM席 {seats}" if seats else ""))
            for c in cand.get("candidates") or []:
                if c.get("splittable"):
                    types = "/".join(t["type"] for t in
                                     c["suggested_subtasks"])
                    pairs = "；".join(
                        f"{p['owner_seat']}施工+{p['reviewer_seat']}审查"
                        for p in c["pairings"])
                    print(f"    - {c['id']} 可拆建议：{types}（{pairs}）"
                          "，建议-only 不自动入账/派发")
                else:
                    print(f"    - {c['id']} 不可拆："
                          f"{c.get('unsplittable_reason')}")
        if plan["shrink_reasons"]:
            print("缩路/未补满原因：" + "；".join(plan["shrink_reasons"]))
        print(plan["note"])
    print(json.dumps(plan, ensure_ascii=False, indent=1))
