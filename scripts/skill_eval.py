#!/usr/bin/env python3
"""逐技能基线回归评测（确定性、零模型）。

为技能转正式提供 eval_no_regression 证据：试用活 accepted 不等于
评测不退步（刑部封驳口径）。本程序只评测与吸收基线，不改技能账本、
不做 transition。

  run             重放 skills.jsonl 取现行状态，逐技能跑通用检查 +
                  语义用例，与基线对比：
                  new_failures（基线 pass 现 fail，含通用检查）/
                  deleted_cases / changed_cases / new_cases /
                  hash_drift / skills_without_cases / invalid_cases
                  任一非空 exit 1；无基线明标 no_baseline 且 exit 1，
                  不假绿。基线 fail 现仍 fail 记 known_failures
                  （吸收时已显式列明，不重复拦截，与 learning_loop
                  eval baseline 口径一致）。
  absorb-baseline 吸收当前结果为新基线。须 --reviewer-seat 且与被
                  吸收技能 owner 不同席、且与该技能全部用例
                  author_seat 不同席（自写自审程序拒绝；席位归一
                  复用 learning_loop，别名/部门组同席亦拒，author
                  无法规范化亦拒）；全量吸收逐项校验，冲突项拒绝
                  并点名、其余照常吸收（exit 1 明示部分吸收），可用
                  --skills 子集分两次吸收（如 xingbu 吸收其余、
                  menxia 吸收 xingbu-audit）。吸收含已知失败/被删/
                  变更/新增用例/hash 漂移时须显式明标
                  --acknowledge-known-failures（审查认明标），无明标
                  该项拒绝且不写基线；有明标逐项写入基线 absorbed_*
                  + acknowledged_known_failures 并打印，不静默。
                  通用检查失败或零语义用例的技能拒绝吸收（基线不能
                  把坏文件/空集洗成证据）。
  migrate-fingerprint
                  给无 fingerprint 或旧 payload（只盖 {schema,
                  skills}）的存量基线迁移指纹（不改 skills 吸收
                  内容/吸收人/updated_at，迁移前后 skills 内容
                  sha256 对账打印）。须 --reviewer-seat 他席审查
                  （规范化后不得与基线任一 absorbed_by 同席，部门
                  组冲突同 absorb 口径；全基线迁移不逐技能 owner/
                  author 判——22 项 owner 覆盖全部席位组，逐项判
                  无席可迁，owner/author 自审由 absorb 端逐项把
                  关）+ --reason，迁移审计（审查席/理由/时间/迁移
                  前 skills sha256/旧指纹）落盘 fingerprint_
                  migrations 并被新指纹覆盖；无审查席/同席/已有
                  指纹与新旧 payload 均不符一律拒绝洗白，已有新
                  指纹相符明标无需迁移。
  selftest        隔离临时目录内自检（新失败/删/改/hash 漂移/
                  自审与自写自审拒绝/已知失败无明标拒绝/非路径依赖/
                  基线手改指纹拦截/删指纹迁移审查/dependencies
                  冒充探针/无基线不假绿/not_contains），
                  不碰生产。

加固口径（加速学习9，刑部复审残余四项）：
  - known_failures 在 run 表格/JSON（all_green=false）/逐技能报告
    醒目明标，不得当全绿或「不退步」原词引用；known 不重复拦截
    exit（吸收时已明标确认），呈现层防假绿。
  - dependencies 条目分三类：可判定路径（查存在）/明示「无外部
    依赖」（跳过）/不可判定 → 通用检查 dependencies_exist 直接
    FAIL 点名，不静默跳过。明示须整条锚定「无外部依赖」或
    「无外部依赖（说明）」且说明不含「依赖」字样（否定句/嵌套/
    括号藏真依赖/尾随文本一律不可判定）；路径须整条为「路径」
    或「路径（说明）」形态（无空白、尾随非括号文本 FAIL），
    平凡路径（/、./、../、家目录、仓库根及其祖先、深度不足）
    FAIL，相对路径按仓库根解析不按 cwd；dependencies 缺失/空
    列表/非列表 FAIL。取舍：裸技能名即使恰为已登记技能也不算
    可判定，依赖须写真实路径或明示无外部依赖，宁可误伤改账
    本、不放杜撰依赖（合法格式谎称无依赖的语义真伪非本检查
    能判，明标边界）。
  - 基线顶层 fingerprint = sha256(规范化 JSON)，payload 盖除
    fingerprint 自身外全部顶层字段（含 updated_at、审计与新增
    字段，手改任一顶层字段均检出）。run/absorb 加载校验，缺失/
    不符 fail-closed 点名拒绝（exit 2），不按无基线假绿。指纹
    无密钥，属防误改/防随手改的证据机制非密码学防伪。
  - run/报告点名自写自审风险（基线 absorbed_by 与用例 author
    同席）：absorb 端已程序拒绝，存量风险只点名不单独改 exit，
    供审查处置，与 known 口径不混淆。

用例 schema（每行 JSON）：{id, skill, check_type:
file_contains|file_not_contains, patterns:[...], scenario,
source_event, expected, author_seat}。target 为账本 manifest 的
source 路径。用例指纹 = id/skill/check_type/patterns/scenario/
source_event/expected/author_seat 规范化 JSON 的 sha256。

基线 backend/data/learning/skill_eval_baseline.json：逐技能
content_hash（文件实算）/ ledger_content_hash / 用例指纹 /
逐用例 pass / 通用检查 pass / 吸收人·时间·理由 / absorbed_*。
逐技能报告落 backend/data/learning/skill-eval/<skill>.md。

退出码：0 通过；1 回归拦截/无基线/部分吸收拒绝；2 用法错误。
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:  # 席位归一复用 learning_loop 同一口径，不另立表
    from learning_loop import Reject as _LearningReject
    from learning_loop import seat_identity as _seat_identity
    from learning_loop import seats_conflict as _seats_conflict
    _SEAT_ERR = None
except Exception as _e:  # 读不到 fail-closed，不退回字符串比较
    _LearningReject = _seat_identity = _seats_conflict = None
    _SEAT_ERR = _e

LEARNING = ROOT / "backend" / "data" / "learning"
DEFAULT_STORE = LEARNING / "skills.jsonl"
DEFAULT_CASES = LEARNING / "skill_eval_cases.jsonl"
DEFAULT_BASELINE = LEARNING / "skill_eval_baseline.json"
DEFAULT_REPORT_DIR = LEARNING / "skill-eval"
BASELINE_SCHEMA = "skill-eval-baseline/v1"
CHECK_TYPES = ("file_contains", "file_not_contains")
CASE_FIELDS = ("id", "skill", "check_type", "patterns", "scenario",
               "source_event", "expected", "author_seat")
PLACEHOLDER_RE = re.compile(
    r"^\s*(占位|placeholder|待填充|todo)\s*$|本文件为占位|仅为占位",
    re.IGNORECASE | re.MULTILINE)


class Reject(Exception):
    """用法/口径拦截：打印理由，exit 2，不落盘。"""


def now_iso(at=None):
    if at:
        try:
            datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        except ValueError:
            raise Reject(f"--at 时间不合法：{at!r}")
        return str(at)
    return datetime.now(timezone.utc).astimezone().isoformat(
        timespec="seconds")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def case_fingerprint(case):
    canon = {k: case.get(k) for k in CASE_FIELDS}
    return sha256_bytes(json.dumps(
        canon, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8"))


def norm_seat(raw, field):
    if _seat_identity is None:
        raise Reject(f"席位归一 learning_loop 读不到（{_SEAT_ERR}），"
                     "拒绝按字符串猜席位")
    try:
        return _seat_identity(raw, field)["id"]
    except _LearningReject as e:
        raise Reject(str(e))


def seats_conflict(a_id, b_id):
    if _seats_conflict is None:
        raise Reject(f"席位归一 learning_loop 读不到（{_SEAT_ERR}），"
                     "拒绝按字符串猜席位")
    try:
        return _seats_conflict(a_id, b_id)
    except _LearningReject as e:
        raise Reject(str(e))


# ---------------------------------------------------------------- 账本重放
def replay_ledger(store):
    """重放 skills.jsonl → {name: manifest(现行 status)}；坏行点名。"""
    skills, problems = {}, []
    if not store.is_file():
        return skills, [f"技能账本不存在：{store}"]
    for lineno, line in enumerate(
            store.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError as e:
            problems.append(f"账本第{lineno}行 JSON 坏：{e}")
            continue
        name = ev.get("name")
        if ev.get("event") == "register" and isinstance(
                ev.get("manifest"), dict) and name:
            skills[name] = dict(ev["manifest"])
        elif ev.get("event") == "transition" and name in skills:
            skills[name]["status"] = ev.get("to", skills[name].get("status"))
        elif ev.get("event") == "transition":
            problems.append(f"账本第{lineno}行 transition 未登记技能 {name!r}")
        else:
            problems.append(f"账本第{lineno}行事件不认：{ev.get('event')!r}")
    return skills, problems


# ---------------------------------------------------------------- 用例
def load_cases(cases_path, skills):
    """读语义用例；返回 (by_skill, invalid[], cases_missing)。"""
    by_skill = {name: [] for name in skills}
    invalid = []
    if not cases_path.is_file():
        return by_skill, invalid, True
    seen_ids = {}
    for lineno, line in enumerate(
            cases_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as e:
            invalid.append(f"用例第{lineno}行 JSON 坏：{e}")
            continue
        if not isinstance(case, dict):
            invalid.append(f"用例第{lineno}行不是对象")
            continue
        cid = case.get("id")
        missing = [f for f in CASE_FIELDS
                   if case.get(f) in (None, "", [])]
        if missing:
            invalid.append(f"用例 {cid or f'第{lineno}行'} 缺字段 {missing}")
            continue
        if case["check_type"] not in CHECK_TYPES:
            invalid.append(f"用例 {cid} check_type 不认："
                           f"{case['check_type']!r}")
            continue
        if not isinstance(case["patterns"], list) or not all(
                isinstance(p, str) and p for p in case["patterns"]):
            invalid.append(f"用例 {cid} patterns 须为非空字符串列表")
            continue
        if case["skill"] not in skills:
            invalid.append(f"用例 {cid} skill 未登记：{case['skill']!r}")
            continue
        if cid in seen_ids:
            invalid.append(f"用例 id 重复：{cid}（第{seen_ids[cid]}行与"
                           f"第{lineno}行）")
            continue
        seen_ids[cid] = lineno
        case = dict(case)
        case["fingerprint"] = case_fingerprint(case)
        by_skill[case["skill"]].append(case)
    return by_skill, invalid, False


# ---------------------------------------------------------------- 通用检查
_NONE_DEP_RE = re.compile(r"^无外部依赖(?:（([^（）]+)）|\(([^()]+)\))?$")
_DEP_FORM_RE = re.compile(r"^([^\s（）()]+)(?:（[^（）]+）|\([^()]+\))?$")


def _classify_dep(dep):
    """dependencies 条目分类 → (kind, path|None, fail_detail|None)。

    kind: path（可判定路径，查存在）/ none_declared（明示无外部
    依赖，跳过）/ unjudgeable（通用检查 FAIL 点名，不静默跳过）。
    明示须整条锚定且括号说明不含「依赖」（否定句「并非无外部
    依赖：…」、括号藏「实际依赖…」、嵌套「无外部依赖性检查…」
    均不可判定）；路径须整条「路径」或「路径（说明）」形态，
    尾随文本/平凡路径（/、./、../、家目录、仓库根及祖先、深度
    不足）不可判定；相对路径按仓库根 ROOT 解析不按 cwd。裸技能
    名即使恰为已登记技能也不算可判定。
    """
    if not isinstance(dep, str) or not dep.strip():
        return "unjudgeable", None, "空/非字符串条目"
    s = dep.strip()
    m = _NONE_DEP_RE.match(s)
    if m:
        note = m.group(1) or m.group(2) or ""
        if "依赖" in note:
            return ("unjudgeable", None,
                    "「无外部依赖」括号说明含「依赖」，疑藏真依赖")
        return "none_declared", None, None
    if "无外部依赖" in s:
        return ("unjudgeable", None,
                "明示无外部依赖须整条锚定「无外部依赖」或"
                "「无外部依赖（说明）」，否定/嵌套/尾随文本不算明示")
    m = _DEP_FORM_RE.match(s)
    if not m:
        return ("unjudgeable", None,
                "整条形态不符「路径」或「路径（说明）」"
                "（含空白/尾随杜撰文本/括号不闭合）")
    token = m.group(1)
    if "/" not in token:
        return ("unjudgeable", None,
                "非路径字符串/杜撰技能名（无路径分隔符）")
    expanded = Path(token).expanduser()
    resolved = Path(os.path.normpath(
        expanded if expanded.is_absolute() else ROOT / expanded))
    home = Path.home()
    trivial = (
        resolved in (Path("/"), home, ROOT)
        or resolved in ROOT.parents or resolved in home.parents
        or len(resolved.parts) <= 2)
    if not expanded.is_absolute():
        segments = [p for p in expanded.parts if p not in (".", "..", "/")]
        trivial = trivial or len(segments) < 2
    if trivial:
        return ("unjudgeable", None,
                f"平凡路径 {token!r}（解析为 {resolved}，根/家目录/"
                "仓库根或深度不足，不能冒充依赖）")
    return "path", resolved, None


def generic_checks(name, manifest):
    """通用检查 → {check: {pass, detail}}；同时返回 (text, file_hash)。"""
    checks = {}
    source = str(manifest.get("source") or "")
    path = Path(source).expanduser() if source else None
    exists = bool(path and path.is_file())
    checks["source_exists"] = {
        "pass": exists,
        "detail": str(path) if exists else f"source 不存在：{source!r}"}
    text, file_hash = "", None
    if exists:
        data = path.read_bytes()
        file_hash = sha256_bytes(data)
        text = data.decode("utf-8", errors="replace")
    ledger_hash = str(manifest.get("content_hash") or "").removeprefix(
        "sha256:")
    checks["content_hash_match"] = {
        "pass": bool(file_hash) and file_hash == ledger_hash,
        "detail": (f"sha256={file_hash}" if file_hash == ledger_hash
                   else f"文件 sha256={file_hash} ≠ 账本 {ledger_hash}")}
    fm_name = None
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if m:
        nm = re.search(r"^name:\s*(.+?)\s*$", m.group(1), re.MULTILINE)
        if nm:
            fm_name = nm.group(1).strip().strip("'\"")
    checks["frontmatter_name"] = {
        "pass": fm_name == name,
        "detail": f"frontmatter name={fm_name!r}（技能名 {name!r}）"}
    dep_results, dep_ok = [], True
    deps = manifest.get("dependencies")
    if not isinstance(deps, list) or not deps:
        dep_ok = False
        dep_results.append(
            f"dependencies 缺失/为空列表/非列表（{deps!r}），"
            "不可判定：须写真实路径或明示无外部依赖，拒绝静默跳过")
        deps = []
    for dep in deps:
        kind, p, why = _classify_dep(dep)
        if kind == "none_declared":
            dep_results.append(f"{dep}（明示无外部依赖，跳过）")
        elif kind == "unjudgeable":
            dep_ok = False
            dep_results.append(
                f"{dep!r} 不可判定为路径（{why}），"
                "拒绝静默跳过：改写真实路径或明示无外部依赖")
        elif p.exists():
            dep_results.append(f"{p} 存在")
        else:
            dep_ok = False
            dep_results.append(f"{p} 不存在")
    checks["dependencies_exist"] = {
        "pass": dep_ok, "detail": "；".join(dep_results)}
    stripped = text.strip()
    checks["nonempty_nonplaceholder"] = {
        "pass": len(stripped) >= 100
        and not PLACEHOLDER_RE.search(text),
        "detail": f"字符数 {len(text)}"
                  + ("，含占位标记" if PLACEHOLDER_RE.search(text) else "")}
    return checks, text, file_hash


def run_semantic_case(case, text, source_exists):
    if not source_exists:
        return False, "目标 source 不存在"
    if case["check_type"] == "file_contains":
        missing = [p for p in case["patterns"] if p not in text]
        return (not missing, "含全部 patterns" if not missing
                else f"不含 pattern：{missing!r}")
    present = [p for p in case["patterns"] if p in text]
    return (not present, "不含全部 patterns" if not present
            else f"仍含 pattern：{present!r}")


# ---------------------------------------------------------------- 基线
def _canon_sha(obj):
    return sha256_bytes(json.dumps(
        obj, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8"))


def baseline_fingerprint(doc):
    """基线内容指纹：sha256(规范化 JSON)，盖除 fingerprint 自身
    外全部顶层字段（含 updated_at、fingerprint_migrations 审计
    与任意新增顶层字段，手改任一均检出）。"""
    return _canon_sha({k: v for k, v in doc.items()
                       if k != "fingerprint"})


def _legacy_baseline_fingerprint(doc):
    """旧 payload（只盖 {schema, skills}），仅 migrate 识别存量。"""
    return _canon_sha({"schema": doc.get("schema"),
                       "skills": doc.get("skills")})


def _load_baseline_raw(path):
    """读基线不验指纹（仅 migrate-fingerprint 用）；不存在返回 None。"""
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise Reject(f"基线文件 JSON 坏：{path}（{e}），拒绝按无基线假绿")
    if not isinstance(doc, dict) or not isinstance(doc.get("skills"), dict):
        raise Reject(f"基线文件格式不对（须对象含 skills 对象）：{path}")
    return doc


def load_baseline(path):
    """读基线并验 fingerprint：缺失/不符 fail-closed 点名，不假绿。"""
    doc = _load_baseline_raw(path)
    if doc is None:
        return None
    fp = doc.get("fingerprint")
    if not fp or not isinstance(fp, str):
        raise Reject(
            f"基线缺 fingerprint（{path}）：无法排除手改，拒绝运行；"
            "存量基线先跑 migrate-fingerprint --reviewer-seat <他席> "
            "--reason <理由> 审查迁移")
    if fp != baseline_fingerprint(doc):
        raise Reject(
            f"基线 fingerprint 不符（{path}）：内容疑被手改，拒绝运行；"
            "不许手改基线，变更须经 absorb-baseline 他席审查吸收")
    return doc


@contextmanager
def file_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def write_json_atomic(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ---------------------------------------------------------------- 评测核心
def evaluate(store, cases_path, baseline_path, only_skills=None):
    """跑全量（或子集）评测并与基线对比，返回结果 dict（不落盘）。"""
    skills, ledger_problems = replay_ledger(store)
    by_skill, invalid_cases, cases_missing = load_cases(cases_path, skills)
    baseline = load_baseline(baseline_path)
    base_skills = (baseline or {}).get("skills") or {}
    names = sorted(only_skills) if only_skills else sorted(skills)
    per_skill = {}
    agg = {k: [] for k in ("new_failures", "known_failures",
                           "deleted_cases", "changed_cases", "new_cases",
                           "hash_drift", "no_baseline",
                           "skills_without_cases", "self_review_risks")}
    for name in names:
        manifest = skills[name]
        checks, text, file_hash = generic_checks(name, manifest)
        generic_fail = [c for c, r in checks.items() if not r["pass"]]
        case_results = []
        for case in by_skill.get(name, []):
            ok, detail = run_semantic_case(
                case, text, checks["source_exists"]["pass"])
            case_results.append({
                "id": case["id"], "pass": ok, "detail": detail,
                "check_type": case["check_type"],
                "fingerprint": case["fingerprint"],
                "scenario": case.get("scenario"),
                "source_event": case.get("source_event"),
                "author_seat": case.get("author_seat")})
        failing = [r["id"] for r in case_results if not r["pass"]]
        # 用例作者席集合（规范化；无法规范化明标不猜）
        author_raw = sorted({r["author_seat"] for r in case_results
                             if r["author_seat"]})
        author_ids, author_unparseable = [], []
        for raw in author_raw:
            try:
                author_ids.append(norm_seat(
                    raw, f"{name} 用例作者席 author_seat"))
            except Reject:
                author_unparseable.append(raw)
        base = base_skills.get(name)
        entry = {
            "skill": name, "status": manifest.get("status"),
            "owner_seat": manifest.get("owner_seat"),
            "source": manifest.get("source"),
            "content_hash": file_hash,
            "ledger_content_hash": str(
                manifest.get("content_hash") or "").removeprefix("sha256:"),
            "generic": checks, "generic_failures": generic_fail,
            "cases": case_results,
            "case_count": len(case_results),
            "passed": sum(1 for r in case_results if r["pass"]),
            "failing": failing,
            "baseline": None,
            "new_failures": [], "known_failures": [],
            "deleted_cases": [], "changed_cases": [], "new_cases": [],
            "hash_drift": False, "no_baseline": base is None,
            "author_seats": author_raw,
            "author_seat_ids": sorted(set(author_ids)),
            "author_unparseable": author_unparseable,
            "self_review_risk": None,
        }
        if base is not None and base.get("absorbed_by"):
            for aid in entry["author_seat_ids"]:
                try:
                    conflict = seats_conflict(base["absorbed_by"], aid)
                except Reject:
                    conflict = False
                if conflict:
                    entry["self_review_risk"] = (
                        f"基线吸收人 {base['absorbed_by']} 与用例作者席 "
                        f"{aid} 同席（自写自审风险）")
                    agg["self_review_risks"].append(
                        f"{name}：{entry['self_review_risk']}")
                    break
        if not case_results:
            agg["skills_without_cases"].append(name)
        if base is None:
            agg["no_baseline"].append(name)
            # 无基线：现失败即拦，不假装对比过
            entry["new_failures"] = (
                [f"generic:{c}" for c in generic_fail] + list(failing))
            entry["conclusion"] = "无基线"
        else:
            entry["baseline"] = {
                "content_hash": base.get("content_hash"),
                "absorbed_by": base.get("absorbed_by"),
                "absorbed_at": base.get("absorbed_at"),
                "absorb_reason": base.get("absorb_reason"),
                "acknowledged_known_failures":
                    base.get("acknowledged_known_failures"),
                "case_fingerprint": base.get("case_fingerprint")}
            base_cases = base.get("cases") or {}
            base_generic = base.get("generic") or {}
            current_ids = {r["id"] for r in case_results}
            entry["deleted_cases"] = sorted(
                cid for cid in base_cases if cid not in current_ids)
            entry["changed_cases"] = sorted(
                r["id"] for r in case_results
                if r["id"] in base_cases
                and base_cases[r["id"]].get("fingerprint")
                != r["fingerprint"])
            entry["new_cases"] = sorted(
                cid for cid in current_ids if cid not in base_cases)
            entry["hash_drift"] = file_hash != base.get("content_hash")
            for r in case_results:
                if not r["pass"]:
                    if (base_cases.get(r["id"]) or {}).get("pass") is False \
                            and r["id"] not in entry["changed_cases"]:
                        entry["known_failures"].append(r["id"])
                    else:
                        entry["new_failures"].append(r["id"])
            for c in generic_fail:
                tag = f"generic:{c}"
                if base_generic.get(c) is False:
                    entry["known_failures"].append(tag)
                else:
                    entry["new_failures"].append(tag)
            regressed = bool(entry["new_failures"]
                             or entry["deleted_cases"]
                             or entry["changed_cases"]
                             or entry["new_cases"] or entry["hash_drift"])
            entry["conclusion"] = (
                "退步" if regressed else
                "不退步（有已知失败）" if entry["known_failures"]
                else "不退步")
        for key in ("new_failures", "known_failures", "deleted_cases",
                    "changed_cases", "new_cases"):
            agg[key].extend(f"{name}:{i}" for i in entry[key])
        if entry["hash_drift"]:
            agg["hash_drift"].append(name)
        per_skill[name] = entry
    # 基线有、账本无的技能（被删技能不许静默消失）
    deleted_skills = sorted(set(base_skills) - set(skills)) \
        if not only_skills else []
    blocked = bool(agg["new_failures"] or agg["deleted_cases"]
                   or agg["changed_cases"] or agg["new_cases"]
                   or agg["hash_drift"] or agg["no_baseline"]
                   or agg["skills_without_cases"] or invalid_cases
                   or ledger_problems or deleted_skills or cases_missing)
    return {
        "schema": "skill-eval-run/v1",
        "generated_at": now_iso(),
        "store": str(store), "cases_file": str(cases_path),
        "cases_missing": cases_missing,
        "baseline_file": str(baseline_path),
        "baseline_present": baseline is not None,
        "skill_count": len(names),
        "status_counts": {s: sum(1 for n in names
                                 if per_skill[n]["status"] == s)
                          for s in sorted({per_skill[n]["status"]
                                           for n in names})},
        "case_count": sum(per_skill[n]["case_count"] for n in names),
        "passed": sum(per_skill[n]["passed"] for n in names),
        **agg,
        "deleted_skills": deleted_skills,
        "invalid_cases": invalid_cases,
        "ledger_problems": ledger_problems,
        "baseline_fingerprint_ok": True if baseline is not None else None,
        "ok": not blocked,
        # 全绿 = 无拦截且无已知失败；有 known 时 ok 可为 True 但非全绿
        "all_green": not blocked and not agg["known_failures"],
        "skills": per_skill,
    }


def write_reports(result, report_dir):
    report_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, e in sorted(result["skills"].items()):
        base = e["baseline"] or {}
        lines = [
            f"# 逐技能基线回归评测 · {name}",
            "",
            f"- 生成时间：{result['generated_at']}",
            f"- 状态：{e['status']}；归属席：{e['owner_seat']}",
            f"- source：`{e['source']}`",
            f"- 文件 content_hash（实算 sha256）：`{e['content_hash']}`",
            f"- 账本 content_hash：`{e['ledger_content_hash']}`",
            f"- 基线 content_hash：`{base.get('content_hash') or '无基线'}`"
            + (f"（吸收人 {base.get('absorbed_by')}，"
               f"{base.get('absorbed_at')}，理由：{base.get('absorb_reason')}）"
               if base else ""),
            f"- 语义用例：{e['passed']}/{e['case_count']} 通过",
            f"- 通用检查失败：{e['generic_failures'] or '无'}",
            f"- new_failures：{e['new_failures'] or '无'}",
            f"- known_failures：{e['known_failures'] or '无'}",
            f"- deleted_cases：{e['deleted_cases'] or '无'}",
            f"- changed_cases：{e['changed_cases'] or '无'}",
            f"- new_cases：{e['new_cases'] or '无'}",
            f"- hash_drift：{'是' if e['hash_drift'] else '否'}",
            f"- 用例作者席：{e['author_seats'] or '无'}"
            + (f"（无法规范化：{e['author_unparseable']}）"
               if e["author_unparseable"] else ""),
            f"- 自写自审风险：{e['self_review_risk'] or '无'}",
            f"- 结论：**{e['conclusion']}**"
            + ("（无基线，不得作为 eval_no_regression 证据）"
               if e["no_baseline"] else ""),
        ]
        if e["known_failures"]:
            lines.append(
                f"- ⚠ **已知失败（known_failures）{e['known_failures']}**："
                "基线吸收时已明标确认，不得当全绿、不得以「不退步」"
                "原词引用为 eval_no_regression 证据")
        lines += [
            "",
            "## 通用检查",
            "",
        ]
        for check, r in e["generic"].items():
            lines.append(f"- {'PASS' if r['pass'] else 'FAIL'} {check}："
                         f"{r['detail']}")
        lines += ["", "## 语义用例", ""]
        if e["cases"]:
            for r in e["cases"]:
                lines.append(
                    f"- {'PASS' if r['pass'] else 'FAIL'} `{r['id']}`"
                    f"（{r['check_type']}，指纹 {r['fingerprint'][:12]}…，"
                    f"作者席 {r['author_seat']}，来源事件 "
                    f"{r['source_event']}）：{r['detail']}")
        else:
            lines.append("- 无语义用例（用例文件缺失或该技能未建用例，"
                         "不得转正式）")
        lines.append("")
        path = report_dir / f"{name}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        written.append(str(path))
    return written


def print_table(result):
    print(f"{'技能':28} {'状态':6} {'用例':>7} {'通用':>5}  结论")
    for name, e in sorted(result["skills"].items()):
        generic = "PASS" if not e["generic_failures"] else \
            f"FAIL{len(e['generic_failures'])}"
        print(f"{name:28} {str(e['status']):6} "
              f"{e['passed']}/{e['case_count']:<5} {generic:>5}  "
              f"{e['conclusion']}")
    print(f"汇总：技能 {result['skill_count']}（{result['status_counts']}）"
          f"，用例 {result['passed']}/{result['case_count']} 通过，"
          f"基线{'有' if result['baseline_present'] else '无(no_baseline)'}"
          f"，用例文件{'缺失' if result['cases_missing'] else '在'}，"
          f"ok={result['ok']}，all_green={result['all_green']}"
          + (f"，⚠ 已知失败 {len(result['known_failures'])} 项非全绿"
             if result["known_failures"] else ""))
    for key in ("new_failures", "known_failures", "deleted_cases",
                "changed_cases", "new_cases", "hash_drift", "no_baseline",
                "skills_without_cases", "deleted_skills",
                "invalid_cases", "ledger_problems", "self_review_risks"):
        if result[key]:
            print(f"{key}：{result[key]}")


def summary_json(result, extra=None):
    out = {k: v for k, v in result.items() if k != "skills"}
    out["per_skill"] = {
        name: {k: e[k] for k in (
            "status", "owner_seat", "content_hash", "case_count",
            "passed", "failing", "generic_failures", "new_failures",
            "known_failures", "deleted_cases", "changed_cases",
            "new_cases", "hash_drift", "no_baseline", "conclusion",
            "author_seats", "author_unparseable", "self_review_risk")}
        for name, e in sorted(result["skills"].items())}
    if extra:
        out.update(extra)
    return out


# ---------------------------------------------------------------- 命令
def _paths(args):
    return (Path(args.store).expanduser(),
            Path(args.cases).expanduser(),
            Path(args.baseline).expanduser(),
            Path(args.report_dir).expanduser())


def _parse_skills(raw, skills):
    if not raw:
        return None
    names = [s.strip() for s in raw.split(",") if s.strip()]
    unknown = [n for n in names if n not in skills]
    if unknown:
        raise Reject(f"--skills 含未登记技能：{unknown}")
    return names


def cmd_run(args):
    store, cases, baseline, report_dir = _paths(args)
    skills, _ = replay_ledger(store)
    only = _parse_skills(args.skills, skills)
    result = evaluate(store, cases, baseline, only)
    reports = [] if args.no_report else write_reports(result, report_dir)
    if args.json:
        print(json.dumps(summary_json(result, {"reports": reports}),
                         ensure_ascii=False))
    else:
        print_table(result)
        print("---JSON---")
        print(json.dumps(summary_json(result, {"reports": reports}),
                         ensure_ascii=False))
    if not result["ok"]:
        print("回归拦截/无基线：见上方 new_failures/deleted_cases/"
              "changed_cases/new_cases/hash_drift/no_baseline，"
              "不许报不退步", file=sys.stderr)
        return 1
    if result["known_failures"]:
        print(f"⚠ 非全绿：known_failures {result['known_failures']}"
              "（吸收时已明标确认，不重复拦截，但不得当全绿/"
              "「不退步」原词引用）", file=sys.stderr)
    if result["self_review_risks"]:
        print(f"⚠ 自写自审风险点名：{result['self_review_risks']}",
              file=sys.stderr)
    return 0


def cmd_absorb(args):
    if not (args.reviewer_seat or "").strip():
        raise Reject("absorb-baseline 须 --reviewer-seat <审查席>"
                     "（基线吸收须他席审查，不许自审）")
    if not (args.reason or "").strip():
        raise Reject("absorb-baseline 须 --reason <理由>"
                     "（吸收失败/删除/变更须显式列明，不静默）")
    store, cases, baseline_path, report_dir = _paths(args)
    if args.at and baseline_path.resolve() == DEFAULT_BASELINE.resolve():
        raise Reject("--at 仅限隔离演练，生产基线拒绝倒签时间")
    reviewer = norm_seat(args.reviewer_seat, "基线审查席 reviewer-seat")
    skills, ledger_problems = replay_ledger(store)
    if ledger_problems:
        raise Reject(f"账本有问题，拒绝吸收：{ledger_problems}")
    only = _parse_skills(args.skills, skills) or sorted(skills)
    at = now_iso(args.at)
    with file_lock(baseline_path):
        result = evaluate(store, cases, baseline_path, only)
        if result["invalid_cases"] or result["cases_missing"]:
            raise Reject("用例文件缺失或含无效用例，拒绝吸收："
                         f"cases_missing={result['cases_missing']} "
                         f"invalid={result['invalid_cases']}")
        baseline = load_baseline(baseline_path) or {
            "schema": BASELINE_SCHEMA, "skills": {}}
        absorbed, rejected = [], []
        for name in only:
            e = result["skills"][name]
            owner = norm_seat(e["owner_seat"], f"{name} 归属席 owner_seat")
            if seats_conflict(reviewer, owner):
                rejected.append(
                    f"{name}：审查席 {args.reviewer_seat}（{reviewer}）"
                    f"与归属席 {e['owner_seat']}（{owner}）同席，自审拒绝"
                    "（请换他席用 --skills 子集吸收）")
                continue
            if e["author_unparseable"]:
                rejected.append(
                    f"{name}：用例 author_seat 无法规范化 "
                    f"{e['author_unparseable']}，拒绝吸收"
                    "（author≠reviewer 无法核实，不猜席位）")
                continue
            author_conflict = [aid for aid in e["author_seat_ids"]
                               if seats_conflict(reviewer, aid)]
            if author_conflict:
                rejected.append(
                    f"{name}：审查席 {args.reviewer_seat}（{reviewer}）"
                    f"与用例作者席 {author_conflict} 同席，自写自审拒绝"
                    "（author≠reviewer，请换他席用 --skills 子集吸收）")
                continue
            if e["generic_failures"]:
                rejected.append(
                    f"{name}：通用检查失败 {e['generic_failures']}，"
                    "拒绝吸收（先修文件/账本，不许把坏文件洗成基线）")
                continue
            if e["case_count"] == 0:
                rejected.append(f"{name}：零语义用例，拒绝吸收空基线")
                continue
            known_parts = {
                "failures": list(e["failing"]),
                "deleted_cases": list(e["deleted_cases"]),
                "changed_cases": list(e["changed_cases"]),
                "new_cases": list(e["new_cases"]),
                "hash_drift": bool(e["hash_drift"])}
            has_known = any(known_parts.values())
            ack = bool(getattr(args, "acknowledge_known_failures", False))
            if has_known and not ack:
                rejected.append(
                    f"{name}：吸收含已知失败/差异 {known_parts}，须审查"
                    "认明标 --acknowledge-known-failures 才可吸收，"
                    "无明标拒绝且不写该项基线")
                continue
            entry = {
                "content_hash": e["content_hash"],
                "ledger_content_hash": e["ledger_content_hash"],
                "status_at_absorb": e["status"],
                "owner_seat": e["owner_seat"],
                "source": e["source"],
                "case_fingerprint": sha256_bytes(json.dumps(
                    sorted(r["fingerprint"] for r in e["cases"]),
                    separators=(",", ":")).encode()),
                "cases": {r["id"]: {"fingerprint": r["fingerprint"],
                                    "pass": r["pass"],
                                    "check_type": r["check_type"]}
                          for r in e["cases"]},
                "generic": {c: r["pass"]
                            for c, r in e["generic"].items()},
                "absorbed_by": reviewer,
                "absorbed_by_raw": args.reviewer_seat,
                "absorbed_at": at,
                "absorb_reason": args.reason.strip(),
                "absorbed_failures": list(e["failing"]),
                "absorbed_deleted_cases": list(e["deleted_cases"]),
                "absorbed_changed_cases": list(e["changed_cases"]),
                "absorbed_new_cases": list(e["new_cases"]),
                "absorbed_hash_drift": bool(e["hash_drift"]),
                "acknowledged_known_failures": bool(has_known and ack),
            }
            baseline["skills"][name] = entry
            absorbed.append(name)
            if (entry["absorbed_failures"]
                    or entry["absorbed_deleted_cases"]
                    or entry["absorbed_changed_cases"]
                    or entry["absorbed_new_cases"]
                    or entry["absorbed_hash_drift"]):
                print(f"基线吸收留痕 {name}：审查席 {reviewer} 理由"
                      f"「{args.reason.strip()}」吸收失败 "
                      f"{entry['absorbed_failures']}、被删用例 "
                      f"{entry['absorbed_deleted_cases']}、变更用例 "
                      f"{entry['absorbed_changed_cases']}、新增用例 "
                      f"{entry['absorbed_new_cases']}、hash_drift "
                      f"{entry['absorbed_hash_drift']}", file=sys.stderr)
        if absorbed:
            baseline["schema"] = BASELINE_SCHEMA
            baseline["updated_at"] = at
            baseline["fingerprint"] = baseline_fingerprint(baseline)
            write_json_atomic(baseline_path, baseline)
    # 吸收后重跑对比并刷新逐技能报告（报告须反映新基线）
    after = evaluate(store, cases, baseline_path)
    reports = [] if args.no_report else write_reports(after, report_dir)
    out = {"ok": not rejected, "absorbed": absorbed, "rejected": rejected,
           "reviewer_seat": reviewer, "baseline": str(baseline_path),
           "acknowledge_known_failures": bool(
               getattr(args, "acknowledge_known_failures", False)),
           "reports": reports,
           "post_absorb": summary_json(after)}
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print(f"吸收完成 {len(absorbed)} 项：{absorbed}")
        for r in rejected:
            print(f"拒绝吸收：{r}", file=sys.stderr)
        print_table(after)
        print("---JSON---")
        print(json.dumps(out, ensure_ascii=False))
    return 1 if rejected else 0


def cmd_migrate_fingerprint(args):
    """存量基线指纹迁移：须他席审查+理由，审计落盘被指纹覆盖。

    只许两种存量形态：无 fingerprint，或旧 payload 指纹相符
    （只盖 {schema, skills}，且顶层字段不超出 schema/skills/
    updated_at/fingerprint——多出字段疑手改拒绝）。已有新指纹
    相符明标无需迁移；与新旧 payload 均不符拒绝洗白。审查席
    规范化后不得与任一 absorbed_by（含 absorbed_by_raw）同席，
    组冲突同 absorb 口径；不改 skills/吸收人/updated_at，只追加
    fingerprint_migrations 审计并重算 fingerprint。
    """
    reviewer_raw = getattr(args, "reviewer_seat", None)
    if not (reviewer_raw or "").strip():
        raise Reject("migrate-fingerprint 须 --reviewer-seat <他席审查席>"
                     "（删指纹后任意理由迁移即洗白通道，拒绝）")
    if not (args.reason or "").strip():
        raise Reject("migrate-fingerprint 须 --reason <理由> 留痕")
    reviewer = norm_seat(reviewer_raw, "迁移审查席 reviewer-seat")
    baseline_path = Path(args.baseline).expanduser()
    with file_lock(baseline_path):
        doc = _load_baseline_raw(baseline_path)
        if doc is None:
            raise Reject(f"基线不存在，无可迁移：{baseline_path}")
        if doc.get("schema") != BASELINE_SCHEMA:
            raise Reject(f"基线 schema 不认（{doc.get('schema')!r}），"
                         "拒绝迁移")
        for name, entry in sorted((doc.get("skills") or {}).items()):
            if not isinstance(entry, dict) or not entry.get("absorbed_by"):
                raise Reject(f"{name} 基线 entry 缺 absorbed_by，"
                             "无法核审查席≠吸收人，拒绝迁移")
            for field in ("absorbed_by", "absorbed_by_raw"):
                raw = entry.get(field)
                if not raw:
                    continue
                absorbed_id = norm_seat(raw, f"{name} {field}")
                if seats_conflict(reviewer, absorbed_id):
                    raise Reject(
                        f"迁移审查席 {reviewer_raw}（{reviewer}）与 "
                        f"{name} 吸收人 {raw}（{absorbed_id}）同席，"
                        "拒绝迁移（须他席审查，组冲突同 absorb 口径）")
        skills_before = _canon_sha(doc.get("skills"))
        existing = doc.get("fingerprint")
        if existing and existing == baseline_fingerprint(doc):
            print(f"基线已有 fingerprint 且相符（全顶层字段 payload），"
                  f"无需迁移：{baseline_path}（fingerprint={existing}，"
                  f"审查席 {reviewer}）")
            return 0
        if existing:
            if existing != _legacy_baseline_fingerprint(doc):
                raise Reject(
                    f"基线已有 fingerprint 但与新旧 payload 均不符"
                    f"（{baseline_path}），疑手改，拒绝迁移洗白；"
                    "变更须经 absorb-baseline 他席审查吸收")
            extra = set(doc) - {"schema", "skills", "updated_at",
                                "fingerprint"}
            if extra:
                raise Reject(
                    f"旧 payload 基线含额外顶层字段 {sorted(extra)}，"
                    "旧指纹未覆盖疑手改，拒绝迁移洗白")
            kind = "legacy_payload"
        else:
            kind = "missing_fingerprint"
        migrations = doc.get("fingerprint_migrations") or []
        if not isinstance(migrations, list):
            raise Reject("基线 fingerprint_migrations 非列表，拒绝迁移")
        audit = {
            "reviewer_seat": reviewer,
            "reviewer_seat_raw": reviewer_raw.strip(),
            "reason": args.reason.strip(),
            "migrated_at": now_iso(),
            "migration_kind": kind,
            "previous_fingerprint": existing or None,
            "skills_sha256_before": skills_before,
        }
        doc["fingerprint_migrations"] = [*migrations, audit]
        doc["fingerprint"] = baseline_fingerprint(doc)
        write_json_atomic(baseline_path, doc)
        after = _load_baseline_raw(baseline_path)
        if _canon_sha(after.get("skills")) != skills_before \
                or after.get("fingerprint") != baseline_fingerprint(after) \
                or (after.get("fingerprint_migrations") or [None])[-1] \
                != audit:
            raise Reject("迁移后对账不一致（skills 内容/指纹/审计变化），"
                         "请人工核查基线文件")
    absorbed_by = {}
    for entry in (after.get("skills") or {}).values():
        absorbed_by[entry.get("absorbed_by")] = \
            absorbed_by.get(entry.get("absorbed_by"), 0) + 1
    print(f"迁移完成：{baseline_path} fingerprint={after['fingerprint']}"
          f"（{kind}，payload 盖除 fingerprint 外全部顶层字段）；"
          f"skills 内容 sha256 迁移前后一致 {skills_before}；"
          f"技能 {len(after.get('skills') or {})} 项，吸收人分布 "
          f"{absorbed_by}，updated_at={after.get('updated_at')} 未动；"
          f"审计落盘 fingerprint_migrations"
          f"[{len(after['fingerprint_migrations']) - 1}]"
          f"（审查席 {reviewer}，理由「{args.reason.strip()}」）")
    return 0


def cmd_selftest(_args):
    """隔离夹具自检：只用临时目录，不碰生产账本/基线/用例。"""
    checks = []

    def check(label, cond):
        checks.append((label, bool(cond)))
        print(f"{'PASS' if cond else 'FAIL'} {label}")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        skill_dir = td / "xingbu-audit"
        (skill_dir / "references").mkdir(parents=True)
        body = ("---\nname: xingbu-audit\ndescription: 夹具\n---\n\n"
                "# 夹具技能\n\n" + "独立审查封驳给改法。" * 20 + "\n")
        src = skill_dir / "SKILL.md"
        src.write_text(body, encoding="utf-8")
        manifest = {
            "name": "xingbu-audit", "version": "1.0.0", "status": "试用",
            "owner_seat": "xingbu", "source": str(src),
            "content_hash": sha256_bytes(body.encode()),
            "permissions": [], "eval_pointer": "selftest",
            "rollback_point": "selftest", "last_verified": "2026-12-19",
            "dependencies": [str(skill_dir / "references")]}
        store = td / "skills.jsonl"
        store.write_text(json.dumps(
            {"event": "register", "name": "xingbu-audit",
             "manifest": manifest}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        cases = td / "cases.jsonl"
        case_rows = [
            {"id": "c1", "skill": "xingbu-audit",
             "check_type": "file_contains", "patterns": ["封驳给改法"],
             "scenario": "s", "source_event": "selftest",
             "expected": "含", "author_seat": "libu-li"},
            {"id": "c2", "skill": "xingbu-audit",
             "check_type": "file_not_contains", "patterns": ["自审放行"],
             "scenario": "s", "source_event": "selftest",
             "expected": "不含", "author_seat": "libu-li"}]
        cases.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n"
                                 for c in case_rows), encoding="utf-8")
        baseline = td / "baseline.json"
        r = evaluate(store, cases, baseline)
        check("无基线明标 no_baseline 且不假绿",
              r["no_baseline"] == ["xingbu-audit"] and not r["ok"])
        # 自审吸收拒绝
        class A:  # 最小 args 替身
            pass
        a = A()
        a.store, a.cases, a.baseline = str(store), str(cases), str(baseline)
        a.report_dir, a.skills, a.no_report, a.json = \
            str(td / "rep"), None, True, True
        a.reason, a.at = "selftest", None
        a.acknowledge_known_failures = False
        a.reviewer_seat = "xingbu"
        import io
        from contextlib import redirect_stdout, redirect_stderr
        with redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            rc = cmd_absorb(a)
        check("吸收自审拒绝且不落基线", rc == 1 and not baseline.exists())
        a.reviewer_seat = "menxia"
        with redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            rc = cmd_absorb(a)
        r = evaluate(store, cases, baseline)
        check("他席吸收后 run 不退步", rc == 0 and r["ok"]
              and r["skills"]["xingbu-audit"]["conclusion"] == "不退步")
        # 新失败 + hash 漂移
        src.write_text(body.replace("封驳给改法", "自审放行"),
                       encoding="utf-8")
        r = evaluate(store, cases, baseline)
        check("新失败检出（含 not_contains 命中）",
              any(i.endswith(":c1") for i in r["new_failures"])
              and any(i.endswith(":c2") for i in r["new_failures"]))
        check("hash 漂移检出", r["hash_drift"] == ["xingbu-audit"])
        src.write_text(body, encoding="utf-8")
        # 删用例
        cases.write_text(json.dumps(case_rows[0], ensure_ascii=False)
                         + "\n", encoding="utf-8")
        r = evaluate(store, cases, baseline)
        check("删用例检出", r["deleted_cases"] == ["xingbu-audit:c2"])
        # 改用例
        changed = dict(case_rows[1], patterns=["别的词"])
        cases.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n"
                                 for c in [case_rows[0], changed]),
                         encoding="utf-8")
        r = evaluate(store, cases, baseline)
        check("改用例检出", r["changed_cases"] == ["xingbu-audit:c2"])
        # 已知失败吸收须明标：恢复原样后改 c1 为失败用例
        bad = dict(case_rows[0], patterns=["不存在的词"])
        cases.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n"
                                 for c in [bad, case_rows[1]]),
                         encoding="utf-8")
        fp_before = json.loads(
            baseline.read_text(encoding="utf-8"))["fingerprint"]
        a.reviewer_seat = "menxia"
        a.acknowledge_known_failures = False
        with redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            rc = cmd_absorb(a)
        check("已知失败无明标吸收拒绝且基线不变", rc == 1 and json.loads(
            baseline.read_text(encoding="utf-8"))["fingerprint"]
            == fp_before)
        a.acknowledge_known_failures = True
        with redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            rc = cmd_absorb(a)
        r = evaluate(store, cases, baseline)
        check("明标吸收后 known 醒目非全绿", rc == 0 and r["ok"]
              and not r["all_green"]
              and r["known_failures"] == ["xingbu-audit:c1"]
              and r["skills"]["xingbu-audit"]["conclusion"]
              == "不退步（有已知失败）")
        # author≠reviewer：libu-li 写用例，不得吸收（owner 为 xingbu）
        a.reviewer_seat = "libu-li"
        with redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()) as err:
            rc = cmd_absorb(a)
        check("自写自审吸收拒绝", rc == 1)
        # 非路径依赖明标失败
        manifest2 = dict(manifest, dependencies=["杜撰技能名"])
        store.write_text(json.dumps(
            {"event": "register", "name": "xingbu-audit",
             "manifest": manifest2}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        r = evaluate(store, cases, baseline)
        check("非路径依赖 generic FAIL 点名",
              not r["skills"]["xingbu-audit"]["generic"]
              ["dependencies_exist"]["pass"]
              and "不可判定为路径" in r["skills"]["xingbu-audit"]
              ["generic"]["dependencies_exist"]["detail"])
        store.write_text(json.dumps(
            {"event": "register", "name": "xingbu-audit",
             "manifest": manifest}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        # 基线手改 fingerprint 拦截 + 缺指纹迁移
        doc = json.loads(baseline.read_text(encoding="utf-8"))
        doc["skills"]["xingbu-audit"]["absorbed_by"] = "libu-li"
        baseline.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")
        try:
            evaluate(store, cases, baseline)
            tamper_blocked = False
        except Reject:
            tamper_blocked = True
        check("手改基线 fingerprint 不符拦截", tamper_blocked)
        doc["skills"]["xingbu-audit"]["absorbed_by"] = "menxia"
        del doc["fingerprint"]
        baseline.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")
        try:
            evaluate(store, cases, baseline)
            missing_blocked = False
        except Reject:
            missing_blocked = True

        class M:
            pass
        m = M()
        m.baseline, m.reason = str(baseline), "selftest 迁移"
        # 删指纹洗白探针：无审查席/与吸收人 menxia 同席均拒绝
        m.reviewer_seat = None
        try:
            cmd_migrate_fingerprint(m)
            no_reviewer_blocked = False
        except Reject:
            no_reviewer_blocked = True
        m.reviewer_seat = "menxia"
        try:
            cmd_migrate_fingerprint(m)
            same_seat_blocked = False
        except Reject:
            same_seat_blocked = True
        check("删指纹迁移无审查席/同席拒绝",
              no_reviewer_blocked and same_seat_blocked)
        m.reviewer_seat = "hubu"
        with redirect_stdout(io.StringIO()):
            rc = cmd_migrate_fingerprint(m)
        r = evaluate(store, cases, baseline)
        migrated = json.loads(baseline.read_text(encoding="utf-8"))
        audit = (migrated.get("fingerprint_migrations") or [{}])[-1]
        check("缺指纹拦截且他席 migrate 审计落盘后恢复",
              missing_blocked and rc == 0 and r["ok"]
              and r["baseline_fingerprint_ok"] is True
              and audit.get("reviewer_seat") == "hubu"
              and migrated["fingerprint"]
              == baseline_fingerprint(migrated))
        # 全顶层 payload：手改 updated_at/新增字段/审计均检出
        for mutate in (
                lambda d: d.update(updated_at="2000-01-01T00:00:00+00:00"),
                lambda d: d.update(extra_top="藏改动"),
                lambda d: d["fingerprint_migrations"][-1].update(
                    reason="改审计")):
            tampered = json.loads(json.dumps(migrated))
            mutate(tampered)
            baseline.write_text(json.dumps(tampered, ensure_ascii=False),
                                encoding="utf-8")
            try:
                evaluate(store, cases, baseline)
                blocked = False
            except Reject:
                blocked = True
            if not blocked:
                break
        check("手改 updated_at/新增顶层字段/审计指纹拦截", blocked)
        baseline.write_text(json.dumps(migrated, ensure_ascii=False),
                            encoding="utf-8")
        # dependencies 冒充探针六条+空列表全 FAIL
        probes = ["并非无外部依赖：依赖杜撰技能x",
                  "无外部依赖（实际依赖杜撰技能x）",
                  "无外部依赖性检查的杜撰技能", "/", "./",
                  "~/workspace（杜撰依赖藏括号后）",
                  "scripts/skill_eval.py 杜撰依赖", []]
        probes_ok = True
        for probe in probes:
            bad_manifest = dict(manifest, dependencies=probe
                                if isinstance(probe, list) else [probe])
            store.write_text(json.dumps(
                {"event": "register", "name": "xingbu-audit",
                 "manifest": bad_manifest}, ensure_ascii=False) + "\n",
                encoding="utf-8")
            rr = evaluate(store, cases, baseline)
            probes_ok = probes_ok and not rr["skills"]["xingbu-audit"][
                "generic"]["dependencies_exist"]["pass"]
        check("dependencies 冒充探针全 FAIL", probes_ok)
    failed = [label for label, ok in checks if not ok]
    print(f"selftest：{len(checks) - len(failed)}/{len(checks)} 通过")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--store", default=str(DEFAULT_STORE))
        p.add_argument("--cases", default=str(DEFAULT_CASES))
        p.add_argument("--baseline", default=str(DEFAULT_BASELINE))
        p.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR))
        p.add_argument("--skills", help="逗号分隔技能子集")
        p.add_argument("--no-report", action="store_true")
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("run", help="逐技能评测并与基线对比")
    common(p)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("absorb-baseline", help="他席审查吸收基线")
    common(p)
    p.add_argument("--reviewer-seat", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--acknowledge-known-failures", action="store_true",
                   help="审查认明标：吸收含已知失败/被删/变更/新增/"
                        "hash 漂移时必填，无明标该项拒绝")
    p.add_argument("--at", help="仅隔离演练（非生产基线）")
    p.set_defaults(fn=cmd_absorb)
    p = sub.add_parser("migrate-fingerprint",
                       help="存量基线审查迁移 fingerprint（不改吸收内容）")
    p.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    p.add_argument("--reviewer-seat", required=True,
                   help="他席审查席（不得与任一 absorbed_by 同席）")
    p.add_argument("--reason", required=True)
    p.set_defaults(fn=cmd_migrate_fingerprint)
    p = sub.add_parser("selftest", help="隔离夹具自检")
    p.set_defaults(fn=cmd_selftest)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Reject as e:
        print(f"拦截：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
