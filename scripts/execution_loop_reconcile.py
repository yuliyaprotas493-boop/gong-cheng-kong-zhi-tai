"""execution_loop_reconcile.py — execution_loop.py 第十八刀
抽出的对账簇（外审修复25）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化
测试 scripts/test_execution_loop_reconcile.py 先锁定现行为）：
FINISHED_UNLEDGERED_WINDOW_SEC（finished 无账 24 小时窗常量，
含原注释）+ reconcile（只读对账：说了没派/心跳过期/登记无账/
状态错位/过期未收工/finished 无账窗/超巡检/可派失效/未知与
领取/开路自动入账/relay 投影不一致/批次监督报警汇总），共
2 名。按外审修复24 已裁定放宽口径选依赖干净者中净减最大簇：
reconcile 不牵账本写/mutate_ledger、不牵批次门可变全局
_BATCH_GATE_SELFTEST_BYPASS，依赖仅已切 helpers（_tz/
claim_active/claim_expired/claim_of/file_sha256/fmt_time/
is_paused/parse_time）/quota（worker_ids_of）/workers
（HEARTBEAT_TTL_SEC/load_workers/worker_state）/
supervisor_alerts（_batches_of/batch_supervisor_alerts）/
pure_facts（AUTO_LEDGER_MARK）/ledger_read（read_ledger）
+ stdlib（json/Path），无可变全局读写、无循环导入。文件行为
边界明标：原账本/workers/投影文件永不改写；副作用仅
read_ledger 的 .lock 锁文件与损坏 .corrupt-* 备份副本（同
第十七刀已裁定），锁/备份/投影路径全由入参 ledger_path
派生、不依赖模块级全局。批次门簇本刀仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，
整簇搬走必漂移，留专项；adopt_legacy_ledger/mutate_ledger
等直写账本核心不切。
execution_loop import re-export 全部原名，原入口与外部 import
路径不变（main/_selftest/test_queue_reserve 等内部调用仍经
execution_loop 命名空间解析 reconcile）。本模块不反向 import
execution_loop，import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字或
reconcile 依赖名（read_ledger/load_workers/worker_state/
batch_supervisor_alerts 等）不会影响本模块内部互调（均走
本模块命名空间）；全仓 grep 零此类打桩/重绑点（外部引用仅
原文件内部调用与 test_queue_reserve 经 el.reconcile 调用，
同前十七刀口径）。日后打桩须打本模块路径并断言补丁生效。
"""
import json
from pathlib import Path

from execution_loop_helpers import (
    _tz, claim_active, claim_expired, claim_of, file_sha256,
    fmt_time, is_paused, parse_time,
)
from execution_loop_ledger_read import read_ledger
from execution_loop_pure_facts import AUTO_LEDGER_MARK
from execution_loop_quota import worker_ids_of
from execution_loop_supervisor_alerts import (
    _batches_of, batch_supervisor_alerts,
)
from execution_loop_workers import (
    HEARTBEAT_TTL_SEC, load_workers, worker_state,
)


# 稳定收口17 盲区修复：finished 登记无账报警自消掩盖欠账（路一收工，
# 「登记无账」即消失，欠账无人再点名）。reconcile 对 finished 且账本
# 无对应承诺的登记，在 finishedAt 起 24 小时窗内仍逐条报
# 「finished登记无账」不自消：24h 覆盖一整天巡检/补账滞后与额度
# 重置周期，窗外历史 finished 不逐条刷屏、只在结果字段计数明标
# （窗外不报≠已补账）。已有账本条目引用（已补账）不报；正规补登
# 已交付登记（id 以 backfill- 开头且 name/task 带「补登已交付」
# 标记双条件）不误报、计数明标，单有标记或单有前缀仍照报防自报洗白。
FINISHED_UNLEDGERED_WINDOW_SEC = 24 * 3600


