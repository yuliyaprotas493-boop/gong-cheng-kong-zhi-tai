"""execution_loop_quota.py — execution_loop.py 第七刀抽出的家族/额度预检簇（外审修复14）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_quota.py 先锁定现行为）：quota-live 真读剩
余额度提取、席位绑定真相源/quota-live 事实提取、绑定一致性判定、
家族/额度预检判定与入口、worker_ids_of，及常量 QUOTA_MAX_AGE_SEC 与
DEFAULT_QUOTA_LIVE（REPO 按本文件位置推导与原模块同口径，路径相等
已验）。依赖 execution_loop_helpers 的 fmt_time/now_dt/parse_time、
execution_loop_reserve_scan 的 _family_key/_norm_family/_norm_provider、
seat_bindings 的 PROVIDER_FAMILY/bindings_fingerprint 与 stdlib。
execution_loop import re-export 全部 15 名（13 簇名+2 常量），原入口与
外部 import 路径不变（relay_loop 读 family_quota_precheck、
succession_probe 读 el.worker_ids_of、idle_refill_shadow 读
el.DEFAULT_QUOTA_LIVE、原文件 _BINDING_SEAT_ALIASES 与
QUOTA_MAX_AGE_SEC 内部引用均经 re-export 同一对象）。本模块不反向
import execution_loop，无循环导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响本模块
内部互调（函数 __globals__ 指向本模块；全仓 grep 零此类打桩/赋值点，
同前六刀口径）；日后打桩须打本模块路径并断言补丁生效。
_BINDING_SEAT_ALIASES 为可变 dict，re-export 与原模块共享同一对象，
任一方原地修改全局可见；重绑 execution_loop._BINDING_SEAT_ALIASES
不会同步本模块。
"""
import json
from pathlib import Path

from execution_loop_helpers import fmt_time, now_dt, parse_time
from execution_loop_reserve_scan import _family_key, _norm_family, _norm_provider
from seat_bindings import PROVIDER_FAMILY, bindings_fingerprint

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_QUOTA_LIVE = REPO / "backend" / "data" / "quota-live.json"
QUOTA_MAX_AGE_SEC = 26 * 3600  # 额度白天/夜晚各刷新一次；超 26h 按未知不装新鲜


# ---------------------------------------------------------------- 家族/额度预检


def _quota_remain(entry):
    """从 quota-live provider 条目提取真读剩余额度；(数值或None, 说明)。
    只认文件里真有的数：lanes remain_*_pct / raw limits remaining /
    remaining 类字段。任一真读为 0 即耗尽；无可读数返回 None（未知不编）。"""
    vals = []
    lanes = entry.get("lanes")
    if isinstance(lanes, list):
        for lane in lanes:
            if isinstance(lane, dict):
                for k in ("remain_week_pct", "remain_5h_pct", "remain_pct"):
                    v = lane.get(k)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        vals.append(v)
    raw = entry.get("raw")
    data = raw.get("data") if isinstance(raw, dict) else None
    limits = data.get("limits") if isinstance(data, dict) else None
    if isinstance(limits, list):
        for lim in limits:
            if isinstance(lim, dict):
                v = lim.get("remaining")
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.append(v)
    for k in ("remaining", "remain_pct", "remaining_pct", "balance"):
        v = entry.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(v)
    if not vals:
        return None, "quota-live 无可读剩余额度数"
    return min(vals), f"真读剩余最小值 {min(vals)}"



_BINDING_SEAT_ALIASES = {
    "工部一席": "gongbu-1", "工部二席": "gongbu-2",
    "中书一席": "zhongshu-1", "中书二席": "zhongshu-2",
    "兵部一席": "bingbu-1", "兵部二席": "bingbu-2",
    "吏部": "libu-li", "礼部": "libu-li2",
}


def _raw_str_or_none(v):
    return v if isinstance(v, str) and v else None


def _age_fact(age_sec):
    """年龄秒事实化：正数向上取整、负数向下取整，使 >上限/<-300 边界
    与原浮点判定同侧（Python 纯判定与 Rust 同吃整数事实）。"""
    import math
    return math.ceil(age_sec) if age_sec > 0 else math.floor(age_sec)


