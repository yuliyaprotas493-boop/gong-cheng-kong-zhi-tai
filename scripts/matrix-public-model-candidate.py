#!/usr/bin/env python3
"""public_model_data candidate/named_model 判定矩阵：Rust
public-model-candidate-check 单判定 vs Python oracle（加速
Rust26，工部施工待刑部独立审；MiniMax/GLM 额度0零调用
明标降级，DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/public_model_data.py named_model +
candidate 判定门（source 假即否；adapter/protocol 为
ag-ui 时须 modelVerified is True；data dict/version==1、
fetchedAt 类型/新鲜度、发布新鲜度、benchmark 分值类型/
有限/区间逐项短路）迁 Rust（backend/core-rust/src/
public_model_candidate.rs 两 kind named/candidate），薄壳
只提取布尔事实保 oracle 访问/短路顺序（source/response/
data/binding/model/seat/价格原文、路径、密钥不入 stdin，
env 仅 PATH）；原判定留 named_model_python/
candidate_python 作 oracle/回滚
（PUBLIC_MODEL_CANDIDATE_RUST_CHECK=0 纯 Python 降级
非等价明标）。网络抓取/CSV/Decimal 价格解析/查表组装
留 Python 明标未迁。本矩阵验：
1. 等价：named/candidate 变体网格公共名 Rust 路径 vs
   oracle 结果/异常类型+文案逐字相等（含 now 调用次数、
   记录型 dict 访问日志）；事实 case 直连 Rust vs 独立
   oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、named False/candidate None 绝不放行且
   LAST_RUST_ERROR 非空，不造绿。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
"""
import copy
import itertools
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import public_model_data as public

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
RELEASE = datetime.fromisoformat(public.BENCH_RELEASE).replace(
    tzinfo=timezone.utc).timestamp()
NOW = RELEASE + 86400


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
        return ("ok", fn())
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def good_data():
    return {"version": 1, "fetchedAt": NOW - 3600,
            "benchmarks": {"m": {"reasoning": 90}},
            "openrouter": {"m": {"inputUSD": "1", "outputUSD": "2"}}}


def named_variants():
    out = []
    sources = [None, {}, {"adapter": "ag-ui"}, {"adapter": "other"},
               {"other": 1}, [], [1], "", "x", 0, 1]
    responses = [None, {}, {"protocol": "ag-ui"},
                 {"protocol": "ag-ui", "modelVerified": True},
                 {"protocol": "ag-ui", "modelVerified": 1},
                 {"protocol": "other", "modelVerified": True},
                 {"modelVerified": True},
                 {"modelVerified": "true"}, [], [1]]
    for i, (source, response) in enumerate(
            itertools.product(sources, responses)):
        out.append((f"named-{i}", copy.deepcopy(source),
                    copy.deepcopy(response)))
    # 异常形态：truthy 非 dict 无 get
    out.append(("named-source-int", 5, None))
    out.append(("named-response-int", {"adapter": "other"}, 5))
    out.append(("named-response-int-agui", {"adapter": "ag-ui"}, 5))
    return out


