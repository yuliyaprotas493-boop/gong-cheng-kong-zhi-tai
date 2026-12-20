#!/usr/bin/env python3
"""告警定时接线准备（加速学习15）：探针定时 emit + 每日 summary/deliver。

确定性、零模型。本程序是宿主 cron 的唯一调用面（草案见
docs/告警定时接线-宿主草案.md），只做三件事，全部复用
learning_alarms.py 的校验/去重/锁/outbox/deliver，不另起账本：

- probe-tick：读确定性探针源（quota-live / health-live /
  freshness-live / relay-status / seat-bindings / tasks-live /
  learning/routine-log），越阈值 emit 告警；源恢复时自动 resolve
  本程序探针名下旧告警（读数更新亦关旧读数条），不关人工告警。
  自动关走 learning_alarms CAS 条件关闭（指南落地34，快照
  count/last_seen/reopen_count 锁内比对）：changed 指 CAS 比对
  不符（快照后记录被改动，如 duplicate/reopen）而非本轮关闭了
  什么，此形不误关、计 auto_resolve_skipped 明标 changed 并
  附 cas_mismatch=true，下轮新快照重试；changed 与
  already_resolved 双真（比对不符且现已他人关闭）明标
  changed_already_resolved，不误称未关闭/下轮重试（指南39）；
  invalid
  >0 另 emit 稳定指纹 critical 升级告警（指南落地37，去重只
  更新 count，invalid 消失且源全可读时自动关升级条）。
  指纹去重沿用 learning_alarms（同探针同读数只更新 count/last_seen）；
  停更类读数用稳定桶（如 stale>300s）不用精确秒数，防每轮新条刷屏。
  源缺失/损坏本身 emit 一条 source 告警且不自动关其他告警（读不到
  ≠已恢复）；只有 emit/store/state 本身失败才 exit 1。
- daily：每日汇总窗口（默认 Asia/Shanghai 09:05 起，搭 15 分钟巡检
  第一轮触发）summary+deliver 一次；state 文件记 last_daily_date，
  同日重跑幂等跳过。summary 的 --now 固定为当日首次尝试时刻，
  deliver 失败后重试同内容不重复追加汇总卡（指纹幂等），state
  不标完成、下一轮自动重试，不假报送达。
- tick：probe-tick + daily（窗口到才跑）；本轮新发/重开 critical
  （immediate）告警时当次 summary+deliver 升级，不等每日窗口，
  且不冒充当日每日汇总已完成（窗口外不写 last_daily_date）。
  升级 deliver 失败在 state 留 immediate_pending，次轮 tick 只重试
  deliver 既有未投递卡（不重复 summary 追加卡），真投才清标记
  写 last_immediate_delivered_at；重试 delivered_now=0 且坏卡
  被隔离时不写送达时刻，pending 改 quarantine_pending 隔离
  残留明标（计数/reason/时刻），tick 结果与 log 带
  quarantined_count、次轮持续浮现，下一张 summary 卡真投出
  （卡内带隔离提醒）才清除（审查修复5返工条件1）；
  outbox 有未投递卡而无标记时同走重试。额度厂家 ok=false 或
  ok=true 无可读百分比是「读不到」，只记 note、不自动关旧条，
  仅 ok=true 且读到百分比才有权自动关（刑部审加速学习15两条件）。

与巡检第 7 步 learning routine 的先后：routine 先跑（回填/eval），
本程序后跑，才能同轮探到 routine 的 eval 新失败/回填失败；
两者写不同文件（routine-log/candidates vs alarms/outbox/state），
各自 flock，无共享写锁，互斥只靠顺序不靠锁。

退出码：0 成功（含发了告警、每日未到窗口、同日已完成——告警已
落盘即已处置入口，不逐轮刷屏消息）；1 机制失败（store/outbox/
state 损坏、emit 被拒、summary/deliver 失败——保持未投递不假报，
下一轮重试）；2 用法错误。

用法：
  python3 scripts/alarm_schedule.py tick --caller watchdog-cron
  python3 scripts/alarm_schedule.py probe-tick [--data-dir backend/data]
  python3 scripts/alarm_schedule.py daily [--daily-at 09:05] [--force]
隔离/测试：--store/--outbox/--state/--log/--data-dir/--out 全可指
临时目录，--now 可测。宿主 cron 未接线前手动跑 caller=manual，
不冒充无人自动运行（trace log 带 caller 留痕）。
"""
import argparse
import json
import math
import os
import sys
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning_alarms as la  # noqa: E402

SCHEMA_STATE = "alarm-schedule-state/v1"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = REPO_ROOT / "backend" / "data"
DEFAULT_STATE = (REPO_ROOT / "backend" / "data" / "learning"
                 / "alarm-schedule-state.json")
DEFAULT_LOG = (REPO_ROOT / "backend" / "data" / "learning"
               / "alarm-schedule-log.jsonl")

# 阈值（确定性口径，改阈值须同步 docs/告警定时接线-宿主草案.md 表）
QUOTA_WARN_PCT = 10          # 任一 lane 剩余 <=10% warning，<=0 critical
QUOTA_STALE_SEC = 2 * 3600   # quota-live 供给停更（快照链 30 秒级刷新）
HEALTH_STALE_SEC = 300       # 与横幅 at 年龄口径一致（>5 分钟 unknown）
TASKS_STALE_SEC = 300        # 与 snapshot_loop tasks 过期口径一致
SEAT_BINDINGS_STALE_SEC = 26 * 3600  # 与派活预检真相源过期口径一致
ROUTINE_STALE_SEC = 3600     # routine 搭 15 分钟巡检，>1 小时未跑即停更
# 提速3倍-B 账本积压上限（统筹定数建议，改数只改此两常量）：
# AUTO 阻塞 24 = 批上限 8 × 3 审查道（门下/刑部/条件复核）在途
# 上限；稳态每周期关闭须 ≥ 新开路，超 24 即处置速度落后增速。
# 坏回执 0 容差：receipts 目录内不可解析 .json 即脏数据，须逐条
# 归因（改名归位/重签），不设容差掩盖。探针复用 auto_backlog
# triage+cap_probe（阈值注入式，路3 已落地），不另设分类口径。
CAP_AUTO_BLOCKED = 24
CAP_BAD_RECEIPTS = 0
# 指南落地37：invalid 快照自动升级告警的合成探针名（稳定指纹去重）
INVALID_SNAPSHOT_PROBE = "alarm-schedule-invalid-snapshot"
# 指南落地40：升级条自身快照畸形的二级 meta 升级探针名（有界不递归，
# meta 自身畸形只明标 skipped invalid，不再三级升级）
INVALID_SNAPSHOT_META_PROBE = "alarm-schedule-invalid-snapshot-meta"


class SourceError(Exception):
    """探针源缺失/损坏：emit source 告警，不自动关旧告警。"""


def parse_ts(raw):
    if not raw:
        return None
    try:
        return la.parse_time(raw, "timestamp")
    except la.Reject:
        return None


def age_sec(at, ts_raw):
    ts = parse_ts(ts_raw)
    if ts is None:
        return None
    return (at - ts).total_seconds()


def read_json(path):
    if not path.is_file():
        raise SourceError(f"{path.name} 不存在")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise SourceError(f"{path.name} 读不到/不是合法 JSON（{exc}）")
    if not isinstance(doc, dict):
        raise SourceError(f"{path.name} 不是 JSON 对象")
    return doc


def alarm(probe, reading, threshold, category, needs, severity="warning",
          immediate=False, auto_handled="无（探针只报事实，未自动处置）"):
    return {"probe": probe, "reading": reading, "threshold": threshold,
            "category": category, "severity": severity,
            "immediate": immediate, "auto_handled": auto_handled,
            "needs": needs}


# ---------------------------------------------------------------- 探针层
# 每个探针返回 (alarms, owned_probes, notes)；owned_probes 是本源
# 本轮成功读到时有权自动关旧条的探针名集合（含本轮已恢复的）。
# 源读不到抛 SourceError，调用方 emit source 告警且不关任何旧条。

