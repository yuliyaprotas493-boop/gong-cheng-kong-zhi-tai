#!/usr/bin/env python3
"""org_bindings_reconcile.py — organization bindings 与席位绑定真相源对账（尚书 2026-12-19）。

为什么：organization.json 14 席 bindings 全空、sansheng boundSeatCount=0、
bot-quota 投影全 unbound，而 seat-bindings.json 真相源 verified 13/14
（glm/minimax/antigravity 共享池真测）。三处口径不对账，读者分不清
「真没绑定」与「绑定在真相源、org route 未登记」。

口径（不编数）：
  - organization bindings 是 ACP route 登记：每条须 sourceId/platform/model/
    minEffort/maxEffort，且 model-sources.json 的 source 须有受支持 adapter
    （model_resources.ADAPTERS）+ model effortOrder。真相源核实了
    connector/账号通道（glm/minimax=API密钥壳、antigravity=账号订阅、
    muse-host=本体）；minimax(mcode)/antigravity(agy) 已有 ACP
    session/new 证据与 adapter 入表，但登记仍差 discover 逐模型档位、
    真回复授权、minimax 同池证实与操作者确认拟登记名——证据未齐前为凑
    boundSeatCount 编造 sourceId/platform/model 即虚报，且会让
    goal_planner/run_bound 误以为有可执行 route。故 org bindings 维持
    空登记，逐席分类明标原因，不升级、不冒充。
  - 本程序把对账结果落 backend/data/org-bindings-reconcile.json（运行态），
    供 bot_quota 投影与 sansheng resources 读真相源口径
    （truthVerifiedSeatCount 与 org boundSeatCount 分开计数）。
  - 若将来 org bindings 真登记：本程序校验每条 route 的
    source 存在/platform 一致/model 已授权/effort 界合法
    （resource_config.binding_problem），且 source.quotaProvider
    与真相源通道不一致即点名 discrepancy，check exit 1。
  - muse 未核实（无真测回执）单独明标，不与已核实席混报。

用法：
  python3 scripts/org_bindings_reconcile.py write   # 生成对账投影
  python3 scripts/org_bindings_reconcile.py check   # 只对账点名不写
  python3 scripts/org_bindings_reconcile.py --selftest
退出码：0 无 discrepancy / 1 有 discrepancy / 2 用法或数据源损坏。
"""
import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seat_bindings  # noqa: E402  真相源唯一生成实现

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backend" / "data"
SCHEMA = "org-bindings-reconcile/v1"

# 真相源通道 -> org route 登记状态分类。glm 无 ACP adapter 证据不可登记；
# minimax(mcode)/antigravity(agy) 已有 ACP session/new 证据与 adapter
# 入表，卡在登记前置（discover/真回复授权/同池证实/操作者确认名）；
# 新增通道须先核 adapter/model/effort 再改此表。
CHANNEL_ROUTE_STATE = {
    "glm": "connector_verified_no_acp_route",
    "minimax": "connector_verified_acp_evidence_pending_registration",
    "antigravity": "account_verified_acp_evidence_pending_registration",
    "muse-host": "host_native_unverified",
}
ROUTE_STATE_NOTE = {
    "connector_verified_no_acp_route":
        "真相源已核实 API密钥壳通道真测；无 ACP adapter/model/effort "
        "真证据，organization route 未登记（不编造 sourceId）",
    "connector_verified_acp_evidence_pending_registration":
        "真相源已核实 API密钥壳通道真测；mcode ACP session/new 证据成立、"
        "adapter 已入表，但同池未证、真回复未授权、拟登记名待操作者确认，"
        "organization route 未登记（不编造 sourceId）",
    "account_verified_acp_evidence_pending_registration":
        "真相源已核实账号订阅通道真测；agy ACP session/new 证据成立、"
        "adapter 已入表且同池成立，但真回复未授权、拟登记名待操作者确认，"
        "organization route 未登记（不编造 sourceId）",
    "host_native_unverified":
        "本体席无真测回执、额度不在 quota-live 真读内，未核实明标；"
        "organization route 未登记",
    "org_route_registered": "organization route 已登记且与真相源对账一致",
    "unknown_channel": "通道不在分类表，未核明标，不登记不编数",
}


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError) as e:
        return None, f"unreadable:{e}"


