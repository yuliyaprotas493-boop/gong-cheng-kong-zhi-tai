#!/usr/bin/env python3
"""acp _permission_selection 权限选择安全闸判定矩阵：
Rust permission-selection-check 单判定 vs Python oracle
（加速Rust29，工部施工待刑部独立审；真派证据见前端
证据文件）。

背景：backend/orca/acp_console_client.py
_permission_selection（authorized=storage_ready 真值且
approver 为 str 且在 AUTHORIZED 名单；want=authorized
且 kind=allow→allow_once、kind=always→allow_always、
否则 reject_once；opt 先首个 want、无则首个 reject_once
兜底、再无 cancelled）迁 Rust
（backend/core-rust/src/permission_selection.rs kind
permission），薄壳只提取布尔事实保 oracle 访问/短路
顺序（approver 原文/optionId/路径/密钥不入 stdin，
env 仅 PATH）；decision/opts 过滤、approver/kind 提取、
按 selectedKind 取首个匹配 opt、outcome 组装留 Python。
原判定留 _permission_selection_python 作 oracle/回滚
（ACP_PERMISSION_RUST_CHECK=0 纯 Python 降级非等价
明标）。本矩阵验：
1. 等价：decision/opts/storage 变体网格公共名 Rust 路径
   vs oracle 五键逐字（approver/kind 原样+类型、authorized
   恰 bool、option 为原 dict 对象、outcome）/异常类型+
   文案相等，含名单内外、storage 真值语义、approver/kind
   非 str、opts 非 list/>128/恰128、optionId 0/1024/1025
   边界、重复 opt 首个胜、want 缺失 reject 兜底、无
   reject cancelled；事实 case 直连 Rust vs 独立复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、authorized=False 只选 reject_once 或
   cancelled 绝不 allow 且 LAST_PERMISSION_RUST_ERROR
   非空，不造绿。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二
进制缺失/未接通 SKIP 明标非零退出，不造绿。
"""
import itertools
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import acp_console_client as ac

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"

STD = [{"kind": "allow_once", "optionId": "a1"},
       {"kind": "allow_always", "optionId": "a2"},
       {"kind": "reject_once", "optionId": "r1"}]


