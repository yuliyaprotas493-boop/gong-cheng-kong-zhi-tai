"""execution_loop_selftest_weldledger.py — _selftest 第三十三刀
抽出的焊账本主题簇（外审修复40，施工完成待刑部审）。

自 scripts/execution_loop_selftest.py 的 _selftest 巨函数内逐字
切片（原第563-674行，起于注释「# ---- 焊账本：CAS/独占领取/
未知/暂停/审过晋升」，止于「有审查通过回执才晋升完成」check、
第675行 rustdual 调用之前）：焊账本 CAS 版本递增+指纹存在/CAS
冲突拒绝覆盖、独占领取重复触发不双派、领取凭据校验+心跳续租、
领取过期回收+旧 token 失效、未知不重派 claim/update/prepare
全拦、未知经裁定才迁移+留痕、暂停项目繁体空格变体不领取、
Rust claim-check 单判定正常领取/拒绝重复领取/拒绝暂停变体/
拒绝未知账本不变、Rust 二进制缺失 fail-closed 明标回滚、
CLAIM_RUST_CHECK=0 回滚拒绝明标降级/纯 Python 明标
disabled/degraded、审过才算完成无回执裁定拒绝、有审查通过
回执才晋升完成，共17条 check。函数体除统一去4空格缩进（原8
空格→函数体4空格）外零改写，段末一行 return pass_receipt 为
回填行（不属原段）；切片脚本留档 frontend-20261218/
外审修复40-切片.py，段 sha 对账见施工报告。原位置只留一行同序
调用并回填 pass_receipt。

泄漏口径（本簇风险面，亲核定版）：段内 Name Store 名18个（含
推导式/生成器变量 k/t/v 自有作用域者），段后首个事件仅
pass_receipt 为 Load（rustdual 调用传参），为真泄漏，故本函数
以返回值回填 pass_receipt、原位置一行赋值接回；err 段后先写
后读（legacy 段首写），其余16名段后零引用。共享账本 ledger
夹具同序调用保状态演进与拆前逐字一致（WELD-TEST-* 条目终态
与 pass-receipt.json 夹具为后续段既有前提）。段内 Try/finally
恢复 CONSOLE_CORE_BIN/CLAIM_RUST_CHECK 环境变量逐字保留。

参数注入理由（8名）：check/refused/prepare/state_of 必须传
_selftest 原闭包（check 的 ok 状态靠它 nonlocal 累积，
prepare/state_of 捕获 ledger/quota_live/seat_bindings 等夹具），
传同一闭包对象；base/now/td/ledger 是 _selftest 局部量，随参
传入同一对象，段内对8参零重绑。本模块禁止 import
execution_loop_selftest 也禁止 import execution_loop。其余自由名
本模块自行从兄弟模块 import 同一对象：read_ledger
← execution_loop_ledger_read，add_item/adjudicate/claim_item/
heartbeat_claim/release_claim/update_status
← execution_loop_ledger_write，json/os/timedelta 标准库。已知
边界：monkeypatch/重绑 execution_loop_selftest 上的上述 import
名不影响本模块内部引用（函数 __globals__ 指向本模块），日后
打桩须打本模块路径；经参数注入的闭包/对象本身被打桩仍生效。
"""
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from execution_loop_ledger_read import read_ledger  # noqa: E402
from execution_loop_ledger_write import (  # noqa: E402
    add_item, adjudicate, claim_item, heartbeat_claim, release_claim,
    update_status,
)