def probe_quota(data_dir, at):
    doc = read_json(data_dir / "quota-live.json")
    alarms, owned, notes = [], set(), []
    age = age_sec(at, doc.get("generatedAt") or doc.get("fetched_at"))
    owned.add("quota-live-stale")
    if age is None or age > QUOTA_STALE_SEC:
        alarms.append(alarm(
            "quota-live-stale", f"stale>{QUOTA_STALE_SEC}s",
            f"age<={QUOTA_STALE_SEC}s", "quota",
            "户部核 quota 唯一写者链（hud/quota.py→quota-sync）为何停更",
            severity="critical", immediate=True,
            auto_handled=f"探针读数：generatedAt 年龄 "
                         f"{'不可解析' if age is None else f'{int(age)}s'}"))
    pending = doc.get("pending") or {}
    for row in doc.get("providers") or []:
        if not isinstance(row, dict) or not row.get("provider"):
            continue
        provider = str(row["provider"])
        # glm 沿用既有人工告警探针名+读数口径（glm-week-quota/0），
        # 首轮 tick 只更新 count 不另建第二条同事实告警。
        probe = "glm-week-quota" if provider == "glm" \
            else f"{provider}-quota"
        if not row.get("ok"):
            # 待注册/未真通厂家明标跳过，不建永久告警（不编数）；
            # ok=false 是「读不到」不是「已恢复」，不计入 owned，
            # 无权自动关该厂家已有告警（刑部审加速学习15条件1）。
            notes.append(f"{provider} ok=false"
                         f"{'（pending 待注册）' if provider in pending else ''}"
                         "，跳过不告警、不关旧条")
            continue
        pcts = []
        for lane in row.get("lanes") or []:
            if not isinstance(lane, dict):
                continue
            for key in ("remain_pct", "remain_week_pct", "remain_5h_pct"):
                if isinstance(lane.get(key), (int, float)) \
                        and not isinstance(lane.get(key), bool):
                    pcts.append(float(lane[key]))
        if not pcts:
            # 同 ok=false：无读数≠已恢复，不计入 owned 不关旧条。
            notes.append(f"{provider} ok=true 但无可读剩余百分比，"
                         "跳过、不关旧条")
            continue
        # 仅 ok=true 且真读到百分比才有权自动关旧条（恢复/读数更新）。
        owned.add(probe)
        worst = min(pcts)
        if worst <= QUOTA_WARN_PCT:
            reading = str(int(worst)) if worst == int(worst) else str(worst)
            alarms.append(alarm(
                probe, reading, str(QUOTA_WARN_PCT), "quota",
                f"户部核 {provider} 额度重置时间与备用通道换绑"
                f"（最差 lane 剩余 {worst:g}%）",
                severity="critical" if worst <= 0 else "warning",
                immediate=worst <= 0,
                auto_handled="探针只报事实；换绑走既有额度管线，"
                             "本程序未自动换绑"))
    return alarms, owned, notes


def probe_health(data_dir, at):
    doc = read_json(data_dir / "health-live.json")
    alarms, owned, notes = [], {"health-live-stale"}, []
    age = age_sec(at, doc.get("at") or doc.get("generated_at"))
    if age is None or age > HEALTH_STALE_SEC:
        alarms.append(alarm(
            "health-live-stale", f"stale>{HEALTH_STALE_SEC}s",
            f"age<={HEALTH_STALE_SEC}s", "other",
            "尚书核 health 供给链（watchdog→publish-sources→publish_web）",
            severity="critical", immediate=True,
            auto_handled=f"探针读数：at 年龄 "
                         f"{'不可解析' if age is None else f'{int(age)}s'}"))
    lines = doc.get("lines") or {}
    if isinstance(lines, dict):
        for name, line in sorted(lines.items()):
            probe = f"health-{name}"
            owned.add(probe)
            if isinstance(line, dict) and line.get("ok") is False:
                alarms.append(alarm(
                    probe, "ok=false", "ok=true", "other",
                    f"尚书核 health 线 {name} 为何不通"
                    f"（state={line.get('state')}）"))
    return alarms, owned, notes


def probe_freshness(data_dir, at):
    doc = read_json(data_dir / "freshness-live.json")
    alarms, owned, notes = [], set(), []
    for check in doc.get("checks") or []:
        if not isinstance(check, dict) or not check.get("name"):
            continue
        probe = f"freshness-{check['name']}"
        owned.add(probe)
        if check.get("level") == "error":
            alarms.append(alarm(
                probe, "level=error", "level!=error", "other",
                f"尚书核 freshness {check['name']} 供给为何 error",
                severity="critical", immediate=True,
                auto_handled=f"探针读数：{check.get('detail') or '无 detail'}"))
        elif check.get("level") == "warn":
            notes.append(f"freshness {check['name']} warn，只记录不告警")
    return alarms, owned, notes


def probe_relay(data_dir, at):
    doc = read_json(data_dir / "relay-status.json")
    alarms, owned, notes = [], set(), []
    for key, label in (("ledger_corrupt", "账本损坏"),
                       ("state_corrupt", "relay-state 损坏"),
                       ("kill_switch_on", "kill switch 开启")):
        probe = f"relay-{key.replace('_', '-')}"
        owned.add(probe)
        if doc.get(key):
            alarms.append(alarm(
                probe, f"{key}=true", f"{key}=false", "other",
                f"尚书/Muse 处置 relay {label}（巡检第5/6步口径，"
                "未知不重派、坏账本停派）",
                severity="critical", immediate=True))
    owned.add("relay-unknown")
    unknown = doc.get("unknown_ids") or []
    if unknown:
        alarms.append(alarm(
            "relay-unknown", "unknown>0", "unknown=0", "other",
            "尚书对未知条目 adjudicate 对账裁定，不重派"
            f"（当前 {len(unknown)} 条）"))
    return alarms, owned, notes


def probe_seat_bindings(data_dir, at):
    doc = read_json(data_dir / "seat-bindings.json")
    alarms, owned, notes = [], {"seat-bindings-stale"}, []
    age = age_sec(at, doc.get("generatedAt"))
    if age is None or age > SEAT_BINDINGS_STALE_SEC:
        alarms.append(alarm(
            "seat-bindings-stale", f"stale>{SEAT_BINDINGS_STALE_SEC}s",
            f"age<={SEAT_BINDINGS_STALE_SEC}s", "staffing",
            "中书/尚书核席位绑定真相源为何未重生成（预检会拦派活）",
            auto_handled=f"探针读数：generatedAt 年龄 "
                         f"{'不可解析' if age is None else f'{int(age)}s'}"))
    return alarms, owned, notes


def probe_tasks(data_dir, at):
    doc = read_json(data_dir / "tasks-live.json")
    alarms, owned, notes = [], {"tasks-live-stale", "tasks-live-error"}, []
    age = age_sec(at, doc.get("generatedAt"))
    if age is None or age > TASKS_STALE_SEC:
        alarms.append(alarm(
            "tasks-live-stale", f"stale>{TASKS_STALE_SEC}s",
            f"age<={TASKS_STALE_SEC}s", "other",
            "尚书核 tasks-live 供给（snapshot_loop 2e 步）为何停更",
            severity="critical", immediate=True,
            auto_handled=f"探针读数：generatedAt 年龄 "
                         f"{'不可解析' if age is None else f'{int(age)}s'}"))
    if doc.get("state") == "error":
        alarms.append(alarm(
            "tasks-live-error", "state=error", "state!=error", "other",
            "尚书核 tasks-live 投影 error 原因（账本指纹/投影形状）",
            severity="critical", immediate=True,
            auto_handled=f"探针读数：reason={doc.get('reason') or '未明标'}"))
    return alarms, owned, notes


def probe_routine(data_dir, at):
    path = data_dir / "learning" / "routine-log.jsonl"
    if not path.is_file():
        raise SourceError("learning/routine-log.jsonl 不存在")
    # 只读末行：历史坏行（含历史非 UTF-8 行）不毒化本探针；按字节
    # \n 切行（U+2028 不拆行），只 strict 解码最后非空行，末行非
    # UTF-8/深嵌套收口 SourceError 点名不抛栈（审查修复3返工条件1：
    # 原整文件 read_text strict 解码使历史非法 UTF-8 行每轮毒化，
    # 与只读末行口径矛盾）。空白行沿用 str.strip 语义：自尾向前
    # 逐行试解码，解码后纯空白（含 NBSP/全角空格）跳过，解码失败
    # 的行即最后非空行、报 SourceError 不再向前找好行洗白。
    last_line = None
    for raw in reversed(path.read_bytes().split(b"\n")):
        if not raw.strip():
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SourceError(
                f"routine-log 末行不是合法 UTF-8（{exc}）")
        if text.strip():
            last_line = text
            break
    if last_line is None:
        raise SourceError("learning/routine-log.jsonl 为空")
    try:
        last = json.loads(last_line)
    except (ValueError, RecursionError) as exc:
        raise SourceError(f"routine-log 末行不是合法 JSON（{exc}）")
    if not isinstance(last, dict):
        raise SourceError("routine-log 末行不是对象")
    alarms, notes = [], []
    owned = {"learning-routine-stale", "learning-routine-eval",
             "learning-routine-apply"}
    age = age_sec(at, last.get("at"))
    if age is None or age > ROUTINE_STALE_SEC:
        alarms.append(alarm(
            "learning-routine-stale", f"stale>{ROUTINE_STALE_SEC}s",
            f"age<={ROUTINE_STALE_SEC}s", "skill",
            "吏部/尚书核巡检第7步 learning routine 为何未跑",
            auto_handled=f"探针读数：routine-log 末行年龄 "
                         f"{'不可解析' if age is None else f'{int(age)}s'}"
                         f"，caller={last.get('caller')}"))
    failures = last.get("eval_new_failures") or []
    if failures:
        alarms.append(alarm(
            "learning-routine-eval", "eval_new_failures>0",
            "eval_new_failures=0", "skill",
            "吏部处置 eval 新失败（修锚点或回滚，不删用例凑绿、"
            f"不自写基线；当前 {len(failures)} 条）"))
    errors = last.get("apply_errors") or []
    if errors:
        alarms.append(alarm(
            "learning-routine-apply", "apply_errors>0", "apply_errors=0",
            "memory",
            f"吏部核已审候选回填失败落点/权限（当前 {len(errors)} 条）"))
    return alarms, owned, notes


