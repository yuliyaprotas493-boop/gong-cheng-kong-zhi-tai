"""execution_loop_helpers.py — execution_loop.py 第一刀抽出的基础助手簇（外审修复7）。

自 scripts/execution_loop.py 逐字搬移（行为零变化）：席位/名册白名单校验、
file_sha256、写锁规范化、暂停项目判定（唯一实现，relay 复用）、独占领取
凭据、迁移留痕、kill switch/单日上限护栏、时间解析/格式化。内含少量
文件系统/时钟读取，故名 helpers 不冒充纯函数。常量 SEATS_WHITELIST/
ROSTER_WHITELIST/DAILY_SPAWN_HARD_CAP 单源在本模块，execution_loop
import re-export，原入口与外部 import 路径不变。本模块不反向 import
execution_loop，无循环导入；import 时无 IO/时钟副作用。
"""
import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

__all__ = [
    "SEATS_WHITELIST", "ROSTER_WHITELIST", "DAILY_SPAWN_HARD_CAP",
    "_resolved", "seats_dir_allowed", "roster_allowed", "file_sha256",
    "normalize_lock", "lock_key", "locks_conflict",
    "PAUSED_KEYWORDS", "PAUSED_PROJECT_IDS", "PAUSED_ID_FIELDS",
    "_norm_text", "_all_strings", "is_paused",
    "_token_hash", "claim_of", "claim_active", "claim_expired",
    "_check_claim_token", "_trace", "default_kill_switch",
    "guard_block_reason", "_tz", "parse_time", "fmt_time", "now_dt",
]

# 刑部条件5：席位/名册来源白名单，假目录/假名册拒绝（CLI 无放行开关）。
SEATS_WHITELIST = [REPO / "bots", Path.home() / "workspace" / "bots"]
ROSTER_WHITELIST = [REPO / "backend" / "data" / "agent-roster.json"]
DAILY_SPAWN_HARD_CAP = 50   # prepare/迁在跑的单日上限参数不许调高过此数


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


# ---------------------------------------------------------------- 暂停项目（唯一实现，relay 复用）
PAUSED_KEYWORDS = ["种种"]
PAUSED_PROJECT_IDS = {"secondchance", "zhongzhong"}
PAUSED_ID_FIELDS = ("项目", "项目id", "项目ID", "project", "project_id",
                    "projectId", "repo", "仓库")


def _norm_text(s):
    """暂停判定唯一规范化（is_paused/transition 共用，刑部审继续开发
    条件2）：全角 ASCII 转半角、小写、繁体「種」归一、去空白与分隔符。
    与 Rust claim::normalize_text 同口径，claim/prepare/refill/
    update/adjudicate 五入口同拦全角/繁体/空格变体。"""
    half = "".join(chr(ord(ch) - 0xFEE0) if "\uFF01" <= ch <= "\uFF5E"
                   else ch for ch in str(s))
    return "".join(ch for ch in half.lower().replace("種", "种")
                   if not ch.isspace() and ch not in "-_.,/\u00b7\u3001\u200b\u200c\u200d\u2060\u00ad\ufe0f\ufeff")


def _all_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _all_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _all_strings(v)


def is_paused(item):
    """暂停项目判定唯一实现：结构化标识优先，其次全部文本字段与键名
    规范化（小写、去空白与 -/_、繁体歸一）匹配裸词/标识变体。宁误拦不漏放。"""
    if not isinstance(item, dict):
        return True
    for f in PAUSED_ID_FIELDS:
        v = item.get(f)
        if isinstance(v, str) and _norm_text(v) in PAUSED_PROJECT_IDS:
            return True
    for s_ in _all_strings(item):
        norm = _norm_text(s_)
        if any(_norm_text(k) in norm for k in PAUSED_KEYWORDS):
            return True
        if any(pid in norm for pid in PAUSED_PROJECT_IDS):
            return True
    return False


# ---------------------------------------------------------------- 独占领取凭据
def _token_hash(token):
    return hashlib.sha256(str(token or "").encode()).hexdigest()


def claim_of(item):
    c = item.get("领取") if isinstance(item, dict) else None
    return c if isinstance(c, dict) else {}


def claim_active(item, now):
    c = claim_of(item)
    exp = parse_time(c.get("expires_at"))
    return bool(c.get("token_hash")) and exp is not None and exp > now


def claim_expired(item, now):
    c = claim_of(item)
    exp = parse_time(c.get("expires_at"))
    return bool(c.get("token_hash")) and (exp is None or exp <= now)


def _check_claim_token(item, token, cid):
    c = claim_of(item)
    if not c.get("token_hash"):
        raise ValueError(f"承诺 {cid} 无领取记录，凭据校验拒绝，账本不变")
    if not token or _token_hash(token) != c["token_hash"]:
        raise ValueError(f"承诺 {cid} 领取凭据不符（token 错误/缺失），拒绝，账本不变")


def _trace(item, now, action, detail=""):
    item.setdefault("迁移留痕", []).append(
        {"at": fmt_time(now), "action": action, "detail": str(detail)[:500]})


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
