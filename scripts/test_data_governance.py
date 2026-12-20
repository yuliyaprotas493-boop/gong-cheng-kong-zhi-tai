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
    print("test_data_governance PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
