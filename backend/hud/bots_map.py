#!/usr/bin/env python3
"""bots_map.py — 常驻席位 ↔ BOT 档案目录 ↔ 会话 cwd 的共用映射 (2026-12-17 工部).

机制借鉴 scherff 的"席位/账号身份可解析"思路, 不搬代码不引依赖: 它按账号目录
切登录态, 我们按 ~/workspace/bots/<id>/ 的 BOT.md 头一行 "# <席位名>（职能）"
解析席位名, 会话按 cwd 前缀归属到席位 (落不到明标 None, 不硬猜)。

2026-12-17 追加: 通道类型台账 CHANNEL_LEDGER — 每条通道标类型 (API密钥壳/账号
订阅)、真测状态、操作入口 (去哪登录/填key/换钥匙), 供 bot_quota 输出进
bot-quota-live.json channels 节, switch_hint 结论同步引用。

消费方:
- collector.py: 实时溢出侦听命中时给告警卡附上"该席位已换到X/需换道"提示;
- rollover.py: 交接迁移按席位定位目标 BOT 档案 (MEMORY.md + handoffs/);
- bot_quota.py: 通道台账 + 本轮 quota 真读 → bot-quota-live.json channels 节。
只读, 不写任何档案; 目录或 BOT.md 缺失返回空映射, 由调用方降级处理。
环境变量 CONSOLE_BOTS_DIR 覆核目录 (测试沙箱用)。
"""
import os
import re
from pathlib import Path

BOTS_DIR = Path(os.environ.get("CONSOLE_BOTS_DIR", str(Path.home() / "workspace" / "bots")))
_HEAD = re.compile(r"^#\s*([^\s（(]+)")

# ---------- 通道类型台账 (2026-12-17 工部) ----------
# 工程控制台每条通道必须答得上三件事: 什么类型、现在什么状态、要动的时候去哪动。
# 类型两分:
# - api_key_shell = API密钥壳: 安全入口填长期 key 即用 (GLM/Kimi/MiniMax 这类连接器);
# - account_subscription = 账号订阅: 需登录账号/订阅生效, 单填 key 不解决登录态
#   (Claude Code/Gemini CLI/Qoder CN/Codex/agy反重力/OpenCode 订阅这类)。
# 状态六分: usable 真测可用 / not_logged_in 没登录 / key_expired 密钥失效 /
# no_quota 无额度 / pending_registration 待注册 / unchecked 未核验 (没真测不编)。
# 各行 status/verifiedAt 记最近一次真测口径 (2026-12-17 用户实测 + hud/quota.json
# 12:47 真读); bot_quota.py 每轮用 quota.json 刷自动读取到的通道, 额度接口没接上
# ≠ 通道不可用 (opencode 教训), 台账不因此降级。改状态必须带真测依据与日期。
CHANNEL_TYPE_LABELS = {
    "api_key_shell": "API密钥壳",
    "account_subscription": "账号订阅",
}
CHANNEL_TYPE_NOTES = {
    "api_key_shell": "填key即用：安全入口填长期API key就能跑；密钥失效去发key的控制台重发再覆盖",
    "account_subscription": "需登录账号：订阅/账号生效才能跑；填key不能替代登录，状态跟着账号走",
}
CHANNEL_STATUS_LABELS = {
    "usable": "真测可用",
    "not_logged_in": "没登录",
    "key_expired": "密钥失效",
    "no_quota": "无额度",
    "pending_registration": "待注册",
    "unchecked": "未核验",
}

