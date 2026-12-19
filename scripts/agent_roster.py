#!/usr/bin/env python3
"""agent_roster.py — 外部 Agent 名册恢复生成器（指南落地3，2026-12-19）

背景：backend/data/agent-roster.json 缺失，gate-dispatch 检查7
「外部Agent名册未接通」只按内置禁区拦、登记核验不算通过。
本程序从真相源可复现生成名册，不手编人头：

  真相源1 backend/data/seat-bindings.json（scripts/seat_bindings.py
          generate 生成，运行态不入仓）：14 席 slug/orgSeatId/role/
          channel/claimedProvider/family/verificationStatus/
          bindingVerified/onboarded/status/channelType。先复算
          bindings_fingerprint（与生成端共用唯一实现），缺失/不符
          疑手改即 fail-closed 不写文件。
  真相源2 backend/data/organization.json：orgSeatId -> role/
          displayName/bindings，逐席与真相源1 对账（role 一致、
          席位集合恰 14），不一致 fail-closed。
  别名表  scripts/gate-dispatch.py 的 SEAT_NAME_TO_SLUGS（ast 解析
          字面量提取，不复制一份防漂移）；提取不到 fail-closed。

生成口径（schema console-agent-roster/v1，与 gate-dispatch 样例同形）：
  - 14 席正式名逐席一条（双席部门用「工部一席/工部二席」等具名，
    泛称「工部」另作 generic-alias 条目，seat=null、slugs 列双席、
    models 取双席并集，明标 ambiguous，不冒充单席）。
  - gate 实际用名（SEAT_NAME_TO_SLUGS 全部键）+ organization
    displayName + slug 本身，逐名一条 alias，指向对应席位；
    同名只出一条（正式名优先）。
  - kind：muse 席 native（Muse 本体）；其余 external，依据
    claimedProvider≠muse-host 且 channelType 为
    api_key_shell/account_subscription（真相源字段）。kind 只表
    通道形态，不表已验：verificationStatus/bindingVerified/
    onboarded/status 原样透传，未核实/未上岗明标不升级。
  - models：真相源只有 provider/channel 与 family，无具体模型名。
    models[].model 填 claimedProvider 标识并明标
    modelKind=provider标识（非具体模型名）、modelName=null、
    modelNameStatus=缺失明标；family 原样透传，不编造模型名。
    muse 席 models=[]（与 gate 样例同口径）。
  - 指纹：fingerprint=sha256(规范化 JSON，剔 generatedAt/updated/
    fingerprint 自身)，--check 复算并与真相源重生成逐字段对账
    （剔生成时刻），手改/漂移/真相源已变未重生成一律 exit 1 点名。

推云口径：生成文件 backend/data/agent-roster.json 属运行态，
.gitignore `backend/data/*` 不入仓、不推云端（与 seat-bindings
同口径）；入仓的是本生成器，拉取者在本地跑 generate 恢复名册。

自动重生成（指南落地12，2026-12-19；刑部审 conditional 必改
返工同日）：regenerate() 为唯一入口，seat_bindings.py generate
成功后与 bot_quota 保鲜链（真相源重生成及新鲜轮）共用；每次
全量 build_roster 对账（58 条成本可忽略），skipped 须「现有
内容复算指纹 == 名册自带 fingerprint 字段 == 新构建指纹」三者
相等，不信任自带字段：手改内容、org/gate 单独变更、伪造重算
指纹回填均 regenerated 原子写修复。返回 status=regenerated/
skipped/failed + ok，失败 fail-closed 明标、旧名册不被半成品
覆盖（先全量构建校验再原子写）；flock 单写者防两触发源并发
写，模块级标志防递归（名册重生成不反触发真相源）。开关
AGENT_ROSTER_AUTO_REGEN 默认开，=0 关自动并明标 ok=false
降级（手动 generate 不受开关影响）。

用法：
  python3 scripts/agent_roster.py generate   # 生成（默认）
  python3 scripts/agent_roster.py --check    # 对账校验，不写文件
  python3 scripts/agent_roster.py --selftest # 隔离夹具自测
退出码：0 成功 / 1 校验或真相源问题（fail-closed）/ 2 用法错误。
"""
import argparse
import ast
import fcntl
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
from seat_bindings import bindings_fingerprint  # noqa: E402 指纹唯一实现