def probe_auto_backlog(data_dir, at):
    """账本 AUTO 积压/坏回执上限探针（提速3倍-B 接巡检注入）。

    复用 auto_backlog.triage 分类与 cap_probe 阈值判定（唯一口径，
    不另算）；阈值取本文件 CAP_* 常量注入。账本缺失/损坏抛
    SourceError（读不到≠已恢复，不关旧条）。回执目录与 triage
    CLI 默认同口径：仓库 receipts + frontend-20261218/receipts，
    按 data_dir（backend/data）相对推导，隔离测试指临时 data 时
    自动落到临时区同名目录。读数用稳定桶（>上限）防每轮新条
    刷屏，实数写 auto_handled/needs；恢复到上限内自动关旧条。
    """
    ledger = data_dir / "commitments.json"
    if not ledger.is_file():
        raise SourceError("commitments.json 不存在")
    repo_guess = data_dir.parent.parent
    receipt_dirs = [str(repo_guess / "receipts"),
                    str(repo_guess.parent / "frontend-20261218"
                        / "receipts")]
    try:
        import auto_backlog
        r = auto_backlog.triage(
            str(ledger), str(data_dir / "workers-live.json"),
            receipt_dirs, now=at, cap_auto=CAP_AUTO_BLOCKED,
            cap_bad_receipts=CAP_BAD_RECEIPTS)
    except (Exception, SystemExit) as exc:
        raise SourceError(f"auto_backlog triage 读不到（{exc}）")
    alarms, notes = [], []
    owned = {"auto-backlog-cap", "bad-receipts-cap"}
    cp = r["cap_probe"]
    counts = r["counts"]
    detail = (f"AUTO阻塞{r['auto_blocked']}（ready"
              f"{counts['ready_adjudicate']}/conditional"
              f"{counts['conditional_unclosed']}/门下审"
              f"{counts['menxia_review']}/刑部审"
              f"{counts['xingbu_review_supervisor'] + counts['xingbu_review_other']}"
              f"/running{counts['running']}），巡检到期"
              f"{len(r['inspect_overdue'])}，坏回执"
              f"{r['bad_receipt_files']}")
    if "auto_blocked" in cp["exceeded"]:
        alarms.append(alarm(
            "auto-backlog-cap", f"auto_blocked>{CAP_AUTO_BLOCKED}",
            f"auto_blocked<={CAP_AUTO_BLOCKED}", "other",
            "尚书按 auto_backlog triage 排批处置（ready 零新开路"
            "adjudicate、真审批量≥4摊薄、conditional 逐条闭条件），"
            f"当前{detail}",
            auto_handled=f"探针读数：{detail}；阈值来源巡检注入"
                         f"CAP_AUTO_BLOCKED={CAP_AUTO_BLOCKED}"))
    if "bad_receipt_files" in cp["exceeded"]:
        alarms.append(alarm(
            "bad-receipts-cap", f"bad_receipts>{CAP_BAD_RECEIPTS}",
            f"bad_receipts<={CAP_BAD_RECEIPTS}", "other",
            "尚书逐条归因坏回执文件（日志误名改名归位/空文件核"
            f"来源/真回执重签绑定），不盲删；当前{detail}",
            auto_handled=f"探针读数：{detail}；阈值来源巡检注入"
                         f"CAP_BAD_RECEIPTS={CAP_BAD_RECEIPTS}"))
    if not alarms:
        notes.append(f"auto-backlog 上限内：{detail}")
    return alarms, owned, notes


GOVERNANCE_PATROL_STALE_SEC = 2 * 3600  # patrol 搭15分钟巡检, >2h未跑=停更


def probe_governance(data_dir, at):
    """组织防膨胀治理水位探针（波6分片D）：水位阈值唯一口径在
    data_governance.WATER/ARCHIVE_CAP，本探针只 stat 不另设数；
    patrol 状态文件判治理轮转是否停更。超水位/停更 emit 进告警卡，
    恢复自动关。状态文件缺失/损坏按停更报警（不抛 SourceError，
    水位部分仍可读、旧水位条照常可关）。
    波8分片A P0-1/3：import 失败转 SourceError 隔离（run_probe_tick
    只捕 SourceError，裸抛会拖垮整轮自动关）；读 ensure-loops
    尾行监控 governanceError/异常 exit/尾行损坏直发
    governance-error（exit=1 是水位报警已由 governance-water
    覆盖不双报；exit=2 已在运行，连续3轮才报卡死）；急停
    （env CONSOLE_GOVERNANCE=0 或 ensure 尾行 governanceSkipped
    is True）抑制 patrol-stale 误报；只判 ensure 模式尾行。"""
    try:
        import data_governance as dg
    except Exception as exc:
        raise SourceError(f"data_governance import 失败（{exc}）")
    alarms, notes = [], []
    owned = {"governance-water", "governance-patrol-stale",
             "governance-error", "governance-apply-overdue",
             "governance-backup-incomplete"}
    over = []
    for rel, cap in dg.WATER.items():
        p = data_dir / rel
        size = p.stat().st_size if p.is_file() else 0
        if size > cap:
            over.append(f"{rel} {size // 1024}KB>{cap // 1024}KB")
    archive = data_dir / "archive"
    archive_bytes = sum(f.stat().st_size for f in archive.rglob("*")
                        if f.is_file()) if archive.is_dir() else 0
    if archive_bytes > dg.ARCHIVE_CAP:
        over.append(f"archive/ {archive_bytes // 1048576}MB"
                    f">{dg.ARCHIVE_CAP // 1048576}MB")
    if over:
        alarms.append(alarm(
            "governance-water", "over:" + ",".join(
                o.split(" ")[0] for o in over),
            "全部文件<=水位", "other",
            "尚书核治理轮转（data_governance.py patrol 每日自动轮转；"
            "commitments/tasks/sessions 超限须账本正规迁移/投影瘦身，"
            f"不手改）；当前 {'; '.join(over)}",
            auto_handled="探针读数：" + "; ".join(over)))
    state_path = archive / ".governance-state.json"
    last = None
    last_apply = None
    apply_state_err = None
    _state = {}
    try:
        _state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(_state, dict):
            _state = {}
            apply_state_err = "governance state 非对象"
    except Exception:
        _state = {}
    try:
        if isinstance(_state.get("last_patrol_at"), bool):
            raise ValueError("bool 时间戳")
        last = float(_state.get("last_patrol_at"))
        if not math.isfinite(last):
            last = None
    except Exception:
        last = None
    # 波9独审必改2：last_apply 缺失/0/NaN/脏串不得静默漏报
    _raw_apply = _state.get("last_apply_at")
    try:
        if isinstance(_raw_apply, bool):
            raise ValueError("bool 时间戳")
        _v = float(_raw_apply)
        if math.isfinite(_v) and _v > 0:
            last_apply = _v
        elif apply_state_err is None:
            apply_state_err = f"last_apply_at 非法: {_raw_apply!r}"
    except Exception:
        if apply_state_err is None:
            apply_state_err = f"last_apply_at 非法: {_raw_apply!r}"
    age = None if last is None else at.timestamp() - last
    # --- 波8分片A P0-3：ensure 尾行执行结果监控 ---
    # 复审封驳改法2: 先滤空行再取末3行; 逐行判 dict; exit 须
    # type is int (bool 不放行); governance 键在但非法=报错不掩盖;
    # 仅键缺失且 governanceSkipped is True 才判
    # 急停抑制 stale。
    gov_err = None
    stopped = os.environ.get("CONSOLE_GOVERNANCE") == "0"
    tail_rows = []
    try:
        raw = (data_dir / "ensure-loops.jsonl").read_bytes()[-262144:]
        lines = [ln for ln in
                 raw.decode("utf-8", "replace").splitlines()
                 if ln.strip()]
        for ln in lines[-20:]:
            tail_rows.append(json.loads(ln))
        # 只判 ensure 模式行 (check-only 只读不跑治理, 不误报);
        # 非 dict 行仍算损坏直报
        if not tail_rows or not all(isinstance(r, dict)
                                    for r in tail_rows):
            gov_err = "ensure尾行缺失/非对象"
        else:
            tail_rows = [r for r in tail_rows
                         if r.get("mode") == "ensure"][-3:]
            if not tail_rows:
                gov_err = "ensure尾行无 ensure 模式记录"
    except Exception as exc:
        gov_err = f"ensure尾行读不到/损坏（{exc}）"
    if gov_err is None:
        row = tail_rows[-1]
        if row.get("governanceError"):
            gov_err = f"governanceError: {row['governanceError']}"
        elif "governance" in row:
            gov = row["governance"]
            if not isinstance(gov, dict):
                gov_err = f"governance 字段非法: {gov!r:.80}"
            else:
                rc = gov.get("exit")
                if type(rc) is not int or rc not in (0, 1, 2):
                    gov_err = f"governance exit={rc!r} 异常"
                elif rc == 1 and not gov.get("alarms"):
                    gov_err = "governance exit=1 但无水位报警(非水位失败)"
                elif rc == 2 and len(tail_rows) >= 3 and all(
                        isinstance(r.get("governance"), dict)
                        and type(r["governance"].get("exit")) is int
                        and r["governance"]["exit"] == 2
                        for r in tail_rows[-3:]):
                    gov_err = "governance exit=2 连续3轮（锁卡死疑）"
        elif row.get("governanceSkipped") is True:
            stopped = True   # 急停/钩子未跑：抑制 stale 误报
            notes.append("governance 急停或钩子未跑（ensure尾行无"
                         "governance字段），patrol-stale 抑制")
        else:
            gov_err = "ensure尾行无 governance 执行结果"
    if apply_state_err and not stopped:
        gov_err = gov_err or apply_state_err
    if gov_err:
        alarms.append(alarm(
            "governance-error", gov_err[:120],
            "governance exit=0/1 且无 governanceError", "other",
            "尚书核治理 patrol 执行失败（ensure_loops 第1步子进程"
            "异常/超时/状态损坏），修后下轮 ensure 尾行恢复自动关",
            auto_handled="探针读数：" + gov_err[:200]))
    if (age is None or age > GOVERNANCE_PATROL_STALE_SEC) \
            and not stopped:
        alarms.append(alarm(
            "governance-patrol-stale",
            f"patrol_stale>{GOVERNANCE_PATROL_STALE_SEC}s",
            f"patrol_age<={GOVERNANCE_PATROL_STALE_SEC}s", "other",
            "尚书核 ensure_loops 治理钩子（巡检第1步顺带 patrol，"
            "CONSOLE_GOVERNANCE=0 为急停关）为何停更",
            auto_handled="探针读数：last_patrol_at "
                         + ("缺失/损坏" if age is None
                            else f"年龄 {int(age)}s")))
    # 波9独审必改1：manifest/incomplete 接告警面（非applied轮也可见；
    # 存量无manifest旧套计入count，超cap或最近封套失败才报）
    _inc_count = _state.get("backup_incomplete_count")
    if not stopped and (_state.get("manifest_complete") is False
                        or (type(_inc_count) is int
                            and _inc_count > dg.INCOMPLETE_KEEP_MAX)):
        alarms.append(alarm(
            "governance-backup-incomplete",
            f"incomplete_count={_inc_count} "
            f"manifest_complete={_state.get('manifest_complete')}",
            f"incomplete<={dg.INCOMPLETE_KEEP_MAX}且封套complete",
            "other",
            "尚书/统筹核 backup incomplete 套（损坏/残套/存量无"
            "manifest旧套），不自动删唯一备份，裁定补manifest/"
            "豁免/清理后下轮applied刷新state自动关",
            auto_handled="探针读数：state manifest_complete="
                         f"{_state.get('manifest_complete')} "
                         f"incomplete_count={_inc_count}"))
    # 波9 P1 首个自然 due 轮跟踪：state 驱动（last_apply_at 同事务
    # 落盘），patrol 新鲜但 due+冷却+宽限后仍无 applied 成功轮
    # -> apply-overdue，恢复（last_apply 推进）自动关；急停抑制。
    if (not stopped and last_apply is not None
            and age is not None and age <= GOVERNANCE_PATROL_STALE_SEC):
        overdue_after = (last_apply + dg.PATROL_APPLY_INTERVAL
                         + dg.APPLY_COOLDOWN + dg.APPLY_OVERDUE_GRACE)
        if at.timestamp() > overdue_after:
            alarms.append(alarm(
                "governance-apply-overdue",
                f"apply_overdue>{int(at.timestamp() - overdue_after)}s",
                "last_apply_at 在 due+冷却+宽限内推进", "other",
                "尚书核治理 patrol 为何 due 后未 applied（冷却/"
                "锁/失败 attempt 见 governance-patrol.jsonl 与 "
                "ensure 尾行 governance），成功轮后自动关",
                auto_handled="探针读数：last_apply_at "
                             f"{int(last_apply)} next_due "
                             f"{int(last_apply + dg.PATROL_APPLY_INTERVAL)}"))
    if not alarms:
        notes.append("governance 水位内，patrol 年龄 "
                     + ("未知(急停抑制)" if age is None
                        else f"{int(age)}s")
                     + f"，archive {archive_bytes // 1024}KB")
    return alarms, owned, notes