def candidate_variants():
    """(label, data, seat, binding, source, response) 变体网格。"""
    out = []

    keep = object()

    def add(label, data=keep, seat="prince.1", binding=keep,
            source=keep, response=None):
        out.append((label, good_data() if data is keep else data, seat,
                    {"model": "m"} if binding is keep else binding,
                    {"adapter": "other"} if source is keep else source,
                    response))

    add("good")
    add("good-agui-verified", source={"adapter": "ag-ui"},
        response={"protocol": "ag-ui", "modelVerified": True})
    add("agui-unverified", source={"adapter": "ag-ui"},
        response={"protocol": "ag-ui", "modelVerified": False})
    add("agui-no-response", source={"adapter": "ag-ui"})
    add("protocol-agui-unverified",
        response={"protocol": "ag-ui", "modelVerified": 1})
    add("source-none", source=None)
    add("source-empty", source={})
    for label, data in [("none", None), ("list", []), ("str", "x"),
                        ("int", 1)]:
        add(f"data-{label}", data=data)
    for label, version in [("two", 2), ("str", "1"), ("true", True),
                           ("float", 1.0), ("none", None)]:
        data = good_data()
        data["version"] = version
        add(f"version-{label}", data=data)
    data = good_data()
    del data["version"]
    add("version-missing", data=data)
    for label, fetched in [
            ("boundary-old", NOW - public.MAX_AGE),
            ("too-old", NOW - public.MAX_AGE - 1),
            ("future", NOW + 1), ("now", NOW), ("str", "x"),
            ("bool", True), ("none", None), ("nan", float("nan")),
            ("inf", float("inf")), ("int", int(NOW) - 10)]:
        data = good_data()
        data["fetchedAt"] = fetched
        add(f"fetched-{label}", data=data)
    data = good_data()
    del data["fetchedAt"]
    add("fetched-missing", data=data)
    for label, value in [("zero", 0), ("hundred", 100),
                         ("over", 100.1), ("under", -1),
                         ("nan", float("nan")), ("inf", float("inf")),
                         ("str", "90"), ("bool", True), ("none", None)]:
        data = good_data()
        data["benchmarks"]["m"]["reasoning"] = value
        add(f"value-{label}", data=data)
    for label, bench in [("missing-model", {}),
                         ("missing-category", {"m": {"coding": 1}}),
                         ("empty", {"m": {}})]:
        data = good_data()
        data["benchmarks"] = bench
        add(f"bench-{label}", data=data)
    data = good_data()
    del data["benchmarks"]
    add("bench-absent", data=data)
    data = good_data()
    data["openrouter"] = {}
    add("price-absent", data=data)
    data = good_data()
    del data["openrouter"]
    add("price-key-absent", data=data)
    data = good_data()
    data["openrouter"] = {"m": None}
    add("price-none", data=data)
    add("seat-coding", seat="bing.2")
    add("seat-no-dot", seat="prince")
    # 异常形态（只在门走到时抛；门先拒则不抛）
    add("binding-no-model", binding={})
    add("binding-none", binding=None)
    add("seat-unknown", seat="bogus.1")
    add("seat-non-str", seat=None)
    add("seat-unknown-unnamed", seat="bogus.1", source=None)
    add("binding-no-model-stale", binding={},
        data=dict(good_data(), fetchedAt=NOW - public.MAX_AGE - 1))
    data = good_data()
    data["benchmarks"] = []
    add("bench-non-dict", data=data)
    data = good_data()
    data["benchmarks"] = {"m": []}
    add("scores-non-dict", data=data)
    data = good_data()
    data["openrouter"] = []
    add("openrouter-non-dict", data=data)
    return out


def run_candidate(fn, variant):
    _label, data, seat, binding, source, response = variant
    return fn(copy.deepcopy(data), seat, copy.deepcopy(binding),
              copy.deepcopy(source), now=lambda: NOW,
              response=copy.deepcopy(response))


def fact_case(kind="candidate", **over):
    case = {"kind": kind, "sourceTruthy": True, "adapterAgUi": False,
            "responseTruthy": False, "protocolAgUi": None,
            "branchResponseTruthy": None, "modelVerifiedTrue": None}
    if kind == "candidate":
        case.update({"dataIsDict": True, "versionEq1": True,
                     "fetchedTypeOk": True, "fetchedAgeOk": True,
                     "releaseAgeOk": True, "valueTypeOk": True,
                     "valueFinite": True, "valueRangeOk": True})
    case.update(over)
    return case


def oracle_verdict(case):
    """独立 oracle：由事实复算 verdict（与 Rust 同语义）。"""
    if not case["sourceTruthy"]:
        failed = "sourceFalsy"
    elif case["adapterAgUi"] or (case["responseTruthy"]
                                 and case["protocolAgUi"]):
        failed = None if case["branchResponseTruthy"] \
            and case["modelVerifiedTrue"] else "modelNotVerified"
    else:
        failed = None
    if case["kind"] == "named":
        return json.dumps({"named": failed is None,
                           "failedCheck": failed},
                          separators=(",", ":"))
    if failed is None:
        for name, fail in [("dataIsDict", "dataNotDict"),
                           ("versionEq1", "versionNot1"),
                           ("fetchedTypeOk", "fetchedTypeInvalid"),
                           ("fetchedAgeOk", "fetchedAgeInvalid"),
                           ("releaseAgeOk", "releaseAgeInvalid"),
                           ("valueTypeOk", "valueTypeInvalid"),
                           ("valueFinite", "valueNotFinite"),
                           ("valueRangeOk", "valueOutOfRange")]:
            if not case[name]:
                failed = fail
                break
    return json.dumps({"eligible": failed is None,
                       "failedCheck": failed}, separators=(",", ":"))


