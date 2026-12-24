"""Stage E · 模型桥的紧凑提示词与确定性提案补全/预检（从 model_bridge 按职责拆出）。

- 压缩协议载荷与上下文，把 token 预算留给真实规划与界面生成；
- normalize_proposal 仅做确定性默认字段补全（进入 Rust genkernel compile 前），绝不放松安全与事实绑定校验。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEATS = ["bing.1", "gong.1", "xing.1", "menxia.1", "li_ritual.1", "zhongshu.1"]
ALLOWED_CAPS = {"fn.fs.write", "fn.fs.read", "fn.text.stats", "fn.sha256", "fn.fs.list", "cmd.python3", "cmd.node",
                "svc.python-http", "host.user-decision"}


def runtime_catalog_compact() -> list[dict]:
    from . import execution
    return [{"id": c.get("id"), "effect": c.get("effect")} for c in execution.catalog() if c.get("available")]


def runtime_catalog_text() -> str:
    return json.dumps(runtime_catalog_compact(), ensure_ascii=False)


PLAN_SYSTEM = """你是工程工作台规划内核。按目标设计工作结构，只输出单个合法 JSON（无 markdown）：
{"proposal":{"participants":[{"id":"业务角色名"}],"units":[...]}}
unit: {"id","kind":"work|experiment|synthesis|independent_check|user_decision","purpose","participant",
 "dependsOn"?:[id],"produces"?:[相对work/<goalId>/文件名，仅最终交付单元],"reviews"?:被审单元id字符串,"run":
  {"capabilityId":"fn.fs.write","outputs":["work/<goalId>/文件"],"input":{"path":"work/<goalId>/文件","content":"精炼实质全文"}}
| {"capabilityId":"cmd.python3","outputs":[路径],"input":{"args":["-c","写出work/<goalId>/文件的简短python代码"]}}
| {"capabilityId":"cmd.node","outputs":[路径],"input":{"args":["-e","简短js代码"]}}
| {"capabilityId":"fn.text.stats"|"fn.sha256"|"fn.fs.read","outputs":[路径],"saveOutput":"路径","input":{"path":"work/<goalId>/文件"}}
| {"kind":"decision","decisionType":"approval"|"question","outputs":["work/<goalId>/decision.json"],"prompt":"问用户"}}
规则：
1. 所有 outputs 位于 work/<goalId>/ 下；至少一个单元 produces 交付文件（精炼实质内容约 300–800 字，禁占位，也勿冗长）。
2. 代码/工程类必须用 cmd.python3 或 cmd.node 真实跑测试并写结果文件。
3. 需独立复核时加 kind="independent_check" 单元，reviews 填被审单元 id 字符串，由另一参与者负责并写出独立文件（如 review.json，不可与被审单元 outputs 重叠）。
4. 目标要求确认/审批/询问时加 user_decision 单元放在交付前。
5. 不同目标按需设计 3–6 个单元与分工（勿套模板）；不要输出 stations（系统按 participants 与 outputs 自动派发无重叠工位与授权席位）。
6. 禁止 authority/authorizationRef 字段；可省略空 dependsOn/produces/acceptance/relations 与 participant.form（系统确定性补全）。"""


GENUI_SYSTEM = """生成紧凑的 stage-e.genui/1 界面声明，只输出单个合法 JSON（无 markdown）：
{"protocol":"stage-e.genui/1","basedOn":"server","origin":"model","title":"...","root":<节点>}
节点：{"type":原语,"props"?:{...},"children"?:[...],"action"?:{"$action":id},"when"?:{"fact":路径,"truthy":true}}；Repeat 必须是 {"type":"Repeat","props":{"source":"数组路径"},"item":[<节点>]}（item 与 props 同级，绝不可放进 props）
规则：
1. 仅用目录中的原语与合法属性；节点总数 25–60，保持紧凑。
2. 事实绑定必须写成 {"$fact":"路径"}（绝不可写成 {"$item.x"}）；Metric.value/Progress.done/total/Status.text 只能绑定 scalarFacts 中存在的标量路径（勿用 .length 或 []）；数组字段仅在 Repeat(source:数组名) 内用 {"$fact":"$item.字段"}；List.items 绑定标量数组路径或用 Repeat 代替。
3. 动作仅用 actionIds；必须保留：
   - Repeat(source:"decisions") 内含 $item.prompt + when($item.pending) 审批按钮 decision.approve:$item.id / decision.reject:$item.id 与 TextInput($item.answerKey)+decision.answer:$item.id；
   - Repeat(source:"unknownUnits") 内含 TextInput($item.answerKey)+unit.reconcile.done:$item.id / unit.reconcile.failed:$item.id；
   - 按钮 workspace.refresh、goal.close、workspace.handoff。