DEFAULT_BINDINGS = REPO / "backend" / "data" / "seat-bindings.json"
DEFAULT_ORG = REPO / "backend" / "data" / "organization.json"
DEFAULT_OUT = REPO / "backend" / "data" / "agent-roster.json"
DEFAULT_GATE = HERE / "gate-dispatch.py"

# 14 席编制（slug 顺序与 gate-dispatch ALL_SLUGS 同口径；正式名双席具名）
SEAT_ORDER = ["muse", "taizi", "zhongshu-1", "zhongshu-2", "menxia",
              "shangshu", "libu-li", "hubu", "libu-li2", "bingbu-1",
              "bingbu-2", "xingbu", "gongbu-1", "gongbu-2"]
FORMAL_NAME = {
    "muse": "Muse", "taizi": "太子",
    "zhongshu-1": "中书一席", "zhongshu-2": "中书二席",
    "menxia": "门下", "shangshu": "尚书", "libu-li": "吏部",
    "hubu": "户部", "libu-li2": "礼部",
    "bingbu-1": "兵部一席", "bingbu-2": "兵部二席",
    "xingbu": "刑部", "gongbu-1": "工部一席", "gongbu-2": "工部二席",
}
EXTERNAL_CHANNEL_TYPES = {"api_key_shell", "account_subscription"}


class RosterError(ValueError):
    pass


def load_json(path, label):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RosterError(f"{label}缺失：{path}（真相源不在，不编造名册）")
    except (OSError, ValueError) as e:
        raise RosterError(f"{label}读不到/损坏：{path}（{type(e).__name__}）")


def extract_seat_name_map(gate_path):
    """ast 提取 gate-dispatch SEAT_NAME_TO_SLUGS 字面量；提取不到拒绝。"""
    try:
        tree = ast.parse(Path(gate_path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as e:
        raise RosterError(f"gate-dispatch 读不到/解析失败：{gate_path}（{e}）")
    hits = [node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name)
                    and t.id == "SEAT_NAME_TO_SLUGS"
                    for t in node.targets)]
    if len(hits) != 1:
        raise RosterError(
            f"{gate_path} SEAT_NAME_TO_SLUGS 定义 {len(hits)} 处"
            "（须恰 1 处字面量），拒绝生成")
    try:
        value = ast.literal_eval(hits[0].value)
    except (ValueError, SyntaxError) as e:
        raise RosterError(f"SEAT_NAME_TO_SLUGS 非字面量提取失败：{e}")
    if not isinstance(value, dict) or not value:
        raise RosterError("SEAT_NAME_TO_SLUGS 提取为空/非 dict，拒绝生成")
    for k, v in value.items():
        if not isinstance(k, str) or not isinstance(v, list) or not v \
                or not all(isinstance(s, str) for s in v):
            raise RosterError(f"SEAT_NAME_TO_SLUGS「{k}」非 str->[slug] 形态，拒绝生成")
    return value


