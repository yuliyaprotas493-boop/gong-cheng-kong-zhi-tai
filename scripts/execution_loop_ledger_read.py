"""execution_loop_ledger_read.py — execution_loop.py 第十七刀
抽出的账本读簇（外审修复24）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_ledger_read.py 先锁定现行为）：
_load_ledger（载入+形状/指纹校验，损坏抛 LedgerCorrupt 并写
.corrupt-* 备份副本）+ read_ledger（共享锁读入口），共 2 名。
纯干净簇已抽尽（余孤立常量/哨兵例外散落、净减近零），本刀按
口径放宽选牵文件读但不牵账本写/mutate_ledger 的最小簇：依赖仅
已切 pure_facts（LedgerCorrupt/empty_ledger/_ledger_fingerprint）
+ stdlib（json/time/fcntl/Path），无可变全局读写、原账本文件永
不改写（文件副作用仅损坏备份副本与 .lock 锁文件创建，锁/备份
路径全由入参 path 派生、不依赖模块级全局）、无循环导入。批次门
簇本刀仍避开：_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处
global 重绑，整簇搬走必漂移，留专项；adopt_legacy_ledger/
mutate_ledger 等牵账本写、reconcile/refill_plan 牵批次门或账本
读+写混合，均不选。
execution_loop import re-export 全部原名，原入口与外部 import
路径不变（mutate_ledger/reconcile 等内部调用仍经 execution_loop
命名空间解析 _load_ledger/read_ledger）。本模块不反向 import
execution_loop，import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响
本模块内部互调（read_ledger 调 _load_ledger、_load_ledger 调
empty_ledger/_ledger_fingerprint/LedgerCorrupt 均走本模块命名
空间）；全仓 grep 零此类打桩/重绑点（外部引用仅
compass_fingerprint/idle_refill_shadow/test_queue_reserve 经
execution_loop import 与原文件内部调用，同前十六刀口径）。日后
打桩须打本模块路径并断言补丁生效。
"""
import fcntl
import json
import time
from pathlib import Path

from execution_loop_pure_facts import (
    LedgerCorrupt, _ledger_fingerprint, empty_ledger,
)


def _load_ledger(path):
    if not path.exists():
        return empty_ledger()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("commitments"), list):
            raise ValueError("账本形状不对（缺 commitments 列表）")
        if not isinstance(doc.get("meta", {}), dict):
            raise ValueError("账本形状不对（meta 不是对象）")
        if "batches" in doc and not isinstance(doc.get("batches"), list):
            raise ValueError("账本形状不对（batches 不是列表）")
        if "compass_baseline" in doc \
                and not isinstance(doc.get("compass_baseline"), dict):
            raise ValueError("账本形状不对（compass_baseline 不是对象）")
        doc.setdefault("meta", {}).setdefault("daily_spawn", {})
        doc["meta"].setdefault("version", 0)
        try:
            version = int(doc["meta"].get("version", 0))
        except (TypeError, ValueError):
            raise ValueError("账本 meta.version 不是整数，拒绝运行待人工对账")
        fp = doc["meta"].get("fingerprint")
        nonempty = bool(doc["commitments"]) or version > 0 \
            or bool(doc["meta"].get("daily_spawn")) \
            or bool(doc.get("batches")) or bool(doc.get("compass_baseline"))
        if nonempty and not (isinstance(fp, str) and fp.strip()):
            # 焊账本刑部审条件2：删 fingerprint 不能绕过手改检出静默重焊。
            raise ValueError(
                "非空账本缺 meta.fingerprint：疑似删指纹绕过手改检出，"
                "拒绝运行、不静默重焊；真旧账本须走 adopt-legacy 显式采纳"
                "（必填理由+审计留痕），人工核对后再采纳")
        if fp and fp != _ledger_fingerprint(doc):
            raise ValueError(
                "账本指纹不符：commitments.json 被绕过机制改动（手改/投影回写），"
                "唯一真相被污染，拒绝运行待人工对账裁定")
        return doc
    except Exception as e:
        bak = path.with_name(path.name + ".corrupt-" +
                             time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        try:
            bak.write_bytes(path.read_bytes())
            where = str(bak)
        except OSError:
            where = "(备份失败)"
        raise LedgerCorrupt(
            f"承诺账本损坏（{e}）：原文件已备份留证到 {where}，拒绝运行、"
            f"不静默覆盖；人工修复 {path} 后再跑")


def read_ledger(path):
    path = Path(path)
    if not path.exists():
        return empty_ledger()
    lock_path = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        return _load_ledger(path)
