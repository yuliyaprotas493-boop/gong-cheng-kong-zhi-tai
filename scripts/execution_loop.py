#!/usr/bin/env python3
"""execution_loop.py — 承诺账本 + 派发包装器 + 队列补满计划（工部 2026-12-19）

治三类翻车：说「继续/已派」背后没真派、交一批缩一批、一句话派活绕注入。
借 Hermes 运行机制（承诺落账→派发过闸→心跳对账→补满计划），不装其代码。

边界（明标，不冒充）：
  - 宿主 spawn 入口本地接不了：本程序**不真 spawn 宿主子代理**，dispatch-prepare
    双过后只输出「可 spawn」清单（含登记命令），由派活方/宿主执行；
    refill-plan 只产计划。cron 定时巡检未接（靠尚书/宿主定时调用 reconcile）。
  - 不改闸门规则：包装器依次真跑 seat-instruction.py 注入与 gate-dispatch.py
    闸门，不传任何放宽参数（如 --no-record 永不默认开）；任一不过账本标阻塞、
    exit 非 0、绝不输出可 spawn 清单。
  - 真账本是本地运行态（默认 backend/data/commitments.json，该目录已 gitignore，
    真实快照/私人账本不入公开仓）；仓库骨架只放 backend/examples/
    commitments.example.json 空示例。审批默认开：无授权来源的承诺拒绝入账，
    待批准项不进补满推荐。

账本字段（每条承诺）：id、目标、授权来源、根目标及版本、范围/保留项、预算、
验收、负责席、审查席、状态（待派/在跑/待审/封驳返工/完成/阻塞）、下一动作、
巡检时间、证据路径、创建时间、更新时间；另有补满用字段：优先级（小者先）、
依赖（账本 id 列表，全部完成才算满足）、写锁（规范化后判冲突：去 ./、绝对转
仓相对、父目录前缀、大小写不敏感；同文件/同写锁不并行推荐）、
待批准（bool）、登记id（workers-live 登记 id，字符串或列表，缺省用账本 id 对账）、
可派（包装器双过标记，绑任务书 sha256 指纹+准备席位+准备时刻，当日有效，
任务书改动即失效）、阻塞原因、任务书、曾在跑、审查回执、准备中 claim。
账本顶层 meta.daily_spawn 记当日已派数（每次转入「在跑」+1），供单日上限护栏。
入账必填非空：id/目标/授权来源/根目标及版本/范围/保留项/预算/验收/负责席/
审查席/下一动作/巡检时间（须可解析），缺项逐条点名拒绝；证据路径可后补
（账本明标证据待补，转待审前必须补齐）。
状态迁移：待派→在跑/阻塞；在跑→待审/阻塞/待派（退回重派）；待审→完成/
封驳返工/阻塞；封驳返工→待派/阻塞；阻塞→待派；完成为终态。非法迁移拒绝、
账本不变。迁移硬校验（不许绕包装器）：→在跑必须可派=True、任务书指纹未变
且准备当日有效、登记 id 在 workers-live 真在跑（心跳≤10 分钟）、kill switch
未生效、单日上限未满；→待审必须曾在跑且证据非空；→完成/封驳返工必须带
审查回执（--review-receipt）：非空文件、JSON 可解析、schema=console-receipt/v1
且 result 为非空字符串，空/坏 JSON/缺字段一律拒绝且账本不变（刑部复审条件1）。
阻塞没跑过不许直跳待审。
写入走文件锁 + 原子替换（学 backend/collector/workers.py）；账本损坏先备份
留证（*.corrupt-<时刻>）并大声报错拒绝运行，绝不静默覆盖。

用法：
  # 入账（无 --auth 授权来源拒绝）
  python3 scripts/execution_loop.py add --id P0-1 --goal "…" --auth "绽 2026-12-19 令" \\
      --root "工程控制台 vX" --scope "只动 scripts；不动页面" --budget "订阅内" \\
      --acceptance "selftest 全过" --owner 工部 --reviewer 刑部 \\
      --next "跑 dispatch-prepare" --patrol 2026-12-19T06:00:00+08:00 \\
      --evidence ~/workspace/frontend-20261218/… --priority 1 \\
      [--depends P0-0] [--locks scripts/a.py] [--pending-approval] [--worker-id 路id]
  python3 scripts/execution_loop.py list [--status 待派] [--json]
  python3 scripts/execution_loop.py update-status --id P0-1 --to 在跑 --worker-id 路id
  python3 scripts/execution_loop.py update-status --id P0-1 --to 完成 \\
      --review-receipt receipts/…json [--evidence …]   # 回执须非空可解析含 schema/result，无回执不许完成/封驳
  # 对账：说了没派/心跳过期/登记无账/状态错位/超巡检/可派失效，点名告警 exit 1
  python3 scripts/execution_loop.py reconcile [--workers backend/data/workers-live.json] [--json]
  # 派发包装器：注入→闸门双过才置待派/可派并输出清单；不过标阻塞 exit 1。
  # kill switch/单日上限同时拦 prepare 与迁在跑；已可派且任务书未变重复 prepare
  # 幂等不双清单（需重备加 --force）；席位/名册只认白名单（仓库 bots/、
  # ~/workspace/bots、backend/data/agent-roster.json），假目录拒绝。
  python3 scripts/execution_loop.py dispatch-prepare --id P0-1 --task 任务书.md \\
      --seats gongbu-1 xingbu [--seats-dir ~/workspace/bots] [--force] \\
      [--timeout-seconds 120]   # 子进程超时须 0<秒≤600，0/负数/超600 拒绝
  # 补满计划：约定在跑规模 N，只产计划不真 spawn；护栏见 refill-plan --help
  python3 scripts/execution_loop.py refill-plan --target 4 [--review-capacity 3] \\
      [--daily-spawn-limit 50] [--kill-switch backend/data/execution-loop.kill] [--json]
  python3 scripts/execution_loop.py --selftest   # 临时目录全真测，不动真账本/真登记表

全局 --ledger 可配账本路径（默认 backend/data/commitments.json，环境变量
CONSOLE_COMMITMENTS 可覆）；--workers 默认 backend/data/workers-live.json
（环境变量 WORKERS_LIVE 可覆，与 workers.py 同口径）；--now ISO 时刻可覆
（巡检演练/自测用，缺省真时钟 Asia/Shanghai；覆写时一切输出明标演练时刻，
JSON 内嵌演练字段）。reconcile --heartbeat-minutes 只许 ≤10（更严可、更松
拒绝，不许洗白过期心跳）。kill switch 缺省为账本同目录 execution-loop.kill
（默认账本即 backend/data/execution-loop.kill）。家族/额度预检已程序化
（第二阶段收口）：dispatch-prepare 与 refill-plan 派发前核负责/审查不同席、
负责家族/审查家族齐全且不同、负责通道/审查通道在 quota-live.json 真读
（默认 backend/data/quota-live.json，--quota-live 可覆）中 ok 且剩余额度>0
且读数未过期（>26 小时/stale/缺失/不可解析一律额度未知）；任一不满足明标
「家族/额度预检阻塞」不放行/不推荐，查不到不编数；Codex 通道一律阻塞
（禁走 Codex）。连续失败熔断与 L1/L2 路数仍未程序化，不冒充已具备。
退出码：0 成功/无告警；1 告警/拦截/非法迁移/护栏短缺；2 用法或账本损坏。
"""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"
DEFAULT_WORKERS = REPO / "backend" / "data" / "workers-live.json"
DEFAULT_KILL = REPO / "backend" / "data" / "execution-loop.kill"
DEFAULT_QUOTA_LIVE = REPO / "backend" / "data" / "quota-live.json"
QUOTA_MAX_AGE_SEC = 26 * 3600  # 额度白天/夜晚各刷新一次；超 26h 按未知不装新鲜
HEARTBEAT_TTL_SEC = 600  # 与 workers.py/collector 10 分钟口径一致

STATUSES = ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞"]
# 刑部条件1：封驳返工/阻塞不许直跳在跑（须重走 dispatch-prepare 置待派/可派），
# 阻塞没跑过不许直跳待审。
TRANSITIONS = {
    "待派": {"在跑", "阻塞"},
    "在跑": {"待审", "阻塞", "待派"},
    "待审": {"完成", "封驳返工", "阻塞"},
    "封驳返工": {"待派", "阻塞"},
    "阻塞": {"待派"},
    "完成": set(),
}
REQUIRED_FIELDS = ["id", "目标", "授权来源", "根目标及版本", "范围/保留项", "预算",
                   "验收", "负责席", "审查席", "状态", "下一动作", "巡检时间",
                   "证据路径", "创建时间", "更新时间"]
# 刑部条件6：入账必填非空（证据路径可后补，账本明标证据待补、转待审前补齐）。
REQUIRED_NONEMPTY = ["id", "目标", "授权来源", "根目标及版本", "范围/保留项",
                     "预算", "验收", "负责席", "审查席", "下一动作", "巡检时间"]
# 刑部条件5：席位/名册来源白名单，假目录/假名册拒绝（CLI 无放行开关）。
SEATS_WHITELIST = [REPO / "bots", Path.home() / "workspace" / "bots"]
ROSTER_WHITELIST = [REPO / "backend" / "data" / "agent-roster.json"]
DAILY_SPAWN_HARD_CAP = 50   # prepare/迁在跑的单日上限参数不许调高过此数
PREPARE_TIMEOUT_SEC = 120   # 注入/闸门子进程超时（刑部条件8）
CLAIM_STALE_SEC = 600       # 准备中 claim 超此秒数视为崩溃残留可接管


def _resolved(p):
    return Path(p).expanduser().resolve()


def seats_dir_allowed(p):
    return _resolved(p) in {_resolved(x) for x in SEATS_WHITELIST}


def roster_allowed(p):
    return _resolved(p) in {_resolved(x) for x in ROSTER_WHITELIST}