def _bindings_facts(seat_bindings, now):
    """席位绑定真相源事实提取（副作用只读文件）：状态/指纹状态/生成
    年龄/席位最小字段。指纹复算与生成端共用 bindings_fingerprint
    （防漂移，留 Python）；判定在 _seat_binding_decide 与 Rust
    prepare::binding_codes 单判定。返回 (facts, meta)，meta 供
    detail/报错文案（路径/指纹/时刻），不送子进程。"""
    spath = Path(seat_bindings).expanduser()
    meta = {"source": str(seat_bindings), "fingerprint": None,
            "generatedAt": None, "age_sec": None, "error_type": None}
    facts = {"state": "ok", "fingerprintState": None,
             "generatedAgeSec": None, "seats": []}
    try:
        doc = json.loads(spath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        facts["state"] = "missing"
        return facts, meta
    except (OSError, ValueError) as e:
        facts["state"] = "unreadable"
        meta["error_type"] = type(e).__name__
        return facts, meta
    seats = doc.get("seats") if isinstance(doc, dict) else None
    if not isinstance(seats, list) or not seats:
        facts["state"] = "bad_structure"
        return facts, meta
    fp = doc.get("fingerprint")
    meta["fingerprint"] = fp if isinstance(fp, str) else None
    if not isinstance(fp, str) or not fp.strip():
        facts["fingerprintState"] = "missing"
    elif fp != bindings_fingerprint(doc):
        facts["fingerprintState"] = "mismatch"
    else:
        facts["fingerprintState"] = "ok"
    gen = parse_time(doc.get("generatedAt"))
    if gen is not None:
        age = ((now or now_dt()) - gen).total_seconds()
        facts["generatedAgeSec"] = _age_fact(age)
        meta["generatedAt"] = fmt_time(gen)
        meta["age_sec"] = round(age)
    for seat in seats:
        if not isinstance(seat, dict):
            continue
        verified_at = seat.get("verifiedAt")
        verified_at_ok = bool(str(verified_at or "").strip()) \
            and parse_time(verified_at) is not None
        facts["seats"].append({
            "slug": _raw_str_or_none(seat.get("slug")),
            "role": _raw_str_or_none(seat.get("role")),
            "family": seat.get("family") if isinstance(
                seat.get("family"), str) else "",
            "channel": _raw_str_or_none(seat.get("channel")),
            "claimedProvider": _raw_str_or_none(
                seat.get("claimedProvider")),
            "verificationStatus": _raw_str_or_none(
                seat.get("verificationStatus")),
            "bindingVerified": seat.get("bindingVerified") is True,
            "verifiedAtOk": verified_at_ok,
            "_verifiedAt": verified_at if verified_at_ok else None,
            "_bindingVerifiedRaw": seat.get("bindingVerified"),
        })
    return facts, meta


def _seat_binding_decide(owner, reviewer, och, rch, ofam_raw, rfam_raw,
                         facts, meta):
    """绑定真相源一致性 Python 原判定（与 Rust prepare::binding_codes
    同口径同顺序；生产单判定在 Rust）：返回 ([(机器码, 原因)], detail)。拦：真相源缺失/损坏/
    过期、指纹缺失或复算不符、family 字段与通道推导家族不一致、
    席位解析不到、绑定缺失、入账通道/家族与真相源不一致、负责与
    审查家族冲突。核实状态只认三字段自洽，不自洽按未核实明标
    不升级；逐席未核实只在 detail 明标，不冒充已验、也不单独拦。"""
    coded, detail = [], {"source": meta["source"], "seats": {},
                         "unverified": [], "inconsistent": []}
    state = facts["state"]
    if state == "missing":
        return [("bindings_missing",
                 f"绑定缺失：席位绑定真相源不存在（{meta['source']}），"
                 "先跑 seat_bindings.py generate 生成，不凭入账自报放行")], detail
    if state == "unreadable":
        return [("bindings_unreadable",
                 "绑定缺失：席位绑定真相源不可读/不可解析"
                 f"（{meta['error_type'] or '未知错误'}），不凭入账自报放行")], detail
    if state == "bad_structure":
        return [("bindings_bad_structure",
                 "绑定缺失：席位绑定真相源结构不对（缺 seats 列表），"
                 "不凭入账自报放行")], detail
    detail["fingerprint"] = meta["fingerprint"]
    if facts["fingerprintState"] == "missing":
        coded.append(("fingerprint_missing",
                      "绑定真相源指纹缺失：fingerprint 缺失/为空，"
                      "疑手改或删指纹绕检出；重跑 seat_bindings.py "
                      "generate 后再派，不凭入账自报放行"))
    elif facts["fingerprintState"] == "mismatch":
        coded.append(("fingerprint_mismatch",
                      "绑定真相源指纹不符：复算指纹与文件内 fingerprint "
                      "不一致，疑手改真相源；重跑 seat_bindings.py "
                      "generate 后再派，不凭入账自报放行"))
    age = facts["generatedAgeSec"]
    if age is None:
        coded.append(("generated_at_missing",
                      "绑定真相源缺 generatedAt，绑定年龄不可判定，不放行"))
    else:
        detail["generatedAt"] = meta["generatedAt"]
        detail["age_sec"] = meta["age_sec"]
        if age < -300:
            coded.append(("generated_in_future",
                          "绑定真相源 generatedAt 在未来，绑定不可信，不放行"))
        elif age > QUOTA_MAX_AGE_SEC:
            coded.append(("generated_stale",
                          f"绑定真相源已 {age/3600:.1f} 小时未重新生成"
                          f"（>{QUOTA_MAX_AGE_SEC//3600} 小时），旧绑定不装现状；"
                          "重跑 seat_bindings.py generate 后再派"))
    seats = facts["seats"]
    by_slug = {x["slug"]: x for x in seats if x["slug"]}
    by_role = {}
    for x in seats:
        by_role.setdefault(x["role"], []).append(x)

    def resolve(label, name, chan):
        name = str(name or "").strip()
        if name in by_slug:
            return by_slug[name]
        if _BINDING_SEAT_ALIASES.get(name) in by_slug:
            return by_slug[_BINDING_SEAT_ALIASES[name]]
        cands = by_role.get(name) or []
        if len(cands) == 1:
            return cands[0]
        if len(cands) > 1:
            hit = [c for c in cands
                   if _norm_provider(c.get("claimedProvider")
                                     or c.get("channel")) == chan]
            if len(hit) == 1:
                return hit[0]
            coded.append((
                "seat_unresolved",
                f"绑定缺失：{label} {name} 为双席部门，真相源内"
                f"{[str(c.get('slug')) + '=' + str(c.get('claimedProvider')) for c in cands]}"
                f" 无一与入账通道 {chan or '（缺失）'} 唯一对应，"
                "席位不明确不猜（入账写明一席/二席或 slug）"))
            return None
        coded.append((
            "seat_unresolved",
            f"绑定缺失：{label} {name or '（空）'} 不在席位绑定"
            "真相源 14 席内，无法核绑定，不放行"))
        return None

    resolved = {}
    for label, name, chan, fam_raw in (
            ("负责席", owner, och, ofam_raw),
            ("审查席", reviewer, rch, rfam_raw)):
        seat = resolve(label, name, chan)
        if seat is None:
            continue
        resolved[label] = seat
        claimed = seat.get("claimedProvider") or seat.get("channel")
        raw_status = seat.get("verificationStatus")
        binding_verified = seat.get("bindingVerified") is True
        verified_at_ok = seat.get("verifiedAtOk") is True
        status = "已核实" if (raw_status == "已核实" and binding_verified
                              and verified_at_ok) else "未核实"
        status_inconsistent = (
            (raw_status == "已核实" and status != "已核实")
            or (binding_verified and raw_status != "已核实")
            or (verified_at_ok and not binding_verified))
        detail["seats"][label] = {
            "slug": seat.get("slug"), "role": seat.get("role"),
            "family": seat.get("family") or None, "channel": claimed,
            "verificationStatus": status,
            "bindingVerified": binding_verified,
            "verifiedAt": seat.get("_verifiedAt")}
        if status_inconsistent:
            note = (f"{label} {seat.get('slug')} 状态字段与证据不一致："
                    f"verificationStatus={raw_status!r}/"
                    f"bindingVerified={seat.get('_bindingVerifiedRaw')!r}/"
                    f"verifiedAt={seat.get('_verifiedAt')!r}，按未核实明标不升级")
            detail["inconsistent"].append(note)
            detail["unverified"].append(note)
        elif status != "已核实":
            detail["unverified"].append(
                f"{label} {seat.get('slug')} 绑定未核实"
                "（无合格真测回执，档案自报不升级）")
        if not claimed:
            coded.append((
                "binding_channel_missing",
                f"绑定缺失：{label} {seat.get('slug')} 真相源内"
                "无绑定通道，不放行"))
            continue
        if seat.get("channel") and seat.get("claimedProvider") and \
                _norm_provider(seat["channel"]) != \
                _norm_provider(seat["claimedProvider"]):
            coded.append((
                "channel_field_inconsistent",
                f"字段不一致：{label} {seat.get('slug')} 真相源 channel="
                f"{seat['channel']} ≠ claimedProvider="
                f"{seat['claimedProvider']}，字段自相矛盾不放行"))
        derived_family = PROVIDER_FAMILY.get(_norm_provider(claimed))
        if derived_family is not None:
            if _family_key(seat.get("family")) != _family_key(derived_family):
                coded.append((
                    "family_field_inconsistent",
                    f"家族字段不一致：{label} {seat.get('slug')} 真相源 "
                    f"family={seat.get('family') or '（空）'} 与通道 "
                    f"{claimed} 推导家族 {derived_family} 不一致，"
                    "字段自相矛盾不放行"))
        elif seat.get("family"):
            coded.append((
                "family_field_inconsistent",
                f"家族字段不一致：{label} {seat.get('slug')} 通道 {claimed} "
                f"不在家族映射表内，family={seat['family']} 无从推导，"
                "不猜家族不放行"))
        if chan and _norm_provider(claimed) != chan:
            coded.append((
                "binding_channel_mismatch",
                f"绑定不一致：{label} {seat.get('slug')} 真相源通道 "
                f"{claimed} ≠ 入账通道 {chan}，自报对不上不放行"))
        if fam_raw and _family_key(fam_raw) != _family_key(claimed):
            coded.append((
                "binding_family_mismatch",
                f"家族不一致：{label} {seat.get('slug')} 真相源家族 "
                f"{seat.get('family') or claimed} ≠ 入账家族 {fam_raw}，"
                "自报对不上不放行"))
    o_seat, r_seat = resolved.get("负责席"), resolved.get("审查席")
    if o_seat is not None and r_seat is not None:
        if o_seat.get("slug") and o_seat.get("slug") == r_seat.get("slug"):
            coded.append((
                "same_seat_slug",
                f"负责席与审查席同席（真相源解析同为 "
                f"{o_seat.get('slug')}），施工与审查不重叠不满足"))
        o_claimed = o_seat.get("claimedProvider") or o_seat.get("channel")
        r_claimed = r_seat.get("claimedProvider") or r_seat.get("channel")
        if o_claimed and r_claimed and \
                _family_key(o_claimed) == _family_key(r_claimed):
            coded.append((
                "binding_family_conflict",
                f"家族冲突：负责席 {o_seat.get('slug')} 与审查席 "
                f"{r_seat.get('slug')} 真相源家族相同"
                f"（{o_seat.get('family') or o_claimed}），审查须不同家族"))
    return coded, detail


def _sanitize_json_numbers(obj):
    """事实净化: NaN/Infinity 不是合法 JSON 数, 送 Rust 会畸形
    fail-closed 而 Python 判定另算 (矩阵抓到); 提取端统一置 None
    (按无可读数处理, 两侧同吃净化后事实, 方向 fail-safe)。"""
    import math
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return {k: _sanitize_json_numbers(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json_numbers(v) for v in obj]
    return obj


def _sanitize_provider_entry(entry):
    if not isinstance(entry, dict):
        return entry
    out = _sanitize_json_numbers(entry)
    provider = out.get("provider")
    if provider and not isinstance(provider, str):
        # Python 判定 _norm_provider 本就 str() 化; 提取端先 str 化
        # 使 Rust 只认字符串同口径 (123/True/列表等畸形 provider)。
        out["provider"] = str(provider)
    return out


def _quota_facts(quota_live, now):
    """quota-live 事实提取（副作用只读文件）：状态/stale/读数年龄/
    providers 清单（净化后）。判定在 Rust 单判定，Python 原判定仅回滚/矩阵。"""
    qpath = Path(quota_live).expanduser() if quota_live else DEFAULT_QUOTA_LIVE
    meta = {"source": str(qpath), "fetched_at": None, "age_sec": None,
            "error_type": None}
    facts = {"state": "ok", "stale": False, "fetchedAgeSec": None,
             "providers": []}
    try:
        doc = json.loads(qpath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        facts["state"] = "missing"
        return facts, meta
    except (OSError, ValueError) as e:
        facts["state"] = "unreadable"
        meta["error_type"] = type(e).__name__
        return facts, meta
    if not isinstance(doc, dict) or not isinstance(doc.get("providers"), list):
        facts["state"] = "bad_structure"
        return facts, meta
    facts["providers"] = [_sanitize_provider_entry(e)
                           for e in doc["providers"]]
    facts["stale"] = doc.get("stale") is True
    fetched = parse_time(doc.get("fetched_at") or doc.get("generatedAt"))
    if fetched is not None:
        age = ((now or now_dt()) - fetched).total_seconds()
        facts["fetchedAgeSec"] = _age_fact(age)
        meta["fetched_at"] = fmt_time(fetched)
        meta["age_sec"] = round(age)
    return facts, meta


def _precheck_item_facts(item):
    """承诺条目预检相关原始字段事实化（不规范化，规范化判定两侧同做）。"""
    def raw(v):
        return v if isinstance(v, str) else (str(v) if v else "")
    return {
        "owner": raw(item.get("负责席")),
        "reviewer": raw(item.get("审查席")),
        "ownerFamilyRaw": raw(item.get("负责家族")
                              or item.get("施工家族") or ""),
        "reviewerFamilyRaw": raw(item.get("审查家族") or ""),
        "ownerChannelRaw": raw(item.get("负责通道")
                               or item.get("施工通道") or ""),
        "reviewerChannelRaw": raw(item.get("审查通道") or ""),
    }


def _family_quota_decide(item_facts, quota_facts, quota_meta,
                         bindings_facts, bindings_meta):
    """家族/额度预检 Python 原判定（与 Rust prepare::family_quota_precheck
    同口径同顺序；prepare/refill 生产单判定在 Rust，本函数供 relay
    入口/回滚/矩阵）：返回 (ok, [(机器码, 原因)], detail)。核负责/
    审查不同席、家族齐全且不同、通道齐全非 Codex、绑定真相源
    一致性、quota-live 真读 ok 且剩余>0 未过期；查不到不编数。
    bindings_facts=None 为未传真相源（detail 明标未验，不拦）。"""
    coded, detail = [], {}
    owner = item_facts["owner"].strip()
    reviewer = item_facts["reviewer"].strip()
    if not owner or not reviewer:
        coded.append(("owner_reviewer_missing",
                      "负责席/审查席缺失，无法核施工与审查不同席"))
    elif owner == reviewer:
        coded.append(("owner_reviewer_same",
                      f"负责席与审查席同席（{owner}），施工与审查不重叠不满足"))
    ofam_raw = item_facts["ownerFamilyRaw"]
    rfam_raw = item_facts["reviewerFamilyRaw"]
    ofam, rfam = _norm_family(ofam_raw), _norm_family(rfam_raw)
    if not ofam or not rfam:
        coded.append(("family_missing",
                      "家族信息缺失（须入账负责家族与审查家族），不猜家族"))
    elif ofam == rfam:
        coded.append(("family_same",
                      f"负责家族与审查家族相同（{ofam_raw}），审查须不同家族"))
    detail["负责家族"], detail["审查家族"] = ofam_raw, rfam_raw
    och_raw = item_facts["ownerChannelRaw"]
    rch_raw = item_facts["reviewerChannelRaw"]
    och, rch = _norm_provider(och_raw), _norm_provider(rch_raw)
    detail["负责通道"], detail["审查通道"] = och_raw, rch_raw
    if not och or not rch:
        coded.append(("channel_missing",
                      "通道信息缺失（须入账负责通道与审查通道），额度无从真读"))
        return False, coded, detail
    codex = False
    for label, ch in (("负责通道", och), ("审查通道", rch)):
        if ch == "codex":
            coded.append(("codex_channel", f"{label}为 Codex，禁走 Codex 通道"))
            codex = True
    if codex:
        return False, coded, detail
    if bindings_facts is not None:
        b_coded, b_detail = _seat_binding_decide(
            item_facts["owner"], item_facts["reviewer"], och, rch,
            ofam_raw, rfam_raw, bindings_facts, bindings_meta)
        coded.extend(b_coded)
        detail["seat_bindings"] = b_detail
    else:
        detail["seat_bindings"] = {"source": None,
                                   "note": "未传真相源路径，本次未验绑定"}
    detail["quota_source"] = quota_meta["source"]
    qstate = quota_facts["state"]
    if qstate == "missing":
        coded.append(("quota_missing",
                      f"额度未知：quota-live 不存在（{quota_meta['source']}），"
                      "查不到不编数"))
        return False, coded, detail
    if qstate == "unreadable":
        coded.append(("quota_unreadable",
                      "额度未知：quota-live 不可读/不可解析"
                      f"（{quota_meta['error_type'] or '未知错误'}）"))
        return False, coded, detail
    if qstate == "bad_structure":
        coded.append(("quota_bad_structure",
                      "额度未知：quota-live 结构不对（缺 providers 列表）"))
        return False, coded, detail
    if quota_facts["stale"] is True:
        coded.append(("quota_stale",
                      "额度未知：quota-live 明标 stale，旧读数不装新鲜"))
        return False, coded, detail
    age = quota_facts["fetchedAgeSec"]
    if age is None:
        coded.append(("quota_fetched_missing",
                      "额度未知：quota-live 缺 fetched_at，读数年龄不可判定"))
        return False, coded, detail
    detail["quota_fetched_at"] = quota_meta["fetched_at"]
    detail["quota_age_sec"] = quota_meta["age_sec"]
    if age < -300:
        coded.append(("quota_fetched_future",
                      "额度未知：quota-live fetched_at 在未来，读数不可信"))
        return False, coded, detail
    if age > QUOTA_MAX_AGE_SEC:
        coded.append(("quota_fetched_stale",
                      f"额度未知：quota-live 读数已 {age/3600:.1f} 小时未刷新"
                      f"（>{QUOTA_MAX_AGE_SEC//3600} 小时），旧数不装现状"))
        return False, coded, detail
    by_provider = {}
    for entry in quota_facts["providers"]:
        if isinstance(entry, dict) and entry.get("provider"):
            by_provider[_norm_provider(entry["provider"])] = entry
    for label, ch in (("负责通道", och), ("审查通道", rch)):
        entry = by_provider.get(ch)
        if entry is None:
            coded.append(("provider_missing",
                          f"额度未知：{label} {ch} 不在 quota-live 真读清单内"))
            continue
        if entry.get("ok") is not True:
            coded.append(("provider_not_ok",
                          f"额度未知：{label} {ch} quota-live ok≠true"
                          "（待注册/未读到），不编数"))
            continue
        remain, note = _quota_remain(entry)
        detail[f"{label}额度"] = note
        if remain is None:
            coded.append(("remain_unknown", f"额度未知：{label} {ch} {note}"))
        elif remain <= 0:
            coded.append(("remain_exhausted",
                          f"额度耗尽：{label} {ch} {note}≤0，不派发"))
    return not coded, coded, detail


def family_quota_precheck(item, quota_live=None, now=None,
                          seat_bindings=None):
    """派发前家族/额度预检（可判定，查不到不编数）。

    返回 (ok, reasons, detail)。事实提取（读 quota-live/绑定真相源）
    与纯判定分离：prepare/refill 生产路径判定为 Rust 单判定；
    本入口供 relay 巡检调用，仍 Python 判定（未迁，残余明标），
    口径与 Rust 同表。seat_bindings 给
    路径时验绑定真相源；不传为旧调用兼容、detail 明标未验绑定。
    额度数字只来自 quota-live 文件。"""
    quota_facts, quota_meta = _quota_facts(quota_live, now)
    if seat_bindings:
        bindings_facts, bindings_meta = _bindings_facts(seat_bindings, now)
    else:
        bindings_facts, bindings_meta = None, None
    ok, coded, detail = _family_quota_decide(
        _precheck_item_facts(item), quota_facts, quota_meta,
        bindings_facts, bindings_meta)
    return ok, [msg for _code, msg in coded], detail


def worker_ids_of(item):
    raw = item.get("登记id") or item.get("id")
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    return [str(raw)] if raw else []
