#!/usr/bin/env python3
"""acp_conversation_store _safe_session_id 会话标识校验判定矩阵：
Rust session-id-check 单判定 vs Python oracle
（加速Rust33 工部施工待刑部独立审，本地未推云端；
真派证据见前端证据文件）。

背景：backend/orca/acp_conversation_store.py _safe_session_id
（非 str/空 required、UTF-8 strict 编码失败
invalid_utf8、字节长>512 too_large、控制字符
control、否则返回原串；四档错误同为
StoreError('session_id_invalid')）迁 Rust（backend/core-rust/
src/session_id.rs kind session_id），薄壳只提取
布尔/钳制数值事实保 oracle 短路顺序（标识原文/路径/
密钥不入 stdin，env 仅 PATH）；私有目录/文件
读写、状态校验与锁逻辑留 Python。原判定留
_safe_session_id_python 作 oracle/回滚
（SESSION_ID_RUST_CHECK=0 纯 Python 降级非等价
明标）。本矩阵验：
1. 等价：value 变体网格公共名 Rust 路径 vs oracle
   返回/异常类型+文案相等，含非 str 形态、空、代理对
   编码失败、512/513 字节临界（ASCII 与多字节
   凑临界）、控制字符全域 0..31/127（\\n\\t 亦拒）、
   超限+控制短路、str 子类；事实 case 直连 Rust vs
   独立复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、raise StoreError('session_id_invalid')
   绝不放行且 LAST_SESSION_ID_RUST_ERROR
   非空，不造绿。
4. capture：子进程 env 仅 PATH；stdin 恰六键、无
   marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二
进制缺失/未接通 SKIP 明标非零退出，不造绿。
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import acp_conversation_store as acs

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
MAXB = acs.SESSION_ID_MAX_BYTES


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
        return ("ok", fn(value))
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


class StrSub(str):
    pass


def variants():
    """(label, value) 列表。"""
    out = []
    # 正常/多字节（\n\t 在本判定为控制字符，见 ctrl 全域）
    for v in ["x", "hello", "sess-01_ABC.xyz", "é", "中文文本",
              "🙂emoji", "a" * 100,
              "x" * (MAXB - 1), "x" * MAXB,
              "é" * (MAXB // 2), "é" * (MAXB // 2 - 1) + "xx",
              "中" * (MAXB // 3) + "x" * (MAXB % 3),
              StrSub("sub"), StrSub("x" * MAXB)]:
        out.append((f"ok {v[:12]!r} len={len(v)}", v))
    # 非 str / 空
    for v in ["", None, 0, 1, True, False, 1.5, b"text", ["x"],
              ("x",), {"t": "x"}, StrSub("")]:
        out.append((f"required {v!r}", v))
    # UTF-8 编码失败：孤代理对
    for v in ["\ud800", "\udfff", "a\ud800b", "\ud800" * 10,
              "x" * MAXB + "\ud800"]:
        out.append((f"invalid_utf8 {v[:8]!r}", v))
    # 超限：ASCII/多字节/超限带控制字符短路 too_large 先于 control
    for v in ["x" * (MAXB + 1), "x" * (MAXB * 3),
              "é" * (MAXB // 2 + 1), "é" * (MAXB // 2) + "x",
              "x" * MAXB + "\x00", "\x00" + "x" * MAXB,
              StrSub("x" * (MAXB + 1))]:
        out.append((f"too_large len={len(v)}", v))
    # 控制字符全域：0..31（含 \n\t）与 127，单字与夹带
    for code in list(range(32)) + [127]:
        ch = chr(code)
        out.append((f"ctrl {code}", ch))
        out.append((f"ctrl-mid {code}", f"a{ch}b"))
    # 恰上限带控制字符 control（未超限须扫）
    out.append(("ctrl-at-max", "x" * (MAXB - 1) + "\x00"))
    out.append(("ctrl-del", "a\x7fb"))
    return out


def fact_case(is_str=True, non_empty=True, utf8_ok=True,
              byte_size=5, has_control=False):
    return {"kind": "session_id", "isStr": is_str,
            "nonEmpty": non_empty, "utf8Ok": utf8_ok,
            "byteSize": byte_size, "hasControl": has_control}


def oracle_verdict(case):
    if not (case["isStr"] and case["nonEmpty"] is True):
        code, size = "required", None
    elif case["utf8Ok"] is not True:
        code, size = "invalid_utf8", None
    elif case["byteSize"] is None or case["byteSize"] > MAXB:
        code, size = "too_large", None
    elif case["hasControl"] is True:
        code, size = "control", None
    else:
        code, size = "ok", case["byteSize"]
    return json.dumps({"code": code, "size": size},
                      separators=(",", ":"))


def run_bin(payload):
    return subprocess.run([str(BIN), "session-id-check", "--stdin"],
                          input=payload, capture_output=True, text=True,
                          timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP session-id matrix: binary missing {BIN}")
        return 1
    vs = variants()
    # 1. 等价网格（每例一次 spawn，quick 取确定性子集）
    for label, v in pick(vs, 70):
        expected = outcome(acs._safe_session_id_python, v)
        got = outcome(acs._safe_session_id, v)
        check(f"equiv {label}", expected, got)
    # 事实 case 直连 Rust vs 独立 oracle
    cases = [fact_case(is_str=False, non_empty=None, utf8_ok=None,
                       byte_size=None, has_control=None),
             fact_case(non_empty=False, utf8_ok=None,
                       byte_size=None, has_control=None),
             fact_case(utf8_ok=False, byte_size=None,
                       has_control=None),
             fact_case(byte_size=MAXB + 1, has_control=None),
             fact_case(has_control=True)]
    for size in (1, 2, 100, MAXB - 1, MAXB):
        cases.append(fact_case(byte_size=size))
        cases.append(fact_case(byte_size=size, has_control=True))
    for case in pick(cases, 15):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {case}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["SESSION_ID_RUST_CHECK"] = "0"
    try:
        for label, v in pick(vs, 40):
            expected = outcome(acs._safe_session_id_python, v)
            got = outcome(acs._safe_session_id, v)
            check(f"rollback {label}", expected, got)
    finally:
        del os.environ["SESSION_ID_RUST_CHECK"]

    err = ("StoreError", "session_id_invalid")
    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp)
        # 3. fail-closed：缺二进制（合法文本也绝不放行）
        os.environ["CONSOLE_CORE_BIN"] = str(root_dir / "nope")
        try:
            check("missing-bin valid raises", err,
                  outcome(acs._safe_session_id, "hello"))
            check("missing-bin LAST error", True,
                  bool(acs.LAST_SESSION_ID_RUST_ERROR))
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

        # 假 verdict A：恒 ok（非法文本必被护栏拒）
        fake = fake_verdict("fake-a", {"code": "ok", "size": 5})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-always-ok control raises", err,
                  outcome(acs._safe_session_id, "a\x00b"))
            check("fake-always-ok LAST error", True,
                  bool(acs.LAST_SESSION_ID_RUST_ERROR))
            check("fake-always-ok empty raises", err,
                  outcome(acs._safe_session_id, ""))
            check("fake-always-ok toolarge raises", err,
                  outcome(acs._safe_session_id, "x" * (MAXB + 1)))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒 required（合法文本必被护栏拒记 error）
        fake = fake_verdict("fake-b",
                            {"code": "required", "size": None})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-always-required valid raises", err,
                  outcome(acs._safe_session_id, "hello"))
            check("fake-always-required LAST error", True,
                  bool(acs.LAST_SESSION_ID_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict C：ok 但 size 错（合法文本必被护栏拒）
        fake = fake_verdict("fake-c", {"code": "ok", "size": 999})
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-wrong-size valid raises", err,
                  outcome(acs._safe_session_id, "hello"))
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
                      outcome(acs._safe_session_id, "hello"))
                check(f"{name} LAST error", True,
                      bool(acs.LAST_SESSION_ID_RUST_ERROR))
            finally:
                del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 恰六键无 marker 原文
        cap_out = root_dir / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "c=json.loads(raw)['cases'][0]\n"
            "code,size=('required',None) if not (c['isStr'] and "
            "c['nonEmpty'] is True) else "
            "('invalid_utf8',None) if c['utf8Ok'] is not True else "
            "('too_large',None) if c['byteSize']>512 else "
            "('control',None) if c['hasControl'] is True else "
            "('ok',c['byteSize'])\n"
            "v=json.dumps({'code':code,'size':size},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["SESSION_ID_SECRET_PROBE"] = MARKER
        try:
            check("capture valid returns", ("ok", MARKER),
                  outcome(acs._safe_session_id, MARKER))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False,
                  MARKER in captured["stdin"])
            check("capture stdin keys",
                  ["byteSize", "hasControl", "isStr", "kind",
                   "nonEmpty", "utf8Ok"],
                  sorted(json.loads(captured["stdin"])["cases"][0]))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["SESSION_ID_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields",
             json.dumps({"cases": [{"kind": "session_id"}]})),
            ("nonstr with nonEmpty", json.dumps({"cases": [
                fact_case(is_str=False, utf8_ok=None,
                          byte_size=None, has_control=None)]})),
            ("empty with utf8Ok", json.dumps({"cases": [
                fact_case(non_empty=False, byte_size=None,
                          has_control=None)]})),
            ("utf8Ok null", json.dumps({"cases": [
                fact_case(utf8_ok=None, byte_size=None,
                          has_control=None)]})),
            ("utf8 fail with byteSize", json.dumps({"cases": [
                fact_case(utf8_ok=False, has_control=None)]})),
            ("encoded byteSize null", json.dumps({"cases": [
                fact_case(byte_size=None, has_control=None)]})),
            ("toolarge with hasControl", json.dumps({"cases": [
                fact_case(byte_size=MAXB + 1)]})),
            ("within hasControl null", json.dumps({"cases": [
                fact_case(has_control=None)]})),
            ("byteSize over clamp", json.dumps({"cases": [
                fact_case(byte_size=MAXB + 2, has_control=None)]})),
            ("byteSize zero", json.dumps({"cases": [
                fact_case(byte_size=0)]})),
            ("byteSize float", json.dumps({"cases": [
                {**fact_case(), "byteSize": 5.5}]})),
            ("isStr int", json.dumps({"cases": [
                {**fact_case(), "isStr": 1}]})),
            ("cases not array", json.dumps({"cases": {}}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "session-id-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "session-id-check",
                           "--stdin", "extra"],
                          input='{"cases":[]}', capture_output=True,
                          text=True, timeout=30)
    check("extra arg exit2", 2, proc.returncode)
    print(f"session-id matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