def file_sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_lock(raw):
    """写锁规范化（刑部条件7）：去 ./ 与尾斜杠、绝对路径转仓相对（仓外转
    ~/workspace 相对，再不行保留绝对）、折叠 ../ 与重复斜杠。比较键大小写
    不敏感（lock_key），父目录与子路径互斥（locks_conflict）。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    p = Path(s).expanduser()
    if p.is_absolute():
        rp = p.resolve() if p.exists() else Path(os.path.normpath(str(p)))
        for base in (REPO, Path.home() / "workspace"):
            try:
                s = str(rp.relative_to(base.resolve()))
                break
            except ValueError:
                continue
        else:
            s = str(rp)
    s = os.path.normpath(s.replace("\\", "/"))
    return "" if s == "." else s


def lock_key(raw):
    return normalize_lock(raw).casefold()


def locks_conflict(a, b):
    ka, kb = lock_key(a), lock_key(b)
    if not ka or not kb:
        return False
    return ka == kb or ka.startswith(kb + "/") or kb.startswith(ka + "/")


def default_kill_switch(ledger_path):
    return Path(ledger_path).expanduser().parent / "execution-loop.kill"


def guard_block_reason(ledger_path, doc, now, kill_switch=None,
                       daily_spawn_limit=DAILY_SPAWN_HARD_CAP):
    """kill switch / 单日上限同查（刑部条件4）：prepare 与迁在跑共用。
    返回拦截原因字符串，None=放行。doc 为当前账本（读单日已派数）。"""
    if daily_spawn_limit is not None and int(daily_spawn_limit) > DAILY_SPAWN_HARD_CAP:
        return (f"单日 spawn 上限参数 {daily_spawn_limit} 超硬顶 "
                f"{DAILY_SPAWN_HARD_CAP}，拒绝调高护栏")
    kill = Path(kill_switch).expanduser() if kill_switch \
        else default_kill_switch(ledger_path)
    if kill.exists():
        return f"kill switch 生效（{kill} 存在）：只告警不派，人工确认后删该文件才恢复"
    if daily_spawn_limit is not None:
        day = now.astimezone(_tz()).date().isoformat()
        spawned = int((doc or {}).get("meta", {}).get("daily_spawn", {})
                      .get(day, 0))
        if spawned >= int(daily_spawn_limit):
            return (f"单日 spawn 上限已满：今日已派 {spawned} ≥ 上限 "
                    f"{daily_spawn_limit}，只告警不派（防烧额度凑假集群）")
    return None


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Shanghai")
    except Exception:
        return timezone(timedelta(hours=8))


def parse_time(s):
    """ISO 时刻/日期 -> aware datetime；解析不了返回 None。无时区按 +08。"""
    if not s:
        return None
    s = str(s).strip()
    try:
        if len(s) == 10:
            return datetime.fromisoformat(s).replace(tzinfo=_tz())
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=_tz())
    except ValueError:
        return None


def fmt_time(dt):
    return dt.astimezone(_tz()).isoformat(timespec="seconds")


def now_dt(override=None):
    if override:
        dt = parse_time(override)
        if dt is None:
            raise SystemExit(f"--now 不是 ISO 时刻：{override!r}")
        return dt
    return datetime.now(_tz())


# ---------------------------------------------------------------- 账本存取
class LedgerCorrupt(Exception):
    pass


def empty_ledger():
    return {"schema": "console-commitments/v1",
            "meta": {"daily_spawn": {}},
            "commitments": []}


def _load_ledger(path):
    if not path.exists():
        return empty_ledger()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("commitments"), list):
            raise ValueError("账本形状不对（缺 commitments 列表）")
        doc.setdefault("meta", {}).setdefault("daily_spawn", {})
        return doc
    except Exception as e:
        bak = path.with_name(path.name + ".corrupt-" +
                             time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        try:
            bak.write_bytes(path.read_bytes())
            where = str(bak)
        except OSError:
            where = "(备份失败)"
        raise LedgerCorrupt(
            f"承诺账本损坏（{e}）：原文件已备份留证到 {where}，拒绝运行、"
            f"不静默覆盖；人工修复 {path} 后再跑")


def mutate_ledger(path, fn):
    """持锁读-改-原子写（学 workers.py）；fn 抛错则不写、账本不变。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = _load_ledger(path)
        result = fn(doc)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:  # 目录 fsync，防崩溃丢替换（刑部建议项）
            dfd = os.open(str(path.parent), os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return result


def read_ledger(path):
    path = Path(path)
    if not path.exists():
        return empty_ledger()
    lock_path = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        return _load_ledger(path)


def find_item(doc, cid):
    for it in doc["commitments"]:
        if it.get("id") == cid:
            return it
    return None


# ---------------------------------------------------------------- 家族/额度预检
def _norm_family(v):
    t = "".join(ch for ch in str(v or "").strip().lower()
                if not ch.isspace() and ch not in "-_/")
    for suf in ("连接", "family", "家族"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t


_PROVIDER_ALIASES = {
    "minimax": "minimax", "minimaxcode": "minimax", "minimaxm4": "minimax",
    "glm": "glm", "glm53": "glm", "zai": "glm", "zaiglm": "glm",
    "kimi": "kimi", "kimicode": "kimi",
    "opencodego": "opencode-go", "opencode": "opencode-go",
    "qoder": "qoder", "qodercn": "qoder-cn",
    "zcode": "zcode", "codex": "codex", "codexcli": "codex",
    "antigravity": "antigravity", "agy": "antigravity",
    "geminicli": "gemini-cli", "claudecode": "claude-code",
}


def _norm_provider(v):
    return _PROVIDER_ALIASES.get(_norm_family(v), _norm_family(v))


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
    limits = ((raw.get("data") or {}).get("limits")
              if isinstance(raw, dict) else None)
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


def family_quota_precheck(item, quota_live=None, now=None):
    """派发前家族/额度预检（可判定，查不到不编数）。

    返回 (ok, reasons, detail)。核：负责席≠审查席（都须非空）；
    负责家族/审查家族（或施工家族）齐全且不同；负责通道/审查通道
    （或施工通道）齐全、非 Codex，且在 quota-live 真读中 ok、剩余额度>0、
    读数 fetched_at 未过期。任一不满足 reasons 点名，调用方明标阻塞不发包/
    不放行/不推荐。额度数字只来自 quota-live 文件本身。"""
    reasons, detail = [], {}
    owner = str(item.get("负责席") or "").strip()
    reviewer = str(item.get("审查席") or "").strip()
    if not owner or not reviewer:
        reasons.append("负责席/审查席缺失，无法核施工与审查不同席")
    elif owner == reviewer:
        reasons.append(f"负责席与审查席同席（{owner}），施工与审查不重叠不满足")
    ofam_raw = item.get("负责家族") or item.get("施工家族") or ""
    rfam_raw = item.get("审查家族") or ""
    ofam, rfam = _norm_family(ofam_raw), _norm_family(rfam_raw)
    if not ofam or not rfam:
        reasons.append("家族信息缺失（须入账负责家族与审查家族），不猜家族")
    elif ofam == rfam:
        reasons.append(f"负责家族与审查家族相同（{ofam_raw}），审查须不同家族")
    detail["负责家族"], detail["审查家族"] = ofam_raw, rfam_raw
    och_raw = item.get("负责通道") or item.get("施工通道") or ""
    rch_raw = item.get("审查通道") or ""
    och, rch = _norm_provider(och_raw), _norm_provider(rch_raw)
    detail["负责通道"], detail["审查通道"] = och_raw, rch_raw
    if not och or not rch:
        reasons.append("通道信息缺失（须入账负责通道与审查通道），额度无从真读")
        return False, reasons, detail
    for label, ch in (("负责通道", och), ("审查通道", rch)):
        if ch == "codex":
            reasons.append(f"{label}为 Codex，禁走 Codex 通道")
    if reasons and any("Codex" in r for r in reasons):
        return False, reasons, detail
    qpath = Path(quota_live).expanduser() if quota_live else DEFAULT_QUOTA_LIVE
    detail["quota_source"] = str(qpath)
    try:
        doc = json.loads(qpath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        reasons.append(f"额度未知：quota-live 不存在（{qpath}），查不到不编数")
        return False, reasons, detail
    except (OSError, ValueError) as e:
        reasons.append(f"额度未知：quota-live 不可读/不可解析（{type(e).__name__}）")
        return False, reasons, detail
    if not isinstance(doc, dict) or not isinstance(doc.get("providers"), list):
        reasons.append("额度未知：quota-live 结构不对（缺 providers 列表）")
        return False, reasons, detail
    if doc.get("stale") is True:
        reasons.append("额度未知：quota-live 明标 stale，旧读数不装新鲜")
        return False, reasons, detail
    fetched = parse_time(doc.get("fetched_at") or doc.get("generatedAt"))
    if fetched is None:
        reasons.append("额度未知：quota-live 缺 fetched_at，读数年龄不可判定")
        return False, reasons, detail
    detail["quota_fetched_at"] = fmt_time(fetched)
    ref = now or now_dt()
    age = (ref - fetched).total_seconds()
    detail["quota_age_sec"] = round(age)
    if age < -300:
        reasons.append("额度未知：quota-live fetched_at 在未来，读数不可信")
        return False, reasons, detail
    if age > QUOTA_MAX_AGE_SEC:
        reasons.append(f"额度未知：quota-live 读数已 {age/3600:.1f} 小时未刷新"
                       f"（>{QUOTA_MAX_AGE_SEC//3600} 小时），旧数不装现状")
        return False, reasons, detail
    by_provider = {}
    for entry in doc["providers"]:
        if isinstance(entry, dict) and entry.get("provider"):
            by_provider[_norm_provider(entry["provider"])] = entry
    for label, ch in (("负责通道", och), ("审查通道", rch)):
        entry = by_provider.get(ch)
        if entry is None:
            reasons.append(f"额度未知：{label} {ch} 不在 quota-live 真读清单内")
            continue
        if entry.get("ok") is not True:
            reasons.append(f"额度未知：{label} {ch} quota-live ok≠true"
                           "（待注册/未读到），不编数")
            continue
        remain, note = _quota_remain(entry)
        detail[f"{label}额度"] = note
        if remain is None:
            reasons.append(f"额度未知：{label} {ch} {note}")
        elif remain <= 0:
            reasons.append(f"额度耗尽：{label} {ch} {note}≤0，不派发")
    return not reasons, reasons, detail


def worker_ids_of(item):
    raw = item.get("登记id") or item.get("id")
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    return [str(raw)] if raw else []


# ---------------------------------------------------------------- 账本命令
def add_item(path, fields, now):
    # 刑部条件6：核心字段逐项非空，缺项逐条点名；证据路径可后补但明标。
    missing = [k for k in REQUIRED_NONEMPTY
               if not str(fields.get(k) or "").strip()]
    if missing:
        extra = ("；无授权来源的自生任务不进承诺账本/自动派发队列（审批默认开）"
                 if "授权来源" in missing else "")
        raise ValueError("入账必填字段缺失拒绝入账，缺：" + "、".join(missing)
                         + extra)
    if parse_time(fields.get("巡检时间")) is None:
        raise ValueError(f"巡检时间不可解析拒绝入账：{fields.get('巡检时间')!r}"
                         "（须 ISO 时刻，如 2026-12-19T06:00:00+08:00）")
    if fields.get("状态", "待派") not in STATUSES:
        raise ValueError(f"状态非法：{fields.get('状态')!r}，须为 {'/'.join(STATUSES)}")
    if fields.get("状态", "待派") not in ("待派", "阻塞"):
        raise ValueError("新承诺只能入账为待派/阻塞：在跑须经 dispatch-prepare "
                         "双过+登记后迁移，待审/完成须走状态机留痕，不许跳步入账")

    def apply(doc):
        if find_item(doc, fields["id"]):
            raise ValueError(f"账本 id 重复：{fields['id']}（同 id 不覆盖旧承诺）")
        item = {k: fields.get(k, "") for k in REQUIRED_FIELDS}
        locks = []
        for lk in fields.get("写锁", []):
            nl = normalize_lock(lk)
            if nl and nl not in locks:
                locks.append(nl)
        item.update({
            "优先级": fields.get("优先级", 100),
            "依赖": fields.get("依赖", []),
            "写锁": locks,
            "待批准": bool(fields.get("待批准", False)),
            "负责家族": fields.get("负责家族", fields.get("施工家族", "")),
            "审查家族": fields.get("审查家族", ""),
            "负责通道": fields.get("负责通道", fields.get("施工通道", "")),
            "审查通道": fields.get("审查通道", ""),
            "登记id": fields.get("登记id", ""),
            "可派": False,
            "阻塞原因": "",
            "任务书": "",
            "任务书指纹": "",
            "准备席位": [],
            "准备时刻": "",
            "准备中": "",
            "曾在跑": False,
            "审查回执": "",
            "证据待补": not str(fields.get("证据路径") or "").strip(),
            "创建时间": fmt_time(now),
            "更新时间": fmt_time(now),
        })
        doc["commitments"].append(item)
        return dict(item)
    return mutate_ledger(path, apply)


def _receipt_path(receipt):
    p = Path(str(receipt)).expanduser()
    if p.is_file():
        return p
    if not p.is_absolute() and (REPO / p).is_file():
        return REPO / p
    return None


def _validate_review_receipt(receipt):
    """刑部复审条件1：回执须非空文件、JSON 可解析、含 schema/result 字段。
    schema 须为 console-receipt/v1，result 须为非空字符串（刑部改法原文只定
    含字段，未定 result 枚举，不自创枚举误拦真回执）。返回错误串，空串=合格。
    只验形态不验内容真伪（审查是否真独立仍靠回执来源与刑部确认）。"""
    if not str(receipt or "").strip():
        return "无审查回执"
    p = _receipt_path(receipt)
    if p is None:
        return f"审查回执路径不存在（{receipt!r}）"
    try:
        text = p.read_text(encoding="utf-8")
    except Exception as e:
        return f"审查回执读不了（{e}）：{receipt!r}"
    if not text.strip():
        return f"审查回执为空文件（{receipt!r}），空回执不算审查"
    try:
        doc = json.loads(text)
    except Exception as e:
        return f"审查回执坏 JSON 不可解析（{e}）：{receipt!r}"
    if not isinstance(doc, dict):
        return f"审查回执 JSON 非对象（{receipt!r}），须含 schema/result 字段"
    if doc.get("schema") != "console-receipt/v1":
        return (f"审查回执 schema 不合格（{doc.get('schema')!r}，"
                f"须 console-receipt/v1）：{receipt!r}")
    if not isinstance(doc.get("result"), str) or not doc["result"].strip():
        return f"审查回执缺 result 字段或为空（{receipt!r}）"
    return ""


def update_status(path, cid, to, now, next_action=None, evidence=None,
                  reason=None, worker_id=None, patrol=None,
                  workers_path=None, review_receipt=None,
                  kill_switch=None,
                  daily_spawn_limit=DAILY_SPAWN_HARD_CAP):
    """状态迁移硬校验（刑部条件1/3/4），全部在账本锁内复检，拒绝账本不变：
    →在跑：可派=True、任务书指纹未变、准备当日有效、登记真在跑（心跳≤10分）、
    kill/单日上限未拦、非待批准；→待审：曾在跑且证据非空；
    →完成/封驳返工：审查回执非空/JSON 可解析/schema+result 合格且证据非空。"""
    if to not in STATUSES:
        raise ValueError(f"状态非法：{to!r}，须为 {'/'.join(STATUSES)}")
    if patrol is not None and parse_time(patrol) is None:
        raise ValueError(f"巡检时间不可解析拒绝：{patrol!r}")

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        cur = item.get("状态")
        if to not in TRANSITIONS.get(cur, set()):
            raise ValueError(
                f"非法状态迁移拒绝：{cid} {cur} → {to} 不允许"
                f"（{cur} 只许 → {'/'.join(sorted(TRANSITIONS.get(cur, set()))) or '无（终态）'}），账本不变")
        eff_evidence = evidence if evidence is not None \
            else item.get("证据路径", "")
        if to == "在跑":
            if item.get("待批准"):
                raise ValueError(f"拒绝迁在跑：承诺 {cid} 待批准，审批默认开，账本不变")
            if not item.get("可派"):
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 未过 dispatch-prepare（可派≠True），"
                    "不许绕包装器直迁在跑；先跑 dispatch-prepare 注入+闸门双过，账本不变")
            task = Path(str(item.get("任务书") or "")).expanduser()
            if not task.is_file() or not item.get("任务书指纹") \
                    or file_sha256(task) != item["任务书指纹"]:
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 可派已失效（任务书缺失或 prepare 后"
                    "被改动，指纹不一致），须重跑 dispatch-prepare，账本不变")
            prep_at = parse_time(item.get("准备时刻"))
            if prep_at is None or prep_at.astimezone(_tz()).date() \
                    != now.astimezone(_tz()).date():
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 可派已过期（准备时刻 "
                    f"{item.get('准备时刻')!r} 非当日），须重跑 dispatch-prepare，账本不变")
            blocked = guard_block_reason(path, doc, now, kill_switch,
                                         daily_spawn_limit)
            if blocked:
                raise ValueError(f"拒绝迁在跑：{blocked}，账本不变")
            wpath = Path(workers_path).expanduser() if workers_path \
                else DEFAULT_WORKERS
            workers, werr = load_workers(wpath)
            wid = worker_id or (worker_ids_of(item) or [cid])[0]
            w = next((x for x in (workers or []) if x.get("id") == wid), None)
            if werr or w is None or worker_state(w, now) != "running":
                raise ValueError(
                    f"拒绝迁在跑：登记 id {wid} 在 workers-live 非真在跑"
                    f"（{werr or ('无此登记' if w is None else '状态=' + worker_state(w, now) + ' 心跳=' + str(w.get('heartbeatAt')))}），"
                    "须先登记且心跳≤10分钟再回账在跑，账本不变")
        if to == "待审":
            if not item.get("曾在跑"):
                raise ValueError(
                    f"拒绝迁待审：承诺 {cid} 从未在跑（曾在跑≠True），"
                    "没跑过不许进待审，账本不变")
            if not str(eff_evidence or "").strip():
                raise ValueError(
                    f"拒绝迁待审：承诺 {cid} 证据路径为空（入账时明标待补），"
                    "先用 --evidence 补证据路径，账本不变")
        if to in ("完成", "封驳返工"):
            receipt = review_receipt or item.get("审查回执", "")
            rerr = _validate_review_receipt(receipt)
            if rerr:
                raise ValueError(
                    f"拒绝迁{to}：承诺 {cid} {rerr}，须 --review-receipt 给"
                    "独立审查回执（非空、JSON 可解析、schema=console-receipt/v1、"
                    "result 非空），账本不变")
            if not str(eff_evidence or "").strip():
                raise ValueError(
                    f"拒绝迁{to}：承诺 {cid} 证据路径为空，账本不变")
        item["状态"] = to
        item["更新时间"] = fmt_time(now)
        if next_action is not None:
            item["下一动作"] = next_action
        if evidence is not None:
            item["证据路径"] = evidence
            item["证据待补"] = not str(evidence or "").strip()
        if patrol is not None:
            item["巡检时间"] = patrol
        if worker_id is not None:
            item["登记id"] = worker_id
        if review_receipt is not None:
            item["审查回执"] = review_receipt
        if to == "阻塞":
            item["阻塞原因"] = reason or item.get("阻塞原因") or "未写明（巡检点名）"
            item["可派"] = False
        elif cur == "阻塞":
            item["阻塞原因"] = ""
        if to in ("待审", "完成", "封驳返工"):
            item["可派"] = False
        if to == "在跑":
            item["可派"] = False
            item["曾在跑"] = True
            day = now.astimezone(_tz()).date().isoformat()
            daily = doc["meta"].setdefault("daily_spawn", {})
            daily[day] = int(daily.get(day, 0)) + 1
            item["派发日期"] = day
        return dict(item)
    return mutate_ledger(path, apply)