def run_weldledger_checks(check, refused, base, now, td, ledger,
                          prepare, state_of):
    # ---- 焊账本：CAS/独占领取/未知/暂停/审过晋升
    (td / "evidence.md").write_text("证据", encoding="utf-8")
    v0 = read_ledger(ledger)["meta"]["version"]
    add_item(ledger, {**base, "id": "WELD-TEST-self", "优先级": 99}, now)
    check("焊账本CAS版本递增+指纹存在",
          read_ledger(ledger)["meta"]["version"] == v0 + 1
          and len(read_ledger(ledger)["meta"]["fingerprint"]) == 64)
    err = refused(lambda: claim_item(ledger, "WELD-TEST-self", "路A", now,
                                     expected_version=v0))
    check("焊账本CAS冲突拒绝覆盖", "CAS 冲突" in err)
    c1 = claim_item(ledger, "WELD-TEST-self", "路A", now, lease_seconds=60)
    err = refused(lambda: claim_item(ledger, "WELD-TEST-self", "路B", now))
    check("独占领取重复触发不双派", "不双派" in err)
    err = refused(lambda: heartbeat_claim(ledger, "WELD-TEST-self", "错token", now))
    hb = heartbeat_claim(ledger, "WELD-TEST-self", c1["claim_token"], now)
    check("领取凭据校验+心跳续租", "凭据不符" in err and bool(hb["expires_at"]))
    later = now + timedelta(seconds=61)
    c2 = claim_item(ledger, "WELD-TEST-self", "路B", later, lease_seconds=60)
    err = refused(lambda: heartbeat_claim(ledger, "WELD-TEST-self",
                                          c1["claim_token"], later))
    check("领取过期回收+旧token失效", c2["reclaimed_expired"] and "凭据不符" in err)
    release_claim(ledger, "WELD-TEST-self", c2["claim_token"], later)
    update_status(ledger, "WELD-TEST-self", "未知", later,
                  reason="发送结果未知自测")
    err1 = refused(lambda: claim_item(ledger, "WELD-TEST-self", "路C", later))
    err2 = refused(lambda: update_status(ledger, "WELD-TEST-self", "待派", later))
    rc_u, out_u = prepare("WELD-TEST-self")
    check("未知不重派claim/update/prepare全拦",
          "未知不重派" in err1 and "未知不重派" in err2 and rc_u != 0)
    adjudicate(ledger, "WELD-TEST-self", "待派", later,
               reason="对账确认未发出", evidence=str(td / "evidence.md"))
    check("未知经裁定才迁移+留痕",
          state_of("WELD-TEST-self")["状态"] == "待派"
          and any("adjudicate" in t["action"]
                  for t in state_of("WELD-TEST-self")["迁移留痕"]))
    add_item(ledger, {**base, "id": "WELD-TEST-paused", "优先级": 99,
                      "目标": "種 種 暂停探针"}, now)
    err = refused(lambda: claim_item(ledger, "WELD-TEST-paused", "路A", now))
    check("暂停项目繁体空格变体不领取", "暂停项目不领取" in err)
    # ---- 补位批B：Rust claim-check 单判定（须真二进制）
    add_item(ledger, {**base, "id": "WELD-TEST-rust", "优先级": 99}, now)
    cr = claim_item(ledger, "WELD-TEST-rust", "路A", now, lease_seconds=60)
    check("Rust单判定正常领取rustCheck=ok/engine=rust/非降级",
          cr.get("rustCheck") == "ok" and cr.get("engine") == "rust"
          and cr.get("degraded") is False)
    before = ledger.read_bytes()
    err = refused(lambda: claim_item(ledger, "WELD-TEST-rust", "路B", now))
    check("Rust拒绝重复领取账本不变",
          "Rust claim-check 拒绝" in err and "不双派" in err
          and ledger.read_bytes() == before, f" {err}")
    before = ledger.read_bytes()
    err = refused(lambda: claim_item(ledger, "WELD-TEST-paused", "路A", now))
    check("Rust拒绝暂停变体账本不变",
          "Rust claim-check 拒绝" in err and "暂停项目不领取" in err
          and ledger.read_bytes() == before, f" {err}")
    add_item(ledger, {**base, "id": "WELD-TEST-rust-unknown",
                      "优先级": 99}, now)
    update_status(ledger, "WELD-TEST-rust-unknown", "未知", now,
                  reason="Rust未知拒绝自测")
    before = ledger.read_bytes()
    err = refused(lambda: claim_item(
        ledger, "WELD-TEST-rust-unknown", "路A", now))
    check("Rust拒绝未知账本不变",
          "Rust claim-check 拒绝" in err and "未知不重派" in err
          and ledger.read_bytes() == before, f" {err}")
    add_item(ledger, {**base, "id": "WELD-TEST-rust-missing",
                      "优先级": 99}, now)
    saved_env = {k: os.environ.get(k) for k in
                 ("CONSOLE_CORE_BIN", "CLAIM_RUST_CHECK")}
    try:
        os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
        os.environ.pop("CLAIM_RUST_CHECK", None)
        before = ledger.read_bytes()
        err = refused(lambda: claim_item(
            ledger, "WELD-TEST-rust-missing", "路A", now))
        check("Rust二进制缺失fail-closed账本不变明标回滚",
              "fail-closed" in err and "CLAIM_RUST_CHECK=0" in err
              and ledger.read_bytes() == before, f" {err}")
        os.environ["CLAIM_RUST_CHECK"] = "0"
        before = ledger.read_bytes()
        err = refused(lambda: claim_item(
            ledger, "WELD-TEST-paused", "路A", now))
        check("CLAIM_RUST_CHECK=0回滚拒绝明标降级账本不变",
              "暂停项目不领取" in err and "降级运行非等价" in err
              and ledger.read_bytes() == before, f" {err}")
        cd = claim_item(ledger, "WELD-TEST-rust-missing", "路A", now,
                        lease_seconds=60)
        check("CLAIM_RUST_CHECK=0回滚纯Python明标disabled/degraded",
              cd.get("rustCheck") == "disabled"
              and cd.get("engine") == "python"
              and cd.get("degraded") is True
              and "降级运行非等价" in cd.get("note", ""))
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    err = refused(lambda: adjudicate(
        ledger, "WELD-TEST-self", "完成", later, reason="无回执探针",
        evidence=str(td / "evidence.md")))
    check("审过才算完成无回执裁定拒绝", "审查回执" in err
          and state_of("WELD-TEST-self")["状态"] == "待派")
    pass_receipt = td / "pass-receipt.json"
    pass_receipt.write_text(json.dumps(
        {"schema": "console-receipt/v1", "result": "pass: 通过"},
        ensure_ascii=False), encoding="utf-8")
    adjudicate(ledger, "WELD-TEST-self", "完成", later,
               reason="证据+独审通过", evidence=str(td / "evidence.md"),
               review_receipt=str(pass_receipt))
    check("有审查通过回执才晋升完成",
          state_of("WELD-TEST-self")["状态"] == "完成")
    return pass_receipt
