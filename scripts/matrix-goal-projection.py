#!/usr/bin/env python3
"""goal_projection 交付记账判定矩阵：Rust
goal-projection-check 单判定 vs Python oracle（加速Rust24，
工部施工待刑部独立审；MiniMax/GLM 额度0零调用明标降级，
DeepSeek 真派证据见前端证据文件）。

背景：backend/collector/goal_projection.py
delivery_recorded 判定（proof/evidence 非 dict 即未记账；
schema/outputDigest 相等且 outputDigest 为 str、evidence
五字段相等、patchApplyVerified is True、
projectTestsVerified is False、published is False，and
短路）迁 Rust（backend/core-rust/src/goal_projection.rs），
薄壳只提取布尔事实保 oracle 访问/短路顺序（task/goal/
proof/evidence 原文、id/digest/invocation、路径、密钥不
入 stdin，env 仅 PATH）；原判定留 delivery_recorded_python
作 oracle/回滚（GOAL_PROJECTION_RUST_CHECK=0 纯 Python
降级非等价明标）。read_projection IO/授权摘要/phase/state
集合成员/投影组装/异常分类留 Python 明标未迁。本矩阵验：
1. 等价：task/goal/proof/evidence 变体网格公共名
   delivery_recorded Rust 路径 vs oracle 结果/异常类型+
   文案逐字相等；事实 case 直连 Rust vs 独立 oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒、返回 False 绝不误报记账且
   LAST_RUST_ERROR 非空，不造绿。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
"""
import copy
import itertools
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "collector"))
import goal_projection as gp

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
CHECKS = ("schemaMismatch", "outputDigestMismatch", "outputDigestNotStr",
          "taskIdMismatch", "goalIdMismatch", "taskRevisionMismatch",
          "planDigestMismatch", "invocationMismatch", "patchApplyNotTrue",
          "projectTestsNotFalse", "publishedNotFalse")
SCHEMA = "console-engineering-delivery/v1"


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


def good():
    task = {"id": "t", "root": "g", "revision": 2,
            "textExecution": {"outputDigest": "out", "invocation": "inv"},
            "engineeringDelivery": {
                "schema": SCHEMA, "outputDigest": "out",
                "evidence": {"taskId": "t", "goalId": "g", "taskRevision": 2,
                             "planDigest": "plan", "invocation": "inv"},
                "patchApplyVerified": True, "projectTestsVerified": False,
                "published": False}}
    return task, {"digest": "plan"}