# ---------------------------------------------------------------- 对账
def load_workers(path):
    path = Path(path)
    if not path.exists():
        return None, f"登记表不存在：{path}"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc.get("workers"), list):
            raise ValueError("缺 workers 列表")
        return doc["workers"], ""
    except Exception as e:
        return None, f"登记表读不了（{e}）：{path}，不假装无人登记"


def worker_state(w, now, ttl_sec=HEARTBEAT_TTL_SEC):
    if w.get("finishedAt"):
        return "finished"
    hb = parse_time(w.get("heartbeatAt") or w.get("startedAt"))
    if hb is None:
        return "expired"
    return "running" if (now - hb).total_seconds() <= ttl_sec else "expired"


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
        if status in ("待派", "阻塞", "待审", "封驳返工"):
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
    for w in workers:
        if worker_state(w, now, ttl_sec) != "running":
            continue
        wid = w.get("id")
        if wid not in refs:
            alerts.append({
                "type": "登记无账", "id": wid,
                "detail": f"workers-live 在跑登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）账本无对应承诺："
                          "绕账本派活或账本漏登，补账或收工"})
        else:
            for item in refs[wid]:
                if item.get("状态") != "在跑":
                    alerts.append({
                        "type": "状态错位", "id": item.get("id"),
                        "detail": f"登记 {wid} 真在跑（心跳 {w.get('heartbeatAt')}），"
                                  f"但账本承诺 {item.get('id')}「{item.get('目标')}」"
                                  f"状态={item.get('状态')} 非在跑：绕账派活或回账"
                                  "漏了，尚书当场核（待派/阻塞/待审/封驳返工/完成"
                                  "撞上在跑登记一律点名）"})
    running = [w.get("id") for w in workers
               if worker_state(w, now, ttl_sec) == "running"]
    return {
        "schema": "execution-loop-reconcile/v1",
        "at": fmt_time(now),
        "ledger": str(ledger_path), "workers": str(workers_path),
        "commitments": len(doc["commitments"]),
        "ledger_running": [i.get("id") for i in doc["commitments"]
                           if i.get("状态") == "在跑"],
        "workers_running": running,
        "alerts": alerts,
        "ok": not alerts,
        "note": "事后对账检出并告警（宿主回合钩子未接通，不称事前拦截）；"
                "在跑只认登记+心跳≤10分钟。",
    }


# ---------------------------------------------------------------- 派发包装器
class _PrepareRefuse(Exception):
    pass


class _PrepareIdempotent(Exception):
    pass


def _claim_of(item):
    c = item.get("准备中")
    return c if isinstance(c, dict) else {}


def _idempotent_hit(item, task_path, seats, now):
    """已可派且任务书指纹/席位/当日未变（刑部条件3）：重复 prepare 不双清单。"""
    if not item.get("可派") or item.get("状态") != "待派":
        return False
    if _resolved(item.get("任务书") or "/nonexistent") != _resolved(task_path):
        return False
    if list(item.get("准备席位") or []) != list(seats):
        return False
    prep_at = parse_time(item.get("准备时刻"))
    if prep_at is None or prep_at.astimezone(_tz()).date() \
            != now.astimezone(_tz()).date():
        return False
    return Path(task_path).is_file() \
        and file_sha256(task_path) == item.get("任务书指纹")