CHANNEL_LEDGER = [
    {
        "provider": "glm", "label": "GLM API",
        "channelType": "api_key_shell", "connector": "custom.zai-glm",
        "status": "usable", "verifiedAt": "2026-12-17",
        "action": {
            "login": "—（密钥壳，无需客户端登录）",
            "fillKey": "bigmodel.cn（或 z.ai）登录后 → API Keys → 新建/复制 key → 安全入口注册 custom.zai-glm",
            "rotateKey": "报401/读取失败即换钥匙：同处重发 key，覆盖 custom.zai-glm 后重跑 quota.py 自动真读",
        },
        "note": "2026-12-17 真读周剩56%（quota.json 12:47）",
    },
    {
        "provider": "minimax", "label": "MiniMax Code",
        "channelType": "api_key_shell", "connector": "custom.minimax",
        "status": "usable", "verifiedAt": "2026-12-17",
        "action": {
            "login": "—（密钥壳，无需客户端登录）",
            "fillKey": "platform.minimaxi.com 登录 → Coding Plan API key → 安全入口注册 custom.minimax",
            "rotateKey": "key 失效在同人后台重发覆盖；周额度耗尽等周一重置或升级套餐，备用来源需核对",
        },
        "note": "2026-12-17 真读周剩2%（低于一成，席位侧已自动替换）",
    },
    {
        "provider": "kimi", "label": "Kimi Code",
        "channelType": "api_key_shell", "connector": "custom.kimi",
        "status": "pending_registration", "verifiedAt": "2026-12-17",
        "action": {
            "login": "—（密钥壳；Today 订阅是另一条线，额度只能 Today 网页/App 人工看）",
            "fillKey": "kimi.com/code/console 创建 sk-kimi- 开头的 Kimi Code key → 安全入口注册 custom.kimi",
            "rotateKey": "key 失效同处重发覆盖；若已无 Kimi Code 套餐，撤该行改人工口径",
        },
        "note": "2026-12-17 quota 真读未注册（pending_registration）",
    },
    {
        "provider": "opencode-go", "label": "OpenCode 订阅",
        "channelType": "account_subscription", "connector": "custom.opencode-go",
        "status": "usable", "verifiedAt": "2026-12-17",
        "action": {
            "login": "opencode.ai 登录 ChatGPT/OpenCode 账号确认订阅生效",
            "fillKey": "opencode.ai → Account → Personal API keys 创建（Go 订阅同一把 key）→ 安全入口注册 custom.opencode-go 后 quota 自动读",
            "rotateKey": "key 泄露/失效在 Account → Personal API keys 重建并覆盖 custom.opencode-go",
        },
        "note": "2026-12-17 真测可用（本会话即在 opencode-go 跑通）；额度接口未注册读不到百分比，属通道可用≠额度已接线",
    },
    {
        "provider": "deepseek-flash", "label": "DeepSeek Flash中转",
        "channelType": "api_key_shell", "connector": "custom.openai-next",
        "status": "usable", "verifiedAt": "2026-12-20",
        "action": {
            "login": "—（中转密钥壳，无需客户端登录）",
            "fillKey": "中转后台取 key → 安全入口注册 custom.openai-next",
            "rotateKey": "报401/限流即停派报警，在中转后台重发 key 覆盖 custom.openai-next 后换绑复测",
        },
        "note": "2026-12-20 五席真测通过（deepseek-v4.1-flash）；中转无余量接口，余量未知明标，失败熔断+逐次记usage",
    },
    {
        "provider": "gemini-relay", "label": "Gemini中转",
        "channelType": "api_key_shell", "connector": "custom.openai-next",
        "status": "usable", "verifiedAt": "2026-12-20",
        "action": {
            "login": "—（中转密钥壳，无需客户端登录；非Gemini CLI账号）",
            "fillKey": "中转后台取 key → 安全入口注册 custom.openai-next",
            "rotateKey": "报401/限流即停派报警，在中转后台重发 key 覆盖 custom.openai-next 后换绑复测",
        },
        "note": "2026-12-20 三席真测通过（gemini-4-hydrogen）；中转无余量接口，余量未知明标，失败熔断+逐次记usage",
    },
    {
        "provider": "qoder-cn", "label": "Qoder CN",
        "channelType": "account_subscription", "connector": "custom.qoder-cn",
        "status": "pending_registration", "verifiedAt": "2026-12-17",
        "action": {
            "login": "qoder.com.cn 登录 CN 区账号（订阅需在该账号生效）",
            "fillKey": "登录后 设置 → 个人访问令牌 → 创建 pt- 令牌 → 安全入口注册 custom.qoder-cn（两区 PAT 不通用）",
            "rotateKey": "真测 403：凭证未注册或已失效，authd 拒绝代理取用；去同处重发 PAT 覆盖 custom.qoder-cn 后重跑",
        },
        "note": "2026-12-17 真测 403（quota 读不通：PAT 未注册/失效），通道额度状况以 IDE 内为准，待注册后自动真读",
    },
    {
        "provider": "qoder", "label": "Qoder 国际版",
        "channelType": "account_subscription", "connector": "custom.qoder",
        "status": "pending_registration", "verifiedAt": "2026-12-17",
        "action": {
            "login": "qoder.com 登录国际区账号",
            "fillKey": "Settings → Personal Access Tokens → Create token（pt-）→ 安全入口注册 custom.qoder",
            "rotateKey": "令牌失效同处重发覆盖 custom.qoder",
        },
        "note": "2026-12-17 quota 真读未注册（pending_registration）",
    },
    {
        "provider": "zcode", "label": "ZCode",
        "channelType": "account_subscription", "connector": "custom.zcode",
        "status": "pending_registration", "verifiedAt": "2026-12-17",
        "action": {
            "login": "ZCode 客户端登录 z.ai 账号（只有登录 JWT，无长期钥匙）",
            "fillKey": "暂无可填：官方没出可复制长期 token，不解密本机登录态就拿不到凭证（不硬解）",
            "rotateKey": "等官方出长期 token 再注册 custom.zcode；专属余额先 ZCode 客户端/网页人工看",
        },
        "note": "同账号 GLM Coding Plan 额度已由 glm 行真读",
    },
    {
        "provider": "claude-code", "label": "Claude Code",
        "channelType": "account_subscription", "connector": None,
        "status": "not_logged_in", "verifiedAt": "2026-12-17",
        "action": {
            "login": "跑 claude → /login 按提示登录 Anthropic 账号（订阅路），登录态一掉就重登",
            "fillKey": "API 路用长期 key 时：安全入口注册 custom.claude-code，填好即用",
            "rotateKey": "中转/密钥失效在签发处（官方 console 或中转后台）重发覆盖，不解密本机登录态",
        },
        "note": "2026-12-17 真测：没登录",
    },
    {
        "provider": "gemini-cli", "label": "Gemini CLI",
        "channelType": "account_subscription", "connector": None,
        "status": "key_expired", "verifiedAt": "2026-12-17",
        "action": {
            "login": "跑 gemini → /auth 重新走 Google 账号 OAuth（订阅随账号）",
            "fillKey": "或 aistudio.google.com → API keys 新建 key → 安全入口注册 custom.gemini-cli",
            "rotateKey": "2026-12-17 真测密钥失效：同处重发 key 或重走 /auth 覆盖旧凭证",
        },
        "note": "2026-12-17 真测：密钥失效",
    },
    {
        "provider": "codex", "label": "Codex CLI",
        "channelType": "account_subscription", "connector": None,
        "status": "no_quota", "verifiedAt": "2026-12-17",
        "action": {
            "login": "codex login 确认登的是有订阅的 ChatGPT 账号",
            "fillKey": "—（账号订阅通道，填 key 不适用；API 计费是另一条线）",
            "rotateKey": "无额度不是换钥匙问题：chatgpt.com 设置→用量查窗口重置时间，等重置/升级套餐/换账号，或按 bot_quota 换绑到 glm 等通道",
        },
        "note": "2026-12-17 真测：无额度",
    },
    {
        "provider": "antigravity", "label": "反重力（agy）",
        "channelType": "account_subscription", "connector": None,
        "status": "unchecked", "verifiedAt": "2026-12-17",
        "action": {
            "login": "agy 客户端用 Google 账号登录（订阅随账号，无长期 key）",
            "fillKey": "—（无填 key 入口）",
            "rotateKey": "—；先真测登录态与额度，再把结论回写本台账，不编状态",
        },
        "note": "2026-12-17 未列入本轮真测，状态未核验",
    },
]


