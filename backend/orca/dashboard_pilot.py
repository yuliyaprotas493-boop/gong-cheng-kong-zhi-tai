#!/usr/bin/env python3
"""dashboard_pilot.py — supply-verify 条件5 真链路试点最小接入点（未接生产）。

链路：dashboard-live.json 唯一写者 refresh 经 write_enveloped 落信封，
读者经 read_with_freshness 验信封/source_ok/新鲜度，断链 write_degraded
保留末次真相、读者拒假 0。

明标：本模块是隔离试点接入点，生产 refresh._dashboard_lane 尚未改走此口，
旧写者未停、生产进程未动；生产切换须部署时把 _dashboard_lane 的
atomic_write_json(DASHBOARD_LIVE, doc) 换成 write_dashboard_live(...) 并
停净旧直写、观察防复活后才算接通。不得宣称已接生产。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atomic_envelope as ae  # noqa: E402

WRITER_ID = "refresh"
FILE_NAME = "dashboard-live.json"


def write_dashboard_live(data_dir: str | Path, payload: dict[str, Any],
                         *, expected_min_seq: int | None = None) -> dict[str, Any]:
    """试点写口：唯一写者 refresh 带信封落盘（seq 单调、ttl 不放大）。"""
    return ae.write_enveloped(
        Path(data_dir) / FILE_NAME, payload, writer_id=WRITER_ID,
        expected_min_seq=expected_min_seq,
    )


def degrade_dashboard_live(data_dir: str | Path, *, reason: str) -> dict[str, Any]:
    """断链写口：保留末次真相标 source_ok=False，绝不写假 0。"""
    return ae.write_degraded(
        Path(data_dir) / FILE_NAME, writer_id=WRITER_ID, reason=reason,
    )


def read_dashboard_live(data_dir: str | Path) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """试点读口：验信封；不新鲜/降级/写者不符时数据置 None，读者拿不到假 0。"""
    doc, status = ae.read_with_freshness(Path(data_dir) / FILE_NAME)
    if not status.get("fresh"):
        return None, status
    return doc, status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="dashboard-live 信封试点（隔离，未接生产）")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--payload-json", help="写入的 JSON 对象字符串；缺省为只读验收")
    ap.add_argument("--degrade", help="断链原因；与 --payload-json 互斥")
    ap.add_argument("--expected-min-seq", type=int, default=None)
    a = ap.parse_args(argv)
    if a.degrade:
        doc = degrade_dashboard_live(a.data_dir, reason=a.degrade)
        print(json.dumps({"wrote": "degraded", "seq": doc["_envelope"]["seq"],
                          "source_ok": False}, ensure_ascii=False))
        return 0
    if a.payload_json:
        doc = write_dashboard_live(a.data_dir, json.loads(a.payload_json),
                                   expected_min_seq=a.expected_min_seq)
        print(json.dumps({"wrote": FILE_NAME, "seq": doc["_envelope"]["seq"],
                          "writer_id": WRITER_ID}, ensure_ascii=False))
        return 0
    doc, status = read_dashboard_live(a.data_dir)
    print(json.dumps({"fresh": status.get("fresh"), "status": status,
                      "has_data": doc is not None}, ensure_ascii=False))
    return 0 if status.get("fresh") else 1


if __name__ == "__main__":
    sys.exit(main())
