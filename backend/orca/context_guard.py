#!/usr/bin/env python3
"""上下文水位真读 + 自动压缩后端 (2026-12-15 用户令)。

病根: sessions-live.json 的 tokens.total 是累计用量, 不是当前上下文占用,
拿它算占比/过线全是误报。本文件逐家读会话记录算真实 contextTokens:
  claude-code/qoder/qoder-cn  transcript 最后一条 usage: input+cacheRead+cacheWrite
                              (Qoder CN token 置 0 只有 context_usage_ratio 真占比;
                               auto/fast 窗口 200k 有 compactUsage 实证可反推 token 并明标估算,
                               gf/m/df 等窗口无实证只给占比;国际版请求全 403 无 usage)
  codex                       rollout token_count.last_token_usage.input_tokens
                              (+cache_write), 窗口=model_context_window/task_started 字段
  opencode                    DB session_message 最后一条 assistant tokens:
                              input+cache.read+cache.write; 窗口查 /api/model limit
  zcode                       DB model_usage 最后一条 input+cache_read+cache_creation;
                              窗口查 context-models 缓存;失败行 tokens=0 明标原因
  gemini                      未接收集 -> contextTokens=null 明标 unsupported
未知一律带 unknownReason (api-error/no-usage/window-unknown/empty-session 等)
+ fallbackEstimate (transcript 可见字符/3 下限,不含系统提示,不作占比),不编占比。

处置 (policy 见 context-policy.json, 控制台可改):
  过线 = contextTokens>=thresholdTokens 或 usedPct>=thresholdPct
  idle 且过线且 autoCompact -> 自动压缩 (worker 子进程执行, 不阻塞巡检)
  running/刚活动 -> queued 等 idle, 不打断
  闲置>archiveIdleHours -> archived (只在控制台收起, 不删数据)
  费用超自动额度 / 不支持自动 / 压缩失败 -> approvals 出卡, 统筹/用户批
  批准决定读 context-approvals.json: [{id, decision: approve|skip, at}]
钱的规矩: Claude 压缩经本地包装脚本执行 (环境变量 CLAUDE_WRAP_SH,
  默认 ~/.claude-wrap.sh, 谁接谁配), 单次 --max-budget-usd 硬顶,
  当日累计 (本文件账本) 不超 policy.claudeDailyCapUsd (默认值可改);
  估算超 claudeAutoMaxUsd 的不自动压, 出审批卡。
落盘: context-live.json (控制台契约) + context-log.jsonl (留痕)
      + context-state.json (冷却/归档/费用账本) + context-policy.json
用法:
  context_guard.py --once          # 读+处置(压缩派 worker)+写 context-live.json
  context_guard.py --read-only     # 只读只写快照, 不处置
  context_guard.py --compact agent:sessionId [--force]  # 同步压一条(测试/手动)
  context_guard.py --probe agent:sessionId              # 只报真上下文
  context_guard.py --worker        # 内部: 执行队列里的压缩
不读凭据明文; OpenCode /api/model 响应只取 limit 字段, 原文不落盘不打印。
水位判定核 (window_for/seat_unknown_reason 分类/est_after/
claude_est_usd/collect 行水位 usedPct/overLine/idleHours/decide
处置 plan) 为 Rust 单判定 context-guard-check (加速Rust19,
backend/core-rust/src/context_guard.rs), 薄壳只提取事实,
agent/model/channel/title 原文不入 stdin, env 仅 PATH; 原判定
留 *_python 作 oracle/回滚 CONTEXT_GUARD_RUST_CHECK=0 纯 Python
降级非等价明标; 判定故障 fail-closed 不误压不造绿并记
LAST_RUST_ERROR (live 顶层 contextJudgeError 明标)。read_*
解析内算/build_seat_water 选择回退/collect 去重排序/压缩执行/
落盘组装留 Python 明标未迁。矩阵 scripts/matrix-context-guard.py。
"""
import argparse, hashlib, json, os, re, sqlite3, struct, subprocess, sys, time, log_bound, probe_guard
from datetime import datetime, timezone
from pathlib import Path

# --- 结构化降级日志 (外审修复4): 静默吞错改计数+限流 ---
# 固定键 site:ExcType 防膨胀; 首次与每 100 次落一行 stderr JSON, 其余只计数;
# 日志自身失败只计数不连坐主流程。计数读取面: stderr 降级行 +
# snapshot() live + main 摘要 degradedCounts;
# 键 site:ExcType 无路径/原文/pid; 进程内计数, 重启清零不假装持久。
_DEGRADED_COUNTS = {}
def _degraded(site, exc):
    key = site + ":" + type(exc).__name__
    n = _DEGRADED_COUNTS.get(key, 0) + 1
    _DEGRADED_COUNTS[key] = n
    if n == 1 or n % 100 == 0:
        try:
            print(json.dumps({"degraded": True, "module": __name__,
                              "site": site, "error": type(exc).__name__,
                              "message": _degraded_msg(exc), "count": n,
                              "at": int(time.time())}, ensure_ascii=False),
                  file=sys.stderr, flush=True)
        except Exception:
            _DEGRADED_COUNTS[key + ":logfail"] = \
                _DEGRADED_COUNTS.get(key + ":logfail", 0) + 1

def _degraded_msg(exc):
    """落日志前脱敏 (刑部条件2): home 路径缩写 + 疑似令牌参数值打码。"""
    import re as _re
    msg = str(exc)[:400].replace(str(Path.home()), "~")
    msg = _re.sub(r"/home/[^/\s\"']+", "~", msg)
    msg = _re.sub(r"(?i)(bearer)([\"':= ]+)[^\s\"',}]+", r"\1\2***", msg)
    msg = _re.sub(r"(?i)(token|api[_-]?key|secret|password|passwd|"
                  r"authorization)([\"':= ]+)(?:bearer[\"':= ]+)?[^\s\"',}]+",
                  r"\1\2***", msg)
    return msg[:200]
def degraded_counts():
    return dict(_DEGRADED_COUNTS)


HERE = Path(__file__).resolve().parent
HOME = Path.home()
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
SESSIONS = DATA / "sessions-live.json"
LIVE = DATA / "context-live.json"
POLICY_F = DATA / "context-policy.json"
APPROVALS_F = DATA / "context-approvals.json"
STATE_F = DATA / "context-state.json"
LOG_F = DATA / "context-log.jsonl"
QUEUE_F = DATA / "context-queue.json"
MODELS_CACHE = DATA / "context-models.json"
LOCK_F = DATA / ".context-guard.lock"
PATH_ENV = ":".join([str(HOME / ".npm-global/bin"), str(HOME / ".local/bin"),
                     str(HOME / ".opencode/bin"), os.environ.get("PATH", "")])

DEFAULT_POLICY = {
    "autoCompact": True,
    "thresholdTokens": 200000,
    "thresholdPct": 80,
    "archiveIdleHours": 72,
    # 费用闸 (Claude 中转): 自动压单次估算上限 / 硬顶 / 单日上限 / 估算单价(保守)
    # 以下金额为占位示例, 不是任何人的真实预算; 按自己的账在 context-policy.json 改
    "claudeAutoMaxUsd": 0.5,
    "claudeHardCapUsd": 1.0,
    "claudeDailyCapUsd": 20.0,
    "claudeEstUsdPerMTok": 4.5,
    "compactCooldownHours": 6,
    "maxAutoPerCycle": 3,
}
# 模型能力档案 (声明窗口; 读不到的给 null 明标未知, 不编)
WINDOW_TABLE = [
    (re.compile(r"claude-sonnet-5"), 1000000),   # CLI modelUsage 实报 contextWindow
    (re.compile(r"claude"), 200000),
    (re.compile(r"gemini"), 1000000),
]
SUPPORTED = {"claude-code", "codex", "opencode", "qoder", "qoder-cn"}  # 可自动压缩
READ_SUPPORTED = SUPPORTED | {"zcode"}  # 可真读水位 (zcode 无压缩通道)
# Qoder CN 窗口实证: compactUsage.input_tokens/context_usage_ratio 在全部
# transcript 中 11 个样本 (auto 10 + fast 1) 精确等于 200000 (2026-12-15 查)。
# gfmodel/mmodel/dfmodel/qfmodel 无 compact 样本,窗口未知,只给 provider 真占比。
QODER_CN_WINDOW_EVIDENCE = {"auto": 200000, "fast": 200000}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------- 14 席逐席水位 (2026-12-18 水位B) ----------
# 病根: 水位是会话级的, 席位是档案级的, 两边从没接线 —— 前端只能按
# "同平台"猜, GLM/MiniMax 席平台名与会话 agent 名对不上恒显读不到。
# 接线口径: 会话 cwd 落在 ~/workspace/bots/<席>/ 档案目录下才归属该席
# (与 hud/bots_map.seat_for_cwd 同口径); 归属不到不拿同平台会话冒充。
# API 密钥壳 (GLM/MiniMax 连接) 是无状态调用、没有持久会话记录, 本席
# 当前上下文在派活层记录每次请求 input tokens 之前不存在真值, 明标原因。
BOTS_DIR = Path(os.environ.get("CONSOLE_BOTS_DIR", str(HOME / "workspace" / "bots")))
_SEAT_HEAD = re.compile(r"^#\s*([^\s（(]+)\s*(?:[（(]([^）)]*)[）)])?")
_SEAT_CHANNEL = re.compile(r"持续来源[:：]\s*(.+)")


def load_seats(bots_dir=None):
    """[{seatId,name,fn,channel,dir}] 读 BOT.md 头行+持续来源; 缺失跳过不编席。"""
    root = Path(bots_dir or BOTS_DIR)
    seats = []
    if not root.is_dir():
        return seats
    for d in sorted(root.iterdir()):
        bot_md = d / "BOT.md"
        if not bot_md.is_file():
            continue
        try:
            text = bot_md.read_text(encoding="utf-8", errors="ignore")
        except OSError as _degraded_exc:
            _degraded("context_guard.load_seats:117", _degraded_exc)
            continue
        lines = text.lstrip().splitlines()
        m = _SEAT_HEAD.match(lines[0]) if lines else None
        if not m:
            continue
        cm = _SEAT_CHANNEL.search(text)
        seats.append({
            "seatId": d.name, "name": m.group(1),
            "fn": (m.group(2) or "").strip(),
            "channel": (cm.group(1).strip() if cm else ""),
            "dir": str(d),
        })
    return seats


def seat_for_cwd(cwd, seats):
    """cwd 落哪席档案目录 (含子目录, 取最深); 认不出 (None,None)。"""
    if not cwd:
        return None, None
    try:
        target = Path(cwd).expanduser().resolve()
    except OSError:
        return None, None
    best, best_len = None, -1
    for seat in seats or []:
        try:
            rd = Path(seat["dir"]).resolve()
        except OSError as _degraded_exc:
            _degraded("context_guard.seat_for_cwd:145", _degraded_exc)
            continue
        if target == rd or (str(target) + os.sep).startswith(str(rd) + os.sep):
            if len(str(rd)) > best_len:
                best, best_len = seat, len(str(rd))
    return (best["seatId"], best["name"]) if best else (None, None)


def seat_unknown_reason_python(seat):
    """无归属会话时按绑定通道给真因 (人话+原码), 不拿 0/空白冒充。"""
    ch = seat.get("channel") or ""
    if "Muse本体" in ch:
        return ("host-not-exposed",
                "绑的是Muse本体：宿主不暴露上下文用量，采集器读不到本席水位")
    if re.search(r"agy|反重力|Gemini", ch, re.I):
        return ("unsupported-agent",
                f"绑的是{ch}：还没接水位采集（无会话用量读取），读不到本席水位")
    if re.search(r"GLM|MiniMax", ch, re.I):
        return ("api-shell-no-session",
                f"绑的是{ch}（API密钥壳）：无状态调用、没有持久会话记录，"
                "账本里还没有本席派活记录；下次派活回包经 seat_usage.py 落账后有真值")
    return ("no-seat-session",
            "没有 cwd 落在本席档案目录的会话，无法归属；不拿同平台会话冒充本席水位")


SEAT_USAGE_LEDGER = Path(os.environ.get(
    "CONSOLE_SEAT_USAGE_LEDGER", DATA / "seat-usage-ledger.jsonl"))
AGY_BRAIN_DIR = Path(os.environ.get(
    "CONSOLE_AGY_BRAIN_DIR", HOME / ".gemini" / "antigravity-cli" / "brain"))


def _window_for_model(model):
    """窗口: context-models 缓存精确命中优先, 否则 WINDOW_TABLE; 都没有 null 不编。"""
    if model:
        cache = load_json(MODELS_CACHE, {})
        models = cache.get("models") if isinstance(cache, dict) else None
        if isinstance(models, dict) and isinstance(models.get(model), int):
            return models[model]
    return window_for(model)


def seat_usage_latest():
    """派活回包 usage 账本 (seat_usage.py 落账) 每席最新一行。"""
    out = {}
    if not SEAT_USAGE_LEDGER.is_file():
        return out
    for ln in SEAT_USAGE_LEDGER.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = json.loads(ln)
        except Exception as _degraded_exc:
            _degraded("context_guard.seat_usage_latest:194", _degraded_exc)
            continue
        if r.get("seatId") and isinstance(r.get("contextTokens"), int):
            if r["seatId"] not in out or (r.get("ts") or "") > (out[r["seatId"]].get("ts") or ""):
                out[r["seatId"]] = r
    return out