def check(label, expected, got):
    global pool
    pool += 1
    if expected != got or type(expected) is not type(got):
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def pick(items, quick_n):
    if not QUICK or len(items) <= quick_n:
        return items
    step = max(1, len(items) // quick_n)
    return items[::step][:quick_n]


def stable_repr(value):
    # 自定义对象 repr 含地址，两路新鲜对象不可比；只比类型名。
    if value is None or isinstance(value, (str, int, bool, list, dict)):
        return repr(value)
    return f"<{type(value).__name__}>"


def outcome(fn, opts):
    try:
        r = fn()
        opt = r["option"]
        opt_idx = next((i for i, o in enumerate(opts)
                        if o is opt), None) \
            if isinstance(opts, list) else None
        return ("ok", tuple(r.keys()),
                type(r["approver"]).__name__, stable_repr(r["approver"]),
                type(r["authorized"]).__name__, r["authorized"],
                type(r["kind"]).__name__, stable_repr(r["kind"]),
                opt_idx, repr(opt), repr(r["outcome"]))
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def variants():
    """(label, make) 列表；make() 每次造新鲜参数防状态污染。"""
    out = []

    def add(label, decision, opts, storage):
        out.append((label, lambda d=decision, o=opts, s=storage:
                    (d, o, s)))

    # approver × kind × storage 网格（标准 opts）
    approvers = ["用户", "小总", "chief", "频道负责人", "路人", "",
                 " 用户", "用户 ", "CHIEF", None, 1, True, ["用户"]]
    kinds = ["allow", "always", "reject", None, 1, True,
             ["allow"], "ALLOW", " allow", ""]
    storages = [True, False, 1, 0, "x", "", None, [], [1]]
    for approver, kind, storage in itertools.product(
            approvers, kinds, storages):
        add(f"grid a={approver!r} k={kind!r} s={storage!r}",
            {"approver": approver, "kind": kind}, STD, storage)
    # decision 形态
    for label, decision in [
            ("dec-none", None), ("dec-list", [1]), ("dec-str", "x"),
            ("dec-int", 1), ("dec-bool", True), ("dec-empty", {}),
            ("dec-no-approver", {"kind": "allow"}),
            ("dec-no-kind", {"approver": "用户"}),
            ("dec-extra", {"approver": "用户", "kind": "allow",
                           "extra": MARKER})]:
        for storage in (True, False):
            add(f"{label} s={storage}", decision, STD, storage)

    class D(dict):
        pass

    class L(list):
        pass

    add("dec-dict-subclass", D(approver="用户", kind="allow"), STD, True)
    add("opts-list-subclass", {"approver": "用户", "kind": "allow"},
        L(STD), True)
    add("opt-dict-subclass", {"approver": "用户", "kind": "allow"},
        [D(kind="allow_once", optionId="a")], True)

    # opts 形态 × 核心 decision
    opt_sets = [
        ("std", STD), ("empty", []),
        ("only-allow-once", STD[:1]), ("only-allow-always", STD[1:2]),
        ("only-reject", STD[2:]), ("allow+reject", [STD[0], STD[2]]),
        ("always+reject", STD[1:]),
        ("dup-allow", [{"kind": "allow_once", "optionId": "first"},
                       {"kind": "allow_once", "optionId": "second"},
                       STD[2]]),
        ("dup-reject", [{"kind": "reject_once", "optionId": "r-first"},
                        {"kind": "reject_once", "optionId": "r-second"}]),
        ("cancelled-kind-opt",
         [{"kind": "cancelled", "optionId": "c1"}, STD[2]]),
        ("other-kind", [{"kind": "allow", "optionId": "x"}, STD[2]]),
        ("bad-mixed", [None, 1, "x", {}, {"kind": "allow_once"},
                       {"optionId": "a"},
                       {"kind": 1, "optionId": "a"},
                       {"kind": "allow_once", "optionId": ""},
                       {"kind": "allow_once", "optionId": 1},
                       {"kind": "allow_once", "optionId": None},
                       STD[2]]),
        ("id-1024", [{"kind": "allow_once", "optionId": "x" * 1024},
                     STD[2]]),
        ("id-1025", [{"kind": "allow_once", "optionId": "x" * 1025},
                     STD[2]]),
        ("id-1", [{"kind": "allow_once", "optionId": "x"}, STD[2]]),
        ("tuple-opts", tuple(STD)), ("none-opts", None),
        ("str-opts", "allow_once"), ("dict-opts", {"kind": "allow_once"}),
        ("opts-128", (STD * 43)[:128]),
        ("opts-129", (STD * 43)[:129]),
        ("opts-150", STD * 50),
        ("reject-first", [STD[2], STD[0], STD[1]]),
    ]
    core_decisions = [
        ("auth-allow", {"approver": "用户", "kind": "allow"}),
        ("auth-always", {"approver": "chief", "kind": "always"}),
        ("auth-other", {"approver": "用户", "kind": "reject"}),
        ("unauth-allow", {"approver": "路人", "kind": "allow"}),
        ("none-dec", None),
    ]
    for (olabel, opts), (dlabel, decision) in itertools.product(
            opt_sets, core_decisions):
        for storage in (True, False):
            add(f"opts {olabel} {dlabel} s={storage}",
                decision, opts, storage)

    # 异常形：storage 真值/kind 比较/decision get 抛错保真
    class BoomBool:
        def __bool__(self):
            raise RuntimeError("boom-bool")

    class BoomKind:
        def __eq__(self, other):
            raise RuntimeError("boom-kind-eq")

        __hash__ = object.__hash__

    class BadGet(dict):
        def get(self, key, default=None):
            raise RuntimeError("boom-get")

    out.append(("boom-storage", lambda: (
        {"approver": "用户", "kind": "allow"}, STD, BoomBool())))
    out.append(("boom-kind-auth", lambda: (
        {"approver": "用户", "kind": BoomKind()}, STD, True)))
    # 未授权时 kind 比较短路不触发（oracle want 短路）
    out.append(("boom-kind-unauth", lambda: (
        {"approver": "路人", "kind": BoomKind()}, STD, True)))
    out.append(("boom-kind-storage-false", lambda: (
        {"approver": "用户", "kind": BoomKind()}, STD, False)))
    out.append(("bad-get-nonempty", lambda: (
        BadGet(approver="用户", kind="allow"), STD, True)))
    out.append(("bad-get-empty", lambda: (BadGet(), STD, True)))
    return out


def fact_case(storage=True, approver=True, allow=True, always=None,
              has=(True, True, True)):
    return {"kind": "permission", "storageReady": storage,
            "approverAuthorized": approver, "kindAllow": allow,
            "kindAlways": always, "hasAllowOnce": has[0],
            "hasAllowAlways": has[1], "hasRejectOnce": has[2]}


def oracle_verdict(case):
    authorized = bool(case["storageReady"]
                      and case["approverAuthorized"] is True)
    want = "allow_once" if (authorized
                            and case["kindAllow"] is True) else \
           "allow_always" if (authorized
                              and case["kindAlways"] is True) else \
           "reject_once"
    has = {"allow_once": case["hasAllowOnce"],
           "allow_always": case["hasAllowAlways"],
           "reject_once": case["hasRejectOnce"]}
    selected = want if has[want] else \
        "reject_once" if case["hasRejectOnce"] else "cancelled"
    return json.dumps({"authorized": authorized, "want": want,
                       "selectedKind": selected},
                      ensure_ascii=False, separators=(",", ":"))


def run_bin(payload):
    return subprocess.run([str(BIN), "permission-selection-check",
                           "--stdin"],
                          input=payload, capture_output=True, text=True,
                          timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP permission-selection matrix: binary missing {BIN}")
        return 1
    check("authorized const",
          {"用户", "小总", "chief", "频道负责人"}, set(ac.AUTHORIZED))
    vs = variants()
    # 1. 等价网格
    for label, make in pick(vs, 120):
        d, o, s = make()
        expected = outcome(
            lambda: ac._permission_selection_python(d, o, s), o)
        d, o, s = make()
        got = outcome(lambda: ac._permission_selection(d, o, s), o)
        check(f"equiv {label}", expected, got)
    # 事实 case 直连 Rust vs 独立 oracle（全部一致组合）
    heads = [(False, None, None, None), (True, False, None, None),
             (True, True, True, None), (True, True, False, True),
             (True, True, False, False)]
    cases = [fact_case(storage=st, approver=ap, allow=al, always=aw,
                       has=has)
             for (st, ap, al, aw) in heads
             for has in itertools.product([True, False], repeat=3)]
    for case in pick(cases, 16):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["ACP_PERMISSION_RUST_CHECK"] = "0"
    try:
        for label, make in pick(vs, 40):
            d, o, s = make()
            expected = outcome(
                lambda: ac._permission_selection_python(d, o, s), o)
            d, o, s = make()
            got = outcome(lambda: ac._permission_selection(d, o, s), o)
            check(f"rollback {label}", expected, got)
    finally:
        del os.environ["ACP_PERMISSION_RUST_CHECK"]

    auth_allow = {"approver": "用户", "kind": "allow"}
    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp)
        # 3. fail-closed：缺二进制（授权 allow 也绝不 allow）
        os.environ["CONSOLE_CORE_BIN"] = str(root_dir / "nope")
        try:
            r = ac._permission_selection(auth_allow, STD, True)
            check("missing-bin authorized", False, r["authorized"])
            check("missing-bin selected reject", "reject_once",
                  r["option"]["kind"] if r["option"] else None)
            check("missing-bin outcome", "r1",
                  r["outcome"].get("optionId"))
            check("missing-bin LAST error", True,
                  bool(ac.LAST_PERMISSION_RUST_ERROR))
            r = ac._permission_selection(auth_allow, STD[:2], True)
            check("missing-bin no-reject cancelled",
                  {"outcome": "cancelled"}, r["outcome"])
            check("missing-bin no-reject option", None, r["option"])
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root_dir / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        def fake_verdict(name, verdict):
            return write_fake(name,
                "import json,sys\n"
                "sys.stdin.read()\n"
                f"v=json.dumps({verdict!r},separators=(',',':'))\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v}]}))\n")

        # 假 verdict A：恒 allow（未授权必拒、fail-closed reject）
        fake = fake_verdict("fake-a", {"authorized": True,
                                       "want": "allow_once",
                                       "selectedKind": "allow_once"})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            r = ac._permission_selection(
                {"approver": "路人", "kind": "allow"}, STD, True)
            check("fake-always-allow authorized", False,
                  r["authorized"])
            check("fake-always-allow selected reject", "reject_once",
                  r["option"]["kind"] if r["option"] else None)
            check("fake-always-allow LAST error", True,
                  bool(ac.LAST_PERMISSION_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒 reject（授权 allow 必被护栏拒，记 error，
        # fail-closed 仍 reject 不 allow）
        fake = fake_verdict("fake-b", {"authorized": False,
                                       "want": "reject_once",
                                       "selectedKind": "reject_once"})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            r = ac._permission_selection(auth_allow, STD, True)
            check("fake-always-reject authorized", False,
                  r["authorized"])
            check("fake-always-reject selected reject", "reject_once",
                  r["option"]["kind"] if r["option"] else None)
            check("fake-always-reject LAST error", True,
                  bool(ac.LAST_PERMISSION_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 畸形 stdout / 非零退出
        for name, body in [
                ("fake-garbage", "import sys\nsys.stdin.read()\n"
                                 "print('not-json')\n"),
                ("fake-exit2", "import sys\nsys.stdin.read()\n"
                               "sys.exit(2)\n")]:
            os.environ["CONSOLE_CORE_BIN"] = str(write_fake(name, body))
            try:
                r = ac._permission_selection(auth_allow, STD, True)
                check(f"{name} authorized", False, r["authorized"])
                check(f"{name} selected reject", "reject_once",
                      r["option"]["kind"] if r["option"] else None)
                check(f"{name} LAST error", True,
                      bool(ac.LAST_PERMISSION_RUST_ERROR))
            finally:
                del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 无 marker 原文
        cap_out = root_dir / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "c=json.loads(raw)['cases'][0]\n"
            "auth=bool(c['storageReady'] and c['approverAuthorized'] is True)\n"
            "want='allow_once' if auth and c['kindAllow'] is True else "
            "'allow_always' if auth and c['kindAlways'] is True else "
            "'reject_once'\n"
            "has={'allow_once':c['hasAllowOnce'],"
            "'allow_always':c['hasAllowAlways'],"
            "'reject_once':c['hasRejectOnce']}\n"
            "sel=want if has[want] else 'reject_once' "
            "if c['hasRejectOnce'] else 'cancelled'\n"
            "v=json.dumps({'authorized':auth,'want':want,"
            "'selectedKind':sel},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["ACP_PERMISSION_SECRET_PROBE"] = MARKER
        try:
            opts = [{"kind": "allow_once", "optionId": MARKER},
                    {"kind": "reject_once", "optionId": "r1"}]
            r = ac._permission_selection(
                {"approver": "用户", "kind": "allow",
                 "note": MARKER}, opts, True)
            check("capture authorized", True, r["authorized"])
            check("capture selected allow", "allow_once",
                  r["option"]["kind"] if r["option"] else None)
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False,
                  MARKER in captured["stdin"])
            check("capture stdin no approver", False,
                  "用户" in captured["stdin"])
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["ACP_PERMISSION_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields",
             json.dumps({"cases": [{"kind": "permission"}]})),
            ("storage-false with approver", json.dumps({"cases": [
                fact_case(storage=False, approver=True, allow=None)]})),
            ("storage-true approver null", json.dumps({"cases": [
                fact_case(approver=None, allow=None)]})),
            ("unauth with kindAllow", json.dumps({"cases": [
                fact_case(approver=False, allow=True)]})),
            ("unauth with kindAlways", json.dumps({"cases": [
                fact_case(storage=False, approver=None, allow=None,
                          always=False)]})),
            ("auth kindAllow null", json.dumps({"cases": [
                fact_case(allow=None)]})),
            ("kindAllow true with kindAlways", json.dumps({"cases": [
                fact_case(allow=True, always=False)]})),
            ("kindAllow false kindAlways null", json.dumps({"cases": [
                fact_case(allow=False, always=None)]})),
            ("has string", json.dumps({"cases": [
                {**fact_case(), "hasRejectOnce": "yes"}]})),
            ("storage int", json.dumps({"cases": [
                {**fact_case(), "storageReady": 1}]})),
            ("approver string", json.dumps({"cases": [
                {**fact_case(), "approverAuthorized": "yes"}]}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "permission-selection-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "permission-selection-check",
                           "--stdin", "extra"],
                          input='{"cases":[]}', capture_output=True,
                          text=True, timeout=30)
    check("extra arg exit2", 2, proc.returncode)
    print(f"permission-selection matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
