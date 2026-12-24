"""Stage E · 真实模型驱动层：模型生成工作结构提案与 stage-e.genui/1 界面声明。

- 通过 OpenAI-compatible /chat/completions HTTP 协议调用 resolve_route() 解析出的已授权线路。
- 工作结构：模型输出 {proposal, stations} → 真实 genkernel compile 严格准入；被拒时把内核给出的
  精确错误（code + detail）回传模型自纠错，最多 2 次；仍不通过则如实失败并回退本地确定性规划器。
- 界面声明：模型依据实时工作事实 + 21 原语目录输出 stage-e.genui/1 → 与前端同源的 validateSurface
  严格校验（封闭词表、$fact/$action）；被拒原因记录并可回传纠错，最多 2 次。
- 来源如实标注：origin "model"（含 provider/model/耗时/token 用量）或 "local_deterministic"（回退原因）。
  协议测试桩（protocolTestHarness）即使走通也标为 "protocol_test_harness"，绝不冒充真实模型。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from .planner import kernel_request, run_kernel
from .model_prompt import (GENUI_SYSTEM, PLAN_SYSTEM, SEATS, compact_view, fact_paths, structured_fact_paths,
                           normalize_proposal, primitive_catalog, runtime_catalog_text, structural_errors)

REPO = Path(__file__).resolve().parents[2]
MAX_REPAIRS = 2
FENCE = chr(96) * 3


class ModelError(Exception):
    pass


def chat(route: dict, messages: list[dict], timeout: float | None = None, *, kind: str = "chat",
         goal_id: str = "", attempt: int = 1) -> dict:
    from . import ledger
    payload = {"model": route["model"], "messages": messages, "temperature": 0.2,
               "max_tokens": int(route.get("maxTokens") or 4096)}
    if route.get("disableThinking"):
        payload["thinking"] = {"type": "disabled"}
    if isinstance(route.get("extraBody"), dict):
        for k, v in route["extraBody"].items():
            if k not in ("model", "messages"):
                payload[k] = v
    body = json.dumps(payload).encode()
    req = urllib.request.Request(route["baseUrl"] + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          # 部分中转站的 Cloudflare 规则会拒绝 Python-urllib 默认 UA（403/1010）
                                          "User-Agent": "curl/8.5.0"})
    if route.get("apiKeyEnv") and os.environ.get(route["apiKeyEnv"]):
        req.add_header("Authorization", "Bearer " + os.environ[route["apiKeyEnv"]])
    try:
        call_no = ledger.reserve_call(route)
    except ledger.CallCapExceeded as e:
        raise ModelError(str(e)) from None  # 超出授权调用上限：不发出请求，也不记账
    t0 = time.monotonic()
    res, outcome, err = None, "ok", ""
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout or route.get("timeoutSec", 60)) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ModelError("http_%d" % e.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ModelError("transport_" + type(e).__name__) from None
        except json.JSONDecodeError:
            raise ModelError("bad_json_response") from None
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("missing_choices") from None
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        msg = choice.get("message") or {}
        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
        res = {"text": text or "", "elapsedMs": int((time.monotonic() - t0) * 1000),
               "reasoningChars": len(reasoning) if isinstance(reasoning, str) else 0,
               "reasoningTokens": ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
                                   if isinstance(usage.get("completion_tokens_details"), dict) else None),
               "usage": {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")} if usage else None,
               "responseModel": data.get("model"), "finishReason": choice.get("finish_reason"), "callNo": call_no}
        return res
    except ModelError as e:
        outcome, err = ("timeout" if "Timeout" in str(e) else "error"), str(e)
        raise
    finally:
        ms = int((time.monotonic() - t0) * 1000)
        # 本机协议桩的调用也如实入账，但 meta.protocolTestHarness=true，绝不冒充真实模型
        rec = ledger.record_model_call(route, kind, goal_id, res, ms, outcome, err, attempt)
        trace_dir = os.environ.get("STAGE_E_MODEL_TRACE_DIR", "").strip()
        if trace_dir and res is not None:  # 诊断用：保存模型原文（不含密钥、不含请求头），默认关闭
            try:
                td = Path(trace_dir)
                td.mkdir(parents=True, exist_ok=True)
                n = len(list(td.glob("*.json")))
                (td / ("%03d-%s-%s-a%d.json" % (n + 1, kind, goal_id or "none", attempt))).write_text(json.dumps(
                    {"kind": kind, "goalId": goal_id, "attempt": attempt, "finishReason": res.get("finishReason"),
                     "elapsedMs": res.get("elapsedMs"), "responseModel": res.get("responseModel"),
                     "usage": res.get("usage"), "reasoningChars": res.get("reasoningChars"),
                     "reasoningTokens": res.get("reasoningTokens"), "content": res.get("text")}, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
        CALLS.append({"kind": kind, "goalId": goal_id, "attempt": attempt, "elapsedMs": ms, "outcome": outcome,
                      "reasoningChars": (res or {}).get("reasoningChars"), "contentChars": len((res or {}).get("text") or ""),
                      "error": err or None, "usage": (res or {}).get("usage"), "callNo": call_no,
                      "finishReason": (res or {}).get("finishReason"), "ledger": rec})


CALLS: list[dict] = []


def _strip_json_text(text: str) -> str:
    s = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    if s.startswith(FENCE):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit(FENCE, 1)[0].strip()
    return s


def json_parse_detail(text: str) -> str:
    s = _strip_json_text(text)
    try:
        json.loads(s)
        return "顶层必须是 JSON 对象"
    except json.JSONDecodeError as e:
        snip = s[max(0, e.pos - 50):e.pos + 50]
        return "JSON 语法错误(%s, 位置 %d 附近: %s)" % (e.msg, e.pos, snip)


def extract_json(text: str):
    s = _strip_json_text(text)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        a, b = s.find("{"), s.rfind("}")
        if a >= 0 and b > a:
            try:
                return json.loads(s[a:b + 1])
            except json.JSONDecodeError:
                return None
        return None


def origin_label(route: dict) -> str:
    return "protocol_test_harness" if route.get("protocolTestHarness") else "model"


def _sum(calls: list[dict], key: str):
    vals = [(c.get("usage") or {}).get(key) for c in calls]
    return sum(vals) if vals and all(isinstance(v, int) for v in vals) else None


def trace(route, attempts, total_ms, res, calls: list[dict] | None = None) -> dict:
    calls = calls or []
    usage = {"prompt_tokens": _sum(calls, "prompt_tokens"), "completion_tokens": _sum(calls, "completion_tokens"),
             "total_tokens": _sum(calls, "total_tokens")} if calls else res.get("usage")
    free = route.get("funding") == "free"
    return {"origin": origin_label(route), "route": route["id"], "model": res.get("responseModel") or route["model"],
            "funding": route["funding"], "elapsedMs": total_ms, "usage": usage, "modelCalls": len(calls) or None,
            "costMicros": 0 if free else None, "costKnown": free,
            "attempts": attempts, "configFile": route.get("configFile")}


def call_records(calls: list[dict]) -> list[dict]:
    return [{"kind": c["kind"], "attempt": c["attempt"], "elapsedMs": c["elapsedMs"], "outcome": c["outcome"],
             "promptTokens": (c.get("usage") or {}).get("prompt_tokens"),
             "completionTokens": (c.get("usage") or {}).get("completion_tokens"),
             "usageKnown": bool(c.get("usage")), "spanId": (c.get("ledger") or {}).get("spanId"),
             "finishReason": c.get("finishReason"), "contentChars": c.get("contentChars"),
             "reasoningChars": c.get("reasoningChars")} for c in calls]


def derive_stations(proposal: dict, gid: str) -> list[dict]:
    out = []
    units = proposal.get("units", []) if isinstance(proposal.get("units"), list) else []
    parts = proposal.get("participants", []) if isinstance(proposal.get("participants"), list) else []
    by_id = {u.get("id"): u for u in units if isinstance(u, dict) and u.get("id")}
    for p in parts:
        pid = p.get("id")
        owns = sorted({o for u in units if isinstance(u, dict) and u.get("participant") == pid
                       for o in (u.get("run") or {}).get("outputs", [])})
        rev_units = [u for u in units if isinstance(u, dict) and u.get("participant") == pid and u.get("reviews")]
        target_p = (by_id.get(rev_units[0]["reviews"]) or {}).get("participant") if rev_units else None
        st = {"key": pid, "seat": "xing.1" if rev_units else "gong.1",
              "actions": ["verify"] if rev_units else ["build"], "owns": owns}
        if target_p and target_p != pid:
            st["reviewOf"] = target_p
        out.append(st)
    return out


def plan_with_model(text: str, gid: str, route: dict, files_root: Path | None = None) -> dict:
    """一次模型调用产出单一工作语义（执行结构或纯文字回答 + 界面意图）。"""
    from .work_semantics import answer_proposal, expand_ui, spill_long_content, split_output
    catalog = json.loads(runtime_catalog_text())
    system = PLAN_SYSTEM.replace("__CATALOG__", "、".join(primitive_catalog()))
    user = json.dumps({"goalId": gid, "goal": text, "workRoot": "work/" + gid,
                       "capabilities": [c["id"] for c in catalog]}, ensure_ascii=False)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    attempts: list = []
    total_ms = 0
    res: dict = {}
    mark = len(CALLS)
    for i in range(MAX_REPAIRS + 1):
        try:
            res = chat(route, messages, kind="plan", goal_id=gid, attempt=i + 1)
        except ModelError as e:
            e.trace = trace(route, attempts, total_ms, res, CALLS[mark:])  # type: ignore[attr-defined]
            e.calls = call_records(CALLS[mark:])  # type: ignore[attr-defined]
            raise
        total_ms += res["elapsedMs"]
        doc = extract_json(res["text"])
        proposal, ui, mode = split_output(doc)
        plan = None
        notes: list = []
        if proposal is None:
            errs = [{"code": "malformed_output", "detail": "输出必须是工作语义 JSON（mode=answer 含 answer，或含 units/proposal）："
                     + json_parse_detail(res.get("text", ""))
                     + ("（输出因 max_tokens 被截断）" if res.get("finishReason") == "length" else "")}]
        else:
            if mode == "answer":
                proposal = answer_proposal(proposal["answer"], gid)
            stations_in = proposal.pop("stations", None)
            if stations_in is None and isinstance(doc, dict):
                stations_in = doc.get("stations")
            notes = normalize_proposal(proposal, gid)
            stations = stations_in if isinstance(stations_in, list) else derive_stations(proposal, gid)
            errs = structural_errors(proposal, stations, gid)
            if not errs:
                _, plan = run_kernel("compile", kernel_request(gid, text, 1, proposal))
                errs = list(plan.get("errors") or []) + list(plan.get("userDecisions") or [])
            if plan is not None and plan.get("verdict") == "admitted" and not errs:
                attempts.append({"attempt": i + 1, "verdict": "admitted"})
                refs = spill_long_content(proposal, gid, files_root) if files_root is not None else []
                deliver = [u["produces"][0] for u in proposal.get("units", []) if u.get("produces")]
                calls = CALLS[mark:]
                mt = trace(route, attempts, total_ms, res, calls)
                mt["thinking"] = thinking_record(route)
                return {"shape": "model-answer" if mode == "answer" else "model-generated",
                        "proposal": proposal, "stations": stations,
                        "ui": {"shape": "model-generated", "emphasis": "deliverable"},
                        "deliverable": ("work/" + gid + "/" + deliver[-1]) if deliver else "",
                        "normalizations": notes, "workMode": mode, "contentRefs": refs,
                        "uiIntent": expand_ui(ui), "uiIntentProvided": ui is not None,
                        "modelTrace": mt, "modelCalls": call_records(calls)}
        attempts.append({"attempt": i + 1, "verdict": (plan or {}).get("verdict", "rejected"), "errors": errs[:8]})
        if res.get("finishReason") == "length":
            break  # 被 max_tokens 截断时原样重试只会再次截断，停止纠错以节省额度
        messages = messages + [{"role": "assistant", "content": res["text"][:12000]},
                               {"role": "user", "content": "上一次输出未通过准入。精确错误："
                                + json.dumps(errs[:8], ensure_ascii=False) + "。请只输出修正后的 JSON。"}]
    err = ModelError("output_truncated_by_max_tokens" if res.get("finishReason") == "length"
                     else "kernel_rejected_after_repairs")
    err.trace = trace(route, attempts, total_ms, res, CALLS[mark:])  # type: ignore[attr-defined]
    err.calls = call_records(CALLS[mark:])  # type: ignore[attr-defined]
    raise err


def thinking_record(route: dict) -> dict:
    return {"policy": route.get("thinkingPolicy", "auto"), "disabled": bool(route.get("disableThinking")),
            "starvesOutput": bool(route.get("thinkingStarvesOutput")), "maxTokens": route.get("maxTokens")}


def declare_with_model(view: dict, action_ids: list[str], route: dict) -> dict:
    gid = str(view.get("id") or view.get("goalId") or "")
    fp = structured_fact_paths(view)
    user = json.dumps({"goal": view.get("text"), "status": view.get("status"), "view": compact_view(view),
                       "scalarFacts": fp["scalarFacts"], "arrayFacts": fp["arrayFacts"], "actionIds": action_ids,
                       "primitiveCatalog": primitive_catalog()}, ensure_ascii=False, default=str)
    messages = [{"role": "system", "content": GENUI_SYSTEM}, {"role": "user", "content": user}]
    rejections: list = []
    total = 0
    res: dict = {}
    mark = len(CALLS)
    for i in range(MAX_REPAIRS + 1):
        try:
            res = chat(route, messages, kind="genui", goal_id=gid, attempt=i + 1)
        except ModelError as e:
            e.rejections = rejections  # type: ignore[attr-defined]
            e.calls = call_records(CALLS[mark:])  # type: ignore[attr-defined]
            raise
        total += res["elapsedMs"]
        decl = extract_json(res["text"])
        if isinstance(decl, dict):
            decl["origin"] = "model"
            decl.setdefault("basedOn", "server")
            decl.setdefault("protocol", "stage-e.genui/1")
        verdict = ({"ok": False, "issues": [{"path": "$", "code": "invalid_json", "message": json_parse_detail(res.get("text", ""))}]}
                   if decl is None else validate_declaration(decl, action_ids, view))
        if verdict.get("ok"):
            missing = missing_required_actions(decl, action_ids)
            if missing:
                verdict = {"ok": False, "issues": [{"path": "$", "code": "missing_required_action",
                                                    "message": "声明遗漏了当前必须可用的人工操作：" + ", ".join(missing)}]}
        if verdict["ok"]:
            calls = CALLS[mark:]
            return {"declaration": decl, "trace": trace(route, [{"attempt": i + 1, "valid": True}] + [
                {"attempt": r["attempt"], "valid": False} for r in rejections], total, res, calls),
                    "rejections": rejections, "calls": call_records(calls)}
        rejections.append({"attempt": i + 1, "issues": verdict["issues"][:8], "finishReason": res.get("finishReason"),
                           "contentChars": len(res.get("text") or ""), "reasoningChars": res.get("reasoningChars")})
        if res.get("finishReason") == "length":
            break  # 截断的声明重试仍会截断，停止纠错以节省额度
        messages = messages + [{"role": "assistant", "content": res["text"][:12000]},
                               {"role": "user", "content": "声明未通过校验：" + json.dumps(verdict["issues"][:8], ensure_ascii=False)
                                + "。请只输出修正后的 JSON。"}]
    err = ModelError("declaration_truncated_by_max_tokens" if res.get("finishReason") == "length"
                     else "declaration_rejected_after_repairs")
    err.rejections = rejections  # type: ignore[attr-defined]
    err.calls = call_records(CALLS[mark:])  # type: ignore[attr-defined]
    raise err


REQUIRED_PREFIXES = ("decision.", "unit.reconcile.")


def missing_required_actions(decl, action_ids: list[str]) -> list[str]:
    """待决定与结果不明核对属于必须保留的人工入口；模型声明不得把它们从现场移除。"""
    text = json.dumps(decl, ensure_ascii=False)
    out = []
    for a in action_ids:
        if not a.startswith(REQUIRED_PREFIXES):
            continue
        template = a.rsplit(":", 1)[0] + ":$item.id"
        if ('"' + a + '"') not in text and ('"' + template + '"') not in text:
            out.append(a)
    return out


def validate_declaration(decl, action_ids: list[str], facts: dict | None = None) -> dict:
    """调用与前端同源的 validateSurface（rolldown 打包 src/stage-e-genui），不另写第二套校验。"""
    if not isinstance(decl, dict):
        return {"ok": False, "issues": [{"path": "$", "code": "type", "message": "声明必须是 JSON 对象"}]}
    script = REPO / "scripts" / "stage-e-validate-declaration.mjs"
    p = subprocess.run(["node", str(script)], input=json.dumps({"decl": decl, "actionIds": action_ids, "facts": facts or {}}),
                       capture_output=True, text=True, timeout=60)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "issues": [{"path": "$", "code": "validator_unavailable", "message": (p.stderr or p.stdout)[:300]}]}
