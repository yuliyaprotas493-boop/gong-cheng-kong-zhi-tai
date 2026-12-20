"""execution_loop_selftest_familyquota.py — _selftest 第三十二刀
抽出的家族/额度预检+席位绑定真相源预检主题簇（外审修复39，
施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第561-722行，起于注释「# ---- 家族/额度预检（第二阶段
收口）」，止于预检阻塞 refill check、第723行焊账本注释之前）：
家族/额度预检放行与同席/同家族/家族缺失/额度未知/Codex 通道/
quota 文件缺失/读数过期阻塞、预检阻塞拦 dispatch-prepare 与
refill 不推荐明标、席位绑定真相源一致放行未核实明标/绑定缺失/
真相源文件缺失/家族冲突/绑定不一致被拦、手改真相源探针（改
family/伪造已核实/改绑配合/删指纹/指纹正确状态伪造/指纹正确
family 矛盾/三字段自洽认账）、绑定缺失拦 dispatch-prepare，
共23条 check。函数体除统一去4空格缩进（原8空格→函数体4空格）
外零改写，段末一行 return stale_q 为回填行（不属原段）；切片
脚本留档 frontend-20261218/外审修复39-切片.py，段 sha 对账见
施工报告。原位置只留一行同序调用并回填 stale_q。

泄漏口径（本簇风险面，亲核定版）：段内 Name Store 名47个（含
嵌套 def 与推导式变量自有作用域者），段后首个事件仅 stale_q
为 Load（rustdual 调用传参），为真泄漏，故本函数以返回值回填
stale_q、原位置一行赋值接回；out/plan/rc/v/x 段后先写后读，
其余41名段后零引用。共享账本 ledger/workers 夹具同序调用保
状态演进与拆前逐字一致（T-pq-block/T-sb-block 条目终态为后续
段既有前提）。

参数注入理由（11名）：check 必须传 _selftest 原闭包（ok 状态靠
它 nonlocal 累积）；prepare/state_of/write_bindings 是
_selftest 内闭包（捕获 ledger/workers/quota_live/seat_bindings
等夹具），传同一闭包对象；base/now/td/ledger/workers/
quota_live/seat_bindings 是 _selftest 局部量，随参传入同一对象，
段内对11参零重绑。本模块禁止 import execution_loop_selftest
也禁止 import execution_loop。其余自由名本模块自行从兄弟模块
import 同一对象：family_quota_precheck
← execution_loop_quota，fmt_time ← execution_loop_helpers，
add_item ← execution_loop_ledger_write，refill_plan
← execution_loop_batch_gate，json/timedelta 标准库。已知边界：
monkeypatch/重绑 execution_loop_selftest 上的上述 import 名不
影响本模块内部引用（函数 __globals__ 指向本模块），日后打桩须
打本模块路径；经参数注入的闭包/对象本身被打桩仍生效。
"""
import json
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_batch_gate import refill_plan  # noqa: E402
from execution_loop_helpers import fmt_time  # noqa: E402
from execution_loop_ledger_write import add_item  # noqa: E402
from execution_loop_quota import family_quota_precheck  # noqa: E402