PROBES = [
    ("quota", probe_quota), ("health", probe_health),
    ("freshness", probe_freshness), ("relay", probe_relay),
    ("seat-bindings", probe_seat_bindings), ("tasks", probe_tasks),
    ("learning-routine", probe_routine),
    ("auto-backlog", probe_auto_backlog),
    ("governance", probe_governance),
]


def _isolated_health_field(data_dir, at):
    """isolated_checks.health_summary 附加字段（MiniMax编码4 接线）。

    只作 tick/probe-tick 输出的 advisory 摘要：不 emit、不 resolve、
    不改 exit。阈值与既有判定不同（本函数 alarm warn>=900/
    crit>=3600、quota fresh<=900/stale<=3600/expired>3600；既有
    health-live age>300、quota-live age>7200 才 critical），故
    basis 明标、advisory_only=True，overall=ok 不等于既有探针无
    告警。源缺失/损坏 age=None -> unknown/warn（既有 source 告警
    照常发）；模块缺失/计算失败明标 degraded，不崩 tick、不假绿。
    receipt_verdict 未接 issue-check：实测 126 张生产回执全误拦
    （evidence 为数组、它只认字符串），见 MiniMax编码4 证据件。
    """
    ages = _source_ages(data_dir, at)
    base = {**ages, "advisory_only": True,
            "basis": ("isolated_checks.health_summary 阈值 alarm "
                      "900/3600、quota 900/3600；既有判定 health>300s/"
                      "quota>7200s critical 不变，本字段不改 emit/"
                      "resolve/exit，overall=ok 不等于无告警")}
    try:
        from isolated_checks import health_summary
        summary = health_summary(ages["health_age_sec"],
                                 ages["quota_age_sec"])
        return {**base, "ok": True, "degraded": False, **summary}
    except (Exception, SystemExit) as e:  # 缺失/畸形/恶意退出：降级
        return {**base, "ok": False, "degraded": True,
                "alarm": None, "quota": None, "overall": None,
                "error": f"{type(e).__name__}: {e}",
                "warning": ("isolated_checks health_summary 未做成；"
                            "既有探针判定照常，本字段不作健康证据")}



def _source_ages(data_dir, at):
    """quota/health 年龄秒（读不到/不可解析=None），advisory 共用同源。"""
    ages = {}
    for key, fname, ts_keys in (
            ("health_age_sec", "health-live.json", ("at", "generated_at")),
            ("quota_age_sec", "quota-live.json",
             ("generatedAt", "fetched_at"))):
        try:
            doc = read_json(Path(data_dir) / fname)
            raw = next((doc.get(k) for k in ts_keys if doc.get(k)), None)
            age = age_sec(at, raw)
        except (Exception, SystemExit):
            age = None
        ages[key] = round(age, 3) if isinstance(age, (int, float)) else None
    return ages


# deepseek_hardened_checks.freshness/dedup_alarms 附加核对
# （DeepSeek编码4 判定链接线，待刑部审）：只作 probe-tick/tick 输出
# advisory 字段，不 emit、不 resolve、不改 exit（既有探针阈值判定
# 唯一权威，不双判）。advisory 永不翻转权威：import/调用/形状校验
# 失败（含恶意模块抛 SystemExit）转 degraded，不捕
# KeyboardInterrupt，os._exit 不可捕明标；输入深拷贝防污染。
_FRESHNESS_LEVELS = ("fresh", "stale", "expired", "unknown")


