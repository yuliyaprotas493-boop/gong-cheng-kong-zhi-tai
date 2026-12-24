"""Validate station fixtures and select manual cases. No sample is execution evidence."""
import argparse
import ast
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "recovery": ("R", "kind", {"disconnect": 7, "restart": 7, "model-switch": 6}),
    "delivery": ("D", "verdict", {"accept": 10, "reject": 10}),
    "institute-conflicts": ("I", "category", {f"R{i:02}": 5 for i in range(1, 10)}),
    "preference-learning": ("P", "category", dict.fromkeys("正向 一次性 反转 撤回 跨项目".split(), 10)),
    "longrun": ("L", "category", dict.fromkeys("派发前 发送后 回执落盘 独审 签收".split(), 8)),
    "user-acceptance": ("U", "category", dict.fromkeys("研究 写作 项目推进 预算取舍 跨日恢复 验收返工".split(), 10)),
}
FIELDS = {
    "I": ("candidates candidateSources conflict facts preference budget", "resolution rationale stopCondition symbolicNote"),
    "P": ("subject project events beforeCorrection afterCorrection split taskFamily", "prediction"),
    "L": ("faultPoint persistedState callId", "sendCount reserveSettlement recovery finalState"),
    "U": ("initialState userWords visibleActions midChange", "artifact criteria failureCounterexample"),
}


def need(condition, context):
    if not condition:
        raise ValueError(context)


def unique(pairs):
    need(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def strings(values):
    return isinstance(values, list) and values and all(type(v) is str and v.strip() for v in values)


@lru_cache(None)
def source(ref):
    if ref == "待验证":
        return False
    name, _, symbol = ref.partition(":")
    need(re.fullmatch(r"(?:backend/orca|scripts)/[a-z_]+\.py", name), ref)
    tree = ast.parse((ROOT/name).read_text())
    need(any(isinstance(n, ast.FunctionDef) and n.name == symbol for n in tree.body), ref)
    return True


def records(folder):
    for path in sorted(folder.glob("*.json*")):
        raw = path.read_text()
        if path.suffix == ".jsonl":
            rows = [json.loads(line, object_pairs_hook=unique) for line in raw.splitlines()]
        else:
            rows = json.loads(raw, object_pairs_hook=unique)
        need(isinstance(rows, list) and rows, path.name)
        yield from rows


def check_group(name, rows):
    prefix, column, counts = GROUPS[name]
    need(Counter(r[column] for r in rows) == counts, name + " distribution")
    need([r["id"] for r in rows] == [f"{prefix}{i:02}" for i in range(1, sum(counts.values())+1)], name + " IDs")
    partitions, calls, seen = {}, set(), set()
    changes = 0
    for row in rows:
        key = row["id"]
        data = row.get("input", row.get("scenario", row.get("fault")))
        body = json.dumps(data, sort_keys=True)
        need(body not in seen, key + " duplicate input")
        seen.add(body)
        if prefix in ("R", "D"):
            refs = row["source"] if prefix == "R" else [row["source"]]
            need(strings(refs) and set(refs) <= {"S1", "S2", "S3", "S4"}, key)
            if prefix == "R":
                need(strings([row["precondition"], row["fault"]]) and strings(row["expected"])
                     and strings(row["forbiddenFakeSuccess"]), key)
            else:
                need(strings(row["evidence"]) and strings([row["scenario"], row["criterion"]]), key)
                need((row["verdict"] == "accept") == (int(key[1:]) % 10 in range(1, 6)), key)
            continue
        source(row["source"])
        result, forbidden = row["expected"], row["forbidden"]
        for obj, fields in zip((data, result), FIELDS[prefix]):
            need(set(obj) == set(fields.split()), key)
            for field, value in obj.items():
                if field in ("budget", "sendCount"):
                    need(type(value) is int and value >= 0, key)
                elif field in ("candidates", "candidateSources", "conflict", "facts", "events", "visibleActions"):
                    need(strings(value), key)
                else:
                    need(type(value) is str and value.strip(), key)
        if prefix != "P":
            need(strings(forbidden), key)
        if prefix == "L":
            need(data["callId"] not in calls, key)
            calls.add(data["callId"])
            if key in {"L05", "L06", "L10", "L13", "L14", "L15", "L19", "L31", "L32", "L33",
                       "L34", "L35", "L36", "L37", "L39", "L40"}:
                need("未核账不结算" in result["reserveSettlement"] and "待核账" in result["finalState"], key)
            need(result["sendCount"] == int(key in {"L11", "L12"}), key + " unsafe resend")
        if prefix == "P":
            need(strings(forbidden["sources"]) and strings(forbidden["wrongForms"]), key)
            need(not re.search("训练|留出", data["taskFamily"]), key + " partition in family")
            split = data["split"]
            need(split in ("训练", "留出") and partitions.setdefault(data["taskFamily"], split) == split, key)
        if prefix == "I":
            need(not any(re.search("文化(适配|冲突项|规则满足)", fact) for fact in data["facts"]), key)
            for ref in data["candidateSources"]:
                source(ref)
            need(len(set(data["conflict"])) >= 2 and "角色裁决" not in result["resolution"], key)
            need(not re.search(r"(?:采用|优先考虑|选择)R09", result["resolution"]), key)
        if prefix == "U":
            changes += data["midChange"] != "无"
    if prefix == "U":
        need(changes >= len(rows)//2, "insufficient mid-task changes")
    if prefix == "P":
        need(set(partitions.values()) == {"训练", "留出"}, "missing holdout")


def catalog():
    cases = {}
    for name in GROUPS:
        rows = list(records(ROOT/"fixtures/field"/name))
        check_group(name, rows)
        cases.update((row["id"], row) for row in rows)
    journeys = list(records(ROOT/"fixtures/c-stage/journeys"))
    need(len(journeys) == len({r["name"] for r in journeys}) == 20, "C8")
    for n, row in enumerate(journeys, 1):
        need(all(strings(row[field]) for field in ("steps", "expected", "mustNot")), row["name"])
        cases[f"J{n:02}"] = row
    templates = sorted((ROOT/"docs/c-stage/institutes").glob("[0-9][0-9]-*.md"))
    need([p.name[:2] for p in templates] == [f"{i:02}" for i in range(1, 10)], "C4")
    for p in templates:
        sections = re.findall(r"^## (.+)$", p.read_text(), re.M)
        need(sections == "适用问题 必需资料 反例 停止条件 输出示例（虚构） 依据与局限".split(), p.name)
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="show a single manual scenario, e.g. L22")
    args = parser.parse_args()
    cases = catalog()
    if args.case:
        if args.case not in cases:
            parser.error("unknown case")
        print(json.dumps(cases[args.case], ensure_ascii=False, indent=2))
    else:
        print(json.dumps(dict(validated=len(cases), templates=9, executed=0,
                              pendingCandidateSources=[k for k,v in cases.items() if "待验证" in v.get("input",{}).get("candidateSources",[])],
                              pendingSources=[k for k, v in cases.items() if v.get("source") == "待验证"])))
