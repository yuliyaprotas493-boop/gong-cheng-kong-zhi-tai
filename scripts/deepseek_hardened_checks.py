#!/usr/bin/env python3
"""DeepSeek/MiniMax 真派硬化四函数 + 回执签前自验 CLI。

来源：批1（deepseek-code1）四隔离模块经刑部审有条件通过，条件2=接入
生产前硬化四项；批2（deepseek-code2）route-a/b 由 DeepSeek
opencode-go/deepseek-v4.1-flash 真派硬化，route-c/d 由 MiniMax-M4
订阅 API 真派硬化。本文件四函数段与四路产物逐字一致（机械合并，
仅 route-d 的 future import 移至文件头），CLI/selftest 为组装段。

接线口径（2026-12-19 DeepSeek编码3，本地未推云端，待刑部独立审）：
check_receipt 已接签名流程 auto_backlog.py issue-check 作附加词法
advisory（lexical_advisory 字段，适配 result 变体/数组 evidence，
警告不改 exit/triage，模块缺失降级明标），issue-check 全绑定校验
仍唯一权威，不双判。接线口径（2026-12-19 DeepSeek编码4，本地未
推云端，刑部独立审pass限定advisory接线）：reserve_status 接 succession_probe.py
queue.deepseek_reserve（同 counts、target=1 与储备下限同口径、
套 unfinished/only_unknown 门控比 needed/blocked/gap）、
freshness 接 alarm_schedule.py probe-tick/tick 输出
probe.deepseek_freshness（quota/health age，ttl 映射既有 critical
阈值 7200/300s、basis 明标分档语义差）、dedup_alarms 接
probe.deepseek_dedup（当前告警列表深拷贝去重计数对比不改
store）；三者均为附加 advisory，不改 exit/wake/reserve_needed/
emit/resolve，既有判定唯一权威不双判，异常/SystemExit 转
degraded、不捕 KeyboardInterrupt、输入深拷贝，os._exit 不可捕。
check-receipt CLI 为审查席签前自验工具（结构校验，exit0 不等于
批准，result=reject/封驳 结构合格亦 exit0）。

用法：
  python3 scripts/deepseek_hardened_checks.py --selftest
  python3 scripts/deepseek_hardened_checks.py check-receipt <回执.json> --task-id <id> --seat <seat>
退出码：0 合格/自测通过；1 已解析回执不合格（点名）/自测失败；
2 用法错或无法判定（缺文件/坏 JSON/重复键/NaN 等）。
"""

from __future__ import annotations

# ===== route-a/queue_reserve_calc.py（DeepSeek opencode-go/deepseek-v4.1-flash 真派硬化，逐字合并） =====
"""Queue reserve status calculation."""


def reserve_status(
    dispatchable: int,
    nominal: int,
    running: int,
    target: int = 4,
) -> dict:
    """Return queue gap and reserve flags for the given slot counts."""
    values = {
        "dispatchable": dispatchable,
        "nominal": nominal,
        "running": running,
        "target": target,
    }
    for name, value in values.items():
        if type(value) is not int:
            raise ValueError(f"{name} must be an int, got {type(value).__name__}")
        if value < 0:
            raise ValueError(f"{name} must be non-negative, got {value}")

    if target == 0:
        gap = 0
        reserve_needed = False
    else:
        gap = max(0, target - running - dispatchable)
        reserve_needed = running == 0 and dispatchable == 0

    return {
        "gap": gap,
        "reserve_needed": reserve_needed,
        "reserve_blocked": dispatchable == 0 and nominal > 0,
        "dispatchable": dispatchable,
        "nominal": nominal,
        "running": running,
    }
# ===== route-b/receipt_binding.py（DeepSeek opencode-go/deepseek-v4.1-flash 真派硬化，逐字合并） =====
"""回执与任务、席位绑定的校验工具。"""

import re
import unicodedata

VALID_SCHEMA = "console-receipt/v1"
VALID_RESULTS = {"pass", "conditional", "reject", "通过", "有条件通过", "封驳"}

# URL scheme 语法：字母开头，后接字母/数字/+/-/.，以冒号结束。
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# Windows 盘符，如 C: 或 C:/x。
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _is_relative_path(value: object) -> bool:
    """判断值是否为符合要求的相对路径。"""
    if not isinstance(value, str) or value == "":
        return False
    if value.strip() != value:
        return False
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        return False
    if "\\" in value:
        return False
    if value.startswith("~"):
        return False
    if value.startswith("/"):
        return False
    if _DRIVE_RE.match(value):
        return False
    if _SCHEME_RE.match(value):
        return False
    if ".." in value.split("/"):
        return False
    return True


