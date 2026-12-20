"""execution_loop_completion_hooks.py — execution_loop.py 第十九刀
抽出的迁移收尾副作用簇（外审修复26）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化
测试 scripts/test_execution_loop_completion_hooks.py 先锁定现
行为）：_append_jsonl（JSONL 追加写+fsync）+ _learning_auto_scan
（update_status 完成/封驳返工、adjudicate 裁定完成后自动调
learning_loop scan 生成 pending 草稿，失败留痕报警不阻断迁移）
+ retire_relay_packets（adjudicate 裁定完成后退役 relay-state
未 ack 旧唤醒包投影），共 3 名。按外审修复24/25 已裁定放宽
口径最小放宽选簇：牵子进程/文件写，但不牵账本写/
mutate_ledger、不牵批次门可变全局 _BATCH_GATE_SELFTEST_BYPASS，
依赖仅已切 helpers（fmt_time/_resolved）/pure_facts
（LEARNING_SCAN_TIMEOUT_SEC/_learning_scan_disabled）+ stdlib
（fcntl/json/os/subprocess/sys/Path）+ 路径常量 HERE/REPO/
DEFAULT_LEDGER（本模块与原文件同在 scripts/，按 __file__ 同式
派生、解析值逐字相等；原文件同名常量保留供其余代码用，两处
Path 对象等值不同体），无可变全局读写、无循环导入。副作用
边界明标：账本文件永不改写；写仅 <store>/learning-alarms.jsonl
与 learning-triggers.jsonl 追加（store 由入参/LEARNING_STORE
环境/生产默认 REPO/backend/data/learning 派生，缺省仅生产账本
触发）与入参 ledger_path 同目录 relay-state.json 投影退役
（relay.lock 锁+原子替换）；子进程仅 sys.executable
HERE/learning_loop.py scan，cwd=REPO。批次门簇本刀仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，
整簇搬走必漂移，留专项；adopt_legacy_ledger/mutate_ledger
等直写账本核心不切。
execution_loop import re-export 全部原名，原入口与外部 import
路径不变（update_status/adjudicate 内部调用仍经
execution_loop 命名空间解析）。本模块不反向 import
execution_loop，import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字、
依赖名（fmt_time/_resolved/_learning_scan_disabled）或路径
常量（HERE/REPO/DEFAULT_LEDGER）不会影响本模块内部互调
（均走本模块命名空间）；全仓 grep 零此类打桩/重绑点（外部
引用仅原文件内部两处调用，同前十八刀口径）。日后打桩须打
本模块路径并断言补丁生效。
"""
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

from execution_loop_helpers import _resolved, fmt_time
from execution_loop_pure_facts import (
    LEARNING_SCAN_TIMEOUT_SEC, _learning_scan_disabled,
)

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"


def _append_jsonl(path, row):
    # 持 <文件>.gov-lock 哨兵锁与 data_governance 轮转互斥, 锁内开文件
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".gov-lock", "a+") as lock_f:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())