def reconcile(truth, org, sources):
    """truth=seat_bindings.build() 文档；org=organization.json；
    sources=model-sources.json 或 None。返回对账文档（纯函数可自测）。"""
    org_seats = (org or {}).get("seats") or {}
    source_index = {}
    if sources:
        for s in sources.get("sources") or []:
            if isinstance(s, dict) and s.get("id"):
                source_index[s["id"]] = s
    seats, discrepancies = [], []
    for seat in truth["seats"]:
        slug, org_id = seat["slug"], seat["orgSeatId"]
        bindings = (org_seats.get(org_id) or {}).get("bindings") or []
        channel = seat.get("channel")
        problems = []
        for b in bindings:
            if not isinstance(b, dict) or set(b) != {
                    "sourceId", "platform", "model", "minEffort", "maxEffort"}:
                problems.append(f"{slug} org binding 字段不全：{b!r}")
                continue
            src = source_index.get(b["sourceId"])
            if src is None:
                problems.append(
                    f"{slug} org binding sourceId={b['sourceId']} 在 "
                    "model-sources.json 无登记（疑编造或来源未登记）")
                continue
            if src.get("platform") != b["platform"]:
                problems.append(
                    f"{slug} org binding platform={b['platform']} 与 "
                    f"source platform={src.get('platform')} 不一致")
            models = {m.get("id"): m for m in src.get("models") or []
                      if isinstance(m, dict)}
            model = models.get(b["model"])
            if model is None:
                problems.append(
                    f"{slug} org binding model={b['model']} 未在 source "
                    "授权模型表内")
            else:
                order = model.get("effortOrder") or []
                if (b["minEffort"] not in order or b["maxEffort"] not in order
                        or order.index(b["minEffort"])
                        > order.index(b["maxEffort"])):
                    problems.append(
                        f"{slug} org binding effort 界 "
                        f"{b['minEffort']}..{b['maxEffort']} 不在 "
                        f"effortOrder {order} 内或逆序")
            qp = src.get("quotaProvider")
            if qp and channel and qp != channel:
                problems.append(
                    f"{slug} org route quotaProvider={qp} 与真相源通道 "
                    f"{channel} 不一致")
        if bindings and not problems:
            state = "org_route_registered"
        elif bindings:
            state = "org_route_discrepancy"
        else:
            state = CHANNEL_ROUTE_STATE.get(channel, "unknown_channel")
            if seat.get("verificationStatus") != "已核实" \
                    and state != "host_native_unverified":
                state = "unknown_channel"
        discrepancies.extend(problems)
        seats.append({
            "slug": slug, "orgSeatId": org_id, "role": seat["role"],
            "truthChannel": channel, "truthFamily": seat.get("family"),
            "channelType": seat.get("channelType"),
            "verificationStatus": seat.get("verificationStatus"),
            "verifiedAt": seat.get("verifiedAt"),
            "onboarded": seat.get("onboarded"),
            "memoryPlaceholder": seat.get("memoryPlaceholder"),
            "orgBindingCount": len(bindings),
            "routeState": state,
            "routeStateNote": ROUTE_STATE_NOTE.get(
                state, "org route 与真相源不一致，见 discrepancies"),
            "problems": problems,
        })
    summary = {
        "seatCount": len(seats),
        "truthVerifiedSeatCount": sum(
            1 for s in seats if s["verificationStatus"] == "已核实"),
        "truthUnverifiedSeatCount": sum(
            1 for s in seats if s["verificationStatus"] != "已核实"),
        "onboardedSeatCount": sum(1 for s in seats if s["onboarded"]),
        "orgBoundSeatCount": sum(1 for s in seats if s["orgBindingCount"]),
        "memoryPlaceholderSeatCount": sum(
            1 for s in seats if s["memoryPlaceholder"]),
        "discrepancyCount": len(discrepancies),
    }
    return {
        "schema": SCHEMA,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "truthFingerprint": truth.get("fingerprint"),
        "truthGeneratedAt": truth.get("generatedAt"),
        "modelSourcesPresent": bool(sources),
        "note": "boundSeatCount(org route 口径) 与 truthVerifiedSeatCount"
                "(真相源真测口径) 分开计数；org route 登记前置未齐不登记、"
                "不编造，逐席 routeState 明标原因。",
        "summary": summary, "seats": seats, "discrepancies": discrepancies,
    }


def build_doc(data_dir=DATA, seats_dir=None, skills_dir=None):
    data_dir = Path(data_dir)
    truth = seat_bindings.build(
        seats_dir or seat_bindings.DEFAULT_SEATS,
        skills_dir or seat_bindings.DEFAULT_SKILLS, data_dir)
    org, org_err = _read_json(data_dir / "organization.json")
    if org_err:
        raise ValueError(f"organization.json {org_err}")
    sources, _ = _read_json(data_dir / "model-sources.json")
    return reconcile(truth, org, sources)