def outcome(fn):
    try:
        return ("ok", fn())
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def variants():
    """(label, task, goal) 变体网格。"""
    out = []

    def add(label, mut):
        task, goal = good()
        mut(task, goal)
        out.append((label, task, goal))

    add("good", lambda t, g: None)
    for label, val in [("missing", Ellipsis), ("none", None), ("list", []),
                       ("str", "x"), ("int", 1), ("true", True),
                       ("empty-dict", {})]:
        def mut(t, g, val=val):
            if val is Ellipsis:
                del t["engineeringDelivery"]
            else:
                t["engineeringDelivery"] = val
        add(f"proof-{label}", mut)
    for label, val in [("missing", Ellipsis), ("none", None), ("list", []),
                       ("str", "x"), ("empty-dict", {})]:
        def mut(t, g, val=val):
            if val is Ellipsis:
                del t["engineeringDelivery"]["evidence"]
            else:
                t["engineeringDelivery"]["evidence"] = val
        add(f"evidence-{label}", mut)
    for field, vals in [
            ("schema", ["other", None, 1, SCHEMA + " ", Ellipsis]),
            ("outputDigest", ["nope", None, 5, Ellipsis]),
            ("patchApplyVerified", [1, "true", None, False, Ellipsis]),
            ("projectTestsVerified", [0, None, True, Ellipsis]),
            ("published", [0, None, True, Ellipsis])]:
        for val in vals:
            def mut(t, g, field=field, val=val):
                if val is Ellipsis:
                    del t["engineeringDelivery"][field]
                else:
                    t["engineeringDelivery"][field] = val
            add(f"proof.{field}={val!r}", mut)
    for field, vals in [
            ("taskId", ["x", None, Ellipsis]), ("goalId", ["x", None, Ellipsis]),
            ("taskRevision", [3, 2.0, "2", None, Ellipsis]),
            ("planDigest", ["x", None, Ellipsis]),
            ("invocation", ["x", None, Ellipsis])]:
        for val in vals:
            def mut(t, g, field=field, val=val):
                if val is Ellipsis:
                    del t["engineeringDelivery"]["evidence"][field]
                else:
                    t["engineeringDelivery"]["evidence"][field] = val
            add(f"evidence.{field}={val!r}", mut)
    for label, val in [("missing", Ellipsis), ("none", None), ("empty", {}),
                       ("empty-str", ""), ("list-truthy", [1]),
                       ("int-truthy", 1), ("str-truthy", "run")]:
        def mut(t, g, val=val):
            if val is Ellipsis:
                del t["textExecution"]
            else:
                t["textExecution"] = val
        add(f"run-{label}", mut)
    # run outputDigest 同值非 str / 跨类型相等
    for label, val in [("int5", 5), ("none", None), ("true", True),
                       ("list", ["out"])]:
        def mut(t, g, val=val):
            t["engineeringDelivery"]["outputDigest"] = val
            t["textExecution"]["outputDigest"] = val
        add(f"digest-same-{label}", mut)
    add("digest-subclass-str", lambda t, g: (
        t["engineeringDelivery"].__setitem__("outputDigest", type("S", (str,), {})("out"))))
    # task/goal 键缺失（仅判定链走到才抛）与 goal 形态
    for key in ("id", "root", "revision"):
        add(f"task-missing-{key}", lambda t, g, key=key: t.pop(key))
    add("task-missing-id-schema-bad", lambda t, g: (
        t.pop("id"), t["engineeringDelivery"].__setitem__("schema", "bad")))
    add("goal-missing-digest", lambda t, g: g.pop("digest"))
    for label, goal in [("none", None), ("list", []), ("str", "plan"),
                        ("int", 1)]:
        task, _ = good()
        out.append((f"goal-{label}", task, goal))
    add("revision-bool-true", lambda t, g: (
        t.__setitem__("revision", True),
        t["engineeringDelivery"]["evidence"].__setitem__("taskRevision", 1)))
    add("extra-fields", lambda t, g: (
        t["engineeringDelivery"].__setitem__("extra", 1),
        t["engineeringDelivery"]["evidence"].__setitem__("extra", 2)))
    # 交叉子集：三布尔门 × schema × evidence.taskId
    for schema_ok, patch, tests, published, tid_ok in itertools.product(
            (True, False), (True, 1), (False, 0), (False, True), (True, False)):
        def mut(t, g, s=schema_ok, p=patch, te=tests, pu=published, ti=tid_ok):
            proof = t["engineeringDelivery"]
            proof["schema"] = SCHEMA if s else "bad"
            proof["patchApplyVerified"] = p
            proof["projectTestsVerified"] = te
            proof["published"] = pu
            proof["evidence"]["taskId"] = "t" if ti else "x"
        add(f"cross-{schema_ok}-{patch!r}-{tests!r}-{published!r}-{tid_ok}", mut)
    return out


def fact_case(proof=True, evidence=True, fail_at=None):
    case = {"kind": "delivery", "proofIsDict": proof,
            "evidenceIsDict": evidence if proof else None}
    for i, name in enumerate(CHECKS):
        if not proof or not evidence:
            case[name] = None
        elif fail_at is None:
            case[name] = False
        elif i < fail_at:
            case[name] = False
        elif i == fail_at:
            case[name] = True
        else:
            case[name] = None
    return case


