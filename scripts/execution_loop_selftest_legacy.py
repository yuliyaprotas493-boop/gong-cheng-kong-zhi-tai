"""execution_loop_selftest_legacy.py — _selftest 第三十四刀
抽出的 legacy 主题簇（外审修复41，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第566-620行，起于注释「# ---- 焊账本刑部审条件2：
删/缺指纹不绕过 + adopt-legacy 显式采纳」，止于「空旧账本
缺指纹放行不误拦」check、第621行 stable13 调用之前）：非空
旧账本缺指纹拒绝+备份留证、adopt-legacy 无 reason 拒绝后
显式采纳焊指纹+审计留痕、已焊账本 adopt 拒绝不洗白、删
指纹手改探针 claim 拒绝不重焊、空旧账本缺指纹放行不误拦，
共5条执行 check（文本7处，try/except 两分支同名）。函数体除
统一去4空格缩进（原8空格→函数体4空格）外零改写，无回填行；
切片脚本留档 frontend-20261218/外审修复41-切片.py，段 sha
对账见施工报告。原位置只留一行同序调用。

泄漏口径（本簇风险面，亲核定版）：段内 Name Store 名9个
（adopted/audit_text/e/empty_legacy/err/legacy/legacy_before/
legacy_dir/raw，e 为 except 绑定名），段后首个事件 e 为
except Store、raw 为 Store，均先写后读，其余7名段后零引用；
真泄漏为空、回填面恰为0值，故本函数无返回值、原位置一行
裸调用。段只动 td/legacy 独立夹具账本、不动共享 ledger，
同序调用保状态演进与拆前逐字一致。段内 Try 2处（缺指纹/
删指纹拒绝探针）逐字保留。

参数注入理由（4名）：check/refused 必须传 _selftest 原闭包
（check 的 ok 状态靠它 nonlocal 累积），传同一闭包对象；
now/td 是 _selftest 局部量，随参传入同一对象，段内对4参零
重绑。本模块禁止 import execution_loop_selftest 也禁止
import execution_loop。其余自由名本模块自行从兄弟模块
import 同一对象：read_ledger ← execution_loop_ledger_read，
adopt_legacy_ledger/claim_item ← execution_loop_ledger_write，
LedgerCorrupt ← execution_loop_pure_facts，json 标准库。已知
边界：monkeypatch/重绑 execution_loop_selftest 上的上述
import 名不影响本模块内部引用（函数 __globals__ 指向本
模块），日后打桩须打本模块路径；经参数注入的闭包/对象本身
被打桩仍生效。
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    adopt_legacy_ledger, claim_item,
)
from execution_loop_pure_facts import LedgerCorrupt  # noqa: E402


def run_legacy_checks(check, refused, now, td):
    # ---- 焊账本刑部审条件2：删/缺指纹不绕过 + adopt-legacy 显式采纳
    legacy_dir = td / "legacy"
    legacy_dir.mkdir()
    legacy = legacy_dir / "commitments.json"
    legacy.write_text(json.dumps(
        {"schema": "console-commitments/v1",
         "meta": {"daily_spawn": {}},
         "commitments": [{"id": "OLD-1", "状态": "待派",
                          "目标": "旧账本条目"}]},
        ensure_ascii=False), encoding="utf-8")
    legacy_before = legacy.read_bytes()
    try:
        read_ledger(legacy)
        check("返工条件2非空账本缺指纹拒绝+备份留证", False)
    except LedgerCorrupt as e:
        check("返工条件2非空账本缺指纹拒绝+备份留证",
              "缺 meta.fingerprint" in str(e)
              and "adopt-legacy" in str(e)
              and legacy.read_bytes() == legacy_before
              and len(list(legacy_dir.glob(
                  "commitments.json.corrupt-*"))) >= 1)
    err = refused(lambda: adopt_legacy_ledger(legacy, now, reason=""))
    adopted = adopt_legacy_ledger(legacy, now,
                                  reason="自测显式采纳旧账本")
    audit_text = (legacy_dir / "commitments-audit.jsonl").read_text(
        encoding="utf-8")
    check("返工条件2adopt-legacy显式采纳焊指纹+审计留痕",
          "须 --reason" in err and adopted["adopted"]
          and len(read_ledger(legacy)["meta"]["fingerprint"]) == 64
          and read_ledger(legacy)["meta"]["adopted_legacy"]["reason"]
          == "自测显式采纳旧账本"
          and "adopt-legacy" in audit_text
          and "自测显式采纳旧账本" in audit_text)
    err = refused(lambda: adopt_legacy_ledger(
        legacy, now, reason="重复采纳探针"))
    check("返工条件2已焊账本adopt拒绝不洗白", "无需采纳" in err)
    raw = json.loads(legacy.read_text(encoding="utf-8"))
    raw["commitments"][0]["状态"] = "完成"
    del raw["meta"]["fingerprint"]
    legacy.write_text(json.dumps(raw, ensure_ascii=False),
                      encoding="utf-8")
    legacy_before = legacy.read_bytes()
    try:
        claim_item(legacy, "OLD-1", "路A", now)
        check("返工条件2删指纹手改探针claim拒绝不重焊", False)
    except LedgerCorrupt as e:
        check("返工条件2删指纹手改探针claim拒绝不重焊",
              "缺 meta.fingerprint" in str(e)
              and legacy.read_bytes() == legacy_before)
    empty_legacy = legacy_dir / "empty.json"
    empty_legacy.write_text(json.dumps(
        {"schema": "console-commitments/v1", "meta": {},
         "commitments": []}), encoding="utf-8")
    check("返工条件2空旧账本缺指纹放行不误拦",
          read_ledger(empty_legacy)["commitments"] == [])