def selftest():
    def seat(slug, channel, verified=True, onboarded=False, mem=True):
        return {"slug": slug, "orgSeatId": slug + ".1", "role": slug,
                "channel": channel, "family": "F", "channelType": "api_key_shell",
                "verificationStatus": "已核实" if verified else "未核实",
                "verifiedAt": "2026-12-19" if verified else None,
                "onboarded": onboarded, "memoryPlaceholder": mem}
    truth = {"fingerprint": "fp", "generatedAt": "t", "seats": [
        seat("a", "glm"), seat("b", "antigravity"),
        seat("muse", "muse-host", verified=False), seat("c", "glm"),
        seat("d", "minimax")]}
    org = {"seats": {s + ".1": {"bindings": []}
                     for s in ("a", "b", "muse", "c", "d")}}
    doc = reconcile(truth, org, None)
    assert doc["summary"]["truthVerifiedSeatCount"] == 4, doc["summary"]
    assert doc["summary"]["orgBoundSeatCount"] == 0
    assert doc["discrepancies"] == []
    states = {s["slug"]: s["routeState"] for s in doc["seats"]}
    assert states == {
        "a": "connector_verified_no_acp_route",
        "b": "account_verified_acp_evidence_pending_registration",
        "muse": "host_native_unverified",
        "c": "connector_verified_no_acp_route",
        "d": "connector_verified_acp_evidence_pending_registration"}, states
    # 编造 sourceId 必须点名
    org["seats"]["a.1"]["bindings"] = [{
        "sourceId": "fake", "platform": "GLM", "model": "glm-5.3",
        "minEffort": "low", "maxEffort": "high"}]
    doc = reconcile(truth, org, None)
    assert doc["summary"]["discrepancyCount"] == 1, doc["discrepancies"]
    assert doc["seats"][0]["routeState"] == "org_route_discrepancy"
    # 合法登记且 quotaProvider 与真相源一致 -> registered 无点名
    sources = {"version": 1, "sources": [{
        "id": "s1", "adapter": "opencode", "platform": "OpenCode",
        "quotaPool": "glm-pool", "funding": "subscription",
        "quotaProvider": "glm",
        "models": [{"id": "glm-5.3", "effortOrder": ["low", "high"],
                    "capabilities": ["text"]}]}]}
    org["seats"]["a.1"]["bindings"] = [{
        "sourceId": "s1", "platform": "OpenCode", "model": "glm-5.3",
        "minEffort": "low", "maxEffort": "high"}]
    doc = reconcile(truth, org, sources)
    assert doc["discrepancies"] == [], doc["discrepancies"]
    assert doc["seats"][0]["routeState"] == "org_route_registered"
    assert doc["summary"]["orgBoundSeatCount"] == 1
    # quotaProvider 与真相源通道不一致 -> 点名
    sources["sources"][0]["quotaProvider"] = "minimax"
    doc = reconcile(truth, org, sources)
    assert doc["summary"]["discrepancyCount"] == 1, doc["discrepancies"]
    # agy 合法登记 (adapter=agy/platform=Antigravity/quotaProvider=
    # antigravity 与真相源一致) -> registered 无点名
    sources = {"version": 1, "sources": [{
        "id": "agy-main", "adapter": "agy", "platform": "Antigravity",
        "quotaPool": "antigravity-main", "funding": "subscription",
        "quotaProvider": "antigravity",
        "models": [{"id": "gemini-4-neon",
                    "effortOrder": ["low", "medium", "high", "xhigh"],
                    "capabilities": ["text"]}]}]}
    org["seats"]["a.1"]["bindings"] = []
    org["seats"]["b.1"]["bindings"] = [{
        "sourceId": "agy-main", "platform": "Antigravity",
        "model": "gemini-4-neon", "minEffort": "low", "maxEffort": "high"}]
    doc = reconcile(truth, org, sources)
    assert doc["discrepancies"] == [], doc["discrepancies"]
    assert doc["seats"][1]["routeState"] == "org_route_registered"
    assert doc["summary"]["orgBoundSeatCount"] == 1
    print("org_bindings_reconcile selftest ok")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="org bindings 与真相源对账")
    p.add_argument("cmd", nargs="?", choices=("write", "check"))
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--data-dir", default=str(DATA))
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        p.error("须 write/check 或 --selftest")
    try:
        doc = build_doc(args.data_dir)
    except (OSError, ValueError, KeyError) as e:
        print(f"✗ 对账数据源损坏：{e}", file=sys.stderr)
        return 2
    if args.cmd == "write":
        out = Path(args.out) if args.out else \
            Path(args.data_dir) / "org-bindings-reconcile.json"
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
                       encoding="utf-8")
        tmp.replace(out)
        print(f"wrote {out}")
    print(json.dumps(doc["summary"], ensure_ascii=False))
    for s in doc["seats"]:
        print(f"{s['slug']}({s['role']}) 通道={s['truthChannel']} "
              f"核实={s['verificationStatus']} orgBindings="
              f"{s['orgBindingCount']} routeState={s['routeState']}")
    for d in doc["discrepancies"]:
        print(f"✗ discrepancy：{d}")
    return 1 if doc["discrepancies"] else 0


if __name__ == "__main__":
    sys.exit(main())