def check_receipt(receipt: dict, task_id: str, seat: str) -> list[str]:
    """校验回执，返回中文错误列表；空列表表示合格。"""
    if not isinstance(receipt, dict):
        return ["回执必须为字典对象"]

    errors: list[str] = []

    if receipt.get("schema") != VALID_SCHEMA:
        errors.append("schema 必须为 console-receipt/v1")

    if receipt.get("task_id") != task_id:
        errors.append("task_id 必须与入参一致")

    if receipt.get("seat") != seat:
        errors.append("seat 必须与入参一致")

    result = receipt.get("result")
    if not isinstance(result, str) or result not in VALID_RESULTS:
        errors.append(
            "result 必须为 pass、conditional、reject、通过、有条件通过、封驳之一"
        )

    evidence = receipt.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        errors.append("evidence 必须为非空列表")
    elif any(not _is_relative_path(item) for item in evidence):
        errors.append(
            "evidence 每项必须为非空相对路径（不含反斜杠、~ 开头、盘符、URL scheme、"
            "首尾空白、控制字符、.. 段，且不以 / 开头）"
        )

    return errors
# ===== route-c/quota_freshness.py（MiniMax-M4 订阅 API 真派硬化，逐字合并） =====
"""Classify quota data freshness by age and TTL."""

import math


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def freshness(age_seconds, ttl: int = 3600) -> str:
    """Return fresh, stale, expired, or unknown for quota data."""
    if not _is_number(ttl):
        raise ValueError("ttl must be an int or float")
    if isinstance(ttl, float) and not math.isfinite(ttl):
        raise ValueError("ttl must be finite")
    if ttl <= 0:
        raise ValueError("ttl must be greater than 0")

    if age_seconds is None:
        return "unknown"
    if not _is_number(age_seconds):
        raise ValueError("age_seconds must be an int, float, or None")
    if isinstance(age_seconds, float):
        if math.isnan(age_seconds):
            return "unknown"
        if math.isinf(age_seconds):
            return "expired" if age_seconds > 0 else "unknown"
    if age_seconds < 0:
        return "unknown"
    if age_seconds <= ttl:
        return "fresh"
    if age_seconds <= 3 * ttl:
        return "stale"
    return "expired"
# ===== route-d/alarm_dedup.py（MiniMax-M4 订阅 API 真派硬化，逐字合并） =====
"""Alarm deduplication utilities."""

from copy import deepcopy

_MISSING = object()


def dedup_alarms(alarms: list[dict]) -> list[dict]:
    """Merge alarms by ``fingerprint`` while preserving first-seen order.

    - ``count`` is summed across duplicates (a missing / ``None`` count counts as 1).
    - All other fields come from the first occurrence of a fingerprint.
    - A missing / ``None`` ``fingerprint`` raises ``ValueError``.
    - The input list and its dicts are never modified; new dicts are returned.
    """
    if not isinstance(alarms, list):
        raise ValueError("alarms must be a list")

    merged: dict[object, dict] = {}
    order: list[object] = []

    for index, alarm in enumerate(alarms):
        if not isinstance(alarm, dict):
            raise ValueError(
                f"alarm at index {index} must be a dict, got {type(alarm).__name__}"
            )

        fingerprint = alarm.get("fingerprint", _MISSING)
        if fingerprint is _MISSING or fingerprint is None:
            raise ValueError(f"alarm at index {index} is missing 'fingerprint'")

        try:
            hash(fingerprint)
        except TypeError as exc:
            raise ValueError(
                f"alarm at index {index} has an unhashable 'fingerprint'"
            ) from exc

        raw_count = alarm.get("count", 1)
        count = 1 if raw_count is None else raw_count

        if raw_count is not None and (
            isinstance(raw_count, bool)
            or not isinstance(raw_count, int)
            or raw_count < 0
        ):
            raise ValueError(
                f"alarm at index {index} has an invalid 'count': {raw_count!r}"
            )

        if fingerprint in merged:
            merged[fingerprint]["count"] += count
        else:
            try:
                record = deepcopy(alarm)
            except Exception as exc:
                raise ValueError(
                    f"alarm at index {index} could not be deep-copied"
                ) from exc
            record["count"] = count
            merged[fingerprint] = record
            order.append(fingerprint)

    return [merged[fp] for fp in order]


# ===== 组装段：CLI 与 selftest（非四路判定逻辑） =====
import argparse as _argparse
import json as _json
import math as _math
import subprocess as _subprocess
import sys as _sys
import tempfile as _tempfile
from pathlib import Path as _Path


