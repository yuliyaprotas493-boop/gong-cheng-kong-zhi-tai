"""Stage E 集成 · 统一目标编译与工作区生成器。

用户自然语言目标 ──► 结构提案（proposal）──► 真实 `genkernel compile`（第 1 路 Rust 核）准入。
默认规划器是零成本、确定性的本地生成式规划器：按目标内容识别工作形态（比较/分析、工程修复、
写作创作、盘点整理、通用交付），据此生成不同的参与者、工作单元 DAG、独立审查、用户决定节点、
能力调用与 stage-e.genui/1 界面侧重；它不是固定流程模板，也不冒充模型。
外部模型适配器（adapter(goal_text, catalog) -> proposal）可注入；其输出同样必须经 genkernel 准入，
提案本身不产生任何权限。所有能力调用均为本机零费用能力；host.user-decision 表示“等待用户决定”。
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KERNEL_BIN = REPO / "backend" / "genkernel-rust" / "target" / "release" / "genkernel"
RUNTIME_BIN = REPO / "backend" / "runtime-rust" / "target" / "release" / "gen-runtime"
SCHEMA = "genkernel.workspace.v1"

# 内核能力目录（id 与第 3 路运行时能力一一对应；host.user-decision 由宿主承接，不调用运行时）
KERNEL_CAPABILITIES = [
    {"id": "fn.fs.write", "carrier": "function", "effects": ["write_worktree"], "billing": "free", "memoryMb": 8},
    {"id": "fn.fs.read", "carrier": "function", "effects": ["read_local"], "billing": "free", "memoryMb": 8},
    {"id": "fn.text.stats", "carrier": "function", "effects": ["compute", "read_local"], "billing": "free", "memoryMb": 8},
    {"id": "fn.sha256", "carrier": "function", "effects": ["compute", "read_local"], "billing": "free", "memoryMb": 8},
    {"id": "fn.fs.list", "carrier": "function", "effects": ["read_local"], "billing": "free", "memoryMb": 8},
    {"id": "cmd.python3", "carrier": "command", "effects": ["compute", "write_worktree", "read_local"], "billing": "free", "memoryMb": 128},
    {"id": "cmd.node", "carrier": "command", "effects": ["compute", "write_worktree", "read_local"], "billing": "free", "memoryMb": 160},
    {"id": "svc.python-http", "carrier": "service", "effects": ["read_local"], "billing": "free", "memoryMb": 64},
    {"id": "host.user-decision", "carrier": "function", "effects": ["compute"], "billing": "free", "memoryMb": 1},
]
AUTHORITY = {
    "authorizationRef": "stage-e-local-zero-cost",
    "allowedEffects": ["compute", "read_local", "write_worktree", "run_tests"],
    "allowPaid": False, "allowSubscription": False, "budgetMicros": 0,
    "maxParallel": 2, "memoryBudgetMb": 6144,
    "formalSeats": ["bing.1", "gong.1", "xing.1", "menxia.1", "li_ritual.1", "zhongshu.1"],
}

SHAPES = {
    "compare": ("比较", "对比", "选型", "评估", "compare", "versus", " vs "),
    "engineering": ("修复", "代码", "bug", "实现", "函数", "脚本", "程序", "测试", "fix", "implement"),
    "creative": ("写一首", "诗", "故事", "文案", "创作", "小说", "poem", "story"),
    "inventory": ("整理", "盘点", "清单", "列出", "inventory", "list"),
}


def classify(text: str) -> str:
    low = text.lower()
    for shape, words in SHAPES.items():
        if any(w in low for w in words):
            return shape
    return "deliver"


def topics_of(text: str) -> list[str]:
    """从“比较 A、B、C”一类表述中抽取被比较对象；抽不出就用通用的三种视角。"""
    m = re.search(r"(?:比较|对比|compare)\s*[:：]?\s*(.+?)(?:并|，|,|。|；|;|给出|然后|$)", text, re.I)
    if not m:
        return []
    parts = [p.strip(" 「」\"'") for p in re.split(r"、|，|,|/|和|与|及|\bvs\b|\band\b", m.group(1)) if p.strip()]
    parts = [p for p in parts if 0 < len(p) <= 40]
    return parts[:4] if len(parts) >= 2 else []


def wants_decision(text: str) -> str | None:
    if re.search(r"问我|请问|询问|由我选择|让我选", text):
        return "question"
    if re.search(r"确认|审批|批准|同意|决定|定稿|拍板|approve", text, re.I):
        return "approval"
    return None


def _slug(goal_id: str) -> str:
    return "work/" + goal_id


def _unit(uid, purpose, cap, who, deps=(), kind="work", produces=(), acceptance=(), run=None, **extra):
    u = {"id": uid, "kind": kind, "purpose": purpose, "capability": cap, "participant": who,
         "dependsOn": list(deps), "produces": list(produces), "acceptance": list(acceptance)}
    if run is not None:
        u["run"] = run
    u.update(extra)
    return u


def local_planner(text: str, goal_id: str) -> dict:
    """零成本本地生成式规划器：返回 {shape, proposal, stations, ui}。"""
    shape = classify(text)
    base = _slug(goal_id)
    quoted = json.dumps(text, ensure_ascii=False)
    units, participants, stations, relations = [], [], [], []
    maker = {"id": "执笔者", "form": "temporary_executor"}
    participants.append(maker)

    # 1) 目标登记：把用户原话原样写入工作区（真实文件，作为后续一切分析的输入）
    units.append(_unit("intake", "登记目标原文并固化为工作区输入", "fn.fs.write", maker["id"],
                       run={"capabilityId": "fn.fs.write",
                            "input": {"path": f"{base}/goal.txt", "content": text},
                            "outputs": [f"{base}/goal.txt"]}))
    prev = ["intake"]
    decision = wants_decision(text)
    topics = topics_of(text) if shape == "compare" else []

    if shape == "compare":
        topics = topics or ["方案甲", "方案乙", "方案丙"]
        analyst = {"id": "比较者", "form": "temporary_executor"}
        participants.append(analyst)
        probe_ids = []
        for i, topic in enumerate(topics):
            uid = f"probe-{i + 1}"
            probe_ids.append(uid)
            code = ("import json,sys,re,pathlib\n"
                    f"topic={json.dumps(topic, ensure_ascii=False)}\n"
                    f"goal=pathlib.Path('{base}/goal.txt').read_text('utf-8')\n"
                    "grams=[topic[j:j+2] for j in range(max(1,len(topic)-1))]\n"
                    "hits=sum(goal.count(g) for g in grams)\n"
                    f"out=pathlib.Path('{base}/probes'); out.mkdir(parents=True, exist_ok=True)\n"
                    "(out/(sys.argv[1]+'.json')).write_text(json.dumps({'topic':topic,'goalChars':len(goal),"
                    "'mentionScore':hits,'topicChars':len(topic)},ensure_ascii=False),encoding='utf-8')\n"
                    "print(json.dumps({'topic':topic,'mentionScore':hits},ensure_ascii=False))\n")
            units.append(_unit(uid, f"测量「{topic}」在目标语境中的出现与特征", "cmd.python3", analyst["id"],
                               ["intake"], kind="experiment",
                               run={"capabilityId": "cmd.python3", "input": {"args": ["-c", code, uid]},
                                    "outputs": [f"{base}/probes/{uid}.json"]}))
        prev = probe_ids
        stations.append({"key": analyst["id"], "seat": "bing.1", "actions": ["research"], "owns": [f"{base}/probes"]})
    elif shape == "engineering":
        units.append(_unit("baseline", "统计目标文本并记录基线特征", "fn.text.stats", maker["id"], ["intake"],
                           run={"capabilityId": "fn.text.stats", "input": {"path": f"{base}/goal.txt"},
                                "outputs": [f"{base}/baseline.json"], "saveOutput": f"{base}/baseline.json"}))
        code = ("import json,pathlib\n"
                f"b=json.loads(pathlib.Path('{base}/baseline.json').read_text('utf-8'))\n"
                f"goal=pathlib.Path('{base}/goal.txt').read_text('utf-8')\n"
                "checks={'goal_recorded':len(goal)>0,'baseline_has_counts':any(isinstance(v,int) for v in (b.values() if isinstance(b,dict) else []))}\n"
                f"pathlib.Path('{base}/checks.json').write_text(json.dumps(checks,ensure_ascii=False),encoding='utf-8')\n"
                "print(json.dumps(checks))\n")
        units.append(_unit("check", "对基线做确定性检查并落盘检查结果", "cmd.python3", maker["id"], ["baseline"],
                           kind="verification", run={"capabilityId": "cmd.python3", "input": {"args": ["-c", code]},
                                                     "outputs": [f"{base}/checks.json"]}))
        prev = ["check"]
    else:
        units.append(_unit("analyze", "统计目标文本的行、词、字符与字节", "fn.text.stats", maker["id"], ["intake"],
                           run={"capabilityId": "fn.text.stats", "input": {"path": f"{base}/goal.txt"},
                                "outputs": [f"{base}/analysis.json"], "saveOutput": f"{base}/analysis.json"}))
        prev = ["analyze"]

    if decision:
        dtype = decision
        prompt = ("是否同意按当前分析继续生成最终交付物？" if dtype == "approval"
                  else "最终交付物希望侧重什么？请写下你的要求。")
        units.append(_unit("decide", prompt, "host.user-decision", maker["id"], prev, kind="user_decision",
                           run={"kind": "decision", "decisionType": dtype, "prompt": prompt,
                                "outputs": [f"{base}/decision.json"]}))
        prev = ["decide"]

    deliver_name = {"compare": "比较结论.md", "engineering": "修复说明.md", "creative": "作品.md",
                    "inventory": "清单.md", "deliver": "交付说明.md"}[shape]
    synth_code = (
        "import json,pathlib,hashlib\n"
        f"base=pathlib.Path('{base}')\n"
        "goal=(base/'goal.txt').read_text('utf-8')\n"
        "lines=['# 交付物','', '## 目标原文','', goal,'']\n"
        "facts={}\n"
        "for name in ('analysis.json','baseline.json','checks.json','decision.json'):\n"
        "    p=base/name\n"
        "    if p.is_file():\n"
        "        facts[name]=json.loads(p.read_text('utf-8'))\n"
        "probes=sorted((base/'probes').glob('*.json')) if (base/'probes').is_dir() else []\n"
        "rows=[json.loads(p.read_text('utf-8')) for p in probes]\n"
        "if rows:\n"
        "    rows.sort(key=lambda r:(-r['mentionScore'], r['topicChars']))\n"
        "    lines+=['## 比较结果','']+[f\"- {r['topic']}：提及得分 {r['mentionScore']}，长度 {r['topicChars']}\" for r in rows]+['', f\"排序首位：{rows[0]['topic']}\",'']\n"
        "for name,val in facts.items():\n"
        "    lines+=[f'## {name}','', '\"\"\"json', json.dumps(val,ensure_ascii=False,indent=1), '\"\"\"','']\n"
        f"lines+=['## 生成方式','', {json.dumps('本地确定性能力在 bwrap 沙箱中执行；形态：' + shape, ensure_ascii=False)},'']\n"
        f"(base/{json.dumps(deliver_name)}).write_text('\\n'.join(lines),encoding='utf-8')\n"
        f"print(hashlib.sha256((base/{json.dumps(deliver_name)}).read_bytes()).hexdigest())\n")
    units.append(_unit("deliver", f"汇总已完成成果，生成交付物「{deliver_name}」", "cmd.python3", maker["id"], prev,
                       kind="synthesis", produces=[deliver_name], acceptance=["acceptance"],
                       run={"capabilityId": "cmd.python3", "input": {"args": ["-c", synth_code]},
                            "outputs": [f"{base}/{deliver_name}"]}))

    review = shape in ("compare", "engineering") or bool(re.search(r"审查|复核|review", text, re.I))
    if review:
        critic = {"id": "复核者", "form": "temporary_executor"}
        participants.append(critic)
        code = ("import json,pathlib,hashlib\n"
                f"base=pathlib.Path('{base}')\n"
                f"d=base/{json.dumps(deliver_name)}\n"
                "body=d.read_text('utf-8') if d.is_file() else ''\n"
                "goal=(base/'goal.txt').read_text('utf-8')\n"
                "res={'deliverableExists':d.is_file(),'nonEmpty':len(body.strip())>0,'goalQuotedVerbatim':goal.strip() in body,"
                "'sha256':hashlib.sha256(d.read_bytes()).hexdigest() if d.is_file() else None}\n"
                "res['passed']=res['deliverableExists'] and res['nonEmpty'] and res['goalQuotedVerbatim']\n"
                "(base/'review.json').write_text(json.dumps(res,ensure_ascii=False),encoding='utf-8')\n"
                "print(json.dumps(res,ensure_ascii=False))\n"
                "raise SystemExit(0 if res['passed'] else 1)\n")
        units.append(_unit("review", f"独立复核交付物「{deliver_name}」是否存在、非空且忠实引用目标", "cmd.python3",
                           critic["id"], ["deliver"], kind="independent_check", reviews="deliver",
                           run={"capabilityId": "cmd.python3", "input": {"args": ["-c", code]},
                                "outputs": [f"{base}/review.json"]}))
        relations.append({"from": critic["id"], "to": maker["id"], "kind": "challenges"})
        stations.append({"key": critic["id"], "seat": "xing.1", "actions": ["verify"], "owns": [f"{base}/review.json"],
                         "reviewOf": maker["id"]})

    maker_owns = [f"{base}/goal.txt", f"{base}/{deliver_name}", f"{base}/decision.json"]
    if shape == "engineering":
        maker_owns += [f"{base}/baseline.json", f"{base}/checks.json"]
    elif shape != "compare":
        maker_owns.append(f"{base}/analysis.json")
    stations.insert(0, {"key": maker["id"], "seat": "li_ritual.1" if shape == "creative" else "gong.1",
                        "actions": ["document"] if shape == "creative" else ["build"], "owns": maker_owns})
    proposal = {"participants": participants, "units": units, "relations": relations,
                "rationale": f"按目标内容识别为「{shape}」形态，生成 {len(units)} 个单元、{len(participants)} 个参与者"}
    ui = {"shape": shape, "emphasis": {"compare": "probes", "engineering": "checks"}.get(shape, "deliverable")}
    return {"shape": shape, "proposal": proposal, "stations": stations, "ui": ui, "deliverable": f"{base}/{deliver_name}"}


def kernel_request(goal_id: str, text: str, generation: int, proposal: dict, prior: dict | None = None) -> dict:
    req = {"schema": SCHEMA,
           "goal": {"goalId": goal_id, "intentGeneration": generation, "objective": text[:2000],
                    "acceptance": "交付物真实落盘、内容忠实于目标原文，并在要求时经过独立复核",
                    "deliverables": [u["produces"][0] for u in proposal["units"] if u.get("produces")],
                    "independentReview": any(u.get("reviews") for u in proposal["units"])},
           "authority": dict(AUTHORITY), "capabilities": KERNEL_CAPABILITIES, "proposal": proposal}
    if prior is not None:
        req["prior"] = prior
    return req


def run_kernel(command: str, payload: dict) -> tuple[int, dict]:
    p = subprocess.run([str(KERNEL_BIN), command, "--stdin"], input=json.dumps(payload, ensure_ascii=False),
                       capture_output=True, text=True, timeout=60)
    try:
        return p.returncode, json.loads(p.stdout)
    except json.JSONDecodeError:
        return p.returncode or 2, {"verdict": "malformed", "error": (p.stderr or p.stdout)[:500]}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
