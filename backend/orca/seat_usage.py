#!/usr/bin/env python3
"""席位水位记录器 (2026-12-19 水位B): API 密钥壳无持久会话, 唯一真值来源是
派活那次请求回包里的 usage。本脚本把回包 usage 按席落账, context_guard
读账本最新一行作该席水位 (带时间, 过期明标由前端年龄口径负责)。

用法 (派活层包一层, 回包原文照常给调用方):
  python3 glm_chat.py --prompt ... | tee /tmp/resp.json | \
    python3 seat_usage.py record --seat taizi --channel GLM-5.3连接
  python3 seat_usage.py record --seat xingbu --channel MiniMax连接 --file resp.json
  python3 seat_usage.py latest [--seat taizi]
账本: backend/data/seat-usage-ledger.jsonl (env CONSOLE_SEAT_USAGE_LEDGER 可改,
自测用临时账本, 不往真账本写假数)。回包没有 usage -> 退出码 2 不落账,
绝不拿 0 冒充。只存 token 数与模型名, 不存 prompt/回复正文、不存密钥。

判定单源 Rust（加速Rust21，工部施工待刑部独立审）：extract_usage
usage 归一判定（_int 谓词含 bool 子类/prompt->input 回退/
cache_read->details.cached 回退/cache_creation or 0 折叠/
completion->output 回退/anthropic 样式按「键存在性」判定与
contextTokens 两口径）唯一来源 console-core seat-usage-check
--stdin（backend/core-rust/src/seat_usage.rs）。本模块只提取事实
并保 oracle 访问/短路顺序：resp/usage/details 原文、model、
prompt/回复正文、密钥不入 stdin（只送布尔与保类型数值编码），
env 仅 PATH。原判定留 extract_usage_python 作 oracle/回滚
（SEAT_USAGE_RUST_CHECK=0 纯 Python 降级非等价明标，只许限时
应急）；二进制缺失/超时/畸形/假 verdict 全事实 expected 严格
比对拒绝时 fail-closed（extract_usage 返回 None，record 不落账、
CLI exit 2，记 LAST_RUST_ERROR），不造绿。账本文件 IO（record
落账/latest 读行选最新）、CLI、时间戳组装留 Python 明标未迁。
"""
import argparse, json, os, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = Path(os.environ.get(
    "CONSOLE_SEAT_USAGE_LEDGER", HERE.parent / "data" / "seat-usage-ledger.jsonl"))


# ---- oracle / 回滚（原判定逐字保留）----
def _int(v):
    return v if isinstance(v, int) and v >= 0 else None


def extract_usage_python(resp):
    """OpenAI 兼容回包 usage -> 归一 token 字段; 无 usage 返回 None。"""
    u = resp.get("usage") if isinstance(resp, dict) else None
    if not isinstance(u, dict):
        return None
    inp = _int(u.get("prompt_tokens"))
    if inp is None:
        inp = _int(u.get("input_tokens"))
    if inp is None:
        return None
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    cache_read = _int(u.get("cache_read_input_tokens"))
    if cache_read is None and isinstance(details, dict):
        cache_read = _int(details.get("cached_tokens"))
    cache_write = _int(u.get("cache_creation_input_tokens")) or 0
    out = _int(u.get("completion_tokens"))
    if out is None:
        out = _int(u.get("output_tokens"))
    # prompt_tokens 已含 cached 部分 (OpenAI 口径), 不重复加 cache_read;
    # Anthropic 口径 input_tokens 不含 cache, 三者相加才是上下文占用。
    anthropic_style = "input_tokens" in u and "prompt_tokens" not in u
    context = inp + (cache_read or 0) + cache_write if anthropic_style else inp
    return {"inputTokens": inp, "cacheReadTokens": cache_read,
            "cacheWriteTokens": cache_write, "outputTokens": out,
            "contextTokens": context}


# ---- Rust 单判定薄壳 ----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("SEAT_USAGE_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _int_repr(v):
    try:
        return str(v)
    except ValueError:
        pass
    n = int(v)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n)
    chunks = []
    while n:
        n, rem = divmod(n, 10 ** 1000)
        chunks.append(rem)
    head = str(chunks.pop())
    return sign + head + "".join(f"{c:01000d}" for c in reversed(chunks))


def _enc(v):
    """保类型数值编码：int 串/float repr/bool/other 类型名。"""
    if isinstance(v, bool):
        return {"t": "bool", "v": v}
    if isinstance(v, int):
        return {"t": "int", "v": _int_repr(v)}
    if isinstance(v, float):
        return {"t": "float", "v": repr(v)}
    return {"t": "other", "v": type(v).__name__}


def _dec(enc):
    if enc is None:
        return None
    t = enc["t"]
    if t == "int":
        return int(enc["v"])
    if t == "float":
        return float(enc["v"])
    if t == "bool":
        return enc["v"]
    return None


def _valid_int_fact(enc):
    """事实层 _int 谓词（仅决定短路提取，判定仍归 Rust）。"""
    return enc["t"] == "bool" or (enc["t"] == "int" and int(enc["v"]) >= 0)


def _py_int_fact(enc):
    return enc if _valid_int_fact(enc) else None