4. 按目标实质定制组件布局（比较类用 Grid 并列对照；工程类突出测试回执与产物；决策/写作类突出交付物正文 Code 绑定 deliverable.text），勿套单一模板。"""


def structured_fact_paths(view: dict) -> dict:
    scalars: list[str] = []
    arrays: dict[str, list[str]] = {}
    def walk(obj, prefix="", depth=0):
        if depth > 3 or not isinstance(obj, dict):
            return
        for k, v in obj.items():
            if k in ("declaration", "provenance", "log"):
                continue
            p = prefix + str(k)
            if isinstance(v, dict):
                walk(v, p + ".", depth + 1)
            elif isinstance(v, list):
                fields = [kk for kk, vv in v[0].items() if not isinstance(vv, (dict, list))] if (v and isinstance(v[0], dict)) else []
                arrays[p] = fields
            else:
                scalars.append(p)
    walk(view)
    return {"scalarFacts": scalars, "arrayFacts": arrays}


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


def primitive_catalog() -> list[str]:
    """从单一事实源 src/stage-e-genui/protocol.ts 抽取极简原语签名，减少约 60% 提示词开销。"""
    src = (REPO / "src" / "stage-e-genui" / "protocol.ts").read_text("utf-8")
    rows = []
    for line in src.splitlines():
        m = re.match(r'\s*\{\s*type:\s*"(\w+)"', line)
        if not m or "props:" not in line:
            continue
        pm = re.search(r"props:\s*\{([^}]*)\}", line)
        props = re.sub(r"\s+", "", pm.group(1)) if pm else ""
        rows.append(f"{m.group(1)}({props})")
    return rows


def compact_view(view: dict) -> dict:
    keep = ("text", "status", "statusLabel", "shape", "decisions", "pendingDecisionCount",
            "deliverable", "artifacts", "costLabel", "unknownUnits")
    out = {k: view[k] for k in keep if k in view}
    d = out.get("deliverable")
    if isinstance(d, dict) and isinstance(d.get("text"), str):
        out["deliverable"] = dict(d, text=d["text"][:240])
    return out


def normalize_proposal(proposal: dict, gid: str) -> list[dict]:
    """进入 Rust genkernel 前的确定性默认字段补全（不放松任何准入与安全校验）。"""
    notes = []
    prefix = "work/" + gid + "/"
    raw_parts = proposal.get("participants") if isinstance(proposal.get("participants"), list) else []
    norm_parts = []
    for p in raw_parts:
        if isinstance(p, str) and p.strip():
            norm_parts.append({"id": p.strip(), "form": "temporary_executor"})
            notes.append({"participant": p.strip(), "normalized": "str->obj"})
        elif isinstance(p, dict):
            q = dict(p)
            if not q.get("form"):
                q["form"] = "temporary_executor"
            norm_parts.append(q)
    proposal["participants"] = norm_parts
    units = proposal.get("units", []) if isinstance(proposal.get("units"), list) else []
    by_id = {u.get("id"): u for u in units if isinstance(u, dict) and u.get("id")}
    has_acc = False
    for u in units:
        if not isinstance(u, dict):
            continue
        run = u.get("run") if isinstance(u.get("run"), dict) else {}
        if not u.get("capability") and run.get("capabilityId"):
            u["capability"] = run["capabilityId"]
            notes.append({"unit": u.get("id"), "normalized": "capability<-run.capabilityId"})
        if run.get("kind") == "decision" and not u.get("capability"):
            u["capability"] = "host.user-decision"
        if isinstance(u.get("reviews"), list) and len(u["reviews"]) == 1 and isinstance(u["reviews"][0], str):
            u["reviews"] = u["reviews"][0]
            notes.append({"unit": u.get("id"), "normalized": "reviews[0]->str"})
        if u.get("reviews") and u.get("kind") == "review":
            u["kind"] = "independent_check"
            notes.append({"unit": u.get("id"), "normalized": "kind:review->independent_check"})
        prod = u.get("produces")
        if isinstance(prod, list):
            fixed = [x[len(prefix):] if isinstance(x, str) and x.startswith(prefix) else x for x in prod]
            if fixed != prod:
                u["produces"] = fixed
                notes.append({"unit": u.get("id"), "normalized": "produces->relative"})
        for k in ("dependsOn", "produces", "acceptance"):
            if k not in u or not isinstance(u[k], list):
                u[k] = []
        if "acceptance" in u["acceptance"]:
            has_acc = True
    if not has_acc:
        for u in units:
            if isinstance(u, dict) and u.get("produces"):
                u["acceptance"] = ["acceptance"]
                notes.append({"unit": u.get("id"), "normalized": "acceptance<-['acceptance']"})
                break
    rels = proposal.get("relations") if isinstance(proposal.get("relations"), list) else []
    rels = [r for r in rels if isinstance(r, dict) and r.get("from") and r.get("to") and r.get("kind")]
    for u in units:
        if isinstance(u, dict) and isinstance(u.get("reviews"), str):
            tgt = by_id.get(u["reviews"])
            if tgt and u.get("participant") and tgt.get("participant"):
                pair = (u["participant"], tgt["participant"], "challenges")
                if not any((r.get("from"), r.get("to"), r.get("kind")) == pair for r in rels):
                    rels.append({"from": pair[0], "to": pair[1], "kind": "challenges"})
                    notes.append({"unit": u.get("id"), "normalized": "relations+challenges"})
    proposal["relations"] = rels
    return notes


def structural_errors(proposal: dict, stations, gid: str) -> list[dict]:
    errs = []
    units = proposal.get("units") if isinstance(proposal.get("units"), list) else []
    parts = {p.get("id") for p in proposal.get("participants", []) if isinstance(p, dict)}
    for pid in sorted(p for p in parts if p in SEATS):
        errs.append({"code": "temporary_participant_uses_formal_seat", "detail": "临时参与者 id %s 不得冒用正式席位名，请改为业务角色名（如 analyst/tester/reviewer）" % pid})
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
    owners: dict[str, str] = {}
    for u in units:
        if not isinstance(u, dict):
            continue
        who = str(u.get("participant") or "")
        for o in (u.get("run") or {}).get("outputs") or []:
            if isinstance(o, str) and o in owners and owners[o] != who:
                errs.append({"code": "participant_outputs_overlap", "detail": "参与者 %s 与 %s 不能写出同一路径 %s，请为复核/其他参与者使用独立输出文件" % (owners[o], who, o)})
            elif isinstance(o, str):
                owners[o] = who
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
            if len(stations) > 1 and any(o.rstrip("/") == "work/" + gid for o in owns if isinstance(o, str)):
                errs.append({"code": "station_owns_directory_overlap", "detail": "工位 %s 的 owns 不能包含整个 work/%s 目录，请只列出具体文件路径" % (st.get("key"), gid)})
            st["owns"] = sorted(set(owns))
        for u in units:
            if isinstance(u, dict) and u.get("participant") not in keys:
                errs.append({"code": "participant_without_station", "detail": "参与者 %s 没有对应工位" % u.get("participant")})
    return errs
