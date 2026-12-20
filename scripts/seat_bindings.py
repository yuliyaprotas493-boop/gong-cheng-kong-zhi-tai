#!/usr/bin/env python3
"""seat_bindings.py — 席位绑定真相源骨架（吏部 2026-12-19）。

为什么：organization.json bindings 全空、bot-quota seats 全 unbound、
承诺账本家族/通道为入账自报、BOT.md 档案自报落位——四处说法互不对账，
预检不验绑定真伪（见 AGENTS.md 执行闭环节明标）。本程序把逐席绑定状态
收敛成一份可机核的真相源 backend/data/seat-bindings.json（运行态，
.gitignore 已覆盖 backend/data/*，不入仓、不含密钥），并提供 check 点名。

数据源只认现有真文件，读不到明标未验、不编数：
  - 席位档案 <seats-dir>/<slug>/{BOT,INSTRUCTION,MEMORY}.md
    （默认 ~/workspace/bots 本机真档案；仓库 bots/ 是通用骨架，
     用 --seats-dir bots 时逐席明标 skeleton，未绑定属预期）
  - backend/data/organization.json   组织绑定（bindings）
  - backend/data/quota-live.json     通道额度真读（provider ok/fetched_at）
  - backend/data/bot-quota-live.json 通道类型表 + 席位绑定投影
  - backend/data/workers-live.json   登记心跳（只作活动证据，不证绑定）
  - backend/data/commitments.json    入账自报家族/通道（只作不一致对照）
  - <skills-dir>/                    已审必须调用技能文件是否存在
    （默认 ~/workspace/custom-skills；只查存在与是否注入常驻指令，
     不读技能正文、不宣称已加载生效）

口径（不冒充）：
  - BOT.md 写了通道 = 档案自报（claimed），不是真测通过；无独立真测
    回执证据时 trueTest.status=unverified 明标。
  - quota-live provider ok 只证明该通道额度接口真读通，不证明本席
    能经该通道真回复；两者分开记。
  - 技能闸：已审技能表唯一实现 seat_payload.SEAT_SKILLS，seat-instruction
    程序注入载荷末段逐项含路径+「必须调用」（进指纹）；技能文件真在且
    载荷段含路径才判 injected。无已审技能席位恒候选，不拿共用目录凑。
  - 上岗判据四闸（真测回执/技能加载/试用活/刑部审）逐席机核，
    任一未满足 onboarded=false、status=候选未上岗，不许改口径凑数。

四闸证据入口（吏部返工 2026-12-19，刑部审继续开发条件 4 定版）：
  逐席一份证据清单 <evidence-dir>/<slug>.json（默认
  backend/data/seat-evidence/，运行态不入仓；--evidence-dir 可覆），
  schema=seat-onboard-evidence/v1，字段：
    seat / orgSeatId / provider（须与档案自报通道一致）
    trueTestReceipt {path, sha256, date, provider, result="pass",
                     testerSeat（≠本席）}
    trialTask       {path, sha256, date, taskId, result="accepted",
                     acceptorSeat（≠本席）, skillPaths（=本席已审技能表）}
    xingbuReview    {path, sha256, date, reviewerSeat（xingbu/menxia
                     且≠本席）, conclusion="通过"（有条件/未通过等一律拒）,
                     instructionFingerprint（=当前注入载荷指纹，指令或
                     技能表变了旧审自动失效）}
  校验：path 相对证据目录（不许 .. 逃逸）或绝对路径，文件须真在；
  sha256 须与证据文件实算一致（不符=伪造/篡改点名）；证据文件正文须
  含本席 slug（真测另含 provider、试用另含 taskId），防拿无关文件凑；
  date 为真实 YYYY-MM-DD、不得未来、真测 ≤30 天、试用/刑部审 ≤180 天，
  过期点名。缺清单/缺任一闸字段 = 该闸未满足，仍候选未上岗。
  模板：python3 scripts/seat_bindings.py template --seat gongbu-1

预检只读校验入口（接 execution_loop 预检前的机核口径）：
  python3 scripts/seat_bindings.py precheck --owner-seat gongbu-1 \
      --review-seat xingbu --owner-channel minimax --review-channel glm
      [--binding-only] [--json]
  只读：不写 seat-bindings.json、不回写 organization.json、不改账本。
  默认严格口径：两席 onboarded 且入参通道=档案自报=证据 provider 才
  exit 0；--binding-only 只验真测证据+通道一致，明标「仅验绑定、
  未验上岗」。任一不满足 exit 1 逐条点名，自报未验不升级。
  execution_loop 家族/额度预检已接线真读本真相源（2026-12-19 工部）：
  dispatch-prepare/refill-plan/relay 巡检默认读 seat-bindings.json，
  先复算指纹（bindings_fingerprint 共用实现，缺失/不符疑手改即拦），
  再核字段一致性（已核实须 bindingVerified=true 且 verifiedAt 非空，
  family 须与通道家族映射一致），绑定缺失/入账通道与真相源不一致/
  负责与审查家族冲突即拦；逐席 bindingVerified=false（无真测回执）
  明标未核实、不冒充已验、也不单独拦派，严格上岗口径仍走本入口
  默认模式。

名册自动跟随（指南落地12，2026-12-19）：generate 写真相源成功后
自动调 agent_roster.regenerate 重生成名册（默认与真相源同目录
agent-roster.json，--roster-out 可覆；org 读 <data-dir>/
organization.json），状态 regenerated/skipped/failed 明标输出；
名册失败/自动开关 AGENT_ROSTER_AUTO_REGEN=0 时 exit 1 明标
「真相源已写、名册未跟上」不报成功，旧名册不覆盖，下轮
bot_quota 保鲜或重跑 generate 每次全量对账自动修复（skipped
须现有内容复算指纹=字段指纹=新构建指纹三者相等）。

用法：
  python3 scripts/seat_bindings.py generate [--seats-dir DIR] [--out PATH]
                                            [--roster-out PATH]
  python3 scripts/seat_bindings.py check    [--max-quota-age-hours 26]
                                            [--max-claim-age-days 7]
  python3 scripts/seat_bindings.py table    # 逐席上岗判据表（Markdown）
  python3 scripts/seat_bindings.py template --seat <slug>
  python3 scripts/seat_bindings.py precheck --owner-seat S --review-seat S
      --owner-channel P --review-channel P [--binding-only] [--json]
  python3 scripts/seat_bindings.py --selftest
退出码：0 无问题/预检放行 / 1 check 点名或预检不放行 / 2 用法错误。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seat_payload import (  # noqa: E402  技能表/载荷口径唯一实现
    SEAT_SKILLS, build_payload, fingerprint, parse_date_strict, today_local)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backend" / "data"
DEFAULT_SEATS = Path.home() / "workspace" / "bots"
DEFAULT_SKILLS = Path.home() / "workspace" / "custom-skills"
SCHEMA = "seat-bindings/v1"
EVIDENCE_SCHEMA = "seat-onboard-evidence/v1"
# 证据时效：真测绑通道现状，30 天外须重测；试用/上岗审绑指令指纹，
# 180 天外须复审。过期点名，不静默沿用。
EVIDENCE_MAX_AGE_DAYS = {"trueTestReceipt": 30, "trialTask": 180,
                         "xingbuReview": 180}
EVIDENCE_GATES = tuple(EVIDENCE_MAX_AGE_DAYS)

# slug -> (组织席位 id, 角色)；已审必须调用技能查 seat_payload.SEAT_SKILLS
SEATS = {
    "muse":       ("muse.1", "Muse"),
    "taizi":      ("prince.1", "太子"),
    "zhongshu-1": ("zhongshu.1", "中书"),
    "zhongshu-2": ("zhongshu.2", "中书"),
    "menxia":     ("menxia.1", "门下"),
    "shangshu":   ("shangshu.1", "尚书"),
    "libu-li":    ("li_personnel.1", "吏部"),
    "hubu":       ("hu.1", "户部"),
    "libu-li2":   ("li_ritual.1", "礼部"),
    "bingbu-1":   ("bing.1", "兵部"),
    "bingbu-2":   ("bing.2", "兵部"),
    "xingbu":     ("xing.1", "刑部"),
    "gongbu-1":   ("gong.1", "工部"),
    "gongbu-2":   ("gong.2", "工部"),
}

# provider -> 家族（账本负责/审查家族口径）；表外 provider 家族明标未核实不猜
PROVIDER_FAMILY = {
    "glm": "GLM", "minimax": "MiniMax",
    "antigravity": "Google Gemini（反重力）", "muse-host": "Muse 本体",
    "kimi": "Kimi", "codex": "Codex", "claude-code": "Claude Code",
    "gemini-cli": "Gemini CLI", "qoder": "Qoder", "qoder-cn": "Qoder CN",
    "zcode": "ZCode", "opencode-go": "OpenCode Go",
    # 2026-12-20 换绑实测通道：openai-next 中转上的 DeepSeek/Gemini 模型，
    # 不是 OpenCode Go 订阅、也不是 Gemini CLI 账号，明标中转不冒充。
    "deepseek-flash": "DeepSeek", "gemini-relay": "Gemini中转",
}

def bindings_fingerprint(doc):
    """真相源指纹唯一实现（生成与预检消费端共用，防两处口径漂移）。

    除 generatedAt（生成时刻，每次重生成必变）与 fingerprint 自身外，
    全文 ensure_ascii=False、sort_keys 规范化后 sha256。手改任一席位
    字段（家族/通道/核实状态等）指纹即失效，消费端复算不符拦下点名。
    """
    payload = json.dumps(
        {k: v for k, v in doc.items() if k not in ("generatedAt", "fingerprint")},
        ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


# BOT.md 持续来源关键词 -> provider（只认明文出现，不猜）
CHANNEL_KEYWORDS = [
    (r"DeepSeek\s*Flash中转", "deepseek-flash"),
    (r"Gemini中转", "gemini-relay"),
    (r"MiniMax", "minimax"), (r"GLM", "glm"), (r"agy|反重力", "antigravity"),
    (r"Muse\s*本体", "muse-host"), (r"Kimi", "kimi"), (r"Codex", "codex"),
    (r"Qoder\s*CN|qoderclicn", "qoder-cn"), (r"Qoder", "qoder"),
    (r"Gemini\s*CLI", "gemini-cli"), (r"OpenCode", "opencode-go"),
    (r"ZCode", "zcode"),
]
DATE_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)?")
LOCAL_TZ = timezone(timedelta(hours=8))  # 档案无时区时刻按 Asia/Shanghai 计


def read_json(path):
    """读 JSON；缺失返回 (None,'missing')，损坏返回 (None,'corrupt:…')。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except Exception as e:  # 损坏明标，不静默当空
        return None, f"corrupt:{type(e).__name__}"


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return None, "missing"
    except Exception as e:
        return None, f"corrupt:{type(e).__name__}"


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_claimed_at(raw):
    """统一解析档案日期串为带时区时刻；非法返回 None。

    日期-only 取 +08 当日 00:00；无时区时刻按 +08；Z/偏移串按其
    自带时区解析（guide5 C1：UTC 串不得按 +08 误读）。
    """
    s = str(raw or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        s += "T00:00:00"
    elif len(s) > 10 and s[10] == " ":
        s = s[:10] + "T" + s[11:]
    dt = parse_iso(s)
    if dt is None:
        return None
    return dt.replace(tzinfo=LOCAL_TZ) if dt.tzinfo is None else dt


def claim_from_bot(bot_text, now=None):
    """从 BOT.md 提取档案自报：通道 provider、落位/核查日期。只提取不采信。"""
    if not bot_text:
        return None, None, []
    src = ""
    m = re.search(r"持续来源[:：]\s*(.+)", bot_text)
    if m:
        src = m.group(1).strip()
    provider, best = None, None  # 主通道=持续来源中最先出现的（备用在后不抢主）
    for pat, prov in CHANNEL_KEYWORDS:
        m = re.search(pat, src, re.I)
        if m and (best is None or m.start() < best):
            provider, best = prov, m.start()
    if "未绑定" in bot_text and not src:
        provider = None
    dates = DATE_RE.findall(bot_text)
    # 自报日只认不晚于当前时刻的日期：档案里的额度重置日等未来日期不是
    # 自报日，误取会把 claimedAt 写成未来并绕过自报过期检查（指南落地5
    # 实证六席）。统一解析后按真实时刻过滤取最大（guide5 C1：混格式
    # 字典序可取更早、同日未来时刻须滤、UTC 串按自带时区），返回原文串。
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=LOCAL_TZ)
    past = [(dt, d) for d in dates
            if (dt := parse_claimed_at(d)) is not None and dt <= now]
    return provider, (max(past)[1] if past else None), dates


