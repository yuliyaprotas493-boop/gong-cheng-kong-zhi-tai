#!/usr/bin/env python3
"""issue_event pure-function matrix: Python oracle vs Rust console-core.

Each case is evaluated twice: through backend/orca/issue_event Python
原判定 _*_python (oracle; 薄壳切换后公共名已是 Rust 单判定, oracle 不得
走公共名自比造绿) and piped to `console-core issue-event-check --stdin`.
Protocol: stdin {"cases":[...]}; stdout {"ok":true,"results":[...]}.
Each result: {"status":"ok","value":v} or
{"status":"error","errorType":t,"error":m}; value 为 bool / null /
status 对象 / changed 数组, 按 kind 验形状 (bool 不许以 1 冒充)。
Kinds: linear_update_changes_content(event) /
linear_issue_status_change(event) /
linear_comment_author_allowed(policy,event) /
github_issue_update_changes(event)。
verify/HMAC/secret 不迁 Rust: 明标排除, 不生成用例、不计入对照。
casefold 表锚 Python 3.12 / Unicode 15.0: full 跑全码点分块扫
(孤立代理 D800-DFFF 非 JSON 域, 排除并明标), 升级 Python/Rust 必重跑。
另抽样核 Python 薄壳公共名 (事实提取) 与 oracle 一致, 并核回滚开关、
二进制缺失/假二进制畸形输出 (缺 value 键、stdout 非法 UTF-8) 两档
×四件 fail-closed, 及 capture 假二进制核子进程 stdin/env 无 secret
(最小 env 仅 PATH)。--quick runs a deterministic subset; CI runs
--quick after cargo build; binary missing / not wired reports SKIP
(明标未接通) and exits nonzero, never fabricating green.
"""
import copy, itertools, json, math, os, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import issue_event as ie
fails = []

def check(label, py, rust):
    if py != rust:
        fails.append((label, py, rust))
        if len(fails) <= 20:
            print("MISMATCH", label, "py=", repr(py)[:300], "rust=", repr(rust)[:300])

def _int_repr(v):
    try:
        return str(v)
    except ValueError:
        pass
    n = int(v)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n); chunks = []
    while n:
        n, rem = divmod(n, 10 ** 1000); chunks.append(rem)
    return sign + str(chunks.pop()) + "".join(f"{c:01000d}" for c in reversed(chunks))

def enc(v):
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return {"__pnum": True, "kind": "int", "repr": _int_repr(v)}
    if isinstance(v, float):
        d = {"__pnum": True, "kind": "float", "repr": str(v)}
        if math.isfinite(v):
            d["value"] = v
        else:
            d["value"] = 0
            d["special"] = "nan" if math.isnan(v) else ("inf" if v > 0 else "-inf")
        return d
    if isinstance(v, list):
        return [enc(x) for x in v]
    if isinstance(v, tuple):
        return {"__tuple": [enc(x) for x in v]}
    if isinstance(v, dict):
        return {"__dict": [[enc(k), enc(x)] for k, x in v.items()]}
    return {"__other_type": type(v).__name__}

def norm(v):
    """类型敏感规范化: True != 1, [] != (), dict 键序无关。"""
    if v is None or isinstance(v, (bool, str)):
        return (type(v).__name__, v)
    if isinstance(v, list):
        return ("list", tuple(norm(x) for x in v))
    if isinstance(v, dict):
        return ("dict", tuple(sorted((k, norm(x)) for k, x in v.items())))
    return (type(v).__name__, repr(v))

def oracle(c):
    try:
        k = c["kind"]
        if k == "linear_update_changes_content":
            value = ie._linear_update_changes_content_python(c["event"])
        elif k == "linear_issue_status_change":
            value = ie._linear_issue_status_change_python(c["event"])
        elif k == "linear_comment_author_allowed":
            value = ie._linear_comment_author_allowed_python(c["policy"], c["event"])
        elif k == "github_issue_update_changes":
            value = ie._github_issue_update_changes_python(c["event"])
        else:
            raise ValueError("unknown kind: %r" % (k,))
        return ("ok", norm(value))
    except Exception as e:
        return ("exc", type(e).__name__, str(e))

