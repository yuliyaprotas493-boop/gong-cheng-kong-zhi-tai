#!/usr/bin/env python3
"""receipt_recovery 回执恢复判定矩阵：Rust
receipt-recovery-check 单判定 vs Python oracle（加速Rust23，
工部施工待刑部独立审；MiniMax/GLM 额度0零调用明标降级，
DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/receipt_recovery.py recover_claim 身份门
短路链（state/owner/status/claimRevision/identity 六字段/
identifier 首个不等即拒）与回执裁决（非 dict/字段不等落
fallback，state completed/resource_waiting 才回原回执）迁
Rust（backend/core-rust/src/receipt_recovery.rs），薄壳只
提取布尔事实保 oracle 访问/短路顺序（task/run/receipt
原文、seat/action/scope/prompt/摘要/invocation/
fingerprint、路径、密钥不入 stdin，env 仅 PATH）；原判定
留 recover_claim_python 作 oracle/回滚
（RECEIPT_RECOVERY_RUST_CHECK=0 纯 Python 降级非等价明
标）。哈希/路径/lock/identifier 回调/回执 IO 与 JSON 解析/
异常分类留 Python 明标未迁。本矩阵验：
1. 等价：task 身份变体网格×回执文件变体网格公共名
   recover_claim Rust 路径 vs oracle 结果/异常类型+文案
   逐字相等；事实 case 直连 Rust vs 本文件独立 oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒且 LAST_RUST_ERROR 非空，身份门抛
   ValueError rust-unavailable 不读回执、回执裁决落
   fallback needs_review 绝不回原回执，不造绿。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
"""
import copy
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import receipt_recovery as rr

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
PROMPT = "original input"
KW = dict(seat="bing.1", action="research", effort="min",
          allow_subscription=False, scope="root")
CHECKS = ("stateMismatch", "ownerMismatch", "statusMismatch",
          "claimRevisionMismatch", "seatMismatch", "actionMismatch",
          "effortMismatch", "allowSubscriptionMismatch", "scopeMismatch",
          "inputDigestMismatch", "identifierMismatch")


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


@contextmanager
def _lock(path):
    yield


RESOURCES = SimpleNamespace(
    lock=_lock,
    identifier=lambda x: isinstance(x, str) and x == "task-one")


def good_task():
    return {"state": "running", "owner": "bing.1", "revision": 4,
            "textExecution": {
                "seat": "bing.1", "action": "research", "effort": "min",
                "allowSubscription": False, "scope": "root",
                "inputDigest": hashlib.sha256(PROMPT.encode()).hexdigest(),
                "status": "claimed", "claimRevision": 4,
                "invocation": "task-one"}}


def good_receipt(state="completed"):
    return {"invocation": "task-one", "seat": "bing.1", "state": state,
            "output": "reply",
            "fingerprint": hashlib.sha256(json.dumps(
                ["bing.1", "research", None, PROMPT, ["text"], "min", False],
                ensure_ascii=False, sort_keys=True).encode()).hexdigest()}


def outcome(fn):
    try:
        return ("ok", fn())
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


# ---- 独立 oracle（按原 Python 判定语义复算，不调用薄壳 expected）----
def oracle_verdict(case):
    def canon(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":"))

    if case["kind"] == "claim":
        failed = next((n for n in CHECKS if case[n]), None)
        return canon({"identityOk": failed is None, "failedCheck": failed})
    if not case["isDict"]:
        return canon({"outcome": "fallback", "failedCheck": "notDict"})
    for name in ("invocationMismatch", "seatMismatch", "fingerprintMismatch"):
        if case[name]:
            return canon({"outcome": "fallback", "failedCheck": name})
    if case["stateCompleted"] or case["stateResourceWaiting"]:
        return canon({"outcome": "return_receipt", "failedCheck": None})
    return canon({"outcome": "fallback", "failedCheck": "state"})


def direct(cases):
    return subprocess.run(
        [str(BIN), "receipt-recovery-check", "--stdin"],
        input=json.dumps({"cases": cases}), capture_output=True, text=True,
        env={"PATH": os.environ.get("PATH", "")}, timeout=30)


