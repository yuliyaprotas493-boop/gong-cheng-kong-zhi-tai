"""Stage E · 单一工作语义（work semantics）：同一份模型输出同时驱动真实执行与 GenUI。

模型可以给出三种一等合法形态（不设工位数、单元数、节点数或字数定额）：
- mode="answer"：单模型直出 / 纯文字回答，宿主只把模型原文落盘为交付文件，不替它拆工位；
- mode="work"（或旧格式 {proposal}）：模型自己决定的任意执行结构（单工位、零工具纯推理、多工位/沙箱/审批均可）；
- ui：同一份输出里的界面意图——完整 stage-e.genui/1 声明、节点/节点数组，或纯文字呈现 {"present":"text"}。

确定性展开只处理语法、引用与已有事实：
- 纯文字回答 → 1 个 fn.fs.write 单元写出 answer.md（内容就是模型原文）；
- 长内容（代码/文档）落盘为 artifact 文件并以 {"$artifact": 路径} 引用，规划/状态/重规划之间不再反复整段拷贝；
- 界面意图 → 合法 stage-e.genui/1；宿主只在缺少必须可达的人工决定/核对入口时追加宿主控件区，不改模型布局。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SPILL_CHARS = 1200
ANSWER_FILE = "answer.md"


def _answer_text(doc: dict) -> str | None:
    for k in ("answer", "text", "content"):
        v = doc.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return None


def split_output(doc) -> tuple[dict | None, object, str]:
    """返回 (proposal 或 None, ui 意图或 None, mode)。不改写模型决定的组织与内容。"""
    if not isinstance(doc, dict):
        return None, None, "invalid"
    ui = doc.get("ui") if "ui" in doc else doc.get("interface")
    mode = str(doc.get("mode") or "")
    if isinstance(doc.get("proposal"), dict):
        return dict(doc["proposal"]), ui, mode or "work"
    if isinstance(doc.get("units"), list):
        prop = {k: doc[k] for k in ("participants", "units", "relations", "rationale", "stations") if k in doc}
        return prop, ui, mode or "work"
    ans = _answer_text(doc)
    if ans is not None and (mode in ("", "answer", "text") or not doc.get("units")):
        return {"mode": "answer", "answer": ans}, ui, "answer"
    return None, ui, mode or "invalid"


def answer_proposal(answer: str, gid: str) -> dict:
    """纯文字回答 → 单个交付单元。参与者只有一个，内容是模型原文，宿主不增删。"""
    rel = f"work/{gid}/{ANSWER_FILE}"
    return {"participants": [{"id": "responder", "form": "temporary_executor"}],
            "units": [{"id": "answer", "kind": "work", "purpose": "直接回答目标（单模型纯文字交付）",
                        "participant": "responder", "dependsOn": [], "produces": [ANSWER_FILE],
                        "acceptance": ["acceptance"],
                        "run": {"capabilityId": "fn.fs.write", "outputs": [rel],
                                 "input": {"path": rel, "content": answer}}}],
            "relations": [], "rationale": "模型选择直接以纯文字回答，不拆分工位"}


def _spill_one(files_root: Path, gid: str, name: str, text: str) -> dict:
    rel = f"work/{gid}/.semantics/{name}.txt"
    p = files_root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return {"$artifact": rel, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "chars": len(text)}


def spill_long_content(proposal: dict, gid: str, files_root: Path) -> list[dict]:
    """把单元里的长内容落盘为 artifact 引用；返回引用清单。短内容保持内联。"""
    refs = []
    for u in proposal.get("units") or []:
        if not isinstance(u, dict):
            continue
        inp = (u.get("run") or {}).get("input")
        if not isinstance(inp, dict):
            continue
        uid = str(u.get("id") or "unit")
        c = inp.get("content")
        if isinstance(c, str) and len(c) > SPILL_CHARS:
            inp["content"] = _spill_one(files_root, gid, uid + ".content", c)
            refs.append({"unit": uid, "field": "content", **inp["content"]})
        args = inp.get("args")
        if isinstance(args, list):
            for i, a in enumerate(args):
                if isinstance(a, str) and len(a) > SPILL_CHARS:
                    args[i] = _spill_one(files_root, gid, f"{uid}.arg{i}", a)
                    refs.append({"unit": uid, "field": f"args[{i}]", **args[i]})
    return refs


def _resolve(v, files_root: Path):
    if isinstance(v, dict) and isinstance(v.get("$artifact"), str):
        return (files_root / v["$artifact"]).read_text("utf-8")
    if isinstance(v, list):
        return [_resolve(x, files_root) for x in v]
    if isinstance(v, dict):
        return {k: _resolve(x, files_root) for k, x in v.items()}
    return v


def materialize_run(run: dict, files_root: Path) -> dict:
    """执行前把 artifact 引用还原为真实内容（只在内存副本中，落盘提案保持引用）。"""
    if not isinstance(run.get("input"), dict):
        return run
    return dict(run, input=_resolve(run["input"], files_root))


def content_refs(proposal: dict) -> list[dict]:
    out = []
    for u in proposal.get("units") or []:
        inp = ((u.get("run") or {}).get("input") or {}) if isinstance(u, dict) else {}
        vals = [("content", inp.get("content"))] + [(f"args[{i}]", a) for i, a in enumerate(inp.get("args") or [])]
        for field, v in vals:
            if isinstance(v, dict) and "$artifact" in v:
                out.append({"unit": u.get("id"), "field": field, **v})
    return out


def _text_node(text=None, bind=None) -> dict:
    if isinstance(text, str) and text.strip():
        return {"type": "Text", "props": {"text": text}}
    return {"type": "Code", "props": {"text": {"$fact": bind or "deliverable.text"}, "label": "交付内容"}}


def expand_ui(ui) -> dict | None:
    """界面意图 → stage-e.genui/1 声明骨架。只补协议外壳与根容器，不替模型决定布局或内容。"""
    if ui is None:
        return None
    base = {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model"}
    if isinstance(ui, str):
        return dict(base, root=_text_node(ui)) if ui.strip() else None
    if isinstance(ui, list):
        return dict(base, root={"type": "Stack", "props": {"gap": 2}, "children": ui})
    if not isinstance(ui, dict):
        return None
    if isinstance(ui.get("root"), (dict, list)) and ("protocol" in ui or "type" not in ui):
        d = dict(ui)
        if isinstance(d["root"], list):
            d["root"] = {"type": "Stack", "props": {"gap": 2}, "children": d["root"]}
        d.setdefault("protocol", "stage-e.genui/1")
        d.setdefault("basedOn", "server")
        d["origin"] = "model"
        return d
    if isinstance(ui.get("type"), str):
        return dict(base, root=ui)
    if isinstance(ui.get("nodes"), list):
        return dict(base, root={"type": "Stack", "props": {"gap": 2}, "children": ui["nodes"]},
                    **({"title": ui["title"]} if isinstance(ui.get("title"), str) else {}))
    if ui.get("present") in ("text", "plain", "plain_text") or "text" in ui or "bind" in ui:
        return dict(base, root=_text_node(ui.get("text"), ui.get("bind") if isinstance(ui.get("bind"), str) else None))
    return None


def host_required_controls(view: dict) -> list[dict]:
    """宿主控件区：只补当前必须可达的人工决定/核对入口（总纲：必要的用户决定始终可找到）。"""
    kids: list[dict] = []
    if view.get("unknownUnits"):
        kids.append({"type": "Repeat", "props": {"source": "unknownUnits"}, "item": [
            {"type": "TextInput", "props": {"name": "$item.answerKey", "label": "核对依据", "multiline": True}},
            {"type": "Button", "props": {"label": "核对为已完成"}, "action": {"$action": "unit.reconcile.done:$item.id"}},
            {"type": "Button", "props": {"label": "核对为失败"}, "action": {"$action": "unit.reconcile.failed:$item.id"}}]})
    if view.get("pendingDecisionCount"):
        kids.append({"type": "Repeat", "props": {"source": "decisions"}, "item": [
            {"type": "Stack", "props": {"gap": 1}, "when": {"fact": "$item.pending", "truthy": True}, "children": [
                {"type": "Text", "props": {"text": {"$fact": "$item.prompt"}, "tone": "strong"}},
                {"type": "Row", "props": {"gap": 2}, "when": {"fact": "$item.approval", "truthy": True}, "children": [
                    {"type": "Button", "props": {"label": "同意", "tone": "primary"},
                     "action": {"$action": "decision.approve:$item.id"}},
                    {"type": "Button", "props": {"label": "拒绝", "tone": "secondary"},
                     "action": {"$action": "decision.reject:$item.id"}}]},
                {"type": "Stack", "props": {"gap": 1}, "when": {"fact": "$item.question", "truthy": True}, "children": [
                    {"type": "TextInput", "props": {"name": "$item.answerKey", "label": "你的回复", "multiline": True}},
                    {"type": "Button", "props": {"label": "提交回复", "tone": "primary"},
                     "action": {"$action": "decision.answer:$item.id"}}]}]}]}) 
    return kids


def attach_host_controls(decl: dict, view: dict, missing: list[str]) -> dict:
    if not missing:
        return decl
    extra = host_required_controls(view)
    if not extra:
        return decl
    d = json.loads(json.dumps(decl, ensure_ascii=False))
    root = d.get("root")
    section = {"type": "Section", "props": {"title": "需要你决定", "tone": "attention"}, "children": extra}
    if isinstance(root, dict) and root.get("type") in ("Stack", "Section") and isinstance(root.get("children"), list):
        root["children"] = [section] + root["children"]
    else:
        d["root"] = {"type": "Stack", "props": {"gap": 2}, "children": [section, root]}
    return d


def normalize_repeat_item_refs(decl):
    """无歧义语法归一化：Repeat 的 item 模板内，把指向条目字段的引用归一为 {"$fact": "$item.字段"}。
    处理两类写法：相对字段名（不以 $ 开头、首段不是已知顶层事实名），以及 "<该 Repeat 的 source>[].字段"。
    不改变模型选择的结构与内容。"""
    top = ("status", "statusLabel", "deliverable", "kernel", "runtime", "artifacts", "decisions", "organization",
           "continuity", "cost", "costLabel", "text", "task_passed", "taskVerdict", "taskVerdictLabel",
           "integrity_passed", "unknownUnits", "pendingDecisionCount", "id", "goalId", "shape", "authority", "repairs")
    fixed = []

    def rel(f):
        return isinstance(f, str) and not f.startswith("$") and f.split(".")[0].split("[")[0] not in top

    def item_ref(f, source):
        if not isinstance(f, str):
            return None
        if source and f.startswith(source + "[]."):
            return "$item." + f[len(source) + 3:]
        if rel(f):
            return "$item." + f
        return None

    def walk(node, source):
        if isinstance(node, list):
            return [walk(x, source) for x in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for k, v in node.items():
            if source is not None and isinstance(v, dict) and isinstance(v.get("$fact"), str):
                nv = item_ref(v["$fact"], source)
                if nv:
                    fixed.append(v["$fact"])
                    v = dict(v, **{"$fact": nv})
                out[k] = v
            elif k == "item" and node.get("type") == "Repeat":
                src = (node.get("props") or {}).get("source")
                out[k] = walk(v, src if isinstance(src, str) else "")
            else:
                out[k] = walk(v, source)
        w = out.get("when")
        if source is not None and isinstance(w, dict):
            nv = item_ref(w.get("fact"), source)
            if nv:
                fixed.append(w["fact"])
                out["when"] = dict(w, fact=nv)
        return out
    return walk(decl, None), fixed


FILE_BLOCK_OPEN = "<<<FILE "
FILE_BLOCK_CLOSE = ">>>FILE"


def parse_model_output(text: str, extract_json):
    """解析模型输出：纯 JSON，或「JSON 结构 + 原文文件块」。

    文件块格式：单独一行 <<<FILE 名称 ，随后是未经转义的原文，再单独一行 >>>FILE 。
    JSON 中任意字符串位置可用 {"$block": "名称"} 引用该原文。只做语法替换，不改写模型的内容、组织或界面。
    返回 (doc 或 None, 说明列表)。
    """
    text = text or ""
    if FILE_BLOCK_OPEN not in text:
        return extract_json(text), []
    blocks: dict[str, str] = {}
    rest: list[str] = []
    lines = text.split(chr(10))
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith(FILE_BLOCK_OPEN):
            name = line.strip()[len(FILE_BLOCK_OPEN):].strip().rstrip(">").strip()
            body: list[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() != FILE_BLOCK_CLOSE:
                body.append(lines[i])
                i += 1
            blocks[name] = chr(10).join(body)
        else:
            rest.append(line)
        i += 1
    doc = extract_json(chr(10).join(rest))
    notes = [{"fileBlocks": sorted(blocks)}]
    missing: list[str] = []

    def sub(v):
        if isinstance(v, list):
            return [sub(x) for x in v]
        if isinstance(v, dict):
            if set(v) == {"$block"} and isinstance(v["$block"], str):
                if v["$block"] in blocks:
                    return blocks[v["$block"]]
                missing.append(v["$block"])
                return v
            return {k: sub(x) for k, x in v.items()}
        return v
    doc = sub(doc)
    if missing:
        notes.append({"missingFileBlocks": missing})
        return None, notes
    return doc, notes
