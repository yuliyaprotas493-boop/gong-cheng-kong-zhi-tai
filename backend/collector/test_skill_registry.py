#!/usr/bin/env python3
"""skill_registry 四态测试（加速学习7-B）：隔离 store，不碰真账本。

样本经 scripts/skill_lifecycle.py 真登记/流转造出（同口径），
再验供给计数：未登记≠真空≠损坏，损坏 total=null 不编 0。
读侧 degraded（加速学习24）：干净账本 false、无哈希旧条目
true 且 state/total 不变、error/unregistered 为 null 不假绿。
跑：python3 backend/collector/test_skill_registry.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import skill_registry as sr  # noqa: E402

CHECKS = []


def check(name, cond):
    CHECKS.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} {name}")


def manifest(name, status="候选", version="1.0.0"):
    return {
        "name": name, "version": version, "status": status,
        "owner_seat": "工部", "source": "隔离测试样本",
        "content_hash": hashlib.sha256(name.encode()).hexdigest(),
        "permissions": ["只读"], "dependencies": ["无"],
        "eval_pointer": "未验证", "rollback_point": "未建",
        "last_verified": "未验证",
    }


def lifecycle(store, *args):
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "skill_lifecycle.py"),
         "--store", str(store), *args],
        capture_output=True, text=True)
    assert r.returncode == 0, f"{args} 失败：{r.stdout}{r.stderr}"
    return r.stdout


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store = td / "skills.jsonl"

        # 1 未登记：文件不存在，total=null 不冒充真空
        d = sr.collect(store)
        check("未登记 state=unregistered total=null",
              d["state"] == "unregistered" and d["total"] is None
              and d["byStatus"] is None and "不存在" in d["reason"])
        check("未登记 degraded=null 不假绿",
              d["degraded"] is None and d["degradedReasons"] == []
              and d["residualCounts"] is None)

        # 2 真空：文件存在 0 事件，total=0 与未登记分开
        store.write_text("", encoding="utf-8")
        d = sr.collect(store)
        check("真空 state=empty total=0",
              d["state"] == "empty" and d["total"] == 0
              and d["eventCount"] == 0
              and all(v == 0 for v in d["byStatus"].values()))
        check("真空 degraded=false 残余全0",
              d["degraded"] is False and d["degradedReasons"] == []
              and d["residualCounts"] == {
                  "legacy": 0, "noncanonical": 0, "homeResidual": 0,
                  "unbound": 0, "invalid": 0, "orphan": 0})

        # 3 真登记两项 + 一项流转候选→试用，计数/最近登记对账
        store.unlink()
        for name, status in [("样本技能甲", "候选"), ("样本技能乙", "试用")]:
            mf = td / f"{name}.json"
            mf.write_text(json.dumps(manifest(name, status),
                                     ensure_ascii=False), encoding="utf-8")
            lifecycle(store, "register", "--manifest", str(mf))
        lifecycle(store, "transition", "--name", "样本技能甲", "--to", "试用")
        d = sr.collect(store)
        check("ok 总数2 事件3", d["state"] == "ok" and d["total"] == 2
              and d["eventCount"] == 3)
        check("ok 各状态数 候选0 试用2 其余0",
              d["byStatus"] == {"候选": 0, "试用": 2, "正式": 0,
                                "观察": 0, "归档": 0})
        check("ok 最近登记含两项且字段齐",
              {r["name"] for r in d["recent"]} == {"样本技能甲", "样本技能乙"}
              and all(r["version"] == "1.0.0" and r["status"] == "试用"
                      and r["ownerSeat"] and r["updatedAt"]
                      for r in d["recent"]))
        check("ok storeMtime/generatedAt 有值",
              bool(d["storeMtime"]) and bool(d["generatedAt"]))
        check("干净账本 degraded=false reasons空 残余全0",
              d["degraded"] is False and d["degradedReasons"] == []
              and all(v == 0 for v in d["residualCounts"].values())
              and d["reason"] == "")

        # 4 损坏：坏 JSON 行 → error total=null 点名行号，不编 0
        bad = td / "bad.jsonl"
        bad.write_text('{"schema":"skill-lifecycle-event/v1"}\n不是JSON\n',
                       encoding="utf-8")
        d = sr.collect(bad)
        check("损坏 state=error total=null 点名行号",
              d["state"] == "error" and d["total"] is None
              and "第 2 行" in d["reason"])
        check("损坏 degraded=null 不假绿",
              d["degraded"] is None and d["degradedReasons"] == []
              and d["residualCounts"] is None)

        # 5 手改账本非法流转（候选直跳正式）→ error 不出计数
        lines = store.read_text(encoding="utf-8").splitlines()
        ev = json.loads(lines[0])
        forged = dict(ev, event="transition", **{"from": "候选", "to": "正式"})
        forged.pop("manifest", None)
        bad2 = td / "forged.jsonl"
        bad2.write_text(lines[0] + "\n" + json.dumps(forged, ensure_ascii=False)
                        + "\n", encoding="utf-8")
        d = sr.collect(bad2)
        check("非法流转 state=error total=null",
              d["state"] == "error" and d["total"] is None and d["reason"])
        check("非法流转 degraded=null 不假绿",
              d["degraded"] is None and d["residualCounts"] is None)

        # 6 CLI 落盘产物形状（隔离 out）
        out = td / "skill-registry-live.json"
        r = subprocess.run([sys.executable, str(HERE / "skill_registry.py"),
                            "--store", str(store), "--out", str(out)],
                           capture_output=True, text=True)
        doc = json.loads(out.read_text(encoding="utf-8"))
        check("CLI 落盘 schema/state/total",
              r.returncode == 0
              and doc["schema"] == "console-skill-registry/v1"
              and doc["state"] == "ok" and doc["total"] == 2)
        check("CLI 落盘 degraded=false 三字段齐",
              doc["degraded"] is False and doc["degradedReasons"] == []
              and doc["residualCounts"]["unbound"] == 0)

        # 7 无哈希旧条目（手塞旧格式 note，相对证据无哈希）：
        # 兼容读 degraded=true 点名，state/total/各状态数不变
        review = td / "review-receipt.md"
        review.write_text("刑部独立审通过\n", encoding="utf-8")
        reason = ("转正式门槛定版（定版≠达标）：每项≥3条真实记录且"
                  "3个不同事件（证据互不相同）；≥2个日期"
                  "（Asia/Shanghai自然日）；≥2种语义不同场景；"
                  "near-miss全声明——未处置上限0、已处置上限2且"
                  "处置后再积≥1条无复发、隐瞒清零重积；评测全量"
                  "不退步；逐条人工核证据，校验器条数只作格式前置"
                  "不作转正式证据。依据：review-receipt.md。")
        with open(store, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(
                {"schema": "skill-lifecycle-event/v1", "event": "note",
                 "ts": "2026-12-19T00:00:00Z", "name": "样本技能甲",
                 "kind": "promotion-threshold", "reason": reason,
                 "evidence": os.path.relpath(review.resolve(), ROOT),
                 "reviewer": "xingbu"}, ensure_ascii=False) + "\n")
        d = sr.collect(store)
        check("无哈希旧条目 degraded=true reasons点名",
              d["degraded"] is True
              and d["degradedReasons"] == ["无哈希旧条目1条"]
              and d["residualCounts"] == {
                  "legacy": 0, "noncanonical": 0, "homeResidual": 0,
                  "unbound": 1, "invalid": 0, "orphan": 0})
        check("无哈希旧条目 state仍ok total/计数不变 reason明标降级",
              d["state"] == "ok" and d["total"] == 2
              and d["eventCount"] == 4
              and d["byStatus"] == {"候选": 0, "试用": 2, "正式": 0,
                                    "观察": 0, "归档": 0}
              and "degraded" in d["reason"] and "不背书" in d["reason"]
              and "无哈希旧条目1条" in d["reason"])

        # 8 再叠 legacy 绝对证据旧条目：reasons 两类同点名，
        # state/total 仍不变（多残余端到端，不只直核计数）
        with open(store, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(
                {"schema": "skill-lifecycle-event/v1", "event": "note",
                 "ts": "2026-12-19T00:00:00Z", "name": "样本技能乙",
                 "kind": "promotion-threshold",
                 "reason": reason + "（补记）",
                 "evidence": str(review.resolve()),
                 "reviewer": "xingbu"}, ensure_ascii=False) + "\n")
        d = sr.collect(store)
        check("legacy+无哈希 degraded=true 两类点名 计数不变",
              d["degraded"] is True and d["state"] == "ok"
              and d["total"] == 2 and d["eventCount"] == 5
              and d["degradedReasons"] == ["legacy绝对证据1条",
                                           "无哈希旧条目2条"]
              and d["residualCounts"]["legacy"] == 1
              and d["residualCounts"]["unbound"] == 2)

        # 9 家目录路径藏字典键（加速学习24返工刑部条件2）：
        # 顶层键+manifest键同计 homeResidual，collect 不假绿
        store3 = td / "key-residual.jsonl"
        mf = td / "样本技能丙.json"
        mf.write_text(json.dumps(manifest("样本技能丙"),
                                 ensure_ascii=False), encoding="utf-8")
        lifecycle(store3, "register", "--manifest", str(mf))
        home = str(Path.home())
        ev = json.loads(store3.read_text(encoding="utf-8").splitlines()[0])
        ev[f"{home}/top-key.md"] = 1
        ev["manifest"][f"{home}/manifest-key.md"] = 1
        store3.write_text(json.dumps(ev, ensure_ascii=False) + "\n",
                          encoding="utf-8")
        d = sr.collect(store3)
        check("键藏家目录 degraded=true homeResidual=2 点名字典键",
              d["degraded"] is True and d["state"] == "ok"
              and d["total"] == 1
              and d["residualCounts"]["homeResidual"] == 2
              and any("含字典键2处" in x for x in d["degradedReasons"]))

    failed = [n for n, ok in CHECKS if not ok]
    print(f"skill_registry 测试 {len(CHECKS) - len(failed)}/{len(CHECKS)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
