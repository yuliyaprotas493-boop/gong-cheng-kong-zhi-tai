#!/usr/bin/env python3
"""auto_backlog 上限探针（cap_probe）唯一口径辅助模块。"""
import argparse


def nonneg_int(v):
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{v!r} 不是整数")
    if n < 0:
        raise argparse.ArgumentTypeError(f"{v} 须 >=0")
    return n


def validate_caps(cap_auto=None, cap_bad_receipts=None):
    for name, val in (("cap_auto", cap_auto),
                      ("cap_bad_receipts", cap_bad_receipts)):
        if val is not None and (
                isinstance(val, bool) or not isinstance(val, int) or val < 0):
            raise ValueError(f"--{name.replace('_', '-')} 须 >=0 整数")


def build_cap_probe(auto_blocked, bad_receipt_files,
                    cap_auto=None, cap_bad_receipts=None):
    exceeded = []
    if cap_auto is not None and auto_blocked > cap_auto:
        exceeded.append("auto_blocked")
    if cap_bad_receipts is not None and bad_receipt_files > cap_bad_receipts:
        exceeded.append("bad_receipt_files")
    return {
        "cap_auto": cap_auto,
        "cap_bad_receipts": cap_bad_receipts,
        "auto_blocked": auto_blocked,
        "bad_receipt_files": bad_receipt_files,
        "exceeded": exceeded,
        "ok": not exceeded,
    }


def format_triage_lines(r):
    lines = [
        f"{r['at']} 账本{r['commitments']}条/v{r['ledger_version']} "
        f"AUTO阻塞{r['auto_blocked']}（finished待处置"
        f"{r['pending_finished']}、running{r['counts']['running']}）"
    ]
    for k, v in r["counts"].items():
        lines.append(f"  {k}: {v}")
    lines.append(f"  巡检已到期: {len(r['inspect_overdue'])}；"
                 f"坏回执文件: {r['bad_receipt_files']}")
    for lane in r["batch_plan"]:
        warn = " ⚠批内<下限净增警告" if lane.get("net_positive_warning") else ""
        lines.append(f"  排批[{lane['lane']}] 关{lane['closes']} "
                     f"新开路{lane['new_lanes']}{warn}: {', '.join(lane['ids'])}")
    mism = [(e["id"], m) for v in r["categories"].values() for e in v
            for m in e.get("binding_mismatch") or []]
    for cid, m in mism:
        lines.append(f"  绑定不符 {cid} {m['file']}: {'; '.join(m['errors'])}")
    lines.append("  " + r["net_note"])
    return lines
