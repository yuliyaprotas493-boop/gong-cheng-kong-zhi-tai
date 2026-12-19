#!/usr/bin/env python3
"""test_idle_refill_shadow.py — 空闲补派影子模式单测+集成测。

集成夹具与 execution_loop 自测同口径（quota/bindings 临时副本、
add_item 入账、mutate_ledger 造进行中批次），真走 refill_plan
唯一判定源，不 mock 判定；断言影子运行前后账本字节不变
（不 claim 不迁状态不写账本）。
"""
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402
import idle_refill_shadow as irs  # noqa: E402
from seat_bindings import bindings_fingerprint  # noqa: E402

ok = True
count = [0]


def check(name, cond, extra=""):
    global ok
    count[0] += 1
    print(f"{'PASS' if cond else 'FAIL'} {name}"
          + (f" {extra}" if extra and not cond else ""))
    ok = ok and bool(cond)


def make_fixture(td, now):
    ledger, workers = td / "commitments.json", td / "workers-live.json"
    quota = td / "quota-live.json"
    quota.write_text(json.dumps({
        "fetched_at": el.fmt_time(now), "stale": False, "providers": [
            {"provider": "glm", "ok": True,
             "raw": {"data": {"limits": [{"remaining": 1100}]}}},
            {"provider": "minimax", "ok": True, "lanes": [
                {"remain_5h_pct": 99, "remain_week_pct": 99}]},
        ]}), encoding="utf-8")
    bindings = td / "seat-bindings.json"
    doc = {"schema": "seat-bindings/v1", "generatedAt": el.fmt_time(now),
           "seats": [
               {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                "channel": "glm", "claimedProvider": "glm",
                "verificationStatus": "未核实", "bindingVerified": False},
               {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
                "channel": "minimax", "claimedProvider": "minimax",
                "verificationStatus": "已核实", "bindingVerified": True,
                "verifiedAt": now.date().isoformat(),
                "onboarded": True, "status": "已上岗"},
           ]}
    doc["fingerprint"] = bindings_fingerprint(doc)
    bindings.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
    base = {"目标": "自测目标", "授权来源": "自测授权", "根目标及版本": "根 v1",
            "范围/保留项": "只动自测", "预算": "订阅内", "验收": "自测过",
            "负责席": "工部", "审查席": "刑部", "状态": "待派",
            "负责家族": "GLM", "审查家族": "MiniMax",
            "负责通道": "glm", "审查通道": "minimax",
            "下一动作": "派发",
            "巡检时间": el.fmt_time(now + timedelta(hours=1)),
            "证据路径": str(td / "evidence.md"), "优先级": 90}
    el.add_item(ledger, {**base, "id": "IDLE-1"}, now)
    el.add_item(ledger, {**base, "id": "RUN-1", "优先级": 80}, now)

    def to_running(doc_):
        for it in doc_["commitments"]:
            if it["id"] == "RUN-1":
                it["状态"] = "在跑"
                it["登记id"] = "w-run-1"
                it["更新时间"] = el.fmt_time(now - timedelta(hours=3))
        doc_["batches"] = [{"batch_id": "B-1", "状态": "进行中",
                            "监督真id": "sup-test-1",
                            "成员承诺ids": ["RUN-1", "IDLE-1"]}]
    el.mutate_ledger(ledger, to_running)
    workers.write_text(json.dumps({"workers": [{
        "id": "w-run-1", "name": "w-run-1", "fn": "工部", "task": "自测",
        "startedAt": el.fmt_time(now - timedelta(hours=3)),
        "heartbeatAt": el.fmt_time(now)}]}), encoding="utf-8")
    return ledger, workers, quota, bindings


def cli(*argv):
    return subprocess.run(
        [sys.executable, str(HERE / "idle_refill_shadow.py"), *argv],
        capture_output=True, text=True, timeout=120)


