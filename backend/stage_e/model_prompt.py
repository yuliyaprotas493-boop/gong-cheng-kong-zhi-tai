"""Stage E · 模型桥的提示词与提案规范化/结构预检（从 model_bridge 按职责拆出）。

- PLAN_SYSTEM / GENUI_SYSTEM：给真实模型的紧凑契约说明（内核提案结构、可执行 run 形态、GenUI 原语与绑定规则）。
- normalize_proposal：只做不改变语义的规范化；structural_errors：在送内核前检查可执行性与授权边界。
- fact_paths / primitive_catalog / compact_view：给界面声明生成提供事实路径与单一原语目录。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEATS = ["bing.1", "gong.1", "xing.1", "menxia.1", "li_ritual.1", "zhongshu.1"]
ALLOWED_CAPS = {"fn.fs.write", "fn.fs.read", "fn.text.stats", "fn.sha256", "fn.fs.list", "cmd.python3", "cmd.node",
                "svc.python-http", "host.user-decision"}


def runtime_catalog_text() -> str:
    from . import execution
    rows = execution.catalog()
    return json.dumps([{k: c.get(k) for k in ("id", "tier", "effect", "availability", "available")} for c in rows],
                      ensure_ascii=False)



PLAN_SYSTEM = """你是工程工作台的规划内核。根据用户目标与能力目录，设计完成该目标所需的工作结构，并让真实能力在沙箱中产出交付物。
只输出一个 JSON 对象：{"proposal":{"participants":[...],"units":[...],"relations":[]},"stations":[...]}。
participants: [{"id":"角色名","form":"temporary_executor"}]
units: [{"id","kind":"work|experiment|synthesis|review|user_decision","purpose","capability","participant","dependsOn":[单元id],"produces":[交付文件名，相对 work/<goalId>/，只在最终交付单元填写],"acceptance":[],"reviews"?:被审查单元id,
 "run": 下列之一：
  - {"capabilityId":"fn.fs.write","input":{"path":"work/<goalId>/文件","content":"文件全文"},"outputs":["work/<goalId>/文件"]}
  - {"capabilityId":"cmd.python3","input":{"args":["-c","python 代码，代码自己把结果写入 work/<goalId>/ 下的文件"]},"outputs":[写出的文件路径]}
  - {"capabilityId":"cmd.node","input":{"args":["-e","js 代码"]},"outputs":[...]}
  - {"capabilityId":"fn.text.stats"|"fn.sha256"|"fn.fs.read","input":{"path":"work/<goalId>/文件"},"outputs":[保存路径],"saveOutput":"保存路径"}
  - {"kind":"decision","decisionType":"approval"|"question","prompt":"问用户的话","outputs":["work/<goalId>/decision.json"]}，此时 capability 必须是 host.user-decision，kind 为 user_decision}]
