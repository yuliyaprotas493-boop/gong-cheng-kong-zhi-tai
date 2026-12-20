#!/usr/bin/env python3
"""patrol_summary_verify 免费池7接入测试（待刑部审）。

覆盖：正常摘要判定不变、非字符串 summary 经 safe_text 按空摘要判错不崩、
超长坏行摘录经 truncate_text 以省略号结尾且不超限（含恰上限/上限+1
临界与中文多字节）、CLI --json 附加 summary_size 且 exit 码不变、
文本模式输出不变、跨 cwd 运行导入成立。
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patrol_summary_verify as psv  # noqa: E402

GOOD = ("ensure_watch exit=0 anchors=221652=ok,223152=ok\n"
        "patrol_attribution exit=0 verdict=ok anchor=223152 "
        "fail_steps=none biz_steps=none unknown_steps=none")
ANCHOR = "223152"
SCRIPT = Path(__file__).resolve().parent / "patrol_summary_verify.py"

bad = 0
total = 0


def chk(name, cond):
    global bad, total
    total += 1
    if not cond:
        bad += 1
        print(f"FAIL {name}")


# 正常/空/None 判定不变
chk("good ok", psv.verify(GOOD, ANCHOR) == (True, []))
chk("empty fail", psv.verify("", ANCHOR)[0] is False)
chk("none fail", psv.verify(None, ANCHOR)[0] is False)
# 非字符串经 safe_text 按空摘要判错、不崩（原 AttributeError）
for v in (123, ["x"], {"a": 1}, True, 1.5):
    ok, errs = psv.verify(v, ANCHOR)
    chk(f"non-str {type(v).__name__} fail no crash",
        ok is False and any("摘要为空" in e for e in errs))

# 超长坏行摘录：truncate_text 上限含省略号
def excerpt(summary, prefix):
    _, errs = psv.verify(summary, ANCHOR)
    hit = [e for e in errs if e.startswith(prefix)]
    return hit[0].split(": ", 1)[1] if hit else None

long_ensure = "ensure_watch " + "x" * 300
ex = excerpt(long_ensure, "ensure_watch 行格式不合定式")
chk("ensure excerpt len<=120 ellipsis", ex is not None and len(ex) == 120
    and ex.endswith("…"))
long_patrol = "patrol_attribution " + "y" * 300
ex = excerpt(long_patrol, "patrol_attribution 行格式不合定式")
chk("patrol excerpt len<=160 ellipsis", ex is not None and len(ex) == 160
    and ex.endswith("…"))
# 临界：恰 120 字坏行不截断、无省略号；121 字截为 119+…
line120 = "ensure_watch " + "x" * (120 - len("ensure_watch "))
ex = excerpt(line120, "ensure_watch 行格式不合定式")
chk("exactly120 untruncated", ex == line120)
line121 = line120 + "x"
ex = excerpt(line121, "ensure_watch 行格式不合定式")
chk("121 truncated", ex is not None and len(ex) == 120 and ex.endswith("…")
    and ex[:119] == line121[:119])
# 中文多字节按字符截断不切坏
line_cn = "ensure_watch " + "巡" * 200
ex = excerpt(line_cn, "ensure_watch 行格式不合定式")
chk("cn excerpt chars", ex is not None and len(ex) == 120
    and ex.endswith("…") and ex[13:20] == "巡" * 7)

# CLI：--json 附加 summary_size、exit 不变；文本模式不变；跨 cwd
def run(args, cwd=None):
    return subprocess.run([sys.executable, str(SCRIPT)] + args,
                          capture_output=True, text=True, cwd=cwd)

r = run(["--anchor", ANCHOR, "--summary-text", GOOD, "--json"])
doc = json.loads(r.stdout)
chk("cli json ok exit0", r.returncode == 0 and doc["ok"] is True
    and doc["errors"] == [] and doc["anchor"] == ANCHOR)
chk("cli json summary_size", doc.get("summary_size", "").endswith("B")
    and doc["summary_size"] == f"{len(GOOD.encode('utf-8'))}B")
r = run(["--anchor", ANCHOR, "--summary-text", "junk", "--json"])
doc = json.loads(r.stdout)
chk("cli json bad exit1", r.returncode == 1 and doc["ok"] is False
    and doc.get("summary_size") == "4B")
r = run(["--anchor", ANCHOR, "--summary-text", GOOD])
chk("cli text ok unchanged", r.returncode == 0
    and r.stdout == "ok 双定式行齐且自洽\n")
r = run(["--anchor", ANCHOR, "--summary-text", "junk"])
chk("cli text fail unchanged", r.returncode == 1
    and r.stdout.startswith("FAIL "))
with tempfile.TemporaryDirectory() as td:
    r = run(["--anchor", ANCHOR, "--summary-text", GOOD, "--json"], cwd=td)
    chk("cli cross-cwd import", r.returncode == 0
        and json.loads(r.stdout)["ok"] is True)

# 免费池15 调用方韧性回归：anchor 非字符串不抛 TypeError
for v in (223152, True, ["223152"], b"223152", float("nan"), {"a": 1}):
    ok, errs = psv.verify(GOOD, v)
    chk(f"anchor non-str {type(v).__name__} fail no crash",
        ok is False and errs == ["anchor 须为 HHMMSS 六位"])
# 超长步号 token：不撞 int 4300 位上限、错误摘录截断不超长
def patrol_with_steps(steps):
    return GOOD.replace("fail_steps=none", f"fail_steps={steps}").replace(
        "exit=0 verdict=ok", "exit=1 verdict=mechanism_failed")
for digits in (100, 4000, 5000, 100000):
    ok, errs = psv.verify(patrol_with_steps("9" * digits), ANCHOR)
    chk(f"huge step {digits} fail bounded",
        ok is False and any("不在域" in e and len(e) <= 170
                            and (digits <= 120 or "…" in e) for e in errs))
ok, errs = psv.verify(patrol_with_steps("0" + "9" * 5000), ANCHOR)
chk("huge step leading-zero", ok is False
    and any("前导零" in e and len(e) <= 170 for e in errs))
ok, errs = psv.verify(patrol_with_steps("9" * 5000 + "," + "9" * 5000), ANCHOR)
chk("huge step duplicate detected", ok is False
    and any("步号在三表中重复" in e for e in errs))
ok, errs = psv.verify(patrol_with_steps("9" * 5000 + "," + "8" * 5000), ANCHOR)
chk("distinct huge steps no false duplicate", ok is False
    and not any("步号在三表中重复" in e for e in errs))
ok, errs = psv.verify(patrol_with_steps("0" * 5000 + "1,1"), ANCHOR)
chk("huge leading-zero value duplicate with 1", ok is False
    and any("前导零" in e for e in errs)
    and any("步号在三表中重复" in e for e in errs))
# 孤代理字符：判定不变、摘录替换 U+FFFD、main --json 不抛编码错
chk("surrogate extra line still ok",
    psv.verify(GOOD + "\n\ud800", ANCHOR) == (True, []))
ok, errs = psv.verify("ensure_watch \ud800" + "x" * 300, ANCHOR)
chk("surrogate excerpt replaced encodable", ok is False
    and any("\ufffd" in e for e in errs)
    and json.dumps({"errors": errs}, ensure_ascii=False).encode("utf-8"))
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = psv.main(["--anchor", ANCHOR, "--summary-text",
                   GOOD + "\n\ud800", "--json"])
chk("main json surrogate no crash", rc == 0
    and json.loads(buf.getvalue())["ok"] is True)

# 免费池16：--summary-file 非法字节/读失败回既有错误口径 exit2、
# 不抛 traceback、不假绿（原 UnicodeDecodeError 漏捕 exit1+traceback）
with tempfile.TemporaryDirectory() as td:
    badf = Path(td) / "bad.bin"
    badf.write_bytes(b"\xff\xfe invalid \x80")
    for extra in ([], ["--json"]):
        r = run(["--anchor", ANCHOR, "--summary-file", str(badf)] + extra)
        chk(f"illegal-bytes {extra} exit2 no traceback",
            r.returncode == 2 and r.stdout == ""
            and "读摘要文件失败" in r.stderr
            and "can't decode" in r.stderr
            and "Traceback" not in r.stderr)
    r = run(["--anchor", ANCHOR, "--summary-file", str(Path(td) / "nope")])
    chk("missing file exit2 unchanged", r.returncode == 2
        and "读摘要文件失败" in r.stderr and "Traceback" not in r.stderr)
    goodf = Path(td) / "good.txt"
    goodf.write_text(GOOD, encoding="utf-8")
    r = run(["--anchor", ANCHOR, "--summary-file", str(goodf)])
    chk("good file exit0 unchanged", r.returncode == 0
        and r.stdout == "ok 双定式行齐且自洽\n")

print(f"{'PASS' if not bad else 'FAIL'} {total - bad}/{total}")
sys.exit(1 if bad else 0)
