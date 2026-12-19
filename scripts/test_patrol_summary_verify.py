#!/usr/bin/env python3
"""patrol_summary_verify 免费池7接入测试（待刑部审）。

覆盖：正常摘要判定不变、非字符串 summary 经 safe_text 按空摘要判错不崩、
超长坏行摘录经 truncate_text 以省略号结尾且不超限（含恰上限/上限+1
临界与中文多字节）、CLI --json 附加 summary_size 且 exit 码不变、
文本模式输出不变、跨 cwd 运行导入成立。
"""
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

print(f"{'PASS' if not bad else 'FAIL'} {total - bad}/{total}")
sys.exit(1 if bad else 0)