def task_variants():
    variants = [("good", good_task(), {}, PROMPT)]
    def mut(label, fn, kw=None, prompt=PROMPT):
        task = good_task()
        fn(task)
        variants.append((label, task, kw or {}, prompt))
    for value in ("paused", "completed", None, 1, True, ""):
        mut(f"state={value!r}", lambda t, v=value: t.__setitem__("state", v))
    for value in ("other", None, 7):
        mut(f"owner={value!r}", lambda t, v=value: t.__setitem__("owner", v))
    for value in ("done", None, "claimed "):
        mut(f"status={value!r}",
            lambda t, v=value: t["textExecution"].__setitem__("status", v))
    for value in (5, 4.0, True, "4", None):
        mut(f"claimRevision={value!r}",
            lambda t, v=value: t["textExecution"].__setitem__("claimRevision", v))
    for value in (5, 4.0, "4"):
        mut(f"revision={value!r}", lambda t, v=value: t.__setitem__("revision", v))
    for key, values in (("seat", ("other", None)), ("action", ("document",)),
                        ("effort", ("max", None)),
                        ("allowSubscription", (True, 0, 1, None)),
                        ("scope", ("new", None)),
                        ("inputDigest", ("wrong", None))):
        for value in values:
            mut(f"run.{key}={value!r}",
                lambda t, k=key, v=value: t["textExecution"].__setitem__(k, v))
    for key in ("seat", "action", "effort", "allowSubscription", "scope",
                "inputDigest", "status", "claimRevision", "invocation"):
        mut(f"run missing {key}",
            lambda t, k=key: t["textExecution"].pop(k))
    for value in ("task-two", "", None, 123, ["task-one"]):
        mut(f"invocation={value!r}",
            lambda t, v=value: t["textExecution"].__setitem__("invocation", v))
    mut("textExecution missing", lambda t: t.pop("textExecution"))
    mut("textExecution None", lambda t: t.__setitem__("textExecution", None))
    mut("textExecution empty", lambda t: t.__setitem__("textExecution", {}))
    for kw in (dict(scope="new"), dict(effort="max"),
               dict(allow_subscription=True), dict(action="document"),
               dict(seat="other")):
        variants.append((f"kw {kw}", good_task(), kw, PROMPT))
    variants.append(("prompt changed", good_task(), {}, "other input"))
    # 多处同时不等：首个短路决定，余者不取
    def multi(t):
        t["state"] = "paused"
        t["owner"] = "other"
        t["textExecution"]["seat"] = "other"
    mut("multi mismatch", multi)
    return variants


