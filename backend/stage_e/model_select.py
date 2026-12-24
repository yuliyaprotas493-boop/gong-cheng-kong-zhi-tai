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
        planned["modelCalls"] = planned.pop("modelCalls", [])
        return planned, "model:" + str(trace["model"]), trace
    except ModelError as e:
        planned = local_planner(text, gid)
        tr = getattr(e, "trace", None)
        return planned, "local-generative-planner", {"origin": "local_deterministic", "fallbackReason": str(e),
                                                     "route": route["id"], "model": route["model"],
                                                     "funding": route["funding"], "modelTrace": tr,
                                                     "modelCalls": getattr(e, "calls", [])}
    except Exception as e:  # noqa: BLE001
        planned = local_planner(text, gid)
        return planned, "local-generative-planner", {"origin": "local_deterministic",
                                                     "fallbackReason": type(e).__name__ + ": " + str(e)[:200]}


def declaration_for(wb, gid: str, view: dict, fallback: dict, actions: list[str]) -> tuple[dict, dict]:
    route, diag = resolve_route()
    if route is None:
        return fallback, {"origin": "local_deterministic", "fallbackReason": diag["reason"]}
    # 额度保护：同一目标的模型界面声明只生成一次并落盘复用（声明以 $fact 绑定实时事实，状态变化不需要重新生成）；
    # 仅当缓存声明缺少当前必须保留的人工入口（待决定/结果不明核对）时才重新向模型请求。
    cache = wb.gdir(gid) / "model-declaration.json"
    from .model_bridge import missing_required_actions
    try:
        cached = json.loads(cache.read_text("utf-8"))
        if cached.get("route") == route["id"] and cached["provenance"].get("origin") != "local_deterministic"                 and not missing_required_actions(cached["declaration"], actions):
            return cached["declaration"], dict(cached["provenance"], cached=True)
        if cached.get("route") == route["id"] and cached["provenance"].get("origin") == "local_deterministic":
            return fallback, dict(cached["provenance"], cached=True)
    except (OSError, ValueError, KeyError):
        pass
    try:
        r = declare_with_model(view, actions, route)
        prov = dict(r["trace"], rejections=r["rejections"])
        cache.write_text(json.dumps({"route": route["id"], "declaration": r["declaration"], "provenance": prov,
                                     "calls": r.get("calls", [])}, ensure_ascii=False), "utf-8")
        _note_calls(wb, gid, r.get("calls", []))
        return r["declaration"], prov
    except ModelError as e:
        prov = {"origin": "local_deterministic", "fallbackReason": str(e), "route": route["id"],
                "rejections": getattr(e, "rejections", [])}
        calls = getattr(e, "calls", [])
        prov["modelCalls"] = len(calls)
        cache.write_text(json.dumps({"route": route["id"], "declaration": fallback, "provenance": prov,
                                     "calls": calls}, ensure_ascii=False), "utf-8")
        _note_calls(wb, gid, calls)
        return fallback, prov


def _note_calls(wb, gid: str, calls: list) -> None:
    if not calls:
        return
    try:
        m = wb.meta(gid)
        m.setdefault("modelCalls", []).extend(calls)
        wb.save(m)
    except (KeyError, OSError):
        pass