def _deepseek_freshness_field(data_dir, at):
    """freshness(age, ttl=既有 critical 阈值) 分级与既有判定对比。

    ttl 映射自既有阈值（health 300s/quota 7200s）不等于 critical
    语义：age<=ttl fresh 与既有不告警对应、age>ttl 既有已 critical
    而 advisory 仅 stale（<=3ttl）/expired（>3ttl）分档，档名不作
    告警级别；age=None unknown 对应既有 stale 告警；未来时间戳
    age<0 unknown 而既有不告警，语义差明标 warning。评估时刻=本轮
    at，age=at-源时间戳（health at/generated_at、quota
    generatedAt/fetched_at）。"""
    from copy import deepcopy
    ages = _source_ages(data_dir, at)
    base = {"advisory_only": True,
            "basis": ("deepseek_hardened_checks.freshness ttl 映射既有 "
                      "critical 阈值 health=300s/quota=7200s，ttl 不等于 "
                      "critical 语义：age<=ttl fresh=既有不告警，age>ttl "
                      "既有已 critical、advisory stale(<=3ttl)/expired"
                      "(>3ttl) 仅分档不作告警级别；age=None unknown=既有 "
                      "stale 告警；未来时间戳 age<0 unknown 而既有不告警"
                      "（语义差 warning 点名）；本字段不改 emit/resolve/"
                      "exit，异常/SystemExit 转 degraded，os._exit 不可捕")}
    sources, degraded = {}, []
    for name, age_key, ttl in (("health", "health_age_sec",
                                HEALTH_STALE_SEC),
                               ("quota", "quota_age_sec",
                                QUOTA_STALE_SEC)):
        age = ages[age_key]
        existing_stale = age is None or age > ttl
        entry = {"age_sec": age, "ttl_sec": ttl,
                 "existing_stale": existing_stale, "level": None,
                 "matches_existing": None}
        try:
            from deepseek_hardened_checks import freshness
            level = freshness(deepcopy(age), ttl=ttl)
            if level not in _FRESHNESS_LEVELS:
                raise ValueError(f"freshness 返回形状不对：{level!r:.80}")
            entry["level"] = level
            entry["matches_existing"] = (
                (level == "fresh") == (not existing_stale)
                if level != "unknown" else age is None)
        except (Exception, SystemExit) as e:
            degraded.append(f"{name}（{type(e).__name__}: {e}）")
        sources[name] = entry
    if degraded:
        return {**base, "ok": False, "degraded": True, "consistent": None,
                "sources": sources,
                "warning": ("deepseek freshness 核对未做成："
                            + "；".join(degraded)
                            + "；既有探针判定照常，本字段不作新鲜证据")}
    consistent = all(e["matches_existing"] for e in sources.values())
    return {**base, "ok": True, "degraded": False,
            "consistent": consistent, "sources": sources,
            "warning": ("" if consistent else
                        "deepseek freshness 与既有判定语义差："
                        + "；".join(
                            f"{n} age={e['age_sec']} level={e['level']} "
                            f"existing_stale={e['existing_stale']}"
                            for n, e in sources.items()
                            if not e["matches_existing"])
                        + "；以既有判定为准")}


def _deepseek_dedup_field(alarms):
    """dedup_alarms 对当前告警列表（深拷贝）去重计数对比。

    store 由 learning_alarms emit 指纹去重维护，正常应无重复
    fingerprint（deduped==input、count 总和守恒）；重复出现说明
    store 被绕机制写入，advisory warning 点名，不改 store、不
    resolve、不改 exit。输入深拷贝，恶意函数改嵌套不污染原件。"""
    from copy import deepcopy
    base = {"advisory_only": True,
            "basis": ("deepseek_hardened_checks.dedup_alarms 对本轮 "
                      "emit/resolve 后当前告警列表深拷贝去重计数对比；"
                      "store 指纹去重仍唯一权威，本字段不改 store/"
                      "emit/resolve/exit，异常/SystemExit 转 degraded，"
                      "os._exit 不可捕")}
    try:
        snapshot = deepcopy(alarms)
        if not isinstance(snapshot, list) or any(
                not isinstance(a, dict) for a in snapshot):
            raise ValueError("当前告警列表形状不对")
        from deepseek_hardened_checks import dedup_alarms
        deduped = dedup_alarms(deepcopy(snapshot))
        if not isinstance(deduped, list) or any(
                not isinstance(a, dict)
                or "fingerprint" not in a
                or type(a.get("count")) is not int
                or a["count"] < 0 for a in deduped):
            raise ValueError(f"dedup_alarms 返回形状不对：{deduped!r:.120}")
        if alarms != snapshot:
            raise ValueError("advisory 污染了当前告警列表原件")
        fps = [a.get("fingerprint") for a in snapshot]
        dup_fps = sorted({fp for fp in fps if fps.count(fp) > 1},
                         key=str)
        # count 缺失/None 按 dedup_alarms 口径计 1（其余畸形已在
        # 函数内抛错转 degraded，不会走到这里）。
        total_before = sum(1 if a.get("count") is None else a["count"]
                           for a in snapshot)
        total_after = sum(a["count"] for a in deduped)
        first_seen = list(dict.fromkeys(fps))
        consistent = (len(deduped) == len(snapshot)
                      and total_after == total_before
                      and [a["fingerprint"] for a in deduped] == first_seen)
        return {**base, "ok": True, "degraded": False,
                "consistent": consistent,
                "input_count": len(snapshot),
                "deduped_count": len(deduped),
                "duplicate_fingerprints": [str(x) for x in dup_fps[:10]],
                "duplicate_fingerprint_count": len(dup_fps),
                "total_count_before": total_before,
                "total_count_after": total_after,
                "warning": ("" if consistent else
                            "当前告警列表存在重复 fingerprint 或 count "
                            f"不守恒（input={len(snapshot)} "
                            f"deduped={len(deduped)} "
                            f"重复={len(dup_fps)} "
                            f"count {total_before}->{total_after}）；"
                            "store 疑被绕机制写入，须人工核，"
                            "advisory 未改 store")}
    except (Exception, SystemExit) as e:
        return {**base, "ok": False, "degraded": True, "consistent": None,
                "input_count": len(alarms) if isinstance(alarms, list)
                else None,
                "deduped_count": None, "duplicate_fingerprints": [],
                "duplicate_fingerprint_count": None,
                "total_count_before": None, "total_count_after": None,
                # 指南落地40：只报异常类型不回显原文（畸形 count 等
                # 字段值会被 dedup_alarms 异常文本带出 tick 输出）
                "warning": (f"deepseek dedup_alarms 核对未做成"
                            f"（{type(e).__name__}）；既有判定照常，"
                            "本字段不作去重证据")}


# ---------------------------------------------------------------- 状态层
def load_state(path):
    if not path.is_file():
        return {"schema": SCHEMA_STATE}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise la.Reject(f"state 文件损坏（{exc}），拒绝运行且不覆盖：{path}")
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA_STATE:
        raise la.Reject(f"state schema 不是 {SCHEMA_STATE}，拒绝运行且不覆盖")
    return doc


def save_state(path, state):
    la.atomic_write_bytes(
        path, (json.dumps(state, ensure_ascii=False, indent=2)
               + "\n").encode("utf-8"))


def append_log(path, entry):
    path.parent.mkdir(parents=True, exist_ok=True)
    with la.locked(path):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            import os
            os.fsync(fh.fileno())


# ---------------------------------------------------------------- 命令层
def emit_one(args, at, data):
    ns = SimpleNamespace(
        store=args.store, now=la.iso(at), data=json.dumps(
            data, ensure_ascii=False),
        probe=None, reading=None, threshold=None, category=None,
        severity=None, auto_handled=None, needs=None,
        next_daily_summary=None, overdue_hours=None,
        unfixable=False, needs_decision=False, immediate=False,
        recipient_vacant=False, vacant_seats=list(args.vacant_seats or []))
    return la.cmd_emit(ns)


def _cas_snapshot_ok(rec):
    """指南落地34/37：自动关候选快照 CAS 三字段形状是否合格。

    id 非空串、count 整数≥1（布尔拒）、reopen_count 整数≥0
    （布尔拒、缺失按 0）、last_seen 非空合法 ISO；不合格即
    invalid，fail-closed 绝不无条件关。"""
    count, reopen = rec.get("count"), rec.get("reopen_count", 0)
    last_seen = rec.get("last_seen")
    try:
        la.parse_time(last_seen, "last_seen")
        last_ok = isinstance(last_seen, str) and bool(last_seen.strip())
    except la.Reject:
        last_ok = False
    return (isinstance(rec.get("id"), str) and bool(rec["id"])
            and isinstance(count, int) and not isinstance(count, bool)
            and count >= 1
            and isinstance(reopen, int) and not isinstance(reopen, bool)
            and reopen >= 0 and last_ok)


