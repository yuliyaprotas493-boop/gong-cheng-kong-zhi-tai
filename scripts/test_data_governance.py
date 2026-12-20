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
        workers.append({"id": "live-1", "heartbeatAt": "2026-12-20T13:00:00Z"})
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
        (data / "collector-watch.log").write_bytes(
            b"y" * 1_100_000 + b"\n")
        r4 = dg.patrol(now=1_800_000_000 + 2700)
        assert not r4["applied"] and r4["cooldown_blocked"] and \
            "collector-watch.log" in r4["rotatable_over"] and \
            "collector-watch.log" in r4["alarms"], r4
        with open(data / "relay-alarms.jsonl", "a") as f:
            f.write("".join('{"i":%d}\n' % i for i in range(600)))
        r5 = dg.patrol(now=1_800_000_000 + 1800 + dg.APPLY_COOLDOWN)
        assert r5["applied"] and "collector-watch.log" in \
            r5["rotatable_over"], r5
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
        # backup 拒覆盖同套同文件
        try:
            dg.backup(data / "relay-alarms.jsonl", True,
                      backup_set=r5["backup_set"])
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
            (d / "x.gz").write_bytes(b"z")
        old_day = dg.ARCHIVE / "20251101"
        old_day.mkdir(exist_ok=True)
        (old_day / "relay-alarms.jsonl.20251101T000000Z.gz") \
            .write_bytes(gzip.compress(b"old\n"))
        now = 1_800_000_000  # 2027-01-15 前后，20251101 远超30天
        pr = dg.prune_archive(True, now=now)
        kept = sorted(d.name for d in dg.ARCHIVE.iterdir()
                      if d.name.startswith("backup-"))
        assert len(kept) == 3, kept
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
            (yd / "x.gz").write_bytes(b"z")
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
    print("test_data_governance PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