def _selftest() -> int:
    checks = []

    def chk(name, cond):
        checks.append((name, bool(cond)))

    def raises(fn):
        try:
            fn()
        except ValueError:
            return True
        except Exception:
            return False
        return False

    chk("reserve target=0", reserve_status(0, 3, 0, 0)["reserve_needed"] is False
        and reserve_status(0, 3, 0, 0)["reserve_blocked"] is True)
    chk("reserve bool", raises(lambda: reserve_status(True, 0, 0)))
    chk("reserve float", raises(lambda: reserve_status(0, 0, 0, 1.5)))
    chk("reserve normal", reserve_status(0, 0, 0)["reserve_needed"] is True)
    good = {"schema": "console-receipt/v1", "task_id": "t", "seat": "s",
            "result": "reject", "evidence": ["./summary.md", "docs/a:b.md"]}
    chk("receipt reject ok", check_receipt(good, "t", "s") == [])
    for bad in ["C:\\x", "\\\\server\\x", "~/x", "C:/x", "http://x",
                " a.md", "a.md ", "a\x01b", "../x", "/x", ""]:
        chk(f"receipt bad {bad!r}",
            check_receipt({**good, "evidence": [bad]}, "t", "s") != [])
    chk("fresh nan", freshness(_math.nan) == "unknown")
    chk("fresh inf", freshness(_math.inf) == "expired")
    chk("fresh -inf", freshness(-_math.inf) == "unknown")
    chk("fresh ttl nan", raises(lambda: freshness(0, ttl=_math.nan)))
    chk("fresh ttl first", raises(lambda: freshness(None, ttl=0)))
    chk("fresh bool age", raises(lambda: freshness(True)))
    chk("fresh boundary", freshness(60, ttl=60) == "fresh"
        and freshness(180, ttl=60) == "stale")
    src = [{"fingerprint": "a", "tags": ["x"], "count": 2},
           {"fingerprint": "a", "count": 3}]
    out = dedup_alarms(src)
    out[0]["tags"].append("y")
    chk("dedup nested", src[0]["tags"] == ["x"] and out[0]["count"] == 5)
    chk("dedup unhashable", raises(lambda: dedup_alarms([{"fingerprint": []}])))
    chk("dedup bad count", raises(lambda: dedup_alarms(
        [{"fingerprint": "a", "count": True}])))
    chk("dedup non-list", raises(lambda: dedup_alarms(None)))
    # 真实 CLI 子进程三态
    with _tempfile.TemporaryDirectory() as td:
        p = _Path(td) / "r.json"
        p.write_text(_json.dumps(good), encoding="utf-8")
        base = [_sys.executable, str(_Path(__file__).resolve()), "check-receipt"]
        r0 = _subprocess.run(base + [str(p), "--task-id", "t", "--seat", "s"],
                             capture_output=True, text=True)
        chk("cli exit0", r0.returncode == 0)
        r1 = _subprocess.run(base + [str(p), "--task-id", "x", "--seat", "s"],
                             capture_output=True, text=True)
        chk("cli exit1", r1.returncode == 1 and "task_id" in r1.stderr)
        r2 = _subprocess.run(base + [str(p)], capture_output=True, text=True)
        chk("cli exit2", r2.returncode == 2)
    failed = [n for n, ok in checks if not ok]
    for n in failed:
        print(f"selftest FAIL: {n}", file=_sys.stderr)
    print(f"selftest {len(checks) - len(failed)}/{len(checks)} PASS"
          if not failed else f"selftest {len(failed)} FAIL")
    return 1 if failed else 0


def _load_receipt(path):
    def no_dup(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"重复键: {k}")
            obj[k] = v
        return obj

    def no_const(name):
        raise ValueError(f"非法 JSON 常量: {name}")

    text = _Path(path).read_text(encoding="utf-8")
    return _json.loads(text, object_pairs_hook=no_dup, parse_constant=no_const)


def main(argv=None) -> int:
    argv = list(_sys.argv[1:] if argv is None else argv)
    parser = _argparse.ArgumentParser(
        description="硬化四函数自测与回执签前自验（check_receipt 已接 issue-check 作词法 advisory、非判定链，exit0 不等于批准）",
        allow_abbrev=False)
    parser.add_argument("--selftest", action="store_true")
    sub = parser.add_subparsers(dest="cmd")
    cr = sub.add_parser("check-receipt", allow_abbrev=False)
    cr.add_argument("file")
    cr.add_argument("--task-id", required=True)
    cr.add_argument("--seat", required=True)
    args = parser.parse_args(argv)
    if args.selftest and args.cmd:
        parser.error("--selftest 与 check-receipt 不能混用")
    if args.selftest:
        return _selftest()
    if args.cmd != "check-receipt":
        parser.error("需要 --selftest 或 check-receipt 子命令")
    opt_counts = {"--task-id": 0, "--seat": 0}
    for tok in argv:
        if tok == "--":
            break
        for opt in opt_counts:
            if tok == opt or tok.startswith(opt + "="):
                opt_counts[opt] += 1
    if opt_counts["--task-id"] > 1 or opt_counts["--seat"] > 1:
        print("用法错: --task-id/--seat 重复", file=_sys.stderr)
        return 2
    if not args.task_id or not args.seat:
        print("用法错: --task-id/--seat 不能为空", file=_sys.stderr)
        return 2
    try:
        receipt = _load_receipt(args.file)
    except RecursionError:
        print("无法判定: JSON 嵌套过深", file=_sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"无法判定: {exc}", file=_sys.stderr)
        return 2
    errors = check_receipt(receipt, args.task_id, args.seat)
    if errors:
        for e in errors:
            print(f"不合格: {e}", file=_sys.stderr)
        return 1
    print("合格: 回执结构校验通过（不等于批准）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
