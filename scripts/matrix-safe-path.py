#!/usr/bin/env python3
"""engineering_artifact safe_path 相对路径安全闸判定矩阵：
Rust safe-path-check 单判定 vs Python oracle
（加速Rust30，工部施工待刑部独立审；真派证据见前端
证据文件）。

背景：backend/orca/engineering_artifact.py safe_path
（非 str、len>512、空、或任一 '/' 分段不匹配
[A-Za-z0-9_.-]+ 或分段 lower 在 ('.','..','.git') 内
则 raise ValueError('unsafe relative path')，否则原样
返回）迁 Rust（backend/core-rust/src/safe_path.rs kind
safe_path），薄壳只提取布尔/数值事实保 oracle 访问/
短路顺序（路径原文/分段/密钥不入 stdin，env 仅 PATH）；
分段正则与 lower 检查、split 迭代留 Python。原判定留
safe_path_python 作 oracle/回滚（SAFE_PATH_RUST_CHECK
=0 纯 Python 降级非等价明标）。本矩阵验：
1. 等价：value 变体网格公共名 Rust 路径 vs oracle
   返回原样（identity+类型）/异常类型+文案相等，含
   非 str、512/513 边界、空段/首尾斜杠/连续斜杠、
   ./../.git 大小写变体、.gitignore/x.git/... 放行、
   非 ASCII、病态 str 子类 len/bool/split 覆盖与
   fullmatch/lower 异常形短路保真；事实 case 直连
   Rust vs 独立复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、raise 同一 ValueError 绝不放行且
   LAST_SAFE_PATH_RUST_ERROR 非空，不造绿。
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
import engineering_artifact as ea

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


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


def outcome(fn, value):
    try:
        result = fn(value)
        return ("ok", result is value, type(result).__name__,
                result if isinstance(result, str) else repr(result))
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def variants():
    """(label, make) 列表；make() 每次造新鲜参数防状态污染。"""
    out = []

    def add(label, value):
        out.append((label, lambda v=value: v))

    # 非 str 形态
    for label, value in [
            ("none", None), ("int", 123), ("bool", True),
            ("bytes", b"a/b"), ("list", ["a"]), ("dict", {"a": 1}),
            ("tuple", ("a",)), ("float", 1.5), ("path", Path("a/b"))]:
        add(f"nonstr-{label}", value)
    # 正常/坏分段网格：段 × 位置
    segments = ["a", "a.py", "A-1_b.c", "-", "_", "...", ".gitignore",
                "x.git", "git", "..a", "a..", "", ".", "..", ".git",
                ".GIT", ".Git", "a b", "a\\b", "a:b", "é", "a\x00b",
                "Ｆ", "a+b", "a~b", "a#b", "a?b", "a*b", "a|b"]
    for seg in segments:
        add(f"seg {seg!r}", seg)
        add(f"seg-head {seg!r}", f"{seg}/x.py")
        add(f"seg-tail {seg!r}", f"x/{seg}")
        add(f"seg-mid {seg!r}", f"x/{seg}/y")
    # 斜杠形态
    for label, value in [
            ("empty", ""), ("slash", "/"), ("double-slash", "//"),
            ("lead", "/a"), ("trail", "a/"), ("mid-double", "a//b"),
            ("deep", "a/b/c/d/e.py"), ("dot-seg", "a/./b"),
            ("dotdot-seg", "a/../b"), ("git-seg", "a/.git/config")]:
        add(label, value)
    # 长度边界（字符数口径）：511/512/513、深嵌套、多字节
    for n in (1, 2, 510, 511, 512, 513, 514, 1024):
        add(f"len-{n}", "a" * n)
        add(f"len-bad-{n}", "a" * (n - 1) + " " if n >= 1 else " ")
    add("len-512-slash", "a" * 255 + "/" + "b" * 256)
    add("len-513-slash", "a" * 256 + "/" + "b" * 256)
    add("deep-256", "/".join(["a"] * 256))
    add("deep-257", "/".join(["a"] * 257))
    add("multibyte-512", "é" * 512)
    add("multibyte-513", "é" * 513)
    add("marker-path", f"{MARKER}/x.py")

    class Sub(str):
        pass

    add("str-subclass-ok", Sub("a/b.py"))
    add("str-subclass-bad", Sub("../x"))

    # 病态子类：len/bool/split 覆盖与异常形短路保真
    class LenBoom(str):
        def __len__(self):
            raise RuntimeError("boom-len")

    class LenBig(str):
        def __len__(self):
            return 999

    class LenZero(str):
        def __len__(self):
            return 0

    class BoolBoom(str):
        def __bool__(self):
            raise RuntimeError("boom-bool")

    class BoolFalse(str):
        def __bool__(self):
            return False

    class BoolTrueEmpty(str):
        def __bool__(self):
            return True

    class SplitBoom(str):
        def split(self, *args):
            raise RuntimeError("boom-split")

    class SplitEmpty(str):
        def split(self, *args):
            return []

    class SplitBad(str):
        def split(self, *args):
            return ["ok", "..", "never-reached"]

    class SplitNonStr(str):
        def split(self, *args):
            return [123]

    class SplitGen(str):
        def split(self, *args):
            yield "ok"
            yield ".git"
            raise RuntimeError("boom-gen-tail")

    class LowerBoom(str):
        def lower(self):
            raise RuntimeError("boom-lower")

    class SplitLowerBoom(str):
        def split(self, *args):
            return [LowerBoom("ok")]

    class SplitLowerBoomBadFirst(str):
        # 首段 fullmatch 失败短路，lower 不应被求值
        def split(self, *args):
            return [LowerBoom("a b")]

    for label, make in [
            ("len-boom", lambda: LenBoom("a/b")),
            ("len-big", lambda: LenBig("a")),
            ("len-zero", lambda: LenZero("a/b")),
            ("bool-boom", lambda: BoolBoom("a/b")),
            ("bool-boom-lenbig", lambda: BoolBoom("a" * 513)),
            ("bool-false", lambda: BoolFalse("a/b")),
            ("bool-true-empty", lambda: BoolTrueEmpty("")),
            ("bool-true-empty-split-empty",
             lambda: type("B", (BoolTrueEmpty,),
                          {"split": lambda self, *a: []})("")),
            ("split-boom", lambda: SplitBoom("a/b")),
            ("split-boom-empty", lambda: SplitBoom("")),
            ("split-empty", lambda: SplitEmpty("a/b")),
            ("split-bad", lambda: SplitBad("a/b")),
            ("split-nonstr", lambda: SplitNonStr("a/b")),
            ("split-gen", lambda: SplitGen("a/b")),
            ("split-lower-boom", lambda: SplitLowerBoom("a/b")),
            ("split-lower-boom-bad-first",
             lambda: SplitLowerBoomBadFirst("a/b"))]:
        out.append((label, make))
    return out


def fact_case(is_str=True, length=3, is_empty=False, parts=1, bad=0):
    return {"kind": "safe_path", "isStr": is_str, "length": length,
            "isEmpty": is_empty, "partCount": parts,
            "badPartCount": bad}


def oracle_verdict(case):
    safe = bool(case["isStr"] and case["length"] is not None
                and case["length"] <= 512
                and case["isEmpty"] is False
                and case["badPartCount"] == 0)
    return json.dumps({"safe": safe}, separators=(",", ":"))


def run_bin(payload):
    return subprocess.run([str(BIN), "safe-path-check", "--stdin"],
                          input=payload, capture_output=True, text=True,
                          timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP safe-path matrix: binary missing {BIN}")
        return 1
    vs = variants()
    # 1. 等价网格（每例一次 spawn，quick 取确定性子集）
    for label, make in pick(vs, 90):
        value = make()
        expected = outcome(ea.safe_path_python, value)
        value = make()
        got = outcome(ea.safe_path, value)
        check(f"equiv {label}", expected, got)
    # 事实 case 直连 Rust vs 独立 oracle（全部一致组合）
    heads = [(False, None, None, None, None),
             (True, 513, None, None, None),
             (True, 0, True, None, None),
             (True, 3, True, None, None)]
    cases = [fact_case(is_str=s, length=n, is_empty=e, parts=p, bad=b)
             for (s, n, e, p, b) in heads]
    for length, parts, bad in itertools.product(
            (0, 1, 3, 511, 512), (0, 1, 2, 257), (0, 1)):
        if bad <= parts:
            cases.append(fact_case(length=length, parts=parts, bad=bad))
    for case in pick(cases, 20):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["SAFE_PATH_RUST_CHECK"] = "0"
    try:
        for label, make in pick(vs, 40):
            value = make()
            expected = outcome(ea.safe_path_python, value)
            value = make()
            got = outcome(ea.safe_path, value)
            check(f"rollback {label}", expected, got)
    finally:
        del os.environ["SAFE_PATH_RUST_CHECK"]

    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp)
        # 3. fail-closed：缺二进制（安全路径也绝不放行）
        os.environ["CONSOLE_CORE_BIN"] = str(root_dir / "nope")
        try:
            check("missing-bin safe raises",
                  ("ValueError", "unsafe relative path"),
                  outcome(ea.safe_path, "a/b.py"))
            check("missing-bin LAST error", True,
                  bool(ea.LAST_SAFE_PATH_RUST_ERROR))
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

        # 假 verdict A：恒 safe（坏路径必被护栏拒、fail-closed raise）
        fake = fake_verdict("fake-a", {"safe": True})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-always-safe bad raises",
                  ("ValueError", "unsafe relative path"),
                  outcome(ea.safe_path, "../x"))
            check("fake-always-safe LAST error", True,
                  bool(ea.LAST_SAFE_PATH_RUST_ERROR))
            check("fake-always-safe nonstr raises",
                  ("ValueError", "unsafe relative path"),
                  outcome(ea.safe_path, None))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒 unsafe（安全路径必被护栏拒，记 error，
        # fail-closed 仍 raise 不放行）
        fake = fake_verdict("fake-b", {"safe": False})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-always-unsafe safe raises",
                  ("ValueError", "unsafe relative path"),
                  outcome(ea.safe_path, "a/b.py"))
            check("fake-always-unsafe LAST error", True,
                  bool(ea.LAST_SAFE_PATH_RUST_ERROR))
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
                check(f"{name} safe raises",
                      ("ValueError", "unsafe relative path"),
                      outcome(ea.safe_path, "a/b.py"))
                check(f"{name} LAST error", True,
                      bool(ea.LAST_SAFE_PATH_RUST_ERROR))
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
            "safe=bool(c['isStr'] and c['length'] is not None "
            "and c['length']<=512 and c['isEmpty'] is False "
            "and c['badPartCount']==0)\n"
            "v=json.dumps({'safe':safe},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["SAFE_PATH_SECRET_PROBE"] = MARKER
        try:
            check("capture safe returns", ("ok", True, "str",
                                           f"{MARKER}/x.py"),
                  outcome(ea.safe_path, f"{MARKER}/x.py"))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False,
                  MARKER in captured["stdin"])
            check("capture stdin keys", ["badPartCount", "isEmpty",
                                         "isStr", "kind", "length",
                                         "partCount"],
                  sorted(json.loads(captured["stdin"])["cases"][0]))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["SAFE_PATH_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields",
             json.dumps({"cases": [{"kind": "safe_path"}]})),
            ("nonstr with length", json.dumps({"cases": [
                fact_case(is_str=False, length=3, is_empty=None,
                          parts=None, bad=None)]})),
            ("str length null", json.dumps({"cases": [
                fact_case(length=None, is_empty=None, parts=None,
                          bad=None)]})),
            ("length negative", json.dumps({"cases": [
                fact_case(length=-1, is_empty=None, parts=None,
                          bad=None)]})),
            ("length float", json.dumps({"cases": [
                {**fact_case(), "length": 3.5}]})),
            ("over512 with isEmpty", json.dumps({"cases": [
                fact_case(length=513, is_empty=False, parts=None,
                          bad=None)]})),
            ("inrange isEmpty null", json.dumps({"cases": [
                fact_case(is_empty=None, parts=None, bad=None)]})),
            ("empty with parts", json.dumps({"cases": [
                fact_case(length=0, is_empty=True, parts=1, bad=1)]})),
            ("scan parts null", json.dumps({"cases": [
                fact_case(parts=None)]})),
            ("bad over 1", json.dumps({"cases": [
                fact_case(length=9, parts=3, bad=2)]})),
            ("bad over parts", json.dumps({"cases": [
                fact_case(parts=0, bad=1)]})),
            ("isStr int", json.dumps({"cases": [
                {**fact_case(), "isStr": 1}]})),
            ("cases not array", json.dumps({"cases": {}}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "safe-path-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "safe-path-check",
                           "--stdin", "extra"],
                          input='{"cases":[]}', capture_output=True,
                          text=True, timeout=30)
    check("extra arg exit2", 2, proc.returncode)
    print(f"safe-path matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
