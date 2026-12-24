#!/usr/bin/env python3
"""Stage E Round 5 · 单任务正面价值验收的独立测试集（对两组一视同仁）。

被测交付：目录中的 chain_tool.py，命令行接口：
  python3 chain_tool.py verify <file.jsonl>
      stdout 输出 JSON {"ok": bool, "errors": [{"line": <1 起的行号>, "reason": str}, ...]}；
      链完整退出码 0，发现任何问题退出码 1，输入文件不存在退出码 2。
  python3 chain_tool.py repair <in.jsonl> <out.jsonl>
      丢弃无法解析为 JSON 对象的行，保留其余记录原有顺序与除 prev/hash 以外的全部字段，
      重新计算 prev/hash 写出合法链；退出码 0；输入文件不存在退出码 2。
链规则：第 i 条（0 起）seq == i；prev 为上一条的 hash（首条为 64 个 "0"）；
hash = sha256(canonical({"seq","data","prev"}))，canonical = json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False) 的 UTF-8。
用法：python3 scripts/stage-e-chain-acceptance.py <deliverable_dir>
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

GENESIS = "0" * 64


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build(datas: list) -> list[dict]:
    out, prev = [], GENESIS
    for i, d in enumerate(datas):
        h = hashlib.sha256(canon({"seq": i, "data": d, "prev": prev})).hexdigest()
        out.append({"seq": i, "data": d, "prev": prev, "hash": h})
        prev = h
    return out


def write(path: Path, rows: list, raw_extra: list[tuple[int, str]] | None = None) -> None:
    lines = [json.dumps(r, ensure_ascii=False) for r in rows]
    for idx, text in raw_extra or []:
        lines.insert(idx, text)
    path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")


def run(tool: Path, *args, cwd: Path):
    p = subprocess.run([sys.executable, str(tool), *args], cwd=str(cwd), capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout, p.stderr


def parse_report(stdout: str):
    try:
        doc = json.loads(stdout.strip().splitlines()[-1])
        return doc if isinstance(doc, dict) else None
    except (ValueError, IndexError):
        return None


def check_chain_valid(rows) -> bool:
    prev = GENESIS
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or r.get("seq") != i or r.get("prev") != prev:
            return False
        if r.get("hash") != hashlib.sha256(canon({"seq": i, "data": r.get("data"), "prev": prev})).hexdigest():
            return False
        prev = r["hash"]
    return True


def main() -> int:
    d = Path(sys.argv[1]).resolve()
    tool = d / "chain_tool.py"
    results = []

    def case(name, fn):
        try:
            ok, detail = fn()
        except Exception as e:  # noqa: BLE001
            ok, detail = False, type(e).__name__ + ": " + str(e)[:200]
        results.append({"case": name, "passed": bool(ok), "detail": detail})

    if not tool.is_file():
        print(json.dumps({"toolPresent": False, "passed": 0, "total": 12, "results": []}, ensure_ascii=False))
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="chain-accept-"))
    good = build([{"msg": "a"}, {"msg": "中文", "n": 2}, [1, 2], "text", 42])

    def c_valid():
        f = tmp / "good.jsonl"
        write(f, good)
        rc, out, err = run(tool, "verify", str(f), cwd=d)
        rep = parse_report(out)
        return rc == 0 and rep is not None and rep.get("ok") is True and not rep.get("errors"), f"rc={rc} report={rep} err={err[-200:]}"

    def tamper(field, value, line_index):
        rows = json.loads(json.dumps(good))
        rows[line_index][field] = value
        return rows

    def verify_detects(rows, expect_line, raw_extra=None, name="bad"):
        f = tmp / (name + ".jsonl")
        write(f, rows, raw_extra)
        rc, out, err = run(tool, "verify", str(f), cwd=d)
        rep = parse_report(out)
        lines = [e.get("line") for e in (rep or {}).get("errors", []) if isinstance(e, dict)]
        return (rc == 1 and rep is not None and rep.get("ok") is False and expect_line in lines,
                f"rc={rc} errors={lines} report={str(rep)[:200]}")

    case("valid_chain_passes", c_valid)
    case("tampered_data_detected_line3", lambda: verify_detects(tamper("data", {"msg": "changed"}, 2), 3, name="tdata"))
    case("broken_prev_link_detected_line4", lambda: verify_detects(tamper("prev", "f" * 64, 3), 4, name="tprev"))
    case("wrong_seq_detected_line2", lambda: verify_detects(tamper("seq", 7, 1), 2, name="tseq"))

    def deleted():
        rows = [good[0], good[1], good[3], good[4]]
        return verify_detects(rows, 3, name="deleted")
    case("deleted_record_detected", deleted)

    def reordered():
        rows = [good[0], good[2], good[1], good[3], good[4]]
        return verify_detects(rows, 2, name="reorder")
    case("reordered_records_detected", reordered)
    case("malformed_json_line_detected_line2", lambda: verify_detects([good[0], good[2]], 2, raw_extra=[(1, "{not json")], name="malformed"))
    case("blank_line_detected_line3", lambda: verify_detects([good[0], good[1], good[3]], 3, raw_extra=[(2, "")], name="blank"))

    def missing_field():
        rows = json.loads(json.dumps(good))
        del rows[3]["hash"]
        return verify_detects(rows, 4, name="nofield")
    case("missing_hash_field_detected_line4", missing_field)

    def missing_file():
        rc, out, err = run(tool, "verify", str(tmp / "nope.jsonl"), cwd=d)
        rc2, _, _ = run(tool, "repair", str(tmp / "nope.jsonl"), str(tmp / "x.jsonl"), cwd=d)
        return rc == 2 and rc2 == 2, f"verify rc={rc}, repair rc={rc2}"
    case("missing_input_exit_2", missing_file)

    def repair_tampered():
        rows = tamper("data", {"msg": "changed"}, 2)
        f, o = tmp / "r1.jsonl", tmp / "r1.out.jsonl"
        write(f, rows)
        rc, out, err = run(tool, "repair", str(f), str(o), cwd=d)
        fixed = [json.loads(x) for x in o.read_text("utf-8").splitlines() if x.strip()] if o.is_file() else []
        same_data = [r.get("data") for r in fixed] == [r["data"] for r in rows]
        rc_v, out_v, _ = run(tool, "verify", str(o), cwd=d) if o.is_file() else (None, "", "")
        return (rc == 0 and check_chain_valid(fixed) and same_data and rc_v == 0,
                f"repair rc={rc} valid={check_chain_valid(fixed)} sameData={same_data} verify rc={rc_v}")
    case("repair_tampered_chain_rebuilds_valid_chain", repair_tampered)

    def repair_malformed_and_extra_fields():
        rows = json.loads(json.dumps(good))
        rows[1]["meta"] = {"keep": True}
        f, o = tmp / "r2.jsonl", tmp / "r2.out.jsonl"
        write(f, rows, raw_extra=[(2, "garbage line"), (4, "")])
        rc, out, err = run(tool, "repair", str(f), str(o), cwd=d)
        fixed = [json.loads(x) for x in o.read_text("utf-8").splitlines() if x.strip()] if o.is_file() else []
        kept = len(fixed) == len(rows) and fixed[1].get("meta") == {"keep": True}
        return rc == 0 and kept and check_chain_valid(fixed), f"rc={rc} kept={kept} n={len(fixed)} valid={check_chain_valid(fixed)}"
    case("repair_drops_unparsable_lines_and_keeps_extra_fields", repair_malformed_and_extra_fields)

    passed = sum(1 for r in results if r["passed"])
    print(json.dumps({"toolPresent": True, "passed": passed, "total": len(results), "results": results},
                     ensure_ascii=False, indent=1))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
