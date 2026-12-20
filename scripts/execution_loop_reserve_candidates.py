"""execution_loop_reserve_candidates.py — execution_loop.py 第十四刀
抽出的不依赖 GLM 储备候选簇（外审修复21）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_reserve_candidates.py 先锁定现行为）：
non_glm_reserve_candidates 建议-only 纯计算（reserve_needed 且待派
被额度挡时，按 quota/bindings 已提取事实给非 GLM 可拆子项候选+
不同厂商家族组配对；不自动入账/派发/绕预检，quota/bindings 不可
信 fail-closed 不编数）。依赖仅已切 reserve_scan/quota/refill_facts
+ seat_bindings.PROVIDER_FAMILY 常量表（quota 簇同先例），不读可变
全局、无账本写、无文件写。批次门簇本刀仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，整簇搬走
后重绑只改 execution_loop 命名空间、新模块内部仍读 False，行为漂移
（前两刀隔离实验实证）；干净处理须改 selftest 重绑接线，超出纯结构
搬家口径，留待后续刀专项处理。execution_loop import re-export 原名，
原入口与外部 import 路径不变。本模块不反向 import execution_loop，
无循环导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响
reserve_assessment/refill_plan 内部调用（本簇单函数、内部只调已切
模块函数）；全仓 grep 零此类打桩/重绑点（外部引用仅
succession_probe 经 el. 调用与原文件两处调用，同前十三刀口径）。
日后打桩须打本模块路径并断言补丁生效。
"""
from execution_loop_quota import QUOTA_MAX_AGE_SEC, _quota_remain
from execution_loop_refill_facts import (
    _QUOTA_BLOCK_CODES, _refill_skip_reason,
)
from execution_loop_reserve_scan import (
    _SHELL_CHANNELS_UNVERIFIED, _canonical_template_type,
    _external_action_hit, _family_key, _norm_provider,
    _splittable_whitelist, _suggested_subtask_types,
    _vendor_family_group,
)
from seat_bindings import PROVIDER_FAMILY