def agy_latest_usage():
    """反重力 transcript 每步带 input/cache_read/output 真数 (2026-12-19 实查
    ~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl),
    取全机最新一条 usage 步; 只读 token 字段, 不读正文。无文件返回 None。"""
    best = None
    if not AGY_BRAIN_DIR.is_dir():
        return None
    for f in AGY_BRAIN_DIR.glob("*/.system_generated/logs/transcript.jsonl"):
        try:
            lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError as _degraded_exc:
            _degraded("context_guard.agy_latest_usage:212", _degraded_exc)
            continue
        for ln in lines:
            try:
                d = json.loads(ln)
            except Exception as _degraded_exc:
                _degraded("context_guard.agy_latest_usage:217", _degraded_exc)
                continue
            if not isinstance(d, dict) or not isinstance(d.get("input_tokens"), int):
                continue
            ts = d.get("created_at") or ""
            if best is None or ts > best["ts"]:
                cache = d.get("cache_read_tokens")
                best = {"ts": ts, "sessionId": f.parent.parent.parent.name,
                        "model": d.get("model"),
                        "contextTokens": d["input_tokens"] + (cache if isinstance(cache, int) else 0)}
    return best


def build_seat_water(seats, rows):
    """逐席水位行: 有归属会话给真值+活动时间, 没有给 unknownReason+人话。"""
    out = []
    for seat in seats:
        mine = [r for r in rows if r.get("seatId") == seat["seatId"]]
        # 优先有真读数, 再按最近活动 (无读数活动行不盖掉真数)
        mine.sort(key=lambda r: (r.get("contextTokens") is not None,
                                 r.get("lastActivityAt") or ""), reverse=True)
        row = mine[0] if mine else None
        base = {"seatId": seat["seatId"], "name": seat["name"],
                "fn": seat["fn"], "channel": seat["channel"]}
        if row is not None and row.get("contextTokens") is not None:
            out.append({**base,
                        "contextTokens": row["contextTokens"],
                        "windowTokens": row.get("windowTokens"),
                        "usedPct": row.get("usedPct"),
                        "agent": row.get("agent"), "model": row.get("model"),
                        "title": row.get("title"),
                        "lastActivityAt": row.get("lastActivityAt"),
                        "contextEstimated": bool(row.get("contextEstimated")),
                        "source": row.get("contextSource") or "归属会话真读",
                        "unknownReason": None, "reasonText": None})
        elif row is not None:
            code = row.get("unknownReason") or "no-usage-rows"
            out.append({**base, "contextTokens": None, "windowTokens": row.get("windowTokens"),
                        "usedPct": row.get("usedPct"), "agent": row.get("agent"),
                        "model": row.get("model"), "title": row.get("title"),
                        "lastActivityAt": row.get("lastActivityAt"),
                        "contextEstimated": False, "source": None,
                        "unknownReason": code,
                        "reasonText": row.get("actionNote") or f"归属会话没给出读数（{code}）"})
        else:
            # 回退真值源 (2026-12-19 水位B): 反重力席读 agy transcript 最新
            # usage 步; API 壳席读派活回包 usage 账本最新一行。都带活动时间,
            # 是"上次派活时"的真数不是现况冒充, 年龄由前端明标。
            fb = None
            if re.search(r"agy|反重力|Gemini", seat.get("channel") or "", re.I):
                agy = agy_latest_usage()
                if agy:
                    fb = {"contextTokens": agy["contextTokens"], "model": agy["model"],
                          "agent": "antigravity", "lastActivityAt": agy["ts"] or None,
                          "source": "agy transcript 最新 usage 步真数 "
                                    f"(input+cache_read, 会话 {agy['sessionId'][:8]})"}
            if fb is None:
                rec = seat_usage_latest().get(seat["seatId"])
                if rec:
                    fb = {"contextTokens": rec["contextTokens"], "model": rec.get("model"),
                          "agent": "api-shell", "lastActivityAt": rec.get("ts"),
                          "source": rec.get("source") or "派活回包 usage 真数"}
            if fb is not None:
                win = _window_for_model(fb["model"])
                out.append({**base, "contextTokens": fb["contextTokens"],
                            "windowTokens": win,
                            "usedPct": (round(fb["contextTokens"] / win * 100, 2)
                                        if win else None),
                            "agent": fb["agent"], "model": fb["model"],
                            "title": None, "lastActivityAt": fb["lastActivityAt"],
                            "contextEstimated": False, "source": fb["source"],
                            "unknownReason": None, "reasonText": None})
                continue
            code, text = seat_unknown_reason(seat)
            out.append({**base, "contextTokens": None, "windowTokens": None,
                        "usedPct": None, "agent": None, "model": None,
                        "title": None, "lastActivityAt": None,
                        "contextEstimated": False, "source": None,
                        "unknownReason": code, "reasonText": text})
    return out


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def atomic_write(p, obj):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def log_event(ev):
    ev = {"ts": now_iso(), **ev}
    log_bound.append_bounded(LOG_F, json.dumps(ev, ensure_ascii=False))
    return ev


def load_policy():
    pol = load_json(POLICY_F, None)
    if not isinstance(pol, dict):
        pol = dict(DEFAULT_POLICY)
        atomic_write(POLICY_F, pol)
        log_event({"event": "policy-created", "policy": pol})
    else:
        merged = {**DEFAULT_POLICY, **pol}
        if merged != pol:
            atomic_write(POLICY_F, merged)
        pol = merged
    return pol


def load_state():
    st = load_json(STATE_F, {})
    st.setdefault("sessions", {})
    st.setdefault("claudeSpend", {})
    st.setdefault("decisionsSeen", {})
    return st


def window_for_python(model):
    if not model:
        return None
    for rx, w in WINDOW_TABLE:
        if rx.search(str(model)):
            return w
    return None


