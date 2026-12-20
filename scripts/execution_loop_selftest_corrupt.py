"""execution_loop_selftest_corrupt.py — _selftest 第三十五刀
抽出的 corrupt 主题簇（外审修复42，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第573-591行，起于注释「# 手改账本指纹检出」，止于
「损坏账本备份留证不覆盖」check、第592行批次门开关恢复
之前）：手改账本目标字段后 read_ledger 指纹不符拒绝、账本
写坏后 read_ledger 拒绝运行且损坏备份留证不覆盖，共2条
执行 check（调用文本4处、3个不同名，try/except 两分支同名
1对）。函数体除统一去4空格缩进（原8空格→函数体4空格）外
零改写，无回填行；切片脚本留档
frontend-20261218/外审修复42-切片.py，段 sha 对账见施工
报告。原位置只留一行同序裸调用。

泄漏口径（本簇风险面，亲核定版）：段内 Name Store 名2个
（raw/baks），另 e 为 except 绑定名，段后至函数结束三名
零引用；真泄漏为空、回填面恰为0值，故本函数无返回值、
原位置一行裸调用。段动共享 ledger（先手改污染、再写坏
账本）且为 _selftest 内最后主题段，同序调用保状态演进与
拆前逐字一致。段内 Try 2处（手改指纹/损坏账本拒绝探针）
逐字保留。

参数注入理由（3名）：check 必须传 _selftest 原闭包（check
的 ok 状态靠它 nonlocal 累积），传同一闭包对象；ledger/td
是 _selftest 局部量，随参传入同一对象，段内对3参零重绑。
本模块禁止 import execution_loop_selftest 也禁止 import
execution_loop。其余自由名本模块自行从兄弟模块 import 同一
对象：read_ledger ← execution_loop_ledger_read，
LedgerCorrupt ← execution_loop_pure_facts，json 标准库。
已知边界：monkeypatch/重绑 execution_loop_selftest 上的
上述 import 名不影响本模块内部引用（函数 __globals__ 指向
本模块），日后打桩须打本模块路径；经参数注入的闭包/对象
本身被打桩仍生效。
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_pure_facts import LedgerCorrupt  # noqa: E402


def run_corrupt_checks(check, ledger, td):
    # 手改账本指纹检出
    raw = json.loads(ledger.read_text(encoding="utf-8"))
    raw["commitments"][0]["目标"] = "手改污染"
    ledger.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    try:
        read_ledger(ledger)
        check("手改账本指纹检出拒绝", False)
    except LedgerCorrupt as e:
        check("手改账本指纹检出拒绝", "指纹不符" in str(e))
    # ---- 账本损坏
    ledger.write_text("{坏掉的账本", encoding="utf-8")
    try:
        read_ledger(ledger)
        check("损坏账本拒绝运行", False)
    except LedgerCorrupt:
        baks = list(td.glob("commitments.json.corrupt-*"))
        check("损坏账本备份留证不覆盖",
              len(baks) == 1 and "坏掉" in baks[0].read_text(encoding="utf-8")
              and ledger.read_text(encoding="utf-8") == "{坏掉的账本")