def run_bin(payload):
    return subprocess.run(
        [str(BIN), "public-model-candidate-check", "--stdin"],
        input=payload, capture_output=True, text=True,
        env={"PATH": os.environ.get("PATH", "")}, timeout=30)


class Rec(dict):
    """记录 get 访问顺序的 dict 子类。"""
    def __init__(self, items, log, tag):
        super().__init__(items)
        self._log, self._tag = log, tag

    def get(self, key, default=None):
        self._log.append((self._tag, key))
        return super().get(key, default)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP public-model-candidate matrix: binary missing {BIN}")
        return 2
    # 1. 公共名等价 named
    nvs = named_variants()
    for label, source, response in pick(nvs, 40):
        check(f"equiv {label}",
              outcome(lambda: public.named_model_python(
                  copy.deepcopy(source), copy.deepcopy(response))),
              outcome(lambda: public.named_model(
                  copy.deepcopy(source), copy.deepcopy(response))))
    # 公共名等价 candidate
    cvs = candidate_variants()
    for variant in pick(cvs, 40):
        check(f"equiv {variant[0]}",
              outcome(lambda: run_candidate(public.candidate_python,
                                            variant)),
              outcome(lambda: run_candidate(public.candidate, variant)))
    # now 调用次数：类型坏 0 次、过期 1 次、全好 2 次
    for label, fetched, want in [
            ("type-bad", "x", 0),
            ("stale", NOW - public.MAX_AGE - 1, 1),
            ("good", NOW - 3600, 2)]:
        for tag, fn in [("oracle", public.candidate_python),
                        ("rust", public.candidate)]:
            calls = []

            def counting_now(calls=calls):
                calls.append(1)
                return NOW

            data = dict(good_data(), fetchedAt=fetched)
            fn(data, "prince.1", {"model": "m"}, {"adapter": "other"},
               now=counting_now)
            check(f"now-calls {label} {tag}", want, len(calls))
    # 记录型 dict 访问日志 oracle vs Rust 路径逐项相等
    for label, source_items, response_items in [
            ("adapter-agui", {"adapter": "ag-ui"},
             {"modelVerified": True}),
            ("protocol-agui", {"adapter": "other"},
             {"protocol": "ag-ui", "modelVerified": False}),
            ("plain", {"adapter": "other"}, {"protocol": "other"})]:
        logs = []
        for fn in (public.candidate_python, public.candidate):
            log = []
            fn(Rec(good_data(), log, "data"), "prince.1",
               {"model": "m"}, Rec(source_items, log, "source"),
               now=lambda: NOW, response=Rec(response_items, log,
                                             "response"))
            logs.append(log)
        check(f"access-log {label}", logs[0], logs[1])
    # 事实 case 直连 Rust vs 独立 oracle
    tail = {name: None for name in (
        "releaseAgeOk", "valueTypeOk", "valueFinite", "valueRangeOk")}
    cases = [fact_case(), fact_case(kind="named"),
             fact_case(fetchedAgeOk=False, **tail),
             fact_case(adapterAgUi=True, responseTruthy=None,
                       branchResponseTruthy=True,
                       modelVerifiedTrue=True),
             fact_case(responseTruthy=True, protocolAgUi=True,
                       branchResponseTruthy=True,
                       modelVerifiedTrue=False,
                       **{name: None for name in (
                           "dataIsDict", "versionEq1", "fetchedTypeOk",
                           "fetchedAgeOk", "releaseAgeOk",
                           "valueTypeOk", "valueFinite",
                           "valueRangeOk")}),
             fact_case(kind="named", sourceTruthy=False,
                       adapterAgUi=None, responseTruthy=None)]
    for case in pick(cases, 4):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["PUBLIC_MODEL_CANDIDATE_RUST_CHECK"] = "0"
    try:
        for label, source, response in pick(nvs, 12):
            check(f"rollback {label}",
                  outcome(lambda: public.named_model_python(
                      copy.deepcopy(source), copy.deepcopy(response))),
                  outcome(lambda: public.named_model(
                      copy.deepcopy(source), copy.deepcopy(response))))
        for variant in pick(cvs, 12):
            check(f"rollback {variant[0]}",
                  outcome(lambda: run_candidate(
                      public.candidate_python, variant)),
                  outcome(lambda: run_candidate(public.candidate,
                                                variant)))
    finally:
        del os.environ["PUBLIC_MODEL_CANDIDATE_RUST_CHECK"]

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # 3. fail-closed：缺二进制
        os.environ["CONSOLE_CORE_BIN"] = str(root / "nope")
        try:
            check("missing-bin named false", False,
                  public.named_model({"adapter": "other"}, None))
            check("missing-bin candidate none", None,
                  public.candidate(good_data(), "prince.1",
                                   {"model": "m"},
                                   {"adapter": "other"},
                                   now=lambda: NOW))
            check("missing-bin LAST_RUST_ERROR", True,
                  bool(public.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        # 假 verdict A：恒放行（named 未核实/candidate 过期必拒）
        fake = write_fake("fake-a",
            "import json,sys\n"
            "case=json.loads(sys.stdin.read())['cases'][0]\n"
            "v=json.dumps({'named':True,'failedCheck':None} "
            "if case['kind']=='named' else "
            "{'eligible':True,'failedCheck':None},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-verdict always-true named rejected", False,
                  public.named_model({"adapter": "ag-ui"}, None))
            stale = dict(good_data(),
                         fetchedAt=NOW - public.MAX_AGE - 1)
            check("fake-verdict always-true candidate rejected", None,
                  public.candidate(stale, "prince.1", {"model": "m"},
                                   {"adapter": "other"},
                                   now=lambda: NOW))
            check("fake-verdict LAST_RUST_ERROR", True,
                  bool(public.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒拒绝（全好必被护栏拒，记 error）
        fake = write_fake("fake-b",
            "import json,sys\n"
            "case=json.loads(sys.stdin.read())['cases'][0]\n"
            "v=json.dumps({'named':False,"
            "'failedCheck':'modelNotVerified'} "
            "if case['kind']=='named' else "
            "{'eligible':False,'failedCheck':'fetchedAgeInvalid'},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-verdict always-false named false", False,
                  public.named_model({"adapter": "other"}, None))
            check("fake-verdict always-false candidate none", None,
                  public.candidate(good_data(), "prince.1",
                                   {"model": "m"},
                                   {"adapter": "other"},
                                   now=lambda: NOW))
            check("fake-verdict B LAST_RUST_ERROR", True,
                  bool(public.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 无 marker
        cap_out = root / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "case=json.loads(raw)['cases'][0]\n"
            "v=json.dumps({'named':True,'failedCheck':None} "
            "if case['kind']=='named' else "
            "{'eligible':True,'failedCheck':None},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["PUBLIC_MODEL_SECRET_PROBE"] = MARKER
        try:
            data = good_data()
            data["benchmarks"] = {MARKER: {"reasoning": 90}}
            data["openrouter"] = {MARKER: {"inputUSD": MARKER}}
            got = public.candidate(
                data, "prince.1", {"model": MARKER},
                {"adapter": MARKER}, now=lambda: NOW,
                response={"protocol": MARKER})
            check("capture eligible", True, got is not None)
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
            del os.environ["PUBLIC_MODEL_SECRET_PROBE"]

    # 5. 畸形直连 exit 2（含 DeepSeek 真派三情形）
    bad_source = fact_case(kind="named", sourceTruthy=False)
    bad_protocol = fact_case(kind="named", protocolAgUi=True)
    bad_verified = fact_case(adapterAgUi=True, responseTruthy=None,
                             branchResponseTruthy=False,
                             modelVerifiedTrue=True)
    bad_chain = fact_case(versionEq1=False)  # 失败后仍带后续事实
    bad_null = fact_case(valueFinite=None)  # 全好链中途 null
    bad_named_tail = fact_case(
        sourceTruthy=False, adapterAgUi=None, responseTruthy=None)
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields named",
             json.dumps({"cases": [{"kind": "named"}]})),
            ("missing fields candidate",
             json.dumps({"cases": [{"kind": "candidate"}]})),
            ("source falsy adapter fact",
             json.dumps({"cases": [bad_source]})),
            ("response falsy protocol fact",
             json.dumps({"cases": [bad_protocol]})),
            ("branch falsy verified fact",
             json.dumps({"cases": [bad_verified]})),
            ("chain fact inconsistent",
             json.dumps({"cases": [bad_chain]})),
            ("named fail tail fact",
             json.dumps({"cases": [bad_named_tail]})),
            ("null in full chain", json.dumps({"cases": [bad_null]}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "public-model-candidate-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"public-model-candidate matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