def _evidence_file(gate, entry, evidence_dir, slug, problems):
    """核一闸证据文件：路径/存在/sha256/正文含 slug。返回路径或 None。"""
    raw = str(entry.get("path") or "").strip()
    if not raw:
        problems.append(f"{gate} 缺证据文件路径字段 path")
        return None
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = (evidence_dir / p)
        try:
            p.resolve().relative_to(evidence_dir.resolve())
        except ValueError:
            problems.append(f"{gate} 证据路径逃逸证据目录：{raw}（相对路径不许 ..）")
            return None
    if not p.is_file():
        problems.append(f"{gate} 证据文件不存在：{raw}")
        return None
    data = p.read_bytes()
    want = str(entry.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", want):
        problems.append(f"{gate} 缺合法 sha256 字段（64 位十六进制）")
        return None
    if hashlib.sha256(data).hexdigest() != want:
        problems.append(f"{gate} 证据指纹不符（伪造/篡改点名）：{raw} "
                        "实算 sha256 与清单字段不一致")
        return None
    text = data.decode("utf-8", errors="ignore")
    if slug not in text:
        problems.append(f"{gate} 证据正文未含本席 slug {slug}：{raw}"
                        "（无关文件不凑证据）")
        return None
    return str(p), text


def _evidence_date(gate, entry, today, problems):
    d = parse_date_strict(str(entry.get("date") or "").strip())
    if d is None:
        problems.append(f"{gate} date 不是真实 YYYY-MM-DD：{entry.get('date')!r}")
        return None
    if d > today:
        problems.append(f"{gate} 证据日期在未来：{d}（今天 {today}）")
        return None
    age = (today - d).days
    if age > EVIDENCE_MAX_AGE_DAYS[gate]:
        problems.append(f"{gate} 证据过期：{d} 距今 {age} 天"
                        f"（上限 {EVIDENCE_MAX_AGE_DAYS[gate]} 天，须重测/复审）")
        return None
    return d.isoformat()


def load_evidence(slug, org_id, provider, skill_rels, payload_fp,
                  evidence_dir, today=None):
    """读并校验一席证据清单。返回 {gate: {ok, evidence, missing}, problems}。

    缺清单/缺闸字段 = 未满足（missing 写明），不算伪造；清单在但校验
    不过 = problems 逐条点名（伪造/过期/不一致），该闸同样未满足。
    """
    today = today or today_local()
    evidence_dir = Path(evidence_dir)
    gates = {g: {"ok": False, "evidence": None, "missing": None}
             for g in EVIDENCE_GATES}
    problems = []
    manifest = evidence_dir / f"{slug}.json"
    if not manifest.is_file():
        for g in EVIDENCE_GATES:
            gates[g]["missing"] = (f"无证据清单 {manifest}（格式见本程序头注，"
                                   f"template --seat {slug} 出模板）")
        return gates, problems, None
    doc, err = read_json(manifest)
    if err or not isinstance(doc, dict):
        problems.append(f"证据清单损坏：{manifest}（{err or '非 JSON 对象'}）")
        for g in EVIDENCE_GATES:
            gates[g]["missing"] = "证据清单损坏，见点名"
        return gates, problems, str(manifest)
    if doc.get("schema") != EVIDENCE_SCHEMA:
        problems.append(f"证据清单 schema 不对：{doc.get('schema')!r}"
                        f"（须 {EVIDENCE_SCHEMA}）")
    if doc.get("seat") != slug:
        problems.append(f"证据清单 seat 不一致：{doc.get('seat')!r} ≠ {slug}")
    if doc.get("orgSeatId") != org_id:
        problems.append(f"证据清单 orgSeatId 不一致：{doc.get('orgSeatId')!r} ≠ {org_id}")
    if not provider:
        problems.append("本席未绑定通道（档案无自报 provider），证据无绑定对象")
    elif doc.get("provider") != provider:
        problems.append(f"证据清单 provider 不一致：{doc.get('provider')!r} "
                        f"≠ 档案自报 {provider}（换通道须重测）")
    head_ok = not problems
    for gate in EVIDENCE_GATES:
        entry = doc.get(gate)
        if not isinstance(entry, dict):
            gates[gate]["missing"] = f"证据清单缺 {gate} 字段（路径/sha256/日期等）"
            continue
        gp = []
        got = _evidence_file(gate, entry, evidence_dir, slug, gp)
        date = _evidence_date(gate, entry, today, gp)
        if gate == "trueTestReceipt":
            if entry.get("provider") != provider:
                gp.append(f"trueTestReceipt provider 不一致："
                          f"{entry.get('provider')!r} ≠ {provider}")
            if entry.get("result") != "pass":
                gp.append(f"trueTestReceipt result 非 pass：{entry.get('result')!r}")
            tester = str(entry.get("testerSeat") or "").strip()
            if not tester or tester == slug:
                gp.append("trueTestReceipt testerSeat 缺失或为本席（真测须他席核）")
            if got and provider and provider not in got[1]:
                gp.append(f"trueTestReceipt 证据正文未含通道 {provider}")
        elif gate == "trialTask":
            task_id = str(entry.get("taskId") or "").strip()
            if not task_id:
                gp.append("trialTask 缺 taskId")
            if entry.get("result") != "accepted":
                gp.append(f"trialTask result 非 accepted：{entry.get('result')!r}")
            acceptor = str(entry.get("acceptorSeat") or "").strip()
            if not acceptor or acceptor == slug:
                gp.append("trialTask acceptorSeat 缺失或为本席（验收须他席）")
            if list(entry.get("skillPaths") or []) != list(skill_rels):
                gp.append(f"trialTask skillPaths 与本席已审技能表不一致："
                          f"{entry.get('skillPaths')!r} ≠ {list(skill_rels)}")
            if got and task_id and task_id not in got[1]:
                gp.append(f"trialTask 证据正文未含 taskId {task_id}")
        else:  # xingbuReview
            reviewer = str(entry.get("reviewerSeat") or "").strip()
            if reviewer not in ("xingbu", "menxia") or reviewer == slug:
                gp.append(f"xingbuReview reviewerSeat 不合格：{reviewer!r}"
                          "（须 xingbu/menxia 且非本席，施工审查不重叠）")
            # 结论只认精确「通过」：有条件通过/未通过/封驳含「通过」子串
            # 也不放行（刑部审条件 1 同类教训）
            if entry.get("conclusion") != "通过":
                gp.append(f"xingbuReview conclusion 非精确「通过」："
                          f"{entry.get('conclusion')!r}（有条件/未通过不算上岗审过）")
            if entry.get("instructionFingerprint") != payload_fp:
                gp.append("xingbuReview instructionFingerprint 与当前注入载荷"
                          "指纹不一致（指令/技能表已变，旧审失效须复审）")
        problems.extend(gp)
        if head_ok and not gp and got and date:
            gates[gate] = {"ok": True,
                           "evidence": {"path": got[0], "date": date,
                                        "sha256": entry.get("sha256")},
                           "missing": None}
        else:
            gates[gate]["missing"] = "证据校验未过，见点名" if gp or not head_ok \
                else "证据不完整"
    return gates, problems, str(manifest)


def build(seats_dir, skills_dir, data_dir, now=None, evidence_dir=None):
    now = now or datetime.now(timezone.utc)
    seats_dir, skills_dir, data_dir = Path(seats_dir), Path(skills_dir), Path(data_dir)
    evidence_dir = Path(evidence_dir) if evidence_dir else data_dir / "seat-evidence"
    today = (now + timedelta(hours=8)).date()  # 证据日期以 Asia/Shanghai 计
    is_skeleton = seats_dir.resolve() == (ROOT / "bots").resolve()
    org, org_err = read_json(data_dir / "organization.json")
    quota, quota_err = read_json(data_dir / "quota-live.json")
    botquota, bq_err = read_json(data_dir / "bot-quota-live.json")
    workers, wk_err = read_json(data_dir / "workers-live.json")
    commits, cm_err = read_json(data_dir / "commitments.json")

    quota_by_provider = {}
    if quota:
        for p in quota.get("providers", []):
            quota_by_provider[p.get("provider")] = p
    channel_type = {}
    bq_seat = {}
    if botquota:
        for c in botquota.get("channels", []):
            channel_type[c.get("provider")] = c.get("channelType")
        for s in botquota.get("seats", []):
            bq_seat[s.get("seatId")] = s
    org_seats = (org or {}).get("seats", {})
    worker_fns = {}
    if workers:
        for w in workers.get("workers", []):
            if w.get("fn"):
                worker_fns[w["fn"]] = worker_fns.get(w["fn"], 0) + 1

    seats = []
    for slug, (org_id, role) in SEATS.items():
        skill_rels = SEAT_SKILLS.get(slug) or []
        d = seats_dir / slug
        bot, bot_err = read_text(d / "BOT.md")
        instr, instr_err = read_text(d / "INSTRUCTION.md")
        mem, mem_err = read_text(d / "MEMORY.md")
        provider, claim_date, _ = claim_from_bot(bot)
        org_bindings = (org_seats.get(org_id) or {}).get("bindings")
        bq = bq_seat.get(org_id) or {}
        q = quota_by_provider.get(provider) if provider else None
        quota_ok = bool(q and q.get("ok"))
        quota_at = (quota or {}).get("fetched_at") if quota_ok else None

        # 注入载荷指纹：技能段程序注入（seat_payload 单一实现），
        # 刑部审证据绑此指纹，指令/技能表变了旧审失效
        payload_fp = None
        payload_text = ""
        if instr is not None and bot is not None and mem is not None:
            payload_text, _, _ = build_payload(slug, instr, bot, mem)
            payload_fp = fingerprint(payload_text)
        skills = []
        for rel in skill_rels:
            exists = (skills_dir / rel).is_file()
            injected = f"必须调用：~/workspace/custom-skills/{rel}" in payload_text
            skills.append({"path": rel, "exists": exists,
                           "injectedInPayload": injected})
        if not skill_rels:
            skill_state = "no_reviewed_skill"      # 无已审必须调用技能
        elif payload_fp is None:
            skill_state = "profile_missing"        # 档案缺文件，载荷无从生成
        elif all(s["exists"] and s["injectedInPayload"] for s in skills):
            skill_state = "injected"               # 程序注入成立，仍须试用活
        elif not all(s["exists"] for s in skills):
            skill_state = "missing_file"
        else:
            skill_state = "not_injected"
        mem_placeholder = bool(mem is None or "随任务积累" in mem
                               or "占位" in mem or len(mem.strip().splitlines()) <= 3)

        # 上岗四闸：真测/试用/刑部审只认证据清单校验，技能闸认程序注入；
        # 缺证据一律未满足并写明缺什么（BOT.md 自报/心跳/技能已审不算）
        ev_gates, ev_problems, ev_manifest = load_evidence(
            slug, org_id, provider, skill_rels, payload_fp, evidence_dir, today)
        gates = {
            "trueTestReceipt": ev_gates["trueTestReceipt"],
            "skillLoad": {
                "ok": skill_state == "injected",
                "evidence": [s["path"] for s in skills] or None,
                "missing": None if skill_state == "injected" else
                           {"no_reviewed_skill": "本席无已审必须调用技能，候选未上岗",
                            "profile_missing": "席位档案缺文件，注入载荷无从生成",
                            "not_injected": "技能文件存在但注入载荷无路径/必须调用",
                            "missing_file": "已审技能文件缺失"}[skill_state]},
            "trialTask": ev_gates["trialTask"],
            "xingbuReview": ev_gates["xingbuReview"],
        }
        onboarded = all(g["ok"] for g in gates.values())
        seats.append({
            "slug": slug, "orgSeatId": org_id, "role": role,
            "profileSource": "skeleton" if is_skeleton else "local",
            "profileFiles": {"BOT.md": bot_err or "ok",
                             "INSTRUCTION.md": instr_err or "ok",
                             "MEMORY.md": mem_err or "ok"},
            "claimedProvider": provider,          # 档案自报，未验
            "claimedAt": claim_date,              # 档案内最新日期，自报
            # 单一真相源显式字段（2026-12-19 工部）：家族/通道/证据来源/
            # 核实时间/状态。通道=档案自报 provider；家族按上表映射，
            # 表外/无绑定明标未核实；已核实只认证据清单真测回执合格。
            "family": PROVIDER_FAMILY.get(provider) if provider else None,
            "familySource": "provider 家族映射表" if provider in PROVIDER_FAMILY
                            else "未核实（provider 不在家族映射表）" if provider
                            else "未核实（无绑定）",
            "channel": provider,
            "evidenceSources": [
                f"BOT.md 档案自报（{slug}/BOT.md，自报日 {claim_date or '未标'}）"
                if provider else f"BOT.md 无通道自报（{slug}/BOT.md）",
                "organization.json bindings="
                + (json.dumps(org_bindings, ensure_ascii=False)
                   if org_bindings else "空（未登记）"),
                "bot-quota-live 席位投影 boundProvider="
                + str(bq.get("boundProvider")) + "/status="
                + str(bq.get("status")),
                "quota-live 通道额度真读 ok=" + str(quota_ok)
                + f"（fetched_at={quota_at}）" if provider else
                "quota-live 无对应 provider 真读",
                "真测回执证据清单 "
                + (str(ev_manifest) if ev_manifest else "缺失（无合格真测回执）"),
            ],
            "verifiedAt": (gates["trueTestReceipt"]["evidence"] or {}).get("date")
                          if gates["trueTestReceipt"]["ok"] else None,
            "verificationStatus": "已核实" if gates["trueTestReceipt"]["ok"]
                                  else "未核实",
            "channelType": channel_type.get(provider) if provider else None,
            "channelTypeSource": "bot-quota-live.channels" if provider in channel_type
                                 else "未验（通道类型表无此 provider）" if provider else None,
            "orgBindings": org_bindings,          # organization.json 原样
            "botQuotaSeat": {"boundProvider": bq.get("boundProvider"),
                             "status": bq.get("status")} if bq else None,
            "trueTest": {"status": "verified" if gates["trueTestReceipt"]["ok"]
                         else "unverified" if provider else "unbound",
                         "receipt": (gates["trueTestReceipt"]["evidence"] or {})
                         .get("path"),
                         "note": "真测回执证据校验通过" if gates["trueTestReceipt"]["ok"]
                         else "无合格真测回执证据；档案自报不升级为真测"},
            "evidenceManifest": ev_manifest,
            "evidenceProblems": ev_problems,
            "instructionFingerprint": payload_fp,
            # 绑定已验=真测回执证据合格（通道真回复）；上岗另须四闸全过
            "bindingVerified": gates["trueTestReceipt"]["ok"],
            "quota": {"providerOk": quota_ok if provider else None,
                      "checkedAt": quota_at,
                      "note": "quota-live 真读只证通道额度接口通，不证本席能回复"
                              if quota_ok else
                              "该 provider 不在 quota-live 真读内，额度未验不编数"
                              if provider else None},
            "memoryPlaceholder": mem_placeholder,
            "skills": skills, "skillLoadState": skill_state,
            "workerRegistrationsByRole": worker_fns.get(role, 0),
            "onboardGates": gates, "onboarded": onboarded,
            "status": "已上岗" if onboarded else "候选未上岗",
        })

    self_reports = []
    if commits:
        for c in commits.get("commitments", []):
            self_reports.append({
                "id": c.get("id"), "responsibleSeat": c.get("负责席"),
                "reviewSeat": c.get("审查席"),
                "claimedFamily": c.get("负责家族"), "claimedChannel": c.get("负责通道"),
                "claimedReviewFamily": c.get("审查家族"),
                "claimedReviewChannel": c.get("审查通道")})
    doc = {
        "schema": SCHEMA,
        "generatedAt": now.isoformat(),
        "seatsDir": str(seats_dir), "skillsDir": str(skills_dir),
        "evidenceDir": str(evidence_dir),
        "sources": {"organization.json": org_err or "ok",
                    "quota-live.json": quota_err or "ok",
                    "bot-quota-live.json": bq_err or "ok",
                    "workers-live.json": wk_err or "ok",
                    "commitments.json": cm_err or "ok"},
        # 全局 bindingVerified=14 席真测证据全合格才 true；逐席见 seat.bindingVerified
        "bindingVerified": all(s["bindingVerified"] for s in seats),
        "note": "真相源：逐席汇总自报/真读/四闸证据并标未验项；缺证据仍候选"
                "未上岗，bindingVerified 只认证据校验，不冒充已验绑定；"
                "execution_loop 预检已真读本文件：先复算指纹（缺失/不符"
                "疑手改即拦），再验字段一致性/绑定缺失/不一致/家族冲突，"
                "未核实席位明标不冒充已验、也不单独拦派。",
        "seats": seats,
        "commitmentSelfReports": self_reports,
        "summary": {
            "seatCount": len(seats),
            "claimedBound": sum(1 for s in seats if s["claimedProvider"]),
            "orgBound": sum(1 for s in seats if s["orgBindings"]),
            "onboarded": sum(1 for s in seats if s["onboarded"]),
            "verified": sum(1 for s in seats if s["verificationStatus"] == "已核实"),
            "unverified": sum(1 for s in seats if s["verificationStatus"] != "已核实"),
            "memoryPlaceholder": sum(1 for s in seats if s["memoryPlaceholder"]),
        },
    }
    doc["fingerprint"] = bindings_fingerprint(doc)
    return doc


def check(doc, max_quota_age_hours=26, max_claim_age_days=7, now=None):
    """点名：空绑定 / 过期真测与额度 / 自报与真相源不一致。返回问题列表。"""
    now = now or datetime.now(timezone.utc)
    problems = []
    for name, st in doc["sources"].items():
        if st != "ok":
            problems.append(f"数据源 {name}: {st}（读不到明标，相关席位未验）")
    by_role_channel = {}
    for s in doc["seats"]:
        tag = f"{s['slug']}({s['role']})"
        if not s["orgBindings"]:
            problems.append(f"{tag} 空绑定：organization.json bindings 为空"
                            f"（档案自报={s['claimedProvider'] or '未绑定'}）")
        bq = s["botQuotaSeat"] or {}
        if s["claimedProvider"] and not bq.get("boundProvider"):
            problems.append(f"{tag} 不一致：BOT.md 自报 {s['claimedProvider']}，"
                            f"bot-quota 投影 boundProvider 空/status={bq.get('status')}")
        if s["claimedProvider"] and s["trueTest"]["status"] == "unverified":
            problems.append(f"{tag} 真测未验：自报通道 {s['claimedProvider']} "
                            f"无独立真测回执（自报日 {s['claimedAt']}）")
        if s["claimedAt"]:
            d = parse_claimed_at(s["claimedAt"])
            if d and (now - d).total_seconds() > max_claim_age_days * 86400:
                problems.append(f"{tag} 自报过期：档案最新日期 {s['claimedAt']} "
                                f"超 {max_claim_age_days} 天未复核")
        if s["claimedProvider"] and s["quota"]["providerOk"]:
            qd = parse_iso(s["quota"]["checkedAt"])
            if qd and (now - qd).total_seconds() > max_quota_age_hours * 3600:
                problems.append(f"{tag} 额度过期：quota-live 真读 {s['quota']['checkedAt']} "
                                f"超 {max_quota_age_hours} 小时")
        if s["claimedProvider"] and s["quota"]["providerOk"] is False:
            problems.append(f"{tag} 额度未验：{s['claimedProvider']} 不在 quota-live 真读内")
        if s["skillLoadState"] in ("not_injected", "missing_file", "profile_missing"):
            problems.append(f"{tag} 技能未注入：{s['skillLoadState']}"
                            "（已审技能文件/档案缺失或载荷无路径）")
        for p in s.get("evidenceProblems") or []:
            problems.append(f"{tag} 证据不合格：{p}")
        if s["memoryPlaceholder"]:
            problems.append(f"{tag} 专业记忆占位未回填")
        by_role_channel.setdefault(s["role"], set()).add(s["claimedProvider"])
    # 入账自报 vs 档案自报：通道对不上点名（家族名与 provider 同义映射从宽）
    alias = {"glm": "glm", "minimax": "minimax", "antigravity": "antigravity"}
    for r in doc["commitmentSelfReports"]:
        for seat_key, chan_key in (("responsibleSeat", "claimedChannel"),
                                   ("reviewSeat", "claimedReviewChannel")):
            role = re.sub(r"[一二]席$|省$", "", str(r.get(seat_key) or ""))
            chan = alias.get(str(r.get(chan_key) or "").lower())
            known = by_role_channel.get(role)
            if chan and known and chan not in known:
                problems.append(f"入账自报不一致：{r['id']} {r.get(seat_key)} 自报通道 "
                                f"{chan}，档案自报 {sorted(x for x in known if x)}")
    return problems


def table(doc):
    lines = ["| 席位 | 角色 | 自报通道(类型) | 真测回执 | 技能加载 | 试用活 | 刑部审(上岗) | 状态 |",
             "|---|---|---|---|---|---|---|---|"]
    for s in doc["seats"]:
        g = s["onboardGates"]
        mark = lambda ok: "✓" if ok else "✗"
        lines.append(
            f"| {s['slug']} | {s['role']} | {s['claimedProvider'] or '未绑定'}"
            f"({s['channelType'] or '未验'}) | {mark(g['trueTestReceipt']['ok'])} "
            f"| {mark(g['skillLoad']['ok'])} {s['skillLoadState']} "
            f"| {mark(g['trialTask']['ok'])} | {mark(g['xingbuReview']['ok'])} "
            f"| {s['status']} |")
    return "\n".join(lines)


def precheck(doc, owner_seat, review_seat, owner_channel, review_channel,
             binding_only=False):
    """真相源接预检的只读校验：不写任何文件、不回写 organization。

    默认严格：两席四闸全过（onboarded）且入参通道=档案自报、负责/审查
    家族不同才放行（刑部审推进条件3：同家族配对单独 precheck 亦拦，
    不靠叠加 execution 家族预检兜底；家族按 provider 家族映射推导，
    推导不出明标未核实不放行）。
    binding_only：只验真测证据+通道一致，明标未验上岗、不作派活放行
    （家族校验只在严格口径，binding-only 放行不等于可派）。
    返回 (ok, reasons, detail)。"""
    by_slug = {s["slug"]: s for s in doc["seats"]}
    reasons, detail = [], {"mode": "binding-only" if binding_only else "onboard",
                           "readOnly": True, "bindingVerified": doc["bindingVerified"],
                           "seats": {}}
    if owner_seat == review_seat:
        reasons.append(f"负责席与审查席同席（{owner_seat}），施工与审查不重叠不满足")
    for label, slug, chan in (("负责席", owner_seat, owner_channel),
                              ("审查席", review_seat, review_channel)):
        s = by_slug.get(slug)
        if s is None:
            reasons.append(f"{label} {slug!r} 不是 14 席正式 slug"
                           "（双席部门须写明 slug，不猜席位）")
            continue
        chan = str(chan or "").strip().lower()
        detail["seats"][slug] = {
            "role": s["role"], "claimedProvider": s["claimedProvider"],
            "family": PROVIDER_FAMILY.get(s["claimedProvider"]),
            "channel": chan, "onboarded": s["onboarded"],
            "bindingVerified": s["bindingVerified"],
            "gates": {k: v["ok"] for k, v in s["onboardGates"].items()}}
        if not chan:
            reasons.append(f"{label} {slug} 入参通道缺失，绑定无从核验")
        elif chan != s["claimedProvider"]:
            reasons.append(f"{label} {slug} 入参通道 {chan} ≠ 档案自报 "
                           f"{s['claimedProvider']}（真相源不一致，不放行）")
        for p in s.get("evidenceProblems") or []:
            reasons.append(f"{label} {slug} 证据不合格：{p}")
        if binding_only:
            if not s["bindingVerified"]:
                reasons.append(f"{label} {slug} 绑定未验：无合格真测回执证据"
                               "（档案自报不升级）")
        elif not s["onboarded"]:
            missing = [k for k, v in s["onboardGates"].items() if not v["ok"]]
            reasons.append(f"{label} {slug} 候选未上岗：四闸未过 {missing}"
                           "（缺证据不放行，不冒充专家上岗）")
    if not binding_only and owner_seat != review_seat:
        fams = {}
        for label, slug in (("负责席", owner_seat), ("审查席", review_seat)):
            s = by_slug.get(slug)
            if s is not None:
                fams[slug] = PROVIDER_FAMILY.get(s["claimedProvider"])
                if fams[slug] is None:
                    reasons.append(f"{label} {slug} 家族未核实：通道 "
                                   f"{s['claimedProvider']!r} 不在家族映射表"
                                   "（家族不明不放行，不猜）")
        fo, fr = fams.get(owner_seat), fams.get(review_seat)
        if fo and fr and fo == fr:
            reasons.append(f"负责席 {owner_seat} 与审查席 {review_seat} 同家族"
                           f"（{fo}）：施工与审查须不同家族，不放行")
    return not reasons, reasons, detail


def evidence_template(slug):
    org_id, role = SEATS[slug]
    return {
        "schema": EVIDENCE_SCHEMA, "seat": slug, "orgSeatId": org_id,
        "provider": "<档案自报通道 provider，如 minimax/glm/antigravity>",
        "trueTestReceipt": {
            "path": f"{slug}-true-test.md", "sha256": "<证据文件实算 sha256>",
            "date": "YYYY-MM-DD", "provider": "<同上 provider>",
            "result": "pass", "testerSeat": "<核验席 slug，非本席>"},
        "trialTask": {
            "path": f"{slug}-trial.md", "sha256": "<证据文件实算 sha256>",
            "date": "YYYY-MM-DD", "taskId": "<试用活任务 id>",
            "result": "accepted", "acceptorSeat": "<验收席 slug，非本席>",
            "skillPaths": SEAT_SKILLS.get(slug) or []},
        "xingbuReview": {
            "path": f"{slug}-xingbu-review.md",
            "sha256": "<证据文件实算 sha256>", "date": "YYYY-MM-DD",
            "reviewerSeat": "xingbu", "conclusion": "通过",
            "instructionFingerprint": "<seat-instruction 注入块 sha256>"},
        "_说明": f"{role}席证据清单模板：证据文件正文须含 {slug}"
                 "（真测另含 provider、试用另含 taskId）；真测≤30天、"
                 "试用/刑部审≤180天；填好放 <evidence-dir>/" + slug + ".json",
    }


def selftest():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        seats, skills, data = td / "bots", td / "skills", td / "data"
        for slug in SEATS:
            d = seats / slug
            d.mkdir(parents=True)
            (d / "BOT.md").write_text(
                "# x\n- 持续来源：GLM-5.3连接\n- 状态：2020-01-01 落位\n", encoding="utf-8")
            (d / "INSTRUCTION.md").write_text("# x\n候选未上岗\n", encoding="utf-8")
            (d / "MEMORY.md").write_text("# x\n（随任务积累）\n", encoding="utf-8")
        # 夹具技能文件按 SEAT_SKILLS 全量造，技能表新增落席自测自动跟随
        for rel in sorted({r for rels in SEAT_SKILLS.values() for r in rels}):
            (skills / rel).parent.mkdir(parents=True, exist_ok=True)
            (skills / rel).write_text("# 必须调用\n", encoding="utf-8")
        data.mkdir()
        (data / "organization.json").write_text(json.dumps(
            {"version": 1, "seats": {
                v[0]: {"id": v[0], "role": v[1],
                       "displayName": f"{v[1]}·{v[0].rsplit('.', 1)[1]}",
                       "bindings": []} for v in SEATS.values()}},
            ensure_ascii=False), encoding="utf-8")
        (data / "quota-live.json").write_text(json.dumps(
            {"fetched_at": "2020-01-01T00:00:00+00:00",
             "providers": [{"provider": "glm", "ok": True}]}), encoding="utf-8")
        (data / "bot-quota-live.json").write_text(json.dumps(
            {"channels": [{"provider": "glm", "channelType": "api_key_shell"}],
             "seats": [{"seatId": v[0], "boundProvider": None, "status": "unbound"}
                       for v in SEATS.values()]}), encoding="utf-8")
        (data / "workers-live.json").write_text('{"workers":[]}', encoding="utf-8")
        (data / "commitments.json").write_text(json.dumps({"commitments": [
            {"id": "T1", "负责席": "工部", "负责通道": "minimax",
             "审查席": "刑部", "审查通道": "glm"}]}, ensure_ascii=False), encoding="utf-8")
        org_before = (data / "organization.json").read_bytes()
        doc = build(seats, skills, data)
        probs = check(doc)
        joined = "\n".join(probs)
        assert doc["summary"] == {"seatCount": 14, "claimedBound": 14, "orgBound": 0,
                                  "onboarded": 0, "verified": 0, "unverified": 14,
                                  "memoryPlaceholder": 14}, doc["summary"]
        # 指纹共用口径：生成时刻不进指纹，手改席位字段指纹即失效
        assert doc["fingerprint"] == bindings_fingerprint(doc)
        assert bindings_fingerprint({**doc, "generatedAt": "2026-01-01"}) \
            == doc["fingerprint"]
        _tampered = json.loads(json.dumps(doc, ensure_ascii=False))
        _tampered["seats"][0]["family"] = "MiniMax"
        assert bindings_fingerprint(_tampered) != doc["fingerprint"]
        assert all(s["family"] == "GLM" and s["channel"] == "glm"
                   and s["verificationStatus"] == "未核实"
                   and s["verifiedAt"] is None and len(s["evidenceSources"]) == 5
                   for s in doc["seats"]), doc["seats"][0]
        for kw in ("空绑定", "不一致", "真测未验", "自报过期", "额度过期",
                   "专业记忆占位", "入账自报不一致"):
            assert kw in joined, f"selftest 缺点名：{kw}\n{joined}"
        # 程序注入后已落席十四席技能闸过（仍 0 上岗：其余三闸无证据）
        by = {s["slug"]: s for s in doc["seats"]}
        for slug in SEAT_SKILLS:
            assert by[slug]["skillLoadState"] == "injected", by[slug]
            assert by[slug]["onboardGates"]["skillLoad"]["ok"]
            assert not by[slug]["onboarded"]
        assert "技能未注入" not in joined, joined
        # 未来重置日不冒充自报日（指南落地5：夜刷新换绑席 claimedAt 曾=重置日）
        _prov, _claim, _ = claim_from_bot(
            "- 持续来源：MiniMax连接\n- 状态：2020-01-02 换绑，"
            "原GLM 2999-01-01 11:08 重置\n")
        assert _prov == "minimax" and _claim == "2020-01-02", (_prov, _claim)
        # guide5 C1 三探针（固定 now=2026-12-20 12:00+08 确定性判定）：
        # 探针1 混格式按真实时刻取晚（字典序 T09 会误胜空格 11:00）；
        # 探针2 同日未来时刻滤除；探针3 UTC Z 串按 UTC 解析不按 +08。
        _now = datetime(2026, 12, 20, 12, 0, tzinfo=LOCAL_TZ)
        _c1 = claim_from_bot(
            "2026-12-20T09:00 核查，2026-12-20 11:00 复核，"
            "2026-12-20 落位", now=_now)[1]
        assert _c1 == "2026-12-20 11:00", _c1
        _c2 = claim_from_bot(
            "2026-12-20 08:00 核查，2026-12-20 15:00 重置",
            now=_now)[1]
        assert _c2 == "2026-12-20 08:00", _c2
        _c3 = claim_from_bot(
            "2026-12-20T05:00:00Z 重置，2026-12-19T20:00:00Z 核查，"
            "2026-12-19 23:00 落位", now=_now)[1]
        assert _c3 == "2026-12-19T20:00:00Z", _c3
        # 偏移串同口径：03:30+00:00=11:30+08 取晚，04:30+00:00 未来滤除
        _c4 = claim_from_bot(
            "2026-12-20T03:30:00+00:00 核查，2026-12-20 11:00 落位，"
            "2026-12-20T04:30:00+00:00 重置", now=_now)[1]
        assert _c4 == "2026-12-20T03:30:00+00:00", _c4
        # 非法日期跳过不冒充自报日
        assert claim_from_bot("2026-13-40 10:00 坏日期",
                              now=_now)[1] is None
        assert "gongbu-1" in table(doc)

        # ---- 四闸证据夹具：造齐判上岗，缺一/伪造/过期/有条件仍候选 ----
        ev = data / "seat-evidence"
        ev.mkdir()
        today = today_local().isoformat()

        def write_evidence(slug, mutate=None):
            s = by[slug]
            files = {
                "trueTestReceipt": f"{slug} 经 glm 通道真回复回执\n",
                "trialTask": f"{slug} 试用活 TRIAL-1 验收\n",
                "xingbuReview": f"{slug} 上岗刑部审回执 结论通过\n",
            }
            entries = {}
            for gate, text in files.items():
                name = f"{slug}-{gate}.md"
                (ev / name).write_text(text, encoding="utf-8")
                entries[gate] = {"path": name, "date": today,
                                 "sha256": hashlib.sha256(
                                     text.encode()).hexdigest()}
            entries["trueTestReceipt"].update(
                provider="glm", result="pass", testerSeat="shangshu")
            entries["trialTask"].update(
                taskId="TRIAL-1", result="accepted", acceptorSeat="menxia",
                skillPaths=SEAT_SKILLS.get(slug) or [])
            entries["xingbuReview"].update(
                reviewerSeat="xingbu" if slug != "xingbu" else "menxia",
                conclusion="通过",
                instructionFingerprint=s["instructionFingerprint"])
            manifest = {"schema": EVIDENCE_SCHEMA, "seat": slug,
                        "orgSeatId": s["orgSeatId"], "provider": "glm",
                        **entries}
            if mutate:
                mutate(manifest)
            (ev / f"{slug}.json").write_text(
                json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

        def seat_of(doc_, slug):
            return next(s for s in doc_["seats"] if s["slug"] == slug)

        write_evidence("gongbu-1")
        write_evidence("muse")  # 十四席全落席后 muse 四闸夹具齐亦判上岗
        doc2 = build(seats, skills, data)
        assert seat_of(doc2, "gongbu-1")["onboarded"], seat_of(doc2, "gongbu-1")
        assert seat_of(doc2, "gongbu-1")["bindingVerified"]
        assert seat_of(doc2, "muse")["onboarded"], seat_of(doc2, "muse")
        assert seat_of(doc2, "muse")["bindingVerified"]
        assert doc2["summary"]["onboarded"] == 2 and not doc2["bindingVerified"]
        # 预检：严格口径审查席未上岗（taizi 无证据夹具）不放行；
        # binding-only 两席真测齐放行
        ok, reasons, _ = precheck(doc2, "gongbu-1", "taizi", "glm", "glm")
        assert not ok and any("候选未上岗" in r for r in reasons), reasons
        ok, reasons, detail = precheck(doc2, "gongbu-1", "muse", "glm", "glm",
                                       binding_only=True)
        assert ok, reasons
        ok, reasons, _ = precheck(doc2, "gongbu-1", "muse", "minimax", "glm",
                                  binding_only=True)
        assert not ok and any("不一致" in r for r in reasons), reasons
        # 同家族拦截（刑部审推进条件3）：合成两席已上岗 doc，
        # 同 minimax 严格口径拦、异家族放、binding-only 不作派活放行不拦家族
        def _seat(slug, prov):
            return {"slug": slug, "role": "x", "claimedProvider": prov,
                    "onboarded": True, "bindingVerified": True,
                    "evidenceProblems": [],
                    "onboardGates": {k: {"ok": True} for k in
                                     ("trueTestReceipt", "skillLoad",
                                      "trialTask", "xingbuReview")}}
        _doc = {"bindingVerified": True, "seats": [
            _seat("gongbu-1", "minimax"), _seat("bingbu-2", "minimax"),
            _seat("gongbu-2", "glm")]}
        ok, reasons, _ = precheck(_doc, "gongbu-1", "bingbu-2",
                                  "minimax", "minimax")
        assert not ok and any("同家族" in r for r in reasons), reasons
        ok, reasons, _ = precheck(_doc, "gongbu-2", "bingbu-2",
                                  "glm", "minimax")
        assert ok, reasons
        ok, reasons, _ = precheck(_doc, "gongbu-1", "bingbu-2",
                                  "minimax", "minimax", binding_only=True)
        assert ok, reasons  # binding-only 明标未验上岗，不作派活放行
        # 只读：build+precheck 不回写 organization、不生成 seat-bindings
        assert (data / "organization.json").read_bytes() == org_before
        assert not (data / "seat-bindings.json").exists()

        cases = [
            ("缺试用闸", lambda m: m.pop("trialTask"), None),
            ("伪造指纹", lambda m: m["trueTestReceipt"].update(
                sha256="0" * 64), "伪造"),
            ("真测过期", lambda m: m["trueTestReceipt"].update(
                date="2020-01-01"), "过期"),
            ("有条件通过", lambda m: m["xingbuReview"].update(
                conclusion="有条件通过"), "非精确"),
            ("通道不一致", lambda m: m.update(provider="minimax"), "不一致"),
            ("旧审指纹失效", lambda m: m["xingbuReview"].update(
                instructionFingerprint="f" * 64), "旧审失效"),
        ]
        for name, mutate, kw in cases:
            write_evidence("gongbu-1", mutate)
            d_ = build(seats, skills, data)
            s_ = seat_of(d_, "gongbu-1")
            assert not s_["onboarded"], (name, s_)
            if kw:
                assert any(kw in p for p in s_["evidenceProblems"]), \
                    (name, s_["evidenceProblems"])
                assert any(kw in p for p in check(d_)), name
        # 名册自动跟随（指南落地12）：generate 成功名册同目录自动生成；
        # 自动开关关时 exit1 明标半更新且旧名册不变。夹具 muse 席原
        # 全 GLM 口径与名册 muse=native 冲突，先改回 Muse 本体并清证据
        (seats / "muse" / "BOT.md").write_text(
            "# x\n- 持续来源：Muse 本体\n- 状态：2020-01-01 落位\n",
            encoding="utf-8")
        for p in ev.iterdir():
            p.unlink()
        gen_args = ["generate", "--seats-dir", str(seats),
                    "--skills-dir", str(skills), "--data-dir", str(data),
                    "--out", str(data / "seat-bindings.json")]
        assert main(gen_args) == 0
        roster_path = data / "agent-roster.json"
        roster_doc = json.loads(roster_path.read_text(encoding="utf-8"))
        truth_doc = json.loads(
            (data / "seat-bindings.json").read_text(encoding="utf-8"))
        assert roster_doc["sources"]["seatBindings"]["fingerprint"] == \
            truth_doc["fingerprint"] and len(roster_doc["agents"]) == 58, \
            roster_doc["sources"]
        roster_before = roster_path.read_bytes()
        os.environ["AGENT_ROSTER_AUTO_REGEN"] = "0"
        try:
            assert main(gen_args) == 1  # 名册未跟上不报成功
        finally:
            os.environ.pop("AGENT_ROSTER_AUTO_REGEN", None)
        assert roster_path.read_bytes() == roster_before
        assert main(gen_args) == 0  # 开关恢复后自动跟上
        # 刑部审必改: 手改名册内容不动指纹字段, generate 跟随
        # 全量对账修复 (skipped 三指纹相等才成立, 不信任自带字段)
        tamper = json.loads(roster_path.read_text(encoding="utf-8"))
        {a["name"]: a for a in tamper["agents"]}["Muse"]["kind"] = "external"
        roster_path.write_text(json.dumps(tamper, ensure_ascii=False),
                               encoding="utf-8")
        assert main(gen_args) == 0
        healed = json.loads(roster_path.read_text(encoding="utf-8"))
        assert {a["name"]: a for a in healed["agents"]}["Muse"]["kind"] \
            == "native", healed["agents"][0]
        print(f"selftest ok：14席/点名{len(probs)}条/已落席十四席技能闸过仍0上岗；"
              "夹具四闸齐判上岗、缺一/伪造/过期/有条件/不一致/旧审失效"
              "六例仍候选；预检严格口径同家族拦/异家族放、"
              "binding-only口径分开且只读；generate名册自动跟随"
              "58条指纹对齐、开关关exit1旧册不变")
    return 0


def regenerate_roster(bindings_path, data_dir, roster_out=None,
                      bindings_doc=None):
    """真相源写后自动重生成名册（指南落地12，唯一入口在 agent_roster）。

    函数内延迟导入避循环（agent_roster import 本模块指纹函数）；
    名册默认与真相源同目录，org 读 <data-dir>/organization.json。
    返回 agent_roster.regenerate 状态 dict（regenerated/skipped/
    failed + ok），导入/调用异常亦转 failed 明标不穿透造绿。
    """
    out = Path(roster_out) if roster_out else \
        Path(bindings_path).parent / "agent-roster.json"
    try:
        import agent_roster
        return agent_roster.regenerate(
            bindings_path, Path(data_dir) / "organization.json",
            agent_roster.DEFAULT_GATE, out,
            bindings_doc=bindings_doc, force=True, auto=True)
    except Exception as e:  # noqa: BLE001 失败明标，上层 exit1
        return {"out": str(out), "status": "failed", "ok": False,
                "error": f"{type(e).__name__}: {e}（旧名册未覆盖）"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="席位绑定真相源与四闸证据校验")
    ap.add_argument("cmd", nargs="?",
                    choices=["generate", "check", "table", "template", "precheck"])
    ap.add_argument("--seats-dir", default=str(DEFAULT_SEATS))
    ap.add_argument("--skills-dir", default=str(DEFAULT_SKILLS))
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--evidence-dir", default=None,
                    help="证据清单目录（缺省 <data-dir>/seat-evidence）")
    ap.add_argument("--out", default=str(DATA / "seat-bindings.json"))
    ap.add_argument("--roster-out", default=None,
                    help="名册自动重生成输出（缺省与真相源同目录 "
                         "agent-roster.json）")
    ap.add_argument("--max-quota-age-hours", type=float, default=26)
    ap.add_argument("--max-claim-age-days", type=float, default=7)
    ap.add_argument("--seat", default=None, help="template 的席位 slug")
    ap.add_argument("--owner-seat", default=None)
    ap.add_argument("--review-seat", default=None)
    ap.add_argument("--owner-channel", default=None)
    ap.add_argument("--review-channel", default=None)
    ap.add_argument("--binding-only", action="store_true",
                    help="预检只验真测绑定，明标未验上岗")
    ap.add_argument("--json", action="store_true", help="precheck 机读输出")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.cmd:
        ap.print_usage(sys.stderr)
        return 2
    if a.cmd == "template":
        if a.seat not in SEATS:
            print(f"template 须 --seat <14席slug>，收到 {a.seat!r}", file=sys.stderr)
            return 2
        print(json.dumps(evidence_template(a.seat), ensure_ascii=False, indent=1))
        return 0
    doc = build(a.seats_dir, a.skills_dir, a.data_dir,
                evidence_dir=a.evidence_dir)
    if a.cmd == "precheck":
        if not all([a.owner_seat, a.review_seat,
                    a.owner_channel, a.review_channel]):
            print("precheck 须 --owner-seat/--review-seat/"
                  "--owner-channel/--review-channel 齐全", file=sys.stderr)
            return 2
        ok, reasons, detail = precheck(
            doc, a.owner_seat, a.review_seat, a.owner_channel,
            a.review_channel, binding_only=a.binding_only)
        if a.json:
            print(json.dumps({"ok": ok, "reasons": reasons, **detail},
                             ensure_ascii=False))
        else:
            scope = "仅验绑定、未验上岗" if a.binding_only else "四闸上岗"
            if ok:
                print(f"预检放行（{scope}，只读校验，未回写 organization）")
            else:
                for r in reasons:
                    print(f"[预检不放行] {r}")
                print(f"预检不放行（{scope}口径，只读校验，未回写 "
                      "organization，自报未验不升级）")
        return 0 if ok else 1
    if a.cmd == "generate":
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, out)  # 原子替换，读者不读半截
        print(f"已生成 {out} 指纹 {doc['fingerprint'][:16]}… 汇总 {doc['summary']}")
        roster = regenerate_roster(out, a.data_dir,
                                   roster_out=a.roster_out, bindings_doc=doc)
        print(f"名册自动重生成：{roster['status']} {roster['out']}"
              f"（{roster.get('reason') or roster.get('error')}）")
        if not roster["ok"]:
            print("✗ 真相源已写、名册未跟上（半更新明标不报成功）；"
                  "修因后重跑 generate 或等 bot_quota 保鲜下轮自动修复",
                  file=sys.stderr)
            return 1
        return 0
    if a.cmd == "table":
        print(table(doc))
        return 0
    probs = check(doc, a.max_quota_age_hours, a.max_claim_age_days)
    for p in probs:
        print(f"[点名] {p}")
    print(f"check：{len(probs)} 条问题；汇总 {doc['summary']}；"
          f"bindingVerified={doc['bindingVerified']}")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