def main():
    now = datetime.now(el._tz())
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ledger, workers, quota, bindings = make_fixture(td, now)
        log = td / "shadow.jsonl"
        common = ["--ledger", str(ledger), "--workers", str(workers),
                  "--quota-live", str(quota),
                  "--seat-bindings", str(bindings),
                  "--log", str(log), "--target", "4", "--json"]
        before = hashlib.sha256(ledger.read_bytes()).hexdigest()

        p = cli(*common)
        rec = json.loads(p.stdout) if p.stdout.strip() else {}
        check("集成 idle_stuck exit1", p.returncode == 1, p.stderr[-300:])
        check("真refill推荐IDLE-1入would_dispatch逐条席位",
              [w["id"] for w in rec.get("would_dispatch", [])] == ["IDLE-1"]
              and rec["would_dispatch"][0]["负责席"] == "工部"
              and rec["would_dispatch"][0]["审查席"] == "刑部"
              and bool(rec["would_dispatch"][0]["下一动作"]),
              json.dumps(rec, ensure_ascii=False)[:400])
        check("gap/running只读refill口径(有账1/约定4/gap3)",
              rec.get("running_count") == 1 and rec.get("gap") == 3)
        check("监督疑似卡死成员并入记录(心跳新鲜不救)",
              [m["member_id"] for m in
               rec.get("suspected_stuck_members", [])] == ["RUN-1"])
        check("影子不写账本(字节不变)",
              hashlib.sha256(ledger.read_bytes()).hexdigest() == before)
        check("影子日志append一条且logged",
              rec.get("logged") is True
              and len(log.read_text(encoding="utf-8").splitlines()) == 1)
        row = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
        check("日志行logged=true真实副本",
              row["logged"] is True and row["deduped"] is False)

        p = cli(*common)
        rec = json.loads(p.stdout)
        check("同状态复跑去重不刷屏仍exit1",
              p.returncode == 1 and rec["deduped"] is True
              and len(log.read_text(encoding="utf-8").splitlines()) == 1)

        p = cli(*common, "--mode", "live",
                "--acceptance", str(td / "nope.json"))
        rec = json.loads(p.stdout)
        check("live无验收回执挡清单仍exit1明标",
              p.returncode == 1 and rec["dispatch_list"] == []
              and "不存在" in rec["live_blocked"]
              and rec["would_dispatch"]
              and rec["live_allowed"] is False
              and rec["shadow_only"] is True
              and "已放行" not in rec["note"])

        acc = td / "acc.json"
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "pass"}), encoding="utf-8")
        p = cli(*common, "--mode", "live", "--acceptance", str(acc))
        rec = json.loads(p.stdout)
        check("live验收pass出清单逐条claim→dispatch-prepare仍不写账",
              p.returncode == 1 and len(rec["dispatch_list"]) == 1
              and "claim→dispatch-prepare"
              in rec["dispatch_list"][0]["派发入口"]
              and rec["live_allowed"] is True
              and rec["shadow_only"] is False
              and hashlib.sha256(ledger.read_bytes()).hexdigest() == before)

        lines_before = len(log.read_text(encoding="utf-8").splitlines())
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "conditional_pass"}),
                       encoding="utf-8")
        p = cli(*common, "--mode", "live", "--acceptance", str(acc))
        rec = json.loads(p.stdout)
        check("同卡死验收变conditional落新行不被去重吞",
              p.returncode == 1 and rec["logged"] is True
              and rec["dispatch_list"] == []
              and len(log.read_text(encoding="utf-8").splitlines())
              == lines_before + 1)
        p = cli(*common, "--mode", "live", "--acceptance", str(acc))
        rec = json.loads(p.stdout)
        check("同状态同验收复跑仍去重",
              rec["deduped"] is True
              and len(log.read_text(encoding="utf-8").splitlines())
              == lines_before + 1)

        p = cli(*common, "--target", "1", "--no-log", "--mode", "live",
                "--acceptance", str(td / "nope.json"))
        rec = json.loads(p.stdout)
        check("live非卡死无验收shadow_only且note不称已放行exit0",
              p.returncode == 0 and rec["idle_stuck"] is False
              and rec["dispatch_list"] == []
              and rec["live_allowed"] is False
              and rec["shadow_only"] is True
              and "已放行" not in rec["note"])
        acc.write_text(json.dumps({"feature": "idle-refill 空闲补派",
                                   "result": "pass"}), encoding="utf-8")
        p = cli(*common, "--target", "1", "--no-log", "--mode", "live",
                "--acceptance", str(acc))
        rec = json.loads(p.stdout)
        check("live非卡死验收pass无清单note明标无卡死",
              p.returncode == 0 and rec["dispatch_list"] == []
              and rec["live_allowed"] is True
              and rec["shadow_only"] is False
              and "无空闲卡死" in rec["note"]
              and "无清单" in rec["note"])

        for name, doc in (
                ("无subject通用pass挡", {"result": "pass"}),
                ("list型feature挡", {"feature": ["idle-refill"],
                                     "result": "pass"}),
                ("no-idle-refill子串挡", {"feature": "no-idle-refill",
                                           "result": "pass"})):
            acc.write_text(json.dumps(doc), encoding="utf-8")
            check(name, irs.check_acceptance(acc)["ok"] is False)

        p = cli(*common, "--target", "1", "--no-log")
        rec = json.loads(p.stdout)
        check("target=1已满无空闲卡死exit0",
              p.returncode == 0 and rec["idle_stuck"] is False
              and rec["gap"] == 0)

        p = cli("--target", "0")
        check("target非法exit2", p.returncode == 2)
        p = cli("--ledger", str(td / "bad.json"), "--no-log", "--json")
        # 不存在账本=空账本口径（read_ledger），无活可派 exit0 不假报
        check("空账本无可派活exit0不判卡死", p.returncode == 0, p.stderr[-200:])
        bad = td / "corrupt.json"
        bad.write_text("{坏json", encoding="utf-8")
        p = cli("--ledger", str(bad), "--no-log")
        check("账本损坏exit2", p.returncode == 2, p.stdout[-200:])

    # 纯判定边角（不双判：recommend 为空绝不捞 skipped 凑数）
    plan = {"target_running": 4, "running_count": 0, "gap": 4,
            "recommend": [], "skipped": [{"id": "X", "reason": "额度挡"}],
            "alerts": [], "warning": "", "engine": "rust",
            "degraded": False}
    r = irs.assess(plan, [], "", "shadow", None, now)
    check("recommend空不捞skipped凑would_dispatch",
          r["idle_stuck"] is False and r["would_dispatch"] == [])
    plan2 = {**plan, "gap": 0, "running_count": 4,
             "recommend": [{"id": "Y", "负责席": "工部", "审查席": "刑部",
                            "下一动作": "派"}]}
    r = irs.assess(plan2, [], "", "live",
                   {"ok": True, "reason": ""}, now)
    check("gap=0即使recommend异常非空不判卡死不出清单",
          r["idle_stuck"] is False and r["dispatch_list"] == [])

    print(f"test_idle_refill_shadow {'PASS' if ok else 'FAIL'} {count[0]} 例")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
