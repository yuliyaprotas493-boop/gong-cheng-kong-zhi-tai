"""execution_loop_supervisor_alerts.py — execution_loop.py 第十五刀
抽出的监督报警簇（外审修复22）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_supervisor_alerts.py 先锁定现行为）：
batch_supervisor_alerts 监督心跳覆盖判定唯一实现（reconcile 与
succession_probe 共用，不双判：成员不存在/疑似卡死/三方未登记·
同人·兼任/监督中断/心跳过期/首次检查逾期/核验新鲜度/监督无登记·
登记过期，已收口不报）+ _batches_of/find_batch/
_batch_member_conflicts 兼任校验 + 常量 BATCH_STATUSES/
CHECK_FUTURE_TOLERANCE_SEC。依赖仅已切 helpers（fmt_time/
parse_time）/workers（HEARTBEAT_TTL_SEC/worker_state）/
record_guard（find_item）/quota（worker_ids_of）+
supervisor_liveness.assess_member（原文件同名 import
_liveness_assess），不读可变全局、无账本写、无文件写。批次门簇
本刀仍避开：_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global
重绑，整簇搬走必漂移，留专项；本簇 _batches_of 虽被批次门函数
调用，但经 execution_loop re-export 同一对象，门函数本身不搬、
行为不变。execution_loop import re-export 全部原名，原入口与
外部 import 路径不变。本模块不反向 import execution_loop，无循环
导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响
本模块内部互调（batch_supervisor_alerts 调 _batches_of/
_batch_member_conflicts、find_batch 调 _batches_of 均走本模块
命名空间）；全仓 grep 零此类打桩/重绑点（外部引用仅
succession_probe 经 el.batch_supervisor_alerts 调用与原文件内部
调用，同前十四刀口径）。日后打桩须打本模块路径并断言补丁生效。
"""
from execution_loop_helpers import fmt_time, parse_time
from execution_loop_quota import worker_ids_of
from execution_loop_record_guard import find_item
from execution_loop_workers import HEARTBEAT_TTL_SEC, worker_state
from supervisor_liveness import assess_member as _liveness_assess


CHECK_FUTURE_TOLERANCE_SEC = 60  # 核验时刻超 now 容差报未来异常（指南落地8返工）

BATCH_STATUSES = ("进行中", "已收口", "监督中断")

def _batches_of(doc):
    b = doc.get("batches") if isinstance(doc, dict) else None
    return b if isinstance(b, list) else []

def find_batch(doc, batch_id):
    for b in _batches_of(doc):
        if isinstance(b, dict) and b.get("batch_id") == batch_id:
            return b
    return None

def _batch_member_conflicts(doc, member_ids, sup_id, role):
    """兼任校验：监督/接替真 id 不得等于成员登记id/承诺id/负责席/
    审查席（§4.3 不得兼任本批施工/审查；席位名与真 id 同串亦拦，
    保守误拦明标，换真 id 即可）。返回冲突说明列表。"""
    out = []
    for cid in member_ids:
        it = find_item(doc, cid)
        if it is None:
            continue
        ids = set(worker_ids_of(it)) | {str(cid),
                                        str(it.get("负责席") or ""),
                                        str(it.get("审查席") or "")}
        if sup_id in ids:
            out.append(f"{role}真id {sup_id} 与成员 {cid} 的登记id/承诺id/"
                       "负责席/审查席冲突（兼任施工/审查）")
    return out

