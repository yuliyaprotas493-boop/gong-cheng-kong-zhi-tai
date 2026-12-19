#!/usr/bin/env python3
"""organization 判定矩阵: Rust org-check vs Python oracle
（加速Rust13-A，工部施工；GLM 周额度 0% 明标降级零调用）。

背景: backend/collector/organization.py 四件纯判定
(validate_bindings/permits/select_binding/reconcile) 迁 Rust
console-core org-check 单判定, Python 薄壳只提取事实 (保类型 enc
编码 + 额外字段值过滤不入 stdin) 与按 plan 组装, 原判定留
_*_python 作回滚与本矩阵 oracle (不自比)。本矩阵验:
1. 等价: 四件多形状 case 池 (合法/重复/额外键/空白集/跨类型相等/
   不可哈希/不可迭代/子串成员/短路序/未知席位/version 跨类型)
   公共名 (Rust) 与 oracle 结果/异常类型/文案逐字一致;
   validate 返回恒等、reconcile 保留既有字段与原 bindings 对象。
2. 回滚: ORG_RUST_CHECK=0 与 oracle 一致 (纯 Python 降级非等价
   明标, 本档只核与 oracle 一致)。
3. fail-closed: 二进制缺失/假二进制畸形输出/假 ok 造绿 (validate
   非 list 假 true、permits 未知席位/审类自审/无作者假 true、
   reconcile 假 displayName/profileRef、select 假 plan
   EVILPOOL/max 与 blocked/付费池假选) 时 validate/reconcile 抛
   unavailable、permits False、select None, 不回落造绿; 回声
   正确的假 plan 不误伤。语义级假 ok (validate 重复假 true、
   select 真 pool 名假选) 属二进制信任边界, 本矩阵不宣称全拦。
4. capture: 子进程 env 仅 PATH; stdin 无额外字段 marker 值
   (apiKey/档案额外字段/inventory 额外字段过滤) 与畸形形状
   marker (raw 字符串/version dict/seats list/已知席非 dict/
   inventory dict 键名五形状 + 未知席键名/额外键名/非 dict 条目
   自查形状), 且判定结果/异常与 oracle 逐字一致。
5. 畸形 stdin 直连 org-check exit 2 (非 JSON/未知 kind/裸数字)。
--quick 确定性子集; CI 在 cargo build 后跑 --quick; 二进制
缺失/未接通 SKIP 明标非零退出, 不造绿。
编码残余明标: __other_type 值不保真 (生成器/bytes 等非 JSON 域
不入池)、子类与基类不可区分、孤立代理不可往返。
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "collector"))
import organization as org

fails = []
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


def check(label, expected, got):
    if expected != got:
        fails.append(label)
        if len(fails) <= 20:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def norm(fn):
    try:
        return ("ok", fn())
    except Exception as e:
        return ("exc", type(e).__name__, str(e))


def binding(source="one", platform="OpenCode", model="example",
            lo="low", hi="high", **kw):
    return {"sourceId": source, "platform": platform, "model": model,
            "minEffort": lo, "maxEffort": hi, **kw}


def live(b, pool="pool-a", **kw):
    return {**b, "quotaPool": pool, "status": "ready", "paid": False,
            "effortLevels": ["low", "medium", "high"],
            "capabilities": ["tools"], **kw}


def pool_cases():
    """(label, public_fn, oracle_fn) 三元组池; 每次调用深拷贝防污染。"""
    cases = []
    a, b = binding(), binding("two", "Codex", "other", "medium", "high")
    # ---- validate_bindings ----
    validate_inputs = [
        [], [a], [a, b], [a, a], [binding("one", model="x"), a],
        [{**a, "api" + "Key": MARKER}], [{k: v for k, v in a.items() if k != "model"}],
        [binding(source="")], [binding(source="  ")], [binding(source="\x1c\x85")],
        [binding(source=" x ")], [binding(lo="")], [binding(hi=None)],
        [binding(source=1)], [binding(source=True)], [binding(source=1.0)],
        [binding(source=["one"])], [binding(source={"x": 1})],
        ["nope"], [None], [42], [(1, 2)], [{1: "x", **a}],
        None, {}, (a,), "bindings", 42, True, {("x",)},
        [binding(source="源"), binding("源")],
        [binding(lo="high", hi="low")],  # validate 不查 lo<=hi
    ]
    for i, inp in enumerate(validate_inputs):
        cases.append((f"validate[{i}]",
                      lambda inp=inp: org.validate_bindings(copy.deepcopy(inp)),
                      lambda inp=inp: org._validate_bindings_python(copy.deepcopy(inp))))
    # ---- permits ----
    actions = ["strategy", "review", "reject", "verify", "compliance",
               "dispatch", "implement", "unknown", "", None, 1, ["review"]]
    authors = [None, "gong.1", "", 0, []]
    for sid in list(org.SEATS) + ["fake", "", None, 1, True, ["menxia.1"], {"x": 1}]:
        for action in actions:
            for author in authors:
                if isinstance(sid, str) and sid in org.SEATS and author not in (None, "gong.1", sid):
                    continue
                cases.append((f"permits[{sid!r},{action!r},{author!r}]",
                              lambda s=sid, act=action, au=author:
                                  org.permits(copy.deepcopy(s), copy.deepcopy(act),
                                              author_seat=copy.deepcopy(au)),
                              lambda s=sid, act=action, au=author:
                                  org._permits_python(copy.deepcopy(s), copy.deepcopy(act),
                                                      author_seat=copy.deepcopy(au))))
    for sid in org.SEATS:  # 自审必假逐席
        cases.append((f"permits-self[{sid}]",
                      lambda s=sid: org.permits(s, "review", author_seat=s),
                      lambda s=sid: org._permits_python(s, "review", author_seat=s)))
    # ---- select_binding ----
    inventories = [
        [], [live(a)], [live(a), live(b, "pool-b")], [live(a), live(a)],
        [live(a, status="unknown")], [live(a, status=None)],
        [live(a, paid=True)], [live(a, paid=1)], [live(a, paid=0)],
        [live(a, paid=1.0)], [live(a, paid="yes")], [live(a, paid=None)],
        [live(a, quotaPool="")], [live(a, quotaPool="  ")],
        [live(a, quotaPool=None)], [live(a, quotaPool=7)],
        [live(a, effortLevels=["medium"])],
        [live(a, effortLevels=["low", "low", "high"])],
        [live(a, effortLevels="low")], [live(a, effortLevels=None)],
        [live(a, effortLevels=["low", 1, "high"])],
        [live(a, capabilities=[])], [live(a, capabilities=None)],
        [live(a, capabilities="tools")], [live(a, capabilities={"tools": 1})],
        [live(a, capabilities=[["tools"]])],
        [{k: v for k, v in live(a).items() if k != "status"}],
        [{k: v for k, v in live(a).items() if k != "paid"}],
        ["nope"], [None], [42], "inventory", {"one": live(a)},
        {1: live(a)}, {(1, 2): live(a)}, 42, None,
        (live(a),), {("x",)},
        [live(binding("one", lo="high", hi="low"))],
    ]
    select_opts = [
        {}, {"blocked_pools": {"pool-a"}}, {"blocked_pools": ["pool-a"]},
        {"blocked_pools": "pool-a"}, {"blocked_pools": "pool"},
        {"blocked_pools": {"pool-a": 1}}, {"blocked_pools": 42},
        {"blocked_pools": None}, {"required": {"tools"}},
        {"required": {"vision"}}, {"required": ["tools", "vision"]},
        {"required": "tools"}, {"required": 42}, {"required": [["tools"]]},
        {"allow_paid": True}, {"allow_paid": 1}, {"allow_paid": "yes"},
        {"blocked_pools": {"pool-a"}, "required": {"tools"}},
    ]
    for i, inv in enumerate(inventories):
        for j, opts in enumerate(select_opts):
            if (i + j) % 3 and not QUICK:
                pass  # 全量跑满交叉
            cases.append((f"select[{i},{j}]",
                          lambda inv=inv, opts=opts: org.select_binding(
                              copy.deepcopy([a, b]), copy.deepcopy(inv),
                              **copy.deepcopy(opts)),
                          lambda inv=inv, opts=opts: org._select_binding_python(
                              copy.deepcopy([a, b]), copy.deepcopy(inv),
                              **copy.deepcopy(opts))))
    for i, binds in enumerate([[binding(lo="high", hi="low")], [a, a], "x", []]):
        cases.append((f"select-bindings[{i}]",
                      lambda binds=binds: org.select_binding(
                          copy.deepcopy(binds), [live(a)]),
                      lambda binds=binds: org._select_binding_python(
                          copy.deepcopy(binds), [live(a)])))
    # 短路序: status 不合格时 blocked 不可迭代不抛; status 合格才抛
    cases.append(("select-shortcircuit-status",
                  lambda: org.select_binding([a], [live(a, status="unknown")],
                                             blocked_pools=42),
                  lambda: org._select_binding_python([a], [live(a, status="unknown")],
                                                     blocked_pools=42)))
    cases.append(("select-shortcircuit-blocked",
                  lambda: org.select_binding([a], [live(a)], blocked_pools=42),
                  lambda: org._select_binding_python([a], [live(a)], blocked_pools=42)))
    # ---- reconcile ----
    raws = [
        {"version": 1, "seats": {}},
        {"version": True, "seats": {}},
        {"version": 1.0, "seats": {}},
        {"version": 2, "seats": {}},
        {"version": "1", "seats": {}},
        {"version": {"k": 1}, "seats": {}},
        {"version": [1], "seats": {}},
        {"seats": {}}, {"version": 1}, {"version": 1, "seats": []},
        {"version": 1, "seats": "seats"},
        {"version": 1, "seats": {"old-group": {}}},
        {"version": 1, "seats": {1: {}}},
        {"version": 1, "seats": {"menxia.1": "nope"}},
        {"version": 1, "seats": {"menxia.1": None}},
        {"version": 1, "seats": {"menxia.1": {"displayName": ""}}},
        {"version": 1, "seats": {"menxia.1": {"displayName": "  "}}},
        {"version": 1, "seats": {"menxia.1": {"profileRef": 7}}},
        {"version": 1, "seats": {"menxia.1": {"bindings": [a, a]}}},
        {"version": 1, "seats": {"menxia.1": {"bindings": "x"}}},
        {"version": 1, "seats": {"menxia.1": {
            "role": "old", "actions": ["implement"],
            "profileRef": "existing-profile", "displayName": "审查员",
            "bindings": [a], "extraField": MARKER}},
         "extraTop": "keep-me"},
        {"version": 1, "seats": {sid: {"bindings": [a]} for sid in org.SEATS}},
        None, [], "raw", 42,
    ]
    for i, raw in enumerate(raws):
        cases.append((f"reconcile[{i}]",
                      lambda raw=raw: org.reconcile(copy.deepcopy(raw)),
                      lambda raw=raw: org._reconcile_python(copy.deepcopy(raw))))
    return cases


def with_env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    return old


def restore_env(old):
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP org 矩阵: 二进制缺失 {BIN} (先 cargo build --release)")
        return 1
    probe = subprocess.run([str(BIN), "org-check", "--stdin"],
                           input='{"cases":[{"kind":"permits","seat":"menxia.1",'
                                 '"action":"review","author":"gong.1"}]}',
                           capture_output=True, text=True)
    if probe.returncode != 0 or '"value":true' not in probe.stdout:
        print(f"SKIP org 矩阵: org-check 未接通 rc={probe.returncode} {probe.stdout[:200]}")
        return 1
    cases = pool_cases()
    if QUICK:
        cases = cases[::7]
    total = 0
    for label, public, oracle in cases:
        total += 1
        check(label, norm(oracle), norm(public))
    # validate 恒等 + reconcile 保留原 bindings 对象
    binds = [binding()]
    check("validate-identity", True, org.validate_bindings(binds) is binds)
    raw = {"version": 1, "seats": {"menxia.1": {"bindings": binds,
                                                "extraField": "keep"}}}
    out = org.reconcile(raw)
    check("reconcile-bindings-identity", True,
          out["seats"]["menxia.1"]["bindings"] is binds)
    check("reconcile-extra-kept", "keep", out["seats"]["menxia.1"]["extraField"])
    # 回滚档抽样与 oracle 一致
    old = with_env(ORG_RUST_CHECK="0")
    try:
        for label, public, oracle in cases[::max(1, len(cases) // 60)]:
            total += 1
            check("rollback:" + label, norm(oracle), norm(public))
    finally:
        restore_env(old)
    # fail-closed: 二进制缺失
    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core")
    try:
        total += 4
        check("missing-validate", "exc",
              norm(lambda: org.validate_bindings([binding()]))[0])
        check("missing-validate-msg", True,
              "unavailable" in norm(lambda: org.validate_bindings([binding()]))[2])
        check("missing-permits", False, org.permits("shangshu.1", "dispatch"))
        check("missing-select", None,
              org.select_binding([binding()], [live(binding())]))
        check("missing-reconcile", "exc",
              norm(lambda: org.reconcile({"version": 1, "seats": {}}))[0])
    finally:
        restore_env(old)
    # fail-closed: 假二进制 (畸形输出 / 假 ok 造绿)
    with tempfile.TemporaryDirectory() as d:
        fake = Path(d) / "console-core"
        for name, body in [
            ("garbage", "echo not-json"),
            ("fake-ok", "cat >/dev/null; echo '{\"ok\":true,\"results\":"
                        "[{\"status\":\"ok\",\"value\":true}]}'"),
            ("fake-plan", "cat >/dev/null; echo '{\"ok\":true,\"results\":"
                          "[{\"status\":\"ok\",\"value\":{\"index\":0,"
                          "\"quotaPool\":\"pool-a\",\"allowedEfforts\":[\"low\"]}}]}'"),
        ]:
            fake.write_text(f"#!/bin/sh\n{body}\n")
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake))
            try:
                total += 4
                # validate 非 list 必抛类别: 假 true 不放行
                check(f"{name}-validate-nonlist", "exc",
                      norm(lambda: org.validate_bindings("x"))[0])
                # permits 未知席位必假类别: 假 true 不放行
                check(f"{name}-permits-unknown", False,
                      org.permits("fake", "dispatch"))
                if name == "fake-plan":
                    # select 假 plan 形状合法属二进制信任边界: 只核
                    # bindings 非 list 时 guard 拒绝 (index 越界类别)
                    check(f"{name}-select-nonlist", None,
                          org.select_binding("x", []))
                else:
                    check(f"{name}-select", None,
                          org.select_binding([binding()], [live(binding())]))
                check(f"{name}-reconcile", "exc",
                      norm(lambda: org.reconcile({"version": 1, "seats": {}}))[0])
            finally:
                restore_env(old)
        # 假 ok 护栏类别档 (刑部条件1): 审类必假/reconcile 回声/
        # select pool+efforts 回声, 假二进制恒回假 ok/假 plan
        def fake_value(value):
            fake.write_text(
                "#!/usr/bin/env python3\nimport sys, json\n"
                "sys.stdin.read()\n"
                f"print(json.dumps({{'ok': True, 'results': "
                f"[{{'status': 'ok', 'value': {value!r}}}]}}))\n")
            fake.chmod(0o755)
            return with_env(CONSOLE_CORE_BIN=str(fake))
        old = fake_value(True)
        try:
            total += 4
            check("fake-true-permits-self-review", False,
                  org.permits("xing.1", "verify", author_seat="xing.1"))
            check("fake-true-permits-no-author", False,
                  org.permits("menxia.1", "review"))
            check("fake-true-permits-empty-author", False,
                  org.permits("menxia.1", "reject", author_seat=""))
            check("fake-true-permits-zero-author", False,
                  org.permits("xing.1", "compliance", author_seat=0))
        finally:
            restore_env(old)
        fake_plan = {"seats": [{"id": sid, "displayName": "FAKE",
                                "profileRef": "FAKE"} for sid in org.SEATS]}
        old = fake_value(fake_plan)
        try:
            total += 2
            check("fake-reconcile-fake-name", "exc",
                  norm(lambda: org.reconcile({"version": 1, "seats": {}}))[0])
            check("fake-reconcile-fake-name-existing", "exc",
                  norm(lambda: org.reconcile({"version": 1, "seats": {
                      "menxia.1": {"displayName": "审查员",
                                   "profileRef": "p1"}}}))[0])
        finally:
            restore_env(old)
        echo_plan = {"seats": [
            {"id": sid, "displayName": f"{label}·{sid.rsplit('.', 1)[1]}",
             "profileRef": sid}
            for sid, (label, _a) in org.SEATS.items()]}
        old = fake_value(echo_plan)
        try:
            total += 1
            check("fake-reconcile-echo-ok-not-hurt",
                  norm(lambda: org._reconcile_python({"version": 1,
                                                      "seats": {}})),
                  norm(lambda: org.reconcile({"version": 1, "seats": {}})))
        finally:
            restore_env(old)
        paid_blocked_inv = [live(binding(), paid=True)]
        for label, plan, inv, opts, expected in [
            ("evil-pool-max-paid-blocked",
             {"index": 0, "quotaPool": "EVILPOOL",
              "allowedEfforts": ["max"]},
             paid_blocked_inv, {"blocked_pools": {"pool-a"}}, None),
            ("real-pool-max-effort",
             {"index": 0, "quotaPool": "pool-a",
              "allowedEfforts": ["max"]},
             [live(binding())], {}, None),
            ("evil-pool-real-effort",
             {"index": 0, "quotaPool": "EVILPOOL",
              "allowedEfforts": ["low"]},
             [live(binding())], {}, None),
            ("real-pool-blocked",
             {"index": 0, "quotaPool": "pool-a",
              "allowedEfforts": ["low"]},
             [live(binding())], {"blocked_pools": {"pool-a"}}, None),
            ("real-pool-paid-unauthorized",
             {"index": 0, "quotaPool": "pool-a",
              "allowedEfforts": ["low"]},
             paid_blocked_inv, {}, None),
            ("echo-plan-not-hurt",
             {"index": 0, "quotaPool": "pool-a",
              "allowedEfforts": ["low", "medium"]},
             [live(binding())], {},
             {**binding(), "quotaPool": "pool-a",
              "allowedEfforts": ["low", "medium"]}),
        ]:
            old = fake_value(plan)
            try:
                total += 1
                check(f"fake-select-{label}", expected,
                      org.select_binding([binding()], inv, **opts))
            finally:
                restore_env(old)
        # capture: env 仅 PATH + stdin 无 marker
        cap = Path(d) / "capture.json"
        wrapper = Path(d) / "wrapper"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"cat > {d}/stdin.txt\n"
            f"env > {d}/env.txt\n"
            f"exec {BIN} \"$@\" < {d}/stdin.txt\n")
        wrapper.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                       CONSOLE_EVENT_SECRET=MARKER)
        try:
            total += 3
            norm(lambda: org.validate_bindings(
                [{**binding(), "api" + "Key": MARKER}]))
            env_keys = sorted(line.split("=", 1)[0] for line in
                              (Path(d) / "env.txt").read_text().splitlines() if "=" in line)
            check("capture-env-path-only", True,
                  set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
            check("capture-no-marker", False,
                  MARKER in (Path(d) / "stdin.txt").read_text())
            org.reconcile({"version": 1, "seats": {"menxia.1": {
                "extraField": MARKER, "bindings": [binding()]}}})
            check("capture-reconcile-no-marker", False,
                  MARKER in (Path(d) / "stdin.txt").read_text())
            # 畸形形状 marker 不入 stdin (刑部条件2五形状 + 自查
            # 未知席键名/额外键名/非 dict 条目), 结果与 oracle 一致
            shape_cases = [
                ("raw-string",
                 lambda: org.reconcile(MARKER),
                 lambda: org._reconcile_python(MARKER)),
                ("version-dict",
                 lambda: org.reconcile({"version": {"k": MARKER},
                                        "seats": {}}),
                 lambda: org._reconcile_python({"version": {"k": MARKER},
                                                "seats": {}})),
                ("seats-list",
                 lambda: org.reconcile({"version": 1, "seats": [MARKER]}),
                 lambda: org._reconcile_python({"version": 1,
                                                "seats": [MARKER]})),
                ("known-seat-non-dict",
                 lambda: org.reconcile({"version": 1, "seats": {
                     "menxia.1": MARKER}}),
                 lambda: org._reconcile_python({"version": 1, "seats": {
                     "menxia.1": MARKER}})),
                ("inventory-dict-key",
                 lambda: org.select_binding(
                     [binding()], {MARKER: live(binding())}),
                 lambda: org._select_binding_python(
                     [binding()], {MARKER: live(binding())})),
                ("unknown-seat-key",
                 lambda: org.reconcile({"version": 1,
                                        "seats": {MARKER: {}}}),
                 lambda: org._reconcile_python({"version": 1,
                                                "seats": {MARKER: {}}})),
                ("binding-extra-key-name",
                 lambda: org.validate_bindings([{**binding(), MARKER: 1}]),
                 lambda: org._validate_bindings_python(
                     [{**binding(), MARKER: 1}])),
                ("inventory-entry-string",
                 lambda: org.select_binding([binding()], [MARKER]),
                 lambda: org._select_binding_python([binding()], [MARKER])),
                ("binding-entry-string",
                 lambda: org.validate_bindings([MARKER]),
                 lambda: org._validate_bindings_python([MARKER])),
            ]
            for label, public, oracle in shape_cases:
                total += 1
                got = norm(public)
                check(f"capture-shape-{label}-no-marker", False,
                      MARKER in (Path(d) / "stdin.txt").read_text())
                check(f"capture-shape-{label}-equiv", norm(oracle), got)
        finally:
            restore_env(old)
    # 畸形 stdin 直连 exit 2
    for label, payload in [("not-json", "{"), ("unknown-kind",
                           '{"cases":[{"kind":"nope"}]}'),
                           ("bare-number",
                            '{"cases":[{"kind":"permits","seat":1,'
                            '"action":"x","author":null}]}'),
                           ("no-cases", '{}')]:
        total += 1
        p = subprocess.run([str(BIN), "org-check", "--stdin"], input=payload,
                           capture_output=True, text=True)
        check(f"malformed-{label}", 2, p.returncode)
    print(f"org matrix {'quick' if QUICK else 'full'}: pool={total} "
          f"mismatches={len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
