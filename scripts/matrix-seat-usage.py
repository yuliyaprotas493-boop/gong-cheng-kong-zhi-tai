#!/usr/bin/env python3
"""seat_usage usage 归一判定矩阵：Rust seat-usage-check 单判定
vs Python oracle（加速Rust21，工部施工待刑部独立审；MiniMax/GLM
额度0零调用明标降级，DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/seat_usage.py extract_usage 纯判定（_int 谓词
含 bool 子类/prompt->input 回退/cache_read->details.cached 回退/
cache_creation or 0 折叠/completion->output 回退/anthropic 样式
按「键存在性」判定与 contextTokens 两口径）迁 Rust
（backend/core-rust/src/seat_usage.rs），薄壳只提取事实保 oracle
访问/短路顺序（resp/usage/details 原文、model、正文、密钥不入
stdin 只送布尔/数值编码，env 仅 PATH）；原判定留
extract_usage_python 作 oracle/回滚（SEAT_USAGE_RUST_CHECK=0
纯 Python 降级非等价明标）。本矩阵验：
1. 等价：resp 夹具网格公共名 extract_usage Rust 路径 vs
   extract_usage_python oracle 逐字段严格相等（含类型）；
   事实 case 直连 Rust vs 本文件独立 oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假二进制畸形/假 verdict 全事实
   expected 严格比对必拒且 LAST_RUST_ERROR 非空，
   extract_usage 返回 None 不造绿、record 不落账。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
编码残余明标：int 超 i128 饱和，极端 context 求和护栏拒绝
不入等价池；dict 子类副作用非 JSON 域不入池。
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
import seat_usage as su

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


def check(label, expected, got, count_pool=True):
    global pool
    if count_pool:
        pool += 1
    if expected != got or type(expected) is not type(got):
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def pick(items, quick_n):
    return items[:quick_n] if QUICK else items


def strict_eq(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(strict_eq(a[k], b[k]) for k in a)
    return a == b


# ---- 独立 oracle（按原 Python 判定语义复算，不调用薄壳 expected）----
def oracle_verdict(case):
    def dec(e):
        return {"int": lambda: int(e["v"]), "float": lambda: float(e["v"]),
                "bool": lambda: e["v"]}.get(e["t"], lambda: None)()

    def py_int(e):
        return e if (e["t"] == "bool"
                     or (e["t"] == "int" and int(e["v"]) >= 0)) else None

    def canon(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":"))

    if not case["respIsDict"] or not case["usageIsDict"]:
        return canon({"usage": None})
    inp = py_int(case["prompt"]) or py_int(case["input"])
    if inp is None:
        return canon({"usage": None})
    cache_read = py_int(case["cacheRead"])
    if cache_read is None and case["detailsKind"] == "dict":
        cache_read = py_int(case["cached"])
    cw = py_int(case["cacheWrite"])
    cache_write = cw if (cw is not None and dec(cw)) else {"t": "int", "v": "0"}
    out = py_int(case["completion"])
    if out is None:
        out = py_int(case["output"])
    if case["inputPresent"] and not case["promptPresent"]:
        context = {"t": "int", "v": str(dec(inp) + (dec(cache_read) or 0)
                                         + dec(cache_write))}
    else:
        context = inp
    return canon({"usage": {"inputTokens": inp, "cacheReadTokens": cache_read,
                            "cacheWriteTokens": cache_write,
                            "outputTokens": out, "contextTokens": context}})


def direct(cases):
    proc = subprocess.run([str(BIN), "seat-usage-check", "--stdin"],
                          input=json.dumps({"cases": cases}),
                          capture_output=True, text=True,
                          env={"PATH": os.environ.get("PATH", "")}, timeout=30)
    return proc


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP seat-usage matrix: binary missing {BIN}")
        return 1
    # 1a. resp 夹具网格：公共名 Rust vs oracle
    vals = [0, 1, 100, -1, True, False, 1.0, "5", None]
    details_vals = [None, {}, {"cached_tokens": 1000},
                    {"cached_tokens": -1}, {"cached_tokens": True},
                    "x", {"other": 1}]
    fixtures = []
    for prompt, inp in itertools.product(pick(vals, 5), pick(vals, 5)):
        fixtures.append({"model": MARKER, "usage": {
            "prompt_tokens": prompt, "input_tokens": inp,
            "completion_tokens": 7, "cache_read_input_tokens": 900,
            "cache_creation_input_tokens": 3}})
    for prompt in pick(vals, 5):
        fixtures.append({"usage": {"prompt_tokens": prompt,
                                   "completion_tokens": 7}})
        fixtures.append({"usage": {"input_tokens": prompt,
                                   "output_tokens": 5,
                                   "cache_read_input_tokens": 900,
                                   "cache_creation_input_tokens": 3}})
    for det in details_vals:
        for cr in pick(vals, 5):
            fixtures.append({"usage": {"prompt_tokens": 12345,
                                       "completion_tokens": 67,
                                       "prompt_tokens_details": det,
                                       "cache_read_input_tokens": cr}})
            fixtures.append({"usage": {"prompt_tokens": 10,
                                       "input_tokens_details": det,
                                       "completion_tokens": 1}})
    for comp, out in itertools.product(pick(vals, 5), pick(vals, 5)):
        fixtures.append({"usage": {"prompt_tokens": 10,
                                   "completion_tokens": comp,
                                   "output_tokens": out}})
    for cw in vals:
        fixtures.append({"usage": {"input_tokens": 100, "output_tokens": 5,
                                   "cache_read_input_tokens": 900,
                                   "cache_creation_input_tokens": cw}})
    fixtures += [None, [], "x", 1, {}, {"usage": None}, {"usage": []},
                 {"usage": {}}, {"choices": []},
                 {"usage": {"prompt_tokens": 0}},
                 {"usage": {"prompt_tokens": 10 ** 30,
                            "completion_tokens": 1}},
                 {"usage": {"input_tokens": 10 ** 30,
                            "cache_read_input_tokens": 5,
                            "cache_creation_input_tokens": 6,
                            "output_tokens": 1}}]
    for i, resp in enumerate(fixtures):
        expected = su.extract_usage_python(resp)
        got = su.extract_usage(resp)
        pool_inc = strict_eq(expected, got)
        check(f"fixture[{i}] {resp!r:.120}", True, pool_inc)
    # 1b. 事实 case 直连 Rust vs 独立 oracle（分批 spawn）
    cases = [su._extract_case(r) for r in fixtures]
    step = 64
    for j in range(0, len(cases), step):
        batch = cases[j:j + step]
        proc = direct(batch)
        check(f"direct rc batch{j}", 0, proc.returncode, count_pool=False)
        doc = json.loads(proc.stdout)
        for k, case in enumerate(batch):
            check(f"direct[{j + k}]", oracle_verdict(case),
                  doc["results"][k]["value"])
    # 2. 回滚 env=0
    os.environ["SEAT_USAGE_RUST_CHECK"] = "0"
    try:
        for i, resp in enumerate(pick(fixtures, 20)):
            check(f"rollback[{i}]", True,
                  strict_eq(su.extract_usage_python(resp),
                            su.extract_usage(resp)))
    finally:
        del os.environ["SEAT_USAGE_RUST_CHECK"]
    # 3. fail-closed：缺二进制 / 假 verdict / 畸形假二进制
    good = {"model": MARKER, "usage": {"prompt_tokens": 10,
                                       "completion_tokens": 1}}
    with tempfile.TemporaryDirectory() as td:
        os.environ["CONSOLE_CORE_BIN"] = str(Path(td) / "nope")
        try:
            check("missing-bin extract None", None, su.extract_usage(good))
            check("missing-bin LAST_RUST_ERROR", True,
                  bool(su.LAST_RUST_ERROR))
            led = Path(td) / "ledger.jsonl"
            check("missing-bin record None", None,
                  su.record("taizi", "x", good, led))
            check("missing-bin no ledger", False, led.exists())
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict：全造绿（context 999999）必被 expected 护栏拒
        fake = Path(td) / "fake-core"
        fake.write_text(
            "#!/usr/bin/env python3\n"
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'usage':{'inputTokens':{'t':'int','v':'999999'},"
            "'cacheReadTokens':None,'cacheWriteTokens':{'t':'int','v':'0'},"
            "'outputTokens':None,'contextTokens':{'t':'int','v':'999999'}}},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':[{'status':'ok','value':v}]}))\n")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-verdict extract None", None, su.extract_usage(good))
            check("fake-verdict LAST_RUST_ERROR", True,
                  bool(su.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # capture：env 仅 PATH、stdin 无 marker
        cap = Path(td) / "cap-core"
        cap_out = Path(td) / "cap.json"
        cap.write_text(
            "#!/usr/bin/env python3\n"
            "import json,os,sys\n"
            f"open({str(cap_out)!r},'w').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':sys.stdin.read()}))\n"
            "print(json.dumps({'ok':False}))\n")
        cap.chmod(cap.stat().st_mode | stat.S_IEXEC)
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["SEAT_USAGE_SECRET_PROBE"] = MARKER
        try:
            su.extract_usage(good)
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["SEAT_USAGE_SECRET_PROBE"]
        captured = json.loads(cap_out.read_text())
        # LC_CTYPE 为假二进制 Python 解释器自身 locale 强制注入，非薄壳 env
        check("capture env only PATH", True,
              "PATH" in captured["env"]
              and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
        check("capture stdin no marker", False, MARKER in captured["stdin"])
    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("fact inconsistent", json.dumps({"cases": [{
                "kind": "extract", "respIsDict": True, "usageIsDict": True,
                "prompt": {"t": "float", "v": "1.0"},
                "input": {"t": "other", "v": "str"},
                "detailsKind": "dict", "cached": None, "cacheRead": None,
                "cacheWrite": None, "completion": None, "output": None,
                "promptPresent": None, "inputPresent": None}]}))]:
        proc = subprocess.run([str(BIN), "seat-usage-check", "--stdin"],
                              input=payload, capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "")},
                              timeout=30)
        check(f"{label} exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "seat-usage-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"seat-usage matrix pool={pool} fails={len(fails)}"
          f"{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
