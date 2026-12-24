"""Backend foundation for frontend-agnostic views: truthful declaration origin, plain-language fallback,
and structured read-only data (Table / Diff / Chart) derived only from real view state."""
from __future__ import annotations

FALLBACK_JARGON = ("bwrap", "拓扑波次", "胶囊", "属主", "工位", "看板", "波次", "回执", "席位", "内核编译", "沙箱", "state-projection")


def declaration_origin(prov: dict) -> dict:
    """provenance.declaration.origin is 'model' only when a real model produced the declaration; else 'fallback'.
    The previous detailed origin is preserved as originDetail."""
    if not isinstance(prov, dict):
        return prov
    detail = prov.get("originDetail", prov.get("origin"))
    prov["originDetail"] = detail
    prov["origin"] = "model" if detail == "model" else "fallback"
    return prov


def structured_views(view: dict) -> dict:
    """Declarative, data-only payloads. Components are read-only; no markup, scripts, or frontend code."""
    units = (view.get("kernel") or {}).get("units") or []
    table = {"type": "Table", "id": "steps", "title": "任务步骤",
             "columns": [{"key": "purpose", "label": "步骤"}, {"key": "stateLabel", "label": "状态"},
                         {"key": "depsLabel", "label": "前置步骤"}],
             "rows": [{k: u.get(k) for k in ("id", "purpose", "stateLabel", "depsLabel")} for u in units]}
    diff = view.get("candidateDiff") or {}
    diff_rows = []
    for kind in ("created", "modified", "deleted"):
        for path in diff.get(kind) or []:
            diff_rows.append({"path": path if isinstance(path, str) else str((path or {}).get("path", "")), "change": kind})
    diff_view = {"type": "Diff", "id": "candidate", "title": "成果文件变更",
                 "stateVersion": view.get("stateVersion", 0), "rows": diff_rows,
                 "summary": diff.get("summary") or {"created": 0, "modified": 0, "deleted": 0}}
    done = (view.get("kernel") or {}).get("doneCount", 0)
    total = (view.get("kernel") or {}).get("unitCount", 0)
    chart = {"type": "Chart", "id": "progress", "title": "完成进度", "chartKind": "bar",
             "series": [{"label": "已完成", "value": done}, {"label": "未完成", "value": max(0, total - done)}]}
    return {"contract": "stage-f.structured-views/1", "readOnly": True, "items": [table, diff_view, chart]}


_SCHEMAS = {
    "Table": {"type", "id", "title", "columns", "rows"},
    "Diff": {"type", "id", "title", "stateVersion", "rows", "summary"},
    "Chart": {"type", "id", "title", "chartKind", "series"},
}


def _plain(v, depth=0) -> bool:
    if depth > 4:
        return False
    if v is None or isinstance(v, (str, int, float, bool)):
        return not (isinstance(v, str) and ("<" in v and ">" in v))
    if isinstance(v, list):
        return all(_plain(x, depth + 1) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and not k.startswith("on") and k not in ("html", "script", "dangerouslySetInnerHTML")
                   and _plain(x, depth + 1) for k, x in v.items())
    return False


def validate_structured_item(item) -> dict:
    """Validate one declarative Table/Diff/Chart payload; reject unknown types, unknown fields and unsafe content."""
    issues = []
    if not isinstance(item, dict):
        return {"ok": False, "issues": ["item must be an object"]}
    t = item.get("type")
    if t not in _SCHEMAS:
        return {"ok": False, "issues": [f"unknown component type: {t}"]}
    extra = set(item) - _SCHEMAS[t]
    if extra:
        issues.append("unknown fields: " + ",".join(sorted(extra)))
    if t == "Chart" and item.get("chartKind", "bar") not in ("bar", "line"):
        issues.append("chartKind must be bar or line")
    if not _plain({k: v for k, v in item.items() if k != "type"}):
        issues.append("unsafe or non-data content")
    return {"ok": not issues, "issues": issues}
