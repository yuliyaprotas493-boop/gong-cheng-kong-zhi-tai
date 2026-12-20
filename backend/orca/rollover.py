#!/usr/bin/env python3
"""rollover.py — 带交接说明的会话迁移 (2026-12-17 工部; 机制借鉴 scherff
agent/src/core/rollover.ts 的"交接说明→注入目标→源未动"三段式, 不搬代码不引依赖).

病点 (汲取方案 §4): bot_quota 换的是席位绑定表, 跑在旧通道上的活会话没人交接。
本模块把"额度耗尽 / 换通道 / 过线换道"变成一张提案 → 一份结构化交接说明 →
注入目标 BOT 档案 (~/workspace/bots/<席>/handoffs/ 归档 + MEMORY.md 标记块)。

三条铁律 (原样守住, 出处见方案 A2):
  1. 同会话单飞: 一个源会话至多一条在途提案 (id=sha1(agent:sid)), 重复触发只并证据;
  2. 说明非空才注入: 四节齐全、正文不足线一律拒 (reject 空说明, 不注半成品);
  3. 任一步失败源会话未动过且明标: 本模块全程只读会话侧文件, 写操作只落 BOT 档案,
     失败时如实记录档案到了哪一步 (untouched / archive-written-memory-untouched)。
红线 (与汲取方案统一红线一致): 迁移永不自动执行会话动作——自动的只有判定与
提案卡; 起新通道实例、关旧会话由人决定并执行 (档案里给的就是人可执行的下一步)。

判定单源 Rust（加速Rust28，工部施工待刑部独立审）：
validate_note 非空闸判定唯一来源 console-core
rollover-note-check --stdin kind note
（backend/core-rust/src/rollover_note.rs）。本模块只
提取布尔/数值事实并保 oracle 访问顺序（textEmpty 求值
与 oracle 首行逐字同式，非 str 假值走空、真值无 strip
抛 AttributeError、bytes 在节包含检查抛 TypeError 均
原样发生；空短路时四节 present 与 bodyLen 标 None）：
说明原文、路径、密钥不入 stdin，env 仅 PATH；注释剥
离与 bodyLen 计算留 Python 只送数值。原判定留
validate_note_python 作 oracle/回滚
（ROLLOVER_NOTE_RUST_CHECK=0 纯 Python 降级非等价明
标，只许限时应急）；二进制缺失/超时/畸形/假 verdict
全事实 expected 严格比对拒绝时 fail-closed 返回
(False, [明确错误串])（绝不放行空/半成品说明），记
LAST_RUST_ERROR，不造绿。提案/注入/cycle 等 IO 与人
工流转留 Python 明标未迁。

触发源 (cycle 每轮扫, 幂等):
  quota-hit  : collector 实时溢出台账 quota-hit-live.json (机制一产物);
  replaced   : bot-quota-live.json 席位 auto_replaced 告警 (换通道), 该席位下有活会话;
  size       : context-live.json 过线且该席位换道进行中 (过线且换道才提迁移,
               纯过线归 context_guard 压缩, 不重复出卡)。

用法:
  rollover.py --cycle                 # 扫触发源出/并提案 + 落 rollover-live.json
  rollover.py list [--state pending]
  rollover.py show --id ro-xxxx
  rollover.py approve --id ro-xxxx [--by 署名]
  rollover.py reject --id ro-xxxx [--by 署名] [--reason 理由]
  rollover.py build-note --id ro-xxxx   # 预览/生成事实快照版交接说明(可重复)
  rollover.py execute --id ro-xxxx [--by 署名] [--target-seat 席位]  # 注入目标BOT档案
  rollover.py propose --session agent:sid --seat 席位 [--to 通道] [--reason 文本]
落盘: rollover-state.json (提案账真源) + rollover-live.json (控制台只读) +
      rollover-log.jsonl (事件) + handoff/<id>.md (说明) + 目标BOT档案.
环境变量: CONSOLE_DATA_DIR / CONSOLE_BOTS_DIR 覆核目录 (测试沙箱用)。
"""
import argparse, hashlib, json, os, re, socket, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hud"))
try:
    import bots_map
except Exception:
    bots_map = None

DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
BOTS_DIR = Path(os.environ.get("CONSOLE_BOTS_DIR", str(Path.home() / "workspace" / "bots")))
HITS_F = DATA / "quota-hit-live.json"
BOTQUOTA_F = DATA / "bot-quota-live.json"
SESSIONS_F = DATA / "sessions-live.json"
CONTEXT_F = DATA / "context-live.json"
STATE_F = DATA / "rollover-state.json"
LIVE_F = DATA / "rollover-live.json"
LOG_F = DATA / "rollover-log.jsonl"
HANDOFF_DIR = DATA / "handoff"
LOCK_F = DATA / ".rollover.lock"
LOCK_STALE_SEC = 1800
MIN_NOTE_CHARS = 80
NOTE_SECTIONS = ("## 1. 现状", "## 2. 下一步", "## 3. 仍有效的决定与规则", "## 4. 路径/分支/主机")
ACTIVE_STATUSES = ("pending", "approved", "note-ready")
FINAL_STATUSES = ("injected", "rejected", "failed")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def atomic_write(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def log_event(ev):
    ev = {"ts": now_iso(), **ev}
    try:
        LOG_F.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_F, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return ev


def load_state():
    st = load_json(STATE_F, None)
    if not isinstance(st, dict) or not isinstance(st.get("proposals"), list):
        st = {"schema": "rollover-state/v1", "proposals": []}
    return st


def save_state(st):
    st["updatedAt"] = now_iso()
    atomic_write(STATE_F, st)


def take_lock():
    """单实例 cycle: pidfile+心跳; 陈旧锁 (超时限且 pid 死) 可接管。"""
    try:
        if LOCK_F.exists() and time.time() - LOCK_F.stat().st_mtime < LOCK_STALE_SEC:
            pid = int(LOCK_F.read_text().strip() or 0)
            try:
                os.kill(pid, 0)
                return False
            except OSError:
                pass  # pid 死了留着的锁: 接管
    except Exception:
        pass
    LOCK_F.parent.mkdir(parents=True, exist_ok=True)
    LOCK_F.write_text(str(os.getpid()))
    return True


def release_lock():
    try:
        LOCK_F.unlink(missing_ok=True)
    except OSError:
        pass


# ---------- 提案 ----------

def proposal_id(agent, sid):
    return "ro-" + hashlib.sha1(f"{agent}:{sid}".encode()).hexdigest()[:12]


def note_path_for(pid):
    return HANDOFF_DIR / f"{pid}.md"


def find(st, pid):
    return next((p for p in st["proposals"] if p.get("id") == pid), None)


def upsert(st, pid, fields, trigger):
    """同会话单飞 (铁律1) + 终态防洗回 (2026-12-17 接力补):
    - 活动提案: 只并未见过的证据 ref, 同 ref 不叠加;
    - 终态提案 (injected/rejected/failed): 同一证据不得重开新轮——
      陈旧台账行/持续存在的换绑告警每轮 refresh 都会再扫到, 若不拦,
      人的批准/驳回结果会被下一轮洗回 pending;
    - 仅当出现该会话未见过的证据 ref (如迁移后又爆出新命中) 才另起新轮,
      新轮带 round/prevDecision 供审计。
    返回 (提案, 状态): True=新建 False=并入 None=陈旧证据跳过。"""
    p = find(st, pid)
    refs = {t.get("ref") for t in (p or {}).get("triggers") or []}
    if p and p["status"] in ACTIVE_STATUSES:
        if trigger.get("ref") not in refs:
            p["triggers"] = (p.get("triggers") or [])[-9:] + [trigger]
        p["updatedAt"] = now_iso()
        for k, v in fields.items():  # 刷新可变事实(通道/席位/证据), 不动人工决定
            if k != "triggers":
                p[k] = v
        return p, False
    prev = p
    if prev is not None and trigger.get("ref") in refs:
        return prev, None  # 终态轮已处理过这条证据: 跳过, 不重开
    p = {"id": pid, "status": "pending", "createdAt": now_iso(), "updatedAt": now_iso(),
         "sourceUntouched": True, "triggers": [trigger], "decision": None, "injection": None,
         "lastError": None,
         "round": (prev.get("round") or 1) + 1 if prev else 1,
         **({"prevStatus": prev.get("status"), "prevDecision": prev.get("decision"),
             "prevInjection": (prev.get("injection") or {}).get("at")} if prev else {}),
         **fields}
    p["notePath"] = str(note_path_for(pid))
    p["instruction"] = instruction_text(p)
    st["proposals"] = ([p] + st["proposals"])[-100:]
    return p, True


def instruction_text(p):
    """给源会话写的自包含交接说明指令 (四要素版, 借鉴 rollover-text 的口径)."""
    return (f"你的通道 {p.get('fromProvider') or '未知'} 额度耗尽/已换道"
            f"（依据: {json.dumps([t.get('evidence') for t in p.get('triggers') or []], ensure_ascii=False)[:200]}）。"
            f"续跑通道: {p.get('toProvider') or '待定'}。请写一份自包含交接说明到 {p['notePath']}，四节：\n"
            "1. 现状：进行到哪一步、哪些已完成、证据文件；\n"
            "2. 下一步：新会话先做什么、验收标准；\n"
            "3. 仍有效的决定与规则：用户原话口径、红线（拿不准就写\"未知\"，不要猜）；\n"
            "4. 路径/分支/主机：工作目录、仓库、分支、机器。\n"
            "后台子代理还没跑完的，等它们的结论进说明后再写。写完只停，不动其它文件；"
            "换通道与新会话起停由人执行，你只负责交接。")


def _git_branch(cwd):
    if not cwd or not Path(cwd).is_dir():
        return None
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            return (r.stdout or "").strip() or None
    except Exception:
        pass
    return None


def session_facts(agent, sid):
    """从 sessions-live/context-live 取真实事实拼 facts; 读不到的字段留 None (不编)。"""
    data = load_json(SESSIONS_F, {})
    ctx = load_json(CONTEXT_F, {})
    s = next((x for x in data.get("sessions") or []
              if x.get("agent") == agent and x.get("sessionId") == sid), None) or {}
    c = next((x for x in ctx.get("sessions") or []
              if x.get("agent") == agent and x.get("sessionId") == sid), None) or {}
    return {"session": s, "context": c,
            "generatedAt": now_iso(),
            "host": socket.gethostname(),
            "branch": _git_branch(s.get("cwd"))}


def build_note(p):
    """结构化交接说明 (事实快照版): 四节齐、每条带来源或明标未知。"""
    s, c = (p.get("facts") or {}).get("session") or {}, (p.get("facts") or {}).get("context") or {}
    trg = p.get("triggers") or []
    reasons = "; ".join(f"{t.get('type')}@{t.get('at')}: {str(t.get('evidence') or '')[:120]}"
                        for t in trg) or "未知"
    plan = s.get("plan") or {}
    plan_line = (f"{plan.get('done', 0)}/{plan.get('total', 0)} 完成"
                 + (f", 当前第{plan['current']}步" if plan.get("current") else "")
                 if plan else "未知（转写本无计划数据，不编）")
    changed = [f"{x.get('path')}({x.get('op')})" for x in (s.get("changedFiles") or [])[-8:]]
    ctx_line = (f"{c.get('contextTokens')} tokens / 窗口 {c.get('windowTokens')}"
                + (f"（已用 {c['usedPct']}%）" if c.get("usedPct") is not None else "")
                if c.get("contextTokens") else
                f"未知（{c.get('unknownReason') or '未读到水位'}，不编）")
    ev = (p.get("facts") or {}).get("session") or {}
    return f"""# 交接说明 {p['id']}（{now_iso()} 生成）

- 触发：额度耗尽/换通道迁移（席位 {p.get('seat') or '未定位'}，{p.get('fromProvider') or '?'} → {p.get('toProvider') or '待定'}）
- 源会话：{p['session']['agent']}:{p['session']['sessionId']}「{ev.get('title') or '无标题'}」
- 源会话处置：**未动过**（untouched）——起新会话与关停旧会话由人执行，本说明只交接上下文
- 触发记录：{reasons}

## 1. 现状
- 会话状态：{s.get('state') or '未知'}（{s.get('stateEvidence') or '无证据'}），最后活动 {s.get('lastActivityAt') or '未知'}
- 模型/通道：{s.get('model') or '未知'}
- 计划进度：{plan_line}
- 近期改动文件：{('、'.join(changed)) if changed else '未知（转写本未见编辑记录）'}
- 上下文水位：{ctx_line}

## 2. 下一步
- 在续跑通道重开该工作时：先读本说明，再核对源转写本 {s.get('sourceFile') or '（路径未知）'} 尾部，勿凭记忆续做。
- 未完成事项：**未知（程序不猜任务语义，需原会话自写或人补充后再注入正式版）**

## 3. 仍有效的决定与规则
- 未知（事实快照无法从转写本可靠提取决定与规则；新会话以用户最新明确裁决为准，不拿本条当授权）。

## 4. 路径/分支/主机
- 工作目录：{s.get('cwd') or '未知'}
- Git 分支：{(p.get('facts') or {}).get('branch') or '未知（本机只读尝试读取失败或未装 git，不编）'}
- 主机名：{(p.get('facts') or {}).get('host') or '未知'}
- 源会话 jump 命令：{(s.get('jump') or {}).get('command') or '未知'}
"""


def validate_note_python(text):
    """非空闸 (铁律2): 四节齐 + 正文足量; 空/半成品拒。"""
    errs = []
    if not text or not text.strip():
        return False, ["说明为空"]
    for sec in NOTE_SECTIONS:
        if sec not in text:
            errs.append(f"缺节: {sec}")
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    if len(body.strip()) < MIN_NOTE_CHARS:
        errs.append(f"正文仅{len(body.strip())}字，不足{MIN_NOTE_CHARS}字线")
    return (not errs), errs


# ---- Rust 单判定薄壳（validate_note）----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5
_NOTE_FACTS = ("sec1Present", "sec2Present", "sec3Present", "sec4Present")


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("ROLLOVER_NOTE_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    if case["textEmpty"]:
        return _canon({"ok": False, "errs": ["说明为空"]})
    errs = [f"缺节: {sec}" for name, sec in zip(_NOTE_FACTS, NOTE_SECTIONS)
            if not case[name]]
    if case["bodyLen"] < MIN_NOTE_CHARS:
        errs.append(f"正文仅{case['bodyLen']}字，不足{MIN_NOTE_CHARS}字线")
    return _canon({"ok": not errs, "errs": errs})


def _judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛 _RustUnavailable。"""
    global LAST_RUST_ERROR
    try:
        expected = _expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable("binary_missing_or_not_executable")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}")
    try:
        proc = subprocess.run(
            [str(binp), "rollover-note-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable("malformed_output: stdout 不是 JSON")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _RustUnavailable(f"malformed_result: rc={proc.returncode}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _RustUnavailable("malformed_result: verdict contradicts facts")
    LAST_RUST_ERROR = None
    return json.loads(verdict)


def _note_case(text):
    """只提取布尔/数值事实，保 oracle 访问顺序。

    textEmpty 求值与 oracle 首行逐字同式：假值（含
    None/0/[]/b""）短路走空不碰 strip；真值无 strip 抛
    AttributeError；bytes 过 strip 后在节包含检查抛
    TypeError；自定义类型同理在 contains/re.sub 原样抛，
    异常类型与发生点与 oracle 一致。空时其余事实标
    None；非空逐节 contains 后才 re.sub 算 bodyLen。
    说明原文不入 case。
    """
    case = {"kind": "note", "textEmpty": None, "bodyLen": None}
    for name in _NOTE_FACTS:
        case[name] = None
    text_empty = not text or not text.strip()
    case["textEmpty"] = text_empty
    if text_empty:
        return case
    for name, sec in zip(_NOTE_FACTS, NOTE_SECTIONS):
        case[name] = sec in text
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    case["bodyLen"] = len(body.strip())
    return case


def validate_note(text):
    """非空闸判定唯一来源 Rust rollover-note-check kind
    note；Rust 不可用 fail-closed 返回 (False, [明确错误
    串]) 绝不放行空/半成品说明，记 LAST_RUST_ERROR。
    事实提取异常按 oracle 顺序原样抛出。"""
    if _rust_disabled():
        return validate_note_python(text)
    global LAST_RUST_ERROR
    case = _note_case(text)
    try:
        verdict = _judge(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False, [f"说明校验不可用（Rust 判定故障，拒绝注入）: {exc}"]
    return verdict["ok"], verdict["errs"]


def ensure_note(p, force=False):
    """说明来源两路: 源会话自写 (notePath 已有) 优先; 否则生成事实快照版。
    返回 (text, origin)。force=True 重新生成快照版 (覆盖旧快照, 不覆盖会话自写)。"""
    np = Path(p["notePath"])
    if np.exists() and np.read_text(encoding="utf-8").strip() and not force:
        return np.read_text(encoding="utf-8"), "session-written"
    text = build_note(p)
    np.parent.mkdir(parents=True, exist_ok=True)
    tmp = np.with_name(np.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, np)
    return text, "facts-snapshot"


# ---------- 注入目标 BOT 档案 ----------

def memory_block(pid, note):
    return (f"<!-- muse-handoff:{pid} -->\n\n{note}\n\n"
            f"<!-- /muse-handoff:{pid} -->\n")


def backup_memory(bot_dir, keep=10):
    """改 MEMORY.md 前备份到档案目录 .handoff-backups/, 只留最近 keep 份。"""
    md = bot_dir / "MEMORY.md"
    if not md.exists():
        return None
    bdir = bot_dir / ".handoff-backups"
    bdir.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dst = bdir / f"MEMORY-{stamp}.md"
    dst.write_bytes(md.read_bytes())
    olds = sorted(bdir.glob("MEMORY-*.md"))
    for o in olds[:-keep]:
        try:
            o.unlink()
        except OSError:
            pass
    return str(dst)


class InjectPhaseError(Exception):
    """注入失败要如实到阶段: none(档案未动)/archived(只写了归档)/memory 见 memoryReached。"""

    def __init__(self, msg, reached):
        super().__init__(msg)
        self.memoryReached = reached


def inject_note(bot_dir, p, note, origin):
    """全有或全无地注入 BOT 档案:
    1) handoffs/<id>.md 归档全文 (幂等: 同内容不重写);
    2) MEMORY.md 标记块 (幂等: 同 id 块原地更新); 改前备份。
    返回 injection dict; 失败抛 InjectPhaseError 并如实到阶段 (源会话永不在此列, 全程不动)。"""
    bot_dir = Path(bot_dir)
    pid = p["id"]
    sha = hashlib.sha256(note.encode("utf-8")).hexdigest()
    rec = {"at": now_iso(), "targetSeat": p.get("targetSeat"), "botDir": str(bot_dir),
           "noteOrigin": origin, "noteSha": sha[:16], "memoryReached": "none",
           "archive": None, "memoryUpdated": False, "duplicate": False,
           "sourceUntouched": True}
    try:
        hdir = bot_dir / "handoffs"
        hdir.mkdir(parents=True, exist_ok=True)
        arch = hdir / f"{pid}.md"
        if arch.exists() and hashlib.sha256(arch.read_bytes()).hexdigest() == sha:
            rec["duplicate"] = True
        else:
            tmp = arch.with_name(arch.name + ".tmp")
            tmp.write_text(f"<!-- rollover archive {pid}, injected {rec['at']} -->\n\n{note}",
                           encoding="utf-8")
            os.replace(tmp, arch)
        rec["archive"] = str(arch)
        rec["memoryReached"] = "archived"
    except OSError as e:
        raise InjectPhaseError(f"归档失败: {e}", "none") from e
    try:
        # MEMORY.md 标记块
        md = bot_dir / "MEMORY.md"
        text = md.read_text(encoding="utf-8") if md.exists() else f"# {p.get('targetSeat')} 专业记忆\n"
        start, end = f"<!-- muse-handoff:{pid} -->", f"<!-- /muse-handoff:{pid} -->"
        block = memory_block(pid, note)
        if start in text and end in text:
            pre, rest = text.split(start, 1)
            _, post = rest.split(end, 1)
            new = pre + f"{start}\n" + note + f"\n{end}" + post
            rec["duplicate"] = True  # 同 id 重注入 = 原地更新, 不叠加
        else:
            new = text.rstrip("\n") + ("\n" if text.strip() else "") + \
                "\n\n## 交接记录（自动注入区：勿删标记行）\n\n" + block
        rec["backup"] = backup_memory(bot_dir)
        tmp = md.with_name("MEMORY.md.tmp")
        tmp.write_text(new, encoding="utf-8")
        os.replace(tmp, md)
        rec["memoryUpdated"] = True
        rec["memoryReached"] = "memory-updated"
    except OSError as e:
        raise InjectPhaseError(f"MEMORY.md 写入失败: {e}", "archived") from e
    return rec


# ---------- 触发扫描 ----------

def active_session_rows():
    data = load_json(SESSIONS_F, {})
    return [s for s in data.get("sessions") or [] if s.get("agent") and s.get("sessionId")]


def seat_of(s, seat_map):
    if bots_map:
        return bots_map.seat_for_cwd(s.get("cwd"), seat_map)
    return None, None


def make_fields(agent, sid, seat, seat_dir, frm, to, sfacts=None):
    if sfacts is None:
        sfacts = session_facts(agent, sid)
    return {"kind": None,  # 调用方补
            "session": {"agent": agent, "sessionId": sid},
            "seat": seat, "seatSource": "cwd" if seat else "unmatched",
            "targetSeat": seat,
            "targetBotDir": str(seat_dir) if seat_dir else None,
            "fromProvider": frm, "toProvider": to, "facts": sfacts}


def cycle(dry=False):
    """扫三个触发源, 幂等出/并提案; 永不批准、永不注入 (那是人的事)。"""
    if not take_lock():
        return {"ok": False, "busy": True, "note": "另一 rollover cycle 在跑, 本轮跳过"}
    try:
        st = load_state()
        seat_map = bots_map.load_seat_map(BOTS_DIR) if bots_map else {}
        botquota = load_json(BOTQUOTA_F, {})
        hits_doc = load_json(HITS_F, {})
        rows = active_session_rows()
        created, merged, skipped = [], [], []

        def tally(p, new):
            if new is True:
                created.append(p["id"])
            elif new is False:
                merged.append(p["id"])
            else:
                skipped.append(p["id"])  # 终态轮的陈旧证据: 不洗回 pending

        def seat_row(seat):
            return next((x for x in botquota.get("seats") or [] if x.get("seat") == seat), None)

        # A) 实时溢出命中 (机制一台账)
        for h in hits_doc.get("hits") or []:
            if not h.get("seat"):
                continue
            pid = proposal_id(h["agent"], h["sessionId"])
            hint = h.get("switchHint") or {}
            sf = session_facts(h["agent"], h["sessionId"])
            fields = make_fields(h["agent"], h["sessionId"], h["seat"], seat_map.get(h["seat"]),
                                 h.get("model") or (sf.get("session") or {}).get("model"),
                                 hint.get("to"), sf)
            fields["kind"] = "quota-hit"
            trg = {"type": "quota-hit", "ref": h["id"], "at": h.get("lastSeenAt") or now_iso(),
                   "evidence": f"{h.get('errorKind')}: {str(h.get('errorText') or '')[:150]}"}
            p, new = upsert(st, pid, fields, trg)
            tally(p, new)

        # B) 席位换通道告警 (bot_quota auto_replaced) 且有活会话挂该席位
        for a in botquota.get("alerts") or []:
            if not a.get("seat") or not a.get("from"):
                continue
            if a.get("status") != "fallback_candidate":
                continue
            for s in rows:
                seat, sdir = seat_of(s, seat_map)
                if seat != a["seat"]:
                    continue
                pid = proposal_id(s["agent"], s["sessionId"])
                # 不在此跳过在途轮: 让 upsert 把本告警 ref 并入既有提案,
                # 否则人驳回后该 ref 从没入过账, 下轮会被当"新证据"重开。
                fields = make_fields(s["agent"], s["sessionId"], seat, sdir,
                                     a.get("from"), a.get("to"), session_facts(s["agent"], s["sessionId"]))
                fields["kind"] = "fallback_candidate"
                # ref 用 席位+换绑对 (稳定): checkedAt 每轮刷新都变, 若入 ref,
                # 同一次换绑会在人处置后又被扫成"新证据"连刷提案。
                p, new = upsert(st, pid, fields,
                                {"type": "fallback_candidate",
                                 "ref": f"seat:{a['seat']}:{a.get('from')}->{a.get('to')}",
                                 "at": botquota.get("checkedAt") or now_iso(),
                                 "evidence": str(a.get("reason") or "")[:200]})
                tally(p, new)

        # C) 过线且换道进行中 (context size 型; 纯过线归 context_guard 不重复提)
        # 注: context-live 行不带 cwd (context_guard 白名单裁掉), 席位经 sessions-live 联查补齐。
        replaced_seats = {a.get("seat") for a in (botquota.get("alerts") or []) if a.get("seat")}
        cwd_by_key = {(s.get("agent"), s.get("sessionId")): s.get("cwd") for s in rows}
        for c in load_json(CONTEXT_F, {}).get("sessions") or []:
            if not c.get("overLine"):
                continue
            c = {**c, "cwd": c.get("cwd") or cwd_by_key.get((c.get("agent"), c.get("sessionId")))}
            seat, sdir = seat_of(c, seat_map)
            if not seat or (seat not in replaced_seats and not
                            any(h.get("seat") == seat for h in hits_doc.get("hits") or [])):
                continue
            pid = proposal_id(c["agent"], c["sessionId"])
            p = find(st, pid)
            if p and p["status"] in ACTIVE_STATUSES:
                trg = {"type": "size", "ref": f"context@{c.get('lastActivityAt')}",
                       "at": now_iso(),
                       "evidence": f"过线 {c.get('contextTokens')}t/{c.get('usedPct')}% action={c.get('action')}"}
                if trg["evidence"] not in [t.get("evidence") for t in p.get("triggers") or []]:
                    p["triggers"] = (p.get("triggers") or [])[-9:] + [trg]
                    p["updatedAt"] = now_iso()
                    merged.append(p["id"])
        if not dry and (created or merged):
            save_state(st)
        elif not dry:
            save_state(st)  # 保 updatedAt/自愈旧锁
        snap = snapshot(st)
        out = {"ok": True, "cycleAt": snap["updatedAt"], "created": created,
               "merged": merged, "skippedStale": skipped, "counts": snap["counts"],
               "note": "只出/并提案; 批准与执行由人 (approve → execute); "
                       "人处置过的同一证据不重开 (skippedStale)"}
        return out
    finally:
        release_lock()


# ---------- 控制台快照 ----------

def compact(p):
    return {k: p.get(k) for k in ("id", "kind", "status", "round", "seat", "targetSeat", "fromProvider",
                                  "toProvider", "createdAt", "updatedAt", "notePath", "lastError",
                                  "sourceUntouched")} | {
        "session": p.get("session"), "triggers": (p.get("triggers") or [])[-3:],
        "decision": p.get("decision"), "injection": p.get("injection")}


def snapshot(st=None):
    st = st or load_state()
    counts = {}
    for p in st["proposals"]:
        counts[p["status"]] = counts.get(p["status"], 0) + 1
    doc = {"schema": "console-rollover/v1", "updatedAt": now_iso(),
           "counts": {**{"pending": 0, "approved": 0, "note-ready": 0, "injected": 0,
                         "rejected": 0, "failed": 0}, **counts},
           "proposals": [compact(p) for p in st["proposals"][:50]],
           "note": "带交接说明的会话迁移提案账: 提案自动、批准/执行由人; execute 只写目标"
                   "BOT档案(handoffs归档+MEMORY.md标记块), 源会话永不被动。"}
    atomic_write(LIVE_F, doc)
    return doc


# ---------- 人工流转 ----------

def _decide(st, pid, status, by, reason=None):
    p = find(st, pid)
    if not p:
        return None, f"无提案 {pid}"
    if p["status"] not in ACTIVE_STATUSES + ("failed",):
        return None, f"{pid} 已处终态 {p['status']}, 不可改判"
    p["status"] = status
    p["decision"] = {"by": by or "未署名", "at": now_iso(), "note": reason}
    p["updatedAt"] = now_iso()
    save_state(st)
    snapshot(st)
    log_event({"event": status, "id": pid, "by": p["decision"]["by"], "reason": reason})
    return p, None


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cycle", action="store_true", help="扫触发源出提案")
    ap.add_argument("--dry", action="store_true", help="cycle 只算不写提案账")
    ap.add_argument("cmd", nargs="?", default=None,
                    choices=["list", "show", "approve", "reject", "build-note", "execute", "propose"])
    ap.add_argument("--id")
    ap.add_argument("--state")
    ap.add_argument("--by", default="")
    ap.add_argument("--reason", default="")
    ap.add_argument("--session", help="agent:sessionId (propose 用)")
    ap.add_argument("--seat")
    ap.add_argument("--target-seat")
    ap.add_argument("--from", dest="frm")
    ap.add_argument("--to")
    ap.add_argument("--force", action="store_true", help="build-note 强制重生成快照版")
    a = ap.parse_args()

    if a.cycle:
        print(json.dumps(cycle(dry=a.dry), ensure_ascii=False, indent=1))
        return 0
    if a.cmd in (None, "list"):
        st = load_state()
        ps = [compact(p) for p in st["proposals"] if not a.state or p["status"] == a.state]
        print(json.dumps({"counts": snapshot(st)["counts"], "proposals": ps[:50]},
                         ensure_ascii=False, indent=1))
        return 0
    st = load_state()
    if a.cmd == "show":
        p = find(st, a.id or "")
        print(json.dumps(p, ensure_ascii=False, indent=1) if p else '{"error":"无提案"}')
        return 0 if p else 1
    if a.cmd == "approve":
        p, err = _decide(st, a.id or "", "approved", a.by, a.reason)
        print(json.dumps({"ok": not err, "id": a.id, "status": "approved", "error": err},
                         ensure_ascii=False))
        return 1 if err else 0
    if a.cmd == "reject":
        p, err = _decide(st, a.id or "", "rejected", a.by, a.reason)
        print(json.dumps({"ok": not err, "id": a.id, "status": "rejected", "error": err},
                         ensure_ascii=False))
        return 1 if err else 0
    if a.cmd == "build-note":
        p = find(st, a.id or "")
        if not p:
            print('{"error":"无提案"}'); return 1
        p["facts"] = session_facts(p["session"]["agent"], p["session"]["sessionId"])
        note, origin = ensure_note(p, force=a.force)
        ok, errs = validate_note(note)
        p["noteOrigin"] = origin
        p["updatedAt"] = now_iso()
        if ok and p["status"] in ACTIVE_STATUSES:
            p["status"] = "note-ready"
        save_state(st); snapshot(st)
        print(json.dumps({"ok": ok, "id": p["id"], "origin": origin, "valid": ok,
                          "errors": errs, "notePath": p["notePath"], "chars": len(note)},
                         ensure_ascii=False))
        return 0 if ok else 1
    if a.cmd == "execute":
        pid = a.id or ""
        p = find(st, pid)
        if not p:
            print(json.dumps({"ok": False, "error": f"无提案 {pid}"}, ensure_ascii=False)); return 1
        if p["status"] not in ("approved", "note-ready"):
            # 铁律: 切换是人定的 —— 未批准不注入
            print(json.dumps({"ok": False, "id": pid,
                              "error": f"未批准不执行 (状态 {p['status']})：先跑 approve --id {pid}"},
                             ensure_ascii=False)); return 1
        tseat = a.target_seat or p.get("targetSeat") or p.get("seat")
        seat_map = bots_map.load_seat_map(BOTS_DIR) if bots_map else {}
        bot_dir = seat_map.get(tseat)
        if not bot_dir:
            p["status"] = "failed"
            p["lastError"] = f"目标BOT档案不存在: 席位 {tseat!r} 在 {BOTS_DIR} 无对应目录 (不编目标)"
            p["updatedAt"] = now_iso(); save_state(st); snapshot(st)
            print(json.dumps({"ok": False, "id": pid, "error": p["lastError"],
                              "sourceUntouched": True}, ensure_ascii=False)); return 1
        p["targetSeat"] = tseat
        p["targetBotDir"] = str(bot_dir)
        p["facts"] = session_facts(p["session"]["agent"], p["session"]["sessionId"])
        try:
            note, origin = ensure_note(p)
        except OSError as e:
            p["status"] = "failed"; p["lastError"] = f"说明生成失败: {e} (档案未动)"
            p["updatedAt"] = now_iso(); save_state(st); snapshot(st)
            print(json.dumps({"ok": False, "id": pid, "error": p["lastError"],
                              "sourceUntouched": True}, ensure_ascii=False)); return 1
        ok, errs = validate_note(note)
        if not ok:
            p["status"] = "failed"; p["lastError"] = f"说明校验拒绝: {errs} (档案未动)"
            p["updatedAt"] = now_iso(); save_state(st); snapshot(st)
            print(json.dumps({"ok": False, "id": pid, "errors": errs, "noteReached": False,
                              "memoryReached": "none", "sourceUntouched": True},
                             ensure_ascii=False)); return 1
        try:
            rec = inject_note(bot_dir, p, note, origin)
        except Exception as e:
            reached = getattr(e, "memoryReached", "unknown")
            p["status"] = "failed"
            p["injection"] = getattr(e, "memoryReached", None) and {"memoryReached": reached} or None
            p["lastError"] = (f"注入失败于阶段 {reached}: {str(e)[:200]}; "
                              "源会话未动过 (untouched); BOT档案到达状态见 memoryReached")
            p["updatedAt"] = now_iso(); save_state(st); snapshot(st)
            log_event({"event": "inject-failed", "id": pid, "err": str(e)[:200],
                       "memoryReached": reached, "sourceUntouched": True})
            print(json.dumps({"ok": False, "id": pid, "error": p["lastError"],
                              "memoryReached": reached,
                              "sourceUntouched": True}, ensure_ascii=False)); return 1
        p["status"] = "injected"; p["injection"] = rec; p["lastError"] = None
        p["updatedAt"] = now_iso()
        save_state(st); snapshot(st)
        log_event({"event": "injected", "id": pid, "by": a.by or "未署名", "injection": rec})
        print(json.dumps({"ok": True, "id": pid, "status": "injected", "injection": rec,
                          "sourceUntouched": True,
                          "next": "起新通道会话/关旧会话由人执行; 档案 handoffs/ 有全文"},
                         ensure_ascii=False))
        return 0
    if a.cmd == "propose":
        m = re.match(r"^([^:]+):(.+)$", a.session or "")
        if not m:
            print('{"error":"--session 需 agent:sessionId"}'); return 1
        agent, sid = m.group(1), m.group(2)
        seat = a.seat
        seat_map = bots_map.load_seat_map(BOTS_DIR) if bots_map else {}
        sdir = seat_map.get(seat)
        if seat and not sdir and not a.target_seat:
            print(json.dumps({"ok": False, "error": f"席位 {seat!r} 无BOT档案目录"},
                             ensure_ascii=False)); return 1
        fields = make_fields(agent, sid, seat, sdir, a.frm, a.to, session_facts(agent, sid))
        fields["kind"] = "manual"
        if a.target_seat:
            fields["targetSeat"] = a.target_seat
            fields["targetBotDir"] = str(seat_map.get(a.target_seat)) if a.target_seat in seat_map else None
        p, new = upsert(st, proposal_id(agent, sid), fields,
                        {"type": "manual", "ref": f"cli@{now_iso()}", "at": now_iso(),
                         "evidence": a.reason or "人工提案"})
        save_state(st); snapshot(st)
        print(json.dumps({"ok": True, "id": p["id"], "created": new, "status": p["status"]},
                         ensure_ascii=False))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
