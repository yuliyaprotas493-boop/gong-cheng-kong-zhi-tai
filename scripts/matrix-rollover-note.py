#!/usr/bin/env python3
"""rollover validate_note 非空闸判定矩阵：Rust
rollover-note-check 单判定 vs Python oracle（加速
Rust28，工部施工待刑部独立审；真派证据见前端证据文件）。

背景：backend/orca/rollover.py validate_note（空回
(False, ["说明为空"])；NOTE_SECTIONS 四节缺节按序；
去 HTML 注释后 strip 长度 <80 正文不足在后）迁 Rust
（backend/core-rust/src/rollover_note.rs kind note），
薄壳只提取布尔/数值事实保 oracle 访问顺序（说明原文/
路径/密钥不入 stdin，env 仅 PATH）；注释剥离与
bodyLen 计算留 Python。原判定留 validate_note_python
作 oracle/回滚（ROLLOVER_NOTE_RUST_CHECK=0 纯 Python
降级非等价明标）。提案/注入/cycle 留 Python 明标未迁。
本矩阵验：
1. 等价：文本变体网格公共名 Rust 路径 vs oracle 结果
   （ok 类型+errs 逐字）/异常类型+文案逐字相等，含
   空/纯空白/None 等非 str 异常形、四节各缺/全缺/齐、
   注释剥离、79/80/81 边界、节名子串、重复节；事实
   case 直连 Rust vs 独立 oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、返回 (False, [明确错误串]) 绝不放行
   且 LAST_RUST_ERROR 非空，不造绿。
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
import rollover as rv

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
SECS = rv.NOTE_SECTIONS
FACTS = list(rv._NOTE_FACTS)


def check(label, expected, got):
    global pool
    pool += 1
    if expected != got or type(expected) is not type(got):
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def pick(items, quick_n):
    return items[:quick_n] if QUICK else items


def outcome(fn):
    try:
        value = fn()
        ok, errs = value
        # 带类型名：ok 须恰 bool、errs 逐字
        return ("ok", type(value).__name__, type(ok).__name__, ok,
                type(errs).__name__, list(errs))
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def note(secs_present=(True, True, True, True), filler=200, extra=""):
    """按节开关拼说明；filler 为正文填充字数（节名本身也计正文）。"""
    parts = [sec for sec, on in zip(SECS, secs_present) if on]
    return "\n".join(parts) + "\n" + "甲" * filler + extra


def variants():
    out = []

    def add(label, text):
        out.append((label, text))

    # 空/纯空白/非 str 异常形（oracle 行为保真）
    for label, text in [
            ("empty", ""), ("spaces", "   "), ("newlines", "\n\t \r\n"),
            ("none", None), ("zero", 0), ("false", False),
            ("empty-list", []), ("empty-dict", {}), ("zero-float", 0.0),
            ("empty-bytes", b""), ("one", 1), ("true", True),
            ("list1", [1]), ("dict1", {"a": 1}), ("bytes", b"x"),
            ("float", 0.5)]:
        add(label, text)
    # 四节各缺/全缺/齐（足量正文，只缺节错）
    for i in range(4):
        present = [True] * 4
        present[i] = False
        add(f"missing-sec{i + 1}", note(tuple(present)))
    add("missing-all", note((False,) * 4))
    add("all-present", note())
    # 缺节组合网格（短正文：缺节序+正文不足在后）
    for combo in itertools.product([True, False], repeat=4):
        add(f"combo-{''.join('1' if c else '0' for c in combo)}",
            note(combo, filler=3))
    # 79/80/81 边界：四节齐时节名总长固定，填充补足到目标总长
    base = "\n".join(SECS)
    for target in (78, 79, 80, 81, 82):
        text = base + "甲" * max(0, target - len(base))
        # base 本身 >80 时改用无节纯填充测正文线
        add(f"boundary-{target}", "甲" * target)
        add(f"boundary-secs-{target}", text)
    # 注释剥离：注释内字数不计、节名在注释内仍算 present（子串口径）
    add("comment-only", "<!-- " + "甲" * 200 + " -->")
    add("comment-secs-inside", "<!--\n" + "\n".join(SECS) + "\n-->" + "甲" * 10)
    add("comment-secs-inside-long",
        "<!--\n" + "\n".join(SECS) + "\n-->\n" + note(filler=200))
    add("comment-multiline", note(filler=10) + "\n<!--\n" + "乙" * 300 + "\n-->")
    add("comment-unclosed", note(filler=10) + "\n<!-- " + "乙" * 300)
    add("comment-nested-ish", "<!-- a <!-- b --> " + "甲" * 100)
    add("comment-between-secs",
        SECS[0] + "<!--x-->" + "\n".join(SECS[1:]) + "甲" * 200)
    add("comment-empty", "<!---->" + note())
    add("comment-strip-pad", "  <!--x-->  " + "甲" * 79 + "  ")
    # 节名子串：嵌在行内/前缀粘连/缺空格/多空格/改字均按子串口径
    add("sec-inline", "前缀" + " ".join(SECS) + "后缀" + "甲" * 200)
    add("sec-no-space", "\n".join(s.replace("## ", "##") for s in SECS)
        + "甲" * 200)
    add("sec-extra-space", "\n".join(s.replace("## ", "##  ") for s in SECS)
        + "甲" * 200)
    add("sec-partial", "## 1. 现\n## 2. 下一步\n" + "甲" * 200)
    add("sec-reordered", "\n".join(reversed(SECS)) + "\n" + "甲" * 200)
    add("sec-duplicated", "\n".join(SECS + SECS) + "\n" + "甲" * 200)
    add("sec-duplicated-one", SECS[0] + "\n" + SECS[0] + "\n" + "甲" * 200)
    # 正文口径：首尾空白不计、内部空白计、Unicode 字数
    add("pad-spaces", "   " + "甲" * 79 + "   ")
    add("pad-spaces-80", "   " + "甲" * 80 + "   ")
    add("inner-spaces", "甲 " * 40)
    add("emoji-79", "🙂" * 79)
    add("emoji-80", "🙂" * 80)
    add("mixed-short", "短说明")
    add("marker-note", note(extra="\n" + MARKER))
    return out


def fact_case(empty=False, present=(True, True, True, True), body=80):
    case = {"kind": "note", "textEmpty": empty, "bodyLen": body}
    for name, on in zip(FACTS, present):
        case[name] = on
    return case


def oracle_verdict(case):
    if case["textEmpty"]:
        return json.dumps({"ok": False, "errs": ["说明为空"]},
                          ensure_ascii=False, separators=(",", ":"))
    errs = [f"缺节: {sec}" for name, sec in zip(FACTS, SECS)
            if not case[name]]
    if case["bodyLen"] < rv.MIN_NOTE_CHARS:
        errs.append(f"正文仅{case['bodyLen']}字，"
                    f"不足{rv.MIN_NOTE_CHARS}字线")
    return json.dumps({"ok": not errs, "errs": errs},
                      ensure_ascii=False, separators=(",", ":"))


def run_bin(payload):
    return subprocess.run([str(BIN), "rollover-note-check", "--stdin"],
                          input=payload, capture_output=True, text=True,
                          timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP rollover-note matrix: binary missing {BIN}")
        return 1
    # 常量口径锚定（Rust 侧同值，改常量须两边同改）
    check("sections const",
          ("## 1. 现状", "## 2. 下一步", "## 3. 仍有效的决定与规则",
           "## 4. 路径/分支/主机"), tuple(SECS))
    check("min chars const", 80, rv.MIN_NOTE_CHARS)
    vs = variants()
    # 1. 等价网格
    for label, text in pick(vs, 40):
        check(f"equiv {label}",
              outcome(lambda: rv.validate_note_python(text)),
              outcome(lambda: rv.validate_note(text)))
    # 事实 case 直连 Rust vs 独立 oracle
    cases = [fact_case(empty=True, present=(None,) * 4, body=None)]
    for combo in itertools.product([True, False], repeat=4):
        for body in (0, 79, 80, 81, 400):
            cases.append(fact_case(present=combo, body=body))
    for case in pick(cases, 12):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["ROLLOVER_NOTE_RUST_CHECK"] = "0"
    try:
        for label, text in pick(vs, 20):
            check(f"rollback {label}",
                  outcome(lambda: rv.validate_note_python(text)),
                  outcome(lambda: rv.validate_note(text)))
    finally:
        del os.environ["ROLLOVER_NOTE_RUST_CHECK"]

    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp)
        # 3. fail-closed：缺二进制（全好也拒、错误串明确）
        os.environ["CONSOLE_CORE_BIN"] = str(root_dir / "nope")
        try:
            ok, errs = rv.validate_note(note())
            check("missing-bin ok", False, ok)
            check("missing-bin errs explicit", True,
                  len(errs) == 1 and "拒绝注入" in errs[0]
                  and "binary_missing" in errs[0])
            check("missing-bin LAST_RUST_ERROR", True,
                  bool(rv.LAST_RUST_ERROR))
            # 空说明在缺二进制时也不放行（仍拒，不回 ok）
            ok, _errs = rv.validate_note("")
            check("missing-bin empty still rejected", False, ok)
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root_dir / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        # 假 verdict A：恒放行（半成品必拒）
        fake = write_fake("fake-a",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'ok':True,'errs':[]},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            ok, errs = rv.validate_note("短")
            check("fake-verdict always-ok rejected", False, ok)
            check("fake-verdict errs explicit", True,
                  len(errs) == 1 and "拒绝注入" in errs[0])
            check("fake-verdict LAST_RUST_ERROR", True,
                  bool(rv.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒空错（全好必被护栏拒，记 error）
        fake = write_fake("fake-b",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'ok':False,'errs':['说明为空']},"
            "ensure_ascii=False,separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            ok, _errs = rv.validate_note(note())
            check("fake-verdict always-empty rejected", False, ok)
            check("fake-verdict B LAST_RUST_ERROR", True,
                  bool(rv.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 无 marker 原文
        cap_out = root_dir / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "case=json.loads(raw)['cases'][0]\n"
            "errs=[]\n"
            "secs=['## 1. 现状','## 2. 下一步','## 3. 仍有效的决定与规则',"
            "'## 4. 路径/分支/主机']\n"
            "names=['sec1Present','sec2Present','sec3Present','sec4Present']\n"
            "errs=['缺节: '+s for n,s in zip(names,secs) if not case[n]]\n"
            "errs=errs+([f\"正文仅{case['bodyLen']}字，不足80字线\"]"
            " if case['bodyLen']<80 else [])\n"
            "v=json.dumps({'ok':not errs,'errs':errs},"
            "ensure_ascii=False,separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["ROLLOVER_NOTE_SECRET_PROBE"] = MARKER
        try:
            ok, errs = rv.validate_note(note(extra="\n" + MARKER))
            check("capture ok", (True, []), (ok, errs))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False,
                  MARKER in captured["stdin"])
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["ROLLOVER_NOTE_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields", json.dumps({"cases": [{"kind": "note"}]})),
            ("empty with facts", json.dumps({"cases": [
                fact_case(empty=True)]})),
            ("empty with bodylen", json.dumps({"cases": [
                fact_case(empty=True, present=(None,) * 4, body=0)]})),
            ("nonempty null secs", json.dumps({"cases": [
                fact_case(present=(None,) * 4)]})),
            ("nonempty null bodylen", json.dumps({"cases": [
                fact_case(body=None)]})),
            ("bodylen negative", json.dumps({"cases": [
                fact_case(body=-1)]})),
            ("bodylen fractional", json.dumps({"cases": [
                fact_case(body=79.5)]})),
            ("bodylen string", json.dumps({"cases": [
                fact_case(body="80")]})),
            ("textempty string", json.dumps({"cases": [
                {**fact_case(), "textEmpty": "yes"}]}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "rollover-note-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"rollover-note matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