def batch_supervisor_alerts(doc, workers_by_id, now,
                            ttl_sec=HEARTBEAT_TTL_SEC):
    """监督心跳覆盖判定唯一实现（reconcile 与 succession_probe 共用，
    不双判）：进行中/监督中断批次逐批核——成员承诺不存在、心跳过期
    （>ttl 同 10 分钟口径）、首次检查逾期（指南落地4返工条件1：
    与心跳新鲜度解耦，期限已过且逐路核验记录为空即报，只处置的
    新鲜心跳压不住，有心跳文案点名「有心跳无核验」）、监督真 id
    无 workers 登记/登记过期/已 finished。指南落地8 增：尚书/太子
    真 id 未登记（旧批次兼容明标）/三方同人/尚书太子兼任成员报警；
    已有核验且最近核验 >ttl 报「监督核验过期」（只处置新鲜心跳
    压不住，无核验归首次逾期不重复，时刻不可解析报异常不报过期，
    恰 ttl 不报）。已收口不报。
    心跳新鲜只证监督在岗核验，不证成员进展（假进展口径不破）；
    报警分型：监督失联=机制/处置问题须接替，成员不存在=账本契约
    缺口，文案分开不混报。返回 alerts [{type,id,detail}]。
    监督存活规格（2026-12-19）：进行中批次成员另过
    supervisor_liveness.assess_member 实际动作判定（只认 workers
    startedAt/finishedAt、证据文件 mtime、账本更新时间；成员
    heartbeatAt 新鲜与任务/状态自报文字一律不作进展证据），
    静默超同 fn 历史代理阈值报「批次成员疑似卡死」；finished
    短路仅全部 worker finished 且无晚于最晚 finishedAt+60 秒的
    更新/证据动作（刑部审条件1返工，旧 finished 不掩盖真卡死），
    空状态判 unknown 不适用非 fail-closed（条件2）；unknown
    不报警（缺口由成员不存在/无登记既有报警点名），监督中断
    批次不判成员存活（已有专报警，恢复进行中后再判），已收口
    不报。reconcile 与探针共用本函数不双判。"""
    alerts = []
    by_cid = {i.get("id"): i for i in doc.get("commitments", [])
              if isinstance(i, dict)}
    for batch in _batches_of(doc):
        if not isinstance(batch, dict):
            alerts.append({"type": "批次记录畸形", "id": "",
                           "detail": f"batches 条目不是对象：{batch!r:.80}，"
                                     "账本批次记录损坏待人工对账"})
            continue
        bid = batch.get("batch_id")
        status = batch.get("状态")
        if status == "已收口":
            continue
        sup = batch.get("监督真id")
        if status not in ("进行中", "监督中断"):
            alerts.append({"type": "批次状态非法", "id": bid,
                           "detail": f"批次 {bid} 状态={status!r} 不在"
                                     f"{'/'.join(BATCH_STATUSES)}，待人工对账"})
            continue
        absent = [c for c in (batch.get("成员承诺ids") or [])
                  if c not in by_cid]
        if absent:
            alerts.append({"type": "批次成员不存在", "id": bid,
                           "detail": f"批次 {bid}（监督 {sup}）成员承诺"
                                     f"不在账本：{'、'.join(map(str, absent))}"
                                     "（账本契约缺口，补账或修批次记录，"
                                     "不默认清）"})
        # 监督存活规格：进行中批次成员实际动作判定（只认系统留痕，
        # 心跳新鲜不救、自报不算）；疑似卡死逐成员点名报警，
        # unknown 不报（既有缺口报警管），不破坏既有报警口径。
        if status == "进行中":
            _all_workers = list((workers_by_id or {}).values())
            for _cid in (batch.get("成员承诺ids") or []):
                if _cid not in by_cid:
                    continue
                _lv = _liveness_assess(by_cid[_cid], workers_by_id,
                                       _all_workers, now)
                if _lv["verdict"] != "suspected_stuck":
                    continue
                _base_note = (
                    f"基线=同 fn（{_lv['fn']}）历史总时长 p90="
                    f"{_lv['baseline_p90_sec']} 秒、样本 "
                    f"{_lv['baseline_samples']} 条（代理口径非真动作间隔）"
                    if _lv["baseline"] == "history_p90" else
                    f"基线=insufficient（同 fn（{_lv['fn']}）历史样本 "
                    f"{_lv['baseline_samples']} 条不足，默认阈值）")
                alerts.append({
                    "type": "批次成员疑似卡死", "id": bid,
                    "detail": f"批次 {bid}（监督 {sup}）成员 {_cid}"
                              f"（登记 {'/'.join(_lv['worker_ids']) or '无'}）"
                              f"疑似卡死：最后实际动作={_lv['last_action']}"
                              f"（{_lv['last_action_source']}），安静 "
                              f"{_lv['quiet_sec']} 秒超阈值 "
                              f"{_lv['threshold_sec']} 秒，{_base_note}；"
                              f"成员心跳={_lv['heartbeat_at'] or '无'} "
                              "心跳新鲜不救、任务/状态自报不算进展"
                              "（只认 startedAt/finishedAt/证据 mtime/"
                              "账本更新时间）：监督当场核成员会话与落盘，"
                              "真在干须落证据/迁账本留痕，无回应按升级"
                              f"条件（{batch.get('升级条件')}）处置/换人"})
        # 指南落地8+返工条件2 三方：未登记明标（旧批次兼容不判
        # 损坏）；同人/兼任对已登记的每一方恒查（不进未登记
        # else，半登记同人照报），接替人纳入同人/兼任判定
        # （占位「待尚书另行登记」除外），报警兜旧账/接替塌陷。
        shang = str(batch.get("尚书真id") or "").strip()
        taizi = str(batch.get("太子真id") or "").strip()
        succ = str(batch.get("失联接替人") or "").strip()
        if succ == "待尚书另行登记":
            succ = ""
        if not shang or not taizi:
            alerts.append({"type": "批次三方未登记", "id": bid,
                           "detail": f"批次 {bid} 尚书/太子真id未登记"
                                     f"（尚书={shang or '未登记'}，太子="
                                     f"{taizi or '未登记'}，监督={sup}）："
                                     "三方不同人未核，旧批次兼容运行，"
                                     "新批次 batch-register 须给 "
                                     "--shangshu/--taizi 真id，旧批次"
                                     "借 supervisor-handover 补登记/"
                                     "补齐空缺一方处置"})
        parties = [(r, v) for r, v in
                   (("尚书", shang), ("监督", str(sup or "").strip()),
                    ("太子", taizi), ("接替人", succ)) if v]
        dup = [f"{a}与{b}同人（{x}）"
               for i, (a, x) in enumerate(parties)
               for b, y in parties[i + 1:] if x == y]
        if dup:
            alerts.append({"type": "批次三方同人", "id": bid,
                           "detail": f"批次 {bid} 三方互异被破："
                                     + "；".join(dup)
                                     + "，尚书当场换人对账，"
                                     "不默认清"})
        for role, pid in (("尚书", shang), ("太子", taizi),
                          ("接替人", succ)):
            if not pid:
                continue
            for c in _batch_member_conflicts(
                    doc, batch.get("成员承诺ids") or [], pid, role):
                alerts.append({"type": "批次三方兼任", "id": bid,
                               "detail": f"批次 {bid} {c}，"
                                         "尚书当场换人对账"})
        hb = parse_time(batch.get("心跳时间戳"))
        first_check = parse_time(batch.get("首次检查期限"))
        checks = batch.get("逐路核验记录") or []
        if status == "监督中断":
            alerts.append({"type": "监督中断待恢复", "id": bid,
                           "detail": f"批次 {bid} 监督中断（现任接替人 "
                                     f"{sup} 尚未首个心跳恢复，处置记录见"
                                     "账本同一批次记录）：接替人立即逐路"
                                     "核验发 supervisor-heartbeat，不得"
                                     "假报监督正常"})
        elif hb is not None and (now - hb).total_seconds() > ttl_sec:
            alerts.append({"type": "监督心跳过期", "id": bid,
                           "detail": f"批次 {bid} 监督 {sup} 心跳="
                                     f"{batch.get('心跳时间戳')} 已过期约 "
                                     f"{int((now - hb).total_seconds() // 60)} "
                                     f"分钟（>{ttl_sec // 60} 分钟）：查监督"
                                     "会话/落盘，无回应按升级条件"
                                     f"（{batch.get('升级条件')}）安排接替人 "
                                     f"{batch.get('失联接替人')} 接替"})
        # 条件1：首次逾期与心跳新鲜度解耦独立判定（不进 elif 链）——
        # 每 9 分钟只带处置的新鲜心跳压不住逾期；有核验记录才不报。
        if first_check is not None and first_check < now and not checks:
            hb_note = (f"有心跳无核验（心跳={batch.get('心跳时间戳')}，"
                       "只处置心跳不算逐路核验）" if hb is not None
                       else "无逐路核验记录/心跳")
            alerts.append({"type": "监督首次检查逾期", "id": bid,
                           "detail": f"批次 {bid} 监督 {sup} 首次检查期限 "
                                     f"{batch.get('首次检查期限')} 已过且"
                                     f"{hb_note}：监督未逐路核验或失联，"
                                     "当场催办逐路核验，无回应按升级条件"
                                     f"（{batch.get('升级条件')}）安排接替人 "
                                     f"{batch.get('失联接替人')} 接替"})
        # 指南落地8 核验新鲜度：已有核验且最近核验 >ttl 即报，
        # 与心跳新鲜度解耦（只处置心跳保鲜压不住核验过期）；
        # 无核验归首次逾期不重复报，时刻全不可解析报异常。
        if checks:
            ats_all = [parse_time(c.get("at")) for c in checks
                       if isinstance(c, dict)]
            ats_all = [a for a in ats_all if a is not None]
            if not ats_all:
                alerts.append({"type": "监督核验时刻不可解析", "id": bid,
                               "detail": f"批次 {bid} 监督 {sup} 逐路"
                                         "核验记录时刻全不可解析，核验"
                                         "新鲜度无法核：监督立即补逐路"
                                         "核验发 supervisor-heartbeat，"
                                         "账本记录待人工对账"})
            # 返工条件3：未来核验时刻超容差报异常且不参与过期
            # 判定（先剔除再取 max，其余按原口径判过期），未来
            # 多久不许压住过期报警；容差内（时钟漂移）不误报。
            future = [a for a in ats_all
                      if (a - now).total_seconds()
                      > CHECK_FUTURE_TOLERANCE_SEC]
            if future:
                alerts.append(
                    {"type": "监督核验时刻在未来", "id": bid,
                     "detail": f"批次 {bid} 监督 {sup} 逐路核验时刻"
                               f"在未来：最近未来核验="
                               f"{fmt_time(max(future))} 超 now 容差 "
                               f"{CHECK_FUTURE_TOLERANCE_SEC} 秒"
                               "（--now 误填/时钟漂移/手填），该时刻"
                               "不参与核验过期判定：监督核时钟后立即"
                               "补逐路核验发 supervisor-heartbeat，"
                               "账本记录待人工对账"})
            ats = [a for a in ats_all
                   if (a - now).total_seconds()
                   <= CHECK_FUTURE_TOLERANCE_SEC]
            if ats and int((now - max(ats)).total_seconds()) > ttl_sec:
                # 整秒判：时刻落盘秒精度，恰 ttl 分钟不报（微秒截断
                # 不误报），超过 ttl 整秒才报。
                alerts.append({"type": "监督核验过期", "id": bid,
                               "detail": f"批次 {bid} 监督 {sup} 最近"
                                         f"逐路核验={fmt_time(max(ats))} "
                                         f"已过期约 {int((now - max(ats)).total_seconds() // 60)} "
                                         f"分钟（>{ttl_sec // 60} 分钟，"
                                         "心跳新鲜不算核验）：监督立即"
                                         "逐路核验覆盖全部成员或明标"
                                         "未覆盖，无回应按升级条件"
                                         f"（{batch.get('升级条件')}）"
                                         "安排接替人 "
                                         f"{batch.get('失联接替人')} 接替"})
        w = (workers_by_id or {}).get(sup)
        if w is None:
            alerts.append({"type": "监督无登记", "id": bid,
                           "detail": f"批次 {bid} 监督真id {sup} 在 "
                                     "workers-live 无登记：监督未真开工或"
                                     "登记漏了，补登记或换监督（心跳文本"
                                     "不替代真登记）"})
        elif worker_state(w, now, ttl_sec) != "running":
            alerts.append({"type": "监督登记过期", "id": bid,
                           "detail": f"批次 {bid} 监督真id {sup} 登记状态="
                                     f"{worker_state(w, now, ttl_sec)} 心跳="
                                     f"{w.get('heartbeatAt')}：登记过期/"
                                     "已结束下批次心跳不作在岗证据，核"
                                     "监督会话后补登记心跳或接替"})
    return alerts