def receipt_variants():
    variants = [("missing", None), ("broken", "broken"),
                ("empty file", ""), ("json list", "[]"),
                ("json str", '"completed"'), ("json num", "7"),
                ("json null", "null"), ("json bool", "true")]
    for state in ("completed", "resource_waiting", "in_flight",
                  "needs_review", "missing_receipt", "", None, 7, True):
        variants.append((f"state={state!r}", json.dumps(good_receipt(state))))
    for key, value in (("invocation", "task-two"), ("invocation", None),
                       ("seat", "other"), ("seat", None),
                       ("fingerprint", "wrong"), ("fingerprint", None)):
        rec = good_receipt()
        rec[key] = value
        variants.append((f"{key}={value!r}", json.dumps(rec)))
    for key in ("invocation", "seat", "fingerprint", "state"):
        rec = good_receipt()
        rec.pop(key)
        variants.append((f"missing {key}", json.dumps(rec)))
    rec = good_receipt()
    rec["extra"] = {"nested": [1, 2]}
    variants.append(("extra fields", json.dumps(rec)))
    return variants


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP receipt-recovery matrix: binary missing {BIN}")
        return 1
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        receipt_dir = root / "resource-receipts"
        receipt_dir.mkdir()
        path = receipt_dir / "task-one.json"

        def run_both(label, task, kw, prompt, receipt_text, images=()):
            results = []
            for fn in (rr.recover_claim_python, rr.recover_claim):
                if receipt_text is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(receipt_text)
                results.append(outcome(lambda fn=fn: fn(
                    root, copy.deepcopy(task), prompt, resources=RESOURCES,
                    images=images, **{**KW, **kw})))
            check(label, results[0], results[1])

        # 1a. task 身份网格（回执 completed）
        completed = json.dumps(good_receipt())
        for label, task, kw, prompt in pick(task_variants(), 20):
            run_both(f"task {label}", task, kw, prompt, completed)
        # 1b. 回执文件网格（task 完好）
        for label, text in pick(receipt_variants(), 16):
            run_both(f"receipt {label}", good_task(), {}, PROMPT, text)
        # 1c. 交叉子集：身份不等 × 回执异常（身份门先拒不读回执）
        if not QUICK:
            for label, task, kw, prompt in task_variants()[::7]:
                for rlabel, text in receipt_variants()[::5]:
                    run_both(f"cross {label} x {rlabel}",
                             task, kw, prompt, text)
        # 1d. images fingerprint 路径
        image = SimpleNamespace(fingerprint=lambda: "img-fp-1")
        fp_images = hashlib.sha256(json.dumps(
            ["bing.1", "research", None, PROMPT, ["image", "text"], "min",
             False, {"images": ["img-fp-1"]}],
            ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        rec = good_receipt()
        rec["fingerprint"] = fp_images
        run_both("images fingerprint match", good_task(), {}, PROMPT,
                 json.dumps(rec), images=(image,))
        run_both("images fingerprint mismatch", good_task(), {}, PROMPT,
                 completed, images=(image,))

        # 1e. 事实 case 直连 Rust vs 独立 oracle
        cases = []
        for fail_at in [None] + list(range(len(CHECKS))):
            case = {"kind": "claim"}
            for i, name in enumerate(CHECKS):
                case[name] = (None if fail_at is not None and i > fail_at
                              else i == fail_at)
            cases.append(case)
        for is_dict, inv, seat, fp, comp, wait in (
                (False, None, None, None, None, None),
                (True, True, None, None, None, None),
                (True, False, True, None, None, None),
                (True, False, False, True, None, None),
                (True, False, False, False, True, None),
                (True, False, False, False, False, True),
                (True, False, False, False, False, False)):
            cases.append({"kind": "receipt", "isDict": is_dict,
                          "invocationMismatch": inv, "seatMismatch": seat,
                          "fingerprintMismatch": fp, "stateCompleted": comp,
                          "stateResourceWaiting": wait})
        proc = direct(cases)
        check("direct rc", 0, proc.returncode, count_pool=False)
        doc = json.loads(proc.stdout)
        for k, case in enumerate(cases):
            check(f"direct[{k}]", oracle_verdict(case),
                  doc["results"][k]["value"])

        # 2. 回滚 env=0
        os.environ["RECEIPT_RECOVERY_RUST_CHECK"] = "0"
        try:
            run_both("rollback completed", good_task(), {}, PROMPT, completed)
            bad = good_task()
            bad["state"] = "paused"
            run_both("rollback identity refuse", bad, {}, PROMPT, completed)
            run_both("rollback in_flight", good_task(), {}, PROMPT,
                     json.dumps(good_receipt("in_flight")))
        finally:
            del os.environ["RECEIPT_RECOVERY_RUST_CHECK"]

        # 3. fail-closed：缺二进制 / 假 verdict
        path.write_text(completed)
        os.environ["CONSOLE_CORE_BIN"] = str(root / "nope")
        try:
            got = outcome(lambda: rr.recover_claim(
                root, good_task(), PROMPT, resources=RESOURCES, **KW))
            check("missing-bin raises", True,
                  got[0] == "ValueError"
                  and "receipt_recovery_rust_unavailable" in got[1])
            check("missing-bin LAST_RUST_ERROR", True,
                  bool(rr.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        # 假 verdict A：身份门恒放行（task 已改 state，必被护栏拒）
        fake = write_fake("fake-a",
            "import json,sys\n"
            "case=json.loads(sys.stdin.read())['cases'][0]\n"
            "v=json.dumps({'identityOk':True,'failedCheck':None},"
            "separators=(',',':')) if case['kind']=='claim' else "
            "json.dumps({'outcome':'return_receipt','failedCheck':None},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            bad = good_task()
            bad["state"] = "paused"
            got = outcome(lambda: rr.recover_claim(
                root, bad, PROMPT, resources=RESOURCES, **KW))
            check("fake-verdict claim raises", True,
                  got[0] == "ValueError"
                  and "receipt_recovery_rust_unavailable" in got[1])
            check("fake-verdict LAST_RUST_ERROR", True,
                  bool(rr.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        # 假 verdict B：身份门诚实、回执恒 return_receipt
        # （in_flight 必被护栏拒，落 fallback 不回原回执）
        honest_claim = (
            "import json,sys\n"
            "case=json.loads(sys.stdin.read())['cases'][0]\n"
            "if case['kind']=='claim':\n"
            f"    failed=next((n for n in {CHECKS!r} if case[n]),None)\n"
            "    v=json.dumps({'identityOk':failed is None,"
            "'failedCheck':failed},separators=(',',':'))\n"
            "else:\n"
            "    v=json.dumps({'outcome':'return_receipt',"
            "'failedCheck':None},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        fake = write_fake("fake-b", honest_claim)
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            path.write_text(json.dumps(good_receipt("in_flight")))
            got = outcome(lambda: rr.recover_claim(
                root, good_task(), PROMPT, resources=RESOURCES, **KW))
            check("fake-verdict receipt fallback", ("ok", {
                "invocation": "task-one", "seat": "bing.1",
                "state": "needs_review"}), got)
            check("fake-verdict receipt LAST_RUST_ERROR", True,
                  bool(rr.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        # 4. capture：env 仅 PATH、stdin 无 marker（seat/prompt/scope）
        cap_out = root / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "case=json.loads(raw)['cases'][0]\n"
            "if case['kind']=='claim':\n"
            f"    failed=next((n for n in {CHECKS!r} if case[n]),None)\n"
            "    v=json.dumps({'identityOk':failed is None,"
            "'failedCheck':failed},separators=(',',':'))\n"
            "else:\n"
            "    v=json.dumps({'outcome':'fallback',"
            "'failedCheck':'seatMismatch'},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["RECEIPT_RECOVERY_SECRET_PROBE"] = MARKER
        try:
            task = good_task()
            task["owner"] = MARKER
            task["textExecution"]["seat"] = MARKER
            task["textExecution"]["scope"] = MARKER
            task["textExecution"]["inputDigest"] = hashlib.sha256(
                MARKER.encode()).hexdigest()
            path.write_text(completed)
            outcome(lambda: rr.recover_claim(
                root, task, MARKER, resources=RESOURCES,
                **{**KW, "seat": MARKER, "scope": MARKER}))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 2, len(lines))
            for i, line in enumerate(lines):
                captured = json.loads(line)
                check(f"capture[{i}] env only PATH", True,
                      "PATH" in captured["env"]
                      and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
                check(f"capture[{i}] stdin no marker", False,
                      MARKER in captured["stdin"])
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["RECEIPT_RECOVERY_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    claim_bad = {"kind": "claim"}
    for i, name in enumerate(CHECKS):
        claim_bad[name] = True if i == 0 else False
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("claim fact inconsistent",
             json.dumps({"cases": [claim_bad]})),
            ("receipt fact inconsistent", json.dumps({"cases": [{
                "kind": "receipt", "isDict": False,
                "invocationMismatch": False, "seatMismatch": None,
                "fingerprintMismatch": None, "stateCompleted": None,
                "stateResourceWaiting": None}]})),
            ("receipt completed+waiting", json.dumps({"cases": [{
                "kind": "receipt", "isDict": True,
                "invocationMismatch": False, "seatMismatch": False,
                "fingerprintMismatch": False, "stateCompleted": True,
                "stateResourceWaiting": False}]}))]:
        proc = subprocess.run([str(BIN), "receipt-recovery-check", "--stdin"],
                              input=payload, capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "")},
                              timeout=30)
        check(f"{label} exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "receipt-recovery-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"receipt-recovery matrix pool={pool} fails={len(fails)}"
          f"{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