def non_glm_reserve_candidates(doc, skipped_entries, reserve_needed,
                               quota_facts, quota_meta,
                               bindings_facts, bindings_meta):
    """不依赖 GLM 储备候选（建议-only，纯计算不写账）。

    skipped_entries 为 refill 判定 skipped（{id, code,
    precheck_coded}）；quota/bindings 为 _quota_facts/_bindings_facts
    已提取事实（与预检同源同读，不重读文件）。返回 dict：
    status=not_applicable（reserve_needed=false 或无待派被额度挡）
    / fail_closed（quota/bindings 读不到、stale、指纹不符等，
    明标不可生成）/ no_available_non_glm_seat（真相源+真读齐但
    无额度>0 的非 GLM 席位）/ no_splittable_candidate（有可用席
    但被挡条目全不可拆或无不同家族配对）/ generated。
    available_non_glm_seats 逐席带通道真读剩余与核实状态（未核实
    只明标不升级，同预检口径）；candidates 逐条被挡待派给可拆
    子项类型+不同家族配对建议或不可拆原因。"""
    base = {
        "schema": "non-glm-reserve-candidates/v1",
        "suggestion_only": True, "auto_ledger": False,
        "auto_dispatch": False, "bypasses_precheck": False,
        "glm_coding_routes": "GLM 编码路数仍降级未达标：候选为非 GLM "
                             "子项建议，不计 GLM 编码路数、不冒充达标",
        "available_non_glm_seats": [], "unavailable_seats": [],
        "candidates": [], "reason": "",
    }
    if not reserve_needed:
        return {**base, "status": "not_applicable",
                "reason": "reserve_needed=false，不生成不依赖 GLM "
                          "储备候选（储备口径见 reserve_basis）"}
    entries = [e for e in (skipped_entries or []) if isinstance(e, dict)]
    if any(e.get("code") == "fail_closed" for e in entries):
        return {**base, "status": "fail_closed",
                "reason": "不可生成不依赖 GLM 储备候选（fail-closed）："
                          "refill 预检判定不可用，挡因不可判定；"
                          "不编造席位额度，修判定后下一轮再判",
                "blocked_item_ids": [str(e["id"]) for e in entries]}
    quota_blocked = [
        e for e in entries if e.get("code") == "family_quota_blocked"
        and _QUOTA_BLOCK_CODES & {c for c, _m in
                                  e.get("precheck_coded") or []}]
    if not quota_blocked:
        return {**base, "status": "not_applicable",
                "reason": "reserve_needed=true 但无待派被额度挡"
                          "（挡因见 skipped），不生成不依赖 GLM 候选"}
    # fail-closed：quota/bindings 任一不可信即不可生成，不编数。
    problems = []
    qf = quota_facts or {}
    if qf.get("state") != "ok":
        problems.append(f"quota-live 状态={qf.get('state') or '未知'}"
                        "（读不到/结构不对），额度不可真读")
    elif qf.get("stale") is True:
        problems.append("quota-live 明标 stale，旧读数不装新鲜")
    elif qf.get("fetchedAgeSec") is None:
        problems.append("quota-live 缺 fetched_at，读数年龄不可判定")
    elif qf["fetchedAgeSec"] < -300:
        problems.append("quota-live fetched_at 在未来，读数不可信")
    elif qf["fetchedAgeSec"] > QUOTA_MAX_AGE_SEC:
        problems.append(
            f"quota-live 读数已 {qf['fetchedAgeSec'] / 3600:.1f} 小时"
            f"未刷新（>{QUOTA_MAX_AGE_SEC // 3600} 小时），按 stale 处理")
    bf = bindings_facts
    if bf is None:
        problems.append("seat-bindings 真相源未传/缺失，席位无从核")
    elif bf.get("state") != "ok":
        problems.append(f"seat-bindings 真相源状态={bf.get('state')}"
                        "（缺失/不可读/结构不对），席位无从核")
    else:
        if bf.get("fingerprintState") != "ok":
            problems.append("seat-bindings 指纹"
                            f"{bf.get('fingerprintState') or '未知'}"
                            "（疑手改），不凭自报席位生成候选")
        age = bf.get("generatedAgeSec")
        if age is None:
            problems.append("seat-bindings 缺 generatedAt，绑定年龄"
                            "不可判定")
        elif age < -300:
            problems.append("seat-bindings generatedAt 在未来，"
                            "绑定不可信")
        elif age > QUOTA_MAX_AGE_SEC:
            problems.append(
                f"seat-bindings 已 {age / 3600:.1f} 小时未重新生成"
                f"（>{QUOTA_MAX_AGE_SEC // 3600} 小时），旧绑定不装现状")
    by_id = {str(i.get("id")): i for i in doc["commitments"]}
    blocked_ids = [str(e["id"]) for e in entries]
    if problems:
        return {**base, "status": "fail_closed",
                "reason": "不可生成不依赖 GLM 储备候选（fail-closed）："
                          + "；".join(problems)
                          + "；不编造席位额度，修供给后下一轮再判",
                "blocked_item_ids": blocked_ids}
    by_provider = {}
    for entry in qf.get("providers") or []:
        if isinstance(entry, dict) and entry.get("provider"):
            key = _norm_provider(entry["provider"])
            # 候选查表局部别名（指南落地2返工2附带项）：quota
            # provider 写 muse/Muse/Muse 时 muse-host 席须真读
            # 到，不再误报不在清单；只动候选查表，不动预检/Rust
            # 规范化口径。musehost 规范形已由 _norm_provider
            # 去连字符得到，muse 单写在此并入同一键。
            if key == "muse":
                key = "musehost"
            by_provider[key] = entry
    glm_entry = by_provider.get("glm") or {}
    glm_remain = (_quota_remain(glm_entry)[0]
                  if glm_entry.get("ok") is True else None)
    available, unavailable = [], []
    for seat in bf.get("seats") or []:
        slug, role = seat.get("slug"), seat.get("role")
        claimed = seat.get("claimedProvider") or seat.get("channel")
        # _family_key 兼通道规范化（muse-host 不被去连字符误判家族
        # 不一致）；只用于候选建议，不改预检/Rust 判定口径。
        chan = _family_key(claimed) if claimed else ""
        verified = (seat.get("verificationStatus") == "已核实"
                    and seat.get("bindingVerified") is True
                    and seat.get("verifiedAtOk") is True)
        row = {"slug": slug, "role": role, "channel": claimed,
               "family": seat.get("family") or None,
               "verification_status": "已核实" if verified else "未核实"}
        if not chan:
            unavailable.append({**row, "reason": "真相源无绑定通道"})
            continue
        if chan == "glm":
            unavailable.append({**row, "reason": "GLM 通道（本机制只列"
                                                 "非 GLM 席位）"})
            continue
        if chan == "codex":
            unavailable.append({**row, "reason": "Codex 通道禁用"})
            continue
        if chan in _SHELL_CHANNELS_UNVERIFIED:
            unavailable.append({**row, "reason": f"壳通道 {chan} 背后"
                                "模型线未核实（zcode 跑 GLM 模型线/"
                                "opencode-go 多模型壳），不列可用、"
                                "不参与配对；绑定真相源带已核模型线"
                                "后再按模型线判"})
            continue
        if seat.get("channel") and seat.get("claimedProvider") and \
                _family_key(seat["channel"]) != chan:
            unavailable.append({**row, "reason": "真相源 channel 与 "
                                "claimedProvider 不一致，字段自相矛盾"})
            continue
        derived = PROVIDER_FAMILY.get(chan)
        if derived is None or _family_key(seat.get("family")) != \
                _family_key(derived):
            unavailable.append({**row, "reason": "家族字段与通道推导"
                                "家族不一致/不在映射表，不猜家族"})
            continue
        # 查表键与 by_provider 同规范化（_norm_provider）：muse-host
        # 席 chan=_family_key→muse-host、by_provider 键→musehost，
        # 不统一则 quota 注册 muse-host ok 也永远查不到误报不在清单。
        entry = by_provider.get(_norm_provider(chan))
        if entry is None or entry.get("ok") is not True:
            unavailable.append({**row, "reason": f"通道 {chan} 不在 "
                                "quota-live 真读 ok 清单内（待注册/"
                                "未读到），不编数"})
            continue
        remain, note = _quota_remain(entry)
        if remain is None:
            unavailable.append({**row, "reason": f"通道 {chan} {note}，"
                                                 "额度未知不编数"})
            continue
        if remain <= 0:
            unavailable.append({**row, "reason": f"通道 {chan} 额度"
                                                 f"耗尽（{note}≤0）"})
            continue
        available.append({**row, "family_key": _family_key(chan),
                          "vendor_family_group":
                              _vendor_family_group(chan),
                          "quota_remain": remain, "quota_note": note})
    candidates = []
    for entry in entries:
        cid = str(entry["id"])
        item = by_id.get(cid) or {}
        code = entry.get("code")
        cand = {"id": cid, "目标": item.get("目标"),
                "blocked_code": code,
                "blocked_reason": _refill_skip_reason(entry),
                "负责席": item.get("负责席"),
                "审查席": item.get("审查席"),
                "splittable": False, "suggested_subtasks": [],
                "pairings": [], "unsplittable_reason": ""}
        if code == "paused":
            cand["unsplittable_reason"] = ("暂停项目不可拆：拆子项不得"
                                           "绕暂停，等恢复授权")
        elif code == "pending_approval":
            cand["unsplittable_reason"] = ("待批准不可拆：审批默认开，"
                                           "批准前不拆子项先斩后奏")
        elif code == "claim_active":
            cand["unsplittable_reason"] = ("已被独占领取不可拆：等租约"
                                           "处置，不重复生成子项双派")
        elif code == "dependency_unmet":
            cand["unsplittable_reason"] = ("依赖未满足不可拆：拆子项"
                                           "不得绕依赖，等依赖完成")
        elif code == "lock_conflict":
            cand["unsplittable_reason"] = ("写锁冲突不可拆：等占用释放，"
                                           "不并行抢锁")
        elif code == "review_capacity_full":
            cand["unsplittable_reason"] = ("审查容量已满不可拆：等审查"
                                           "容量释放，不堆待审")
        elif code == "fail_closed":
            cand["unsplittable_reason"] = ("预检判定不可用 fail-closed "
                                           "不可拆，不标可派")
        elif code == "refill_quota_full":
            cand["unsplittable_reason"] = ("kill switch/单日上限封顶"
                                           "不可拆：只告警不派")
        elif code != "family_quota_blocked":
            cand["unsplittable_reason"] = (f"挡因 {code} 非额度挡，"
                                           "不生成不依赖 GLM 子项")
        else:
            hit = _external_action_hit(item)
            safe_types, whitelist_reason = _splittable_whitelist(item)
            if hit:
                cand["unsplittable_reason"] = (
                    f"不可拆：目标/下一动作/阻塞原因/验收含外部条件"
                    f"动作「{hit}」（部署/授权/真回复等），子项不得"
                    "绕外部条件；等外部条件闭环或更新阻塞报绽"
                    + ("" if _canonical_template_type(item) else
                       "（非规范模板：下一动作未严格等于规范模板，"
                       "generated 只认规范模板一条路）"))
            elif whitelist_reason:
                # 保守白名单+共现+规范模板唯一路径：未明确含安
                # 全子项类型、与外部域提及共现、带依赖标记或非
                # 规范模板缺明示独立声明默认不可拆明标原因。
                cand["unsplittable_reason"] = whitelist_reason
            elif not available:
                cand["unsplittable_reason"] = (
                    "无可用非 GLM 席位（见 unavailable_seats 逐席"
                    "原因），不可拆派；等额度重置/通道恢复")
            else:
                # 配对：施工/审查均取可用非 GLM 席、不同席、不同厂商
                # 家族组（antigravity/gemini-cli、claude-code/muse-host、
                # qoder/qoder-cn 同组不得配对）；原审查席可用且组不同
                # 时优先保留原审查席。
                reviewer_name = str(item.get("审查席") or "").strip()
                pairings = []
                for owner in available:
                    reviewers = [s for s in available
                                 if s["slug"] != owner["slug"]
                                 and s["vendor_family_group"]
                                 != owner["vendor_family_group"]]
                    reviewers.sort(key=lambda s: (
                        0 if reviewer_name in (s["slug"], s["role"])
                        else 1, str(s["slug"])))
                    for reviewer in reviewers[:1]:
                        pairings.append({
                            "owner_seat": owner["slug"],
                            "owner_role": owner["role"],
                            "owner_channel": owner["channel"],
                            "owner_family": owner["family"],
                            "owner_vendor_family_group":
                                owner["vendor_family_group"],
                            "owner_verification_status":
                                owner["verification_status"],
                            "reviewer_seat": reviewer["slug"],
                            "reviewer_role": reviewer["role"],
                            "reviewer_channel": reviewer["channel"],
                            "reviewer_family": reviewer["family"],
                            "reviewer_vendor_family_group":
                                reviewer["vendor_family_group"],
                            "reviewer_verification_status":
                                reviewer["verification_status"],
                            "keeps_original_reviewer": reviewer_name in
                            (reviewer["slug"], reviewer["role"])})
                # 原审查席优先的配对排前，去重后至多 3 组建议。
                pairings.sort(key=lambda p: (
                    0 if p["keeps_original_reviewer"] else 1,
                    str(p["owner_seat"])))
                seen_pairs, uniq = set(), []
                for p in pairings:
                    key = (p["owner_seat"], p["reviewer_seat"])
                    if key not in seen_pairs:
                        seen_pairs.add(key)
                        uniq.append(p)
                pairings = uniq[:3]
                if not pairings:
                    cand["unsplittable_reason"] = (
                        "可用非 GLM 席位无不同家族审查配对（厂商家族"
                        "组口径：可用席全同厂商家族组或只剩一席，"
                        "同厂商不同通道不算不同家族），不可拆派；"
                        "等其他家族通道额度恢复")
                else:
                    cand["splittable"] = True
                    cand["suggested_subtasks"] = \
                        _suggested_subtask_types(safe_types)
                    cand["pairings"] = pairings
        candidates.append(cand)
    if not available:
        status = "no_available_non_glm_seat"
        reason = ("reserve_needed 且待派被额度挡，但无额度>0 的非 GLM "
                  "可用席位（逐席原因见 unavailable_seats）；不编造"
                  "席位，等额度重置/通道恢复并明标报绽")
    elif not any(c["splittable"] for c in candidates):
        status = "no_splittable_candidate"
        reason = ("有可用非 GLM 席位，但被挡条目全不可拆或无不同"
                  "家族配对（逐条原因见 candidates）；不强拆、不绕"
                  "外部条件")
    else:
        status = "generated"
        reason = ("已生成不依赖 GLM 储备子项候选建议：尚书/派活方"
                  "核对后按任务书四要素落文件、execution_loop add "
                  "入账，再走 claim→dispatch-prepare 预检派发；"
                  "候选本身不自动入账、不自动派发、不改原条目"
                  "负责席")
    return {**base, "status": status, "reason": reason,
            "glm_quota_remain": glm_remain,
            "quota_source": (quota_meta or {}).get("source"),
            "quota_fetched_at": (quota_meta or {}).get("fetched_at"),
            "seat_bindings_source": (bindings_meta or {}).get("source"),
            "seat_bindings_generated_at":
                (bindings_meta or {}).get("generatedAt"),
            "available_non_glm_seats": available,
            "unavailable_seats": unavailable,
            "candidates": candidates,
            "blocked_item_ids": blocked_ids}
