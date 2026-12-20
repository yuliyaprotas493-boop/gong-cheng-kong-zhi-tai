#!/usr/bin/env python3
"""github_issue_queue inbox 摘要有效性判定矩阵：Rust
issue-inbox-summary-check 单判定 vs Python oracle（加速
Rust25，工部施工待刑部独立审；MiniMax/GLM 额度0零调用
明标降级，DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/github_issue_queue.py
_valid_inbox_summary 判定（非 dict/缺 required/有 extra
即无效；status/workflow/sourceIssueId/
sourceLinearIssueId 四子判定按 kind 分支、kind/title/
reference/url/receivedAt 终链 and 短路）迁 Rust
（backend/core-rust/src/issue_inbox_summary.rs），薄壳只
提取布尔/枚举事实保 oracle 访问/短路顺序（value/title/
reference/url/kind/source/id 原文、路径、密钥不入
stdin，env 仅 PATH）；原判定留 _valid_inbox_summary_python
作 oracle/回滚（ISSUE_INBOX_SUMMARY_RUST_CHECK=0 纯
Python 降级非等价明标）。_safe_source_url 解析/正则、
linear UUID 正则、队列 IO/锁/签名校验/摘要组装留
Python 明标未迁。本矩阵验：
1. 等价：value/source 变体网格公共名 _valid_inbox_summary
   Rust 路径 vs oracle 结果/异常类型+文案逐字相等；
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
import itertools
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import github_issue_queue as q

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
UUID = "123e4567-e89b-12d3-a456-426614174000"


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


def good(kind="issue", source="github"):
    value = {"kind": kind, "title": "t", "reference": "#1",
             "receivedAt": 1700000000}
    if kind == "issue_status":
        value["ticketStatus"] = "open"
    if kind in ("issue", "issue_comment", "issue_update", "issue_status"):
        value["sourceIssueId"] = 7
    if kind == "linear_issue_status":
        value["workflowStatus"] = "In Progress"
    return value, source


def outcome(fn):
    try:
        return ("ok", fn())
    except Exception as exc:  # noqa: BLE001 - 比对异常类型+文案
        return (type(exc).__name__, str(exc))


def variants():
    """(label, value, source) 变体网格。"""
    out = []

    def add(label, value, source="github"):
        out.append((label, value, source))

    for kind in ("issue", "issue_update", "issue_comment", "check_run",
                 "pull_request_review", "pull_request_review_comment",
                 "issue_status"):
        v, s = good(kind)
        add(f"good-github-{kind}", v, s)
    for kind in ("linear_issue", "linear_issue_update",
                 "linear_issue_status", "linear_issue_comment"):
        v, s = good(kind, "linear")
        add(f"good-linear-{kind}", v, s)
        v2, _ = good(kind, "linear")
        v2["sourceLinearIssueId"] = UUID
        add(f"good-linear-uuid-{kind}", v2, "linear")
    for label, val in [("none", None), ("list", []), ("str", "x"),
                       ("int", 1), ("true", True), ("empty-dict", {})]:
        add(f"value-{label}", val)
    for key in ("kind", "title", "reference", "receivedAt"):
        v, s = good()
        del v[key]
        add(f"missing-{key}", v, s)
    v, s = good()
    v["extra"] = 1
    add("extra-key", v, s)
    for label, kind in [("unknown", "bogus"), ("none", None), ("int", 3),
                        ("list", ["issue"]), ("empty", "")]:
        v, s = good()
        v["kind"] = kind
        add(f"kind-{label}", v, s)
    for source in ("linear", "bogus", None, 1, ""):
        v, _ = good()
        add(f"issue-source-{source!r}", v, source)
        v, _ = good("issue_status")
        add(f"status-source-{source!r}", v, source)
        v, _ = good("linear_issue_status", "linear")
        add(f"workflow-source-{source!r}", v, source)
    for ts in ("open", "closed", "bogus", None, 1, Ellipsis):
        v, s = good("issue_status")
        if ts is Ellipsis:
            del v["ticketStatus"]
        else:
            v["ticketStatus"] = ts
        add(f"ticketStatus-{ts!r}", v, s)
        v, s = good()
        if ts is not Ellipsis:
            v["ticketStatus"] = ts
            add(f"ticketStatus-on-issue-{ts!r}", v, s)
    for ws in ("ok", "", "  ", "x" * 128, "x" * 129, "a\x00b", None, 5,
               Ellipsis):
        v, s = good("linear_issue_status", "linear")
        if ws is Ellipsis:
            del v["workflowStatus"]
        else:
            v["workflowStatus"] = ws
        add(f"workflowStatus-{ws!r:.40}", v, s)
        v, s = good()
        if ws is not Ellipsis:
            v["workflowStatus"] = ws
            add(f"workflowStatus-on-issue-{ws!r:.40}", v, s)
    for sid in (7, 0, -1, True, 7.0, "7", None, Ellipsis):
        for kind in ("issue", "issue_update", "check_run"):
            v, s = good(kind)
            if sid is Ellipsis:
                v.pop("sourceIssueId", None)
            else:
                v["sourceIssueId"] = sid
            add(f"sourceIssueId-{kind}-{sid!r}", v, s)
    for lid in (UUID, UUID.upper(), "bogus", None, 5, Ellipsis):
        for kind in ("linear_issue", "issue"):
            v, s = good(kind, "linear" if kind.startswith("linear")
                        else "github")
            if lid is Ellipsis:
                v.pop("sourceLinearIssueId", None)
            else:
                v["sourceLinearIssueId"] = lid
            add(f"sourceLinearIssueId-{kind}-{lid!r:.40}", v, s)
    for field, vals in [
            ("title", ["", "x" * 160, "x" * 161, None, 5, ["t"]]),
            ("reference", ["", "x" * 128, "x" * 129, None, 5]),
            ("receivedAt", [None, 0, -1, 1.5, -0.5, float("inf"),
                            float("nan"), True, "1", [1]])]:
        for val in vals:
            v, s = good()
            v[field] = val
            add(f"{field}-{val!r:.40}", v, s)
    for url in ("", "https://github.com/org/repo/issues/1",
                "https://github.com/org/repo/pull/2",
                "https://evil.example/org/repo/issues/1",
                "http://github.com/org/repo/issues/1",
                "https://github.com/org/repo/issues/1?x=1",
                None, 5, Ellipsis):
        v, s = good()
        if url is Ellipsis:
            pass
        else:
            v["url"] = url
        add(f"url-github-{url!r:.50}", v, s)
        v, s = good("linear_issue", "linear")
        if url is not Ellipsis:
            v["url"] = url
        add(f"url-linear-{url!r:.50}", v, s)
    v, s = good("linear_issue", "linear")
    v["url"] = "https://linear.app/team/issue/ABC-1"
    add("url-linear-good", v, s)
    # 交叉子集：kind × source × ticketStatus 在场 × sourceIssueId 形态
    for kind, source, has_ts, sid in itertools.product(
            ("issue", "issue_status", "linear_issue_status"),
            ("github", "linear"), (True, False), (7, Ellipsis)):
        v, _ = good(kind, source)
        if has_ts:
            v["ticketStatus"] = "open"
        else:
            v.pop("ticketStatus", None)
        if sid is Ellipsis:
            v.pop("sourceIssueId", None)
        else:
            v["sourceIssueId"] = sid
        add(f"cross-{kind}-{source}-{has_ts}-{sid!r}", v, source)
    return out


def fact_case(**over):
    case = {"kind": "inbox_summary", "valueIsDict": True,
            "requiredSubset": True, "hasExtraKeys": False,
            "statusKindIsIssueStatus": False, "statusSourceGithub": None,
            "ticketStatusOpenClosed": None, "ticketStatusNotIn": True,
            "workflowKindIsLinearIssueStatus": False,
            "workflowSourceLinear": None, "workflowIsStr": None,
            "workflowStripNonEmpty": None, "workflowLenLe128": None,
            "workflowNoNul": None, "workflowNotIn": True,
            "sidKindCat": "issue_comment", "sidSourceGithub": True,
            "sidNotIn": False, "sidTypeInt": True, "sidPositive": True,
            "linearKindInSet": False, "linearNotIn": True,
            "linearSourceLinear": None, "linearIdIsStr": None,
            "linearIdUuid": None, "kindIsStr": True, "kindInKinds": True,
            "titleIsStr": True, "titleLenLe160": True,
            "referenceIsStr": True, "referenceLenLe128": True,
            "urlIsStr": True, "urlEmptyOrSafe": True,
            "receivedIsNone": True, "receivedTypeNumeric": None,
            "receivedNonNeg": None, "receivedFiniteOk": None}
    case.update(over)
    return case


def oracle_verdict(case):
    return q._expected_for(case)


def run_bin(payload):
    return subprocess.run(
        [str(BIN), "issue-inbox-summary-check", "--stdin"],
        input=payload, capture_output=True, text=True,
        env={"PATH": os.environ.get("PATH", "")}, timeout=30)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP issue-inbox-summary matrix: binary missing {BIN}")
        return 2
    # 1. 公共名等价
    vs = variants()
    for label, value, source in pick(vs, 48):
        check(f"equiv {label}",
              outcome(lambda: q._valid_inbox_summary_python(
                  copy.deepcopy(value), source)),
              outcome(lambda: q._valid_inbox_summary(
                  copy.deepcopy(value), source)))
    # 事实 case 直连 Rust vs 独立 oracle
    tail_null = {name: None for name in (
        "titleIsStr", "titleLenLe160", "referenceIsStr",
        "referenceLenLe128", "urlIsStr", "urlEmptyOrSafe",
        "receivedIsNone")}
    cases = [fact_case(),
             fact_case(receivedIsNone=False, receivedTypeNumeric=True,
                       receivedNonNeg=True, receivedFiniteOk=True),
             fact_case(receivedIsNone=False, receivedTypeNumeric=False),
             fact_case(ticketStatusNotIn=False, **tail_null),
             fact_case(kindIsStr=False, kindInKinds=None, **tail_null),
             fact_case(titleLenLe160=False,
                       **{k: None for k in tail_null
                          if k not in ("titleIsStr", "titleLenLe160")})]
    for case in pick(cases, 4):
        proc = run_bin(json.dumps({"cases": [case]}))
        got = None
        if proc.returncode == 0:
            got = json.loads(proc.stdout)["results"][0]["value"]
        check(f"fact {oracle_verdict(case)}", oracle_verdict(case), got)
    # 2. 回滚
    os.environ["ISSUE_INBOX_SUMMARY_RUST_CHECK"] = "0"
    try:
        for label, value, source in pick(vs, 12):
            check(f"rollback {label}",
                  outcome(lambda: q._valid_inbox_summary_python(
                      copy.deepcopy(value), source)),
                  outcome(lambda: q._valid_inbox_summary(
                      copy.deepcopy(value), source)))
    finally:
        del os.environ["ISSUE_INBOX_SUMMARY_RUST_CHECK"]

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # 3. fail-closed：缺二进制
        os.environ["CONSOLE_CORE_BIN"] = str(root / "nope")
        try:
            v, s = good()
            check("missing-bin false", False, q._valid_inbox_summary(v, s))
            check("missing-bin LAST_RUST_ERROR", True, bool(q.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

        def write_fake(name, body):
            fake = root / name
            fake.write_text("#!/usr/bin/env python3\n" + body)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            return fake

        # 假 verdict A：恒 valid=true（title 已坏，必被护栏拒）
        fake = write_fake("fake-a",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'valid':True,'failedCheck':None},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            v, s = good()
            v["title"] = "x" * 161
            check("fake-verdict always-true rejected", False,
                  q._valid_inbox_summary(v, s))
            check("fake-verdict LAST_RUST_ERROR", True, bool(q.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 假 verdict B：恒 valid=false（全好必被护栏拒，记 error）
        fake = write_fake("fake-b",
            "import json,sys\n"
            "sys.stdin.read()\n"
            "v=json.dumps({'valid':False,'failedCheck':'titleTooLong'},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(fake)
        try:
            v, s = good()
            check("fake-verdict always-false false", False,
                  q._valid_inbox_summary(v, s))
            check("fake-verdict B LAST_RUST_ERROR", True,
                  bool(q.LAST_RUST_ERROR))
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
        # 4. capture：env 仅 PATH、stdin 无 marker
        cap_out = root / "cap.json"
        cap = write_fake("cap-core",
            "import json,os,sys\n"
            "raw=sys.stdin.read()\n"
            f"open({str(cap_out)!r},'a').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':raw})+'\\n')\n"
            "v=json.dumps({'valid':True,'failedCheck':None},"
            "separators=(',',':'))\n"
            "print(json.dumps({'ok':True,'results':"
            "[{'status':'ok','value':v}]}))\n")
        os.environ["CONSOLE_CORE_BIN"] = str(cap)
        os.environ["ISSUE_INBOX_SUMMARY_SECRET_PROBE"] = MARKER
        try:
            v, s = good()
            v["title"] = MARKER
            v["reference"] = MARKER
            check("capture valid", True, q._valid_inbox_summary(v, s))
            lines = cap_out.read_text().splitlines()
            check("capture spawns", 1, len(lines))
            captured = json.loads(lines[0])
            check("capture env only PATH", True,
                  "PATH" in captured["env"]
                  and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture stdin no marker", False, MARKER in captured["stdin"])
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
            del os.environ["ISSUE_INBOX_SUMMARY_SECRET_PROBE"]

    # 5. 畸形直连 exit 2
    bad_chain = fact_case(kindIsStr=False)  # 失败后仍带后续事实
    bad_branch = fact_case(statusSourceGithub=True)  # 分支外非 null
    bad_null = fact_case(urlEmptyOrSafe=None)  # 全好链中途 null
    bad_cat = fact_case(sidKindCat="bogus_cat")
    gate = fact_case(valueIsDict=False, requiredSubset=None,
                     hasExtraKeys=None, sidKindCat=None,
                     **{name: None for name in (
                         "statusKindIsIssueStatus", "ticketStatusNotIn",
                         "workflowKindIsLinearIssueStatus", "workflowNotIn",
                         "sidSourceGithub", "sidNotIn", "sidTypeInt",
                         "sidPositive", "linearKindInSet", "linearNotIn",
                         "kindIsStr", "kindInKinds", "titleIsStr",
                         "titleLenLe160", "referenceIsStr",
                         "referenceLenLe128", "urlIsStr", "urlEmptyOrSafe",
                         "receivedIsNone")})
    bad_gate = dict(gate, ticketStatusNotIn=True)
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("missing fields",
             json.dumps({"cases": [{"kind": "inbox_summary"}]})),
            ("chain fact inconsistent", json.dumps({"cases": [bad_chain]})),
            ("branch fact inconsistent", json.dumps({"cases": [bad_branch]})),
            ("gate fact inconsistent", json.dumps({"cases": [bad_gate]})),
            ("bad sidKindCat", json.dumps({"cases": [bad_cat]})),
            ("null in full chain", json.dumps({"cases": [bad_null]}))]:
        check(f"{label} exit2", 2, run_bin(payload).returncode)
    proc = subprocess.run([str(BIN), "issue-inbox-summary-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    # 门 case 直连应 ok
    proc = run_bin(json.dumps({"cases": [gate]}))
    got = None
    if proc.returncode == 0:
        got = json.loads(proc.stdout)["results"][0]["value"]
    check("gate fact verdict", oracle_verdict(gate), got)
    print(f"issue-inbox-summary matrix pool={pool} fails={len(fails)}"
          f"{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