def validate_sources(bindings, org):
    """真相源对账；任一问题抛 RosterError（fail-closed 不写文件）。"""
    if bindings.get("schema") != "seat-bindings/v1":
        raise RosterError(f"seat-bindings schema={bindings.get('schema')!r}"
                          " ≠ seat-bindings/v1，拒绝生成")
    fp = bindings.get("fingerprint")
    if not fp or bindings_fingerprint(bindings) != fp:
        raise RosterError("seat-bindings 指纹缺失/复算不符（疑手改），"
                          "拒绝生成；先跑 seat_bindings.py generate 重生成真相源")
    seats = bindings.get("seats")
    if not isinstance(seats, list):
        raise RosterError("seat-bindings seats 非数组，拒绝生成")
    by_slug = {}
    for s in seats:
        slug = s.get("slug")
        if slug in by_slug:
            raise RosterError(f"seat-bindings slug 重复：{slug}")
        by_slug[slug] = s
    if sorted(by_slug) != sorted(SEAT_ORDER):
        raise RosterError(
            f"seat-bindings 席位集合与 14 席编制不符："
            f"缺 {sorted(set(SEAT_ORDER) - set(by_slug))}、"
            f"多 {sorted(set(by_slug) - set(SEAT_ORDER))}，拒绝生成")
    org_seats = org.get("seats")
    if not isinstance(org_seats, dict):
        raise RosterError("organization.json seats 非对象，拒绝生成")
    for slug in SEAT_ORDER:
        s = by_slug[slug]
        org_id = s.get("orgSeatId")
        o = org_seats.get(org_id)
        if o is None:
            raise RosterError(f"{slug} orgSeatId={org_id!r} 在 "
                              "organization.json 无此席，拒绝生成")
        if o.get("role") != s.get("role"):
            raise RosterError(
                f"{slug} role 不一致：seat-bindings={s.get('role')!r} "
                f"organization={o.get('role')!r}，拒绝生成")
        if slug == "muse":
            if s.get("claimedProvider") != "muse-host":
                raise RosterError(
                    f"muse 席 claimedProvider={s.get('claimedProvider')!r}"
                    " ≠ muse-host，kind 口径不明，拒绝生成")
        else:
            if s.get("claimedProvider") in (None, "", "muse-host"):
                raise RosterError(
                    f"{slug} claimedProvider={s.get('claimedProvider')!r}，"
                    "external 依据不足，拒绝生成")
            if s.get("channelType") not in EXTERNAL_CHANNEL_TYPES:
                raise RosterError(
                    f"{slug} channelType={s.get('channelType')!r} 不在 "
                    f"{sorted(EXTERNAL_CHANNEL_TYPES)}，external 依据不足，拒绝生成")
            if not s.get("family"):
                raise RosterError(f"{slug} family 缺失，拒绝编造家族生成")
    return by_slug


def seat_models(seat):
    if seat["slug"] == "muse":
        return []
    return [{
        "model": seat["claimedProvider"],
        "family": seat["family"],
        "modelKind": "provider标识（非具体模型名）",
        "modelName": None,
        "modelNameStatus": "缺失明标：真相源只有 provider/channel 与 family，"
                           "无具体模型名，不编造",
    }]


def seat_entry(name, name_kind, seats):
    """一条 agents[]：seats 为 1 席（正式名/具名别名）或 2 席（泛称）。"""
    kinds = {"native" if s["slug"] == "muse" else "external" for s in seats}
    if len(kinds) != 1:
        raise RosterError(f"名册条目「{name}」跨 kind {sorted(kinds)}，拒绝生成")
    models, seen = [], set()
    for s in seats:
        for m in seat_models(s):
            key = (m["model"], m["family"])
            if key not in seen:
                seen.add(key)
                models.append(m)
    entry = {
        "name": name,
        "kind": kinds.pop(),
        "seat": seats[0]["orgSeatId"] if len(seats) == 1 else None,
        "models": models,
        "nameKind": name_kind,
        "slugs": [s["slug"] for s in seats],
        "orgSeatIds": [s["orgSeatId"] for s in seats],
        "roles": sorted({s["role"] for s in seats}),
    }
    if len(seats) > 1:
        entry["ambiguous"] = True
        entry["note"] = ("泛称对应双席，seat=null 不冒充单席；models 为双席并集，"
                         "派活写具名（一席/二席）才精确到席")
    # 核实状态逐席原样透传：kind=external 只表通道形态，不表已验/上岗
    entry["verification"] = [{
        "slug": s["slug"],
        "claimedProvider": s.get("claimedProvider"),
        "channel": s.get("channel"),
        "channelType": s.get("channelType"),
        "family": s.get("family"),
        "verificationStatus": s.get("verificationStatus"),
        "bindingVerified": s.get("bindingVerified"),
        "onboarded": s.get("onboarded"),
        "status": s.get("status"),
    } for s in seats]
    return entry