def _expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义独立复算。"""
    if not case["respIsDict"] or not case["usageIsDict"]:
        return _canon({"usage": None})
    inp = _py_int_fact(case["prompt"])
    if inp is None:
        inp = _py_int_fact(case["input"])
    if inp is None:
        return _canon({"usage": None})
    cache_read = _py_int_fact(case["cacheRead"])
    if cache_read is None and case["detailsKind"] == "dict":
        cache_read = _py_int_fact(case["cached"])
    cw = _py_int_fact(case["cacheWrite"])
    cache_write = cw if (cw is not None and _dec(cw)) else {"t": "int", "v": "0"}
    out = _py_int_fact(case["completion"])
    if out is None:
        out = _py_int_fact(case["output"])
    anthropic_style = case["inputPresent"] and not case["promptPresent"]
    if anthropic_style:
        context = {"t": "int", "v": str(_dec(inp) + (_dec(cache_read) or 0)
                                         + _dec(cache_write))}
    else:
        context = inp
    return _canon({"usage": {"inputTokens": inp,
                             "cacheReadTokens": cache_read,
                             "cacheWriteTokens": cache_write,
                             "outputTokens": out,
                             "contextTokens": context}})


def _judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛 _RustUnavailable。"""
    global LAST_RUST_ERROR
    try:
        expected = _expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "seat-usage-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _RustUnavailable("malformed_result: verdict contradicts facts")
    LAST_RUST_ERROR = None
    return json.loads(verdict)


def _extract_case(resp):
    """只提取事实，保 oracle 访问/短路顺序；原文不入 case。"""
    case = {"kind": "extract", "respIsDict": isinstance(resp, dict),
            "usageIsDict": False, "prompt": None, "input": None,
            "cached": None, "cacheRead": None, "cacheWrite": None,
            "completion": None, "output": None, "detailsKind": None,
            "promptPresent": None, "inputPresent": None}
    u = resp.get("usage") if case["respIsDict"] else None
    case["usageIsDict"] = isinstance(u, dict)
    if not case["usageIsDict"]:
        return case
    case["prompt"] = _enc(u.get("prompt_tokens"))
    if not _valid_int_fact(case["prompt"]):
        case["input"] = _enc(u.get("input_tokens"))
        if not _valid_int_fact(case["input"]):
            return case
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    case["detailsKind"] = "dict" if isinstance(details, dict) else "other"
    case["cacheRead"] = _enc(u.get("cache_read_input_tokens"))
    if not _valid_int_fact(case["cacheRead"]) and isinstance(details, dict):
        case["cached"] = _enc(details.get("cached_tokens"))
    case["cacheWrite"] = _enc(u.get("cache_creation_input_tokens"))
    case["completion"] = _enc(u.get("completion_tokens"))
    if not _valid_int_fact(case["completion"]):
        case["output"] = _enc(u.get("output_tokens"))
    case["promptPresent"] = "prompt_tokens" in u
    case["inputPresent"] = "input_tokens" in u
    return case


def extract_usage(resp):
    """OpenAI 兼容回包 usage -> 归一 token 字段; 无 usage 返回 None。

    判定唯一来源 Rust seat-usage-check；Rust 不可用 fail-closed
    返回 None（不落账、不拿 0 冒充），记 LAST_RUST_ERROR。
    """
    global LAST_RUST_ERROR
    if _rust_disabled():
        return extract_usage_python(resp)
    try:
        verdict = _judge(_extract_case(resp))
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return None
    usage = verdict.get("usage")
    if usage is None:
        return None
    return {k: _dec(v) for k, v in usage.items()}


def record(seat, channel, resp, ledger=LEDGER):
    usage = extract_usage(resp)
    if usage is None:
        return None
    row = {"schema": "seat-usage/v1",
           "ts": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
           "seatId": seat, "channel": channel,
           "model": resp.get("model") if isinstance(resp, dict) else None,
           **usage, "source": "派活回包 usage 真数 (seat_usage.py 落账)"}
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def latest(ledger=LEDGER):
    out = {}
    if not ledger.is_file():
        return out
    for ln in ledger.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if r.get("seatId") and isinstance(r.get("contextTokens"), int):
            if r["seatId"] not in out or (r.get("ts") or "") > (out[r["seatId"]].get("ts") or ""):
                out[r["seatId"]] = r
    return out


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        led = Path(td) / "ledger.jsonl"
        r1 = record("taizi", "GLM-5.3连接",
                    {"model": "glm-5.3", "usage": {"prompt_tokens": 12345,
                     "completion_tokens": 67,
                     "prompt_tokens_details": {"cached_tokens": 1000}}}, led)
        assert r1["contextTokens"] == 12345 and r1["cacheReadTokens"] == 1000, r1
        r2 = record("xingbu", "MiniMax连接",
                    {"model": "MiniMax-M4", "usage": {"input_tokens": 100,
                     "cache_read_input_tokens": 900, "output_tokens": 5}}, led)
        assert r2["contextTokens"] == 1000, r2
        assert record("hubu", "GLM-5.3连接", {"choices": []}, led) is None
        assert record("hubu", "GLM-5.3连接", {"usage": {"prompt_tokens": 0}}, led)["contextTokens"] == 0
        lat = latest(led)
        assert set(lat) == {"taizi", "xingbu", "hubu"}, lat
    print("seat_usage selftest ok")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--seat", required=True)
    rec.add_argument("--channel", default="")
    rec.add_argument("--file", help="回包 JSON 文件; 缺省读 stdin")
    lat = sub.add_parser("latest")
    lat.add_argument("--seat")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "latest":
        rows = latest()
        print(json.dumps(rows.get(a.seat) if a.seat else rows, ensure_ascii=False, indent=1))
        return 0
    raw = Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.read()
    try:
        resp = json.loads(raw)
    except Exception:
        print("回包不是 JSON, 不落账", file=sys.stderr)
        return 2
    row = record(a.seat, a.channel, resp)
    if row is None:
        print("回包无 usage, 不落账 (不拿 0 冒充)", file=sys.stderr)
        return 2
    print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
