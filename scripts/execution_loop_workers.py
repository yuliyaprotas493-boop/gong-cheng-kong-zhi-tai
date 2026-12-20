"""execution_loop_workers.py — execution_loop.py 第十刀抽出的 workers 登记表读取/在跑判定簇（外审修复17）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_workers.py 先锁定现行为）：
HEARTBEAT_TTL_SEC 心跳 TTL 常量、load_workers 登记表读取、
worker_state 单路状态判定、ledger_running_worker_ids 有账在跑
计数口径、unledgered_running_warning 无账在跑明标文案。依赖
execution_loop_helpers（parse_time/is_paused）、
execution_loop_quota（worker_ids_of）与 stdlib，均为已切模块；
不读原文件可变全局、无账本写路径（只读传入 doc dict 与登记表
文件）。execution_loop import re-export 全部 5 名，原入口与外部
import 路径不变（succession_probe/idle_refill_shadow 经
el.<名> 读用）。本模块不反向 import execution_loop，无循环
导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响
本模块内部互调（函数 __globals__ 指向本模块，如
ledger_running_worker_ids 调 worker_state）与默认参数绑定
（worker_state/ledger_running_worker_ids 的 ttl_sec 默认值在
本模块定义时绑 HEARTBEAT_TTL_SEC=600，改
execution_loop.HEARTBEAT_TTL_SEC 不更新默认值、也不更新本模块
常量；全仓 grep 零此类打桩/重绑点，同前九刀口径）。日后打桩
须打本模块路径并断言补丁生效。
"""
import json
from pathlib import Path

from execution_loop_helpers import is_paused, parse_time
from execution_loop_quota import worker_ids_of

HEARTBEAT_TTL_SEC = 600  # 与 workers.py/collector 10 分钟口径一致


def load_workers(path):
    path = Path(path)
    if not path.exists():
        return None, f"登记表不存在：{path}"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc.get("workers"), list):
            raise ValueError("缺 workers 列表")
        return doc["workers"], ""
    except Exception as e:
        return None, f"登记表读不了（{e}）：{path}，不假装无人登记"


def worker_state(w, now, ttl_sec=HEARTBEAT_TTL_SEC):
    if w.get("finishedAt"):
        return "finished"
    hb = parse_time(w.get("heartbeatAt") or w.get("startedAt"))
    if hb is None:
        return "expired"
    return "running" if (now - hb).total_seconds() <= ttl_sec else "expired"


def ledger_running_worker_ids(doc, workers, now,
                              ttl_sec=HEARTBEAT_TTL_SEC):
    """储备/gap 计入口径（稳定收口10 盲区二）：只认有账在跑——登记
    心跳新鲜（≤ttl）且被账本「在跑」（非暂停）承诺的登记id 对应。
    账本标在跑但无活心跳不算（在跑无心跳不算储备旧口径保留）；
    登记新鲜但账本无在跑对应（无账/状态错位）单独列 unledgered，
    不得压 reserve_needed=false、不得缩小 gap，须补账或收工对账。
    返回 (counted_ids, unledgered_ids)，同 id 重复登记只计一路。"""
    claimed = {wid for item in doc["commitments"]
               if item.get("状态") == "在跑" and not is_paused(item)
               for wid in worker_ids_of(item)}
    counted, unledgered, seen = [], [], set()
    for w in workers or []:
        wid = w.get("id")
        if wid in seen or worker_state(w, now, ttl_sec) != "running":
            continue
        seen.add(wid)
        (counted if wid in claimed else unledgered).append(wid)
    return counted, unledgered


def unledgered_running_warning(unledgered_ids):
    """无账在跑单独明标文案（字段+warning 双明标，不静默）。"""
    if not unledgered_ids:
        return ""
    return (f"无账在跑 {len(unledgered_ids)} 路"
            f"（{'、'.join(str(x) for x in unledgered_ids)}）"
            "不计入储备/gap：登记真在跑但账本无在跑承诺对应"
            "（无账，或开路自动入账阻塞待 prepare 未迁在跑），"
            "须补账/prepare 双过迁在跑或收工对账，"
            "不得以无账在跑压 reserve_needed=false")