def build_roster(bindings, org, name_map, now=None):
    by_slug = validate_sources(bindings, org)
    for name, slugs in name_map.items():
        bad = [s for s in slugs if s not in by_slug]
        if bad:
            raise RosterError(f"SEAT_NAME_TO_SLUGS「{name}」指向未知 slug {bad}，拒绝生成")
    now = now or datetime.now(timezone.utc)
    agents, used = [], set()

    def add(name, name_kind, slugs):
        if name in used:
            return
        used.add(name)
        agents.append(seat_entry(name, name_kind, [by_slug[s] for s in slugs]))

    for slug in SEAT_ORDER:  # 14 席正式名优先
        add(FORMAL_NAME[slug], "formal", [slug])
    for name, slugs in name_map.items():  # gate 实际用名（含泛称/具名别名）
        add(name, "generic-alias" if len(slugs) > 1 else "alias", slugs)
    for slug in SEAT_ORDER:  # organization displayName + slug 本身
        display = org["seats"][by_slug[slug]["orgSeatId"]].get("displayName")
        if display:
            add(str(display), "alias", [slug])
        add(slug, "slug", [slug])

    doc = {
        "schema": "console-agent-roster/v1",
        "updated": now.date().isoformat(),
        "generatedAt": now.isoformat(),
        "generatedBy": "scripts/agent_roster.py generate（勿手改，手改 --check 点名）",
        "note": ("真相源 seat-bindings.json+organization.json 生成；"
                 "kind=external 只表外部通道形态，未核实/未上岗见各条 "
                 "verification 明标不升级；models[].model 为 provider 标识"
                 "非具体模型名（真相源无模型名，缺失明标不编造）；"
                 "本文件 backend/data/* 运行态不入仓不推云端，"
                 "入仓的是生成器，本地重跑 generate 恢复。"),
        "sources": {
            "seatBindings": {
                "schema": bindings.get("schema"),
                "generatedAt": bindings.get("generatedAt"),
                "fingerprint": bindings.get("fingerprint"),
                "summary": bindings.get("summary"),
            },
            "organization": {
                "version": org.get("version"),
                "seatCount": len(org.get("seats", {})),
            },
            "seatNameMap": "scripts/gate-dispatch.py SEAT_NAME_TO_SLUGS（ast 提取）",
        },
        "seatCount": len(SEAT_ORDER),
        "agents": agents,
    }
    doc["fingerprint"] = roster_fingerprint(doc)
    return doc


