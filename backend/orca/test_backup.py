#!/usr/bin/env python3
"""backup 自测 (整改2路3): 空备份不假绿、必备清单、隔离恢复演练。

隔离 tmp, 不碰生产数据。跑法: python3 backend/orca/test_backup.py
"""
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import backup as bk  # noqa: E402
import backup_recovery as br  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))


def seed(data: Path, skip=()):
    data.mkdir(parents=True, exist_ok=True)
    for name in bk.REQUIRED_FILES:
        if name in skip:
            continue
        if name.endswith(".jsonl"):
            (data / name).write_text('{"seq": 1}\n{"seq": 2}\n')
        else:
            (data / name).write_text(json.dumps({"name": name, "v": 1}))
    (data / "quota-live.json").write_text('{"quota": 42}')


def main():
    checks = []

    def chk(name, cond, detail=""):
        checks.append((name, bool(cond), detail))
        print(("PASS " if cond else "FAIL ") + name, detail if not cond else "")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        # 1. 空目录: 备份 fail, 不建快照, 状态 ok=False
        empty = td / "empty"
        empty.mkdir()
        r = bk.make_backup(empty, force=True)
        chk("空目录备份fail", not r["ok"] and not r["verified"]
            and r["action"] == "fail-missing-required", str(r))
        chk("空目录不建快照", bk.list_snapshots(empty) == [])
        st = json.loads((empty / "backup-status.json").read_text())
        chk("空目录状态明标失败", st["ok"] is False
            and set(st["missingRequired"]) == set(bk.REQUIRED_FILES))

        # 2. 必备缺一: fail 且点名
        partial = td / "partial"
        seed(partial, skip=("commitments.json",))
        r = bk.make_backup(partial, force=True)
        chk("必备缺一fail点名", not r["ok"]
            and r["missingRequired"] == ["commitments.json"], str(r))

        # 3. 0 文件快照 verify 不过 (旧假绿形态)
        snap = td / "fakesnap"
        snap.mkdir()
        (snap / "manifest.json").write_text(json.dumps(
            {"createdAt": "x", "createdAtEpoch": 0, "files": []}))
        v = bk.verify_snapshot(snap)
        chk("0文件快照verify fail", not v["ok"] and v["fileCount"] == 0)

        # 4. 齐全: 备份成功+校验过, 必备全在 manifest
        data = td / "data"
        seed(data)
        r = bk.make_backup(data, force=True)
        chk("齐全备份成功", r["ok"] and r["verified"]
            and r["fileCount"] >= len(bk.REQUIRED_FILES), str(r))
        chk("status已验证", bk.status(data)["ok"]
            and bk.status(data)["verified"])

        # 5. 隔离恢复演练: restore-to 空目录, 逐文件哈希对账, 不碰现行
        target = td / "restored"
        rr = bk.restore_to(data, target)
        chk("隔离恢复成功", rr["ok"], str(rr))
        same = all((target / n).read_bytes() == (data / n).read_bytes()
                   for n in bk.REQUIRED_FILES)
        chk("恢复内容逐字一致", same)
        chk("拒绝恢复覆盖现行目录", not bk.restore_to(data, data)["ok"])
        d = bk.drill(data)
        chk("drill只读对账ok", d["ok"] and d["verify"]["ok"])

        # 6. 默认目录是数据目录不是脚本目录
        chk("默认base非脚本目录", bk.default_base() != bk.HERE
            and bk.default_base().name == "data"
            or "CONSOLE_DATA_DIR" in str(bk.default_base()))

        # 7. 轮转+报警并发不丢: relay append 持 gov-lock,
        #    data_governance 轮转同锁, 并发后报警条数全在 (活跃+归档)
        import data_governance as dg
        import relay_loop as rl
        from datetime import datetime, timezone
        gdata = td / "gdata"
        gdata.mkdir()
        dg.DATA = gdata
        dg.ARCHIVE = gdata / "archive"
        alarms_file = gdata / "relay-alarms.jsonl"
        alarms_file.write_text("".join(
            json.dumps({"seq": i}) + "\n" for i in range(1200)))
        now = datetime.now(timezone.utc)
        errs = []

        def appender(n):
            try:
                for i in range(50):
                    rl.append_alarms(
                        gdata, [{"kind": f"t{n}", "seq": 10000 + n * 100 + i}],
                        now)
            except Exception as e:  # noqa: BLE001
                errs.append(repr(e))

        threads = [threading.Thread(target=appender, args=(n,))
                   for n in range(4)]
        for t in threads:
            t.start()
        rot = dg.rotate_file("relay-alarms.jsonl", 1000, apply=True)
        for t in threads:
            t.join()
        live = [json.loads(x) for x in
                alarms_file.read_text().splitlines() if x.strip()]
        archived = []
        if rot.get("archived"):
            import gzip
            blob = gzip.open(
                dg.ARCHIVE / rot["archived"]["archive"], "rb").read()
            archived = [json.loads(x) for x in blob.splitlines() if x.strip()]
        seqs = {x["seq"] for x in live + archived}
        expect = set(range(1200)) | {10000 + n * 100 + i
                                     for n in range(4) for i in range(50)}
        chk("轮转并发报警不丢", not errs and seqs == expect,
            f"errs={errs} missing={sorted(expect - seqs)[:5]}")

        # 8. ROTATE 只含写端已接锁文件
        locked = {"succession-probe.jsonl", "relay-alarms.jsonl",
                  "ensure-loops.jsonl", "governance-patrol.jsonl",
                  "quota-history.jsonl", "learning/learning-triggers.jsonl",
                  "patrol-summary-tail.jsonl", "idle-refill-shadow.jsonl"}
        chk("ROTATE只含接锁文件", set(dg.ROTATE) <= locked, str(dg.ROTATE))

        # 9. channel-tasks 必备 + 隔离试备不轮转不写指针 + 恢复对账
        chk("channel-tasks在必备清单",
            "channel-tasks.json" in bk.REQUIRED_FILES)
        tdata = td / "tdata"; seed(tdata)
        (tdata / "commitments.json").write_text(json.dumps(
            {"commitments": [{"id": "a", "状态": "完成"},
                             {"id": "b", "状态": "在跑"}]}))
        (tdata / "channel-tasks.json").write_text(json.dumps(
            {"tasks": [{"id": "a"}, {"id": "c"}]}))
        before = sorted(x.name for x in tdata.iterdir())
        tr = br.trial_backup(tdata, td / "trial")
        chk("隔离试备成功不写指针不建backups",
            tr["ok"] and tr["verified"] and not tr["pointerWritten"]
            and not (tdata / "backup-status.json").exists()
            and not (tdata / "backups").exists()
            and sorted(x.name for x in tdata.iterdir()) == before, str(tr))
        rv = br.restore_verify(tdata, td / "rv", tr["snapshot"])
        chk("隔离恢复对账完成仍完成在途待核对",
            rv["ok"] and rv["completedStillCompleted"] == 1
            and rv["inflightNeedsVerify"] == 1
            and rv["channelTasks"] == 2 and rv["idOverlap"] == 1
            and not rv["schedulerStarted"] and not rv["sentAnything"],
            str(rv))
        miss = td / "miss"; seed(miss, skip=("channel-tasks.json",))
        tr2 = br.trial_backup(miss, td / "trial2")
        chk("试备缺channel-tasks fail点名",
            not tr2["ok"]
            and tr2["missingRequired"] == ["channel-tasks.json"], str(tr2))

    bad = [c for c in checks if not c[1]]
    print(f"{len(checks) - len(bad)}/{len(checks)} PASS")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