def _finalize_prepare(ledger_path, cid, token, state_at_claim, now, ok,
                      reason="", task_path=None, seats=None, fingerprint=""):
    """prepare 收尾 mutate 复检（刑部条件8）：claim token、状态、待批准、
    任务书指纹任一在子进程期间被改，都拒绝覆盖（只清自己的 claim）。
    返回 (是否落账, 承诺dict或拒绝原因)。"""
    def apply(doc):
        it = find_item(doc, cid)
        if it is None:
            return False, f"承诺 {cid} 已不在账本"
        if _claim_of(it).get("token") != token:
            return False, f"承诺 {cid} 准备 claim 已被接管/清除，不覆盖"
        it["准备中"] = ""
        if it.get("状态") != state_at_claim or it.get("待批准"):
            it["可派"] = False
            return False, (f"承诺 {cid} 在 prepare 期间状态已变"
                           f"（{state_at_claim}→{it.get('状态')}，"
                           f"待批准={bool(it.get('待批准'))}），拒绝覆盖回待派/阻塞")
        if ok and (not Path(task_path).is_file()
                   or file_sha256(task_path) != fingerprint):
            it["可派"] = False
            return False, f"承诺 {cid} 任务书在过闸后被改动（指纹不一致），拒绝放行"
        it["任务书"] = str(task_path)
        it["更新时间"] = fmt_time(now)
        if ok:
            it["状态"] = "待派"
            it["可派"] = True
            it["阻塞原因"] = ""
            it["任务书指纹"] = fingerprint
            it["准备席位"] = list(seats or [])
            it["准备时刻"] = fmt_time(now)
            it["下一动作"] = "派活方按清单 spawn 并登记，登记后 update-status --to 在跑"
        else:
            it["状态"] = "阻塞"
            it["阻塞原因"] = reason
            it["可派"] = False
            it["任务书指纹"] = ""
            it["准备席位"] = []
            it["准备时刻"] = ""
            it["下一动作"] = "按阻塞原因修任务书，重跑 dispatch-prepare"
        return True, dict(it)
    return mutate_ledger(ledger_path, apply)


def dispatch_prepare(ledger_path, cid, task_path, seats, seats_dir, now,
                     roster=None, record_dir=None, force=False,
                     kill_switch=None,
                     daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                     timeout_sec=PREPARE_TIMEOUT_SEC, quota_live=None):
    """注入→闸门双过才放行。返回 (exit_code, 输出文本)。

    任一步不过：账本标阻塞写明原因、exit 1、输出绝不含派发清单。
    不传任何闸门放宽参数；--record-dir 只是落盘位置。席位/名册只认白名单
    （刑部条件5）；kill switch/单日上限先拦（条件4）；同 id 准备中 claim
    防双清单、收尾 mutate 复检、子进程超时（条件8）；双过记任务书指纹+
    席位+时刻，重复 prepare 幂等不双清单（条件3，--force 才重备）。
    """
    if not seats_dir_allowed(seats_dir):
        return 1, (f"✗ 派发包装器拒绝：--seats-dir {seats_dir} 非白名单席位来源"
                   f"（只认 {'、'.join(str(x) for x in SEATS_WHITELIST)}），"
                   "假席位目录不双过，账本不变")
    if roster and not roster_allowed(roster):
        return 1, (f"✗ 派发包装器拒绝：--roster {roster} 非白名单名册来源"
                   f"（只认 {'、'.join(str(x) for x in ROSTER_WHITELIST)}），"
                   "假名册不双过，账本不变")
    if not seats:
        return 2, "✗ 派发包装器拒绝：缺席位 slug 列表（施工与审查席都要注）"
    task_path = Path(task_path).expanduser()
    if not task_path.is_file():
        return 2, f"✗ 派发包装器拒绝：任务书不存在：{task_path}"
    if timeout_sec is None or not (0 < float(timeout_sec) <= 600):
        return 2, f"✗ 派发包装器拒绝：子进程超时参数非法：{timeout_sec!r}（须 0<秒≤600）"
    doc = read_ledger(ledger_path)
    item = find_item(doc, cid)
    if item is None:
        return 2, f"✗ 派发包装器拒绝：账本无此 id：{cid}（先 add 入账再派）"
    if item.get("状态") in ("完成", "在跑", "待审"):
        return 1, (f"✗ 派发包装器拒绝：承诺 {cid} 状态={item.get('状态')}，"
                   "不在可准备派发状态（待派/阻塞/封驳返工才走包装器），账本不变")
    if item.get("待批准"):
        return 1, (f"✗ 派发包装器拒绝：承诺 {cid} 待批准，审批默认开，"
                   "批准前不注入不过闸不派，账本不变")
    blocked = guard_block_reason(ledger_path, doc, now, kill_switch,
                                 daily_spawn_limit)
    if blocked:
        return 1, f"✗ 派发包装器拒绝：{blocked}，不注入不过闸不派，账本不变"
    pq_ok, pq_reasons, _pq = family_quota_precheck(item, quota_live, now)
    if not pq_ok:
        return 1, ("✗ 家族/额度预检阻塞：" + "；".join(pq_reasons)
                   + "。明标阻塞，不注入不过闸不派，账本不变；补齐家族/通道"
                     "入账或等 quota-live 真读刷新后再派，查不到不编数。")
    if not force and _idempotent_hit(item, task_path, seats, now):
        return 0, (f"✓ 承诺 {cid} 已准备（幂等）：任务书指纹/席位/当日未变，"
                   "不重复输出派发清单；需重备加 --force，派活方按原清单执行。")

    token = uuid.uuid4().hex
    def claim(doc):
        it = find_item(doc, cid)
        if it is None:
            raise _PrepareRefuse(f"账本无此 id：{cid}")
        if it.get("状态") in ("完成", "在跑", "待审"):
            raise _PrepareRefuse(f"承诺 {cid} 状态={it.get('状态')} 不可准备派发")
        if it.get("待批准"):
            raise _PrepareRefuse(f"承诺 {cid} 待批准，批准前不派")
        b = guard_block_reason(ledger_path, doc, now, kill_switch,
                               daily_spawn_limit)
        if b:
            raise _PrepareRefuse(b)
        if not force and _idempotent_hit(it, task_path, seats, now):
            raise _PrepareIdempotent()
        c = _claim_of(it)
        cat = parse_time(c.get("at"))
        if c.get("token") and cat is not None \
                and (now - cat).total_seconds() <= CLAIM_STALE_SEC:
            raise _PrepareRefuse(
                f"承诺 {cid} 已有 prepare 在进行（claim {c.get('at')}），"
                "同 id 并发只许一清单，本路拒绝")
        it["准备中"] = {"token": token, "pid": os.getpid(),
                        "at": fmt_time(now)}
        return it.get("状态")
    try:
        state_at_claim = mutate_ledger(ledger_path, claim)
    except _PrepareIdempotent:
        return 0, (f"✓ 承诺 {cid} 已准备（幂等）：并发路已双过且任务书未变，"
                   "不重复输出派发清单；需重备加 --force。")
    except _PrepareRefuse as e:
        return 1, f"✗ 派发包装器拒绝：{e}，账本不变"

    steps = [
        ("常驻指令注入", [sys.executable, str(HERE / "seat-instruction.py"),
                          str(task_path), *seats,
                          "--seats-dir", str(Path(seats_dir).expanduser())]),
        ("派活闸门", [sys.executable, str(HERE / "gate-dispatch.py"),
                      str(task_path),
                      "--seats-dir", str(Path(seats_dir).expanduser())]
                     + (["--roster", str(roster)] if roster else [])
                     + (["--record-dir", str(record_dir)] if record_dir else [])),
    ]
    out_lines = [f"派发包装器：承诺 {cid}「{item.get('目标')}」任务书 {task_path} "
                 f"席位 {' '.join(seats)}"]
    try:
        for name, cmd in steps:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=float(timeout_sec))
            except subprocess.TimeoutExpired:
                reason = (f"{name}子进程超时（>{timeout_sec} 秒被杀），"
                          "见包装器输出；查注入/闸门卡死原因后重跑包装器")
                applied, res = _finalize_prepare(
                    ledger_path, cid, token, state_at_claim, now, False,
                    reason=reason, task_path=task_path, seats=seats)
                out_lines.append(f"--- {name}（超时 >{timeout_sec} 秒）---")
                out_lines.append(
                    f"✗ {name}超时：承诺 {cid} "
                    + (f"账本已标阻塞（{reason}）" if applied
                       else f"收尾复检拒绝覆盖（{res}）")
                    + "，不放行、不派活。")
                return 1, "\n".join(out_lines)
            out_lines.append(f"--- {name}（exit {proc.returncode}）---")
            out_lines.append((proc.stdout + proc.stderr).strip())
            if proc.returncode != 0:
                reason = f"{name}未过（exit {proc.returncode}），见包装器输出；修任务书后重跑包装器"
                applied, res = _finalize_prepare(
                    ledger_path, cid, token, state_at_claim, now, False,
                    reason=reason, task_path=task_path, seats=seats)
                out_lines.append(
                    f"✗ {name}未过：承诺 {cid} "
                    + (f"账本已标阻塞（{reason}）" if applied
                       else f"收尾复检拒绝覆盖（{res}）")
                    + "，不放行、不派活。")
                return 1, "\n".join(out_lines)
        fingerprint = file_sha256(task_path)
        applied, res = _finalize_prepare(
            ledger_path, cid, token, state_at_claim, now, True,
            task_path=task_path, seats=seats, fingerprint=fingerprint)
        if not applied:
            out_lines.append(f"✗ 收尾复检拒绝放行：{res}，不输出派发清单。")
            return 1, "\n".join(out_lines)
        item = res
    except Exception:
        # 异常清自己的 claim，不留假准备中（账本其余字段不动）。
        try:
            def clear(doc):
                it = find_item(doc, cid)
                if it is not None and _claim_of(it).get("token") == token:
                    it["准备中"] = ""
            mutate_ledger(ledger_path, clear)
        except Exception:
            pass
        raise
    wid = (worker_ids_of(item) or [cid])[0]
    out_lines += [
        f"✓ 注入+闸门双过：承诺 {cid} 账本置待派/可派"
        f"（任务书指纹 {fingerprint[:12]}…，准备时刻 {item.get('准备时刻')}，"
        "当日有效，任务书改动即失效须重备）。",
        "可 spawn 清单（宿主 spawn 未接通，本程序不真 spawn，由派活方执行）：",
        f"  - 承诺: {cid}「{item.get('目标')}」负责席 {item.get('负责席')} "
        f"审查席 {item.get('审查席')}",
        f"  - 任务书: {task_path}（已注入 {' '.join(seats)}）",
        f"  - 登记命令: python3 backend/collector/workers.py register "
        f"--id {wid} --name {item.get('负责席') or cid} "
        f"--fn {item.get('负责席') or '工部'} --task \"{item.get('目标')}\"",
        f"  - 登记后回账: python3 scripts/execution_loop.py update-status "
        f"--id {cid} --to 在跑 --worker-id {wid}",
    ]
    return 0, "\n".join(out_lines)