def shape_ok(kind, v):
    if kind in ("linear_update_changes_content", "linear_comment_author_allowed"):
        return type(v) is bool
    if kind == "linear_issue_status_change":
        return v is None or (isinstance(v, dict)
            and set(v) == {"previousId", "id", "name", "type"}
            and (v["previousId"] is None or isinstance(v["previousId"], str))
            and isinstance(v["id"], str) and isinstance(v["name"], str)
            and (v["type"] is None or isinstance(v["type"], str)))
    return (isinstance(v, list)
            and all(isinstance(x, str) and x in ("title", "body") for x in v)
            and v == [f for f in ("title", "body") if f in v])

def rust_results(cases):
    binp = Path(os.environ.get("CONSOLE_CORE_BIN")
                or ROOT / "backend/core-rust/target/release/console-core")
    if not binp.exists():
        return None, "binary missing: " + str(binp)
    enc_cases = [{k: (v if k == "kind" else enc(v)) for k, v in c.items()}
                 for c in cases]
    # 按序列化体积组批 (casefold 全码点扫单例数 KB, 不按例数硬切)
    batches, cur, cur_size = [], [], 0
    for c, ec in zip(cases, enc_cases):
        size = len(json.dumps(ec))
        if cur and cur_size + size > 2_000_000:
            batches.append(cur); cur, cur_size = [], 0
        cur.append((c, ec)); cur_size += size
    if cur:
        batches.append(cur)
    out = []
    for batch in batches:
        try:
            p = subprocess.run([str(binp), "issue-event-check", "--stdin"],
                               input=json.dumps({"cases": [ec for _, ec in batch]}),
                               capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return None, "timeout"
        except OSError as ex:
            return None, "os error: " + repr(ex)
        if p.returncode != 0:
            return None, "exit code %d: %s" % (p.returncode, p.stderr[:200])
        try:
            data = json.loads(p.stdout)
        except Exception as ex:
            return None, "stdout not json: " + repr(ex)
        if not isinstance(data, dict) or data.get("ok") is not True:
            return None, "ok is not true"
        res = data.get("results")
        if not isinstance(res, list) or len(res) != len(batch):
            return None, "results not list or length mismatch"
        for (c, _), r in zip(batch, res):
            if isinstance(r, dict) and r.get("status") == "ok" and shape_ok(c["kind"], r.get("value")):
                out.append(("ok", norm(r.get("value"))))
            elif isinstance(r, dict) and r.get("status") == "ok":
                out.append(("exc", "MalformedResult", repr(r)[:200]))
            elif isinstance(r, dict) and r.get("status") == "error":
                out.append(("exc", r.get("errorType"), r.get("error")))
            else:
                out.append(("exc", "MalformedResult", repr(r)[:200]))
    return out, None

NAN = float("nan"); INF = float("inf")
# 相等敏感值域 (other_type 值不保真, 不入此池; 类别敏感处另用)
EQ_VALS = [None, True, False, 0, 1, 2, -1, 0.0, -0.0, 1.0, 1.5, NAN, INF, -INF,
           "", "a", "A", "title", [], [1], [True], ["a"], {}, {"x": 1},
           {"x": True}, (1,), ("a",), 10 ** 30, -(10 ** 30), 2 ** 53 + 1,
           float(2 ** 53)]
NON_DICT = [None, True, False, 0, 1, 1.0, "", "x", [], ["a"], (), ("a",)]
PY_SPACES = ["\t", "\n", "\x0b", "\x0c", "\r", "\x1c", "\x1d", "\x1e", "\x1f",
             " ", "\x85", "\xa0", "\u1680", "\u2000", "\u2007", "\u200a",
             "\u2028", "\u2029", "\u202f", "\u205f", "\u3000"]
NOT_SPACES = ["\x00", "\x1b", "\x7f", "\u200b", "\u200c", "\ufeff", "\u00ad", "a"]

def content_cases():
    out = []
    def add(label, event):
        out.append((f"content:{label}",
                    {"kind": "linear_update_changes_content", "event": event}))
    for v in NON_DICT:
        add(f"event={v!r}", v)
    for v in NON_DICT + [{}]:
        add(f"updatedFrom={v!r}", {"updatedFrom": v, "data": {"title": "a"}})
        add(f"data={v!r}", {"updatedFrom": {"title": "a"}, "data": v})
    add("no-updatedFrom", {"data": {"title": "a"}})
    add("no-data", {"updatedFrom": {"title": "a"}})
    add("empty", {})
    add("extra-keys", {"updatedFrom": {"stateId": "s1", "title": "a"},
                       "data": {"title": "a", "description": "d"}})
    # title 前后值全交叉 (bool/int/float/nan/容器相等语义)
    for prev, cur in itertools.product(EQ_VALS, repeat=2):
        add(f"title {prev!r}->{cur!r}",
            {"updatedFrom": {"title": prev}, "data": {"title": cur}})
    for prev in EQ_VALS:
        add(f"title {prev!r}->missing", {"updatedFrom": {"title": prev}, "data": {}})
        add(f"desc {prev!r}->missing",
            {"updatedFrom": {"description": prev}, "data": {"title": "x"}})
    for prev, cur in [(None, ""), ("", None), (None, None), ("d1", "d2"),
                      ("d", "d"), (0, False), (1, True)]:
        add(f"desc {prev!r}->{cur!r}",
            {"updatedFrom": {"description": prev}, "data": {"description": cur}})
    add("both-same", {"updatedFrom": {"title": "a", "description": "d"},
                      "data": {"title": "a", "description": "d"}})
    add("desc-changed", {"updatedFrom": {"title": "a", "description": "d"},
                         "data": {"title": "a", "description": "e"}})
    return out

def status_event(old="s1", sid="s2", name="Doing", stype="started", **kw):
    state = {"id": sid, "name": name}
    if stype != "<missing>":
        state["type"] = stype
    ev = {"updatedFrom": {"stateId": old}, "data": {"state": state}}
    ev.update(kw)
    return ev

TOKEN_BAD = ["", "a b", "a/b", "a\\b", "é", "a\n", "a\x00", "a+b", "a~b",
             "A" * 129, "é" * 128, None, True, False, 0, 1, 1.0, [], {},
             ("s",), ["s"]]
TOKEN_OK = ["s1", "a.b_c:d-e", "A" * 128, "0", "-", ".", ":", "_"]

def status_cases():
    out = []
    def add(label, event):
        out.append((f"status:{label}",
                    {"kind": "linear_issue_status_change", "event": event}))
    for v in NON_DICT:
        add(f"event={v!r}", v)
    for v in NON_DICT + [{}]:
        add(f"updatedFrom={v!r}", {"updatedFrom": v, "data": {"state": {}}})
    add("no-stateId", {"updatedFrom": {"title": "a"}, "data": {"state": {}}})
    add("no-data", {"updatedFrom": {"stateId": "s1"}})
    for v in NON_DICT:
        add(f"data={v!r}", {"updatedFrom": {"stateId": "s1"}, "data": v})
        add(f"state={v!r}", {"updatedFrom": {"stateId": "s1"},
                             "data": {"state": v}})
    add("no-state", {"updatedFrom": {"stateId": "s1"}, "data": {}})
    for old in TOKEN_OK + [None]:
        add(f"old={old!r}", status_event(old=old))
    for old in TOKEN_BAD:
        if old is None:
            continue
        add(f"old-bad={old!r}", status_event(old=old))
    for sid in TOKEN_OK:
        add(f"id={sid!r}", status_event(old="other", sid=sid))
    for sid in TOKEN_BAD:
        add(f"id-bad={sid!r}", status_event(sid=sid))
    add("same-id", status_event(old="s2", sid="s2"))
    add("same-token-chars", status_event(old="a.b:c-d_e", sid="a.b:c-d_e"))
    # ASCII 全字符类扫: 单字符 old/id/type
    for code in range(128):
        ch = chr(code)
        add(f"old-ascii-{code}", status_event(old=ch))
        add(f"id-ascii-{code}", status_event(sid=ch))
        add(f"type-ascii-{code}", status_event(stype=ch))
    names = ["Doing", " x ", "é", "😀", "a" * 128, "é" * 128, "😀" * 128,
             "a" * 129, "é" * 129, "😀" * 129, " " * 127 + "a",
             " " * 128 + "a", "", "a\x00b", "\x00", None, True, 1, 1.0,
             [], {}, ("x",)]
    names += PY_SPACES + [s + s for s in PY_SPACES] + NOT_SPACES
    names += [s + "a" + s for s in PY_SPACES[:6]]
    for name in names:
        add(f"name={name!r}", status_event(name=name))
    # strip 候选码点扫 (Python 空白集邻域)
    cand = (list(range(0x00, 0x21)) + list(range(0x7f, 0xa2))
            + [0x1680] + list(range(0x2000, 0x200c))
            + list(range(0x2028, 0x2030)) + [0x205f, 0x3000, 0xfeff])
    for code in cand:
        add(f"name-strip-U+{code:04X}", status_event(name=chr(code)))
    types = ["<missing>", None, "started", "a-b_c", "A" * 32, "A" * 33, "",
             "a b", "a.b", "a:b", "é", "a\n", True, False, 0, 1, 1.0, [],
             {}, ("x",)]
    for stype in types:
        add(f"type={stype!r}", status_event(stype=stype))
    # 组合: old 合法性 x id 合法性 x name 合法性 (错误文案同一, 验短路不漏)
    for old, sid, name in itertools.product(
            [None, "s1", "bad id", 1], ["s2", "bad id", None],
            ["Doing", "", None]):
        add(f"combo old={old!r} id={sid!r} name={name!r}",
            status_event(old=old, sid=sid, name=name))
    return out

def comment_event(uid="user-1", etype="Comment", action="create"):
    return {"type": etype, "action": action, "data": {"userId": uid}}

def comment_cases():
    out = []
    def add(label, policy, event):
        out.append((f"comment:{label}",
                    {"kind": "linear_comment_author_allowed",
                     "policy": policy, "event": event}))
    ok_pol = {"acceptIssueComments": True, "issueCommenterIds": ["user-1"]}
    for pol in NON_DICT + [{1}, b"x"]:
        add(f"policy={pol!r}", pol, comment_event())
    for accept in [True, False, 1, 0, 1.0, "true", None, [], [True]]:
        add(f"accept={accept!r}",
            {"acceptIssueComments": accept, "issueCommenterIds": ["user-1"]},
            comment_event())
    add("accept-missing", {"issueCommenterIds": ["user-1"]}, comment_event())
    add("accept-missing-bad-event", {"issueCommenterIds": ["user-1"]}, None)
    for ev in NON_DICT:
        add(f"event={ev!r}", ok_pol, ev)
    for etype in ["Comment", "comment", "COMMENT", "", None, True, 1, []]:
        add(f"type={etype!r}", ok_pol, comment_event(etype=etype))
    for action in ["create", "Create", "created", "update", "", None, True, 1]:
        add(f"action={action!r}", ok_pol, comment_event(action=action))
    for data in NON_DICT + [{}]:
        add(f"data={data!r}", ok_pol,
            {"type": "Comment", "action": "create", "data": data})
    add("no-data", ok_pol, {"type": "Comment", "action": "create"})
    for uid in [None, True, 1, 1.0, [], {}, ("user-1",), "", "USER-1",
                "User-1", "user-2", " user-1", "user-1 "]:
        add(f"uid={uid!r}", ok_pol, comment_event(uid=uid))
    for allowed in [None, True, 1, "user-1", ("user-1",), {"user-1": 1},
                    [], [None], [1, True, [], {}], ["USER-1"], ["x", "user-1"],
                    [None, 1, "user-1"], ["user-2"]]:
        add(f"allowed={allowed!r}",
            {"acceptIssueComments": True, "issueCommenterIds": allowed},
            comment_event())
    add("allowed-missing", {"acceptIssueComments": True}, comment_event())
    # casefold 对 (lowercase 不成立者为主)
    pairs = [("STRASSE", "straße"), ("straße", "STRASSE"), ("Σ", "ς"),
             ("Σ", "σ"), ("ς", "σ"), ("ﬀ", "ff"), ("FF", "ﬀ"),
             ("İ", "i̇"), ("µ", "μ"), ("ſ", "s"), ("K", "k"),
             ("Ꭰ", "ꭰ"), ("ꭰ", "Ꭰ"), ("ᾈ", "ἀι"), ("ᾀ", "ἀι"),
             ("ΟΔΟΣ", "οδοσ"), ("ΟΔΟΣ", "οδος"), ("ǅ", "ǆ"),
             ("Ǆ", "ǆ"), ("ﬀ", "FF"), ("ﬁ", "FI"), ("ǰ", "ǰ"),
             ("ΐ", "ΐ"), ("և", "եւ"), ("ﬀ", "f"), ("ß", "s"),
             ("ABC", "abc"), ("AbC", "aBc"), ("", ""), ("a", "A")]
    for allowed_id, uid in pairs:
        add(f"casefold {allowed_id!r}~{uid!r}",
            {"acceptIssueComments": True, "issueCommenterIds": [allowed_id]},
            comment_event(uid=uid))
    return out

def github_event(action="edited", issue=None, changes=None):
    return {"action": action,
            "issue": {"title": "new", "body": "b2"} if issue is None else issue,
            "changes": {"title": {"from": "old"}} if changes is None else changes}

def github_cases():
    out = []
    def add(label, event):
        out.append((f"github:{label}",
                    {"kind": "github_issue_update_changes", "event": event}))
    for v in NON_DICT:
        add(f"event={v!r}", v)
    for action in ["edited", "opened", "Edited", "EDITED", "", None, True,
                   1, 1.0, []]:
        add(f"action={action!r}", github_event(action=action))
    add("no-action", {"issue": {}, "changes": {"title": {"from": "o"}}})
    for issue in NON_DICT + [{}]:
        add(f"issue={issue!r}", github_event(issue=issue))
    for pr in [None, {}, {"url": "x"}, False]:
        add(f"pull_request={pr!r}",
            github_event(issue={"title": "new", "pull_request": pr}))
    add("no-issue", {"action": "edited", "changes": {"title": {"from": "o"}}})
    for changes in NON_DICT + [{}]:
        add(f"changes={changes!r}", github_event(changes=changes))
    add("no-changes", {"action": "edited", "issue": {"title": "new"}})
    for key in ["labels", "Title", "TITLE", "", 1, True, False, None, 1.0,
                ("title",), "title ", " body"]:
        add(f"extra-key={key!r}",
            github_event(changes={key: {"from": "o"}}))
        add(f"extra-key-plus-title={key!r}",
            github_event(changes={"title": {"from": "old"}, key: {"from": "o"}}))
    for delta in NON_DICT + [{}]:
        add(f"delta={delta!r}", github_event(changes={"title": delta}))
        add(f"body-delta={delta!r}", github_event(changes={"body": delta}))
    # title previous x current
    prevs = ["old", " old ", "new", "", "a" * 256, "a" * 257, "é" * 256,
             "é" * 257, "😀" * 256, "😀" * 257, "a\x00b", "\x00", None,
             True, False, 0, 1, 1.0, [], {}, ("old",)]
    prevs += PY_SPACES + NOT_SPACES
    for prev in prevs:
        add(f"title-from={prev!r}", github_event(changes={"title": {"from": prev}}))
    for cur in ["new", "old", "", None, True, 1, [], {}, "a\x00"]:
        add(f"title-cur={cur!r}",
            github_event(issue={"title": cur}, changes={"title": {"from": "old"}}))
    add("title-cur-missing", github_event(issue={}, changes={"title": {"from": "old"}}))
    add("title-same", github_event(issue={"title": "same"},
                                   changes={"title": {"from": "same"}}))
    # body previous x current
    body_vals = [None, "", " ", "\x1c", "b1", "b2", "a\x00b", True, False,
                 0, 1, 1.0, [], {}, ("b1",)]
    for prev, cur in itertools.product(body_vals, repeat=2):
        add(f"body {prev!r}->{cur!r}",
            github_event(issue={"body": cur}, changes={"body": {"from": prev}}))
    add("body-cur-missing", github_event(issue={}, changes={"body": {"from": "b1"}}))
    add("body-none-to-missing", github_event(issue={}, changes={"body": {"from": None}}))
    add("body-empty-to-missing", github_event(issue={}, changes={"body": {"from": ""}}))
    # 双字段: 顺序/一坏一好 (title 先判)
    add("both", github_event(changes={"body": {"from": "b1"},
                                      "title": {"from": "old"}}))
    add("both-rev", github_event(changes={"title": {"from": "old"},
                                          "body": {"from": "b1"}}))
    add("title-bad-body-ok", github_event(changes={"title": {"from": ""},
                                                   "body": {"from": "b1"}}))
    add("title-ok-body-bad", github_event(changes={"title": {"from": "old"},
                                                   "body": {"from": "b2"}}))
    add("body-only", github_event(changes={"body": {"from": None}}))
    return out

def random_cases(quick):
    rng = random.Random(20261219)
    out = []
    strs = ["a", "A", "old", "new", "", " ", "s1", "s2", "Doing", "started",
            "Comment", "create", "edited", "user-1", "USER-1", "straße",
            "a b", "é" * 130, "x" * 300, None, True, 1, 1.0, [], {}]
    for i in range(300 if quick else 2000):
        kind = rng.choice(["linear_update_changes_content",
                           "linear_issue_status_change",
                           "linear_comment_author_allowed",
                           "github_issue_update_changes"])
        if kind == "linear_update_changes_content":
            ev = {"updatedFrom": {k: rng.choice(EQ_VALS)
                                  for k in ("title", "description")
                                  if rng.random() < 0.8},
                  "data": {k: rng.choice(EQ_VALS)
                           for k in ("title", "description")
                           if rng.random() < 0.8}}
            if rng.random() < 0.1:
                ev[rng.choice(["updatedFrom", "data"])] = rng.choice(NON_DICT)
            case = {"kind": kind, "event": ev}
        elif kind == "linear_issue_status_change":
            ev = status_event(old=rng.choice(strs), sid=rng.choice(strs),
                              name=rng.choice(strs), stype=rng.choice(strs))
            if rng.random() < 0.1:
                ev["data"] = rng.choice(NON_DICT + [{}])
            case = {"kind": kind, "event": ev}
        elif kind == "linear_comment_author_allowed":
            pol = {"acceptIssueComments": rng.choice([True, False, 1, None]),
                   "issueCommenterIds": rng.choice(
                       [["user-1"], ["USER-1", "x"], [], None, "user-1",
                        [rng.choice(strs)]])}
            case = {"kind": kind, "policy": pol,
                    "event": comment_event(uid=rng.choice(strs),
                                           etype=rng.choice(strs),
                                           action=rng.choice(strs))}
        else:
            changes = {}
            for f in ("title", "body"):
                if rng.random() < 0.7:
                    changes[f] = {"from": rng.choice(strs)}
            if rng.random() < 0.15:
                changes[rng.choice(["labels", "x"])] = {"from": "o"}
            ev = {"action": rng.choice(["edited", "opened", None]),
                  "issue": {f: rng.choice(strs) for f in ("title", "body")
                            if rng.random() < 0.9},
                  "changes": changes}
            if rng.random() < 0.1:
                ev["issue"]["pull_request"] = {}
            case = {"kind": kind, "event": ev}
        out.append((f"random-{kind}-{i}", case))
    return out

def casefold_sweep_cases(quick):
    """全码点 casefold 分块扫: 整块字符串相等即逐码点映射全对。

    孤立代理 D800-DFFF 非 JSON 域排除。quick 只扫大小写相关区块。
    """
    out = []
    if quick:
        ranges = [(0x00, 0x3000), (0x1E00, 0x2000), (0x2C00, 0x2E00),
                  (0xA640, 0xA700), (0xAB30, 0xABC0), (0xFB00, 0xFB20),
                  (0x10400, 0x10500), (0x10D40, 0x10D90), (0x118A0, 0x11900),
                  (0x16E40, 0x16EA0), (0x1E900, 0x1E960)]
    else:
        ranges = [(0x00, 0xD800), (0xE000, 0x110000)]
    for lo, hi in ranges:
        for start in range(lo, hi, 4096):
            s = "".join(chr(c) for c in range(start, min(start + 4096, hi)))
            folded = s.casefold()
            pol = {"acceptIssueComments": True, "issueCommenterIds": [folded]}
            out.append((f"casefold-sweep-U+{start:04X}",
                        {"kind": "linear_comment_author_allowed", "policy": pol,
                         "event": comment_event(uid=s)}))
            pol2 = {"acceptIssueComments": True, "issueCommenterIds": [s]}
            out.append((f"casefold-sweep-rev-U+{start:04X}",
                        {"kind": "linear_comment_author_allowed", "policy": pol2,
                         "event": comment_event(uid=folded)}))
    return out

def public_call(c):
    k = c["kind"]
    if k == "linear_update_changes_content":
        return ie.linear_update_changes_content(c["event"])
    if k == "linear_issue_status_change":
        return ie.linear_issue_status_change(c["event"])
    if k == "linear_comment_author_allowed":
        return ie.linear_comment_author_allowed(c["policy"], c["event"])
    return ie.github_issue_update_changes(c["event"])

def thin_shell_checks(cases, quick):
    """抽样核公共名薄壳 (事实提取) 与 oracle 一致; 每例真 spawn 二进制。"""
    target = 150 if quick else 400
    step = max(1, len(cases) // target)
    sample = cases[::step][:target]
    for label, c in sample:
        try:
            got = ("ok", norm(public_call(c)))
        except Exception as e:
            got = ("exc", type(e).__name__, str(e))
        check("thin:" + label, oracle(c), got)
    return len(sample)

def rollback_and_failclosed_checks():
    """回滚走 Python 原判定; 缺失/畸形 fail-closed; secret 不入子进程。"""
    ev = {"updatedFrom": {"stateId": "s1"},
          "data": {"state": {"id": "s2", "name": "Doing"}}}
    gh = github_event()
    pol = {"acceptIssueComments": True, "issueCommenterIds": ["user-1"]}
    saved = {k: os.environ.get(k)
             for k in ("ISSUE_EVENT_RUST_CHECK", "CONSOLE_CORE_BIN",
                       "CONSOLE_EVENT_SECRET", "LINEAR_EVENT_SECRET",
                       "CONSOLE_EVENT_SIGNATURE")}
    try:
        os.environ["ISSUE_EVENT_RUST_CHECK"] = "0"
        os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
        # 回滚: 二进制缺失也不受影响, 纯 Python 降级
        check("rollback:status", ("ok", norm(ie._linear_issue_status_change_python(ev))),
              ("ok", norm(ie.linear_issue_status_change(ev))))
        check("rollback:github", ("ok", norm(["title"])),
              ("ok", norm(ie.github_issue_update_changes(gh))))
        del os.environ["ISSUE_EVENT_RUST_CHECK"]
        # fail-closed: bool 两件 False, status/github 抛 unavailable
        check("failclosed:content", ("ok", norm(False)),
              ("ok", norm(ie.linear_update_changes_content(
                  {"updatedFrom": {"title": "a"}, "data": {"title": "b"}}))))
        check("failclosed:comment", ("ok", norm(False)),
              ("ok", norm(ie.linear_comment_author_allowed(pol, comment_event()))))
        for label, fn in (("status", lambda: ie.linear_issue_status_change(ev)),
                          ("github", lambda: ie.github_issue_update_changes(gh))):
            try:
                fn()
                got = ("ok", "no-raise")
            except ValueError as e:
                got = ("exc", "ValueError",
                       str(e).startswith("issue event check unavailable:"))
            check("failclosed:" + label, ("exc", "ValueError", True), got)
        check("failclosed:LAST_RUST_ERROR", True,
              bool(ie.LAST_RUST_ERROR) and "binary_missing" in ie.LAST_RUST_ERROR)
        # 假二进制畸形输出两档 ×四件 (刑部条件1): 缺 value 键 /
        # stdout 非法 UTF-8 均须收敛 fail-closed, 不泄漏
        # KeyError/UnicodeDecodeError, LAST_RUST_ERROR 记因。
        four = (
            ("content", "false", lambda: ie.linear_update_changes_content(
                {"updatedFrom": {"title": "a"}, "data": {"title": "b"}})),
            ("comment", "false",
             lambda: ie.linear_comment_author_allowed(pol, comment_event())),
            ("status", "raise", lambda: ie.linear_issue_status_change(ev)),
            ("github", "raise", lambda: ie.github_issue_update_changes(gh)),
        )
        fake_bodies = {
            "missing-value":
                "import sys; sys.stdin.read(); "
                "print('{\"ok\":true,\"results\":[{\"status\":\"ok\"}]}')",
            "invalid-utf8":
                "import sys; sys.stdin.buffer.read(); "
                "sys.stdout.buffer.write(b'\\xff\\xfe{\"ok\":true}')",
        }
        with tempfile.TemporaryDirectory() as td:
            for tier, body in fake_bodies.items():
                fake = Path(td) / ("fake-" + tier)
                fake.write_text("#!/usr/bin/env python3\n" + body + "\n")
                fake.chmod(0o755)
                os.environ["CONSOLE_CORE_BIN"] = str(fake)
                for label, mode, fn in four:
                    ie.LAST_RUST_ERROR = None
                    try:
                        value = fn()
                        got = ("ok", value)
                    except Exception as e:  # 泄漏类型在此现形, 不吞
                        got = ("exc", type(e).__name__,
                               str(e).startswith(
                                   "issue event check unavailable:"))
                    want = (("ok", False) if mode == "false"
                            else ("exc", "ValueError", True))
                    check(f"failclosed:{tier}:{label}", want, got)
                    check(f"failclosed:{tier}:{label}:LAST_RUST_ERROR",
                          True, bool(ie.LAST_RUST_ERROR))
            # capture 假二进制 (刑部条件2): 父进程带 secret 时四件
            # stdin 与子进程 env 均无 marker/密钥键 (最小 env 仅 PATH)。
            marker = "matrix-secret-marker-7f3a"
            os.environ["CONSOLE_EVENT_SECRET"] = marker
            os.environ["LINEAR_EVENT_SECRET"] = marker
            os.environ["CONSOLE_EVENT_SIGNATURE"] = marker
            capture = Path(td) / "capture.jsonl"
            fake = Path(td) / "fake-capture"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "data = sys.stdin.read()\n"
                "kind = json.loads(data)['cases'][0]['kind']\n"
                "value = {'linear_update_changes_content': False,\n"
                "         'linear_comment_author_allowed': False,\n"
                "         'linear_issue_status_change': None,\n"
                "         'github_issue_update_changes': ['title']}[kind]\n"
                f"with open({str(capture)!r}, 'a') as fh:\n"
                "    fh.write(json.dumps({'stdin': data,\n"
                "                         'env': dict(os.environ)}) + '\\n')\n"
                "print(json.dumps({'ok': True, 'results': [\n"
                "    {'status': 'ok', 'value': value}]}))\n")
            fake.chmod(0o755)
            os.environ["CONSOLE_CORE_BIN"] = str(fake)
            for label, _mode, fn in four:
                fn()
            rows = [json.loads(line)
                    for line in capture.read_text().splitlines()]
            check("capture:count", 4, len(rows))
            for i, row in enumerate(rows):
                check(f"capture:{i}:stdin-no-secret", True,
                      marker not in row["stdin"])
                check(f"capture:{i}:env-no-secret", True,
                      marker not in json.dumps(row["env"])
                      and "CONSOLE_EVENT_SECRET" not in row["env"]
                      and "LINEAR_EVENT_SECRET" not in row["env"]
                      and "CONSOLE_EVENT_SIGNATURE" not in row["env"])
                # LC_CTYPE 为假二进制 Python 解释器 locale 强制自加,
                # 非父进程传入; 真 Rust 二进制只得 PATH。
                check(f"capture:{i}:env-minimal", True,
                      set(row["env"]) <= {"PATH", "LC_CTYPE"})
        # 孤立代理残余方向 (webhook JSON \ud800 转义可达): 真二进制
        # 下 bool 两件 False、status/github unavailable, 不泄漏。
        os.environ["CONSOLE_CORE_BIN"] = saved["CONSOLE_CORE_BIN"] or str(
            ROOT / "backend/core-rust/target/release/console-core")
        if Path(os.environ["CONSOLE_CORE_BIN"]).is_file():
            lone = "\ud800"
            check("lone-surrogate:content", False,
                  ie.linear_update_changes_content(
                      {"updatedFrom": {"title": lone},
                       "data": {"title": "b"}}))
            check("lone-surrogate:comment", False,
                  ie.linear_comment_author_allowed(
                      {"acceptIssueComments": True,
                       "issueCommenterIds": [lone]},
                      comment_event(uid=lone)))
            for label, fn in (
                    ("status", lambda: ie.linear_issue_status_change(
                        {"updatedFrom": {"stateId": "s1"},
                         "data": {"state": {"id": "s2", "name": lone}}})),
                    ("github", lambda: ie.github_issue_update_changes(
                        github_event(changes={"title": {"from": lone}})))):
                try:
                    fn()
                    got = ("ok", "no-raise")
                except Exception as e:
                    got = ("exc", type(e).__name__,
                           str(e).startswith(
                               "issue event check unavailable:"))
                check("lone-surrogate:" + label,
                      ("exc", "ValueError", True), got)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

def all_cases(quick):
    curated = (content_cases() + status_cases() + comment_cases()
               + github_cases())
    if quick:
        curated = curated[::3]
    return curated, curated + random_cases(quick) + casefold_sweep_cases(quick)

def main():
    quick = "--quick" in sys.argv
    curated, cases = all_cases(quick)
    # verify/HMAC/secret 未迁 Rust: 明标排除, 不生成用例、不计入对照
    print("verify/HMAC/secret: EXCLUDED (not migrated to Rust, not compared)")
    print("casefold sweep: surrogates D800-DFFF excluded (not JSON domain)")
    results, err = rust_results([c for _, c in cases])
    if err is not None:
        print(f"SKIP issue-event-check 未接通: {err}")
        print(f"matrix-issue-event {'quick' if quick else 'full'}: "
              f"{len(cases)} oracle cases generated, 0 compared, SKIP (not green)")
        return 1
    for (label, case), rust in zip(cases, results):
        check(label, oracle(case), rust)
    thin = thin_shell_checks(curated, quick)
    rollback_and_failclosed_checks()
    print(f"matrix-issue-event {'quick' if quick else 'full'}: "
          f"{len(cases)} cases + {thin} thin-shell + rollback/failclosed, "
          f"{len(fails)} mismatches")
    return 1 if fails else 0

if __name__ == "__main__":
    raise SystemExit(main())
