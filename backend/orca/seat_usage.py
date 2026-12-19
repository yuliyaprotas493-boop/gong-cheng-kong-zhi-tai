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
"""
import argparse, json, os, sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = Path(os.environ.get(
    "CONSOLE_SEAT_USAGE_LEDGER", HERE.parent / "data" / "seat-usage-ledger.jsonl"))


def _int(v):
    return v if isinstance(v, int) and v >= 0 else None


def extract_usage(resp):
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
