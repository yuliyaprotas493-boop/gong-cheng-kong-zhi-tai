"""Stage E Round 6 · 原生工具调用客户端（复用 model_bridge 与 D/E 共用账本）。

- 使用 OpenAI-compatible tools / tool_calls，彻底消灭把整份源码塞进 JSON 字符串转义的编排税。
- 每次调用前经过 ledger.reserve_call(route) 强制调用上限，调用后写入 D 阶段 genai_spans（未知费用为 NULL/unknown）。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from . import ledger
from .model_bridge import CALLS, ModelError, origin_label


def chat_tools(route: dict, messages: list[dict], tools: list[dict] | None = None, *,
               kind: str = "env_step", goal_id: str = "", attempt: int = 1,
               timeout: float | None = None, temperature: float = 0.1) -> dict:
    payload: dict = {
        "model": route["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": int(route.get("maxTokens") or 8192),
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if route.get("disableThinking"):
        payload["thinking"] = {"type": "disabled"}
    if isinstance(route.get("extraBody"), dict):
        for k, v in route["extraBody"].items():
            if k not in ("model", "messages", "tools", "tool_choice"):
                payload[k] = v
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        route["baseUrl"] + "/chat/completions",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "curl/8.5.0",
        },
    )
    if route.get("apiKeyEnv") and os.environ.get(route["apiKeyEnv"]):
        req.add_header("Authorization", "Bearer " + os.environ[route["apiKeyEnv"]])
    try:
        call_no = ledger.reserve_call(route)
    except ledger.CallCapExceeded as e:
        raise ModelError(str(e)) from None

    t0 = time.monotonic()
    res, outcome, err = None, "ok", ""
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout or route.get("timeoutSec", 90)) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ModelError(f"http_{e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ModelError("transport_" + type(e).__name__) from None
        except json.JSONDecodeError:
            raise ModelError("bad_json_response") from None

        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("missing_choices") from None

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        raw_tcs = msg.get("tool_calls") or []
        parsed_tcs = []
        for idx, tc in enumerate(raw_tcs):
            fn = (tc or {}).get("function") or {}
            raw_args = fn.get("arguments", "{}")
            args, parse_err = {}, None
            if isinstance(raw_args, dict):
                args = raw_args
            else:
                try:
                    loaded = json.loads(raw_args or "{}")
                    if isinstance(loaded, dict):
                        args = loaded
                    else:
                        parse_err = "tool arguments must be a JSON object"
                except json.JSONDecodeError as je:
                    parse_err = f"JSON parse error: {je.msg} at pos {je.pos}"
            parsed_tcs.append({
                "id": tc.get("id") or f"call_{attempt}_{idx}",
                "name": str(fn.get("name") or ""),
                "arguments": args,
                "rawArguments": raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False),
                "parseError": parse_err,
            })

        res = {
            "content": msg.get("content") or "",
            "toolCalls": parsed_tcs,
            "rawToolCalls": raw_tcs,
            "usage": usage,
            "elapsedMs": int((time.monotonic() - t0) * 1000),
            "responseModel": data.get("model") or route["model"],
            "finishReason": choice.get("finish_reason"),
            "callNo": call_no,
            "origin": origin_label(route),
        }
        return res
    except Exception as e:  # noqa: BLE001
        outcome, err = "error", str(e)
        raise
    finally:
        ms = (res or {}).get("elapsedMs", int((time.monotonic() - t0) * 1000))
        rec = ledger.record_model_call(route, kind, goal_id, res, ms, outcome, err, attempt=attempt)
        if res is not None:
            res["ledger"] = rec
        CALLS.append({
            "kind": kind,
            "goalId": goal_id,
            "attempt": attempt,
            "route": route["id"],
            "model": (res or {}).get("responseModel") or route["model"],
            "funding": route["funding"],
            "outcome": outcome,
            "error": err,
            "elapsedMs": ms,
            "usage": (res or {}).get("usage"),
            "finishReason": (res or {}).get("finishReason"),
            "ledger": rec,
        })
