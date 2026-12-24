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
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from .planner import kernel_request, run_kernel

REPO = Path(__file__).resolve().parents[2]
MAX_REPAIRS = 2
FENCE = chr(96) * 3


class ModelError(Exception):
    pass


def chat(route: dict, messages: list[dict], timeout: float | None = None) -> dict:
    body = json.dumps({"model": route["model"], "messages": messages, "temperature": 0.2}).encode()
    req = urllib.request.Request(route["baseUrl"] + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    if route.get("apiKeyEnv") and os.environ.get(route["apiKeyEnv"]):
        req.add_header("Authorization", "Bearer " + os.environ[route["apiKeyEnv"]])
    t0 = time.monotonic()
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
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ModelError("missing_choices") from None
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return {"text": text or "", "elapsedMs": int((time.monotonic() - t0) * 1000),
            "usage": {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")} if usage else None,
            "responseModel": data.get("model")}


def extract_json(text: str):
    s = text.strip()
    if s.startswith(FENCE):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit(FENCE, 1)[0]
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


def runtime_catalog_text() -> str:
    from . import execution
    rows = execution.catalog()
    return json.dumps([{k: c.get(k) for k in ("id", "tier", "effect", "availability", "available")} for c in rows],
                      ensure_ascii=False)


PLAN_SYSTEM = """你是工程工作台的规划内核前端。根据用户目标与实时能力目录，生成工作结构提案。
只输出一个 JSON 对象：{"proposal": {"participants": [...], "units": [...], "relations": [...]}, "stations": [...]}。
- participants: [{"id","form":"temporary_executor"}]；units: [{"id","kind","purpose","capability","participant","dependsOn":[],"produces":[],"acceptance":[],"reviews"?(被审查单元id),
  "run": {"capabilityId", "input", "outputs":[相对路径]} 或 {"kind":"decision","decisionType":"approval"|"question","prompt","outputs":[...]}}]
- 文件路径必须位于 work/<goalId>/ 之下；stations: [{"key": 参与者id, "seat": 授权席位之一, "actions": [...], "owns": [路径前缀], "reviewOf"?: 被审查参与者}]
- 交付物必须由某单元 produces，并列入 goal 验收；结构由你按目标决定，不要套固定模板。
- 提案不得包含 authority / authorizationRef 字段。"""


def trace(route, attempts, total_ms, res) -> dict:
    return {"origin": origin_label(route), "route": route["id"], "model": res.get("responseModel") or route["model"],
            "funding": route["funding"], "elapsedMs": total_ms, "usage": res.get("usage"),
            "attempts": attempts, "configFile": route.get("configFile")}


def derive_stations(proposal: dict, gid: str) -> list[dict]:
    out = []
    units = proposal.get("units", []) if isinstance(proposal.get("units"), list) else []
    parts = proposal.get("participants", []) if isinstance(proposal.get("participants"), list) else []
    for p in parts:
        pid = p.get("id")
        owns = sorted({"work/" + gid} | {o for u in units if isinstance(u, dict) and u.get("participant") == pid
                                          for o in (u.get("run") or {}).get("outputs", [])})
        reviewer = any(isinstance(u, dict) and u.get("participant") == pid and u.get("reviews") for u in units)
        out.append({"key": pid, "seat": "xing.1" if reviewer else "gong.1",
                    "actions": ["verify"] if reviewer else ["build"], "owns": owns})
    return out


def plan_with_model(text: str, gid: str, route: dict) -> dict:
    user = json.dumps({"goalId": gid, "goal": text, "workRoot": "work/" + gid,
                       "runtimeCatalog": json.loads(runtime_catalog_text()),
                       "authorizedSeats": ["bing.1", "gong.1", "xing.1", "menxia.1", "li_ritual.1", "zhongshu.1"]},
                      ensure_ascii=False)
    messages = [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": user}]
    attempts: list = []
    total_ms = 0
    res: dict = {}
    for i in range(MAX_REPAIRS + 1):
        res = chat(route, messages)
        total_ms += res["elapsedMs"]
        doc = extract_json(res["text"])
        plan = None
        if not isinstance(doc, dict) or not isinstance(doc.get("proposal"), dict):
            errs = [{"code": "malformed_output", "detail": "输出必须是含 proposal 对象的 JSON"}]
        else:
            proposal = dict(doc["proposal"])
            stations = doc.get("stations") if isinstance(doc.get("stations"), list) else derive_stations(proposal, gid)
            _, plan = run_kernel("compile", kernel_request(gid, text, 1, proposal))
            errs = list(plan.get("errors") or []) + list(plan.get("userDecisions") or [])
            if plan.get("verdict") == "admitted":
                attempts.append({"attempt": i + 1, "verdict": "admitted"})
                deliver = [u["produces"][0] for u in proposal.get("units", []) if u.get("produces")]
                return {"shape": "model-generated", "proposal": proposal, "stations": stations,
                        "ui": {"shape": "model-generated", "emphasis": "deliverable"},
                        "deliverable": ("work/" + gid + "/" + deliver[-1]) if deliver else "",
                        "modelTrace": trace(route, attempts, total_ms, res)}
        attempts.append({"attempt": i + 1, "verdict": (plan or {}).get("verdict", "malformed"), "errors": errs[:8]})
        messages = messages + [{"role": "assistant", "content": res["text"][:6000]},
                               {"role": "user", "content": "上一次提案未通过内核准入。精确错误："
                                + json.dumps(errs[:8], ensure_ascii=False) + "。请只输出修正后的 JSON。"}]
    err = ModelError("kernel_rejected_after_repairs")
    err.trace = trace(route, attempts, total_ms, res)  # type: ignore[attr-defined]
    raise err


GENUI_SYSTEM = """你为工程工作台生成界面声明。只输出一个 stage-e.genui/1 JSON 对象：
{"protocol":"stage-e.genui/1","basedOn":"server","origin":"model","title":"...","root": <节点>}。
节点：{"type": <原语>, "id"?: ..., "props"?: {...}, "children"?: [...], "action"?: {"$action": <动作id>}, "when"?: {...}}。
只能使用给出的原语目录中的原语与属性；展示的数据只能通过 {"$fact": "<事实路径>"} 绑定给出的事实路径；
按钮动作只能引用给出的可用动作 id。不得伪造事实或发明动作。根据目标与现场状态决定结构。"""


def declare_with_model(view: dict, action_ids: list[str], route: dict) -> dict:
    catalog = (REPO / "src" / "stage-e-genui" / "protocol.ts").read_text("utf-8")[:12000]
    user = json.dumps({"goal": view.get("text"), "status": view.get("status"), "view": view,
                       "actionIds": action_ids, "primitiveCatalogSource": catalog}, ensure_ascii=False, default=str)
    messages = [{"role": "system", "content": GENUI_SYSTEM}, {"role": "user", "content": user}]
    rejections: list = []
    total = 0
    res: dict = {}
    for i in range(MAX_REPAIRS + 1):
        res = chat(route, messages)
        total += res["elapsedMs"]
        decl = extract_json(res["text"])
        if isinstance(decl, dict):
            decl["origin"] = "model"
            decl.setdefault("basedOn", "server")
        verdict = validate_declaration(decl, action_ids, view)
        if verdict.get("ok"):
            missing = missing_required_actions(decl, action_ids)
            if missing:
                verdict = {"ok": False, "issues": [{"path": "$", "code": "missing_required_action",
                                                    "message": "声明遗漏了当前必须可用的人工操作：" + ", ".join(missing)}]}
        if verdict["ok"]:
            return {"declaration": decl, "trace": trace(route, [{"attempt": i + 1, "valid": True}], total, res),
                    "rejections": rejections}
        rejections.append({"attempt": i + 1, "issues": verdict["issues"][:8]})
        messages = messages + [{"role": "assistant", "content": res["text"][:6000]},
                               {"role": "user", "content": "声明未通过校验：" + json.dumps(verdict["issues"][:8], ensure_ascii=False)
                                + "。请只输出修正后的 JSON。"}]
    err = ModelError("declaration_rejected_after_repairs")
    err.rejections = rejections  # type: ignore[attr-defined]
    raise err


REQUIRED_PREFIXES = ("decision.", "unit.reconcile.")


def missing_required_actions(decl, action_ids: list[str]) -> list[str]:
    """待决定与结果不明核对属于必须保留的人工入口；模型声明不得把它们从现场移除。"""
    text = json.dumps(decl, ensure_ascii=False)
    return [a for a in action_ids if a.startswith(REQUIRED_PREFIXES) and ('"' + a + '"') not in text]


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