def run_probe_tick(args, at):
    data_dir = Path(args.data_dir).expanduser() if args.data_dir \
        else DEFAULT_DATA_DIR
    emitted, resolved, source_errors, notes, owned_all = [], [], [], [], set()
    resolve_skipped = []  # 指南落地34：CAS changed/invalid 跳过明标
    quarantined = []   # 审查修复4：隔离明细浮到 tick 结果，不静默
    active = {}   # probe -> fingerprint（本轮仍越阈值的）
    for name, fn in PROBES:
        try:
            alarms, owned, probe_notes = fn(data_dir, at)
        except SourceError as exc:
            source_errors.append({"source": name, "error": str(exc)})
            alarms = [alarm(
                f"{name}-source", "unreadable", "readable", "other",
                f"尚书核探针源 {name} 为何读不到（读不到≠已恢复，"
                "旧告警不自动关）",
                severity="critical", immediate=True,
                auto_handled=f"探针读数：{exc}")]
            owned, probe_notes = {f"{name}-source"}, []
        else:
            # 源恢复可读：关 source 告警的权利一并归本源
            owned = set(owned) | {f"{name}-source"}
        owned_all |= owned
        notes += probe_notes
        for data in alarms:
            result = emit_one(args, at, data)
            quarantined += result.get("quarantined") or []
            rec = result["alarm"]
            active[rec["probe"]] = rec["fingerprint"]
            emitted.append({
                "probe": rec["probe"], "id": rec["id"],
                "reading": rec["reading"], "severity": rec["severity"],
                "duplicate": result["duplicate"],
                "reopened": bool(result.get("reopened")),
                "count": rec["count"]})
    # 自动关旧条：仅限本轮成功读到的源所拥有的探针名，且该条不是
    # 本轮仍越阈值的同一指纹（读数已更新/已恢复才关）。人工探针名
    # 不在 owned 内，永不自动关。
    # 指南落地34 原子条件关闭：快照带 count/last_seen/reopen_count
    # 传 cmd_resolve 的 expect_*（指南落地32 同一 CAS 入口，
    # learning_alarms 在 store 锁内比对），list 后同指纹新失败
    # （duplicate 更新 count/last_seen，或已解决后 reopen 同 id 改
    # reopen_count）changed=true 不关、不计 auto_resolved，计
    # auto_resolve_skipped 明标，下轮新快照重试；changed 语义是
    # CAS 比对不符=快照后记录被改动、本轮未关闭（指南39 澄清，
    # 条目附 cas_mismatch/already_resolved 两布尔消歧，旧
    # skipped=changed 值保留兼容）。changed 与 already_resolved
    # 双真=比对不符且现已他人关闭：明标 changed_already_resolved，
    # 理由照实说已关闭非本轮关、无需下轮重试，不再被 changed
    # 分支吞掉误称未关闭。快照字段缺失/畸形 fail-closed 绝不
    # 无条件关，同样明标 invalid 跳过（与 changed 区分：那是
    # 数据/版本问题不是新失败）。每条候选恰入 auto_resolved /
    # auto_resolve_skipped 之一，不重复计数。
    listing = la.cmd_list(SimpleNamespace(
        store=args.store, now=la.iso(at), status=None))
    quarantined += listing.get("quarantined") or []
    # 指南落地37：invalid 无自动升级告警残余。预扫本轮候选中的
    # invalid 条数（口径与下方自动关循环一致，升级条自身除外）：
    # >0 时 emit 一条稳定指纹 critical/immediate 合成升级告警
    # （probe+reading 指纹去重，持续 invalid 只更新 count 不刷屏；
    # 首发/reopen 进 new_critical 当次 summary+deliver 升级，
    # duplicate 不重复投递），并登记 active 防本轮/下轮被自动关
    # 循环误关自身；invalid 消失且本轮无源读不到（source_errors
    # 为空才算真恢复、读不到≠已恢复）时升级条归 owned，下方
    # 循环以 CAS 自动关。emit 失败同其他探针 emit 抛 Reject
    # 使 tick exit1 明标，不静默吞。
    invalid_n = sum(
        1 for rec in listing["alarms"]
        if rec["status"] != "resolved" and rec["probe"] in owned_all
        and rec["probe"] not in (INVALID_SNAPSHOT_PROBE,
                                 INVALID_SNAPSHOT_META_PROBE)
        and active.get(rec["probe"]) != rec["fingerprint"]
        and not _cas_snapshot_ok(rec))
    # 指南落地40：升级条自身 CAS 快照畸形（count 0/负/字符串/布尔、
    # reopen_count 负/字符串/布尔、id 空等；last_seen 畸形已被
    # learning_alarms 隔离不在此列）时，旧口径 invalid 消失后只在
    # auto_resolve_skipped 记 invalid 永不浮现、invalid 持续时 emit
    # duplicate 可能 count 字符串 +=1 崩 tick 或 reopen 畸形被 active
    # 隐藏。预扫 malformed_escalation_n：>0 时不 emit 原升级条，改
    # emit 二级 meta critical/immediate（稳定指纹去重、首发/reopen
    # 进 new_critical、duplicate 不重复投递），active 登记 meta 防
    # 本轮误关，升级条自身归 owned 由下方循环照常记 skipped
    # invalid 一次（不双计、不无条件关）；meta 自身也畸形时不 emit
    # meta（防 duplicate 同形崩/隐藏，有界不三级），两条均归 owned
    # 由循环各记 skipped invalid 明标。malformed==0 时 meta 条归
    # owned 随循环 CAS 关闭（invalid 持续也关：meta 条件已消失；
    # meta 自身畸形则 skipped invalid 明标）；invalid 与 malformed
    # 均消失且无 source_errors 时升级条与 meta 一并 CAS 关闭，
    # source_errors 非空且两者均 0 时两条都不关（读不到≠恢复）。
    # auto_handled/needs 只写计数与处置，不回显畸形字段原文。
    malformed_escalation_n = sum(
        1 for rec in listing["alarms"]
        if rec["status"] != "resolved"
        and rec["probe"] == INVALID_SNAPSHOT_PROBE
        and not _cas_snapshot_ok(rec))
    malformed_meta_n = sum(
        1 for rec in listing["alarms"]
        if rec["status"] != "resolved"
        and rec["probe"] == INVALID_SNAPSHOT_META_PROBE
        and not _cas_snapshot_ok(rec))

    def emit_escalation(probe, reading, needs, auto_handled):
        result = emit_one(args, at, alarm(
            probe, reading, "invalid=0", "other", needs,
            severity="critical", immediate=True,
            auto_handled=auto_handled))
        quarantined.extend(result.get("quarantined") or [])
        rec = result["alarm"]
        active[rec["probe"]] = rec["fingerprint"]
        emitted.append({
            "probe": rec["probe"], "id": rec["id"],
            "reading": rec["reading"], "severity": rec["severity"],
            "duplicate": result["duplicate"],
            "reopened": bool(result.get("reopened")),
            "count": rec["count"]})

    if malformed_escalation_n:
        owned_all |= {INVALID_SNAPSHOT_PROBE,
                      INVALID_SNAPSHOT_META_PROBE}
        if not malformed_meta_n:
            emit_escalation(
                INVALID_SNAPSHOT_META_PROBE, "invalid-snapshot-meta",
                "刑部/尚书核 invalid 升级条自身快照字段为何畸形"
                "（升级条 count、reopen_count、id 畸形致其 fail-closed "
                "关不掉且原升级路径可能崩/被隐藏，靠此 meta 条浮现）",
                f"本轮 {malformed_escalation_n} 条升级条自身快照畸形，"
                "未 emit 原升级条（防 duplicate 崩/隐藏），改发 meta "
                "升级；升级条 skipped invalid 明标未关闭")
    elif invalid_n:
        emit_escalation(
            INVALID_SNAPSHOT_PROBE, "invalid-snapshot",
            "刑部/尚书核告警 store 快照字段为何畸形（count、"
            "last_seen、reopen_count 缺失或畸形致旧告警 fail-closed "
            "关不掉，系统性畸形靠此升级条浮现）",
            f"本轮 {invalid_n} 条候选快照 invalid 跳过"
            "未关闭（明细见 auto_resolve_skipped 与 "
            "tick log 计数）")
        owned_all |= {INVALID_SNAPSHOT_PROBE,
                      INVALID_SNAPSHOT_META_PROBE}
    elif not source_errors:
        owned_all |= {INVALID_SNAPSHOT_PROBE,
                      INVALID_SNAPSHOT_META_PROBE}
    for rec in listing["alarms"]:
        if rec["status"] == "resolved" or rec["probe"] not in owned_all:
            continue
        if active.get(rec["probe"]) == rec["fingerprint"]:
            continue
        reason = ("探针读数已更新，旧读数条自动关闭（新条另记）"
                  if rec["probe"] in active
                  else "探针本轮读数已恢复到阈值内，自动关闭")
        count, reopen = rec.get("count"), rec.get("reopen_count", 0)
        last_seen = rec.get("last_seen")
        if not _cas_snapshot_ok(rec):
            resolve_skipped.append({
                "probe": rec["probe"], "id": rec.get("id"),
                "skipped": "invalid",
                "reason": "list 快照 count、last_seen、reopen_count "
                          "缺失或畸形，fail-closed 未关闭"})
            continue
        _res = la.cmd_resolve(SimpleNamespace(
            store=args.store, now=la.iso(at), id=rec["id"],
            by="alarm-schedule", resolution=reason,
            expect_count=count, expect_last_seen=last_seen,
            expect_reopen_count=reopen))
        quarantined += _res.get("quarantined") or []
        if _res.get("changed") is True and _res.get("already_resolved"):
            # 双真（指南39）：CAS 比对不符且当前已 resolved——
            # 已被他人关闭、非本轮关，本轮未重复关；照实明标，
            # 不误称未关闭、不说下轮重试（下轮快照已是 resolved
            # 不再是候选）。不计 auto_resolved 冒充本轮关。
            resolve_skipped.append({
                "probe": rec["probe"], "id": rec["id"],
                "skipped": "changed_already_resolved",
                "cas_mismatch": True, "already_resolved": True,
                "reason": "CAS 比对不符（快照后记录被改动）且当前"
                          "已关闭，非本轮自动关闭，本轮未重复关"})
        elif _res.get("changed") is True:
            # changed=CAS 比对不符（快照后被改动，如 duplicate/
            # reopen），不是本轮关闭了什么；仍 open，下轮重试。
            resolve_skipped.append({
                "probe": rec["probe"], "id": rec["id"],
                "skipped": "changed",
                "cas_mismatch": True, "already_resolved": False,
                "reason": "CAS 比对不符（快照后记录被改动，如同"
                          "指纹新失败 duplicate/reopen），未关闭，"
                          "下轮新快照重试"})
        elif _res.get("already_resolved"):
            # 快照后已被他人/并发 tick 关掉：不是本轮关的，不计
            # auto_resolved 冒充，明标跳过保计数守恒。
            resolve_skipped.append({
                "probe": rec["probe"], "id": rec["id"],
                "skipped": "already_resolved",
                "cas_mismatch": False, "already_resolved": True,
                "reason": "快照后已被他人关闭，非本轮自动关闭"})
        else:
            resolved.append({"probe": rec["probe"], "id": rec["id"],
                             "reason": reason})
    # DeepSeek编码4：freshness/dedup advisory 附加字段（不改判定）。
    try:
        _current = la.cmd_list(SimpleNamespace(
            store=args.store, now=la.iso(at), status=None))["alarms"]
    except (Exception, SystemExit) as e:  # 读不到只降级 advisory
        _dedup = {"advisory_only": True, "ok": False, "degraded": True,
                  "consistent": None, "input_count": None,
                  "deduped_count": None, "duplicate_fingerprints": [],
                  "duplicate_fingerprint_count": None,
                  "total_count_before": None, "total_count_after": None,
                  "basis": "deepseek dedup_alarms advisory",
                  "warning": (f"当前告警列表重读失败"
                              f"（{type(e).__name__}），dedup 核对"
                              "未做成；既有判定照常")}
    else:
        _dedup = _deepseek_dedup_field(_current)
    return {"emitted": emitted, "auto_resolved": resolved,
            **({"auto_resolve_skipped": resolve_skipped}
               if resolve_skipped else {}),
            **({"quarantined_count": len(quarantined),
                "quarantined": quarantined} if quarantined else {}),
            "source_errors": source_errors, "notes": notes,
            "health_summary": _isolated_health_field(data_dir, at),
            "deepseek_freshness": _deepseek_freshness_field(data_dir, at),
            "deepseek_dedup": _dedup,
            "new_critical": [e for e in emitted
                             if e["severity"] == "critical"
                             and (not e["duplicate"] or e["reopened"])]}


