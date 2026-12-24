"""Stage E · 规划与界面声明的来源选择：已授权模型优先，否则如实回退本地确定性生成并记录原因。

记录字段 provenance：
- origin: "model"（真实模型线路）| "protocol_test_harness"（仅协议契约测试桩，不是模型）| "local_deterministic"
- fallbackReason: 回退原因（未配置线路、付费线路未授权、$0 规则、超时、校验失败等）
"""
from __future__ import annotations

import json

from .model_config import resolve_route
from .model_bridge import ModelError, declare_with_model, plan_with_model
from .planner import local_planner


def plan_goal(wb, text: str, gid: str) -> tuple[dict, str, dict]:
    route, diag = resolve_route()
    if route is None:
        planned = local_planner(text, gid)
        return planned, "local-generative-planner", {"origin": "local_deterministic", "fallbackReason": diag["reason"],
                                                     "checked": diag["checked"]}
    try:
        planned = plan_with_model(text, gid, route)
        trace = planned.pop("modelTrace")
        return planned, "model:" + str(trace["model"]), trace
    except ModelError as e:
        planned = local_planner(text, gid)
        tr = getattr(e, "trace", None)
        return planned, "local-generative-planner", {"origin": "local_deterministic", "fallbackReason": str(e),
                                                     "route": route["id"], "modelTrace": tr}
    except Exception as e:  # noqa: BLE001
        planned = local_planner(text, gid)
        return planned, "local-generative-planner", {"origin": "local_deterministic",
                                                     "fallbackReason": type(e).__name__ + ": " + str(e)[:200]}


def declaration_for(wb, gid: str, view: dict, fallback: dict, actions: list[str]) -> tuple[dict, dict]:
    route, diag = resolve_route()
    if route is None:
        return fallback, {"origin": "local_deterministic", "fallbackReason": diag["reason"]}
    cache = wb.gdir(gid) / "model-declaration.json"
    key = json.dumps({"status": view.get("status"), "rev": view.get("revision"), "units": [
        (u.get("id"), u.get("state")) for u in view.get("kernel", {}).get("units", [])],
        "decisions": view.get("pendingDecisionCount")}, sort_keys=True, ensure_ascii=False)
    try:
        cached = json.loads(cache.read_text("utf-8"))
        if cached.get("key") == key:
            return cached["declaration"], cached["provenance"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        r = declare_with_model(view, actions, route)
        prov = dict(r["trace"], rejections=r["rejections"])
        cache.write_text(json.dumps({"key": key, "declaration": r["declaration"], "provenance": prov}, ensure_ascii=False), "utf-8")
        return r["declaration"], prov
    except ModelError as e:
        prov = {"origin": "local_deterministic", "fallbackReason": str(e), "route": route["id"],
                "rejections": getattr(e, "rejections", [])}
        cache.write_text(json.dumps({"key": key, "declaration": fallback, "provenance": prov}, ensure_ascii=False), "utf-8")
        return fallback, prov
