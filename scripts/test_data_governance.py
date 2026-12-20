#!/usr/bin/env python3
"""data_governance 自测：隔离 tmp，不碰生产数据。"""
import gzip
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import data_governance as dg


def state_manifest_ok(r):
    return r["backup_manifest"]["complete"] and r["apply_ok"]


def main():
    with tempfile.TemporaryDirectory() as td:
        data = Path(td) / "data"
        data.mkdir()
        dg.DATA = data
        dg.ARCHIVE = data / "archive"

        # 轮转：100行留10，归档90行可解压对账，尾行保留
        p = data / "x.jsonl"
        p.write_text("".join(json.dumps({"seq": i}) + "\n" for i in range(100)))
        r = dg.rotate_file("x.jsonl", 10, apply=True)
        assert r["lines_after"] == 10 and r["archived"]["lines"] == 90, r
        tail = [json.loads(x) for x in p.read_text().splitlines()]
        assert tail[0]["seq"] == 90 and tail[-1]["seq"] == 99
        blob = gzip.open(dg.ARCHIVE / r["archived"]["archive"], "rb").read()
        assert dg.sha256(blob) == r["archived"]["sha256"]
        assert len(blob.splitlines()) == 90
        # 幂等：再跑不轮转
        assert dg.rotate_file("x.jsonl", 10, apply=True)["rotated"] == 0
        # dry-run 不落盘
        p.write_text("".join('{"seq":%d}\n' % i for i in range(50)))
        before = p.read_bytes()
        dg.rotate_file("x.jsonl", 10, apply=False)
        assert p.read_bytes() == before

        # workers：未完成全留，已完成只留最近50，旧的归档
        now = time.time()
        old = "2026-12-18T00:00:00Z"
        workers = [{"id": f"w{i}", "finishedAt": old} for i in range(120)]
        # 波9修时间炸弹：心跳须相对 now（原写死时刻超TTL变僵尸）
        from datetime import datetime, timezone as _tz
        workers.append({"id": "live-1", "heartbeatAt":
                        datetime.fromtimestamp(now, _tz.utc)
                        .strftime("%Y-%m-%dT%H:%M:%SZ")})
        (data / "workers-live.json").write_text(
            json.dumps({"workers": workers}))
        r = dg.archive_workers(apply=True, now=now)
        assert r["before"] == 121 and r["active_unfinished"] == 1, r
        assert r["keep_finished"] == 50 and r["archive_finished"] == 70, r
        kept = json.loads((data / "workers-live.json").read_text())["workers"]
        assert len(kept) == 51 and any(w["id"] == "live-1" for w in kept)
        blob = gzip.open(dg.ARCHIVE / r["archived"]["archive"], "rb").read()
        assert len(json.loads(blob)) == 70

        # inventory 水位报警
        (data / "succession-probe.jsonl").write_bytes(b"x" * 5_000_000)
        inv = dg.inventory()
        assert "succession-probe.jsonl" in inv["alarms"], inv
        (data / "succession-probe.jsonl").unlink()

        # patrol：首跑 due 真轮转，紧接着节流不重跑，force 重跑
        (data / "relay-alarms.jsonl").write_text(
            "".join('{"i":%d}\n' % i for i in range(1500)))
        r1 = dg.patrol(now=1_800_000_000)
        assert r1["applied"] and r1["alarms"] == [], r1
        assert len((data / "relay-alarms.jsonl")
                   .read_text().splitlines()) == 1000
        r2 = dg.patrol(now=1_800_000_000 + 900)
        assert not r2["applied"] and not r2["due"], r2
        r3 = dg.patrol(force=True, now=1_800_000_000 + 1800)
        assert r3["applied"], r3
        # 波8分片A P0-2：超水位触发同受6h冷却（防空转刷备份），
        # 冷却内不重跑但报警照常；冷却过后超水位立即轮转
        # 波9 P1：collector-watch 长驻fd移出ROTATE/ROTATABLE，
        # 只留水位报警不触发治理轮转（health copytruncate单轮转）
        assert "collector-watch.log" not in dg.ROTATE
        assert "collector-watch.log" not in dg.ROTATABLE_WATER
        (data / "collector-watch.log").write_bytes(
            b"y" * 1_100_000 + b"\n")
        (data / "relay-alarms.jsonl").write_text(
            "".join('{"i":%d,"pad":"%s"}\n' % (i, "x" * 2000)
                    for i in range(1500)))  # >2MB水位, 归档占比不熔断
        r4 = dg.patrol(now=1_800_000_000 + 2700)
        assert not r4["applied"] and r4["cooldown_blocked"] and \
            "relay-alarms.jsonl" in r4["rotatable_over"] and \
            "collector-watch.log" in r4["alarms"] and \
            "collector-watch.log" not in r4["rotatable_over"], r4
        r5 = dg.patrol(now=1_800_000_000 + 1800 + dg.APPLY_COOLDOWN)
        assert r5["applied"] and "relay-alarms.jsonl" in \
            r5["rotatable_over"], r5
        # 波9 P1 manifest：r5套封套complete（prune在封套后，人工
        # now远未来时complete旧套可被prune删，断言封套结果本身）
        assert r5["backup_manifest"]["complete"] and \
            r5["backup_manifest"]["count"] >= 1, r5
        assert state_manifest_ok(r5), r5
        assert r5["next_due_at"] == r5["last_apply_at"] + \
            dg.PATROL_APPLY_INTERVAL, r5
        # 状态文件供 alarm 源判停更；attempt/apply 分离
        state = json.loads((dg.ARCHIVE / ".governance-state.json")
                           .read_text())
        assert state["last_patrol_at"] == \
            1_800_000_000 + 1800 + dg.APPLY_COOLDOWN, state
        assert state["last_attempt_at"] == state["last_apply_at"], state
        # 同轮备份成套：r5 套目录存在且 index 有 backup 条目带 sha
        idx_entries = [json.loads(x) for x in
                       (dg.ARCHIVE / "index.jsonl")
                       .read_text().splitlines() if x.strip()]
        bak_entries = [e for e in idx_entries
                       if e.get("kind") == "backup"]
        assert bak_entries and all(e.get("sha256") and e.get("verified")
                                   for e in bak_entries), bak_entries
        # backup 拒覆盖同套同文件（新套两次备份）
        dg.backup(data / "relay-alarms.jsonl", True,
                  backup_set="20990101T000000Z-testset1")
        man = json.loads((dg.ARCHIVE
                          / "backup-20990101T000000Z-testset1"
                          / "manifest.json").read_text())
        assert man["complete"] is False and len(man["files"]) == 1, man
        fin = dg.finalize_backup_set("20990101T000000Z-testset1")
        assert fin["complete"] and fin["count"] == 1, fin
        try:
            dg.backup(data / "relay-alarms.jsonl", True,
                      backup_set="20990101T000000Z-testset1")
            raise AssertionError("backup overwrite not refused")
        except FileExistsError:
            pass
        # 备份真 gzip 可解
        baks = list(dg.ARCHIVE.glob("backup-*/*.gz"))
        assert baks and gzip.open(baks[0], "rb").read(), baks

        # prune：backup 只留最近3套；满30天按日目录打包月度包后删
        for i in range(6):
            d = dg.ARCHIVE / f"backup-2026010{i}T000000Z"
            d.mkdir(parents=True, exist_ok=True)
            (d / "x.gz").write_bytes(gzip.compress(b"z\n"))
            (d / "manifest.json").write_text(json.dumps(
                {"schema": "backup-manifest/v1", "complete": True,
                 "count": 1, "files": [{"archive": "x.gz"}]}))
        # 波9 P1：incomplete套prune不删明标
        inc = dg.ARCHIVE / "backup-20251231T000000Z-deadbeef"
        inc.mkdir(parents=True, exist_ok=True)
        (inc / "x.gz").write_bytes(gzip.compress(b"z\n"))
        old_day = dg.ARCHIVE / "20251101"
        old_day.mkdir(exist_ok=True)
        (old_day / "relay-alarms.jsonl.20251101T000000Z.gz") \
            .write_bytes(gzip.compress(b"old\n"))
        now = 1_800_000_000  # 2027-01-15 前后，20251101 远超30天
        pr = dg.prune_archive(True, now=now)
        kept = sorted(d.name for d in dg.ARCHIVE.iterdir()
                      if d.name.startswith("backup-"))
        # 最近3套(patrol真套)保留, 旧complete套全删, incomplete保留
        old_kept = [k for k in kept if k.startswith("backup-2026010")]
        assert len(old_kept) == 0, kept
        assert len(kept) >= 4, kept  # 最近3+incomplete(+testset)
        assert inc.name in kept, kept
        assert inc.name in pr["backups_kept_incomplete"], pr
        assert not old_day.exists(), pr
        pack = dg.ARCHIVE / "monthly" / "202511.tar.gz"
        assert pack.is_file(), pr
        import tarfile
        assert tarfile.open(pack, "r:gz").getnames(), pack
        # prune dry-run 不删
        d = dg.ARCHIVE / "backup-20260109T000000Z"
        d.mkdir(exist_ok=True)
        dg.prune_archive(False, now=now)
        assert d.exists()
        # 波8分片A P0-2：48h内套不删（即使非最近3套）
        from datetime import datetime, timezone
        young_ts = datetime.fromtimestamp(now - 3600, timezone.utc) \
            .strftime("%Y%m%dT%H%M%SZ")
        for i in range(5):
            yd = dg.ARCHIVE / f"backup-{young_ts}-{i:08d}"
            yd.mkdir(exist_ok=True)
            (yd / "x.gz").write_bytes(gzip.compress(b"z\n"))
            (yd / "manifest.json").write_text(json.dumps(
                {"schema": "backup-manifest/v1", "complete": True,
                 "count": 1, "files": [{"archive": "x.gz"}]}))
        pr2 = dg.prune_archive(True, now=now)
        kept_young = [d.name for d in dg.ARCHIVE.iterdir()
                      if d.name.startswith(f"backup-{young_ts}")]
        assert len(kept_young) == 5, (kept_young, pr2)
        # 波8分片A P0-2：index 裁尾前头部归档可回读，不静默丢
        idx = dg.ARCHIVE / "index.jsonl"
        idx.write_text("".join(json.dumps({"n": i}) + "\n"
                               for i in range(1200)))
        pr3 = dg.prune_archive(True, now=now)
        assert pr3["index_trimmed"] == 700 and pr3["index_archived"], pr3
        head = gzip.open(dg.ARCHIVE / pr3["index_archived"],
                         "rb").read().decode()
        assert len(head.splitlines()) == 700
        assert json.loads(head.splitlines()[0])["n"] == 0
        tail = idx.read_text().splitlines()
        assert json.loads(tail[0])["n"] == 700, tail[0]
        assert json.loads(tail[-1])["kind"] == "prune-index"
        # 波9 P1 finalize：崩溃窗gz无登记重建封套；登记缺文件incomplete
        sd = dg.ARCHIVE / "backup-20260110T000000Z-cafebabe"
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "a.jsonl.gz").write_bytes(gzip.compress(b"hello\n"))
        fin = dg.finalize_backup_set("20260110T000000Z-cafebabe")
        assert fin["complete"] and fin["rebuilt"] == ["a.jsonl.gz"], fin
        (sd / "manifest.json").write_text(json.dumps(
            {"schema": "backup-manifest/v1", "complete": False,
             "files": [{"file": "gone", "archive":
                        "backup-20260110T000000Z-cafebabe/gone.gz",
                        "bytes": 1, "sha256": "0" * 64}]}))
        fin2 = dg.finalize_backup_set("20260110T000000Z-cafebabe")
        assert not fin2["complete"] and fin2["problems"], fin2
        # 波9独审必改1：损坏manifest不重建洗白、不覆盖现场
        (sd / "manifest.json").write_text("{broken")
        fin3 = dg.finalize_backup_set("20260110T000000Z-cafebabe")
        assert not fin3["complete"] and "损坏" in fin3["problems"][0], fin3
        assert (sd / "manifest.json").read_text() == "{broken"
        # 波9复审：_manifest_add 遇损坏拒写不洗白
        try:
            dg._manifest_add(sd, "20260110T000000Z-cafebabe",
                             {"archive": "x.gz"})
            raise AssertionError("corrupt manifest add not refused")
        except IOError:
            pass
        # 波9复审：prune incomplete超cap明标不删
        for i in range(6):
            d = dg.ARCHIVE / f"backup-2025122{i}T000000Z-inc{i:04d}"
            d.mkdir(parents=True, exist_ok=True)
            (d / "x.gz").write_bytes(gzip.compress(b"z\n"))
        pr4 = dg.prune_archive(True, now=now)
        assert pr4["incomplete_over_cap"], pr4
        assert all((dg.ARCHIVE / n).exists()
                   for n in pr4["backups_kept_incomplete"]), pr4
        # 波9复审：patrol失败轮(残尾skipped)不推进last_apply+报警
        state_before = json.loads((dg.ARCHIVE
                                   / ".governance-state.json")
                                  .read_text())
        (data / "relay-alarms.jsonl").write_text(
            "".join('{"i":%d}\n' % i for i in range(1500))
            + '{"i":9999')  # 残缺尾行
        rf = dg.patrol(force=True, now=now + 99999)
        assert rf["applied"] and not rf["apply_ok"], rf
        assert "rotate-skipped-incomplete-tail" in rf["alarms"], rf
        assert "apply-not-advanced" in rf["alarms"], rf
        state_after = json.loads((dg.ARCHIVE
                                  / ".governance-state.json")
                                 .read_text())
        assert state_after["last_apply_at"] == \
            state_before["last_apply_at"], (state_before, state_after)
    print("test_data_governance PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