def oracle_verdict(case):
    if not case["proofIsDict"]:
        failed = "proofNotDict"
    elif not case["evidenceIsDict"]:
        failed = "evidenceNotDict"
    else:
        failed = next((n for n in CHECKS if case[n]), None)
    return json.dumps({"recorded": failed is None, "failedCheck": failed},
                      ensure_ascii=False, separators=(",", ":"))


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP goal-projection matrix: binary missing {BIN}")
        return 2
    # 1. 公共名等价
    vs = variants()
    for label, task, goal in pick(vs, 40):
        check(f"equiv {label}",
              outcome(lambda: gp.delivery_recorded_python(
                  copy.deepcopy(task), copy.deepcopy(goal))),
              outcome(lambda: gp.delivery_recorded(
                  copy.deepcopy(task), copy.deepcopy(goal))))
    # 事实 case 直连 Rust vs 独立 oracle
    cases = [fact_case(), fact_case(proof=False), fact_case(evidence=False)]
    cases += [fact_case(fail_at=i) for i in range(len(CHECKS))]
    for case in pick(cases, 6):
        proc = subprocess.run([str(BIN), "goal-projection-check", "--stdin"],
                              input=json.dumps({"cases": [case]}),
                              capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "")},
                              timeout=30)
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["GOAL_PROJECTION_RUST_CHECK"] = "0"
    try:
        for label, task, goal in pick(vs, 12):
            check(f"rollback {label}",
                  outcome(lambda: gp.delivery_recorded_python(
                      copy.deepcopy(task), copy.deepcopy(goal))),
                  outcome(lambda: gp.delivery_recorded(
                      copy.deepcopy(task), copy.deepcopy(goal))))
    finally:
        del os.environ["GOAL_PROJECTION_RUST_CHECK"]

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # 3. fail-closed：缺二进制
        os.environ["CONSOLE_CORE_BIN"] = str(root / "nope")
        try:
            task, goal = good()
            check("missing-bin false", False, gp.delivery_recorded(task, goal))
            check("missing-bin LAST_RUST_ERROR", True, bool(gp.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        # 假 verdict A：恒 recorded=true（schema 已坏，必被护栏拒）
        fake = write_fake("fake-a",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'recorded':True,'failedCheck':None},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            task, goal = good()
            task["engineeringDelivery"]["schema"] = "bad"
            check("fake-verdict always-true rejected", False,
                  gp.delivery_recorded(task, goal))
            check("fake-verdict LAST_RUST_ERROR", True, bool(gp.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒 recorded=false（全好必被护栏拒，记 error）
        fake = write_fake("fake-b",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'recorded':False,'failedCheck':'schemaMismatch'},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            task, goal = good()
            check("fake-verdict always-false false", False,
                  gp.delivery_recorded(task, goal))
            check("fake-verdict B LAST_RUST_ERROR", True,
                  bool(gp.LAST_RUST_ERROR))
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
            f"failed=next((n for n in {CHECKS!r} if case[n]),None)\n"
            "v=json.dumps({'recorded':failed is None,"
            "'failedCheck':failed},separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["GOAL_PROJECTION_SECRET_PROBE"] = MARKER
        try:
            task, goal = good()
            task["id"] = MARKER
            task["engineeringDelivery"]["evidence"]["taskId"] = MARKER
            task["engineeringDelivery"]["outputDigest"] = MARKER
            task["textExecution"]["outputDigest"] = MARKER
            task["textExecution"]["invocation"] = MARKER
            task["engineeringDelivery"]["evidence"]["invocation"] = MARKER
            goal["digest"] = MARKER
            task["engineeringDelivery"]["evidence"]["planDigest"] = MARKER
            check("capture recorded", True, gp.delivery_recorded(task, goal))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False, MARKER in captured["stdin"])
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["GOAL_PROJECTION_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    bad_chain = fact_case(fail_at=0)
    bad_chain["outputDigestMismatch"] = False
    bad_proof = fact_case(proof=False)
    bad_proof["evidenceIsDict"] = True
    bad_evidence = fact_case(evidence=False)
    bad_evidence["schemaMismatch"] = False
    bad_null = fact_case()
    bad_null["publishedNotFalse"] = None
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields", json.dumps({"cases": [{"kind": "delivery"}]})),
            ("chain fact inconsistent", json.dumps({"cases": [bad_chain]})),
            ("proof fact inconsistent", json.dumps({"cases": [bad_proof]})),
            ("evidence fact inconsistent",
             json.dumps({"cases": [bad_evidence]})),
            ("null in full chain", json.dumps({"cases": [bad_null]}))]:
        proc = subprocess.run([str(BIN), "goal-projection-check", "--stdin"],
                              input=payload, capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "")},
                              timeout=30)
        check(f"{label} exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "goal-projection-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"goal-projection matrix pool={pool} fails={len(fails)}"
          f"{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