# ---------------------------------------------------------------- 队列补满
def refill_plan(ledger_path, workers_path, target, now, review_capacity=3,
                daily_spawn_limit=50, kill_switch=None,
                ttl_sec=HEARTBEAT_TTL_SEC, quota_live=None):
    """只产计划不真 spawn。护栏：依赖/待批准/家族额度预检/写锁（规范化+
    父目录+大小写，占用方含在跑与待审）/审查容量/单日上限/kill switch。
    家族/额度预检不过明标阻塞不推荐（见 family_quota_precheck）。"""
    if ttl_sec is None or int(ttl_sec) <= 0 or int(ttl_sec) > HEARTBEAT_TTL_SEC:
        raise ValueError(f"心跳口径 {ttl_sec} 秒非法：只许 ≤{HEARTBEAT_TTL_SEC} 秒")
    if kill_switch is None:
        kill_switch = default_kill_switch(ledger_path)
    doc = read_ledger(ledger_path)
    workers, werr = load_workers(workers_path)
    workers = workers or []
    running_workers = [w for w in workers
                       if worker_state(w, now, ttl_sec) == "running"]
    gap = max(0, int(target) - len(running_workers))
    day = now.astimezone(_tz()).date().isoformat()
    spawned_today = int(doc["meta"].get("daily_spawn", {}).get(day, 0))
    alerts, shrink_reasons, skipped = [], [], []
    if werr:
        alerts.append(werr)
    kill = Path(kill_switch).expanduser() if kill_switch else None
    kill_on = bool(kill and kill.exists())
    if kill_on:
        alerts.append(f"kill switch 生效（{kill} 存在）：只告警不推荐补派，"
                      "人工确认后删该文件才恢复")
        shrink_reasons.append("kill switch 生效")
    daily_left = None
    if daily_spawn_limit is not None:
        daily_left = int(daily_spawn_limit) - spawned_today
        if daily_left <= 0:
            alerts.append(f"单日 spawn 上限已满：今日已派 {spawned_today} ≥ "
                          f"上限 {daily_spawn_limit}，只告警不推荐（防烧额度凑假集群）")
            shrink_reasons.append("单日 spawn 上限已满")

    by_id = {i.get("id"): i for i in doc["commitments"]}
    # 占用方含在跑与待审承诺（刑部条件7）；写锁规范化后判冲突。
    held_locks = []  # [(规范化锁, 占用承诺id, 状态)]
    for it in doc["commitments"]:
        if it.get("状态") in ("在跑", "待审"):
            for lk in it.get("写锁", []):
                nl = normalize_lock(lk)
                if nl:
                    held_locks.append((nl, it.get("id"), it.get("状态")))
    review_load = {}
    for it in doc["commitments"]:
        if it.get("状态") == "待审" and it.get("审查席"):
            review_load[it["审查席"]] = review_load.get(it["审查席"], 0) + 1

    pool = [i for i in doc["commitments"] if i.get("状态") in ("待派", "封驳返工")]
    pool.sort(key=lambda i: (i.get("优先级", 100), i.get("创建时间", ""), i.get("id", "")))
    want = gap
    if kill_on or (daily_left is not None and daily_left <= 0):
        want = 0
    elif daily_left is not None:
        want = min(want, daily_left)
    recommend = []
    for it in pool:
        cid = it.get("id")
        if it.get("待批准"):
            skipped.append({"id": cid, "reason": "待批准（审批默认开，不先斩后奏）"})
            continue
        pq_ok, pq_reasons, _pq = family_quota_precheck(it, quota_live, now)
        if not pq_ok:
            skipped.append({"id": cid, "reason": "家族/额度预检阻塞："
                            + "；".join(pq_reasons)})
            continue
        unmet = [d for d in it.get("依赖", [])
                 if (by_id.get(d) or {}).get("状态") != "完成"]
        if unmet:
            skipped.append({"id": cid,
                            "reason": f"依赖未满足：{'、'.join(unmet)} 未完成/不存在"})
            continue
        clash = []
        for lk in it.get("写锁", []):
            for held, owner, ostatus in held_locks:
                if locks_conflict(lk, held):
                    clash.append((normalize_lock(lk), held, owner, ostatus))
        if clash:
            skipped.append({"id": cid, "reason": "写锁冲突不并行（规范化后判）：" + "；".join(
                f"{lk} 与 {held} 冲突，已被 {owner}（{ostatus}）占用"
                for lk, held, owner, ostatus in clash)})
            continue
        reviewer = it.get("审查席") or ""
        if reviewer and review_capacity is not None \
                and review_load.get(reviewer, 0) >= int(review_capacity):
            skipped.append({"id": cid,
                            "reason": f"审查席 {reviewer} 待审已达容量上限 "
                                      f"{review_capacity}（现 {review_load.get(reviewer, 0)}）"})
            continue
        if len(recommend) >= want:
            skipped.append({"id": cid, "reason": "本轮补满名额已满，留待下一批"})
            continue
        recommend.append({
            "id": cid, "目标": it.get("目标"), "负责席": it.get("负责席"),
            "审查席": reviewer, "状态": it.get("状态"),
            "优先级": it.get("优先级", 100), "写锁": it.get("写锁", []),
            "可派": bool(it.get("可派")),
            "下一动作": ("已过包装器，可按清单派" if it.get("可派")
                         else "先跑 dispatch-prepare 注入+过闸，双过才派"),
        })
        for lk in it.get("写锁", []):
            nl = normalize_lock(lk)
            if nl:
                held_locks.append((nl, cid, "已推荐"))
        if reviewer:
            review_load[reviewer] = review_load.get(reviewer, 0) + 1

    shortfall = gap - len(recommend)
    if gap == 0:
        shrink_reasons.append("真在跑已达约定规模，无需补派")
    elif shortfall > 0 and not kill_on:
        if not pool:
            shrink_reasons.append("待派池空：无待派/封驳返工承诺可补（池空明报，不凑无用任务）")
        elif len(recommend) == 0:
            shrink_reasons.append("待派池全被护栏挡下（见 skipped 逐条原因）")
        else:
            shrink_reasons.append(f"待派池可派项不足：应补 {gap} 路只凑出 "
                                  f"{len(recommend)} 路（其余见 skipped）")
        if daily_left is not None and 0 < daily_left < gap:
            shrink_reasons.append(f"单日 spawn 余量只剩 {daily_left}，补派封顶")
    return {
        "schema": "execution-loop-refill/v1",
        "at": fmt_time(now),
        "target_running": int(target),
        "workers_running": [w.get("id") for w in running_workers],
        "running_count": len(running_workers),
        "gap": gap,
        "recommend_count": len(recommend),
        "recommend": recommend,
        "skipped": skipped,
        "shrink_reasons": shrink_reasons,
        "alerts": alerts,
        "spawned_today": spawned_today,
        "daily_spawn_limit": daily_spawn_limit,
        "review_capacity": review_capacity,
        "kill_switch_on": kill_on,
        "ok": shortfall <= 0 and not alerts,
        "note": "只产补满计划，不真 spawn 宿主子代理（宿主入口未接通）；"
                "推荐项仍须逐条过 dispatch-prepare 注入+闸门才许派；"
                "补满路数本身不是成功标准。",
    }


def print_reconcile(rep, as_json):
    if not as_json:
        print(f"对账 {rep['at']}：账本承诺 {rep['commitments']} 条，"
              f"账本在跑 {rep['ledger_running'] or '无'}，"
              f"登记真在跑 {rep['workers_running'] or '无'}")
        if rep["ok"]:
            print("✓ 对账无告警：承诺与登记对得上。")
        for a in rep["alerts"]:
            print(f"  ✗ [{a['type']}] {a['detail']}")
        print(rep["note"])
    print(json.dumps(rep, ensure_ascii=False, indent=1))


