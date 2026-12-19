#!/usr/bin/env python3
"""resource_config 判定矩阵: Rust resource-config-check vs Python oracle
（加速Rust14-A，工部施工；GLM 周额度 0% 明标降级零调用，
MiniMax+DeepSeek 真派用例/审查核后集成，证据见前端证据文件）。

背景: backend/orca/resource_config.py 三件纯判定 (binding_problem/
validate_routes/pool_config) 迁 Rust console-core
resource-config-check 单判定, validate_routes/pool_config 内的
validate_bindings 复用 org.rs 同一判定函数同 spawn 完成 (不另
spawn org-check、不双重判定造假等价); Python 薄壳只提取事实
(index 只送 platform/models/effortOrder/adapter, 额外字段过滤
不入 stdin) 与恒等组装, 原判定留 _*_python 作回滚与本矩阵
oracle (oracle 的 validate_bindings 走 org 纯 Python, 不自比)。
revision/status 组装不迁理由见 resource_config.py 头注。本矩阵验:
1. 等价: 三件多形状 case 池 (合法/agy cap/order 无 high/平台错/
   模型未授权/effort 反转/重复/order 为 str/set/dict/tuple/不可
   迭代/不可哈希/跨类型相等/source 假值/adapter 缺失时机/pool
   边界 bool-float-大整数/键集/短路序) 公共名 (Rust) 与 oracle
   结果/异常类型/文案逐字一致; validate_routes/pool_config
   返回恒等。
2. 回滚: RESOURCE_CONFIG_RUST_CHECK=0 与 oracle 一致 (纯 Python
   降级非等价明标, 本档只核与 oracle 一致; 回滚内 validate 仍走
   org 公共名)。
3. fail-closed: 二进制缺失/假二进制畸形输出/假 ok 造绿 (假 None
   于 source 缺失/平台不符/model 未授权/形状必抛、假 true 于
   validate 非 list/route 问题/pool 形状必抛) 时 binding_problem
   返回 check_unavailable、validate_routes/pool_config 抛
   unavailable, 不回落造绿; 回声正确的假值不误伤。语义级假 ok
   (effort bounds/agy cap 假 None、重复 binding 假 true) 属
   二进制信任边界, 本矩阵不宣称全拦。
4. capture: 子进程 env 仅 PATH; stdin 无额外字段 marker
   (binding 额外键名与值/index 额外字段 quotaPool/funding/
   capabilities/pool 额外键/畸形形状 marker), 且判定结果/异常
   与 oracle 逐字一致。
5. 畸形 stdin 直连 resource-config-check exit 2。
--quick 确定性子集; CI 在 cargo build 后跑 --quick; 二进制
缺失/未接通 SKIP 明标非零退出, 不造绿。
编码残余明标: __other_type 值不保真 (bytes 下标文案特判、生成器
等非 JSON 域不入池)、子类与基类不可区分、孤立代理不可往返、
nan 同一对象恒等捷径不保真 (不入池)。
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
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import resource_config as rc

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


def source(platform="OpenCode", adapter="opencode",
           order=("low", "medium", "high", "max"), model="example", **kw):
    return {"platform": platform, "adapter": adapter,
            "models": {model: {"effortOrder": list(order),
                               "capabilities": ["text"]}},
            "quotaPool": "pool-a", "funding": "subscription", **kw}


def index(**kw):
    return {"one": source(**kw)}


def pool_cases():
    """(label, public_fn, oracle_fn) 三元组池; 每次调用深拷贝防污染。"""
    cases = []

    def bp(label, b, idx):
        cases.append((f"bp-{label}",
                      lambda b=b, idx=idx: rc.binding_problem(
                          copy.deepcopy(b), copy.deepcopy(idx)),
                      lambda b=b, idx=idx: rc._binding_problem_python(
                          copy.deepcopy(b), copy.deepcopy(idx))))

    def vr(label, binds, idx):
        cases.append((f"vr-{label}",
                      lambda binds=binds, idx=idx: rc.validate_routes(
                          copy.deepcopy(binds), copy.deepcopy(idx)),
                      lambda binds=binds, idx=idx:
                          rc._validate_routes_python(
                              copy.deepcopy(binds), copy.deepcopy(idx))))

    def pc(label, raw):
        cases.append((f"pc-{label}",
                      lambda raw=raw: rc.pool_config(copy.deepcopy(raw)),
                      lambda raw=raw: rc._pool_config_python(
                          copy.deepcopy(raw))))

    a = binding()
    # ---- binding_problem 合法与四类问题 ----
    bp("ok", a, index())
    bp("ok-hi-max-nonagy", binding(hi="max"), index())
    bp("agy-hi-high", a, index(adapter="agy"))
    bp("agy-hi-max", binding(hi="max"), index(adapter="agy"))
    bp("agy-no-high-order", binding(hi="medium"),
       index(adapter="agy", order=("low", "medium", "max")))
    bp("agy-order-low-max-hi-max", binding(hi="max"),
       index(adapter="agy", order=("low", "max")))
    bp("nonagy-no-high", binding(hi="medium"),
       index(order=("low", "medium", "max")))
    bp("missing-source", binding(source="nope"), index())
    bp("empty-index", a, {})
    bp("platform-mismatch", binding(platform="Codex"), index())
    bp("model-unauthorized", binding(model="other"), index())
    bp("lo-not-in-order", binding(lo="xhigh"), index())
    bp("hi-not-in-order", binding(hi="xhigh"), index())
    bp("reversed", binding(lo="high", hi="low"), index())
    bp("lo-eq-hi", binding(lo="medium", hi="medium"), index())
    bp("order-dup-first-index", binding(lo="high", hi="low"),
       index(order=("low", "high", "low")))
    bp("order-dup-agy", binding(hi="max"),
       index(adapter="agy", order=("low", "max", "high")))
    # ---- binding_problem 形状/求值序/异常 ----
    for label, b, idx in [
        ("binding-empty", {}, index()),
        ("binding-empty-index-list", {}, []),
        ("binding-list", [], index()),
        ("binding-tuple", (1, 2), index()),
        ("binding-str", "abc", index()),
        ("binding-none", None, index()),
        ("binding-int", 42, index()),
        ("binding-set", {"x"}, index()),
        ("index-list", a, []),
        ("index-str", a, "idx"),
        ("index-none", a, None),
        ("index-int", a, 42),
        ("sourceid-unhashable-list", binding(source=["one"]), index()),
        ("sourceid-unhashable-dict", binding(source={"x": 1}), index()),
        ("sourceid-int-key", binding(source=1), {1: source(), True: source(platform="X")}),
        ("sourceid-bool-key", binding(source=True), {1: source()}),
        ("sourceid-float-key", binding(source=1.0), {1: source()}),
        ("source-falsy-none", a, {"one": None}),
        ("source-falsy-empty-dict", a, {"one": {}}),
        ("source-falsy-empty-list", a, {"one": []}),
        ("source-falsy-zero", a, {"one": 0}),
        ("source-truthy-list", a, {"one": [1]}),
        ("source-truthy-str", a, {"one": "src"}),
        ("source-extra-only", a, {"one": {"extra": 1}}),
        ("source-no-platform", a, {"one": {"models": {}, "adapter": "x"}}),
        ("binding-no-platform-source-falsy",
         {k: v for k, v in a.items() if k != "platform"}, {}),
        ("binding-no-platform", {k: v for k, v in a.items() if k != "platform"}, index()),
        ("platform-mismatch-no-model-key",
         {k: v for k, v in binding(platform="Codex").items() if k != "model"}, index()),
        ("source-no-models", a, {"one": {"platform": "OpenCode", "adapter": "x"}}),
        ("models-list", a, {"one": {**source(), "models": []}}),
        ("models-str", a, {"one": {**source(), "models": "m"}}),
        ("models-none", a, {"one": {**source(), "models": None}}),
        ("binding-no-model", {k: v for k, v in a.items() if k != "model"}, index()),
        ("model-unhashable", binding(model=["example"]), index()),
        ("model-int-key", binding(model=1),
         {"one": {**source(), "models": {1: {"effortOrder": ["low", "high"]}}}}),
        ("model-none", a, {"one": {**source(), "models": {"example": None}}}),
        ("model-empty-dict", a, {"one": {**source(), "models": {"example": {}}}}),
        ("model-extra-only", a, {"one": {**source(), "models": {"example": {"x": 1}}}}),
        ("model-list", a, {"one": {**source(), "models": {"example": [1]}}}),
        ("model-str", a, {"one": {**source(), "models": {"example": "m"}}}),
        ("binding-no-min", {k: v for k, v in a.items() if k != "minEffort"}, index()),
        ("binding-no-max", {k: v for k, v in a.items() if k != "maxEffort"}, index()),
        ("binding-extra-key", {**a, "api" + "Key": MARKER}, index()),
        ("adapter-missing-bounds-ok", a,
         {"one": {k: v for k, v in source().items() if k != "adapter"}}),
        ("adapter-missing-bounds-bad", binding(lo="xhigh"),
         {"one": {k: v for k, v in source().items() if k != "adapter"}}),
        ("adapter-non-str", binding(hi="max"), index(adapter=1)),
        ("adapter-agy-list", binding(hi="max"), index(adapter=["agy"])),
    ]:
        bp(label, b, idx)
    # order 形状: str 子串/set/dict index 属性/tuple/不可迭代/跨类型
    for label, order in [
        ("str-substring", "lowmediumhighmax"),
        ("str-agy", "lowhighmax"),
        ("tuple", ("low", "medium", "high", "max")),
        ("set", {"low", "high"}),
        ("frozenset", frozenset({"low", "high"})),
        ("dict", {"low": 1, "high": 2}),
        ("int", 42),
        ("none", None),
        ("empty-list", []),
        ("int-elems", [1, 2]),
        ("bool-elems", [True, "high"]),
        ("mixed", ["low", 1, "high"]),
    ]:
        idx = {"one": {**source(adapter="agy" if label == "str-agy" else "opencode"),
                       "models": {"example": {"effortOrder": order}}}}
        bp(f"order-{label}", a, idx)
    bp("order-int-elems-lo-int", binding(lo=1, hi=2),
       {"one": {**source(), "models": {"example": {"effortOrder": [1, 2]}}}})
    bp("order-bool-lo-true", binding(lo=True, hi="high"),
       {"one": {**source(), "models": {"example": {"effortOrder": [True, "high"]}}}})
    bp("lo-unhashable-order-set", binding(lo=["low"]),
       {"one": {**source(), "models": {"example": {"effortOrder": {"low", "high"}}}}})
    bp("lo-non-str-order-str", binding(lo=1),
       {"one": {**source(), "models": {"example": {"effortOrder": "lowhigh"}}}})
    # effort 组合扫: lo/hi × adapter
    for lo in ("low", "medium", "high", "max", "x"):
        for hi in ("low", "medium", "high", "max", "x"):
            for adapter in ("opencode", "agy"):
                bp(f"sweep-{lo}-{hi}-{adapter}", binding(lo=lo, hi=hi),
                   index(adapter=adapter))
    # ---- validate_routes ----
    b2 = binding(source="two", platform="Codex", model="other",
                 lo="medium", hi="high")
    idx2 = {"one": source(), "two": source(platform="Codex", model="other")}
    vr("ok", [a], index())
    vr("ok-two", [a, b2], idx2)
    vr("empty", [], index())
    vr("empty-bad-index", [], [])
    vr("duplicate", [a, a], index())
    vr("duplicate-before-problem", [binding(model="nope"), binding(model="nope")], index())
    vr("problem-first", [binding(source="nope"), a], index())
    vr("problem-second", [a, binding(source="two")], index())
    vr("agy-problem", [binding(hi="max")], index(adapter="agy"))
    vr("non-list-str", "x", index())
    vr("non-list-none", None, index())
    vr("non-list-tuple", (a,), index())
    vr("binding-non-dict", ["x"], index())
    vr("binding-extra-key", [{**a, "extra": 1}], index())
    vr("binding-missing-key", [{k: v for k, v in a.items() if k != "model"}], index())
    vr("binding-empty-field", [binding(source="")], index())
    vr("binding-blank-field", [binding(lo="  ")], index())
    vr("binding-non-str-field", [binding(source=1)], index())
    vr("index-list", [a], [])
    vr("index-none", [a], None)
    # ---- pool_config ----
    for label, raw in [
        ("ok-0", {"maxConcurrent": 0, "bindings": []}),
        ("ok-50", {"maxConcurrent": 50, "bindings": [a]}),
        ("ok-1", {"maxConcurrent": 1, "bindings": [a]}),
        ("neg", {"maxConcurrent": -1, "bindings": []}),
        ("51", {"maxConcurrent": 51, "bindings": []}),
        ("bool-true", {"maxConcurrent": True, "bindings": []}),
        ("bool-false", {"maxConcurrent": False, "bindings": []}),
        ("float-50", {"maxConcurrent": 50.0, "bindings": []}),
        ("float-0", {"maxConcurrent": 0.0, "bindings": []}),
        ("str", {"maxConcurrent": "1", "bindings": []}),
        ("none", {"maxConcurrent": None, "bindings": []}),
        ("big-int", {"maxConcurrent": 10 ** 40, "bindings": []}),
        ("big-neg", {"maxConcurrent": -(10 ** 40), "bindings": []}),
        ("extra-key", {"maxConcurrent": 1, "bindings": [], "extra": 1}),
        ("missing-bindings", {"maxConcurrent": 1}),
        ("missing-max", {"bindings": []}),
        ("empty-dict", {}),
        ("int-keys", {1: 1, 2: []}),
        ("non-dict-list", []),
        ("non-dict-str", "pool"),
        ("non-dict-none", None),
        ("non-dict-int", 42),
        ("bindings-non-list", {"maxConcurrent": 1, "bindings": {}}),
        ("bindings-str", {"maxConcurrent": 1, "bindings": "x"}),
        ("bindings-duplicate", {"maxConcurrent": 1, "bindings": [a, a]}),
        ("bindings-extra-key", {"maxConcurrent": 1, "bindings": [{**a, "x": 1}]}),
        ("bindings-empty-field", {"maxConcurrent": 1, "bindings": [binding(model="")]}),
        ("max-sweep--2", {"maxConcurrent": -2, "bindings": []}),
    ]:
        pc(label, raw)
    for n in range(-2, 54):
        pc(f"max-{n}", {"maxConcurrent": n, "bindings": []})
    # 交叉扫: source/platform/model 组合 x adapter
    for sid in ("one", "nope", "", 1, None):
        for plat in ("OpenCode", "Codex", "", 1):
            for model in ("example", "nope", "", 1):
                bp(f"cross-{sid!r}-{plat!r}-{model!r}",
                   binding(source=sid, platform=plat, model=model), index())
    # order 变体 x lo/hi 子集
    orders = [["low", "high"], ["high", "low"], ["low", "medium", "high"],
              ["medium"], [], ["low", "low", "high"], "lowhigh",
              ("low", "high"), {"low", "high"}, {"low": 1, "high": 2}]
    for oi, order in enumerate(orders):
        for lo in ("low", "medium", "high"):
            for hi in ("low", "medium", "high", "max"):
                idx = {"one": {**source(), "models": {"example": {"effortOrder": order}}}}
                bp(f"orderx-{oi}-{lo}-{hi}", binding(lo=lo, hi=hi), idx)
    # pool max 类型 x bindings 形状
    for mi, mx in enumerate([0, 1, 50, 51, -1, True, 1.0, "1", None, [1]]):
        for bi, binds in enumerate([[], [a], [a, a], "x", None, [binding(model="")]]):
            pc(f"poolx-{mi}-{bi}", {"maxConcurrent": mx, "bindings": binds})
    # validate binding 形状 x index 形状
    shapes = [[a], [], [a, a], [{**a, "x": 1}], [binding(source="")],
              [binding(lo="high", hi="low")], ["x"], [None]]
    for si, binds in enumerate(shapes):
        for ii, idx in enumerate([index(), {}, [], index(adapter="agy")]):
            vr(f"shapex-{si}-{ii}", binds, idx)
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
        print(f"SKIP resource-config 矩阵: 二进制缺失 {BIN} (先 cargo build --release)")
        return 1
    probe = subprocess.run(
        [str(BIN), "resource-config-check", "--stdin"],
        input='{"cases":[{"kind":"pool_config","raw":{"__dict":'
              '[["maxConcurrent",{"__pnum":true,"kind":"int","repr":"1"}],'
              '["bindings",[]]]}}]}',
        capture_output=True, text=True)
    if probe.returncode != 0 or '"value":true' not in probe.stdout:
        print(f"SKIP resource-config 矩阵: 未接通 rc={probe.returncode} "
              f"{probe.stdout[:200]}")
        return 1
    cases = pool_cases()
    if QUICK:
        cases = cases[::5]
    total = 0
    for label, public, oracle in cases:
        total += 1
        check(label, norm(oracle), norm(public))
    # 恒等组装
    binds = [binding()]
    total += 2
    check("validate-routes-identity", True,
          rc.validate_routes(binds, index()) is binds)
    raw = {"maxConcurrent": 1, "bindings": binds}
    check("pool-identity", True, rc.pool_config(raw) is raw)
    # 回滚档抽样与 oracle 一致
    old = with_env(RESOURCE_CONFIG_RUST_CHECK="0")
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
        check("missing-binding-problem", "check_unavailable",
              rc.binding_problem(binding(), index()))
        check("missing-validate-routes", "exc",
              norm(lambda: rc.validate_routes([binding()], index()))[0])
        check("missing-validate-msg", True,
              "unavailable" in norm(
                  lambda: rc.validate_routes([binding()], index()))[2])
        check("missing-pool", "exc",
              norm(lambda: rc.pool_config(
                  {"maxConcurrent": 1, "bindings": []}))[0])
    finally:
        restore_env(old)
    # fail-closed: 假二进制 (畸形输出 / 假 ok 造绿)
    with tempfile.TemporaryDirectory() as d:
        fake = Path(d) / "console-core"

        def fake_value(value):
            fake.write_text(
                "#!/usr/bin/env python3\nimport sys, json\n"
                "sys.stdin.read()\n"
                f"print(json.dumps({{'ok': True, 'results': "
                f"[{{'status': 'ok', 'value': {value!r}}}]}}))\n")
            fake.chmod(0o755)
            return with_env(CONSOLE_CORE_BIN=str(fake))

        for name, body in [
            ("garbage", "echo not-json"),
            ("fake-true", "cat >/dev/null; echo '{\"ok\":true,\"results\":"
                          "[{\"status\":\"ok\",\"value\":true}]}'"),
            ("fake-null", "cat >/dev/null; echo '{\"ok\":true,\"results\":"
                          "[{\"status\":\"ok\",\"value\":null}]}'"),
        ]:
            fake.write_text(f"#!/bin/sh\n{body}\n")
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake))
            try:
                total += 5
                # 必抛/必假类别: 假 ok 不放行
                check(f"{name}-bp-missing-source", "check_unavailable",
                      rc.binding_problem(binding(source="nope"), index()))
                check(f"{name}-bp-platform-mismatch", "check_unavailable",
                      rc.binding_problem(binding(platform="Codex"), index()))
                check(f"{name}-bp-model-unauthorized", "check_unavailable",
                      rc.binding_problem(binding(model="nope"), index()))
                check(f"{name}-vr-nonlist", "exc",
                      norm(lambda: rc.validate_routes("x", index()))[0])
                check(f"{name}-pc-shape", "exc",
                      norm(lambda: rc.pool_config(
                          {"maxConcurrent": 51, "bindings": []}))[0])
            finally:
                restore_env(old)
        # 假 None/假 true 护栏类别档 + 回声正确不误伤
        old = fake_value(None)
        try:
            total += 3
            check("fake-none-bp-shape-must-raise", "check_unavailable",
                  rc.binding_problem({}, index()))
            check("fake-none-bp-index-non-dict", "check_unavailable",
                  rc.binding_problem(binding(), []))
            check("fake-none-bp-echo-ok-not-hurt", None,
                  rc.binding_problem(binding(), index()))
        finally:
            restore_env(old)
        old = fake_value(True)
        try:
            total += 5
            check("fake-true-vr-route-problem", "exc",
                  norm(lambda: rc.validate_routes(
                      [binding(source="nope")], index()))[0])
            check("fake-true-pc-non-dict", "exc",
                  norm(lambda: rc.pool_config([]))[0])
            check("fake-true-pc-extra-key", "exc",
                  norm(lambda: rc.pool_config(
                      {"maxConcurrent": 1, "bindings": [], "x": 1}))[0])
            check("fake-true-pc-bool-max", "exc",
                  norm(lambda: rc.pool_config(
                      {"maxConcurrent": True, "bindings": []}))[0])
            check("fake-true-pc-echo-ok-not-hurt", True,
                  rc.pool_config({"maxConcurrent": 1, "bindings": []})
                  is not None)
        finally:
            restore_env(old)
        old = fake_value("source_missing_or_changed")
        try:
            total += 1
            check("fake-problem-echo-not-hurt", "source_missing_or_changed",
                  rc.binding_problem(binding(source="nope"), index()))
        finally:
            restore_env(old)
        # capture: env 仅 PATH + stdin 无 marker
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
            total += 2
            rc.binding_problem(
                {**binding(), "api" + "Key": MARKER},
                {"one": {**source(), "quotaPool": MARKER,
                         "funding": MARKER,
                         "models": {"example": {
                             "effortOrder": ["low", "high"],
                             "capabilities": [MARKER]}}}})
            env_keys = sorted(line.split("=", 1)[0] for line in
                              (Path(d) / "env.txt").read_text().splitlines()
                              if "=" in line)
            check("capture-env-path-only", True,
                  set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
            check("capture-no-marker", False,
                  MARKER in (Path(d) / "stdin.txt").read_text())
            shape_cases = [
                ("binding-extra-key-name",
                 lambda: rc.validate_routes([{**binding(), MARKER: 1}], index()),
                 lambda: rc._validate_routes_python(
                     [{**binding(), MARKER: 1}], index())),
                ("pool-extra-key-name",
                 lambda: rc.pool_config(
                     {"maxConcurrent": 1, "bindings": [], MARKER: 1}),
                 lambda: rc._pool_config_python(
                     {"maxConcurrent": 1, "bindings": [], MARKER: 1})),
                ("index-non-dict-marker",
                 lambda: rc.binding_problem(binding(), MARKER),
                 lambda: rc._binding_problem_python(binding(), MARKER)),
                ("source-non-dict-marker",
                 lambda: rc.binding_problem(binding(), {"one": MARKER}),
                 lambda: rc._binding_problem_python(
                     binding(), {"one": MARKER})),
                ("models-non-dict-marker",
                 lambda: rc.binding_problem(
                     binding(), {"one": {**source(), "models": MARKER}}),
                 lambda: rc._binding_problem_python(
                     binding(), {"one": {**source(), "models": MARKER}})),
                ("pool-non-dict-marker",
                 lambda: rc.pool_config(MARKER),
                 lambda: rc._pool_config_python(MARKER)),
                ("bindings-non-list-marker",
                 lambda: rc.validate_routes(MARKER, index()),
                 lambda: rc._validate_routes_python(MARKER, index())),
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
    for label, payload in [("not-json", "{"),
                           ("unknown-kind", '{"cases":[{"kind":"nope"}]}'),
                           ("bare-number",
                            '{"cases":[{"kind":"pool_config","raw":1}]}'),
                           ("no-cases", '{}')]:
        total += 1
        p = subprocess.run([str(BIN), "resource-config-check", "--stdin"],
                           input=payload, capture_output=True, text=True)
        check(f"malformed-{label}", 2, p.returncode)
    print(f"resource-config matrix {'quick' if QUICK else 'full'}: "
          f"pool={total} mismatches={len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