# ---------- 真上下文读者 ----------
def tail_rows(p, tail_bytes=8_000_000):
    rows = []
    try:
        size = p.stat().st_size
        with p.open("rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
                f.readline()
            for raw in f:
                try:
                    rows.append(json.loads(raw))
                except Exception as _degraded_exc:
                    _degraded("context_guard.tail_rows:362", _degraded_exc)
    except Exception as _degraded_exc:
        _degraded("context_guard.tail_rows:364", _degraded_exc)
    return rows


def _fallback_estimate(chars):
    if not chars:
        return None
    return {"method": "transcript可见消息字符/3 下限估算,不含系统提示/工具定义,"
                      "不作占比不作过线判定",
            "visibleChars": chars, "tokensLowerBound": round(chars / 3)}


def read_claude_like(source_file, agent=None):
    """返回 dict(contextTokens, usedPct, windowTokens, unknownReason, ...)"""
    out = {"contextTokens": None, "usedPct": None, "windowTokens": None,
           "windowSource": None, "contextSource": None, "unknownReason": None,
           "lastCompactAt": None, "compactMarks": 0, "note": None}
    if not source_file or not Path(source_file).exists():
        out["note"] = "transcript missing"
        out["unknownReason"] = "transcript-missing"
        return out
    last_usage = None
    last_usage_ts = last_compact_ts = ""
    model = None
    api_error = None
    assistant_rows = 0
    visible_chars = 0
    compact_window = None
    compact_post_tokens = None
    for o in tail_rows(Path(source_file)):
        if not isinstance(o, dict):
            continue
        if o.get("type") == "runtime-config":
            model = o.get("model") or model
            if o.get("contextWindow"):
                out["windowTokens"] = o["contextWindow"]
                out["windowSource"] = "runtime-config.contextWindow"
        if o.get("isCompactSummary") or o.get("type") == "compact_boundary":
            out["compactMarks"] += 1
            ts = o.get("timestamp")
            if isinstance(ts, str):
                out["lastCompactAt"] = ts
                last_compact_ts = max(last_compact_ts, ts)
        cu = o.get("compactUsage") or {}
        if cu.get("input_tokens") and cu.get("context_usage_ratio"):
            compact_window = round(cu["input_tokens"] / cu["context_usage_ratio"])
        cm = o.get("compactMetadata") or {}
        if cm.get("postTokens") is not None:
            compact_post_tokens = cm["postTokens"]
        if o.get("isApiErrorMessage"):
            api_error = {"error": o.get("error"),
                         "displayErrorCode": o.get("displayErrorCode"),
                         "detail": str(o.get("errorDetails") or "")[:160]}
        msg = o.get("message") or {}
        if o.get("type") == "assistant":
            assistant_rows += 1
        if isinstance(msg, dict) and msg.get("content") is not None:
            visible_chars += len(json.dumps(msg["content"], ensure_ascii=False))
        u = msg.get("usage") or {}
        if isinstance(u, dict) and u:
            last_usage = u
            if isinstance(o.get("timestamp"), str):
                last_usage_ts = max(last_usage_ts, o["timestamp"])
    if compact_window and not out["windowTokens"]:
        out["windowTokens"] = compact_window
        out["windowSource"] = "compactUsage.input_tokens/context_usage_ratio 实证反推"
    if last_usage:
        inp = last_usage.get("input_tokens") or 0
        cr = last_usage.get("cache_read_input_tokens") or 0
        cc = last_usage.get("cache_creation_input_tokens") or 0
        # 中转首轮会把 input 与 cache_creation 重叠上报(实测 input98k/cc116k,
        # 真 prompt≈116k): 无 cacheRead 且 input 接近 cc 时取 max 防双算;
        # 正常轮次 input 是新增未缓存部分, 三者相加。
        if cr == 0 and cc > 0 and inp > 0.5 * cc:
            ctx = max(inp, cc)
        else:
            ctx = inp + cr + cc
        ratio = last_usage.get("context_usage_ratio")
        if ctx > 0:
            out["contextTokens"] = ctx
            out["contextSource"] = "usage.input+cacheRead+cacheWrite 真数"
        elif ratio is not None:
            out["usedPct"] = round(ratio * 100, 2)
            win = out["windowTokens"]
            if not win and agent == "qoder-cn":
                win = QODER_CN_WINDOW_EVIDENCE.get(model)
                if win:
                    out["windowTokens"] = win
                    out["windowSource"] = ("compactUsage实证:qoder-cn auto/fast "
                                           "11样本窗口精确200000")
            if win:
                out["contextTokens"] = round(ratio * win)
                out["contextEstimated"] = True
                out["contextSource"] = "provider真占比context_usage_ratio×实证窗口反推(估算)"
                out["note"] = "token被provider置0;占比为真数,token数由占比×窗口反推"
            else:
                out["unknownReason"] = "window-unknown-ratio-only"
                out["note"] = (f"占比为provider真数;模型{model}窗口无实证"
                               "(runtime-config.contextWindow为null,无compact样本),"
                               "token数不编")
        else:
            out["unknownReason"] = "usage-zero-no-ratio"
            out["note"] = "usage present but zero"
    elif api_error:
        out["unknownReason"] = f"api-error:{api_error['error']}"
        out["note"] = (f"请求失败无usage({api_error['error']} "
                       f"code={api_error['displayErrorCode']}),不是解析漏读;"
                       "替代口径见fallbackEstimate下限")
        out["apiError"] = api_error
    elif assistant_rows == 0:
        out["unknownReason"] = "no-assistant-yet"
        out["note"] = "只有user行,尚无assistant/usage,水位无从读"
    else:
        out["unknownReason"] = "no-usage-rows"
        out["note"] = "no usage rows in transcript"
    if out["contextTokens"] is None:
        out["fallbackEstimate"] = _fallback_estimate(visible_chars)
    if last_compact_ts and last_compact_ts > last_usage_ts and out["contextTokens"]:
        out["preCompactTokens"] = out["contextTokens"]
        out["contextTokens"] = None
        out["usedPct"] = None
        out["contextEstimated"] = False
        out["unknownReason"] = "compacted-awaiting-next-turn"
        # postTokens 只是摘要消息 token,不含系统基线,不能当全上下文
        out["compactPostTokens"] = compact_post_tokens
        out["note"] = ("已压缩,下一轮对话后刷新水位"
                       + (f";compactMetadata.postTokens={compact_post_tokens}"
                          "(仅摘要,不含系统基线)" if compact_post_tokens else ""))
        out["fallbackEstimate"] = _fallback_estimate(visible_chars)
    return out


def read_codex(source_file):
    out = {"contextTokens": None, "usedPct": None, "windowTokens": None,
           "windowSource": None, "contextSource": None, "unknownReason": None,
           "cumulativeTokens": None, "lastCompactAt": None, "compactMarks": 0, "note": None}
    if not source_file or not Path(source_file).exists():
        out["note"] = "rollout missing"
        out["unknownReason"] = "rollout-missing"
        return out
    task_error = None
    token_count_seen = False
    visible_chars = 0
    for o in tail_rows(Path(source_file)):
        if not isinstance(o, dict):
            continue
        pl = o.get("payload") or {}
        t = pl.get("type")
        if o.get("type") == "response_item" and t == "message":
            visible_chars += len(json.dumps(pl.get("content"), ensure_ascii=False))
        if o.get("type") == "compacted" or t in ("context_compaction", "compacted"):
            out["compactMarks"] += 1
            if isinstance(o.get("timestamp"), str):
                out["lastCompactAt"] = o["timestamp"]
        if o.get("type") == "event_msg" and t == "task_started" \
                and pl.get("model_context_window"):
            out["windowTokens"] = pl["model_context_window"]
            out["windowSource"] = "task_started.model_context_window"
        if o.get("type") == "event_msg" and t == "task_complete" and pl.get("error"):
            err = pl["error"]
            task_error = str(err.get("message") if isinstance(err, dict) else err)[:200]
        if o.get("type") == "event_msg" and t == "token_count":
            token_count_seen = True
            info = pl.get("info") or {}
            last = info.get("last_token_usage") or {}
            tot = info.get("total_token_usage") or {}
            if last.get("input_tokens") is not None:
                out["contextTokens"] = (last.get("input_tokens") or 0) + (last.get("cache_write_input_tokens") or 0)
                out["contextSource"] = "token_count.last_token_usage 真数"
            if tot.get("total_tokens") is not None:
                out["cumulativeTokens"] = tot["total_tokens"]
            if info.get("model_context_window"):
                out["windowTokens"] = info["model_context_window"]
                out["windowSource"] = "token_count.info.model_context_window"
    if out["contextTokens"] == 0 and out["compactMarks"]:
        out["contextTokens"] = None
        out["unknownReason"] = "compacted-awaiting-next-turn"
        out["note"] = "已压缩, 下一轮对话后刷新水位"
    if out["contextTokens"] is None and not out["note"]:
        if task_error:
            kind = ("usage-limit" if "usage limit" in task_error
                    else "model-unsupported" if "not supported" in task_error
                    else "task-error")
            out["unknownReason"] = f"api-error:{kind}"
            out["note"] = (f"请求失败无token_count({task_error[:120]}),不是解析漏读;"
                           "窗口为真数,替代口径见fallbackEstimate下限")
            out["apiError"] = {"error": kind, "detail": task_error}
        elif token_count_seen:
            out["unknownReason"] = "token-count-info-null"
            out["note"] = "token_count事件info为null,无last_token_usage"
        else:
            out["unknownReason"] = "no-token-count"
            out["note"] = "no token_count in rollout"
        out["fallbackEstimate"] = _fallback_estimate(visible_chars)
    return out


def opencode_models():
    cache = load_json(MODELS_CACHE, {})
    if cache.get("fetchedAtMs") and time.time() * 1000 - cache["fetchedAtMs"] < 3600_000:
        return cache.get("models") or {}
    if probe_guard.should_skip(MODELS_CACHE, PATH_ENV): return cache.get("models") or {}
    try:
        r = subprocess.run(["opencode", "api", "GET", "/api/model"],
                           capture_output=True, text=True, timeout=30,
                           env={**os.environ, "PATH": PATH_ENV}, stdin=subprocess.DEVNULL)
        data = (json.loads(r.stdout) or {}).get("data") or []
        models = {}
        for m in data:
            lim = (m.get("limit") or {}).get("context")
            if m.get("id") and lim:
                models[m["id"]] = lim
                if m.get("providerID"):
                    models[f"{m['providerID']}/{m['id']}"] = lim
        if models:
            atomic_write(MODELS_CACHE, {"fetchedAtMs": int(time.time() * 1000), "models": models}); probe_guard.clear_failure(MODELS_CACHE)
            return models
    except Exception as e:
        log_event({"event": "opencode-models-failed", "err": str(e)[:200]})
    probe_guard.note_failure(MODELS_CACHE, PATH_ENV)
    return cache.get("models") or {}


def read_opencode(session_id, models):
    out = {"contextTokens": None, "usedPct": None, "windowTokens": None,
           "windowSource": None, "contextSource": None, "unknownReason": None,
           "lastCompactAt": None, "compactMarks": 0, "note": None}
    db = HOME / ".local/share/opencode/opencode.db"
    if not db.exists():
        out["note"] = "opencode db missing"
        out["unknownReason"] = "db-missing"
        return out
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        s = con.execute("select model,time_compacting from session_v2 where id=?",
                        (session_id,)).fetchone()
        if s:
            try:
                mj = json.loads(s["model"]) if isinstance(s["model"], str) else {}
            except Exception:
                mj = {}
            mid, prov = mj.get("id"), mj.get("providerID")
            out["windowTokens"] = models.get(f"{prov}/{mid}") or models.get(mid)
            if out["windowTokens"]:
                out["windowSource"] = "opencode /api/model limit.context 缓存"
            if s["time_compacting"]:
                out["lastCompactAt"] = datetime.fromtimestamp(
                    s["time_compacting"] / 1000, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        rows = con.execute(
            "select type,data from session_message where session_id=? order by seq desc limit 60",
            (session_id,)).fetchall()
        if not rows:
            out["unknownReason"] = "empty-session"
            out["note"] = "session_message无任何行(刚建未发),水位无从读"
        for r in rows:
            if r["type"] in ("compaction", "compact"):
                out["compactMarks"] += 1
                try:
                    d = json.loads(r["data"])
                except Exception:
                    d = {}
                summary = d.get("summary")
                if summary and out["contextTokens"] is None:
                    # 摘要已生成: 水位≈系统基线(实测~13.5k)+摘要 token 估算
                    out["contextTokens"] = 13500 + round(len(summary) / 3)
                    out["contextEstimated"] = True
                    out["note"] = "压缩后估算(摘要长度), 下一轮对话后刷新真值"
                    break
                continue
            if r["type"] != "assistant":
                continue
            try:
                d = json.loads(r["data"])
            except Exception as _degraded_exc:
                _degraded("context_guard.read_opencode:638", _degraded_exc)
                continue
            if d.get("summary"):
                out["compactMarks"] += 1
            tok = d.get("tokens") or {}
            if tok:
                cache = tok.get("cache") or {}
                out["contextTokens"] = ((tok.get("input") or 0) + (cache.get("read") or 0)
                                        + (cache.get("write") or 0))
                out["contextSource"] = "session_message assistant tokens 真数"
                break
            if d.get("error") and not out["note"]:
                err = d["error"]
                etype = err.get("type") if isinstance(err, dict) else str(err)
                out["unknownReason"] = f"api-error:{etype}"
                out["note"] = (f"assistant请求失败无tokens({etype}),不是解析漏读;"
                               "下一轮成功后刷新真值")
                out["apiError"] = {"error": etype,
                                   "detail": str((err or {}).get("message") or "")[:160]
                                   if isinstance(err, dict) else ""}
        con.close()
    except Exception as e:
        out["note"] = f"db read failed: {str(e)[:120]}"
        out["unknownReason"] = "db-read-failed"
    if out["contextTokens"] is None and not out["note"]:
        out["unknownReason"] = "no-assistant-tokens"
        out["note"] = "no assistant tokens yet"
    return out


def read_zcode(session_id, models):
    """ZCode DB model_usage 真读: 最后一条 input+cache_read+cache_creation。"""
    out = {"contextTokens": None, "usedPct": None, "windowTokens": None,
           "windowSource": None, "contextSource": None, "unknownReason": None,
           "cumulativeTokens": None, "lastCompactAt": None, "compactMarks": 0,
           "note": None}
    db = HOME / ".zcode/cli/db/db.sqlite"
    if not db.exists():
        out["note"] = "zcode db missing"
        out["unknownReason"] = "db-missing"
        return out
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "select model_id,status,input_tokens,output_tokens,reasoning_tokens,"
            "cache_creation_input_tokens,cache_read_input_tokens,error_type,"
            "error_message from model_usage where session_id=? "
            "order by started_at desc", (session_id,)).fetchall()
        con.close()
    except Exception as e:
        out["note"] = f"zcode db read failed: {str(e)[:120]}"
        out["unknownReason"] = "db-read-failed"
        return out
    if not rows:
        out["unknownReason"] = "no-model-usage-rows"
        out["note"] = "model_usage无行,尚无模型请求记录"
        return out
    out["cumulativeTokens"] = sum(
        (r["input_tokens"] or 0) + (r["output_tokens"] or 0)
        + (r["reasoning_tokens"] or 0) for r in rows)
    last = rows[0]
    mid = last["model_id"]
    if mid:
        win = models.get(mid) or models.get(mid.lower()) or \
            next((v for k, v in models.items() if k.lower() == mid.lower()), None)
        if win:
            out["windowTokens"] = win
            out["windowSource"] = "context-models缓存(opencode /api/model limit)"
    ctx = ((last["input_tokens"] or 0) + (last["cache_read_input_tokens"] or 0)
           + (last["cache_creation_input_tokens"] or 0))
    if ctx > 0:
        out["contextTokens"] = ctx
        out["contextSource"] = "model_usage input+cache_read+cache_creation 真数"
    else:
        detail = str(last["error_message"] or "")[:160]
        kind = ("insufficient-balance" if "Insufficient balance" in detail
                else last["error_type"] or last["status"] or "zero-usage")
        out["unknownReason"] = f"api-error:{kind}"
        out["note"] = (f"model_usage真读到但tokens全0(status={last['status']},"
                       f"{detail[:100]}),请求未成功,不是未接收集")
        out["apiError"] = {"error": kind, "detail": detail}
    return out


def claude_running_ids():
    """注册表 pid 存活且 busy 的 claude 会话 (死 pid 的陈旧注册不算)。"""
    out = set()
    d = HOME / ".claude/sessions"
    if d.exists():
        for p in d.glob("*.json"):
            try:
                o = json.loads(p.read_text())
                pid = int(o.get("pid") or 0)
                os.kill(pid, 0)
                if o.get("status") == "busy" and o.get("sessionId"):
                    out.add(o["sessionId"])
            except Exception as _degraded_exc:
                _degraded("context_guard.claude_running_ids:735", _degraded_exc)
    return out


def approval_id(agent, sid):
    return "ctx-" + hashlib.sha1(f"{agent}:{sid}".encode()).hexdigest()[:12]


def est_after_python(ctx):
    return max(8000, round(ctx * 0.15)) if ctx else None


def claude_est_usd_python(ctx, pol):
    return round((ctx or 0) / 1e6 * pol["claudeEstUsdPerMTok"], 4)


def today_spend(state):
    day = datetime.now().strftime("%Y-%m-%d")
    return round(state["claudeSpend"].get(day, 0.0), 4), day



# ---- Rust 单判定薄壳 (加速Rust19) ----
# 判定单源 console-core context-guard-check --stdin
# (backend/core-rust/src/context_guard.rs): window_for/
# seat_unknown_reason 分类/est_after/claude_est_usd/
# collect 行水位 (usedPct/overLine/idleHours)/decide 处置
# plan。薄壳只提取事实保 oracle 访问/短路顺序, agent/
# sessionId/title/cwd/model/channel/lastError/decision
# 原文不入 stdin (分类送布尔、字符串比较送结果布尔/异常、
# note 送类别码), 数值保类型编码, env 仅 PATH。原判定留
# *_python 作 oracle/回滚 (CONTEXT_GUARD_RUST_CHECK=0 纯
# Python 降级非等价明标)。fail-closed: window=null、席位
# judge-unavailable、est_after=null、claude_est=inf 拦费用
# 闸、collect 不算 usedPct/overLine=False/idle=null、
# decide 无 job 无 approval 逐行 none+判定不可用 note, 记
# LAST_RUST_ERROR, 不误压不造绿。假 verdict 护栏: verdict
# 须与全部事实 expected 严格相等 (浮点 bits, guard 只拒
# 不放行); 语义级假 verdict 属二进制信任边界。未迁明标:
# read_* 解析内算、build_seat_water 选择/回退 IO、collect
# 去重排序与 IO、压缩执行器、today_spend/approval_id、
# 落盘/log 组装留 Python。collect/decide 批量判定异常序
# 差明标: 全部事实先提取后一次 spawn, decide 逐行 plan
# 按序 apply 后抛首 exc (部分变更与 oracle 同口径),
# collect 判定 exc 在全部会话读完后抛。
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5
_FAIL_CLOSED_NOTE = "判定不可用(context-guard-check fail-closed,未自动处置)"


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    return os.environ.get("CONTEXT_GUARD_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _judge_many(cases, expecteds):
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": cases}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "context-guard-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != len(cases)
            or any(not isinstance(r, dict) or r.get("status") != "ok"
                   or not isinstance(r.get("value"), str)
                   for r in doc["results"])):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    verdicts = [r["value"] for r in doc["results"]]
    for verdict, expected in zip(verdicts, expecteds):
        if expected is None or verdict != expected:
            raise _RustUnavailable(
                "malformed_result: verdict contradicts facts")
    return verdicts


def _expected(fn, *args):
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - 护栏恒拒不放行
        return None


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _bits(x):
    if x != x:
        return "nan"
    return format(struct.unpack("<Q", struct.pack("<d", x))[0], "016x")


def _unbits(text):
    if text == "nan":
        return float("nan")
    return struct.unpack("<d", struct.pack("<Q", int(text, 16)))[0]


def _int_repr(v):
    try:
        return str(v)
    except ValueError:
        pass
    n = int(v)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n)
    chunks = []
    while n:
        n, rem = divmod(n, 10 ** 1000)
        chunks.append(rem)
    head = str(chunks.pop())
    return sign + head + "".join(f"{c:01000d}" for c in reversed(chunks))


def _enc(v):
    if isinstance(v, bool):
        return {"t": "bool", "v": v}
    if isinstance(v, int):
        return {"t": "int", "v": _int_repr(v)}
    if isinstance(v, float):
        return {"t": "float", "v": repr(v)}
    return {"t": "other", "v": type(v).__name__}


def _dec(enc):
    t = enc["t"]
    if t == "int":
        return ("int", int(enc["v"]))
    if t == "float":
        return ("float", float(enc["v"]))
    if t == "bool":
        return ("bool", enc["v"])
    return ("other", enc["v"])


def _vtype(v):
    return v[0] if v[0] != "other" else v[1]


def _vseq(v):
    return v[0] == "other" and v[1] in (
        "str", "list", "tuple", "bytes", "bytearray")