规则：
1. 所有路径必须位于 work/<goalId>/ 之下；outputs 列出该单元真实写出的文件，单元成功要求这些文件全部存在。
2. 交付物必须由某个单元 produces，文件名与该单元 outputs 对应。写作、分析、比较、方案类目标：把你针对目标写出的实质内容（正文、对比分析、代码、结论）直接放进 fn.fs.write 的 content，或由 python 代码生成；不要只写占位文字。
3. 工程/代码类目标：生成代码文件，并用 cmd.python3 或 cmd.node 真实运行测试，把测试结果写入文件。
4. 需要独立复核时，增加一个 reviews 单元，participant 为另一个复核角色，依赖被审查单元。
5. 目标要求用户确认/审批/定稿前询问时，加入 user_decision 单元，放在交付物之前。
6. stations: [{"key":参与者id,"seat":授权席位之一,"actions":[...],"owns":[该参与者写出的路径或 work/<goalId>],"reviewOf"?:被审查参与者}]；每个参与者一个工位，工位 owns 必须覆盖其单元 outputs。
7. 结构由你按目标决定（单元数量、并行与依赖、角色分工），不同目标应产生不同结构；不要套固定模板。单元总数建议 3–8 个。
8. 提案不得包含 authority / authorizationRef 字段。capability 字段填该单元 run 的 capabilityId。"""



GENUI_SYSTEM = """你为工程工作台生成界面声明。只输出一个 stage-e.genui/1 JSON 对象：
{"protocol":"stage-e.genui/1","basedOn":"server","origin":"model","title":"...","root": <节点>}。
节点：{"type": <原语>, "props"?: {...}, "children"?: [...], "item"?: [...]（仅 Repeat）, "action"?: {"$action": <动作id>}, "when"?: {"fact": <路径>, "truthy": true}}。
规则：
1. 只能使用给出的原语目录中的原语与属性，属性取值必须在允许范围内。
2. 展示工作状态的数据只能通过 {"$fact": "<事实路径>"} 绑定 factPaths 中列出的路径；Repeat 的 source 必须是数组路径。$item.xxx 只能在 Repeat 的 item 模板里使用。
3. Metric.value、Progress.done/total、Status.text、List.items 必须是事实绑定，不能写字面值。
4. 按钮动作只能引用 actionIds 中的 id。
5. 必须保留人工入口：用 Repeat source "decisions"，item 内放 Text 绑定 $item.prompt，并用 when {"fact":"$item.pending","truthy":true} 控制；审批按钮 action 为 {"$action":"decision.approve:$item.id"} 与 {"$action":"decision.reject:$item.id"}，提问用 TextInput name "$item.answerKey" 加按钮 {"$action":"decision.answer:$item.id"}。再用 Repeat source "unknownUnits"，item 内 TextInput name "$item.answerKey" 加按钮 {"$action":"unit.reconcile.done:$item.id"} 与 {"$action":"unit.reconcile.failed:$item.id"}。并提供 workspace.refresh、goal.close、workspace.handoff 按钮。
6. 根据目标类型与现场状态决定布局：比较类适合并列对照（Grid）与各项结果；工程类突出检查/测试回执与代码产物；写作类突出交付物正文（Code 绑定 deliverable.text）。不同目标应产生实质不同的组件组合。
7. 节点总数不超过 120，保持紧凑。"""



def fact_paths(view, prefix: str = "", depth: int = 0) -> list[str]:
    out: list[str] = []
    if depth > 3 or not isinstance(view, dict):
        return out
    for k, v in view.items():
        if k in ("declaration", "provenance", "log"):
            continue
        path = prefix + str(k)
        if isinstance(v, dict):
            out += fact_paths(v, path + ".", depth + 1)
        elif isinstance(v, list):
            out.append(path + "[]")
            if v and isinstance(v[0], dict):
                out += [path + "[]." + kk for kk, vv in v[0].items() if not isinstance(vv, (dict, list))]
        else:
            out.append(path)
    return out


def primitive_catalog() -> list[dict]:
    import re
    src = (REPO / "src" / "stage-e-genui" / "protocol.ts").read_text("utf-8")
    rows = []
    for line in src.splitlines():
        m = re.match(r'\s*\{ type: "(\w+)".*', line)
        if m and "props:" in line:
            rows.append(line.strip().rstrip(","))
    return rows


def compact_view(view: dict) -> dict:
    keep = ("text", "status", "statusLabel", "shape", "kernel", "organization", "runtime", "decisions",
            "pendingDecisionCount", "deliverable", "artifacts", "continuity", "costLabel", "unknownUnits", "planner")
    out = {k: view[k] for k in keep if k in view}
    d = out.get("deliverable")
    if isinstance(d, dict) and isinstance(d.get("text"), str):
        out["deliverable"] = dict(d, text=d["text"][:1500])
    return out




def normalize_proposal(proposal: dict, gid: str) -> list[dict]:
    """只做不改变语义的规范化：produces 写成完整路径时改为相对 work/<goalId>/ 的文件名；capability 缺失时取 run.capabilityId。"""
    notes = []
    prefix = "work/" + gid + "/"
    for u in proposal.get("units", []) if isinstance(proposal.get("units"), list) else []:
        if not isinstance(u, dict):
            continue
        run = u.get("run") if isinstance(u.get("run"), dict) else {}
        if not u.get("capability") and run.get("capabilityId"):
            u["capability"] = run["capabilityId"]
            notes.append({"unit": u.get("id"), "normalized": "capability<-run.capabilityId"})
        if run.get("kind") == "decision" and not u.get("capability"):
            u["capability"] = "host.user-decision"
        prod = u.get("produces")
        if isinstance(prod, list):
            fixed = [x[len(prefix):] if isinstance(x, str) and x.startswith(prefix) else x for x in prod]
            if fixed != prod:
                u["produces"] = fixed
                notes.append({"unit": u.get("id"), "normalized": "produces->relative"})
        for k in ("dependsOn", "produces", "acceptance"):
            if k not in u:
                u[k] = []
    return notes


def structural_errors(proposal: dict, stations, gid: str) -> list[dict]:
    errs = []
    units = proposal.get("units") if isinstance(proposal.get("units"), list) else []
    parts = {p.get("id") for p in proposal.get("participants", []) if isinstance(p, dict)}
    prefix = "work/" + gid + "/"
    produced = []
    for u in units:
        if not isinstance(u, dict):
            errs.append({"code": "unit_not_object", "detail": "单元必须是对象"})
            continue
        run = u.get("run")
        if not isinstance(run, dict):
            errs.append({"code": "missing_run", "detail": "单元 %s 缺少可执行的 run" % u.get("id")})
            continue
        if run.get("kind") != "decision" and run.get("capabilityId") not in ALLOWED_CAPS:
            errs.append({"code": "capability_not_granted", "detail": "单元 %s 的 capabilityId %s 不在已授权能力中" % (u.get("id"), run.get("capabilityId"))})
        for o in run.get("outputs", []) or []:
            if not isinstance(o, str) or not o.startswith("work/") or ".." in o.split("/"):
                errs.append({"code": "output_outside_work_root", "detail": "单元 %s 的输出 %s 必须位于 work/<goalId>/ 下" % (u.get("id"), o)})
        if u.get("participant") not in parts:
            errs.append({"code": "unknown_participant", "detail": "单元 %s 的 participant %s 不在 participants 中" % (u.get("id"), u.get("participant"))})
        produced += [x for x in u.get("produces") or [] if isinstance(x, str)]
    if units and not produced:
        errs.append({"code": "no_deliverable", "detail": "至少一个单元必须在 produces 中声明交付文件名"})
    if isinstance(stations, list):
        keys = set()
        for st in stations:
            if not isinstance(st, dict) or st.get("seat") not in SEATS:
                errs.append({"code": "station_seat_invalid", "detail": "工位 seat 必须是授权席位之一：" + ", ".join(SEATS)})
                continue
            keys.add(st.get("key"))
            if not isinstance(st.get("actions"), list) or not st.get("actions"):
                st["actions"] = ["verify"] if st.get("reviewOf") else ["build"]
            owns = st.get("owns") if isinstance(st.get("owns"), list) else []
            st["owns"] = sorted(set(owns))  # 不自动加 work/<goalId> 目录：目录属主会与其他工位的文件属主重叠而被组织层拒绝
        for u in units:
            if isinstance(u, dict) and u.get("participant") not in keys:
                errs.append({"code": "participant_without_station", "detail": "参与者 %s 没有对应工位" % u.get("participant")})
    return errs