def run_deliver(args, at):
    deliver = la.cmd_deliver(SimpleNamespace(
        now=la.iso(at), outbox=args.outbox, data_dir=args.data_dir,
        out=args.out, publish_web=args.publish_web))
    return {"delivered_now": deliver["delivered_now"],
            "already_delivered": deliver["already_delivered"],
            "published": deliver["published"],
            **({"quarantined_count": len(deliver["quarantined"]),
                "quarantined": deliver["quarantined"]}
               if deliver.get("quarantined") else {}),
            "note": deliver["note"]}


def run_summary_deliver(args, at, summary_at, on_summary=None):
    summary = la.cmd_summary(SimpleNamespace(
        store=args.store, outbox=args.outbox, now=la.iso(summary_at),
        json=True))
    if on_summary is not None:
        # summary 已落 outbox、deliver 前回调：调用方在此记 pending
        # 标记，deliver 抛 Reject 时随 state 落盘供次轮重试。
        on_summary(summary)
    try:
        delivered = run_deliver(args, at)
    except la.Reject as exc:
        q = summary.get("quarantined") or []
        if q:
            raise la.Reject(
                f"{exc}（summary 本轮已隔离 {len(q)} 条坏行至 "
                f"{q[0]['quarantine_file']} 等 sidecar，好行保留）")
        raise
    quarantined = (summary.get("quarantined") or []) \
        + (delivered.pop("quarantined", None) or [])
    return {"summary_outbox_id": summary["outbox_id"],
            "summary_duplicate": summary["duplicate"],
            "summary_delivered": bool(summary.get("delivered")),
            **({"stored_semantic_reason":
                summary["stored_semantic_reason"]}
               if summary.get("stored_semantic_reason") else {}),
            "undisposed": summary["undisposed"],
            "overdue": summary["overdue"],
            "direct_to_user": summary["direct_to_user"],
            **({"quarantine_total": summary["quarantine_total"]}
               if summary.get("quarantine_total") else {}),
            **({"quarantined_count": len(quarantined),
                "quarantined": quarantined} if quarantined else {}),
            **delivered}


def pending_outbox_ids(args, at=None):
    """outbox 里既有未投递卡 id 列表 + 本轮隔离明细。

    审查修复4/5：持锁走隔离版——形状坏+语义坏（指纹不符/矛盾/
    缺证据/id 重复）逐行隔离不毒化 tick，好行 pending 照常返回，
    隔离计数与明细由调用方浮到 tick/daily 结果不静默。"""
    outbox = la.resolve_store(args.outbox, "alarm-outbox.jsonl")
    with la.locked(outbox):
        entries, quarantined, _total = la.load_outbox_isolated(
            outbox, at=at, semantic_check=True)
        ids = [entry["id"] for i, entry in enumerate(entries, 1)
               if not la.validate_outbox_entry(
                   entry, f"{outbox} 第 {i} 条")]
    return ids, quarantined


def daily_gate(args, at):
    """返回 (due, local_date, reason)。窗口：本地 daily_at 起当日。"""
    tz = ZoneInfo(args.tz)
    local = at.astimezone(tz)
    hh, mm = (int(x) for x in args.daily_at.split(":"))
    window = datetime.combine(local.date(), dtime(hh, mm), tzinfo=tz)
    if args.force:
        return True, local.date().isoformat(), "--force 强制"
    if local < window:
        return False, local.date().isoformat(), \
            f"未到每日窗口 {args.daily_at} {args.tz}"
    return True, local.date().isoformat(), f"已到每日窗口 {args.daily_at}"


def _mark_quarantine_pending(state, at, quarantined, source):
    """隔离残留明标（审查修复5返工条件1）：坏卡隔离不算送达，
    state 留 quarantine_pending（计数/reason/时刻/来源），次轮
    tick 结果与 log 持续可见，不静默、不假标已立即送达。"""
    if quarantined:
        state["quarantine_pending"] = {
            "at": la.iso(at), "source": source,
            "quarantined_count": len(quarantined),
            "reasons": [q.get("reason") for q in quarantined],
            "note": "隔离不算送达：坏卡已原样隔离至 sidecar，"
                    "未投递未标 delivered，待人工裁决或"
                    "下一张 summary 卡提醒后清除"}


def _settle_deliver(state, at, result, source, fresh_summary=False,
                    immediate=False):
    """deliver/summary+deliver 后结算 state（审查修复5返工条件1）。

    delivered_now>0 才写 last_immediate_delivered_at（immediate
    路径）；delivered_now=0 且 quarantined>0 不写送达时刻，
    immediate_pending 改 quarantine_pending 隔离残留明标。
    fresh_summary 本轮新卡真投出时卡内已带隔离总数提醒，
    旧残留清除；本轮新隔离再记新残留。retry 只投既有卡、
    卡内无新提醒，旧残留不清除。"""
    quarantined = result.get("quarantined") or []
    if (result.get("delivered_now") or 0) > 0:
        # summary 存量语义坏被隔离时本轮投出的是别的好卡，
        # 不拿它给 immediate 标送达时刻（残留另明标）。
        if immediate and not result.get("stored_semantic_reason"):
            state["last_immediate_delivered_at"] = la.iso(at)
        if fresh_summary:
            state.pop("quarantine_pending", None)
    _mark_quarantine_pending(state, at, quarantined, source)
    state.pop("immediate_pending", None)


def run_daily(args, at, state, mark_daily=True):
    due, local_date, reason = daily_gate(args, at)
    if not due:
        return {"ran": False, "reason": reason, "local_date": local_date}
    if mark_daily and state.get("last_daily_date") == local_date \
            and not args.force:
        return {"ran": False, "reason": "同日每日汇总已完成，幂等跳过",
                "local_date": local_date}
    # summary --now 固定当日首次尝试时刻：deliver 失败重试同内容
    # 指纹不变，不重复追加汇总卡。
    first = state.get("daily_first_attempt") or {}
    if first.get("date") == local_date and parse_ts(first.get("at")):
        summary_at = parse_ts(first["at"])
    else:
        summary_at = at
        state["daily_first_attempt"] = {"date": local_date,
                                        "at": la.iso(at)}
    result = run_summary_deliver(args, at, summary_at)
    _settle_deliver(state, at, result, "daily", fresh_summary=True)
    # 本轮真投出或存量已真送达才标每日完成；delivered_now=0 且
    # 全隔离（published=false）不写 last_daily_* 假标送达，
    # 隔离残留已由 _settle_deliver 明标，次轮重试 summary。
    daily_done = bool(result.get("summary_delivered")) or (
        (result.get("delivered_now") or 0) > 0
        and not result.get("stored_semantic_reason"))
    if mark_daily and daily_done:
        state["last_daily_date"] = local_date
        if (result.get("delivered_now") or 0) > 0:
            state["last_daily_delivered_at"] = la.iso(at)
    return {"ran": True, "reason": reason, "local_date": local_date,
            "daily_marked": bool(mark_daily and daily_done), **result}


