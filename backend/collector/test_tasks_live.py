#!/usr/bin/env python3
"""tasks_live 四态测试（加速前端12-A）：隔离临时账本，不碰真账本。

样本自己按 execution_loop 同公式算指纹造出，再验投影：未登记≠真空≠
损坏，指纹不符/非空缺指纹 total=null 不编 0，敏感字段绝不输出。
跑：python3 backend/collector/test_tasks_live.py
"""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tasks_live as tl  # noqa: E402

CHECKS = []


def check(name, cond):
    CHECKS.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} {name}")


def fingerprint(book):
    """与 scripts/execution_loop.py _ledger_fingerprint 同公式（造样本）。"""
    payload = {"version": int((book.get("meta") or {}).get("version", 0)),
               "daily_spawn": (book.get("meta") or {}).get("daily_spawn", {}),
               "commitments": book.get("commitments", [])}
    if "batches" in book:  # 指南落地4 同口径
        payload["batches"] = book.get("batches")
    if "compass_baseline" in book:  # 指南落地13 同口径
        payload["compass_baseline"] = book.get("compass_baseline")
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def commitment(cid, status, **kw):
    c = {
        "id": cid, "目标": f"目标{cid}", "授权来源": "SECRET-AUTH-SOURCE",
        "根目标及版本": "根目标 v1", "验收": "验收口径", "负责席": "工部",
        "审查席": "刑部", "状态": status, "下一动作": "下一步动作",
        "阻塞原因": "", "证据路径": "/home/demo/workspace/证据.md",
        "创建时间": "2026-12-19T01:00:00+08:00",
        "更新时间": "2026-12-19T02:00:00+08:00", "优先级": 2,
        "依赖": [], "待批准": False,
        "任务书": "/home/demo/workspace/任务书.md",
        "领取": {"seat": "工部", "token_hash": "SECRET-TOKEN-HASH"},
    }
    c.update(kw)
    return c


def write_ledger(path, commitments, version=3, with_fp=True, **meta_kw):
    book = {"schema": "console-commitments/v1",
            "meta": {"version": version, "daily_spawn": {"2026-12-19": 1},
                     "updated_at": "2026-12-19T03:00:00+08:00", **meta_kw},
            "commitments": commitments}
    if with_fp:
        book["meta"]["fingerprint"] = fingerprint(book)
    path.write_text(json.dumps(book, ensure_ascii=False), encoding="utf-8")
    return book


