#!/usr/bin/env python3
"""goal_engineering _record_matches 判定矩阵：Rust
engineering-record-check 单判定 vs Python oracle（加速
Rust27，工部施工待刑部独立审；MiniMax/GLM 额度0零调用
明标降级，DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/goal_engineering.py _record_matches
判定链（proof 缺失即否；evidence dict/schema/deliveryId
str+摘要等值/patchSha256 str+64hex/filesVerified 恰
int 1..32/baseCommit/patchApplyVerified is True/
projectTestsVerified/published is False/outputDigest/
evidence 五字段等值 and 短路）迁 Rust
（backend/core-rust/src/engineering_record.rs kind
record），薄壳只提取布尔事实保 oracle 访问/短路顺序
（policy/spec/task/proof/evidence 原文、id/digest/
invocation、路径、密钥不入 stdin，env 仅 PATH）；
identity 摘要留 Python。原判定留 _record_matches_python
作 oracle/回滚（ENGINEERING_RECORD_RUST_CHECK=0 纯
Python 降级非等价明标）。delivery_specs/validate/
pending/advance 留 Python 明标未迁。本矩阵验：
1. 等价：变体网格公共名 Rust 路径 vs oracle 结果（含
   类型：hex 不匹配回 None、等值步非 bool 原始返回值）/
   异常类型+文案逐字相等、记录型 dict 访问日志相等；
   事实 case 直连 Rust vs 独立 oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、返回 False 绝不放行且 LAST_RUST_ERROR
   非空，不造绿。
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import goal_engineering as ge

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
STAGES = [name for name, _ in ge._STAGES]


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
        # 带类型名：None/0/False 互不相等（hex 回 None、等值步回 0）
        return ("ok", type(value).__name__, value)
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def seal(proof):
    """按 oracle 口径给 proof 补 deliveryId（identity 排除该键）。"""
    identity = {k: v for k, v in proof.items() if k != "deliveryId"}
    proof["deliveryId"] = hashlib.sha256(json.dumps(
        identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return proof


def good():
    proof = seal({
        "schema": "console-engineering-delivery/v1",
        "patchSha256": "e" * 64, "filesVerified": 3,
        "baseCommit": "c" * 40, "patchApplyVerified": True,
        "projectTestsVerified": False, "published": False,
        "outputDigest": "b" * 64,
        "evidence": {"goalId": "g", "taskId": "t", "taskRevision": 3,
                     "invocation": "inv-1", "planDigest": "a" * 64}})
    policy = {"baseCommit": "c" * 40, "planDigest": "a" * 64}
    spec = {"taskId": "t"}
    task = {"id": "t", "root": "g", "revision": 3,
            "textExecution": {"outputDigest": "b" * 64,
                              "invocation": "inv-1"},
            "engineeringDelivery": proof}
    return policy, spec, task, "g"


class Eq:
    """等值返回非 bool 原始值的探针（oracle and 链回该值本身）。"""
    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return self.value

    def __hash__(self):
        return 7


def variants():
    """(label, policy, spec, task, root_id) 变体网格。"""
    out = []

    def add(label, mutate=None, reseal=False):
        policy, spec, task, root = good()
        if mutate:
            mutate(policy, spec, task)
        if reseal and isinstance(task.get("engineeringDelivery"), dict):
            seal(task["engineeringDelivery"])
        out.append((label, policy, spec, task, root))

    def proof(task):
        return task["engineeringDelivery"]

    add("good")
    add("proof-missing", lambda p, s, t: t.pop("engineeringDelivery"))
    add("proof-none", lambda p, s, t: t.update(engineeringDelivery=None))
    for i, bad in enumerate([[], "x", 1, True, 0.5]):
        add(f"proof-nondict-{i}",
            lambda p, s, t, b=bad: t.update(engineeringDelivery=b))
    for i, bad in enumerate([None, [], "x", 1]):
        add(f"evidence-nondict-{i}",
            lambda p, s, t, b=bad: proof(t).update(evidence=b), reseal=True)
    add("evidence-missing", lambda p, s, t: proof(t).pop("evidence"),
        reseal=True)
    for i, bad in enumerate(["other", None, 1, "console-engineering-delivery/v2"]):
        add(f"schema-{i}", lambda p, s, t, b=bad: proof(t).update(schema=b),
            reseal=True)
    add("schema-missing", lambda p, s, t: proof(t).pop("schema"), reseal=True)
    for i, bad in enumerate([1, None, ["x"], True]):
        add(f"deliveryid-nonstr-{i}",
            lambda p, s, t, b=bad: proof(t).update(deliveryId=b))
    add("deliveryid-wrong",
        lambda p, s, t: proof(t).update(deliveryId="0" * 64))
    add("deliveryid-upper",
        lambda p, s, t: proof(t).update(
            deliveryId=proof(t)["deliveryId"].upper()))
    add("extra-proof-key-resealed",
        lambda p, s, t: proof(t).update(extra="x"), reseal=True)
    add("extra-proof-key-stale-id",
        lambda p, s, t: proof(t).update(extra="x"))
    for i, bad in enumerate([1, None, ["e" * 64]]):
        add(f"patchsha-nonstr-{i}",
            lambda p, s, t, b=bad: proof(t).update(patchSha256=b),
            reseal=True)
    for i, bad in enumerate(["e" * 63, "e" * 65, "E" * 64, "g" * 64, "",
                             "e" * 32 + " " + "e" * 31]):
        add(f"patchsha-hex-{i}",
            lambda p, s, t, b=bad: proof(t).update(patchSha256=b),
            reseal=True)
    for i, bad in enumerate([0, 33, -1, True, False, 1.0, 3.0, "3", None]):
        add(f"files-{i}",
            lambda p, s, t, b=bad: proof(t).update(filesVerified=b),
            reseal=True)
    for i, good_n in enumerate([1, 32]):
        add(f"files-edge-{i}",
            lambda p, s, t, b=good_n: proof(t).update(filesVerified=b),
            reseal=True)
    add("basecommit-mismatch",
        lambda p, s, t: proof(t).update(baseCommit="d" * 40), reseal=True)
    add("basecommit-policy-missing", lambda p, s, t: p.pop("baseCommit"))
    add("basecommit-policy-missing-unreached",
        lambda p, s, t: (p.pop("baseCommit"),
                         proof(t).update(schema="other")))
    for field, vals in [("patchApplyVerified", [False, 1, None, "true"]),
                        ("projectTestsVerified", [True, 0, None, "false"]),
                        ("published", [True, 0, None, "false"])]:
        for i, bad in enumerate(vals):
            add(f"{field}-{i}",
                lambda p, s, t, f=field, b=bad: proof(t).update({f: b}),
                reseal=True)
        add(f"{field}-missing",
            lambda p, s, t, f=field: proof(t).pop(f), reseal=True)
    add("outputdigest-mismatch",
        lambda p, s, t: proof(t).update(outputDigest="f" * 64), reseal=True)
    add("textexecution-missing", lambda p, s, t: t.pop("textExecution"))
    add("textexecution-none", lambda p, s, t: t.update(textExecution=None))
    add("textexecution-empty", lambda p, s, t: t.update(textExecution={}))
    add("textexecution-nondict",
        lambda p, s, t: t.update(textExecution="x"))
    add("textexecution-nondict-unreached",
        lambda p, s, t: (t.update(textExecution="x"),
                         proof(t).update(published=True)))
    for field, bad in [("goalId", "other"), ("taskId", "other"),
                       ("taskRevision", 4), ("taskRevision", "3"),
                       ("invocation", "inv-2"), ("planDigest", "d" * 64)]:
        add(f"evidence-{field}-{bad!r}",
            lambda p, s, t, f=field, b=bad: proof(t)["evidence"].update(
                {f: b}), reseal=True)
    add("evidence-revision-float-eq",
        lambda p, s, t: proof(t)["evidence"].update(taskRevision=3.0),
        reseal=True)
    add("evidence-extra-key-resealed",
        lambda p, s, t: proof(t)["evidence"].update(extra=1), reseal=True)
    add("spec-taskid-missing", lambda p, s, t: s.pop("taskId"))
    add("policy-plandigest-missing", lambda p, s, t: p.pop("planDigest"))
    add("root-other", lambda p, s, t: None)
    out[-1] = ("root-other", out[-1][1], out[-1][2], out[-1][3], "other")
    # identity 不可序列化：摘要先于 and 链抛 TypeError
    add("identity-unserializable",
        lambda p, s, t: proof(t).update(extra=object()))
    # 等值步非 bool 原始返回值（schema 假值 0 / 末项真值字符串）
    add("schema-eq-zero",
        lambda p, s, t: proof(t).update(schema=Eq(0)))
    add("plandigest-eq-truthy",
        lambda p, s, t: proof(t)["evidence"].update(planDigest=Eq("yes")))
    add("plandigest-eq-zero",
        lambda p, s, t: proof(t)["evidence"].update(planDigest=Eq(0)))
    return out


class Rec(dict):
    """记录型 dict：访问日志 oracle vs Rust 路径逐项比对。"""
    def __init__(self, items, log, name):
        super().__init__(items)
        self._log, self._name = log, name

    def get(self, key, default=None):
        self._log.append((self._name, "get", key))
        return super().get(key, default)

    def __getitem__(self, key):
        self._log.append((self._name, "item", key))
        return super().__getitem__(key)

    def items(self):
        self._log.append((self._name, "items", None))
        return super().items()


def fact_case(**over):
    case = {"kind": "record", "proofPresent": True}
    case.update({name: True for name in STAGES})
    case.update(over)
    return case


def oracle_verdict(case):
    if not case["proofPresent"]:
        return json.dumps({"matches": False, "outcome": "false",
                           "failedCheck": "proofAbsent"},
                          separators=(",", ":"))
    for name, fail in ge._STAGES:
        if not case[name]:
            outcome = "none" if fail == "patchShaHexInvalid" else "false"
            return json.dumps({"matches": False, "outcome": outcome,
                               "failedCheck": fail}, separators=(",", ":"))
    return json.dumps({"matches": True, "outcome": "true",
                       "failedCheck": None}, separators=(",", ":"))


def run_bin(payload):
    return subprocess.run([str(BIN), "engineering-record-check", "--stdin"],
                          input=payload, capture_output=True, text=True,
                          timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP engineering-record matrix: binary missing {BIN}")
        return 1
    vs = variants()
    # 1. 等价网格（deepcopy 防变体间污染；Eq/object 不可 deepcopy
    #    语义仍同，两路各取一份原对象只读比对）
    for label, policy, spec, task, root in pick(vs, 40):
        args = (copy.deepcopy(policy), copy.deepcopy(spec),
                copy.deepcopy(task), root)
        check(f"equiv {label}",
              outcome(lambda: ge._record_matches_python(*args)),
              outcome(lambda: ge._record_matches(*args)))
    # 记录型 dict 访问日志：全好 / 中途短路 / proof 缺失三形态
    for label, mutate in [
            ("good", lambda p, s, t: None),
            ("short-circuit", lambda p, s, t: t["engineeringDelivery"]
             .update(published=True)),
            ("proof-absent", lambda p, s, t: t.pop("engineeringDelivery"))]:
        logs, results = [], []
        for fn in (ge._record_matches_python, ge._record_matches):
            policy, spec, task, root = good()
            mutate(policy, spec, task)
            if isinstance(task.get("engineeringDelivery"), dict):
                seal(task["engineeringDelivery"])
            log = []
            proof = task.get("engineeringDelivery")
            if isinstance(proof, dict):
                proof = Rec({**proof, "evidence": Rec(
                    proof["evidence"], log, "evidence")}, log, "proof")
                task = {**task, "engineeringDelivery": proof}
            results.append(fn(Rec(policy, log, "policy"),
                              Rec(spec, log, "spec"),
                              Rec(task, log, "task"), root))
            logs.append(log)
        check(f"access-log {label}", logs[0], logs[1])
        check(f"access-result {label}", results[0], results[1])
    # 事实 case 直连 Rust vs 独立 oracle（每阶段首失败一例）
    cases = [fact_case(),
             fact_case(proofPresent=False,
                       **{name: None for name in STAGES})]
    for i, name in enumerate(STAGES):
        case = fact_case(**{name: False})
        for later in STAGES[i + 1:]:
            case[later] = None
        cases.append(case)
    for case in pick(cases, 8):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["ENGINEERING_RECORD_RUST_CHECK"] = "0"
    try:
        for label, policy, spec, task, root in pick(vs, 20):
            args = (copy.deepcopy(policy), copy.deepcopy(spec),
                    copy.deepcopy(task), root)
            check(f"rollback {label}",
                  outcome(lambda: ge._record_matches_python(*args)),
                  outcome(lambda: ge._record_matches(*args)))
    finally:
        del os.environ["ENGINEERING_RECORD_RUST_CHECK"]

    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp)
        # 3. fail-closed：缺二进制（全好也拒）
        os.environ["CONSOLE_CORE_BIN"] = str(root_dir / "nope")
        try:
            check("missing-bin false", False, ge._record_matches(*good()))
            check("missing-bin LAST_RUST_ERROR", True,
                  bool(ge.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root_dir / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        # 假 verdict A：恒放行（不匹配记录必拒）
        fake = write_fake("fake-a",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'matches':True,'outcome':'true',"
            "'failedCheck':None},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            policy, spec, task, root = good()
            task["engineeringDelivery"]["published"] = True
            seal(task["engineeringDelivery"])
            check("fake-verdict always-true rejected", False,
                  ge._record_matches(policy, spec, task, root))
            check("fake-verdict LAST_RUST_ERROR", True,
                  bool(ge.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒拒绝（全好必被护栏拒，记 error）
        fake = write_fake("fake-b",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'matches':False,'outcome':'false',"
            "'failedCheck':'proofAbsent'},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            check("fake-verdict always-false rejected", False,
                  ge._record_matches(*good()))
            check("fake-verdict B LAST_RUST_ERROR", True,
                  bool(ge.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 无 marker
        cap_out = root_dir / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "v=json.dumps({'matches':True,'outcome':'true',"
            "'failedCheck':None},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["ENGINEERING_RECORD_SECRET_PROBE"] = MARKER
        try:
            policy, spec, task, root = good()
            policy = {**policy, "repo": MARKER}
            task["engineeringDelivery"]["evidence"]["goalId"] = MARKER
            seal(task["engineeringDelivery"])
            got = ge._record_matches(policy, spec, task, MARKER)
            check("capture matches", True, got)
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
            del os.environ["ENGINEERING_RECORD_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    bad_absent = fact_case(proofPresent=False)  # 缺失却带链事实
    bad_chain = fact_case(schemaEq=False)  # 失败后仍带后续事实
    bad_null = fact_case(publishedFalse=None)  # 全好链中途 null
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields", json.dumps({"cases": [{"kind": "record"}]})),
            ("proof absent with facts",
             json.dumps({"cases": [bad_absent]})),
            ("chain fact inconsistent",
             json.dumps({"cases": [bad_chain]})),
            ("null in full chain", json.dumps({"cases": [bad_null]}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "engineering-record-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"engineering-record matrix pool={pool} "
          f"fails={len(fails)}{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