def _learning_auto_scan(ledger_path, cid, to, now, trigger=None,
                        store=None, flag_off=False):
    """收尾后触发 scan；永不抛错（失败留痕报警，不阻断已落盘迁移）。"""
    if _learning_scan_disabled(flag_off):
        return {"triggered": False, "disabled": True,
                "note": "学习扫描开关已关（--no-learning-scan/"
                        "LEARNING_AUTO_SCAN=0），未生成草稿"}
    explicit_store = store or os.environ.get("LEARNING_STORE") or None
    is_prod = _resolved(ledger_path) == _resolved(DEFAULT_LEDGER)
    if trigger is None:
        trigger = is_prod or bool(explicit_store)
    if not trigger:
        return {"triggered": False,
                "note": "非生产账本且未显式给 --learning-store，"
                        "不灌生产候选区（自测/演练隔离）"}
    store_path = (Path(explicit_store).expanduser() if explicit_store
                  else REPO / "backend" / "data" / "learning")
    source = f"execution:{cid}→{to}"
    cmd = [sys.executable, str(HERE / "learning_loop.py")]
    if explicit_store:
        cmd += ["--store", str(store_path)]
    cmd += ["scan", "--author", "learning-scan",
            "--trigger-source", source]
    row = {"at": fmt_time(now), "commitment": cid, "to": to,
           "source": source, "store": str(store_path)}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=LEARNING_SCAN_TIMEOUT_SEC, cwd=str(REPO))
        if p.returncode != 0:
            raise RuntimeError(
                f"learning_loop scan exit {p.returncode}："
                f"{(p.stderr or p.stdout).strip()[:500]}")
        scan = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception as e:  # 失败不阻断迁移，但必须留痕报警不静默
        row.update({"ok": False, "error": f"{type(e).__name__}: {e}"})
        alarm = store_path / "learning-alarms.jsonl"
        try:
            _append_jsonl(alarm, row)
        except OSError:
            alarm = store_path.parent / "learning-alarms.jsonl"
            try:
                _append_jsonl(alarm, row)
            except OSError as e2:
                alarm = None
                row["alarm_write_error"] = str(e2)
        print(f"⚠ 学习扫描自动触发失败（账本迁移已落盘不回滚）：{cid}→{to} "
              f"{row['error']}；报警留痕 {alarm or '写入失败见结果'}，"
              "须人工补跑 learning_loop.py scan", file=sys.stderr)
        return {"triggered": True, "ok": False, "error": row["error"],
                "alarm": str(alarm) if alarm else None,
                "note": "迁移不阻断；草稿未生成，补跑 scan 后指纹去重不重复"}
    row.update({"ok": True,
                "created_pending": scan.get("created_pending", []),
                "duplicates": scan.get("duplicates", []),
                "skipped": scan.get("skipped", []),
                "malformed_receipts": scan.get("malformed_receipts", [])})
    trace = store_path / "learning-triggers.jsonl"
    try:
        _append_jsonl(trace, row)
    except OSError as e:
        trace = None
        row["trace_write_error"] = str(e)
    return {"triggered": True, "ok": True,
            "created_pending": row["created_pending"],
            "duplicates": row["duplicates"],
            "skipped": row["skipped"],
            "malformed_receipts": row["malformed_receipts"],
            "trace": str(trace) if trace else None,
            "note": "只产 pending 草稿，未自动落盘记忆/未自动审；"
                    "独立审后吏部 routine 回填"}


def retire_relay_packets(ledger_path, cid, now):
    """账本裁定完成后退役同目录 relay-state 中该承诺未 ack 旧唤醒包投影
    （机制内 ack 留痕，非手改）；投影文件不存在/损坏只报告不静默。"""
    state_path = Path(ledger_path).expanduser().parent / "relay-state.json"
    if not state_path.exists():
        return {"retired": 0, "note": "无 relay-state 投影"}
    lock_path = state_path.parent / "relay.lock"
    try:
        with open(lock_path, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            doc = json.loads(state_path.read_text(encoding="utf-8"))
            packets = doc.get("packets") if isinstance(doc, dict) else None
            if not isinstance(packets, dict):
                return {"retired": 0, "note": "relay-state 结构不对，未退役，待人工核"}
            n = 0
            for pkt in packets.values():
                if isinstance(pkt, dict) and pkt.get("commitment_id") == cid \
                        and not pkt.get("acked_at"):
                    pkt["acked_at"] = fmt_time(now)
                    pkt["acked_by"] = "execution_loop adjudicate 账本裁定关闭退役投影"
                    n += 1
            if n:
                tmp = state_path.with_name(state_path.name + ".tmp")
                tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                               encoding="utf-8")
                os.replace(tmp, state_path)
            return {"retired": n, "note": f"退役旧唤醒包投影 {n} 个"}
    except Exception as e:
        return {"retired": 0, "note": f"relay-state 退役失败（{e}），投影不一致将由 reconcile 报警"}
