"""Stage E · 模型线路解析：复用 D 阶段既有模型资源配置，不另建第二套模型账本。

优先级：
1. 环境变量 STAGE_E_MODEL_ROUTE_FILE 指向的 Stage E 专用线路文件（运维显式配置）；
2. D 阶段 CONSOLE_DATA_DIR（或 backend/data）下的 model-sources.json 中 adapter == "openai-compatible" 的来源。
线路字段：id, baseUrl, model, funding(free|subscription|metered), apiKeyEnv(可选，只读环境变量名，不落盘密钥),
allowLoopback(本机回环测试/本地模型), timeoutSec。
$0 红线：funding 为 metered/subscription 时，除非 STAGE_E_MODEL_ALLOW_PAID=1 显式授权，否则拒绝调用。
funding 为 user_authorized_test（用户明确授权的第三方测试/中转线路）时允许调用，但其费用未知：
costKnown 恒为 False，费用一律记 NULL/unknown，绝不按 0 计。
未配置任何线路时返回 None，调用方如实回退本地确定性规划器并标明 fallback。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[2]


def _read(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _sources(doc) -> list[dict]:
    if isinstance(doc, dict):
        rows = doc.get("sources", [])
    else:
        rows = doc
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


THINKING_POLICIES = ("auto", "enabled", "disabled")


def thinking_policy(s: dict) -> str:
    """思考策略：auto（默认，允许模型思考）| enabled | disabled。旧字段 disableThinking=true 等价于 disabled。"""
    p = s.get("thinkingPolicy")
    if isinstance(p, str) and p in THINKING_POLICIES:
        return p
    return "disabled" if s.get("disableThinking") is True else "auto"


def thinking_disabled(s: dict) -> bool:
    """只有线路明确 disabled，或 auto 且该线路已知思考会占满输出（thinkingStarvesOutput）时才关闭思考。"""
    pol = thinking_policy(s)
    if pol == "disabled":
        return True
    if pol == "enabled":
        return False
    return bool(s.get("thinkingStarvesOutput", False))


def candidate_files() -> list[Path]:
    out = []
    if os.environ.get("STAGE_E_MODEL_ROUTE_FILE"):
        out.append(Path(os.environ["STAGE_E_MODEL_ROUTE_FILE"]))
    data = Path(os.environ.get("CONSOLE_DATA_DIR") or (REPO / "backend" / "data"))
    out.append(data / "model-sources.json")
    return out


def resolve_route() -> tuple[dict | None, dict]:
    """返回 (route 或 None, 诊断信息)。诊断只含配置位置与原因，不含密钥值。"""
    diag = {"checked": [], "reason": "no_model_route_configured"}
    for f in candidate_files():
        diag["checked"].append(str(f))
        doc = _read(f)
        if doc is None:
            continue
        for s in _sources(doc):
            if s.get("adapter") != "openai-compatible" and "baseUrl" not in s:
                continue
            base = str(s.get("baseUrl", ""))
            host = urlsplit(base).hostname or ""
            loop = host in ("127.0.0.1", "localhost", "::1")
            if not base.startswith(("http://", "https://")):
                diag["reason"] = "invalid_base_url"
                continue
            if loop and not s.get("allowLoopback", True):
                continue
            funding = s.get("funding", "metered")
            route = {"id": str(s.get("id", "model")), "baseUrl": base.rstrip("/"), "model": str(s.get("model", "")),
                     "funding": funding, "apiKeyEnv": s.get("apiKeyEnv"), "loopback": loop,
                     "timeoutSec": float(s.get("timeoutSec", 60)), "configFile": str(f),
                     "protocolTestHarness": bool(s.get("protocolTestHarness", False)),
                     "maxTokens": int(s.get("maxTokens", 4096)),
                     "thinkingPolicy": thinking_policy(s),
                     "thinkingStarvesOutput": bool(s.get("thinkingStarvesOutput", False)),
                     "disableThinking": thinking_disabled(s),
                     "extraBody": s.get("extraBody") if isinstance(s.get("extraBody"), dict) else None,
                     "costKnown": funding == "free",
                     "callCap": s.get("callCap"), "callLedger": s.get("callLedger")}
            if funding not in ("free", "user_authorized_test") and os.environ.get("STAGE_E_MODEL_ALLOW_PAID") != "1":
                diag["reason"] = "paid_route_not_authorized_zero_spend_rule"
                diag["route"] = route["id"]
                return None, diag
            if route["apiKeyEnv"] and not os.environ.get(str(route["apiKeyEnv"])):
                diag["reason"] = "api_key_env_missing:" + str(route["apiKeyEnv"])
                return None, diag
            diag["reason"] = "configured"
            return route, diag
    return None, diag