def _vint(v):
    if v[0] == "int":
        return v[1]
    if v[0] == "bool":
        return 1 if v[1] else 0
    return None


class _ExcVerdict(Exception):
    def __init__(self, type_name, message):
        super().__init__(message)
        self.type_name, self.message = type_name, message


def _unsupported(op, a, b):
    raise _ExcVerdict(
        "TypeError",
        f"unsupported operand type(s) for {op}: "
        f"'{_vtype(a)}' and '{_vtype(b)}'")


def _vadd(a, b):
    x, y = _vint(a), _vint(b)
    if x is not None and y is not None:
        return ("int", x + y)
    if _vseq(a) and _vseq(b) and (a[1] == b[1] or (
            a[1] in ("bytes", "bytearray")
            and b[1] in ("bytes", "bytearray"))):
        return a
    if _vseq(a):
        if a[1] in ("bytes", "bytearray"):
            raise _ExcVerdict(
                "TypeError", f"can't concat {_vtype(b)} to {a[1]}")
        raise _ExcVerdict(
            "TypeError",
            f'can only concatenate {a[1]} (not "{_vtype(b)}") to {a[1]}')
    if a[0] == "other" or b[0] == "other":
        _unsupported("+", a, b)
    return ("float", float(a[1]) + float(b[1]))


def _vsub(a, b):
    x, y = _vint(a), _vint(b)
    if x is not None and y is not None:
        return ("int", x - y)
    if a[0] == "other" or b[0] == "other":
        _unsupported("-", a, b)
    return ("float", float(a[1]) - float(b[1]))


def _vmul(a, b):
    x, y = _vint(a), _vint(b)
    if x is not None and y is not None:
        return ("int", x * y)
    if _vseq(a) and y is not None:
        return a
    if _vseq(b) and x is not None:
        return b
    if _vseq(a) or _vseq(b):
        other = b if _vseq(a) else a
        raise _ExcVerdict(
            "TypeError",
            f"can't multiply sequence by non-int of type '{_vtype(other)}'")
    if a[0] == "other" or b[0] == "other":
        _unsupported("*", a, b)
    return ("float", float(a[1]) * float(b[1]))


def _vdiv(a, b):
    if a[0] == "other" or b[0] == "other":
        _unsupported("/", a, b)
    if float(b[1]) == 0.0:
        floaty = a[0] == "float" or b[0] == "float"
        raise _ExcVerdict(
            "ZeroDivisionError",
            "float division by zero" if floaty else "division by zero")
    try:
        return ("float", a[1] / b[1])
    except OverflowError as exc:
        raise _ExcVerdict("OverflowError", str(exc)) from None


_CMP_OPS = {
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}


def _vcmp(op, a, b, fact):
    # expected 侧比较模拟 (与 Rust cmp_op 同语义, 只拒不放行)
    if a[0] == "other" and b[0] == "other":
        if fact is None:
            raise RuntimeError("non-numeric cmp without fact")
        if "exc" in fact:
            raise _ExcVerdict(fact["exc"][0], fact["exc"][1])
        return fact["ok"]
    if fact is not None:
        raise RuntimeError("numeric cmp with fact")
    if a[0] == "other" or b[0] == "other":
        raise _ExcVerdict(
            "TypeError",
            f"'{op}' not supported between instances of "
            f"'{_vtype(a)}' and '{_vtype(b)}'")
    return _CMP_OPS[op](a[1], b[1])


def _exc_canon(exc):
    return _canon({"exc": [exc.type_name, exc.message]})


_EXC_TYPES = {"KeyError": KeyError, "TypeError": TypeError,
              "AttributeError": AttributeError,
              "ZeroDivisionError": ZeroDivisionError,
              "OverflowError": OverflowError, "ValueError": ValueError}


def _raise_verdict_exc(verdict):
    doc = json.loads(verdict)
    if "exc" in doc:
        type_name, message = doc["exc"]
        cls = _EXC_TYPES.get(type_name, RuntimeError)
        if cls is KeyError and len(message) >= 2 \
                and message[0] == "'" and message[-1] == "'":
            raise KeyError(message[1:-1])
        raise cls(message)
    return doc


def _pol_fact(pol, key):
    # 返回 (事实, 原值或 None); 访问/真值异常捕获 deferred
    try:
        v = pol[key]
        truthy = bool(v)
    except Exception as exc:  # noqa: BLE001
        return {"exc": [type(exc).__name__, str(exc)],
                "enc": None, "truthy": None}, None
    return {"exc": None, "enc": _enc(v), "truthy": truthy}, v


def _is_numeric_raw(v):
    return isinstance(v, (bool, int, float))


def _cmp_fact(a, b, op):
    # 两边非数值才送比较结果事实 (原文不入 stdin)
    if _is_numeric_raw(a) or _is_numeric_raw(b):
        return None
    try:
        return {"ok": bool(_CMP_OPS[op](a, b))}
    except Exception as exc:  # noqa: BLE001
        return {"exc": [type(exc).__name__, str(exc)]}


def _round_exc(v):
    return _ExcVerdict(
        "TypeError",
        f"type {_vtype(v)} doesn't define __round__ method")


# ---- window_for 薄壳 ----
_WINDOW_VALUES = [1000000, 200000, 1000000]


def _window_fact(model):
    if not model:
        return {"kind": "window", "modelTruthy": False,
                "hits": [None, None, None]}
    text = str(model)
    hits, matched = [], False
    for rx, _w in WINDOW_TABLE:
        if matched:
            hits.append(None)
        else:
            hit = bool(rx.search(text))
            hits.append(hit)
            matched = hit
    return {"kind": "window", "modelTruthy": True, "hits": hits}


def _window_expected(case):
    if not case["modelTruthy"]:
        if any(h is not None for h in case["hits"]):
            raise RuntimeError("hits must be null")
        return _canon({"window": None})
    for i, h in enumerate(case["hits"]):
        if h is True:
            if any(x is not None for x in case["hits"][i + 1:]):
                raise RuntimeError("hits after first must be null")
            return _canon({"window": _WINDOW_VALUES[i]})
        if h is not False:
            raise RuntimeError("hits shape")
    return _canon({"window": None})