def channel_index():
    """provider -> 台账行；quota.py 的 provider 名与席位候选名同口径。"""
    return {c["provider"]: c for c in CHANNEL_LEDGER}


def channel_note(provider, field=None):
    """取该通道的类型说法/操作入口；通道不在台账返回 None（不编）。"""
    c = channel_index().get(provider)
    if not c:
        return None
    if field is None:
        return c
    if field == "typeLabel":
        return CHANNEL_TYPE_LABELS.get(c["channelType"])
    return c["action"].get(field)



def load_seat_map(bots_dir=None):
    """{席位名: 档案目录Path}; BOT.md 缺失/无标题头的目录跳过, 不编席位。"""
    root = Path(bots_dir or os.environ.get("CONSOLE_BOTS_DIR", str(BOTS_DIR)))
    out = {}
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        bot_md = d / "BOT.md"
        if not bot_md.is_file():
            continue
        try:
            first = bot_md.read_text(encoding="utf-8", errors="ignore").lstrip().splitlines()[0]
        except (OSError, IndexError):
            continue
        m = _HEAD.match(first)
        if m:
            out.setdefault(m.group(1), d)
    return out


def seat_for_cwd(cwd, seat_map=None):
    """会话 cwd 落在哪个席位档案目录下 (含子目录); 认不出返回 None。"""
    if not cwd:
        return None, None
    try:
        target = Path(cwd).expanduser().resolve()
    except OSError:
        return None, None
    seat_map = seat_map if seat_map is not None else load_seat_map()
    best_seat, best_dir, best_len = None, None, -1
    for seat, d in seat_map.items():
        try:
            rd = d.resolve()
        except OSError:
            continue
        if target == rd or (str(target) + os.sep).startswith(str(rd) + os.sep):
            if len(str(rd)) > best_len:  # 嵌套目录取最深归属
                best_seat, best_dir, best_len = seat, d, len(str(rd))
    return best_seat, best_dir


