#!/usr/bin/env python3
"""acp_images _dimensions 图片宽高范围判定矩阵：
Rust image-dimensions-check 单判定 vs Python oracle
（加速Rust31 工部施工待刑部独立审，本地未推云端；
真派证据见前端证据文件）。

背景：backend/orca/acp_images.py _dimensions（type
精确 int（bool/子类排除）且 1..8192 且乘积
<=20_000_000 否则 raise ImageInputError，返回
(width,height)）迁 Rust（backend/core-rust/src/
image_dimensions.rs kind image_dimensions），薄壳只
提取布尔/钳制数值事实保 oracle 短路顺序（图片字节/
路径/密钥不入 stdin，env 仅 PATH）；PNG/JPEG 解析与
文件读取留 Python。原判定留 _dimensions_python 作
oracle/回滚（IMAGE_DIMENSIONS_RUST_CHECK=0 纯 Python
降级非等价明标）。本矩阵验：
1. 等价：(width,height) 变体网格公共名 Rust 路径 vs
   oracle 返回/异常类型+文案相等，含非精确 int 形态
   （bool/float/str/None/int 子类）、1/8192 边界、
   0/负/8193、巨大 int 钳制、乘积临界
   4472^2/4473*4472/8192^2；事实 case 直连 Rust vs
   独立复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、raise 同一 ImageInputError 绝不放行
   且 LAST_IMAGE_DIMENSIONS_RUST_ERROR 非空，不造绿。
4. capture：子进程 env 仅 PATH；stdin 恰五键、无
   marker 原文。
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
import acp_images as ai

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


def outcome(fn, width, height):
    try:
        result = fn(width, height)
        return ("ok", result[0] is width, result[1] is height,
                type(result[0]).__name__, type(result[1]).__name__)
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


class IntSub(int):
    pass


def variants():
    """(label, width, height) 列表。"""
    out = []
    # 数值网格：边界/钳制哨兵/乘积临界 × 对称位置
    nums = [-10**30, -8193, -2, -1, 0, 1, 2, 100, 2441, 2442,
            4472, 4473, 8191, 8192, 8193, 10**30]
    for w, h in itertools.product(nums, nums):
        out.append((f"num {w}x{h}", w, h))
    # 乘积恰临界：5000*4000=20_000_000 放行、5000*4001 超
    for w, h in [(5000, 4000), (4000, 5000), (5000, 4001),
                 (8192, 2441), (8192, 2442), (2441, 8192),
                 (2442, 8192), (1, 8192), (8192, 1), (8192, 8192)]:
        out.append((f"product {w}x{h}", w, h))
    # 非精确 int 形态 × 位置（bool 是 int 子类须排除）
    bads = [True, False, 1.0, 800.5, float("nan"), float("inf"),
            "800", None, b"800", [800], (800,), {"w": 800},
            IntSub(800), IntSub(1)]
    for bad in bads:
        out.append((f"bad-width {bad!r}", bad, 600))
        out.append((f"bad-height {bad!r}", 800, bad))
        out.append((f"bad-both {bad!r}", bad, bad))
    # width 非精确短路：height 形态不影响结果
    out.append(("bad-width-huge-height", "x", 10**30))
    out.append(("huge-width-bad-height", 10**30, "x"))
    return out


def fact_case(w_exact=True, h_exact=True, w=800, h=600):
    return {"kind": "image_dimensions", "widthExactInt": w_exact,
            "heightExactInt": h_exact, "width": w, "height": h}


def oracle_verdict(case):
    valid = bool(case["widthExactInt"]
                 and case["heightExactInt"] is True
                 and case["width"] is not None
                 and case["height"] is not None
                 and 1 <= case["width"] <= 8192
                 and 1 <= case["height"] <= 8192
                 and case["width"] * case["height"] <= 20_000_000)
    return json.dumps({"valid": valid}, separators=(",", ":"))


def run_bin(payload):
    return subprocess.run([str(BIN), "image-dimensions-check", "--stdin"],
                          input=payload, capture_output=True, text=True,
                          timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP image-dimensions matrix: binary missing {BIN}")
        return 1
    vs = variants()
    # 1. 等价网格（每例一次 spawn，quick 取确定性子集）
    for label, w, h in pick(vs, 90):
        expected = outcome(ai._dimensions_python, w, h)
        got = outcome(ai._dimensions, w, h)
        check(f"equiv {label}", expected, got)
    # 事实 case 直连 Rust vs 独立 oracle
    cases = [fact_case(w_exact=False, h_exact=None, w=None, h=None),
             fact_case(h_exact=False, w=None, h=None)]
    for w, h in itertools.product(
            (-1, 0, 1, 4472, 4473, 8192, 8193),
            (-1, 0, 1, 4472, 5000, 8192, 8193)):
        cases.append(fact_case(w=w, h=h))
    for case in pick(cases, 20):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {case}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["IMAGE_DIMENSIONS_RUST_CHECK"] = "0"
    try:
        for label, w, h in pick(vs, 40):
            expected = outcome(ai._dimensions_python, w, h)
            got = outcome(ai._dimensions, w, h)
            check(f"rollback {label}", expected, got)
    finally:
        del os.environ["IMAGE_DIMENSIONS_RUST_CHECK"]

    err = ("ImageInputError", "image_dimensions_out_of_range")
    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp)
        # 3. fail-closed：缺二进制（合法宽高也绝不放行）
        os.environ["CONSOLE_CORE_BIN"] = str(root_dir / "nope")
        try:
            check("missing-bin valid raises", err,
                  outcome(ai._dimensions, 800, 600))
            check("missing-bin LAST error", True,
                  bool(ai.LAST_IMAGE_DIMENSIONS_RUST_ERROR))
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

        # 假 verdict A：恒 valid（非法宽高必被护栏拒）
        fake = fake_verdict("fake-a", {"valid": True})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-always-valid bad raises", err,
                  outcome(ai._dimensions, 8192, 8192))
            check("fake-always-valid LAST error", True,
                  bool(ai.LAST_IMAGE_DIMENSIONS_RUST_ERROR))
            check("fake-always-valid nonint raises", err,
                  outcome(ai._dimensions, True, 600))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒 invalid（合法宽高必被护栏拒记 error）
        fake = fake_verdict("fake-b", {"valid": False})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-always-invalid valid raises", err,
                  outcome(ai._dimensions, 800, 600))
            check("fake-always-invalid LAST error", True,
                  bool(ai.LAST_IMAGE_DIMENSIONS_RUST_ERROR))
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
                check(f"{name} valid raises", err,
                      outcome(ai._dimensions, 800, 600))
                check(f"{name} LAST error", True,
                      bool(ai.LAST_IMAGE_DIMENSIONS_RUST_ERROR))
            finally:
                del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 恰五键无 marker
        cap_out = root_dir / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "c=json.loads(raw)['cases'][0]\n"
            "valid=bool(c['widthExactInt'] and "
            "c['heightExactInt'] is True and c['width'] is not None "
            "and c['height'] is not None and 1<=c['width']<=8192 "
            "and 1<=c['height']<=8192 and "
            "c['width']*c['height']<=20000000)\n"
            "v=json.dumps({'valid':valid},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["IMAGE_DIMENSIONS_SECRET_PROBE"] = MARKER
        try:
            check("capture valid returns",
                  ("ok", True, True, "int", "int"),
                  outcome(ai._dimensions, 800, 600))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False,
                  MARKER in captured["stdin"])
            check("capture stdin keys",
                  ["height", "heightExactInt", "kind", "width",
                   "widthExactInt"],
                  sorted(json.loads(captured["stdin"])["cases"][0]))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["IMAGE_DIMENSIONS_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields",
             json.dumps({"cases": [{"kind": "image_dimensions"}]})),
            ("width nonexact with heightExact", json.dumps({"cases": [
                fact_case(w_exact=False, h_exact=True, w=None, h=None)]})),
            ("width nonexact with width", json.dumps({"cases": [
                fact_case(w_exact=False, h_exact=None, w=5, h=None)]})),
            ("heightExact null", json.dumps({"cases": [
                fact_case(h_exact=None, w=None, h=None)]})),
            ("height nonexact with values", json.dumps({"cases": [
                fact_case(h_exact=False, w=5, h=5)]})),
            ("both exact width null", json.dumps({"cases": [
                fact_case(w=None)]})),
            ("width over clamp", json.dumps({"cases": [
                fact_case(w=8194)]})),
            ("width under clamp", json.dumps({"cases": [
                fact_case(w=-2)]})),
            ("width float", json.dumps({"cases": [
                {**fact_case(), "width": 5.5}]})),
            ("widthExactInt int", json.dumps({"cases": [
                {**fact_case(), "widthExactInt": 1}]})),
            ("cases not array", json.dumps({"cases": {}}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "image-dimensions-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "image-dimensions-check",
                           "--stdin", "extra"],
                          input='{"cases":[]}', capture_output=True,
                          text=True, timeout=30)
    check("extra arg exit2", 2, proc.returncode)
    print(f"image-dimensions matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