def reconcile(ledger_path, workers_path, now, ttl_sec=HEARTBEAT_TTL_SEC):
    # 刑部条件4：心跳口径只许更严不许更松，>10 分钟拒绝（不许洗白过期心跳）。
    if ttl_sec is None or int(ttl_sec) <= 0 or int(ttl_sec) > HEARTBEAT_TTL_SEC:
        raise ValueError(f"心跳口径 {ttl_sec} 秒非法：只许 1–{HEARTBEAT_TTL_SEC} 秒"
                         "（--heartbeat-minutes 只许 ≤10，更松拒绝）")
    doc = read_ledger(ledger_path)
    workers, werr = load_workers(workers_path)
    alerts = []
    if werr:
        alerts.append({"type": "登记表不可读", "id": "", "detail": werr})
        workers = workers or []
    by_id = {w.get("id"): w for w in workers}
    # 指南落地4：监督心跳覆盖（与探针共用 batch_supervisor_alerts）。
    batch_alerts = batch_supervisor_alerts(doc, by_id, now, ttl_sec)
    alerts.extend(batch_alerts)
    # 刑部条件2：claimed 只认在跑承诺；登记真在跑但账本非在跑逐条报状态错位。
    claimed = {}  # worker id -> 在跑账本 id
    refs = {}     # worker id -> [引用它的承诺]
    for item in doc["commitments"]:
        for wid in worker_ids_of(item):
            refs.setdefault(wid, []).append(item)
            if item.get("状态") == "在跑":
                claimed.setdefault(wid, item.get("id"))
    for item in doc["commitments"]:
        cid, status = item.get("id"), item.get("状态")
        if status == "在跑":
            wids = worker_ids_of(item)
            live = [w for w in (by_id.get(x) for x in wids) if w]
            if not live:
                alerts.append({
                    "type": "说了没派-在跑无登记", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」账本标在跑，但 "
                              f"workers-live 无登记（查登记id {'/'.join(wids)}）："
                              "说已派/继续背后没真派，或登记漏了，尚书当场核"})
            elif all(worker_state(w, now, ttl_sec) != "running" for w in live):
                desc = "；".join(
                    f"{w.get('id')} 状态={worker_state(w, now, ttl_sec)} "
                    f"心跳={w.get('heartbeatAt')}" for w in live)
                alerts.append({
                    "type": "心跳过期-在跑无活心跳", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」账本标在跑，但登记"
                              f"心跳过期（>{ttl_sec // 60} 分钟）或已结束：{desc}；"
                              "先查产物与会话状态，无心跳通道标未知不自动判死亡"})
        # 刑部条件2：待派/阻塞/待审/封驳返工超巡检同样告警（原只查待派）。
        # 稳定收口15：暂停条目不报超巡检——暂停即不许推进，update-fields
        # 又拒改暂停条目巡检时间，报警不可处置只会永久滚动；误入暂停词
        # 的重复条目同理（R 条承载真实工作、其超巡检照报，负控守）。
        if status in ("待派", "阻塞", "待审", "封驳返工", "未知") \
                and not is_paused(item):
            patrol = parse_time(item.get("巡检时间"))
            if patrol is not None and patrol < now:
                alerts.append({
                    "type": f"{status}超巡检", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」{status}已超巡检时间 "
                              f"{item.get('巡检时间')}（现在 {fmt_time(now)}）："
                              "没人推进也没人报阻塞，尚书当场处置或更新巡检时间"})
        # 刑部条件3：可派失效（任务书改动/过期）对账点名，不等迁在跑才发现。
        if status == "待派" and item.get("可派"):
            task = Path(str(item.get("任务书") or "")).expanduser()
            prep_at = parse_time(item.get("准备时刻"))
            stale = (not task.is_file() or not item.get("任务书指纹")
                     or file_sha256(task) != item.get("任务书指纹")
                     or prep_at is None
                     or prep_at.astimezone(_tz()).date()
                     != now.astimezone(_tz()).date())
            if stale:
                alerts.append({
                    "type": "可派失效", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」标可派但任务书"
                              "已改动/缺失或准备已过期：可派失效，须重跑 "
                              "dispatch-prepare，不得按旧清单派"})
    expired_unfinished = []
    _expired_seen = set()
    finished_unledgered = []
    finished_unledgered_outside = 0
    finished_backfill_excluded = 0
    _finished_seen = set()
    for w in workers:
        state = worker_state(w, now, ttl_sec)
        wid = w.get("id")
        if state == "finished":
            # 稳定收口17：finished 无账不自消（见常量注释）。已补账
            # （refs 有引用）不报；补登已交付双条件豁免计数明标；
            # 窗内逐条报，窗外只计数；finishedAt 不可解析/未来时刻
            # 无法证明在窗外，照报并明标。
            if wid in _finished_seen:
                continue
            if wid in refs:
                # 稳定收口19：开路自动入账条目登记已 finished 仍
                # 阻塞待处置——不报 finished登记无账（已有账），
                # 但单独点名待 adjudicate/prepare 处置，不假清零。
                for item in refs[wid]:
                    if item.get("开路自动入账") \
                            and item.get("状态") == "阻塞":
                        alerts.append({
                            "type": "开路自动入账待处置",
                            "id": item.get("id"),
                            "detail": f"登记 {wid}（{w.get('name')}）已 "
                                      f"finished，开路自动入账承诺 "
                                      f"{item.get('id')} 仍阻塞："
                                      + AUTO_LEDGER_MARK
                                      + "；须 adjudicate 对账处置"
                                      "（证据+独审回执）或 prepare "
                                      "双过后按状态机推进，不许收工"
                                      "即清零"})
                continue
            _finished_seen.add(wid)
            if str(wid).startswith("backfill-") and (
                    str(w.get("name") or "").startswith("补登已交付")
                    or str(w.get("task") or "").startswith("补登已交付")):
                finished_backfill_excluded += 1
                continue
            fin = parse_time(w.get("finishedAt"))
            if fin is not None and (now - fin).total_seconds() \
                    > FINISHED_UNLEDGERED_WINDOW_SEC:
                finished_unledgered_outside += 1
                continue
            finished_unledgered.append(wid)
            when = (f"finishedAt={w.get('finishedAt')}"
                    if fin is not None and fin <= now else
                    f"finishedAt={w.get('finishedAt')}（不可解析或未来时刻，"
                    "无法证明在窗外）")
            alerts.append({
                "type": "finished登记无账", "id": wid,
                "detail": f"workers-live 登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）已 finished"
                          f"（{when}，24 小时窗内）但账本无对应承诺："
                          "收工不消欠账，须正规补账（add+任务书四要素，"
                          "prepare 被预检挡迁阻塞留痕勿重复派发）或核明"
                          "为补登已交付后按双条件标记"})
            continue
        if state == "expired":
            # 盲区一（稳定收口10）：登记无 finishedAt 且心跳过期
            # （>ttl 或无心跳）必须报警点名，旧口径只查新鲜在跑路，
            # 过期未收工路（如 xu16-a）漏报。已 finished 不报；
            # 被账本在跑承诺引用者已由「心跳过期-在跑无活心跳」
            # 点名，不重复报；无账/引用非在跑者在此点名。
            if wid in _expired_seen:
                continue
            _expired_seen.add(wid)
            expired_unfinished.append(wid)
            if any(i.get("状态") == "在跑" for i in refs.get(wid, [])):
                continue
            hb = parse_time(w.get("heartbeatAt") or w.get("startedAt"))
            age = (f"，心跳已过期约 "
                   f"{int((now - hb).total_seconds() // 60)} 分钟"
                   if hb is not None else "，无可解析心跳")
            ref_desc = ("账本无对应承诺" if wid not in refs else
                        "账本引用状态=" + "、".join(
                            f"{i.get('id')}:{i.get('状态')}"
                            for i in refs[wid]))
            alerts.append({
                "type": "登记过期未收工", "id": wid,
                "detail": f"workers-live 登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）无 "
                          f"finishedAt、心跳={w.get('heartbeatAt')}"
                          f"{age}（>{ttl_sec // 60} 分钟），{ref_desc}："
                          "过期未决不可默认清，须核会话/产物后补 "
                          "finished，或确认真在跑续心跳并补账"})
            continue
        if state != "running":
            continue
        if wid not in refs:
            alerts.append({
                "type": "登记无账", "id": wid,
                "detail": f"workers-live 在跑登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）账本无对应承诺："
                          "绕账本派活或账本漏登，补账或收工"})
        else:
            for item in refs[wid]:
                if item.get("状态") != "在跑":
                    if item.get("开路自动入账") \
                            and item.get("状态") == "阻塞":
                        # 稳定收口19：已有账不误报登记无账；状态
                        # 错位不洗掉，换单独类型+计数持续点名，
                        # prepare 双过迁在跑前一直可见（防假清零）。
                        alerts.append({
                            "type": "开路自动入账待prepare",
                            "id": item.get("id"),
                            "detail": f"登记 {wid} 真在跑（心跳 "
                                      f"{w.get('heartbeatAt')}），账本"
                                      f"承诺 {item.get('id')}「"
                                      f"{item.get('目标')}」为开路自动"
                                      "入账阻塞条目：" + AUTO_LEDGER_MARK
                                      + "；派活方补家族通道跑 "
                                      "dispatch-prepare 双过后迁在跑，"
                                      "未迁前持续点名不洗白"})
                        continue
                    alerts.append({
                        "type": "状态错位", "id": item.get("id"),
                        "detail": f"登记 {wid} 真在跑（心跳 {w.get('heartbeatAt')}），"
                                  f"但账本承诺 {item.get('id')}「{item.get('目标')}」"
                                  f"状态={item.get('状态')} 非在跑：绕账派活或回账"
                                  "漏了，尚书当场核（待派/阻塞/待审/封驳返工/完成"
                                  "撞上在跑登记一律点名）"})
    # 焊账本：未知/领取/投影不一致报警（账本唯一真相，投影只报警不回写）
    if not doc["meta"].get("fingerprint"):
        # 非空账本缺指纹已在载入时拒绝（条件2），此处只剩空旧账本。
        alerts.append({"type": "账本未焊CAS", "id": "",
                       "detail": "空账本 meta 无 fingerprint（旧格式），下一次机制写入将焊上；"
                                 "非空账本缺指纹载入即拒绝，旧账本须 adopt-legacy 显式采纳留痕"})
    for item in doc["commitments"]:
        cid, status = item.get("id"), item.get("状态")
        if status == "未知":
            alerts.append({"type": "未知待裁定", "id": cid,
                           "detail": f"承诺 {cid}「{item.get('目标')}」状态=未知："
                                     "禁止自动重派，只能 adjudicate 对账裁定后迁移"})
        if claim_expired(item, now) and status in ("待派", "在跑"):
            alerts.append({"type": "领取过期可回收", "id": cid,
                           "detail": f"承诺 {cid} 领取租约已过期"
                                     f"（{claim_of(item).get('holder')} 至 "
                                     f"{claim_of(item).get('expires_at')}）：可 claim 回收重领，"
                                     "旧 token 已失效"})
        if claim_active(item, now) and status not in ("待派", "在跑"):
            alerts.append({"type": "领取状态错位", "id": cid,
                           "detail": f"承诺 {cid} 状态={status} 却有活跃领取"
                                     f"（{claim_of(item).get('holder')}），账本与领取不一致待核"})
    by_cid = {i.get("id"): i for i in doc["commitments"]}
    proj_dir = Path(ledger_path).expanduser().parent
    rs_path = proj_dir / "relay-status.json"
    if rs_path.exists():
        try:
            rs = json.loads(rs_path.read_text(encoding="utf-8"))
            for cid in rs.get("pending_authorized", []) or []:
                it = by_cid.get(cid)
                if it is None or it.get("状态") not in ("待派", "封驳返工", "阻塞"):
                    alerts.append({"type": "投影不一致-relay-status", "id": cid,
                                   "detail": f"relay-status 投影把 {cid} 列待推进，但账本"
                                             f"状态={it.get('状态') if it else '无此承诺'}："
                                             "以账本为准，跑 relay tick 只读巡检刷新投影"})
        except Exception as e:
            alerts.append({"type": "投影不可读-relay-status", "id": "",
                           "detail": f"relay-status.json 不可解析（{e}），以账本为准报警不静默"})
    rstate_path = proj_dir / "relay-state.json"
    if rstate_path.exists():
        try:
            rstate = json.loads(rstate_path.read_text(encoding="utf-8"))
            for pid, pkt in (rstate.get("packets") or {}).items():
                if not isinstance(pkt, dict) or pkt.get("acked_at"):
                    continue
                cid = pkt.get("commitment_id")
                it = by_cid.get(cid)
                if it is None or it.get("状态") in ("完成", "未知"):
                    alerts.append({"type": "投影不一致-relay-state", "id": cid,
                                   "detail": f"relay-state 旧唤醒包 {pid} 未 ack，但账本"
                                             f"{cid} 状态={it.get('状态') if it else '无此承诺'}："
                                             "以账本为准，该包不得再派，裁定关闭时机制退役"})
        except Exception as e:
            alerts.append({"type": "投影不可读-relay-state", "id": "",
                           "detail": f"relay-state.json 不可解析（{e}），以账本为准报警不静默"})
    running = [w.get("id") for w in workers
               if worker_state(w, now, ttl_sec) == "running"]
    auto_pending = [i.get("id") for i in doc["commitments"]
                    if i.get("开路自动入账") and i.get("状态") == "阻塞"]
    return {
        "schema": "execution-loop-reconcile/v1",
        "at": fmt_time(now),
        "ledger": str(ledger_path), "workers": str(workers_path),
        "commitments": len(doc["commitments"]),
        "ledger_version": int(doc["meta"].get("version", 0)),
        "ledger_fingerprint": doc["meta"].get("fingerprint", ""),
        "ledger_running": [i.get("id") for i in doc["commitments"]
                           if i.get("状态") == "在跑"],
        "workers_running": running,
        "workers_expired_unfinished": expired_unfinished,
        "workers_finished_unledgered": finished_unledgered,
        "finished_unledgered_window_hours":
            FINISHED_UNLEDGERED_WINDOW_SEC // 3600,
        "finished_unledgered_outside_window_count":
            finished_unledgered_outside,
        "finished_backfill_excluded_count": finished_backfill_excluded,
        "batches": len(_batches_of(doc)),
        "batches_open": [b.get("batch_id") for b in _batches_of(doc)
                         if isinstance(b, dict)
                         and b.get("状态") != "已收口"],
        "batch_supervisor_alert_count": len(batch_alerts),
        "auto_ledger_pending_prepare_count": len(auto_pending),
        "auto_ledger_pending_prepare_ids": auto_pending,
        "alerts": alerts,
        "ok": not alerts,
        "note": "事后对账检出并告警（宿主回合钩子未接通，不称事前拦截）；"
                "在跑只认登记+心跳≤10分钟；无 finishedAt 且心跳过期"
                "登记逐路点名（登记过期未收工），不默认清；finished "
                "无账 24 小时窗内逐条报 finished登记无账不自消，窗外"
                f"历史 {finished_unledgered_outside} 条不逐条报（计数明标，"
                "窗外不报≠已补账），补登已交付双条件豁免 "
                f"{finished_backfill_excluded} 条（计数明标）；"
                f"开路自动入账阻塞待 prepare {len(auto_pending)} 条"
                "（单独计数明标，登记真在跑逐条报开路自动入账"
                "待prepare、已 finished 报开路自动入账待处置，"
                "不报登记无账亦不洗状态错位）。",
    }