def main():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ledger = td / "commitments.json"

        # 1 未登记：文件不存在，total=null 不冒充真空
        d = tl.collect(ledger)
        check("未登记 state=unregistered total=null tasks=[]",
              d["state"] == "unregistered" and d["total"] is None
              and d["tasks"] == [] and d["byStatus"] is None
              and "不存在" in d["reason"])

        # 2 真空：0 条 version=0 无指纹，total=0 与未登记分开
        ledger.write_text(json.dumps(
            {"schema": "console-commitments/v1",
             "meta": {"version": 0, "daily_spawn": {}}, "commitments": []}),
            encoding="utf-8")
        d = tl.collect(ledger)
        check("空账本真空 state=empty total=0",
              d["state"] == "empty" and d["total"] == 0 and d["tasks"] == []
              and all(v == 0 for v in d["byStatus"].values())
              and all(v == 0 for v in d["byMappedStatus"].values()))

        # 3 状态映射全集 + 待批准->待拍板（完成待批准仍 DONE）
        statuses = ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"]
        cs = [commitment(f"T-{i}", s) for i, s in enumerate(statuses)]
        cs[5]["阻塞原因"] = "卡在外部条件"
        cs.append(commitment("T-GATE", "待派", 待批准=True))
        cs.append(commitment("T-DONE-GATE", "完成", 待批准=True))
        cs.append(commitment("T-DEP", "在跑",
                             依赖=["T-0", 42, None, "T-1"],
                             下一动作="看 /home/demo/workspace/报告.md 再续"))
        book = write_ledger(ledger, cs)
        before = ledger.read_bytes()
        d = tl.collect(ledger)
        by_id = {t["id"]: t for t in d["tasks"]}
        check("ok total 与账本一致且只读不写账本",
              d["state"] == "ok" and d["total"] == len(cs)
              and ledger.read_bytes() == before
              and d["ledgerVersion"] == 3
              and d["ledgerUpdatedAt"] == "2026-12-19T03:00:00+08:00")
        check("状态映射全集",
              [by_id[f"T-{i}"]["status"] for i in range(7)] ==
              ["READY", "RUNNING", "VERIFYING", "FAILED", "DONE",
               "BLOCKED", "停滞/待输入"]
              and [by_id[f"T-{i}"]["ledgerStatus"] for i in range(7)]
              == statuses)
        check("byStatus/byMappedStatus 计数和=total",
              sum(d["byStatus"].values()) == d["total"]
              and sum(d["byMappedStatus"].values()) == d["total"]
              and d["byStatus"]["待派"] == 2 and d["byStatus"]["完成"] == 2
              and d["byMappedStatus"]["待拍板"] == 1)
        check("仅待派+待批准->待拍板保留 ledgerStatus，完成+待批准仍 DONE 且 warnings 点名",
              by_id["T-GATE"]["status"] == "待拍板"
              and by_id["T-GATE"]["ledgerStatus"] == "待派"
              and by_id["T-DONE-GATE"]["status"] == "DONE"
              and len(d["warnings"]) == 1
              and "T-DONE-GATE" in d["warnings"][0]
              and "组合异常" in d["warnings"][0]
              and d["ledgerTotal"] == d["total"] == len(cs))
        check("statusNote 阻塞原因优先否则下一动作",
              by_id["T-5"]["statusNote"] == "卡在外部条件"
              and by_id["T-0"]["statusNote"] == "下一步动作")
        check("completedAt 完成=更新时间否则空，lastActivityAt=更新时间",
              by_id["T-4"]["completedAt"] == "2026-12-19T02:00:00+08:00"
              and by_id["T-0"]["completedAt"] == ""
              and by_id["T-0"]["lastActivityAt"] == "2026-12-19T02:00:00+08:00")
        check("dependsOn 只留字符串",
              by_id["T-DEP"]["dependsOn"] == ["T-0", "T-1"])
        check("前端形状字段齐且空位为空串/空列表",
              by_id["T-0"]["title"] == "目标T-0"
              and by_id["T-0"]["owner"] == "工部"
              and by_id["T-0"]["reviewer"] == "刑部"
              and by_id["T-0"]["line"] == "根目标 v1"
              and by_id["T-0"]["priority"] == 2
              and all(by_id["T-0"][k] == "" for k in
                      ("branch", "worktree", "previewUrl", "diffText",
                       "diffSummary", "spec", "body", "subject",
                       "dispatchTo"))
              and all(by_id["T-0"][k] == [] for k in
                      ("filesModified", "writePaths", "testCommands")))
        blob = json.dumps(d, ensure_ascii=False)
        check("敏感字段不输出（领取token/授权来源/任务书/指纹值/绝对路径）",
              "SECRET-TOKEN-HASH" not in blob
              and "SECRET-AUTH-SOURCE" not in blob
              and "任务书.md" not in blob
              and book["meta"]["fingerprint"] not in blob
              and ("/" + "home/") not in blob and "token_hash" not in blob)
        check("证据只留 basename，文本内嵌绝对路径脱敏",
              by_id["T-0"]["evidence"] == "证据.md"
              and by_id["T-DEP"]["nextAction"] == "看 报告.md 再续")

        # 4 未知状态值：逐条映射停滞/待输入 + warnings 点名不整表丢弃
        write_ledger(ledger, [commitment("T-OK", "待派"),
                              commitment("T-WEIRD", "半死不活")])
        d = tl.collect(ledger)
        check("未知状态值逐条明标不丢弃",
              d["state"] == "ok" and d["total"] == 2
              and d["tasks"][1]["status"] == "停滞/待输入"
              and d["tasks"][1]["ledgerStatus"] == "半死不活"
              and d["byStatus"]["半死不活"] == 1
              and len(d["warnings"]) == 1 and "T-WEIRD" in d["warnings"][0])

        # 5 指纹不符：error total=null 不发半真数据
        book = write_ledger(ledger, [commitment("T-1", "待派")])
        book["commitments"][0]["状态"] = "完成"  # 手改不重算指纹
        ledger.write_text(json.dumps(book, ensure_ascii=False),
                          encoding="utf-8")
        d = tl.collect(ledger)
        check("指纹不符 state=error total=null reason点名",
              d["state"] == "error" and d["total"] is None
              and d["tasks"] == [] and "指纹不符" in d["reason"])

        # 5b 含 batches 账本（指南落地4 迁移后）：指纹同口径 ok，
        # 手改 batches 指纹不符 error
        book = write_ledger(ledger, [commitment("T-1", "待派")])
        book["batches"] = [{"batch_id": "B1", "监督真id": "sup-1",
                            "状态": "进行中"}]
        book["meta"]["fingerprint"] = fingerprint(book)
        ledger.write_text(json.dumps(book, ensure_ascii=False),
                          encoding="utf-8")
        d = tl.collect(ledger)
        book["batches"][0]["监督真id"] = "手改"
        ledger.write_text(json.dumps(book, ensure_ascii=False),
                          encoding="utf-8")
        d2 = tl.collect(ledger)
        check("含batches账本投影ok+手改batches指纹不符error",
              d["state"] == "ok" and d["total"] == 1
              and d2["state"] == "error" and "指纹不符" in d2["reason"])

        # 6 非空缺指纹：error（删指纹不能绕手改检出）
        write_ledger(ledger, [commitment("T-1", "待派")], with_fp=False)
        d = tl.collect(ledger)
        check("非空缺指纹 state=error total=null",
              d["state"] == "error" and d["total"] is None
              and "缺 meta.fingerprint" in d["reason"])

        # 7 坏 JSON / 形状不对：error
        ledger.write_text("{bad json", encoding="utf-8")
        d = tl.collect(ledger)
        check("坏JSON state=error total=null",
              d["state"] == "error" and d["total"] is None
              and "JSON 损坏" in d["reason"])
        ledger.write_text(json.dumps({"commitments": "不是列表"}),
                          encoding="utf-8")
        d = tl.collect(ledger)
        check("形状不对 state=error total=null",
              d["state"] == "error" and d["total"] is None
              and "形状不对" in d["reason"])

        # 8 CLI --ledger/--out 可覆，原子写产物
        write_ledger(ledger, [commitment("T-CLI", "阻塞", 阻塞原因="等条件")])
        out = td / "sub" / "tasks-live.json"
        r = subprocess.run(
            [sys.executable, str(HERE / "tasks_live.py"),
             "--ledger", str(ledger), "--out", str(out)],
            capture_output=True, text=True)
        doc = json.loads(out.read_text(encoding="utf-8"))
        check("CLI 覆路径产物 schema/total 对",
              r.returncode == 0 and doc["schema"] == "console-tasks/v1"
              and doc["state"] == "ok" and doc["total"] == 1
              and doc["tasks"][0]["status"] == "BLOCKED"
              and not out.with_name(out.name + ".tmp").exists())

        # 9 待批准组合矩阵：7 状态 × 待批准真/假（刑部条件2）
        # 仅待派+真 -> 待拍板；其余+真保留原映射 + warnings 点名组合异常
        expect = {"待派": "READY", "在跑": "RUNNING", "待审": "VERIFYING",
                  "封驳返工": "FAILED", "完成": "DONE", "阻塞": "BLOCKED",
                  "未知": "停滞/待输入"}
        cs = []
        for s in statuses:
            cs.append(commitment(f"M-{s}-F", s, 待批准=False))
            cs.append(commitment(f"M-{s}-T", s, 待批准=True))
        write_ledger(ledger, cs)
        d = tl.collect(ledger)
        by_id = {t["id"]: t for t in d["tasks"]}
        matrix_ok = all(
            by_id[f"M-{s}-F"]["status"] == expect[s]
            and by_id[f"M-{s}-T"]["status"]
            == ("待拍板" if s == "待派" else expect[s])
            and by_id[f"M-{s}-T"]["ledgerStatus"] == s
            for s in statuses)
        warn_ids = [w for w in d["warnings"] if "组合异常" in w]
        check("待批准矩阵14格：仅待派+真变待拍板，其余保留原映射",
              matrix_ok and d["total"] == 14 and d["ledgerTotal"] == 14
              and d["byMappedStatus"]["待拍板"] == 1)
        check("待批准矩阵 warnings：非待派+真共6条逐条点名，假/待派+真不报",
              len(d["warnings"]) == 6 and len(warn_ids) == 6
              and all(any(f"M-{s}-T" in w for w in warn_ids)
                      for s in statuses if s != "待派")
              and not any("M-待派-T" in w or "-F" in w
                          for w in d["warnings"]))

        # 10 脱敏扩前缀探针（刑部条件8）：/root /tmp ~/ 等只留 basename，
        # URL 内嵌段/相对路径/分数不误伤
        probe = ("看 /root/demo/secret/报告.md、/tmp/fe12/日志.txt、"
                 "~/workspace/笔记.md、~someone/私密/备忘.md、"
                 "/var/log/服务.log、/Users/demo/桌面/图.png，"
                 "相对 backend/data/x.json 与 16/31件、"
                 "链接 https://example.com/tmp/页面 照常")
        write_ledger(ledger, [commitment("T-PATH", "在跑", 下一动作=probe)])
        d = tl.collect(ledger)
        got = d["tasks"][0]["nextAction"]
        check("脱敏探针：常见绝对路径与~/只留 basename",
              got == ("看 报告.md、日志.txt、笔记.md、备忘.md、"
                      "服务.log、图.png，相对 backend/data/x.json "
                      "与 16/31件、链接 https://example.com/tmp/页面 照常")
              and ("/" + "root/") not in got and "/tmp/fe12" not in got
              and "~/" not in got and "~someone" not in got)

        # 11 重复/空 id（刑部条件8）：空跳过、重复留首跳后，warnings 点名，
        # total=投影条数、ledgerTotal=账本条数明标一致
        cs = [commitment("T-1", "待派"), commitment("T-1", "在跑"),
              commitment("", "待派"), commitment("   ", "阻塞"),
              commitment("T-2", "完成")]
        cs.append({k: v for k, v in commitment("T-X", "待派").items()
                   if k != "id"})
        write_ledger(ledger, cs)
        d = tl.collect(ledger)
        check("重复/空id跳过+warnings点名，total投影数/ledgerTotal账本数",
              d["state"] == "ok" and d["total"] == 2
              and d["ledgerTotal"] == 6
              and [t["id"] for t in d["tasks"]] == ["T-1", "T-2"]
              and d["tasks"][0]["status"] == "READY"
              and sum(d["byStatus"].values()) == d["total"]
              and sum(d["byMappedStatus"].values()) == d["total"]
              and len(d["warnings"]) == 4
              and any("T-1" in w and "重复" in w for w in d["warnings"])
              and sum("id 为空" in w for w in d["warnings"]) == 3)
        # 账本非空全空 id：error 不冒充真空
        write_ledger(ledger, [commitment("", "待派"),
                              commitment(" ", "在跑")])
        d = tl.collect(ledger)
        check("全空id state=error total=null ledgerTotal=2 不冒充真空",
              d["state"] == "error" and d["total"] is None
              and d["ledgerTotal"] == 2 and d["tasks"] == []
              and len(d["warnings"]) == 2 and "无可投影" in d["reason"])

    failed = [n for n, ok in CHECKS if not ok]
    print(f"test_tasks_live {len(CHECKS) - len(failed)}/{len(CHECKS)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
