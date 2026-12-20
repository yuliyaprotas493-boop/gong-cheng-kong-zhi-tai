"""execution_loop_pure_facts.py — execution_loop.py 第十六刀
抽出的纯事实簇（外审修复23）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_pure_facts.py 先锁定现行为）：账本形状/
指纹（LedgerCorrupt/empty_ledger/_ledger_fingerprint/
REQUIRED_FIELDS/REQUIRED_NONEMPTY）+ 自动入账席位映射
（AUTO_LEDGER_MARK/_FN_OWNER/_owner_for_fn）+ 技能目录白名单
（DEFAULT_SKILLS_DIR/_skills_dir_allowed）+ 学习扫描开关
（LEARNING_SCAN_TIMEOUT_SEC/_learning_scan_disabled）+ 自测任务
夹具（_good_task），共 13 名。依赖仅已切 helpers（_resolved）+
stdlib（hashlib/json/os/Path），不读可变全局（常量只读、全仓零
重绑）、无账本写、无文件写。批次门簇本刀仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，整簇
搬走必漂移，留专项；reconcile 牵 read_ledger 文件锁/损坏备份写、
其余大函数牵 mutate_ledger 账本写或批次门，均不选。
execution_loop import re-export 全部原名，原入口与外部 import
路径不变。本模块不反向 import execution_loop，无循环导入；
import 时无副作用（DEFAULT_SKILLS_DIR 仅 Path.home() 拼路径，
与原文件同口径）。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响
本模块内部互调（empty_ledger 调 _ledger_fingerprint、_owner_for_fn
读 _FN_OWNER、_skills_dir_allowed 读 DEFAULT_SKILLS_DIR 均走本
模块命名空间）；全仓 grep 零此类打桩/重绑点（外部引用仅
compass_fingerprint/gate-dispatch/relay_loop 经 execution_loop
import 与原文件内部调用，同前十五刀口径）。日后打桩须打本模块
路径并断言补丁生效。
"""
import hashlib
import json
import os
from pathlib import Path

from execution_loop_helpers import _resolved


class LedgerCorrupt(Exception):
    pass

def empty_ledger():
    doc = {"schema": "console-commitments/v1",
           "meta": {"daily_spawn": {}, "version": 0},
           "commitments": [], "batches": []}
    doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
    return doc

def _ledger_fingerprint(doc):
    # 指南落地4：batches 入指纹防手改/删批次洗白。仅当 doc 含 batches
    # 键时入 payload：旧账本无此键按旧口径验指纹兼容载入，首次机制
    # 写入由 mutate_ledger/adopt-legacy 迁移补 batches=[] 后重焊；
    # 已迁移账本删掉 batches 键后按旧口径复算与存指纹不符，载入拒绝。
    # 指南落地13：compass_baseline（罗盘指纹基准）同口径条件入
    # payload——未登记旧账兼容载入（empty_ledger 不预置基准，未登记
    # 明标由派发闸检查12/compass_fingerprint check 拦截）；登记后
    # 手改/删基准复算与存指纹不符，载入拒绝。tasks_live 同公式同步。
    payload = {"version": int((doc.get("meta") or {}).get("version", 0)),
               "daily_spawn": (doc.get("meta") or {}).get("daily_spawn", {}),
               "commitments": doc.get("commitments", [])}
    if "batches" in doc:
        payload["batches"] = doc.get("batches")
    if "compass_baseline" in doc:
        payload["compass_baseline"] = doc.get("compass_baseline")
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()

REQUIRED_FIELDS = ["id", "目标", "授权来源", "根目标及版本", "范围/保留项", "预算",
                   "验收", "负责席", "审查席", "状态", "下一动作", "巡检时间",
                   "证据路径", "创建时间", "更新时间"]

REQUIRED_NONEMPTY = ["id", "目标", "授权来源", "根目标及版本", "范围/保留项",
                     "预算", "验收", "负责席", "审查席", "下一动作", "巡检时间"]

AUTO_LEDGER_MARK = "开路自动入账，待 prepare 双过/独审，勿重复派发"

_FN_OWNER = {"工部": "工部一席", "兵部": "兵部一席", "刑部": "刑部",
             "门下": "门下", "尚书": "尚书", "吏部": "吏部",
             "户部": "户部", "礼部": "礼部", "中书": "中书",
             "太子": "太子", "Muse": "Muse", "监督席": "尚书",
             "监督": "尚书"}

def _owner_for_fn(fn, seat=0):
    fn = str(fn or "").strip()
    try:
        seat = int(seat or 0)
    except (TypeError, ValueError):
        seat = 0
    if fn in ("工部", "兵部") and seat == 2:
        return fn + "二席"
    if fn == "中书" and seat == 2:
        return "中书二席"
    if fn in _FN_OWNER:
        return _FN_OWNER[fn]
    # 复合/未知 fn（如 刑部独立审查）：含刑部按刑部、含门下按门下，
    # 其余原样作负责席（登记信息，不编造席位），审查席另行防自审。
    if "刑部" in fn:
        return "刑部"
    if "门下" in fn:
        return "门下"
    return fn or "未明标部门（开路自动入账默认值，待派活方补正）"

DEFAULT_SKILLS_DIR = Path.home() / "workspace" / "custom-skills"

def _skills_dir_allowed(p, ledger_path=None):
    """技能目录白名单（刑部封驳返工）：生产只认默认
    ~/workspace/custom-skills；临时技能夹具仅当账本本身也在固定
    系统临时根 /tmp 下（自测语境）才放行，生产账本指 /tmp 伪造
    技能拒绝。临时根钉死 /tmp 不认 TMPDIR/TEMP/TMP 环境变量，
    防改环境把任意目录洗成白名单。缺省不传走同一默认。"""
    r = _resolved(p)
    if r == _resolved(DEFAULT_SKILLS_DIR):
        return True
    tmp = Path("/tmp").resolve()
    if not (r == tmp or tmp in r.parents):
        return False
    if ledger_path is None:
        return False
    lr = _resolved(ledger_path)
    return lr == tmp or tmp in lr.parents

LEARNING_SCAN_TIMEOUT_SEC = 30

def _learning_scan_disabled(flag_off):
    if flag_off:
        return True
    return os.environ.get("LEARNING_AUTO_SCAN", "").strip().lower() in (
        "0", "off", "false", "no")

def _good_task(today):
    return f"""# 任务书 — 自测
- 级别：L0

## 目标
交付自测产物并真测，报告落盘。

## 原文输入
用户原话全文在任务原话.md，执行者先回执确认收到全文。

## 边界禁区
- 只动 scripts；禁止 push 仓库。

## 席位通道
- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次
- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期

## 编成
- 施工路1: 工部@MiniMax M4 | 工作区: wt/路1 分支: feat/selftest 产出: out/路1.md
- 审查: 刑部@Kimi K3.1
- 统筹: Muse
- 登记路1: python3 backend/collector/workers.py register --id selftest-route1 --name 工部路1 --fn 工部 --task 自测施工
- 登记审查: python3 backend/collector/workers.py register --id selftest-review --name 刑部审查 --fn 刑部 --task 自测审查

## MiniMax+DeepSeek 大量真派
- MiniMax路1: 编码自测片段 | 产出: out/minimax-1.md
- MiniMax路2: 审查自测逻辑 | 产出: out/minimax-2.md
- DeepSeek路1: 编码自测用例 | 产出: out/deepseek-1.md
- DeepSeek路2: 审查自测结果 | 产出: out/deepseek-2.md

## 验收回执
产物与自测输出落盘，证据路径写回账本。
"""