def print_refill(plan, as_json):
    if not as_json:
        print(f"补满计划 {plan['at']}：约定在跑 {plan['target_running']} 路，"
              f"真在跑 {plan['running_count']} 路 {plan['workers_running'] or ''}，"
              f"应补 {plan['gap']} 路，推荐 {plan['recommend_count']} 路")
        for r in plan["recommend"]:
            print(f"  → 补派 {r['id']}「{r['目标']}」负责 {r['负责席']} "
                  f"审查 {r['审查席']}（{r['下一动作']}）")
        for s in plan["skipped"]:
            print(f"  · 未推荐 {s['id']}：{s['reason']}")
        for a in plan["alerts"]:
            print(f"  ✗ 告警：{a}")
        if plan["shrink_reasons"]:
            print("缩路/未补满原因：" + "；".join(plan["shrink_reasons"]))
        print(plan["note"])
    print(json.dumps(plan, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- 自测
def _fake_seat(root, slug):
    sys.path.insert(0, str(HERE))
    from seat_payload import FIXED_SECTIONS
    d = Path(root) / slug
    d.mkdir(parents=True)
    (d / "INSTRUCTION.md").write_text(
        "# 常驻指令\n\n" + "\n\n".join(
            f"## {s}\n本席{s}的实质内容，逐项写实可核验。" for s in FIXED_SECTIONS) + "\n",
        encoding="utf-8")
    (d / "BOT.md").write_text(f"# {slug}\n\n- 职责：测试席\n", encoding="utf-8")
    (d / "MEMORY.md").write_text(f"# {slug} 专业记忆\n\n（占位）\n", encoding="utf-8")


def _good_task(today):
    return f"""# 任务书 — 自测
- 级别：L0

## 目标
交付自测产物并真测，报告落盘。

## 原文输入
用户原话全文在任务原话.md，执行者先回执确认收到全文。

## 边界禁区
- 只动 scripts；禁止 push 仓库。

## 席位通道
- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次
- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期

## 编成
- 施工路1: 工部@MiniMax M4 | 工作区: wt/路1 分支: feat/selftest 产出: out/路1.md
- 审查: 刑部@Kimi K3.1
- 统筹: Muse
- 登记路1: python3 backend/collector/workers.py register --id selftest-route1 --name 工部路1 --fn 工部 --task 自测施工
- 登记审查: python3 backend/collector/workers.py register --id selftest-review --name 刑部审查 --fn 刑部 --task 自测审查

## 验收回执
产物与自测输出落盘，证据路径写回账本。
"""


def _selftest():
    import contextlib
    import io
    import threading
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        print(f"[自测] {name}: {'PASS' if cond else 'FAIL'}{extra}")
        ok = ok and bool(cond)

    def refused(fn):
        try:
            fn()
            return ""
        except ValueError as e:
            return str(e)

    now = datetime.now(_tz())
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ledger, workers = td / "commitments.json", td / "workers-live.json"
        quota_live = td / "quota-live.json"
        quota_live.write_text(json.dumps({
            "fetched_at": fmt_time(now), "stale": False, "providers": [
                {"provider": "glm", "ok": True, "raw": {"data": {"limits": [
                    {"remaining": 1100}]}}},
                {"provider": "minimax", "ok": True, "lanes": [
                    {"remain_5h_pct": 99, "remain_week_pct": 99}]},
                {"provider": "kimi", "ok": False},
                {"provider": "codex", "ok": True, "lanes": [
                    {"remain_week_pct": 50}]},
            ]}), encoding="utf-8")
        seats_dir = REPO / "bots"  # 标准白名单席位（真席位，不造假目录放行）
        base = {"目标": "自测目标", "授权来源": "自测授权", "根目标及版本": "根 v1",
                "范围/保留项": "只动自测", "预算": "订阅内", "验收": "自测过",
                "负责席": "工部", "审查席": "刑部", "状态": "待派",
                "负责家族": "GLM", "审查家族": "MiniMax",
                "负责通道": "glm", "审查通道": "minimax",
                "下一动作": "派发", "巡检时间": fmt_time(now + timedelta(hours=1)),
                "证据路径": str(td / "evidence.md"), "优先级": 90}
        good = td / "好任务书.md"
        good.write_text(_good_task(now.date().isoformat()), encoding="utf-8")
        receipt = td / "review-receipt.json"
        receipt.write_text('{"schema":"console-receipt/v1","result":"pass"}',
                           encoding="utf-8")
        wstate = {}

        def write_workers():
            workers.write_text(json.dumps({"workers": [
                {"id": wid, "name": wid, "fn": "工部", "task": "自测",
                 "heartbeatAt": fmt_time(now - timedelta(minutes=ago))}
                for wid, ago in wstate.items()]}), encoding="utf-8")

        def register(wid, ago=0):
            wstate[wid] = ago
            write_workers()

        def unregister(wid):
            wstate.pop(wid, None)
            write_workers()

        def state_of(cid):
            return find_item(read_ledger(ledger), cid)

        def prepare(cid, task=good, seats=("gongbu-1", "xingbu"), **kw):
            kw.setdefault("quota_live", quota_live)
            return dispatch_prepare(ledger, cid, task, list(seats), seats_dir,
                                    now, record_dir=td / "receipts", **kw)

        def make_running(cid, wid):
            rc, out = prepare(cid)
            if rc != 0:
                return False, out[-300:]
            register(wid)
            try:
                update_status(ledger, cid, "在跑", now, workers_path=workers,
                              worker_id=wid)
            except ValueError as e:
                return False, str(e)
            return state_of(cid)["状态"] == "在跑", ""

        write_workers()
        # ---- 条件6 入账必填
        err = refused(lambda: add_item(
            ledger, {**base, "id": "T-noauth", "授权来源": "  "}, now))
        check("无授权来源拒绝入账", "授权来源" in err
              and (not ledger.exists()
                   or find_item(read_ledger(ledger), "T-noauth") is None))
        err = refused(lambda: add_item(
            ledger, {"id": "T-empty", "目标": "x", "授权来源": "y"}, now))
        check("条件6空核心字段拒绝并逐条点名",
              all(k in err for k in ("根目标及版本", "验收", "负责席",
                                     "审查席", "巡检时间"))
              and find_item(read_ledger(ledger), "T-empty") is None, f" err={err}")
        err = refused(lambda: add_item(
            ledger, {**base, "id": "T-badpatrol", "巡检时间": "明天"}, now))
        check("条件6巡检时间不可解析拒绝", "巡检时间" in err)
        add_item(ledger, {**base, "id": "T-evidence", "证据路径": ""}, now)
        check("条件6证据可后补且明标待补",
              state_of("T-evidence")["证据待补"] is True)
        update_status(ledger, "T-evidence", "阻塞", now, reason="自测暂置")
        add_item(ledger, {**base, "id": "T1", "优先级": 1,
                          "登记id": "route-t1",
                          "写锁": ["./scripts/held.py"]}, now)
        item = state_of("T1")
        check("账本字段齐全+写锁入账规范化",
              all(k in item for k in REQUIRED_FIELDS)
              and item["写锁"] == ["scripts/held.py"])
        # ---- 条件1 未过包装器不许迁在跑；阻塞不许直跳待审
        err = refused(lambda: update_status(
            ledger, "T1", "在跑", now, workers_path=workers))
        check("条件1未prepare迁在跑拒绝账本不变",
              "dispatch-prepare" in err and state_of("T1")["状态"] == "待派")
        err = refused(lambda: update_status(ledger, "T1", "完成", now))
        check("非法迁移拒绝(待派→完成)", bool(err)
              and state_of("T1")["状态"] == "待派")
        add_item(ledger, {**base, "id": "T-blocked", "状态": "阻塞"}, now)
        err = refused(lambda: update_status(ledger, "T-blocked", "待审", now))
        check("条件1阻塞直跳待审拒绝", bool(err)
              and state_of("T-blocked")["状态"] == "阻塞")
        # ---- 条件5 标准路径不回归 + 条件3 幂等/指纹
        rc, out = prepare("T1")
        it = state_of("T1")
        check("条件5标准席位路径好任务书双过放行",
              rc == 0 and it["状态"] == "待派" and it["可派"]
              and "可 spawn" in out and "workers.py register" in out
              and bool(it["任务书指纹"]) and it["准备席位"] == ["gongbu-1", "xingbu"],
              "" if rc == 0 else f" rc={rc} out尾={out[-300:]}")
        rc, out = prepare("T1")
        check("条件3重复prepare幂等不双清单",
              rc == 0 and "幂等" in out and "可 spawn" not in out)
        rc, out = prepare("T1", force=True)
        check("条件3--force重备才再出清单", rc == 0 and "可 spawn" in out)
        err = refused(lambda: update_status(
            ledger, "T1", "在跑", now, workers_path=workers,
            worker_id="route-t1"))
        check("条件1登记未真在跑迁在跑拒绝",
              "真在跑" in err and state_of("T1")["状态"] == "待派")
        add_item(ledger, {**base, "id": "T-fingerprint",
                          "登记id": "route-fp"}, now)
        fp_task = td / "指纹任务书.md"
        fp_task.write_text(_good_task(now.date().isoformat()), encoding="utf-8")
        rc, out = prepare("T-fingerprint", task=fp_task)
        fp_task.write_text(fp_task.read_text(encoding="utf-8")
                           + "\n<!-- prepare后改坏 -->\n", encoding="utf-8")
        register("route-fp")
        err = refused(lambda: update_status(
            ledger, "T-fingerprint", "在跑", now, workers_path=workers,
            worker_id="route-fp"))
        rep = reconcile(ledger, workers, now)
        check("条件3任务书改动后可派失效迁在跑拒绝",
              rc == 0 and "指纹" in err
              and state_of("T-fingerprint")["状态"] == "待派"
              and any(a["type"] == "可派失效" and a["id"] == "T-fingerprint"
                      for a in rep["alerts"]))
        unregister("route-fp")
        update_status(ledger, "T-fingerprint", "阻塞", now, reason="自测收尾")
        # 正路：登记真在跑后回账在跑
        register("route-t1")
        update_status(ledger, "T1", "在跑", now, workers_path=workers,
                      worker_id="route-t1")
        check("正路prepare→登记→回账在跑通",
              state_of("T1")["状态"] == "在跑" and state_of("T1")["曾在跑"])
        # ---- 对账：说了没派/心跳过期/登记无账
        wstate.clear()
        write_workers()
        rep = reconcile(ledger, workers, now)
        check("说了没派对账抓出", not rep["ok"] and any(
            a["type"] == "说了没派-在跑无登记" and a["id"] == "T1"
            for a in rep["alerts"]))
        register("route-t1", ago=11)
        register("ghost-route")
        rep = reconcile(ledger, workers, now)
        check("心跳过期抓出", any(a["type"] == "心跳过期-在跑无活心跳"
                                   for a in rep["alerts"]))
        check("登记无账抓出", any(a["type"] == "登记无账"
                                   and a["id"] == "ghost-route"
                                   for a in rep["alerts"]))
        # ---- 条件2 状态错位 + 超巡检全状态
        add_item(ledger, {**base, "id": "T-mismatch",
                          "登记id": "route-mismatch"}, now)
        register("route-mismatch")
        rep = reconcile(ledger, workers, now)
        check("条件2账本待派+登记真在跑报状态错位",
              not rep["ok"] and any(a["type"] == "状态错位"
                                    and a["id"] == "T-mismatch"
                                    for a in rep["alerts"]))
        unregister("route-mismatch")
        update_status(ledger, "T-mismatch", "阻塞", now, reason="自测收尾")
        past = fmt_time(now - timedelta(minutes=5))
        add_item(ledger, {**base, "id": "T-late", "巡检时间": past}, now)
        add_item(ledger, {**base, "id": "T-patrol-blocked", "状态": "阻塞",
                          "巡检时间": past}, now)
        add_item(ledger, {**base, "id": "T-patrol-review",
                          "巡检时间": past,
                          "写锁": ["scripts/review-held.py"]}, now)
        good_run, extra = make_running("T-patrol-review", "route-pr")
        update_status(ledger, "T-patrol-review", "待审", now)
        unregister("route-pr")
        add_item(ledger, {**base, "id": "T-patrol-rework",
                          "巡检时间": past}, now)
        good_run2, extra2 = make_running("T-patrol-rework", "route-pw")
        update_status(ledger, "T-patrol-rework", "待审", now)
        update_status(ledger, "T-patrol-rework", "封驳返工", now,
                      review_receipt=str(receipt))
        unregister("route-pw")
        rep = reconcile(ledger, workers, now)
        types = {a["type"] for a in rep["alerts"]}
        check("条件2待派/阻塞/待审/封驳超巡检全告警",
              good_run and good_run2 and {"待派超巡检", "阻塞超巡检",
              "待审超巡检", "封驳返工超巡检"} <= types,
              f" types={sorted(types)} {extra}{extra2}")
        # ---- 包装器拦截 + 条件5 假目录/假名册
        add_item(ledger, {**base, "id": "T-bad"}, now)
        bad = td / "坏任务书.md"
        bad.write_text("# 一句话派活\n去干活。\n", encoding="utf-8")
        rc, out = prepare("T-bad", task=bad)
        it = state_of("T-bad")
        check("坏任务书包装器拦截标阻塞", rc != 0 and it["状态"] == "阻塞"
              and bool(it["阻塞原因"]) and not it["可派"])
        check("不过闸绝不输出可 spawn", "可 spawn" not in out)
        add_item(ledger, {**base, "id": "T-noseat"}, now)
        rc, out = prepare("T-noseat", seats=("no-such-seat",))
        check("注入失败不放行", rc != 0 and "可 spawn" not in out
              and state_of("T-noseat")["状态"] == "阻塞")
        fake_seats = td / "fake-bots"
        _fake_seat(fake_seats, "gongbu-1")
        _fake_seat(fake_seats, "xingbu")
        add_item(ledger, {**base, "id": "T-fake", "优先级": 98}, now)
        rc, out = dispatch_prepare(ledger, "T-fake", good,
                                   ["gongbu-1", "xingbu"], fake_seats, now,
                                   record_dir=td / "receipts")
        check("条件5假席位目录拒绝不双过账本不变",
              rc != 0 and "非白名单" in out and "可 spawn" not in out
              and state_of("T-fake")["状态"] == "待派"
              and not state_of("T-fake")["可派"])
        fake_roster = td / "fake-roster.json"
        fake_roster.write_text('{"agents":[]}', encoding="utf-8")
        rc, out = prepare("T-fake", roster=fake_roster)
        check("条件5假名册拒绝不双过账本不变",
              rc != 0 and "非白名单" in out and "可 spawn" not in out
              and state_of("T-fake")["状态"] == "待派")
        # ---- 条件1 完成须审查回执；证据待补迁待审拒
        add_item(ledger, {**base, "id": "T-dep-done", "优先级": 1}, now)
        good_run, extra = make_running("T-dep-done", "route-dep")
        update_status(ledger, "T-dep-done", "待审", now)
        unregister("route-dep")
        err1 = refused(lambda: update_status(ledger, "T-dep-done", "完成", now))
        err2 = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(td / "不存在的回执.json")))
        check("条件1无审查回执/回执不存在迁完成拒绝",
              good_run and "审查回执" in err1 and "审查回执" in err2
              and state_of("T-dep-done")["状态"] == "待审", extra)
        # ---- 刑部复审条件1：空回执/坏 JSON/缺字段拒绝且账本不变
        empty_receipt = td / "空回执.json"
        empty_receipt.write_text("", encoding="utf-8")
        bad_receipt = td / "坏回执.json"
        bad_receipt.write_text("{不是JSON", encoding="utf-8")
        ledger_before = ledger.read_bytes()
        err_empty = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(empty_receipt)))
        err_bad = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(bad_receipt)))
        check("复审条件1空回执/坏JSON迁完成拒绝账本不变",
              "空" in err_empty and "坏 JSON" in err_bad
              and state_of("T-dep-done")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before,
              f" {err_empty} | {err_bad}")
        nofield = td / "缺字段回执.json"
        nofield.write_text('{"schema":"console-receipt/v1"}', encoding="utf-8")
        wrongschema = td / "错schema回执.json"
        wrongschema.write_text('{"schema":"别的/v9","result":"pass"}',
                               encoding="utf-8")
        err_nofield = refused(lambda: update_status(
            ledger, "T-dep-done", "封驳返工", now,
            review_receipt=str(nofield)))
        err_schema = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(wrongschema)))
        check("复审条件1缺result/错schema回执拒绝账本不变",
              "result" in err_nofield and "schema" in err_schema
              and state_of("T-dep-done")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before,
              f" {err_nofield} | {err_schema}")
        update_status(ledger, "T-dep-done", "完成", now,
                      review_receipt=str(receipt))
        check("条件1带审查回执迁完成通",
              state_of("T-dep-done")["状态"] == "完成"
              and state_of("T-dep-done")["审查回执"] == str(receipt))
        update_status(ledger, "T-evidence", "待派", now)
        good_run, extra = make_running("T-evidence", "route-ev")
        err = refused(lambda: update_status(ledger, "T-evidence", "待审", now))
        update_status(ledger, "T-evidence", "待审", now,
                      evidence=str(td / "evidence.md"))
        unregister("route-ev")
        check("条件6证据待补迁待审拒绝补齐后通",
              good_run and "证据" in err
              and state_of("T-evidence")["状态"] == "待审"
              and state_of("T-evidence")["证据待补"] is False, extra)
        # ---- 补满 + 条件7 写锁变体
        add_item(ledger, {**base, "id": "T-a", "优先级": 1,
                          "依赖": ["T-dep-done"],
                          "写锁": ["scripts/a.py"]}, now)
        add_item(ledger, {**base, "id": "T-b", "优先级": 2,
                          "写锁": ["scripts/a.py"]}, now)
        add_item(ledger, {**base, "id": "T-c", "优先级": 3,
                          "依赖": ["T-a"]}, now)
        add_item(ledger, {**base, "id": "T-d", "优先级": 4,
                          "待批准": True}, now)
        add_item(ledger, {**base, "id": "T-e", "优先级": 5}, now)
        add_item(ledger, {**base, "id": "T-f", "优先级": 6}, now)
        lock_variants = {
            "T-lock-dot": ["./scripts/held.py"],
            "T-lock-abs": [str(REPO / "scripts" / "held.py")],
            "T-lock-parent": ["scripts"],
            "T-lock-case": ["SCRIPTS/HELD.PY"],
            "T-lock-child": ["scripts/held.py/sub.py"],
            "T-lock-review": ["./scripts/review-held.py"],
        }
        for cid, locks in lock_variants.items():
            add_item(ledger, {**base, "id": cid, "优先级": 1,
                              "写锁": locks}, now)
        # 审查容量护栏另有专例；算数例放宽容量参数免待审存量干扰
        plan = refill_plan(ledger, workers, 4, now, review_capacity=10,
                           kill_switch=td / "no.kill", quota_live=quota_live)
        rec_ids = [r["id"] for r in plan["recommend"]]
        skipped = {s["id"]: s["reason"] for s in plan["skipped"]}
        check("补满算数对(真在跑1/约定4/应补3)",
              plan["running_count"] == 1 and plan["gap"] == 3
              and plan["recommend_count"] == 3, f" rec={rec_ids}")
        check("写锁冲突不并行推荐", "T-a" in rec_ids and "T-b" not in rec_ids
              and "写锁" in skipped.get("T-b", ""))
        check("条件7写锁./绝对/父目录/大小写/子路径/待审占用全拦",
              all(cid not in rec_ids and "写锁" in skipped.get(cid, "")
                  for cid in lock_variants)
              and "待审" in skipped.get("T-lock-review", ""),
              f" skipped={ {k: skipped.get(k) for k in lock_variants} }")
        check("依赖未满足/待批准不推荐",
              "T-c" not in rec_ids and "T-d" not in rec_ids)
        kill = td / "execution-loop.kill"
        kill.write_text("stop\n", encoding="utf-8")
        plan = refill_plan(ledger, workers, 4, now, kill_switch=kill,
                           quota_live=quota_live)
        check("kill switch 生效只告警不推荐",
              plan["kill_switch_on"] and plan["recommend_count"] == 0
              and bool(plan["alerts"]))
        plan = refill_plan(ledger, workers, 4, now, daily_spawn_limit=1,
                           kill_switch=td / "no.kill", quota_live=quota_live)
        check("单日 spawn 上限超限不推荐",
              plan["spawned_today"] >= 2 and plan["recommend_count"] == 0
              and bool(plan["alerts"]))
        plan = refill_plan(ledger, workers, 4, now, review_capacity=1,
                           kill_switch=td / "no.kill", quota_live=quota_live)
        check("审查席容量满不推荐同审查席",
              plan["recommend_count"] == 0
              and any("审查席" in s["reason"] for s in plan["skipped"]))
        # ---- 条件4 kill/单日上限拦 prepare 与迁在跑
        add_item(ledger, {**base, "id": "T-guard", "优先级": 97}, now)
        rc, out = prepare("T-guard")  # kill 文件尚在账本同目录（缺省路径）
        check("条件4kill拦dispatch-prepare",
              rc != 0 and "kill switch" in out and "可 spawn" not in out
              and state_of("T-guard")["状态"] == "待派")
        kill.unlink()
        rc, out = prepare("T-guard")
        register("route-guard")
        kill.write_text("stop\n", encoding="utf-8")
        err = refused(lambda: update_status(
            ledger, "T-guard", "在跑", now, workers_path=workers,
            worker_id="route-guard"))
        kill.unlink()
        update_status(ledger, "T-guard", "在跑", now, workers_path=workers,
                      worker_id="route-guard")
        unregister("route-guard")
        update_status(ledger, "T-guard", "阻塞", now, reason="自测收尾")
        check("条件4kill拦迁在跑解除后通",
              rc == 0 and "kill switch" in err
              and state_of("T-guard")["状态"] == "阻塞")
        add_item(ledger, {**base, "id": "T-daily", "优先级": 97}, now)
        add_item(ledger, {**base, "id": "T-daily2", "优先级": 97}, now)
        rc, out = prepare("T-daily2")
        register("route-daily")
        day = now.astimezone(_tz()).date().isoformat()

        def set_daily(n):
            def apply(doc):
                doc["meta"].setdefault("daily_spawn", {})[day] = n
            mutate_ledger(ledger, apply)
        set_daily(DAILY_SPAWN_HARD_CAP)
        rc2, out2 = prepare("T-daily")
        err = refused(lambda: update_status(
            ledger, "T-daily2", "在跑", now, workers_path=workers,
            worker_id="route-daily"))
        check("条件4单日上限满拦prepare与迁在跑",
              rc == 0 and rc2 != 0 and "单日" in out2
              and "可 spawn" not in out2 and "单日" in err
              and state_of("T-daily2")["状态"] == "待派")
        set_daily(0)
        update_status(ledger, "T-daily2", "在跑", now, workers_path=workers,
                      worker_id="route-daily")
        unregister("route-daily")
        update_status(ledger, "T-daily2", "阻塞", now, reason="自测收尾")
        # ---- 条件4 心跳封顶 + --now 演练明标
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), \
                contextlib.redirect_stderr(buf):
            rc_hb = main(["--ledger", str(ledger), "--workers", str(workers),
                          "reconcile", "--heartbeat-minutes", "99999"])
        err = refused(lambda: reconcile(ledger, workers, now,
                                        ttl_sec=99999 * 60))
        check("条件4heartbeat-minutes超10拒绝不洗白",
              rc_hb == 2 and "只许" in buf.getvalue() and bool(err))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--ledger", str(ledger), "--workers", str(workers),
                  "--now", fmt_time(now), "reconcile"])
        drill_text = buf.getvalue()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--ledger", str(ledger), "--workers", str(workers),
                  "--now", fmt_time(now), "refill-plan", "--target", "4",
                  "--json"])
        try:
            drill_json = json.loads(buf.getvalue())
        except Exception:
            drill_json = {}
        check("条件4--now演练明标(人读+JSON)",
              "演练时刻" in drill_text
              and drill_json.get("演练时刻") == fmt_time(now))
        # ---- 条件8 claim/复检/并发/超时
        add_item(ledger, {**base, "id": "T-claim", "优先级": 97}, now)

        def set_claim(cid, token):
            def apply(doc):
                find_item(doc, cid)["准备中"] = {
                    "token": token, "pid": 0, "at": fmt_time(now)}
            mutate_ledger(ledger, apply)
        set_claim("T-claim", "other-token")
        rc, out = prepare("T-claim")
        check("条件8同id准备中claim拒绝不双清单",
              rc != 0 and "claim" in out and "可 spawn" not in out
              and state_of("T-claim")["状态"] == "待派")
        set_claim("T-claim", "test-token")

        def set_pending(cid):
            def apply(doc):
                find_item(doc, cid)["待批准"] = True
            mutate_ledger(ledger, apply)
        set_pending("T-claim")
        applied, res = _finalize_prepare(
            ledger, "T-claim", "test-token", "待派", now, True,
            task_path=good, seats=["gongbu-1", "xingbu"],
            fingerprint=file_sha256(good))
        it = state_of("T-claim")
        check("条件8收尾复检状态已变拒绝覆盖",
              not applied and it["状态"] == "待派" and it["待批准"]
              and not it["可派"] and it["准备中"] == "")
        add_item(ledger, {**base, "id": "T-concurrent", "优先级": 97}, now)
        results = []
        threads = [threading.Thread(
            target=lambda: results.append(prepare("T-concurrent")))
            for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        check("条件8并发同id只一清单",
              sum(1 for _rc, o in results if "可 spawn" in o) == 1,
              f" rcs={[r for r, _o in results]}")
        add_item(ledger, {**base, "id": "T-timeout", "优先级": 97}, now)
        rc, out = prepare("T-timeout", timeout_sec=0.01)
        it = state_of("T-timeout")
        check("条件8子进程超时标阻塞写明",
              rc != 0 and it["状态"] == "阻塞" and "超时" in it["阻塞原因"]
              and "可 spawn" not in out)
        # ---- 家族/额度预检（第二阶段收口）
        pq_item = {**base, "id": "T-pq"}
        check("预检不同席不同家族额度真读放行",
              family_quota_precheck(pq_item, quota_live, now)[0])
        check("预检同席阻塞", not family_quota_precheck(
            {**pq_item, "审查席": "工部"}, quota_live, now)[0])
        check("预检同家族阻塞", not family_quota_precheck(
            {**pq_item, "审查家族": "glm"}, quota_live, now)[0])
        check("预检家族缺失阻塞不猜", not family_quota_precheck(
            {**pq_item, "负责家族": "", "审查家族": ""}, quota_live, now)[0])
        check("预检额度未知(ok≠true)阻塞不编数", not family_quota_precheck(
            {**pq_item, "审查通道": "kimi"}, quota_live, now)[0])
        check("预检Codex通道阻塞", not family_quota_precheck(
            {**pq_item, "负责通道": "codex"}, quota_live, now)[0])
        check("预检quota文件缺失阻塞", not family_quota_precheck(
            pq_item, td / "no-quota.json", now)[0])
        stale_q = td / "quota-stale.json"
        stale_q.write_text(json.dumps({
            "fetched_at": fmt_time(now - timedelta(hours=30)),
            "stale": False, "providers": [
                {"provider": "glm", "ok": True,
                 "raw": {"data": {"limits": [{"remaining": 9}]}}},
                {"provider": "minimax", "ok": True,
                 "lanes": [{"remain_week_pct": 9}]}]}), encoding="utf-8")
        check("预检额度读数过期阻塞", not family_quota_precheck(
            pq_item, stale_q, now)[0])
        add_item(ledger, {**base, "id": "T-pq-block", "优先级": 98,
                          "负责家族": "", "审查家族": ""}, now)
        rc, out = prepare("T-pq-block")
        check("预检阻塞拦dispatch-prepare明标",
              rc != 0 and "家族/额度预检阻塞" in out and "可 spawn" not in out
              and state_of("T-pq-block")["状态"] == "待派")
        plan = refill_plan(ledger, workers, 99, now, review_capacity=99,
                           daily_spawn_limit=99,
                           kill_switch=td / "no.kill", quota_live=quota_live)
        check("预检阻塞refill不推荐明标原因",
              "T-pq-block" not in [r["id"] for r in plan["recommend"]]
              and any(s["id"] == "T-pq-block"
                      and "家族/额度预检阻塞" in s["reason"]
                      for s in plan["skipped"]))
        # ---- 账本损坏
        ledger.write_text("{坏掉的账本", encoding="utf-8")
        try:
            read_ledger(ledger)
            check("损坏账本拒绝运行", False)
        except LedgerCorrupt:
            baks = list(td.glob("commitments.json.corrupt-*"))
            check("损坏账本备份留证不覆盖",
                  len(baks) == 1 and "坏掉" in baks[0].read_text(encoding="utf-8")
                  and ledger.read_text(encoding="utf-8") == "{坏掉的账本")
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="承诺账本+派发包装器+队列补满计划",
                                 add_help=False)
    ap.add_argument("--ledger", default=os.environ.get(
        "CONSOLE_COMMITMENTS", str(DEFAULT_LEDGER)))
    ap.add_argument("--workers", default=os.environ.get(
        "WORKERS_LIVE", str(DEFAULT_WORKERS)))
    ap.add_argument("--now", default=None, help="ISO 时刻覆写（演练/自测）")
    ap.add_argument("--quota-live", default=None,
                    help="额度真读文件（缺省 backend/data/quota-live.json）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-h", "--help", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("add", help="承诺入账（核心字段必填，证据可后补明标）")
    p.add_argument("--id", required=True)
    p.add_argument("--goal", required=True)
    p.add_argument("--auth", required=True, help="授权来源（必填）")
    p.add_argument("--root", required=True, help="根目标及版本（必填）")
    p.add_argument("--scope", required=True, help="范围/保留项（必填）")
    p.add_argument("--budget", required=True)
    p.add_argument("--acceptance", required=True)
    p.add_argument("--owner", required=True, help="负责席（必填）")
    p.add_argument("--reviewer", required=True, help="审查席（必填）")
    p.add_argument("--status", default="待派")
    p.add_argument("--next", required=True, help="下一动作（必填）")
    p.add_argument("--patrol", required=True, help="巡检时间 ISO（必填）")
    p.add_argument("--evidence", default="", help="证据路径（可后补，账本明标证据待补）")
    p.add_argument("--priority", type=int, default=100)
    p.add_argument("--depends", default="", help="逗号分隔账本 id")
    p.add_argument("--locks", default="", help="逗号分隔写锁/文件路径")
    p.add_argument("--pending-approval", action="store_true")
    p.add_argument("--worker-id", default="")
    p.add_argument("--owner-family", default="", help="负责家族（预检必填）")
    p.add_argument("--reviewer-family", default="", help="审查家族（须≠负责家族）")
    p.add_argument("--owner-channel", default="", help="负责通道 provider（quota-live 真读）")
    p.add_argument("--reviewer-channel", default="", help="审查通道 provider（禁 codex）")

    p = sub.add_parser("list", help="列账本")
    p.add_argument("--status", default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("update-status", help="状态迁移（硬校验：可派/登记/审查回执/护栏）")
    p.add_argument("--id", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--next", default=None)
    p.add_argument("--evidence", default=None)
    p.add_argument("--reason", default=None)
    p.add_argument("--worker-id", default=None)
    p.add_argument("--patrol", default=None)
    p.add_argument("--review-receipt", default=None,
                   help="独立审查回执路径（迁完成/封驳返工必填：非空、JSON 可解析、"
                   "schema=console-receipt/v1 且 result 非空）")
    p.add_argument("--kill-switch", default=None,
                   help="缺省账本同目录 execution-loop.kill")
    p.add_argument("--daily-spawn-limit", type=int,
                   default=DAILY_SPAWN_HARD_CAP)

    p = sub.add_parser("reconcile", help="账本与登记对账，有告警 exit 1")
    p.add_argument("--json", action="store_true")
    p.add_argument("--heartbeat-minutes", type=int, default=10,
                   help="只许 ≤10（更严可、更松拒绝，不许洗白过期心跳）")

    p = sub.add_parser("dispatch-prepare", help="注入→闸门双过才放行")
    p.add_argument("--id", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--seats", nargs="+", required=True)
    p.add_argument("--seats-dir", default=str(REPO / "bots"))
    p.add_argument("--roster", default=None)
    p.add_argument("--record-dir", default=None,
                   help="闸门违规回执目录（缺省走闸门默认落盘，不放宽）")
    p.add_argument("--force", action="store_true",
                   help="已可派也重备（缺省幂等不双清单）")
    p.add_argument("--kill-switch", default=None,
                   help="缺省账本同目录 execution-loop.kill")
    p.add_argument("--daily-spawn-limit", type=int,
                   default=DAILY_SPAWN_HARD_CAP)
    p.add_argument("--timeout-seconds", type=float,
                   default=PREPARE_TIMEOUT_SEC,
                   help="注入/闸门子进程超时秒数（须 0<秒≤600）")

    p = sub.add_parser("refill-plan", help="队列补满计划（只产计划不真 spawn）")
    p.add_argument("--target", type=int, required=True)
    p.add_argument("--review-capacity", type=int, default=3)
    p.add_argument("--daily-spawn-limit", type=int, default=50)
    p.add_argument("--kill-switch", default=None,
                   help="缺省账本同目录 execution-loop.kill")
    p.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    if args.help or (not args.cmd and not args.selftest):
        print(__doc__)
        return 0 if args.help else 2
    if args.selftest:
        return _selftest()
    ledger = Path(args.ledger).expanduser()
    workers = Path(args.workers).expanduser()
    drill = bool(args.now)  # 刑部条件4：--now 覆写一切输出明标演练
    try:
        now = now_dt(args.now)
        if drill and not getattr(args, "json", False) \
                and args.cmd not in ("add", "update-status"):
            print(f"【演练时刻 --now={args.now}，非真时钟，结果不作真状态】")
        if args.cmd == "add":
            item = add_item(ledger, {
                "id": args.id, "目标": args.goal, "授权来源": args.auth,
                "根目标及版本": args.root, "范围/保留项": args.scope,
                "预算": args.budget, "验收": args.acceptance,
                "负责席": args.owner, "审查席": args.reviewer,
                "状态": args.status, "下一动作": args.next,
                "巡检时间": args.patrol, "证据路径": args.evidence,
                "优先级": args.priority,
                "依赖": [x.strip() for x in args.depends.split(",") if x.strip()],
                "写锁": [x.strip() for x in args.locks.split(",") if x.strip()],
                "待批准": args.pending_approval, "登记id": args.worker_id,
                "负责家族": args.owner_family, "审查家族": args.reviewer_family,
                "负责通道": args.owner_channel, "审查通道": args.reviewer_channel,
            }, now)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "list":
            doc = read_ledger(ledger)
            items = [i for i in doc["commitments"]
                     if not args.status or i.get("状态") == args.status]
            if args.json:
                out = {"meta": doc["meta"], "commitments": items}
                if drill:
                    out["演练时刻"] = args.now
                print(json.dumps(out, ensure_ascii=False, indent=1))
            else:
                for i in items:
                    print(f"{i.get('状态'):6} {i.get('id')}「{i.get('目标')}」"
                          f"负责 {i.get('负责席')} 审查 {i.get('审查席')} "
                          f"下一动作 {i.get('下一动作')} 巡检 {i.get('巡检时间')}")
                if not items:
                    print("（账本为空）")
            return 0
        if args.cmd == "update-status":
            item = update_status(ledger, args.id, args.to, now,
                                 next_action=args.next, evidence=args.evidence,
                                 reason=args.reason, worker_id=args.worker_id,
                                 patrol=args.patrol, workers_path=workers,
                                 review_receipt=args.review_receipt,
                                 kill_switch=args.kill_switch,
                                 daily_spawn_limit=args.daily_spawn_limit)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "reconcile":
            if not (1 <= args.heartbeat_minutes <= 10):
                print(f"✗ --heartbeat-minutes {args.heartbeat_minutes} 拒绝："
                      "只许 1–10（更严可、更松不许洗白过期心跳）",
                      file=sys.stderr)
                return 2
            rep = reconcile(ledger, workers, now,
                            ttl_sec=args.heartbeat_minutes * 60)
            if drill:
                rep["演练时刻"] = args.now
                rep["note"] = f"【演练时刻 --now={args.now}】" + rep["note"]
            print_reconcile(rep, args.json)
            return 0 if rep["ok"] else 1
        if args.cmd == "dispatch-prepare":
            rc, out = dispatch_prepare(ledger, args.id, args.task, args.seats,
                                       args.seats_dir, now, roster=args.roster,
                                       record_dir=args.record_dir,
                                       force=args.force,
                                       kill_switch=args.kill_switch,
                                       daily_spawn_limit=args.daily_spawn_limit,
                                       timeout_sec=args.timeout_seconds,
                                       quota_live=args.quota_live)
            print(out)
            return rc
        if args.cmd == "refill-plan":
            plan = refill_plan(ledger, workers, args.target, now,
                               review_capacity=args.review_capacity,
                               daily_spawn_limit=args.daily_spawn_limit,
                               kill_switch=args.kill_switch,
                               quota_live=args.quota_live)
            if drill:
                plan["演练时刻"] = args.now
                plan["note"] = f"【演练时刻 --now={args.now}】" + plan["note"]
            print_refill(plan, args.json)
            return 0 if plan["ok"] else 1
    except LedgerCorrupt as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