def cmd_tick(args):
    at = la.now_dt(args.now)
    state_path = Path(args.state).expanduser() if args.state \
        else DEFAULT_STATE
    log_path = Path(args.log).expanduser() if args.log else DEFAULT_LOG
    with la.locked(state_path):
        state = load_state(state_path)
        try:
            probe = run_probe_tick(args, at) \
                if args.cmd in ("tick", "probe-tick") else None
            daily = None
            if args.cmd == "daily":
                daily = run_daily(args, at, state)
            elif args.cmd == "tick":
                due, local_date, _ = daily_gate(args, at)
                if due and (state.get("last_daily_date") != local_date
                            or args.force):
                    # 每日 deliver 一并投递全部未投递卡；pending/
                    # 隔离残留结算在 run_daily 内（真投才清/标）。
                    daily = run_daily(args, at, state)
                elif probe["new_critical"]:
                    # 当次升级：窗口外新 critical 立即 summary+deliver，
                    # 不写 last_daily_date，不冒充每日汇总已完成。
                    # summary 落卡后先记 pending，deliver 失败随
                    # except 的 save_state 落盘，次轮重试（条件2）。
                    def _mark_pending(summary):
                        state["immediate_pending"] = {
                            "at": la.iso(at),
                            "outbox_id": summary["outbox_id"],
                            "probes": [e["probe"] for e in
                                       probe["new_critical"]]}
                    daily = {"ran": True, "reason": "新 critical 当次升级",
                             "local_date": local_date,
                             **run_summary_deliver(
                                 args, at, at, on_summary=_mark_pending)}
                    _settle_deliver(state, at, daily, "immediate",
                                    fresh_summary=True, immediate=True)
                elif state.get("immediate_pending"):
                    # 上轮升级/投递失败留下的未投递卡：只重试 deliver
                    # 既有卡，不再 summary（count/last_seen 已变会
                    # 追加第二张卡）；真投才清 pending 写送达时刻，
                    # delivered_now=0 且隔离>0 改隔离残留明标
                    # （审查修复5返工条件1）。
                    daily = {"ran": True,
                             "reason": "未投递汇总卡重试投递"
                                       "（不重复追加卡）",
                             "local_date": local_date,
                             **run_deliver(args, at)}
                    _settle_deliver(state, at, daily,
                                    "immediate-retry", immediate=True)
                else:
                    # 无 pending 标记但 outbox 有未投递卡（旧失败/
                    # state 丢失）同走重试路；pending 检查持锁隔离
                    # 形状/语义坏行，隔离明细浮到 daily 不静默。
                    pending_ids, pending_q = pending_outbox_ids(args, at)
                    if pending_ids:
                        daily = {"ran": True,
                                 "reason": "未投递汇总卡重试投递"
                                           "（不重复追加卡）",
                                 "local_date": local_date,
                                 **run_deliver(args, at)}
                        if pending_q:
                            daily["quarantined"] = pending_q + \
                                (daily.get("quarantined") or [])
                            daily["quarantined_count"] = \
                                len(daily["quarantined"])
                        # 有好卡真投可写送达时刻，quarantined>0
                        # 仍留隔离残留明标（刑部条件1）。
                        _settle_deliver(state, at, daily,
                                        "pending-retry", immediate=True)
                    else:
                        daily = run_daily(args, at, state)
                        if pending_q:
                            # 合并而非覆盖（审查修复4残余）：run_daily
                            # 本轮隔离明细与 pending 明细同浮现。
                            merged = pending_q + \
                                (daily.get("quarantined") or [])
                            daily = {**daily,
                                     "quarantined_count": len(merged),
                                     "quarantined": merged}
                            # 每日新卡真投出时卡内已带隔离提醒；
                            # 未到窗口/未真投则残留明标不静默。
                            if not (daily.get("ran")
                                    and (daily.get("delivered_now")
                                         or 0) > 0
                                    and not daily.get(
                                        "stored_semantic_reason")):
                                _mark_quarantine_pending(
                                    state, at, merged, "pending")
        except la.Reject:
            # 机制失败：保存首次尝试时刻供重试复用（若已记），其余
            # 状态不标完成，抛回 exit 1，下一轮自动重试不假报。
            save_state(state_path, state)
            append_log(log_path, {"at": la.iso(at), "caller": args.caller,
                                  "cmd": args.cmd, "ok": False})
            raise
        # 隔离残留持续浮现（审查修复5返工条件1）：次轮 daily
        # 未跑/同日幂等跳过时结果仍带 quarantine_pending 明标。
        residual = state.get("quarantine_pending")
        if residual and isinstance(daily, dict) \
                and "quarantine_pending" not in daily:
            daily = {**daily, "quarantine_pending": residual}
        state["last_tick_at"] = la.iso(at)
        state["last_caller"] = args.caller
        save_state(state_path, state)
    result = {"ok": True, "now": la.iso(at), "caller": args.caller,
              "cmd": args.cmd, "probe": probe, "daily": daily,
              **({"quarantine_pending": residual} if residual else {}),
              "state": str(state_path),
              "note": "delivered 只证供给面同源双发回读一致，"
                      "≠用户已看到；宿主 cron 未接线前 caller=manual "
                      "不冒充无人自动运行"}
    # tick log 带本轮隔离计数（probe+daily 合计）与残留计数，
    # 隔离不算送达、次轮不静默（审查修复5返工条件1）。
    quarantined_now = (len(probe.get("quarantined") or [])
                       if probe else 0) \
        + (len(daily.get("quarantined") or []) if daily else 0)
    append_log(log_path, {"at": la.iso(at), "caller": args.caller,
                          "cmd": args.cmd, "ok": True,
                          "emitted": len(probe["emitted"]) if probe else 0,
                          "auto_resolved": len(probe["auto_resolved"])
                          if probe else 0,
                          "auto_resolve_skipped": len(
                              probe.get("auto_resolve_skipped") or [])
                          if probe else 0,
                          "source_errors": len(probe["source_errors"])
                          if probe else 0,
                          "quarantined_count": quarantined_now,
                          **({"quarantine_pending_count":
                              residual.get("quarantined_count")}
                             if residual else {}),
                          "daily_ran": bool(daily and daily.get("ran"))})
    return result


def build_parser():
    parser = argparse.ArgumentParser(
        description="告警定时接线准备：探针 emit + 每日 summary/deliver"
                    "（复用 learning_alarms，不另起账本）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, help_text in (
            ("tick", "探针 + 每日窗口/新 critical 当次升级（cron 调用面）"),
            ("probe-tick", "只跑探针 emit/自动关恢复条"),
            ("daily", "只跑每日 summary+deliver（窗口/同日幂等自判）")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--now", "--at", dest="now",
                       help="当前时间 ISO（可测）")
        p.add_argument("--caller", default="manual",
                       help="调用方留痕（宿主 cron 传 watchdog-cron；"
                            "手动默认 manual 不冒充无人运行）")
        p.add_argument("--data-dir", help="探针源目录（默认 backend/data；"
                       "deliver 的 alarm-summary-live 源同此目录）")
        p.add_argument("--store", help="告警 store（默认 learning_alarms 口径）")
        p.add_argument("--outbox", help="outbox（默认 learning_alarms 口径）")
        p.add_argument("--state", help="调度 state 文件（默认 "
                       "backend/data/learning/alarm-schedule-state.json）")
        p.add_argument("--log", help="调度 trace log（默认 "
                       "backend/data/learning/alarm-schedule-log.jsonl）")
        p.add_argument("--daily-at", default="09:05",
                       help="每日汇总窗口起点 HH:MM（默认 09:05，"
                            "在 09:02 额度晨刷新之后）")
        p.add_argument("--tz", default="Asia/Shanghai",
                       help="每日窗口时区（默认 Asia/Shanghai）")
        p.add_argument("--force", action="store_true",
                       help="daily/tick 强制跑每日汇总（人工补跑，"
                            "仍走 summary 指纹幂等）")
        p.add_argument("--vacant-seats", action="append", default=[],
                       help="已知空缺席透传 emit（可重复；不知不填，"
                            "不编造空缺）")
        p.add_argument("--out", action="append", default=None, metavar="DIR",
                       help="deliver 同源发布根，可重复（默认 public+dist）")
        p.add_argument("--publish-web", help="publish_web.py 路径透传 deliver")
        p.set_defaults(fn=cmd_tick)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    # --daily-at 形状校验走用法错误 exit 2，不进业务层
    try:
        hh, mm = (int(x) for x in args.daily_at.split(":"))
        dtime(hh, mm)
        ZoneInfo(args.tz)
    except (ValueError, KeyError) as exc:
        print(f"用法错误：--daily-at/--tz 不合法（{exc}）", file=sys.stderr)
        return 2
    try:
        result = args.fn(args)
    except la.Reject as exc:
        print(f"拒绝：{exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