def window_for(model):
    global LAST_RUST_ERROR
    if _rust_disabled():
        return window_for_python(model)
    fact = _window_fact(model)
    try:
        verdict = _judge_many(
            [fact], [_expected(_window_expected, fact)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return None
    LAST_RUST_ERROR = None
    return json.loads(verdict)["window"]


# ---- seat_unknown_reason 薄壳 ----
_SEAT_REASON_TEXT = {
    "host-not-exposed":
        "绑的是Muse本体：宿主不暴露上下文用量，采集器读不到本席水位",
    "no-seat-session":
        "没有 cwd 落在本席档案目录的会话，无法归属；不拿同平台会话冒充本席水位",
}


def _seat_reason_fact(seat):
    ch = seat.get("channel") or ""
    if "Muse本体" in ch:
        return {"kind": "seat_reason", "host": True,
                "agy": None, "shell": None}, ch
    if re.search(r"agy|反重力|Gemini", ch, re.I):
        return {"kind": "seat_reason", "host": False,
                "agy": True, "shell": None}, ch
    shell = bool(re.search(r"GLM|MiniMax", ch, re.I))
    return {"kind": "seat_reason", "host": False,
            "agy": False, "shell": shell}, ch


def _seat_reason_expected(case):
    if case["host"]:
        if case["agy"] is not None or case["shell"] is not None:
            raise RuntimeError("short-circuit facts")
        code = "host-not-exposed"
    elif case["agy"] is True:
        if case["shell"] is not None:
            raise RuntimeError("short-circuit facts")
        code = "unsupported-agent"
    elif case["agy"] is False and case["shell"] is True:
        code = "api-shell-no-session"
    elif case["agy"] is False and case["shell"] is False:
        code = "no-seat-session"
    else:
        raise RuntimeError("facts shape")
    return _canon({"code": code})


def seat_unknown_reason(seat):
    global LAST_RUST_ERROR
    if _rust_disabled():
        return seat_unknown_reason_python(seat)
    fact, ch = _seat_reason_fact(seat)
    try:
        verdict = _judge_many(
            [fact], [_expected(_seat_reason_expected, fact)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return ("judge-unavailable",
                _FAIL_CLOSED_NOTE + "；席位水位未知不编")
    LAST_RUST_ERROR = None
    code = json.loads(verdict)["code"]
    if code == "unsupported-agent":
        return (code, f"绑的是{ch}：还没接水位采集（无会话用量读取），"
                      "读不到本席水位")
    if code == "api-shell-no-session":
        return (code, f"绑的是{ch}（API密钥壳）：无状态调用、没有持久"
                      "会话记录，账本里还没有本席派活记录；下次派活回包经 "
                      "seat_usage.py 落账后有真值")
    return (code, _SEAT_REASON_TEXT[code])


# ---- est_after / claude_est_usd 薄壳 ----
def _est_after_expected_val(ctx, ctx_truthy):
    if not ctx_truthy:
        return None
    prod = _vmul(ctx, ("float", 0.15))
    if prod[0] != "float":
        raise _round_exc(prod)
    try:
        r = round(prod[1])
    except (OverflowError, ValueError) as exc:
        raise _ExcVerdict(type(exc).__name__, str(exc)) from None
    return str(max(8000, r))


def _est_after_expected(case):
    try:
        v = _est_after_expected_val(
            _dec(case["ctx"]), case["ctxTruthy"])
    except _ExcVerdict as exc:
        return _exc_canon(exc)
    return _canon({"value": v})


def est_after(ctx):
    global LAST_RUST_ERROR
    if _rust_disabled():
        return est_after_python(ctx)
    fact = {"kind": "est_after", "ctx": _enc(ctx),
            "ctxTruthy": bool(ctx)}
    try:
        verdict = _judge_many(
            [fact], [_expected(_est_after_expected, fact)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return None
    LAST_RUST_ERROR = None
    value = _raise_verdict_exc(verdict)["value"]
    return int(value) if value is not None else None


def _claude_est_expected_val(ctx, ctx_truthy, rate_fact):
    base = ctx if ctx_truthy else ("int", 0)
    div = _vdiv(base, ("float", 1e6))
    if rate_fact["exc"] is not None:
        raise _ExcVerdict(rate_fact["exc"][0], rate_fact["exc"][1])
    prod = _vmul(div, _dec(rate_fact["enc"]))
    if prod[0] != "float":
        raise _round_exc(prod)
    return round(prod[1], 4)


def _claude_est_expected(case):
    try:
        v = _claude_est_expected_val(
            _dec(case["ctx"]), case["ctxTruthy"], case["rate"])
    except _ExcVerdict as exc:
        return _exc_canon(exc)
    return _canon({"value": _bits(v)})


def claude_est_usd(ctx, pol):
    global LAST_RUST_ERROR
    if _rust_disabled():
        return claude_est_usd_python(ctx, pol)
    fact = {"kind": "claude_est", "ctx": _enc(ctx),
            "ctxTruthy": bool(ctx),
            "rate": _pol_fact(pol, "claudeEstUsdPerMTok")[0]}
    try:
        verdict = _judge_many(
            [fact], [_expected(_claude_est_expected, fact)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return float("inf")  # 费用闸 fail-closed: 不自动压
    LAST_RUST_ERROR = None
    return _unbits(_raise_verdict_exc(verdict)["value"])


def _mk_approval_from(row, aid, status, note, est_after_v, est_cost_v):
    return {"id": aid, "agent": row["agent"],
            "sessionId": row["sessionId"], "title": row["title"],
            "contextTokens": row["contextTokens"],
            "windowTokens": row["windowTokens"],
            "usedPct": row["usedPct"],
            "estAfterTokens": est_after_v,
            "estCostUsd": est_cost_v,
            "status": status,
            "note": note or row.get("actionNote")}


def mk_approval(row, aid, status, pol, note=None):
    # 访问序与 oracle dict 字面量一致: 字段访问在 est 计算前
    agent = row["agent"]
    row["sessionId"]; row["title"]
    ctx = row["contextTokens"]
    row["windowTokens"]; row["usedPct"]
    est_a = est_after(ctx)
    est_c = claude_est_usd(ctx, pol) if agent == "claude-code" else 0
    return _mk_approval_from(row, aid, status, note, est_a, est_c)


# ---- collect 行水位薄壳 ----
def _row_water_python(ctx, win, used_in, pol, last_ms, now_ms):
    used = used_in
    if used is None and ctx is not None and win:
        used = round(ctx / win * 100, 2)
    idle_h = round((now_ms - last_ms) / 3600_000, 2) if last_ms else None
    over = bool((ctx is not None and ctx >= pol["thresholdTokens"])
                or (used is not None and used >= pol["thresholdPct"]))
    return used, over, idle_h


def _row_water_fact(ctx, win, used_in, pol, thr_facts, last_ms, now_ms):
    thr_t, thr_t_raw, thr_p, thr_p_raw = thr_facts
    return {
        "kind": "row_water",
        "ctx": _enc(ctx), "ctxIsNone": ctx is None,
        "win": _enc(win), "winTruthy": bool(win),
        "usedIn": _enc(used_in), "usedInIsNone": used_in is None,
        "thresholdTokens": thr_t, "thresholdPct": thr_p,
        "cmpTokens": (_cmp_fact(ctx, thr_t_raw, ">=")
                      if ctx is not None and thr_t["exc"] is None
                      else None),
        "cmpPct": (_cmp_fact(used_in, thr_p_raw, ">=")
                   if used_in is not None and thr_p["exc"] is None
                   else None),
        "lastMs": _enc(last_ms), "lastMsTruthy": bool(last_ms),
        "nowMs": repr(now_ms),
    }


def _row_water_expected(case):
    ctx, win = _dec(case["ctx"]), _dec(case["win"])
    used_in = _dec(case["usedIn"])
    try:
        if not case["usedInIsNone"]:
            used, passthrough = used_in, True
        elif not case["ctxIsNone"] and case["winTruthy"]:
            prod = _vmul(_vdiv(ctx, win), ("int", 100))
            if prod[0] != "float":
                raise _round_exc(prod)
            used, passthrough = ("float", round(prod[1], 2)), False
        else:
            used, passthrough = None, False
        if case["lastMsTruthy"]:
            div = _vdiv(_vsub(("float", float(case["nowMs"])),
                              _dec(case["lastMs"])), ("int", 3600000))
            if div[0] != "float":
                raise _round_exc(div)
            idle = round(div[1], 2)
        else:
            idle = None
        over = False
        if not case["ctxIsNone"]:
            thr = case["thresholdTokens"]
            if thr["exc"] is not None:
                raise _ExcVerdict(thr["exc"][0], thr["exc"][1])
            over = _vcmp(">=", ctx, _dec(thr["enc"]),
                         case["cmpTokens"])
        if not over and used is not None:
            thr = case["thresholdPct"]
            if thr["exc"] is not None:
                raise _ExcVerdict(thr["exc"][0], thr["exc"][1])
            over = _vcmp(">=", used, _dec(thr["enc"]),
                         case["cmpPct"])
    except _ExcVerdict as exc:
        return _exc_canon(exc)
    return _canon({
        "used": ("passthrough" if passthrough
                 else _bits(used[1]) if used is not None else None),
        "over": over,
        "idle": _bits(idle) if idle is not None else None})


# ---- decide 处置判定薄壳 ----
def _access_exc(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        return [type(exc).__name__, str(exc)]
    return None


def _st_get(st, key):
    # 返回 (值, 真值, 异常); get/真值异常 deferred 到 oracle 点
    try:
        v = st.get(key)
        return v, bool(v), None
    except Exception as exc:  # noqa: BLE001
        return None, False, [type(exc).__name__, str(exc)]


def _decide_row_fact(row, decisions, archive_raw, archive_exc):
    # 返回 (事实, apply 上下文); 无条件访问异常入 preExc 按序抛
    ctx_apply = {"row": row, "st": None, "key": None, "aid": None,
                 "dec": None, "idle_h": 0}
    fact = {
        "preExc": None, "agentClaude": False, "agentSupported": False,
        "agentSupportedExc": None, "stateRunning": False,
        "stateAccessExc": None, "idle": _enc(0),
        "ctx": _enc(None), "ctxTruthy": False, "ctxAccessExc": None,
        "lastCompactGetExc": None, "lastCompactTruthy": False,
        "lastCompactAtMs": _enc(None),
        "ctxAtCompactGetExc": None, "ctxAtCompactTruthy": False,
        "ctxAtCompact": _enc(None),
        "archivedGetExc": None, "archivedTruthy": False,
        "cmpActivity": None, "cmpIdleArchive": None,
        "overLineAccessExc": None, "overLineTruthy": False,
        "decTruthy": False, "decKind": "other", "decGetExc": None,
        "decAtMsExc": None, "decAtMs": _enc(0),
        "approvalDoneExc": None, "approvalNotDone": False,
        "cooldownGetExc": None, "cooldownTruthy": False,
        "cooldownUntil": _enc(None),
        "jobAccessExc": None, "approvalAccessExc": None,
    }
    try:
        st, key = row["_st"], row["_key"]
        ctx_apply["st"], ctx_apply["key"] = st, key
        aid = approval_id(row["agent"], row["sessionId"])
        ctx_apply["aid"] = aid
        dec = decisions.get(aid)
        ctx_apply["dec"] = dec
        idle_raw = row["idleHours"]
        idle_h = idle_raw if idle_raw is not None else 0
        ctx_apply["idle_h"] = idle_h
    except Exception as exc:  # noqa: BLE001 - preExc 按行序抛
        fact["preExc"] = [type(exc).__name__, str(exc)]
        return fact, ctx_apply
    agent = row["agent"]
    fact["agentClaude"] = agent == "claude-code"
    try:
        fact["agentSupported"] = agent in SUPPORTED
    except Exception as exc:  # noqa: BLE001
        fact["agentSupportedExc"] = [type(exc).__name__, str(exc)]
    try:
        fact["stateRunning"] = row["state"] == "running"
    except Exception as exc:  # noqa: BLE001
        fact["stateAccessExc"] = [type(exc).__name__, str(exc)]
    fact["idle"] = _enc(idle_h)
    if archive_exc is None:
        fact["cmpIdleArchive"] = _cmp_fact(idle_h, archive_raw, ">")
    try:
        ctx_val = row["contextTokens"]
        fact["ctx"], fact["ctxTruthy"] = _enc(ctx_val), bool(ctx_val)
    except Exception as exc:  # noqa: BLE001
        fact["ctxAccessExc"] = [type(exc).__name__, str(exc)]
    v, truthy, exc = _st_get(st, "lastCompactAtMs")
    fact["lastCompactAtMs"] = _enc(v)
    fact["lastCompactTruthy"], fact["lastCompactGetExc"] = truthy, exc
    v, truthy, exc = _st_get(st, "ctxAtCompact")
    fact["ctxAtCompact"] = _enc(v)
    fact["ctxAtCompactTruthy"], fact["ctxAtCompactGetExc"] = truthy, exc
    archived_v, archived_truthy, archived_exc = _st_get(st, "archivedAtMs")
    fact["archivedTruthy"], fact["archivedGetExc"] = (
        archived_truthy, archived_exc)
    if archived_truthy:
        def _activity_cmp():
            archived_for = st.get("archivedForActivity")
            return (row["lastActivityAt"] or "") > (archived_for or "")
        try:
            fact["cmpActivity"] = {"ok": bool(_activity_cmp())}
        except Exception as exc2:  # noqa: BLE001
            fact["cmpActivity"] = {
                "exc": [type(exc2).__name__, str(exc2)]}
    try:
        fact["overLineTruthy"] = bool(row["overLine"])
    except Exception as exc:  # noqa: BLE001
        fact["overLineAccessExc"] = [type(exc).__name__, str(exc)]
    try:
        dec_truthy = bool(dec)
    except Exception as exc:  # noqa: BLE001
        dec_truthy = True
        fact["decGetExc"] = [type(exc).__name__, str(exc)]
    fact["decTruthy"] = dec_truthy
    if dec_truthy and fact["decGetExc"] is None:
        try:
            decision = dec.get("decision")
        except Exception as exc:  # noqa: BLE001
            fact["decGetExc"] = [type(exc).__name__, str(exc)]
            decision = None
        if decision == "skip":
            fact["decKind"] = "skip"
            try:
                fact["decAtMs"] = _enc(dec.get("atMs", 0))
            except Exception as exc:  # noqa: BLE001
                fact["decAtMsExc"] = [type(exc).__name__, str(exc)]
        elif decision == "approve":
            fact["decKind"] = "approve"
            try:
                done = st.get("approvalDoneId")
                fact["approvalNotDone"] = (
                    done != aid + str(dec.get("at")))
            except Exception as exc:  # noqa: BLE001
                fact["approvalDoneExc"] = [type(exc).__name__, str(exc)]
    v, truthy, exc = _st_get(st, "cooldownUntilMs")
    fact["cooldownUntil"] = _enc(v)
    fact["cooldownTruthy"], fact["cooldownGetExc"] = truthy, exc
    fact["jobAccessExc"] = _access_exc(
        lambda: (row["title"], row["cwd"], row["contextTokens"]))
    fact["approvalAccessExc"] = _access_exc(
        lambda: (row["title"], row["contextTokens"],
                 row["windowTokens"], row["usedPct"]))
    return fact, ctx_apply


def _plan_default():
    return {"action": None, "noteKind": None, "approval": None,
            "approvalNoteKind": None, "jobReason": None,
            "archiveSet": False, "unarchive": False,
            "estAfter": None, "estCost": None, "est": None,
            "exc": None}


def _expected_approval_est(plan, row, ctx, ctx_truthy, agent_claude,
                           rate_fact):
    # 与 Rust fill_approval_est 同序; exc 入 plan 返回 False
    if row["approvalAccessExc"] is not None:
        plan["exc"] = row["approvalAccessExc"]
        return False
    try:
        plan["estAfter"] = _est_after_expected_val(ctx, ctx_truthy)
    except _ExcVerdict as exc:
        plan["exc"] = [exc.type_name, exc.message]
        return False
    if agent_claude:
        try:
            plan["estCost"] = _bits(_claude_est_expected_val(
                ctx, ctx_truthy, rate_fact))
        except _ExcVerdict as exc:
            plan["exc"] = [exc.type_name, exc.message]
            return False
    else:
        plan["estCost"] = 0
    return True


def _decide_expected_row(row, dctx):
    # expected 侧逐行模拟 (与 Rust decide_row 同语义, 只拒不放行)
    plan = _plan_default()
    if row["preExc"] is not None:
        plan["exc"] = row["preExc"]
        return plan
    agent_claude = row["agentClaude"]
    idle, ctx = _dec(row["idle"]), _dec(row["ctx"])
    ctx_truthy = row["ctxTruthy"]
    if row["lastCompactGetExc"] is not None:
        plan["exc"] = row["lastCompactGetExc"]
        return plan
    recent = False
    try:
        if row["lastCompactTruthy"]:
            diff = _vsub(("float", dctx["nowMs"]),
                         _dec(row["lastCompactAtMs"]))
            if _vcmp("<", diff, ("int", 86400000), None):
                if row["ctxAccessExc"] is not None:
                    raise _ExcVerdict(*row["ctxAccessExc"])
                if row["ctxAtCompactGetExc"] is not None:
                    raise _ExcVerdict(*row["ctxAtCompactGetExc"])
                cac = _dec(row["ctxAtCompact"])
                base0 = cac if row["ctxAtCompactTruthy"] else ("int", 0)
                base = _vadd(_vmul(base0, ("float", 1.05)), ("int", 2000))
                ctx0 = ctx if ctx_truthy else ("int", 0)
                recent = _vcmp("<=", ctx0, base, None)
    except _ExcVerdict as exc:
        plan["exc"] = [exc.type_name, exc.message]
        return plan
    if row["stateAccessExc"] is not None:
        plan["exc"] = row["stateAccessExc"]
        return plan
    if not row["stateRunning"]:
        pol = dctx["archiveIdleHours"]
        if pol["exc"] is not None:
            plan["exc"] = pol["exc"]
            return plan
        try:
            archive = _vcmp(">", idle, _dec(pol["enc"]),
                            row["cmpIdleArchive"])
        except _ExcVerdict as exc:
            plan["exc"] = [exc.type_name, exc.message]
            return plan
        if archive:
            if row["archivedGetExc"] is not None:
                plan["exc"] = row["archivedGetExc"]
                return plan
            if not row["archivedTruthy"]:
                plan["archiveSet"] = True
            else:
                cmp_act = row["cmpActivity"]
                if cmp_act is None:
                    raise RuntimeError("cmpActivity required")
                if "exc" in cmp_act:
                    plan["exc"] = cmp_act["exc"]
                    return plan
                if cmp_act["ok"]:
                    plan["archiveSet"] = True
            plan["action"] = "archived"
            return plan
    if row["archivedGetExc"] is not None:
        plan["exc"] = row["archivedGetExc"]
        return plan
    if row["archivedTruthy"]:
        cmp_act = row["cmpActivity"]
        if cmp_act is None:
            raise RuntimeError("cmpActivity required")
        if "exc" in cmp_act:
            plan["exc"] = cmp_act["exc"]
            return plan
        if cmp_act["ok"]:
            plan["unarchive"] = True
    if row["overLineAccessExc"] is not None:
        plan["exc"] = row["overLineAccessExc"]
        return plan
    if not row["overLineTruthy"]:
        plan["action"] = "compacted" if recent else "none"
        return plan
    if recent:
        plan["action"] = "compacted"
        plan["noteKind"] = "compacted_recent"
        return plan
    dec_truthy, dec_kind = row["decTruthy"], row["decKind"]
    if dec_truthy and row["decGetExc"] is not None:
        plan["exc"] = row["decGetExc"]
        return plan
    if dec_truthy and dec_kind == "skip":
        if row["decAtMsExc"] is not None:
            plan["exc"] = row["decAtMsExc"]
            return plan
        try:
            skipped = _vcmp(">", _dec(row["decAtMs"]),
                            ("float", dctx["nowMs"] - 604800000.0), None)
        except _ExcVerdict as exc:
            plan["exc"] = [exc.type_name, exc.message]
            return plan
        if skipped:
            plan["action"] = "skipped"
            if _expected_approval_est(plan, row, ctx, ctx_truthy,
                                      agent_claude,
                                      dctx["claudeEstUsdPerMTok"]):
                plan["approval"] = "skipped"
                plan["approvalNoteKind"] = "row_note"
            return plan
    approved = False
    if dec_truthy and dec_kind == "approve":
        if row["approvalDoneExc"] is not None:
            plan["exc"] = row["approvalDoneExc"]
            return plan
        approved = row["approvalNotDone"]
    if row["stateRunning"]:
        plan["action"] = "queued"
        plan["noteKind"] = "queued_running"
        return plan
    try:
        just_active = _vcmp("<", idle, ("float", 0.17), None)
    except _ExcVerdict as exc:
        plan["exc"] = [exc.type_name, exc.message]
        return plan
    if just_active:
        plan["action"] = "queued"
        plan["noteKind"] = "queued_running"
        return plan
    if row["agentSupportedExc"] is not None:
        plan["exc"] = row["agentSupportedExc"]
        return plan
    if not row["agentSupported"]:
        plan["action"] = "unsupported"
        if _expected_approval_est(plan, row, ctx, ctx_truthy,
                                  agent_claude,
                                  dctx["claudeEstUsdPerMTok"]):
            plan["approval"] = "pending"
            plan["approvalNoteKind"] = "unsupported"
        return plan
    if row["cooldownGetExc"] is not None:
        plan["exc"] = row["cooldownGetExc"]
        return plan
    cooldown = _dec(row["cooldownUntil"])
    cooldown_val = cooldown if row["cooldownTruthy"] else ("int", 0)
    if not approved:
        try:
            cooling = _vcmp(">", cooldown_val,
                            ("float", dctx["nowMs"]), None)
        except _ExcVerdict as exc:
            plan["exc"] = [exc.type_name, exc.message]
            return plan
        if cooling:
            plan["action"] = "compact-failed"
            plan["noteKind"] = "cooldown"
            if _expected_approval_est(plan, row, ctx, ctx_truthy,
                                      agent_claude,
                                      dctx["claudeEstUsdPerMTok"]):
                plan["approval"] = "pending"
                plan["approvalNoteKind"] = "cooldown_note"
            return plan
    if agent_claude and not approved:
        if row["ctxAccessExc"] is not None:
            plan["exc"] = row["ctxAccessExc"]
            return plan
        try:
            est = _claude_est_expected_val(
                ctx, ctx_truthy, dctx["claudeEstUsdPerMTok"])
            plan["est"] = _bits(est)
            pol = dctx["claudeAutoMaxUsd"]
            if pol["exc"] is not None:
                raise _ExcVerdict(*pol["exc"])
            over_budget = _vcmp(">", ("float", est),
                                _dec(pol["enc"]), None)
            if not over_budget:
                spend_est = _vadd(_dec(dctx["spend"]), ("float", est))
                pol = dctx["claudeDailyCapUsd"]
                if pol["exc"] is not None:
                    raise _ExcVerdict(*pol["exc"])
                over_budget = _vcmp(">", spend_est,
                                    _dec(pol["enc"]), None)
        except _ExcVerdict as exc:
            plan["exc"] = [exc.type_name, exc.message]
            return plan
        if over_budget:
            plan["action"] = "approval"
            plan["noteKind"] = "claude_budget"
            if _expected_approval_est(plan, row, ctx, ctx_truthy,
                                      agent_claude,
                                      dctx["claudeEstUsdPerMTok"]):
                plan["approval"] = "pending"
                plan["approvalNoteKind"] = "claude_note"
            return plan
    pol = dctx["autoCompact"]
    if pol["exc"] is not None:
        plan["exc"] = pol["exc"]
        return plan
    if not pol["truthy"] and not approved:
        plan["action"] = "approval"
        if _expected_approval_est(plan, row, ctx, ctx_truthy,
                                  agent_claude,
                                  dctx["claudeEstUsdPerMTok"]):
            plan["approval"] = "pending"
            plan["approvalNoteKind"] = "auto_off"
        return plan
    pol = dctx["maxAutoPerCycle"]
    if pol["exc"] is not None:
        plan["exc"] = pol["exc"]
        return plan
    try:
        full = _vcmp(">=", ("int", dctx["jobsLen"]),
                     _dec(pol["enc"]), None)
    except _ExcVerdict as exc:
        plan["exc"] = [exc.type_name, exc.message]
        return plan
    if full and not approved:
        plan["action"] = "queued"
        plan["noteKind"] = "queued_full"
        return plan
    plan["action"] = "compact-queued"
    if row["jobAccessExc"] is not None:
        plan["exc"] = row["jobAccessExc"]
        return plan
    plan["jobReason"] = "approved" if approved else "auto-over-line"
    dctx["jobsLen"] += 1
    if approved:
        if _expected_approval_est(plan, row, ctx, ctx_truthy,
                                  agent_claude,
                                  dctx["claudeEstUsdPerMTok"]):
            plan["approval"] = "approved"
            plan["approvalNoteKind"] = "row_note"
    return plan


def _decide_expected(case):
    dctx = {"nowMs": float(case["nowMs"]), "spend": case["spend"],
            "archiveIdleHours": case["archiveIdleHours"],
            "autoCompact": case["autoCompact"],
            "claudeAutoMaxUsd": case["claudeAutoMaxUsd"],
            "claudeDailyCapUsd": case["claudeDailyCapUsd"],
            "maxAutoPerCycle": case["maxAutoPerCycle"],
            "claudeEstUsdPerMTok": case["claudeEstUsdPerMTok"],
            "jobsLen": 0}
    plans = []
    for row in case["rows"]:
        plan = _decide_expected_row(row, dctx)
        plans.append(plan)
        if plan["exc"] is not None:
            break
    return _canon({"plans": plans})


_NOTE_KINDS = {
    "compacted_recent": "已压缩, 下一轮对话后水位刷新",
    "queued_running": "正在跑/刚活动, 等 idle 再压, 不打断",
    "queued_full": "本轮自动压缩名额已满, 下轮处理",
}
_APPROVAL_NOTE_KINDS = {
    "unsupported": "该 CLI 无自动压缩通道, 需手动处理",
    "auto_off": "autoCompact 已关",
}


def _apply_decide_plan(ctx_apply, plan, pol, state, spend, now,
                       approvals, jobs):
    row, st, key = ctx_apply["row"], ctx_apply["st"], ctx_apply["key"]
    aid, dec = ctx_apply["aid"], ctx_apply["dec"]
    if aid is not None:
        row["approvalId"] = aid
    if plan["archiveSet"]:
        st["archivedAtMs"] = int(now * 1000)
        st["archivedForActivity"] = row["lastActivityAt"]
        state["sessions"][key] = st
        log_event({"event": "archived", "agent": row["agent"],
                   "sessionId": row["sessionId"],
                   "idleHours": ctx_apply["idle_h"],
                   "contextTokens": row["contextTokens"]})
    if plan["unarchive"]:
        st.pop("archivedAtMs", None)
        state["sessions"][key] = st
    if plan["action"] is not None:
        row["action"] = plan["action"]
    note_kind = plan["noteKind"]
    if note_kind in _NOTE_KINDS:
        row["actionNote"] = _NOTE_KINDS[note_kind]
    elif note_kind == "cooldown":
        row["actionNote"] = st.get("lastError") or "上次压缩失败, 冷却中"
    elif note_kind == "claude_budget":
        est = _unbits(plan["est"])
        row["actionNote"] = (
            f"Claude 压缩估算 ${est}, 超自动额度"
            f"(单次${pol['claudeAutoMaxUsd']}/"
            f"单日${pol['claudeDailyCapUsd']}, 今日已花${spend})")
    if plan["jobReason"] is not None:
        jobs.append({"agent": row["agent"],
                     "sessionId": row["sessionId"],
                     "title": row["title"], "cwd": row["cwd"],
                     "contextTokens": row["contextTokens"],
                     "reason": plan["jobReason"],
                     "approvalId": aid,
                     "decisionAt": (dec or {}).get("at")})
    if plan["approval"] is not None:
        ank = plan["approvalNoteKind"]
        if ank in _APPROVAL_NOTE_KINDS:
            note = _APPROVAL_NOTE_KINDS[ank]
        elif ank in ("cooldown_note", "claude_note"):
            note = row["actionNote"]
        else:
            note = None
        est_cost = plan["estCost"]
        approvals.append(_mk_approval_from(
            row, aid, plan["approval"], note,
            int(plan["estAfter"]) if plan["estAfter"] is not None
            else None,
            est_cost if isinstance(est_cost, int)
            else _unbits(est_cost)))


def decide(rows, pol, state, decisions):
    global LAST_RUST_ERROR
    if _rust_disabled():
        return decide_python(rows, pol, state, decisions)
    spend, _day = today_spend(state)
    now = time.time()
    pol_facts, pol_raw = {}, {}
    for key_name in ("archiveIdleHours", "autoCompact",
                     "claudeAutoMaxUsd", "claudeDailyCapUsd",
                     "maxAutoPerCycle", "claudeEstUsdPerMTok"):
        pol_facts[key_name], pol_raw[key_name] = _pol_fact(pol, key_name)
    facts, ctxs = [], []
    for row in rows:
        fact, ctx_apply = _decide_row_fact(
            row, decisions, pol_raw["archiveIdleHours"],
            pol_facts["archiveIdleHours"]["exc"])
        facts.append(fact)
        ctxs.append(ctx_apply)
    case = {"kind": "decide", "nowMs": repr(now * 1000),
            "spend": _enc(spend), "rows": facts, **pol_facts}
    try:
        verdict = _judge_many(
            [case], [_expected(_decide_expected, case)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        for row in rows:
            try:
                row["approvalId"] = approval_id(
                    row["agent"], row["sessionId"])
            except Exception:  # noqa: BLE001
                pass
            row["action"] = "none"
            row["actionNote"] = _FAIL_CLOSED_NOTE
        return [], []
    LAST_RUST_ERROR = None
    plans = json.loads(verdict)["plans"]
    approvals, jobs = [], []
    for ctx_apply, plan in zip(ctxs, plans):
        _apply_decide_plan(ctx_apply, plan, pol, state, spend, now,
                           approvals, jobs)
        if plan["exc"] is not None:
            _raise_verdict_exc(_canon({"exc": plan["exc"]}))
    return approvals, jobs


def collect(pol, state):
    """读 sessions-live + 逐家真上下文 -> 会话行列表 (未处置)。
    行水位 usedPct/overLine/idleHours 与 claude 窗口表判定
    Rust 单判定批量 (加速Rust19); 回滚 env=0 oracle 内算。"""
    global LAST_RUST_ERROR
    data = load_json(SESSIONS, {})
    models = opencode_models()
    running_claude = claude_running_ids()
    seats = load_seats()
    entries = []
    for s in data.get("sessions") or []:
        agent, sid = s.get("agent"), s.get("sessionId")
        if not agent or not sid:
            continue
        need_window = False
        if agent in ("claude-code", "qoder", "qoder-cn"):
            r = read_claude_like(s.get("sourceFile"), agent=agent)
            if not r.get("windowTokens") and agent == "claude-code":
                need_window = True
                r["windowSource"] = "WINDOW_TABLE模型能力档案"
            r.setdefault("cumulativeTokens", None)
        elif agent == "codex":
            r = read_codex(s.get("sourceFile"))
        elif agent == "opencode":
            r = read_opencode(sid, models)
            r.setdefault("cumulativeTokens", None)
        elif agent == "zcode":
            r = read_zcode(sid, models)
        else:
            r = {"contextTokens": None, "usedPct": None, "windowTokens": None,
                 "cumulativeTokens": None, "lastCompactAt": None, "compactMarks": 0,
                 "unknownReason": "unsupported-agent",
                 "note": f"{agent}: context not collected (unsupported)"}
        cum = r.get("cumulativeTokens")
        if cum is None:
            cum = (s.get("tokens") or {}).get("total")
        last_ms = s.get("lastActivityMs") or 0
        state_name = s.get("state") or "unknown"
        if agent == "claude-code" and sid in running_claude:
            state_name = "running"
        key = f"{agent}:{sid}"
        st = state["sessions"].get(key) or {}
        seat_id, seat_name = seat_for_cwd(s.get("cwd"), seats)
        entries.append({
            "s": s, "r": r, "agent": agent, "sid": sid, "cum": cum,
            "lastMs": last_ms, "nowMs": time.time() * 1000,
            "stateName": state_name, "key": key, "st": st,
            "seatId": seat_id, "seatName": seat_name,
            "needWindow": need_window,
            "win": r.get("windowTokens"),
            "used": None, "over": False, "idle": None,
        })
    if _rust_disabled():
        for e in entries:
            if e["needWindow"]:
                e["win"] = window_for_python(e["s"].get("model"))
            e["used"], e["over"], e["idle"] = _row_water_python(
                e["r"].get("contextTokens"), e["win"],
                e["r"].get("usedPct"), pol, e["lastMs"], e["nowMs"])
    else:
        # 窗口表批量判定 (一次 spawn); 故障 win=null 明标未知
        win_entries = [e for e in entries if e["needWindow"]]
        if win_entries:
            facts = [_window_fact(e["s"].get("model"))
                     for e in win_entries]
            try:
                verdicts = _judge_many(
                    facts, [_expected(_window_expected, f)
                            for f in facts])
            except _RustUnavailable as exc:
                LAST_RUST_ERROR = str(exc)
                verdicts = None
            if verdicts is not None:
                LAST_RUST_ERROR = None
                for e, verdict in zip(win_entries, verdicts):
                    e["win"] = json.loads(verdict)["window"]
        # 行水位批量判定 (一次 spawn); 故障 fail-closed 不算
        # usedPct/overLine=False/idle=null, 不误压不造绿
        if entries:
            thr_t, thr_t_raw = _pol_fact(pol, "thresholdTokens")
            thr_p, thr_p_raw = _pol_fact(pol, "thresholdPct")
            thr_facts = (thr_t, thr_t_raw, thr_p, thr_p_raw)
            facts = [_row_water_fact(
                e["r"].get("contextTokens"), e["win"],
                e["r"].get("usedPct"), pol, thr_facts,
                e["lastMs"], e["nowMs"]) for e in entries]
            try:
                verdicts = _judge_many(
                    facts, [_expected(_row_water_expected, f)
                            for f in facts])
            except _RustUnavailable as exc:
                LAST_RUST_ERROR = str(exc)
                for e in entries:
                    e["used"] = e["r"].get("usedPct")
                    e["over"], e["idle"] = False, None
                verdicts = None
            if verdicts is not None:
                LAST_RUST_ERROR = None
                for e, verdict in zip(entries, verdicts):
                    doc = _raise_verdict_exc(verdict)
                    e["used"] = (
                        e["r"].get("usedPct")
                        if doc["used"] == "passthrough"
                        else _unbits(doc["used"])
                        if doc["used"] is not None else None)
                    e["over"] = doc["over"]
                    e["idle"] = (_unbits(doc["idle"])
                                 if doc["idle"] is not None else None)
    rows = []
    for e in entries:
        s, r = e["s"], e["r"]
        rows.append({
            "agent": e["agent"], "sessionId": e["sid"],
            "title": s.get("title"),
            "seatId": e["seatId"], "seatName": e["seatName"],
            "model": s.get("model"), "state": e["stateName"],
            "cwd": s.get("cwd"),
            "lastActivityAt": s.get("lastActivityAt"),
            "idleHours": e["idle"],
            "contextTokens": r.get("contextTokens"),
            "cumulativeTokens": e["cum"],
            "windowTokens": e["win"], "usedPct": e["used"],
            "overLine": e["over"],
            "action": "none", "actionNote": r.get("note"),
            "lastCompact": e["st"].get("lastCompactAt")
                           or r.get("lastCompactAt"),
            "compactMarks": r.get("compactMarks") or 0,
            "sourceFile": s.get("sourceFile"),
            "contextEstimated": bool(r.get("contextEstimated")),
            "contextSource": r.get("contextSource"),
            "windowSource": r.get("windowSource"),
            "unknownReason": r.get("unknownReason")
                             if r.get("contextTokens") is None else None,
            "fallbackEstimate": r.get("fallbackEstimate")
                                if r.get("contextTokens") is None else None,
            "preCompactTokens": r.get("preCompactTokens"),
            "_key": e["key"], "_st": e["st"],
        })
    # 同 sessionId 多 rollout (codex 子线程) 只留上下文最大的一条
    best = {}
    for row in rows:
        k = row["_key"]
        if k not in best or (row["contextTokens"] or 0) > (best[k]["contextTokens"] or 0):
            best[k] = row
    return sorted(best.values(), key=lambda x: -(x["contextTokens"] or 0))


def decide_python(rows, pol, state, decisions):
    """给每行定 action, 返回 (approvals, jobs)。jobs=[{agent,sessionId,reason,approvalId}]"""
    approvals, jobs = [], []
    spend, _day = today_spend(state)
    now = time.time()
    for row in rows:
        st, key = row["_st"], row["_key"]
        aid = approval_id(row["agent"], row["sessionId"])
        row["approvalId"] = aid
        dec = decisions.get(aid)
        idle_h = row["idleHours"] if row["idleHours"] is not None else 0
        recent_compact = bool(st.get("lastCompactAtMs")
                              and now * 1000 - st["lastCompactAtMs"] < 24 * 3600_000
                              and (row["contextTokens"] or 0) <= (st.get("ctxAtCompact") or 0) * 1.05 + 2000)
        if row["state"] != "running" and idle_h > pol["archiveIdleHours"]:
            if not st.get("archivedAtMs") or (row["lastActivityAt"] or "") > (st.get("archivedForActivity") or ""):
                st["archivedAtMs"] = int(now * 1000)
                st["archivedForActivity"] = row["lastActivityAt"]
                state["sessions"][key] = st
                log_event({"event": "archived", "agent": row["agent"],
                           "sessionId": row["sessionId"], "idleHours": idle_h,
                           "contextTokens": row["contextTokens"]})
            row["action"] = "archived"
            continue
        if st.get("archivedAtMs") and (row["lastActivityAt"] or "") > (st.get("archivedForActivity") or ""):
            st.pop("archivedAtMs", None)  # 又活动了, 取消归档
            state["sessions"][key] = st
        if not row["overLine"]:
            row["action"] = "compacted" if recent_compact else "none"
            continue
        if recent_compact:
            row["action"] = "compacted"
            row["actionNote"] = "已压缩, 下一轮对话后水位刷新"
            continue
        if dec and dec.get("decision") == "skip" and dec.get("atMs", 0) > now * 1000 - 7 * 86400_000:
            row["action"] = "skipped"
            approvals.append(mk_approval_python(row, aid, "skipped", pol))
            continue
        approved = bool(dec and dec.get("decision") == "approve"
                        and st.get("approvalDoneId") != aid + str(dec.get("at")))
        if row["state"] == "running" or idle_h < 0.17:
            row["action"] = "queued"
            row["actionNote"] = "正在跑/刚活动, 等 idle 再压, 不打断"
            continue
        if row["agent"] not in SUPPORTED:
            row["action"] = "unsupported"
            approvals.append(mk_approval_python(row, aid, "pending", pol,
                                         "该 CLI 无自动压缩通道, 需手动处理"))
            continue
        cooldown_until = st.get("cooldownUntilMs") or 0
        if not approved and cooldown_until > now * 1000:
            row["action"] = "compact-failed"
            row["actionNote"] = st.get("lastError") or "上次压缩失败, 冷却中"
            approvals.append(mk_approval_python(row, aid, "pending", pol, row["actionNote"]))
            continue
        if row["agent"] == "claude-code" and not approved:
            est = claude_est_usd_python(row["contextTokens"], pol)
            if est > pol["claudeAutoMaxUsd"] or spend + est > pol["claudeDailyCapUsd"]:
                row["action"] = "approval"
                row["actionNote"] = (f"Claude 压缩估算 ${est}, 超自动额度"
                                     f"(单次${pol['claudeAutoMaxUsd']}/单日${pol['claudeDailyCapUsd']}, 今日已花${spend})")
                approvals.append(mk_approval_python(row, aid, "pending", pol, row["actionNote"]))
                continue
        if not pol["autoCompact"] and not approved:
            row["action"] = "approval"
            approvals.append(mk_approval_python(row, aid, "pending", pol, "autoCompact 已关"))
            continue
        if len(jobs) >= pol["maxAutoPerCycle"] and not approved:
            row["action"] = "queued"
            row["actionNote"] = "本轮自动压缩名额已满, 下轮处理"
            continue
        row["action"] = "compact-queued"
        jobs.append({"agent": row["agent"], "sessionId": row["sessionId"],
                     "title": row["title"], "cwd": row["cwd"],
                     "contextTokens": row["contextTokens"],
                     "reason": "approved" if approved else "auto-over-line",
                     "approvalId": aid, "decisionAt": (dec or {}).get("at")})
        if approved:
            approvals.append(mk_approval_python(row, aid, "approved", pol))
    return approvals, jobs


def mk_approval_python(row, aid, status, pol, note=None):
    return {"id": aid, "agent": row["agent"], "sessionId": row["sessionId"],
            "title": row["title"], "contextTokens": row["contextTokens"],
            "windowTokens": row["windowTokens"], "usedPct": row["usedPct"],
            "estAfterTokens": est_after_python(row["contextTokens"]),
            "estCostUsd": claude_est_usd_python(row["contextTokens"], pol)
            if row["agent"] == "claude-code" else 0,
            "status": status, "note": note or row.get("actionNote")}


def load_decisions():
    raw = load_json(APPROVALS_F, [])
    items = raw.get("decisions") if isinstance(raw, dict) else raw
    out = {}
    for d in items or []:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        at = d.get("at")
        at_ms = 0
        if isinstance(at, (int, float)):
            at_ms = int(at)
        elif isinstance(at, str):
            try:
                at_ms = int(datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp() * 1000)
            except Exception as _degraded_exc:
                _degraded("context_guard.load_decisions:937", _degraded_exc)
        out[d["id"]] = {"decision": d.get("decision"), "at": at, "atMs": at_ms}
    return out


# ---------- 压缩执行器 ----------
def run_cmd(argv, timeout, cwd=None, env_extra=None):
    env = {**os.environ, "PATH": PATH_ENV, **(env_extra or {})}
    t0 = time.time()
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                           cwd=cwd or str(HOME), env=env, stdin=subprocess.DEVNULL)
        return {"rc": r.returncode, "sec": round(time.time() - t0, 1),
                "out": (r.stdout or "")[-4000:], "err": (r.stderr or "")[-1000:]}
    except subprocess.TimeoutExpired as e:
        return {"rc": None, "sec": round(time.time() - t0, 1),
                "out": (e.stdout or "")[-2000:] if isinstance(e.stdout, str) else "",
                "err": f"timeout {timeout}s"}
    except Exception as e:
        return {"rc": None, "sec": round(time.time() - t0, 1), "out": "", "err": str(e)[:300]}


def probe(agent, sid, source_file=None):
    if agent in ("claude-code", "qoder", "qoder-cn"):
        if not source_file:
            hits = list(HOME.glob(f".claude/projects/*/{sid}.jsonl")) or \
                   list(HOME.glob(f".qoder/projects/*/{sid}.jsonl")) or \
                   list(HOME.glob(f".qoder-cn/projects/*/{sid}.jsonl"))
            source_file = str(hits[0]) if hits else None
        return read_claude_like(source_file, agent=agent)
    if agent == "codex":
        if not source_file:
            hits = list(HOME.glob(f".codex/sessions/*/*/*/rollout-*-{sid}.jsonl"))
            source_file = str(hits[0]) if hits else None
        return read_codex(source_file)
    if agent == "opencode":
        return read_opencode(sid, opencode_models())
    if agent == "zcode":
        return read_zcode(sid, opencode_models())
    return {"contextTokens": None, "unknownReason": "unsupported-agent",
            "note": "unsupported"}


def transcript_cwd(agent, sid):
    """qoder/claude resume 按 cwd 找会话; 从 transcript 读 cwd 兜底。"""
    pats = {"claude-code": ".claude/projects/*/", "qoder": ".qoder/projects/*/",
            "qoder-cn": ".qoder-cn/projects/*/"}
    pat = pats.get(agent)
    if not pat:
        return None
    hits = list(HOME.glob(pat + sid + ".jsonl"))
    if not hits:
        return None
    for o in tail_rows(hits[0], 2_000_000):
        if isinstance(o, dict) and o.get("cwd"):
            return o["cwd"]
    return None

def compact_opencode(sid, cwd):
    before = probe("opencode", sid)
    r = run_cmd(["opencode", "api", "POST", f"/api/session/{sid}/compact", "-d", "{}"], 600, cwd)
    ok = r["rc"] == 0 and "error" not in r["out"][:200].lower()
    after = probe("opencode", sid)
    # 压缩异步执行: compaction 请求行立刻落, 摘要约十几秒后生成;
    # 等摘要出现(水位变估算值)才算真压完, 最多 5 分钟。
    deadline = time.time() + 300
    while ok and time.time() < deadline:
        if after.get("contextEstimated"):
            break
        if (after.get("contextTokens") or 1e18) < (before.get("contextTokens") or 0) * 0.8:
            break
        time.sleep(10)
        after = probe("opencode", sid)
    verified = bool(after.get("contextEstimated")
                    or (after.get("contextTokens") or 1e18) < (before.get("contextTokens") or 0) * 0.8)
    return {"ok": ok and verified, "before": before.get("contextTokens"),
            "after": after.get("contextTokens"), "costUsd": 0, "sec": r["sec"],
            "detail": (r["out"] or r["err"])[:300],
            "verifiedBy": "compaction-marker" if verified else "unverified"}


def compact_codex(sid, cwd):
    """exec resume "/compact" 只会被当普通提示词(实测); 真通道是 app-server
    JSON-RPC: initialize -> thread/resume -> thread/compact/start,
    等 ContextCompaction item / thread/compacted / rollout compacted 标记。"""
    import select as _select
    before = probe("codex", sid)
    t0 = time.time()
    env = {**os.environ, "PATH": PATH_ENV}
    detail = ""
    try:
        p = subprocess.Popen(
            ["codex", "--dangerously-bypass-approvals-and-sandbox",
             "-s", "danger-full-access", "app-server"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, env=env, cwd=cwd or str(HOME))
    except Exception as e:
        return {"ok": False, "before": before.get("contextTokens"), "after": None,
                "costUsd": None, "sec": 0, "detail": f"app-server spawn failed: {e}",
                "verifiedBy": "unverified"}

    def send(o):
        p.stdin.write(json.dumps(o) + "\n")
        p.stdin.flush()

    stage, deadline = 0, time.time() + 600
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "context-guard", "version": "1.0"}}})
        while time.time() < deadline:
            if stage >= 2:  # 已发起压缩: rollout 标记出现即成功, 不死等通知
                cur = probe("codex", sid)
                if (cur.get("compactMarks") or 0) > (before.get("compactMarks") or 0):
                    detail = "rollout compacted marker"
                    break
            r, _, _ = _select.select([p.stdout], [], [], 5)
            if not r:
                continue
            line = p.stdout.readline()
            if not line:
                detail = "app-server EOF"
                break
            try:
                o = json.loads(line)
            except Exception as _degraded_exc:
                _degraded("context_guard.compact_codex:1062", _degraded_exc)
                continue
            m = o.get("method")
            if o.get("id") == 1 and stage == 0:
                send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                send({"jsonrpc": "2.0", "id": 2, "method": "thread/resume",
                      "params": {"threadId": sid, "excludeTurns": True}})
                stage = 1
            elif o.get("id") == 2 and stage == 1:
                if o.get("error"):
                    detail = f"thread/resume error: {json.dumps(o['error'])[:200]}"
                    break
                send({"jsonrpc": "2.0", "id": 3, "method": "thread/compact/start",
                      "params": {"threadId": sid}})
                stage = 2
            elif o.get("id") == 3 and o.get("error"):
                detail = f"compact/start error: {json.dumps(o['error'])[:200]}"
                break
            elif m in ("thread/compacted", "context/compacted"):
                detail = m
                break
            elif m in ("item/completed", "turn/completed") and stage >= 2:
                if "ContextCompaction" in line or m == "turn/completed":
                    detail = m
                    break
            elif m == "error" and stage >= 2:
                detail = f"error notification: {line[:200]}"
                break
        else:
            detail = "timeout 600s"
    finally:
        try:
            p.terminate()
        except Exception as _degraded_exc:
            _degraded("context_guard.compact_codex:1095", _degraded_exc)
    after = probe("codex", sid)
    verified = (after.get("compactMarks") or 0) > (before.get("compactMarks") or 0)
    return {"ok": verified, "before": before.get("contextTokens"),
            "after": after.get("contextTokens"), "costUsd": None,
            "sec": round(time.time() - t0, 1), "detail": detail,
            "verifiedBy": "compacted-event" if verified else "unverified"}


def compact_claude(sid, cwd, pol, state):
    before = probe("claude-code", sid)
    spend, day = today_spend(state)
    est = claude_est_usd(before.get("contextTokens"), pol)
    if spend + est > pol["claudeDailyCapUsd"]:
        return {"ok": False, "before": before.get("contextTokens"), "after": None,
                "costUsd": 0, "sec": 0,
                "detail": f"单日上限拦截: 今日已花${spend}+估算${est}>${pol['claudeDailyCapUsd']}",
                "verifiedBy": "budget-gate"}
    cap = str(pol["claudeHardCapUsd"])
    wrap = os.environ.get("CLAUDE_WRAP_SH", str(HOME / ".claude-wrap.sh"))
    r = run_cmd([wrap, "--resume", sid, "-p", "/compact",
                 "--output-format", "json", "--max-budget-usd", cap], 900, cwd)
    cost, result_text = None, ""
    for line in r["out"].splitlines():
        try:
            o = json.loads(line)
        except Exception as _degraded_exc:
            _degraded("context_guard.compact_claude:1122", _degraded_exc)
            continue
        if isinstance(o, dict) and o.get("total_cost_usd") is not None:
            cost = o["total_cost_usd"]
            result_text = str(o.get("result") or "")[:200]
    if cost:
        state["claudeSpend"][day] = round(state["claudeSpend"].get(day, 0) + cost, 4)
    after = probe("claude-code", sid)
    verified = (after.get("compactMarks") or 0) > (before.get("compactMarks") or 0)
    return {"ok": r["rc"] == 0 and verified, "before": before.get("contextTokens"),
            "after": after.get("contextTokens"), "costUsd": cost, "sec": r["sec"],
            "detail": result_text or (r["err"] or r["out"])[-300:],
            "verifiedBy": "compact-summary-marker" if verified else "unverified"}


def compact_qoder(agent, sid, cwd):
    before = probe(agent, sid)
    if agent == "qoder-cn":
        argv = ["qoderclicn", "--resume", sid, "-p", "/compact",
                "--dangerously-skip-permissions"]
        env = {"QODERCN_CONFIG_DIR": str(Path(os.environ.get("QODERCN_CONFIG_DIR", HOME / ".qoder-cn")))}
    else:
        argv = ["qodercli", "--resume", sid, "-p", "/compact",
                "--dangerously-skip-permissions"]
        env = None
    r = run_cmd(argv, 600, cwd, env)
    after = probe(agent, sid)
    verified = bool((after.get("compactMarks") or 0) > (before.get("compactMarks") or 0)
                    or (after.get("usedPct") is not None and before.get("usedPct") is not None
                        and after["usedPct"] < before["usedPct"]))
    return {"ok": r["rc"] == 0 and verified, "before": before.get("contextTokens"),
            "beforePct": before.get("usedPct"), "after": after.get("contextTokens"),
            "afterPct": after.get("usedPct"), "costUsd": None, "sec": r["sec"],
            "detail": (r["out"] or r["err"])[-300:],
            "verifiedBy": "marker/ratio-drop" if verified else "unverified"}


def execute_compact(job, pol, state):
    agent, sid = job["agent"], job["sessionId"]
    log_event({"event": "compact-start", "agent": agent, "sessionId": sid,
               "reason": job.get("reason"), "contextTokens": job.get("contextTokens")})
    if agent == "opencode":
        res = compact_opencode(sid, job.get("cwd"))
    elif agent == "codex":
        res = compact_codex(sid, job.get("cwd"))
    elif agent == "claude-code":
        res = compact_claude(sid, job.get("cwd"), pol, state)
    elif agent in ("qoder", "qoder-cn"):
        res = compact_qoder(agent, sid, job.get("cwd"))
    else:
        res = {"ok": False, "detail": "unsupported agent", "before": None, "after": None}
    key = f"{agent}:{sid}"
    st = state["sessions"].setdefault(key, {})
    st["lastAttemptAtMs"] = int(time.time() * 1000)
    if res["ok"]:
        st["lastCompactAtMs"] = int(time.time() * 1000)
        st["lastCompactAt"] = now_iso()
        st["ctxAtCompact"] = res.get("before")
        st["lastResult"] = res
        st.pop("cooldownUntilMs", None)
        st.pop("lastError", None)
        if job.get("reason") == "approved":
            st["approvalDoneId"] = job.get("approvalId", "") + str(job.get("decisionAt"))
    else:
        st["cooldownUntilMs"] = int((time.time() + pol["compactCooldownHours"] * 3600) * 1000)
        st["lastError"] = f"压缩失败: {res.get('detail')}"[:300]
        st["lastResult"] = res
    atomic_write(STATE_F, state)
    log_event({"event": "compact-done" if res["ok"] else "compact-failed",
               "agent": agent, "sessionId": sid, **res})
    return res


# ---------- 快照 / 主流程 ----------
def snapshot(act=True):
    pol = load_policy()
    state = load_state()
    decisions = load_decisions()
    rows = collect(pol, state)
    approvals, jobs = decide(rows, pol, state, decisions)
    if not act:
        for row in rows:
            if row["action"] == "compact-queued":
                row["action"] = "compact-pending"
        jobs = []
    atomic_write(STATE_F, state)
    spend, day = today_spend(state)
    log_tail = []
    if LOG_F.exists():
        for ln in LOG_F.read_text(encoding="utf-8", errors="ignore").splitlines()[-50:]:
            try:
                log_tail.append(json.loads(ln))
            except Exception as _degraded_exc:
                _degraded("context_guard.snapshot:1214", _degraded_exc)
    out_sessions = []
    for row in rows:
        item = {k: row[k] for k in (
            "agent", "sessionId", "title", "model", "state", "lastActivityAt",
            "idleHours", "contextTokens", "cumulativeTokens", "windowTokens",
            "usedPct", "overLine", "action", "actionNote", "lastCompact")}
        if row.get("seatId"):
            item["seatId"] = row["seatId"]
            item["seatName"] = row.get("seatName")
        if row.get("contextEstimated"):
            item["contextEstimated"] = True
        if row.get("contextSource"):
            item["contextSource"] = row["contextSource"]
        if row.get("windowSource"):
            item["windowSource"] = row["windowSource"]
        if row.get("unknownReason"):
            item["unknownReason"] = row["unknownReason"]
        if row.get("fallbackEstimate"):
            item["fallbackEstimate"] = row["fallbackEstimate"]
        if row.get("preCompactTokens"):
            item["preCompactTokens"] = row["preCompactTokens"]
        out_sessions.append(item)
    from collections import Counter
    unknown_rows = [r for r in rows if r["contextTokens"] is None]
    seat_water = build_seat_water(load_seats(), rows)
    live = {
        "schema": "context-live/v1",
        "generatedAt": now_iso(),
        "policy": pol,
        "claudeSpendTodayUsd": spend,
        "counts": {
            "sessions": len(rows),
            "overLine": sum(1 for r in rows if r["overLine"]),
            "archived": sum(1 for r in rows if r["action"] == "archived"),
            "approvalsPending": sum(1 for a in approvals if a["status"] == "pending"),
            "unknownContext": len(unknown_rows),
            "unknownPct": sum(1 for r in rows if r["usedPct"] is None),
            "ratioOnly": sum(1 for r in unknown_rows if r["usedPct"] is not None),
            "estimatedContext": sum(1 for r in rows if r.get("contextEstimated")),
            "unknownByAgent": dict(Counter(r["agent"] for r in unknown_rows)),
            "unknownByReason": dict(Counter(
                (r.get("unknownReason") or "unknown").split(":")[0]
                for r in unknown_rows)),
            "seats": len(seat_water),
            "seatsKnown": sum(1 for s in seat_water if s["contextTokens"] is not None),
            "seatsUnknown": sum(1 for s in seat_water if s["contextTokens"] is None),
        },
        "degradedCounts": degraded_counts(),
        "contextJudgeError": LAST_RUST_ERROR,
        "sessions": out_sessions,
        "seats": seat_water,
        "approvals": approvals,
        "log": log_tail,
        "note": "contextTokens=当前上下文占用(最后一次请求);contextEstimated=true为"
                "provider真占比×实证窗口反推的估算token,占比本身是真数。"
                "cumulativeTokens=累计用量,两者分开。未知带unknownReason真因+"
                "fallbackEstimate下限(不作占比)。windowTokens读不到为null明标未知。"
                "action=archived只收起不删数据。",
    }
    atomic_write(LIVE, live)
    if jobs:
        atomic_write(QUEUE_F, {"queuedAt": now_iso(), "jobs": jobs})
        log = open(DATA / "context-worker.log", "ab")
        p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--worker"],
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                             start_new_session=True, cwd=str(HERE))
        log_event({"event": "worker-spawned", "pid": p.pid,
                   "jobs": [f"{j['agent']}:{j['sessionId'][:12]}" for j in jobs]})
        live["workerPid"] = p.pid
    return live


def worker():
    # 单实例: lock 文件 mtime 新鲜且 pid 活着就不重复跑
    try:
        if LOCK_F.exists() and time.time() - LOCK_F.stat().st_mtime < 1800:
            pid = int(LOCK_F.read_text().strip() or 0)
            os.kill(pid, 0)
            print(json.dumps({"worker": "already-running", "pid": pid}))
            return 0
    except Exception as _degraded_exc:
        _degraded("context_guard.worker:1294", _degraded_exc)
    LOCK_F.write_text(str(os.getpid()))
    try:
        queue = load_json(QUEUE_F, {})
        jobs = queue.get("jobs") or []
        pol, state = load_policy(), load_state()
        results = []
        for job in jobs:
            # 执行前复查: 又活动起来就不打断
            rows = collect(pol, state)
            cur = next((r for r in rows if r["_key"] == f"{job['agent']}:{job['sessionId']}"), None)
            if cur and (cur["state"] == "running" or (cur["idleHours"] or 0) < 0.05):
                log_event({"event": "compact-deferred-running", "agent": job["agent"],
                           "sessionId": job["sessionId"]})
                results.append({"sessionId": job["sessionId"], "ok": False, "deferred": True})
                continue
            if not job.get("cwd"):
                job["cwd"] = transcript_cwd(job["agent"], job["sessionId"])
            results.append({"sessionId": job["sessionId"],
                            **execute_compact(job, pol, state)})
        QUEUE_F.unlink(missing_ok=True)
        snapshot(act=False)
        print(json.dumps({"worker": "done", "results": results}, ensure_ascii=False))
        return 0
    finally:
        LOCK_F.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--read-only", action="store_true")
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--compact", metavar="agent:sessionId")
    ap.add_argument("--probe", metavar="agent:sessionId")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.worker:
        return worker()
    if a.probe or a.compact:
        target = a.probe or a.compact
        agent, _, sid = target.partition(":")
        if a.probe:
            print(json.dumps({"agent": agent, "sessionId": sid, **probe(agent, sid)},
                             ensure_ascii=False, indent=1))
            return 0
        pol, state = load_policy(), load_state()
        rows = collect(pol, state)
        cur = next((r for r in rows if r["_key"] == target), None)
        if cur and cur["state"] == "running" and not a.force:
            print(json.dumps({"ok": False, "detail": "session running, 不打断 (--force 强压)"},
                             ensure_ascii=False))
            return 1
        job = {"agent": agent, "sessionId": sid,
               "cwd": (cur or {}).get("cwd") or transcript_cwd(agent, sid),
               "contextTokens": (cur or {}).get("contextTokens"), "reason": "manual"}
        res = execute_compact(job, pol, state)
        snapshot(act=False)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    live = snapshot(act=not a.read_only)
    print(json.dumps({"generatedAt": live["generatedAt"], "counts": live["counts"],
                      "degradedCounts": live.get("degradedCounts", {}),
                      "claudeSpendTodayUsd": live["claudeSpendTodayUsd"],
                      "workerPid": live.get("workerPid"),
                      "overLine": [{k: s[k] for k in ("agent", "sessionId", "contextTokens",
                                                      "windowTokens", "usedPct", "action")}
                                   for s in live["sessions"] if s["overLine"]]},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