def switch_hint(botquota, seat):
    """从 bot-quota-live.json 给该席位的换通道结论; 数据缺失/stale 如实说明。
    只引用不重判 (与 collector 对 bot-quota 的口径一致)。
    2026-12-17 通道台账: 结论落到具体通道时, text 追一句类型, dict 附 channelType/
    channelStatus/action (去哪登录/填key/换钥匙), 消费方不用二次查表。"""
    if not isinstance(botquota, dict):
        return _hint("席位额度数据不可用，需人工核实备用通道", None)
    if botquota.get("stale"):
        return _hint("额度数据陈旧未核实，先刷新再定换道（不拿陈旧数据出结论）", None)
    row = next((s for s in botquota.get("seats") or [] if s.get("seat") == seat), None)
    if not row:
        return _hint("该席位不在 BOT 席位额度表内，换道需人工定夺", None)
    status = row.get("status")
    if status == "fallback_candidate":
        candidate = row.get("recommendedProvider")
        return _hint(f"备用候选 {candidate or '未知'}，尚未证明换绑或迁移", candidate, candidate)
    if status == "auto_replaced" and botquota.get("bindingVerified") is not True:
        candidate = row.get("boundProvider")
        return _hint(f"历史记录提及 {candidate or '未知'}，实际换绑尚未核实", None, candidate)
    if status == "auto_replaced" and botquota.get("bindingVerified") is True:
        # 夜刷新修复: 投影不自作主张换绑, 旧 auto_replaced 状态不作
        # 已换绑证据; 现绑以 currentProvider/truthChannel 为准。
        current = row.get("currentProvider") or row.get("truthChannel")
        return _hint(f"旧投影 auto_replaced 不认作换绑；现绑 {current or '未知'}，"
                     "换绑走正规程序", None, current)
    if status in ("low_no_fallback", "provider_missing", "read_failed", "pending_registration"):
        return _hint(f"席位状态 {status}，无已核实备用通道，需用户定夺", None)
    if status == "ok":
        return _hint(f"席位绑定 {row.get('boundProvider')} 本轮仍核实有额度；"
                     "会话却报额度耗尽，属额度读不到≠没额度的分歧，人工复核该通道",
                     None, row.get("boundProvider"))
    return _hint(f"席位状态 {status}，换道结论见 bot-quota-live.json", None)


def _hint(text, to, provider=None):
    """换道提示统一形状: text/to 原键不动 (collector 消费方兼容),
    涉及具体通道再挂台账字段。"""
    out = {"text": text, "to": to}
    c = channel_index().get(provider) if provider else None
    if c:
        tl = CHANNEL_TYPE_LABELS.get(c["channelType"], c["channelType"])
        sl = "未核验"
        out["text"] = f"{text}（通道类型：{tl}，台账状态：{sl}）"
        out["channelType"] = c["channelType"]
        out["channelTypeLabel"] = tl
        out["channelStatus"] = "unchecked"
        out["channelStatusLabel"] = sl
        out["action"] = dict(c["action"])
    return out


if __name__ == "__main__":
    import json
    sm = load_seat_map()
    print(json.dumps({k: str(v) for k, v in sm.items()}, ensure_ascii=False, indent=1))
    print(json.dumps(
        {"channelTypeLabels": CHANNEL_TYPE_LABELS,
         "channelStatusLabels": CHANNEL_STATUS_LABELS,
         "channels": CHANNEL_LEDGER}, ensure_ascii=False, indent=1))