def run_familyquota_checks(check, base, now, td, ledger, workers,
                           quota_live, seat_bindings, prepare, state_of,
                           write_bindings):
    # ---- 家族/额度预检（第二阶段收口）
    pq_item = {**base, "id": "T-pq"}
    check("预检不同席不同家族额度真读放行",
          family_quota_precheck(pq_item, quota_live, now)[0])
    check("预检同席阻塞", not family_quota_precheck(
        {**pq_item, "审查席": "工部"}, quota_live, now)[0])
    check("预检同家族阻塞", not family_quota_precheck(
        {**pq_item, "审查家族": "glm"}, quota_live, now)[0])
    check("预检家族缺失阻塞不猜", not family_quota_precheck(
        {**pq_item, "负责家族": "", "审查家族": ""}, quota_live, now)[0])
    check("预检额度未知(ok≠true)阻塞不编数", not family_quota_precheck(
        {**pq_item, "审查通道": "kimi"}, quota_live, now)[0])
    check("预检Codex通道阻塞", not family_quota_precheck(
        {**pq_item, "负责通道": "codex"}, quota_live, now)[0])
    check("预检quota文件缺失阻塞", not family_quota_precheck(
        pq_item, td / "no-quota.json", now)[0])
    stale_q = td / "quota-stale.json"
    stale_q.write_text(json.dumps({
        "fetched_at": fmt_time(now - timedelta(hours=30)),
        "stale": False, "providers": [
            {"provider": "glm", "ok": True,
             "raw": {"data": {"limits": [{"remaining": 9}]}}},
            {"provider": "minimax", "ok": True,
             "lanes": [{"remain_week_pct": 9}]}]}), encoding="utf-8")
    check("预检额度读数过期阻塞", not family_quota_precheck(
        pq_item, stale_q, now)[0])
    add_item(ledger, {**base, "id": "T-pq-block", "优先级": 98,
                      "负责家族": "", "审查家族": ""}, now)
    rc, out = prepare("T-pq-block")
    check("预检阻塞拦dispatch-prepare明标",
          rc != 0 and "家族/额度预检阻塞" in out and "可 spawn" not in out
          and state_of("T-pq-block")["状态"] == "待派")
    plan = refill_plan(ledger, workers, 99, now, review_capacity=99,
                       daily_spawn_limit=99,
                       kill_switch=td / "no.kill", quota_live=quota_live,
                       seat_bindings=seat_bindings)
    # ---- 席位绑定真相源预检（2026-12-19 工部接线，临时夹具）----
    sb_ok, sb_reasons, sb_detail = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=seat_bindings)
    check("绑定真相源一致放行且未核实明标(只剩gongbu-2,刑部夹具已核实)",
          sb_ok and sb_detail["seat_bindings"]["seats"]["负责席"]["slug"]
          == "gongbu-2" and len(sb_detail["seat_bindings"]["unverified"]) == 1,
          f" reasons={sb_reasons}")
    sb_missing = td / "seat-bindings-missing.json"
    write_bindings(sb_missing, {
        "schema": "seat-bindings/v1", "generatedAt": fmt_time(now),
        "seats": [{"slug": "gongbu-2", "role": "工部", "family": "GLM",
                   "channel": "glm", "claimedProvider": "glm",
                   "verificationStatus": "未核实",
                   "bindingVerified": False}]})
    sb_ok2, sb_reasons2, _ = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_missing)
    check("绑定缺失被拦（审查席不在真相源）",
          not sb_ok2 and any("绑定缺失" in r for r in sb_reasons2),
          f" reasons={sb_reasons2}")
    sb_ok3, sb_reasons3, _ = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=td / "no-bindings.json")
    check("绑定真相源文件缺失被拦",
          not sb_ok3 and any("绑定缺失" in r for r in sb_reasons3),
          f" reasons={sb_reasons3}")
    sb_ok4, sb_reasons4, _ = family_quota_precheck(
        {**pq_item, "审查席": "门下"}, quota_live, now,
        seat_bindings=seat_bindings)
    check("家族冲突被拦（真相源负责审查同家族）",
          not sb_ok4 and any("家族冲突" in r for r in sb_reasons4),
          f" reasons={sb_reasons4}")
    sb_ok5, sb_reasons5, _ = family_quota_precheck(
        {**pq_item, "负责席": "工部一席"}, quota_live, now,
        seat_bindings=seat_bindings)
    check("绑定不一致被拦（入账通道≠真相源）",
          not sb_ok5 and any("绑定不一致" in r for r in sb_reasons5),
          f" reasons={sb_reasons5}")
    # ---- 刑部审返工负例：手改真相源三探针 + 生成器出 bug 两例 ----
    def sb_variant(name, mutate, resign=False):
        doc_ = json.loads(seat_bindings.read_text(encoding="utf-8"))
        mutate({x["slug"]: x for x in doc_["seats"]}, doc_)
        return write_bindings(td / name, doc_, resign=resign)

    # 探针E：只改刑部 family=GLM、通道仍 minimax（指纹不重算）
    sb_e = sb_variant("sb-e.json",
                      lambda by, d: by["xingbu"].update(family="GLM"))
    ok_e, rs_e, _ = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_e)
    check("手改family字段被拦（指纹不符+家族字段不一致）",
          not ok_e and any("指纹不符" in r for r in rs_e)
          and any("家族字段不一致" in r for r in rs_e),
          f" reasons={rs_e}")
    # 探针F：两席手改已核实（verifiedAt 空/bindingVerified false）
    def _fake_verified(by, d):
        for slug in ("gongbu-2", "xingbu"):
            by[slug].update(verificationStatus="已核实",
                            bindingVerified=False, verifiedAt=None)
    sb_f = sb_variant("sb-f.json", _fake_verified)
    ok_f, rs_f, dt_f = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_f)
    check("手改伪造已核实被拦且明标不升级",
          not ok_f and any("指纹不符" in r for r in rs_f)
          and len(dt_f["seat_bindings"]["unverified"]) == 2
          and all(v["verificationStatus"] == "未核实" for v in
                  dt_f["seat_bindings"]["seats"].values())
          and len(dt_f["seat_bindings"]["inconsistent"]) == 2,
          f" reasons={rs_f}")
    # 探针G：手改真相源刑部改绑 GLM + 入账同步配合（指纹失效）
    sb_g = sb_variant("sb-g.json", lambda by, d: by["xingbu"].update(
        family="GLM", channel="glm", claimedProvider="glm"))
    ok_g, rs_g, _ = family_quota_precheck(
        {**pq_item, "负责席": "工部一席", "负责家族": "MiniMax",
         "负责通道": "minimax", "审查家族": "GLM", "审查通道": "glm"},
        quota_live, now, seat_bindings=sb_g)
    check("手改改绑+入账配合被拦（指纹不符）",
          not ok_g and any("指纹不符" in r for r in rs_g),
          f" reasons={rs_g}")
    # 删指纹不能绕过
    sb_nofp = sb_variant("sb-nofp.json",
                         lambda by, d: d.pop("fingerprint", None))
    ok_n, rs_n, _ = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_nofp)
    check("真相源指纹缺失被拦",
          not ok_n and any("指纹缺失" in r for r in rs_n),
          f" reasons={rs_n}")
    # 生成器出 bug（指纹重算正确）：状态伪造只明标不出现假已核实
    sb_f2 = sb_variant("sb-f2.json", _fake_verified, resign=True)
    ok_f2, rs_f2, dt_f2 = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_f2)
    check("指纹正确但状态伪造明标未核实不升级",
          ok_f2 and len(dt_f2["seat_bindings"]["unverified"]) == 2
          and all(v["verificationStatus"] == "未核实" for v in
                  dt_f2["seat_bindings"]["seats"].values()),
          f" reasons={rs_f2}")
    # 生成器出 bug（指纹重算正确）：family 矛盾仍拦
    sb_e2 = sb_variant("sb-e2.json",
                       lambda by, d: by["xingbu"].update(family="GLM"),
                       resign=True)
    ok_e2, rs_e2, _ = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_e2)
    check("指纹正确但family矛盾被拦",
          not ok_e2 and any("家族字段不一致" in r for r in rs_e2)
          and not any("指纹" in r for r in rs_e2),
          f" reasons={rs_e2}")
    # 三字段自洽的已核实正常认（不一刀切拦）
    def _real_verified(by, d):
        by["xingbu"].update(verificationStatus="已核实",
                            bindingVerified=True,
                            verifiedAt=now.date().isoformat())
    sb_v = sb_variant("sb-v.json", _real_verified, resign=True)
    ok_v, rs_v, dt_v = family_quota_precheck(
        pq_item, quota_live, now, seat_bindings=sb_v)
    check("三字段自洽已核实认账未核实只剩一席",
          ok_v and dt_v["seat_bindings"]["seats"]["审查席"]
          ["verificationStatus"] == "已核实"
          and len(dt_v["seat_bindings"]["unverified"]) == 1,
          f" reasons={rs_v}")
    add_item(ledger, {**base, "id": "T-sb-block", "优先级": 98}, now)
    rc, out = prepare("T-sb-block", seat_bindings=sb_missing)
    check("绑定缺失拦dispatch-prepare明标账本不变",
          rc != 0 and "绑定缺失" in out and "可 spawn" not in out
          and state_of("T-sb-block")["状态"] == "待派")
    check("预检阻塞refill不推荐明标原因",
          "T-pq-block" not in [r["id"] for r in plan["recommend"]]
          and any(s["id"] == "T-pq-block"
                  and "家族/额度预检阻塞" in s["reason"]
                  for s in plan["skipped"]))
    return stale_q