def roster_fingerprint(doc):
    payload = json.dumps(
        {k: v for k, v in doc.items()
         if k not in ("generatedAt", "updated", "fingerprint")},
        ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def check_roster(doc, bindings, org, name_map):
    """对账：指纹复算 + 与真相源重生成逐字段比（剔生成时刻）。返回问题列表。"""
    problems = []
    if doc.get("schema") != "console-agent-roster/v1":
        problems.append(f"schema={doc.get('schema')!r} ≠ console-agent-roster/v1")
    if doc.get("fingerprint") != roster_fingerprint(doc):
        problems.append("名册指纹缺失/复算不符（疑手改）")
    try:
        expected = build_roster(bindings, org, name_map)
    except RosterError as e:
        return problems + [f"真相源重生成失败：{e}"]
    strip = ("generatedAt", "updated", "fingerprint")
    got = {k: v for k, v in doc.items() if k not in strip}
    want = {k: v for k, v in expected.items() if k not in strip}
    if got != want:
        got_names = [a.get("name") for a in doc.get("agents", [])
                     if isinstance(a, dict)]
        want_names = [a["name"] for a in expected["agents"]]
        if got_names != want_names:
            problems.append(
                f"agents 名单与真相源重生成不符：缺 "
                f"{[n for n in want_names if n not in got_names]}、多 "
                f"{[n for n in got_names if n not in want_names]}")
        else:
            for a, b in zip(doc.get("agents", []), expected["agents"]):
                if a != b:
                    problems.append(
                        f"条目「{b['name']}」与真相源不符（kind/models/"
                        f"verification 漂移），重跑 generate")
                    break
            else:
                problems.append("名册顶层字段与真相源重生成不符，重跑 generate")
    return problems


def atomic_write(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


AUTO_ENV = "AGENT_ROSTER_AUTO_REGEN"  # 默认开；=0 关自动并明标降级
_REGEN_ACTIVE = False  # 防递归：名册重生成不反触发真相源/自身


def _verified_count(doc):
    return sum(1 for a in doc.get("agents", []) if isinstance(a, dict)
               and a.get("nameKind") == "formal"
               and (a.get("verification") or [{}])[0].get(
                   "verificationStatus") == "已核实")


def regenerate(bindings_path=DEFAULT_BINDINGS, org_path=DEFAULT_ORG,
               gate_path=DEFAULT_GATE, out_path=DEFAULT_OUT, *,
               bindings_doc=None, force=False, auto=True):
    """名册自动重生成唯一入口（指南落地12）。

    返回 dict：status=regenerated（已写）/skipped（内容未变不写，
    或开关关明标）/failed（构建/写失败，旧名册原样保留），ok 表
    上层可否报成功（开关关 skipped 时 ok=False 降级明标不造绿；
    内容未变 skipped 时 ok=True 并带指纹可观测）。每次全量
    build_roster 对账，force 仅保留兼容、不再决定是否对账（刑部
    审必改：原快速路只核名册指纹自洽+真相源指纹、全量路只比
    自带字段，手改内容/org 单独变更/伪造回填指纹均被 skipped
    放行报绿）。skipped 须三指纹相等：roster_fingerprint(existing)
    复算 == existing["fingerprint"] 字段 == 新构建 doc 指纹；
    任一不等（手改/漂移/缺失/损坏/半更新）即原子写修复。
    flock 单写者串行两触发源；本函数不调用真相源生成，无递归。
    """
    global _REGEN_ACTIVE
    out = Path(out_path)
    base = {"out": str(out)}
    if auto and os.environ.get(AUTO_ENV, "").strip() == "0":
        return {**base, "status": "skipped", "ok": False,
                "reason": f"{AUTO_ENV}=0 已关名册自动重生成"
                          "（降级明标，名册可能与真相源漂移）"}
    if _REGEN_ACTIVE:
        return {**base, "status": "failed", "ok": False,
                "error": "名册重生成递归触发被拦（防递归）"}
    _REGEN_ACTIVE = True
    lock_f = None
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        lock_f = open(out.parent / ".agent-roster.lock", "a+")
        fcntl.flock(lock_f, fcntl.LOCK_EX)  # 单写者：手动/保鲜链串行
        bindings = bindings_doc if bindings_doc is not None else load_json(
            bindings_path, "seat-bindings 真相源")
        existing, existing_err = None, None
        try:
            existing = load_json(out, "agent-roster 名册")
        except RosterError as e:
            existing_err = str(e)
        org = load_json(org_path, "organization 真相源")
        name_map = extract_seat_name_map(gate_path)
        doc = build_roster(bindings, org, name_map)  # 先全量校验，后写
        # skipped 三指纹相等才成立：现有内容复算 == 自带字段 ==
        # 新构建。只比自带字段会放行手改（字段未动）；只核自洽会
        # 放行伪造回填与 org/gate 单独变更（刑部审 P2/P4/P5）。
        if isinstance(existing, dict) \
                and roster_fingerprint(existing) \
                == existing.get("fingerprint") == doc["fingerprint"]:
            return {**base, "status": "skipped", "ok": True,
                    "reason": "全量对账三指纹一致（现有内容复算=字段"
                              "=新构建），内容未变不写",
                    "fingerprint": doc["fingerprint"],
                    "truthFingerprint": bindings.get("fingerprint"),
                    "agents": len(doc["agents"]),
                    "verified": _verified_count(doc)}
        atomic_write(out, doc)
        return {**base, "status": "regenerated", "ok": True,
                "reason": existing_err or "名册与真相源/org/gate 对账"
                          "不一致（手改/漂移/伪造回填），已修复",
                "fingerprint": doc["fingerprint"],
                "truthFingerprint": bindings.get("fingerprint"),
                "agents": len(doc["agents"]),
                "verified": _verified_count(doc)}
    except (RosterError, OSError, ValueError, TypeError, KeyError) as e:
        return {**base, "status": "failed", "ok": False,
                "error": f"{type(e).__name__}: {e}（旧名册未覆盖）"}
    finally:
        _REGEN_ACTIVE = False
        if lock_f is not None:
            lock_f.close()


def _fixture():
    seats, org_seats = [], {}
    org_ids = {"muse": "muse.1", "taizi": "prince.1",
               "zhongshu-1": "zhongshu.1", "zhongshu-2": "zhongshu.2",
               "menxia": "menxia.1", "shangshu": "shangshu.1",
               "libu-li": "li_personnel.1", "hubu": "hu.1",
               "libu-li2": "li_ritual.1", "bingbu-1": "bing.1",
               "bingbu-2": "bing.2", "xingbu": "xing.1",
               "gongbu-1": "gong.1", "gongbu-2": "gong.2"}
    roles = {"muse": "Muse", "taizi": "太子", "zhongshu-1": "中书",
             "zhongshu-2": "中书", "menxia": "门下", "shangshu": "尚书",
             "libu-li": "吏部", "hubu": "户部", "libu-li2": "礼部",
             "bingbu-1": "兵部", "bingbu-2": "兵部", "xingbu": "刑部",
             "gongbu-1": "工部", "gongbu-2": "工部"}
    for slug in SEAT_ORDER:
        muse = slug == "muse"
        seats.append({
            "slug": slug, "orgSeatId": org_ids[slug], "role": roles[slug],
            "claimedProvider": "muse-host" if muse else "minimax",
            "channel": "muse-host" if muse else "minimax",
            "channelType": None if muse else "api_key_shell",
            "family": "Muse 本体" if muse else "MiniMax",
            "verificationStatus": "未核实", "bindingVerified": False,
            "onboarded": False, "status": "候选未上岗"})
        org_seats[org_ids[slug]] = {
            "id": org_ids[slug], "role": roles[slug],
            "displayName": f"{roles[slug]}·{org_ids[slug].rsplit('.', 1)[1]}",
            "bindings": []}
    bindings = {"schema": "seat-bindings/v1",
                "generatedAt": "1970-01-01T00:00:00+00:00",
                "seats": seats, "summary": {"seatCount": 14}}
    bindings["fingerprint"] = bindings_fingerprint(bindings)
    return bindings, {"version": 1, "seats": org_seats}


def selftest():
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        print(f"[自测] {name}: {'PASS' if cond else 'FAIL'}{extra}")
        ok = ok and bool(cond)

    def refused(fn):
        try:
            fn()
        except RosterError as e:
            return str(e)
        return ""

    bindings, org = _fixture()
    name_map = extract_seat_name_map(DEFAULT_GATE)
    doc = build_roster(bindings, org, name_map)
    by_name = {a["name"]: a for a in doc["agents"]}
    check("14席正式名齐全", all(FORMAL_NAME[s] in by_name for s in SEAT_ORDER)
          and doc["seatCount"] == 14)
    check("gate实际用名全覆盖", all(n in by_name for n in name_map))
    check("同名只出一条", len(by_name) == len(doc["agents"]))
    check("muse=native且models空", by_name["Muse"]["kind"] == "native"
          and by_name["Muse"]["models"] == [])
    check("其余external且未核实明标不升级",
          all(by_name[FORMAL_NAME[s]]["kind"] == "external"
              and by_name[FORMAL_NAME[s]]["verification"][0]
              ["verificationStatus"] == "未核实"
              and by_name[FORMAL_NAME[s]]["verification"][0]
              ["onboarded"] is False
              for s in SEAT_ORDER if s != "muse"))
    check("models只写provider标识+family不编模型名",
          by_name["工部一席"]["models"][0]["model"] == "minimax"
          and by_name["工部一席"]["models"][0]["family"] == "MiniMax"
          and by_name["工部一席"]["models"][0]["modelName"] is None)
    check("泛称工部双席并集不冒充单席",
          by_name["工部"]["seat"] is None
          and by_name["工部"]["slugs"] == ["gongbu-1", "gongbu-2"]
          and by_name["工部"].get("ambiguous") is True)
    check("指纹复算一致", doc["fingerprint"] == roster_fingerprint(doc))
    check("check对账干净", check_roster(doc, bindings, org, name_map) == [])
    tampered = json.loads(json.dumps(doc, ensure_ascii=False))
    tampered["agents"][0]["kind"] = "external"
    check("check抓手改kind", bool(check_roster(tampered, bindings, org, name_map)))
    drift = json.loads(json.dumps(bindings, ensure_ascii=False))
    drift["seats"][1]["claimedProvider"] = "glm"
    drift["seats"][1]["channel"] = "glm"
    drift["seats"][1]["family"] = "GLM"
    drift["fingerprint"] = bindings_fingerprint(drift)
    check("check抓真相源已变未重生成",
          bool(check_roster(doc, drift, org, name_map)))
    bad_fp = json.loads(json.dumps(bindings, ensure_ascii=False))
    bad_fp["seats"][1]["family"] = "GLM"  # 手改不重算指纹
    check("真相源指纹不符fail-closed",
          "指纹" in refused(lambda: build_roster(bad_fp, org, name_map)))
    missing = json.loads(json.dumps(bindings, ensure_ascii=False))
    missing["seats"] = missing["seats"][:-1]
    missing["fingerprint"] = bindings_fingerprint(missing)
    check("缺席fail-closed",
          "14" in refused(lambda: build_roster(missing, org, name_map)))
    bad_org = json.loads(json.dumps(org, ensure_ascii=False))
    bad_org["seats"]["gong.1"]["role"] = "兵部"
    check("org role不一致fail-closed",
          "不一致" in refused(lambda: build_roster(bindings, bad_org, name_map)))
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "agent-roster.json"
        atomic_write(p, doc)
        reread = json.loads(p.read_text(encoding="utf-8"))
        check("落盘回读对账干净",
              check_roster(reread, bindings, org, name_map) == [])
    # ---- 自动重生成（指南落地12）：跟随/跳过/失败不覆盖/开关/防递归
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        bp, op, rp = td / "seat-bindings.json", td / "organization.json", \
            td / "agent-roster.json"
        bp.write_text(json.dumps(bindings, ensure_ascii=False), encoding="utf-8")
        op.write_text(json.dumps(org, ensure_ascii=False), encoding="utf-8")
        r1 = regenerate(bp, op, DEFAULT_GATE, rp, force=True)
        check("自动重生成首次regenerated",
              r1["status"] == "regenerated" and r1["ok"] and rp.exists(), str(r1))
        before = rp.read_bytes()
        r2 = regenerate(bp, op, DEFAULT_GATE, rp, force=True)
        check("内容未变skipped不写且可观测",
              r2["status"] == "skipped" and r2["ok"]
              and r2["fingerprint"] == r1["fingerprint"]
              and rp.read_bytes() == before, str(r2))
        r2b = regenerate(bp, op, DEFAULT_GATE, rp)  # 新鲜轮全量对账
        check("新鲜轮全量对账一致skipped",
              r2b["status"] == "skipped" and r2b["ok"]
              and rp.read_bytes() == before, str(r2b))
        bp.write_text(json.dumps(drift, ensure_ascii=False), encoding="utf-8")
        r3 = regenerate(bp, op, DEFAULT_GATE, rp)  # 半更新/漂移下轮自修复
        followed = json.loads(rp.read_text(encoding="utf-8"))
        check("真相源变更名册自动跟上",
              r3["status"] == "regenerated" and r3["ok"]
              and check_roster(followed, drift, org, name_map) == []
              and {a["name"]: a for a in followed["agents"]}["太子"]
              ["models"][0]["model"] == "glm", str(r3))
        # ---- 刑部审必改三例：skipped 不信任自带指纹字段
        # ①手改内容不动 fingerprint 字段（force 路）→ regenerated 修复
        tamper = json.loads(rp.read_text(encoding="utf-8"))
        {a["name"]: a for a in tamper["agents"]}["Muse"]["kind"] = "external"
        rp.write_text(json.dumps(tamper, ensure_ascii=False), encoding="utf-8")
        r8 = regenerate(bp, op, DEFAULT_GATE, rp, force=True)
        healed = json.loads(rp.read_text(encoding="utf-8"))
        check("手改内容不动指纹字段regenerated修复",
              r8["status"] == "regenerated" and r8["ok"]
              and {a["name"]: a for a in healed["agents"]}["Muse"]["kind"]
              == "native"
              and check_roster(healed, drift, org, name_map) == [], str(r8))
        # ②org displayName 单独变更（真相源未变，新鲜轮）→ 新名入册
        org2 = json.loads(json.dumps(org, ensure_ascii=False))
        org2["seats"]["gong.1"]["displayName"] = "工部·新名"
        op.write_text(json.dumps(org2, ensure_ascii=False), encoding="utf-8")
        r9 = regenerate(bp, op, DEFAULT_GATE, rp)
        renamed = json.loads(rp.read_text(encoding="utf-8"))
        op.write_text(json.dumps(org, ensure_ascii=False), encoding="utf-8")
        r9b = regenerate(bp, op, DEFAULT_GATE, rp)  # 恢复原 org 跟回
        check("org displayName单独变更新鲜轮regenerated新名入册",
              r9["status"] == "regenerated" and r9["ok"]
              and "工部·新名" in {a["name"] for a in renamed["agents"]}
              and check_roster(renamed, drift, org2, name_map) == []
              and r9b["status"] == "regenerated", f"{r9} {r9b}")
        # ③手改+重算 fingerprint 回填（自洽伪造，新鲜轮）→ 伪造清除
        forged = json.loads(rp.read_text(encoding="utf-8"))
        {a["name"]: a for a in forged["agents"]}["太子"]["models"][0][
            "model"] = "forged-provider"
        forged["fingerprint"] = roster_fingerprint(forged)
        rp.write_text(json.dumps(forged, ensure_ascii=False), encoding="utf-8")
        r10 = regenerate(bp, op, DEFAULT_GATE, rp)
        cleaned = json.loads(rp.read_text(encoding="utf-8"))
        check("手改伪造回填指纹regenerated清除",
              r10["status"] == "regenerated" and r10["ok"]
              and {a["name"]: a for a in cleaned["agents"]}["太子"]
              ["models"][0]["model"] == "glm"
              and check_roster(cleaned, drift, org, name_map) == [], str(r10))
        good = rp.read_bytes()
        bp.write_text(json.dumps(bad_fp, ensure_ascii=False), encoding="utf-8")
        r4 = regenerate(bp, op, DEFAULT_GATE, rp, force=True)
        check("真相源坏failed且旧名册不变",
              r4["status"] == "failed" and not r4["ok"] and "error" in r4
              and rp.read_bytes() == good, str(r4))
        bp.write_text(json.dumps(drift, ensure_ascii=False), encoding="utf-8")
        os.environ[AUTO_ENV] = "0"
        try:
            r5 = regenerate(bp, op, DEFAULT_GATE, rp, force=True)
            r6 = regenerate(bp, op, DEFAULT_GATE, rp, force=True, auto=False)
        finally:
            os.environ.pop(AUTO_ENV, None)
        check("开关关skipped明标ok=false/手动不受开关影响",
              r5["status"] == "skipped" and not r5["ok"]
              and AUTO_ENV in r5["reason"] and r6["ok"]
              and rp.read_bytes() == good, f"{r5} {r6}")
        globals()["_REGEN_ACTIVE"] = True
        try:
            r7 = regenerate(bp, op, DEFAULT_GATE, rp, force=True)
        finally:
            globals()["_REGEN_ACTIVE"] = False
        check("递归触发failed被拦且旧名册不变",
              r7["status"] == "failed" and not r7["ok"]
              and rp.read_bytes() == good, str(r7))
    print(f"结论：{'全过' if ok else '有 FAIL'}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="外部 Agent 名册生成/对账")
    ap.add_argument("command", nargs="?", default="generate",
                    choices=["generate"])
    ap.add_argument("--check", action="store_true", help="只对账不写文件")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--bindings", default=str(DEFAULT_BINDINGS))
    ap.add_argument("--org", default=str(DEFAULT_ORG))
    ap.add_argument("--gate", default=str(DEFAULT_GATE))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    try:
        bindings = load_json(args.bindings, "seat-bindings 真相源")
        org = load_json(args.org, "organization 真相源")
        name_map = extract_seat_name_map(args.gate)
        if args.check:
            doc = load_json(args.out, "agent-roster 名册")
            problems = check_roster(doc, bindings, org, name_map)
            if problems:
                for p in problems:
                    print(f"  ✗ {p}")
                print("结论：名册对账不通过（重跑 generate 恢复）")
                return 1
            print(f"✓ 名册对账通过：{args.out} 14席正式名+"
                  f"{len(doc['agents']) - 14}别名，指纹 {doc['fingerprint'][:12]}…，"
                  f"真相源指纹 {bindings['fingerprint'][:12]}…")
            return 0
    except RosterError as e:
        print(f"✗ {e}")
        return 1
    # 手动 generate 与自动链共用 regenerate 唯一入口（不受自动开关影响）
    r = regenerate(args.bindings, args.org, args.gate, args.out,
                   bindings_doc=bindings, force=True, auto=False)
    if not r["ok"]:
        print(f"✗ 名册生成失败（{r['status']}）：{r.get('error', r.get('reason'))}")
        return 1
    print(f"✓ 名册{r['status']}：{args.out}（{r['agents']} 条：14席正式名+"
          f"{r['agents'] - 14}别名；正式名中已核实 {r['verified']}/14，"
          f"未核实明标不升级；指纹 {r['fingerprint'][:12]}…；"
          f"{r['reason']}；运行态不入仓不推云端）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
