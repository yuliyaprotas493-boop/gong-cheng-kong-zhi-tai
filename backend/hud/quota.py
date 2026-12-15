#!/usr/bin/env python3
"""额度自动读取 — 移植自 jazzenchen/agent-hud-open (Apache-2.0) 的接口与解析思路。
只读额度接口，不发模型消息、不烧额度。密钥只走 Muse 连接器代理（surrogate），
脚本不接触、不解密、不打印、不落盘任何明文密钥或本机登录态 token。
未注册连接器的厂家返回 ok=false + blocked/needs，用户在安全通道注册后重跑即自动读。
输出 quota.json 供工程控制台费用页读取。"""
import json, sys, urllib.request, urllib.error, datetime, pathlib
# 连接器代理模块路径由环境变量指定; 没有它时各厂家如实返回 blocked, 不假装读到。
import os
sys.path.insert(0, os.environ.get("CONNECTOR_PROXY_BIN", "/opt/example-connector/bin"))
try:
    from dynamic_credentials import add_surrogate_to_request, read_json_response
except Exception as _proxy_err:  # 未装连接器代理
    _PROXY_ERR = str(_proxy_err)
    def add_surrogate_to_request(req, connector, allowed_hosts=None):
        raise RuntimeError(f"connector proxy unavailable: {_PROXY_ERR}")
    def read_json_response(r):
        return json.loads(r.read().decode("utf-8", "replace"))

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): raise RuntimeError("redirect refused")

def get(url, connector, hosts):
    """经连接器代理 GET；连接器未注册时抛 DynamicCredentialError（不含密钥）。"""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    add_surrogate_to_request(req, connector, allowed_hosts=hosts)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=20) as r:
            return r.status, read_json_response(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:500]
    except Exception as e:
        return None, str(e)[:300]

def via_connector(provider, connector, url, hosts, parse, blocked, needs):
    try:
        st, body = get(url, connector, hosts)
    except Exception as e:  # 连接器未注册/无 surrogate
        return {"provider": provider, "ok": False, "endpoint": url, "connector": connector,
                "blocked": blocked, "needs": needs, "probe": str(e)[:160]}
    if st == 200 and isinstance(body, dict):
        try:
            return {"provider": provider, "ok": True, "endpoint": url, "lanes": parse(body)}
        except Exception as e:
            return {"provider": provider, "ok": False, "endpoint": url,
                    "status": st, "error": f"parse: {e}"[:200], "raw_keys": sorted(body.keys())}
    return {"provider": provider, "ok": False, "endpoint": url, "connector": connector,
            "status": st, "error": str(body)[:200], "blocked": blocked, "needs": needs}

def minimax():
    for url in ["https://api.minimax.cn/v1/api/openplatform/coding_plan/remains",
                "https://api.minimax.io/v1/api/openplatform/coding_plan/remains"]:
        try:
            st, body = get(url, "custom.minimax", ["api.minimax.io", "api.minimax.cn"])
        except Exception as e:
            return {"provider": "minimax", "ok": False, "endpoint": url,
                    "connector": "custom.minimax", "blocked": str(e)[:200],
                    "needs": "在安全通道注册连接器 custom.minimax 后重跑"}
        if st == 200 and isinstance(body, dict):
            remains = (body.get("data") or body).get("model_remains") or []
            lanes = [{"model": m.get("model_name"),
                      "remain_5h_pct": m.get("current_interval_remaining_percent"),
                      "remain_week_pct": m.get("current_weekly_remaining_percent")} for m in remains]
            return {"provider": "minimax", "ok": True, "endpoint": url, "lanes": lanes}
        last = {"provider": "minimax", "ok": False, "endpoint": url, "status": st, "error": str(body)[:200]}
    return last

def glm():
    try:
        st, body = get("https://api.z.ai/api/monitor/usage/quota/limit", "custom.zai-glm", ["api.z.ai", "open.bigmodel.cn"])
    except Exception as e:
        return {"provider": "glm", "ok": False, "connector": "custom.zai-glm",
                "blocked": str(e)[:200], "needs": "在安全通道注册连接器 custom.zai-glm 后重跑"}
    if st == 200 and isinstance(body, dict):
        return {"provider": "glm", "ok": True, "raw": body}
    return {"provider": "glm", "ok": False, "status": st, "error": str(body)[:200]}

# ---- 以下四家：接口/解析按 HUD 源码备好，凭证只等安全通道注册连接器 ----
# 本机登录态只查存在/格式，不读值。

def _opencode_parse(body):
    usage = body["usage"]
    return [{"window": k, "used_pct": (usage.get(k) or {}).get("percent"),
             "resets_at": (usage.get(k) or {}).get("resetsAt")}
            for k in ("rolling", "weekly", "monthly") if usage.get(k)]

def opencode_go():
    return via_connector(
        "opencode-go", "custom.opencode-go",
        "https://opencode.ai/zen/go/v1/usage", ["opencode.ai"], _opencode_parse,
        "本机 opencode 已登录，但凭证在 opencode.db/config 明文里，"
        "按不碰明文规则不提取；无连接器代理。另：本机 IP 无凭证探该接口被 Cloudflare 1010 拦，带凭证是否通未验。",
        "用户在安全通道把 OpenCode Go/Zen API key 注册成连接器 custom.opencode-go（host opencode.ai），重跑本脚本自动读；"
        "若仍被 Cloudflare 拦，需家用 IP 出口或改走 opencode 官方网页看。")

def _qoder_parse(body):
    root = body.get("result") or body.get("data") or body
    usage = root.get("qoderUsage") or root.get("qoder_usage") or root
    return [{"window": "credits", "raw": usage}]

def qoder():
    return via_connector(
        "qoder", "custom.qoder",
        "https://openapi.qoder.sh/sash/api/v2/me/usage", ["openapi.qoder.sh"], _qoder_parse,
        "本机 qodercli 已登录（status 显示账号），但 ~/.qoder/.auth/user 是密文，CLI 无额度命令（status 只给账号）；"
        "解密取 token 属提取明文，不做。接口无凭证探活 401 TOKEN_INVALID，接口活着。",
        "用户在安全通道把 Qoder 个人访问 token（若账号有）注册成连接器 custom.qoder（host openapi.qoder.sh）；"
        "没有长期 token 的话，只能授权脚本内存解密本机登录态（HUD 的做法，不落盘不打印），或网页 qoder.com/account/usage 人工看。")

def qoder_cn():
    return via_connector(
        "qoder-cn", "custom.qoder-cn",
        "https://openapi.qoder.com.cn/sash/api/v2/me/usage", ["openapi.qoder.com.cn"], _qoder_parse,
        "本机 qoderclicn 已登录，$QODERCN_CONFIG_DIR/.auth/user 同为密文，CLI 无额度命令；"
        "接口无凭证探活 401 TOKEN_INVALID，接口活着。",
        "同 qoder：安全通道注册 custom.qoder-cn（host openapi.qoder.com.cn），或授权内存解密登录态，或 qoder.com.cn/account/usage 人工看。")

def _zcode_parse(body):
    data = body.get("data") or body
    lanes = [{"window": b.get("name") or b.get("cycle_type"),
              "total": b.get("total_units") or b.get("total_balance") or b.get("total"),
              "used": b.get("used_units") or b.get("used_balance") or b.get("used"),
              "remaining": b.get("remaining_units") or b.get("available_units") or b.get("remaining_balance"),
              "period_end": b.get("period_end") or b.get("expires_at") or b.get("next_reset_time")}
             for b in (data.get("balances") or [])]
    return lanes

def zcode():
    return via_connector(
        "zcode", "custom.zcode",
        "https://zcode.z.ai/api/v1/zcode-plan/billing/balance?app_version=3.17.2",
        ["zcode.z.ai"], _zcode_parse,
        "本机 zcode 已登录，但 ~/.zcode/v2/credentials.json 全部值 enc:v2 AES-256-GCM 加密，"
        "zcode CLI 无额度命令（doctor 只报版本）；解密 JWT 属提取明文，不做。接口无凭证探活 401，接口活着。"
        "注：同账号 GLM coding plan 额度已由 glm 一行真读，ZCode balance 是同一套餐的另一视图（未证完全等价）。",
        "用户二选一：安全通道注册 custom.zcode（host zcode.z.ai，存可长期用的 token，登录 JWT 会过期需常换）；"
        "或授权脚本按 HUD 方式内存解密本机登录态只调 balance 接口（不落盘不打印）。")

def _kimi_parse(body):
    usages = body.get("usages") or {}
    lanes = [{"window": k, "used_ratio": (usages.get(k) or {}).get("used_ratio"),
              "resets_at": (usages.get(k) or {}).get("reset_time")}
             for k in ("limit_5h", "limit_7d", "limit_month_total") if usages.get(k)]
    if lanes:
        return lanes
    return [{"window": "raw", "raw_keys": sorted(body.keys())}]

def kimi():
    return via_connector(
        "kimi", "custom.kimi",
        "https://api.kimi.com/coding/v1/usages", ["api.kimi.com", "api.kimi.ai"], _kimi_parse,
        "本机无 Kimi Code 登录态（~/.kimi-code、~/.kimi 均不存在，无 KIMI_* 环境变量）；"
        "接口无凭证探活 401 Invalid Authentication（api.kimi.com 与 .ai 均活，后者需浏览器 UA）。",
        "用户若有 Kimi Code 套餐：在安全通道把 Kimi Code API key 注册成连接器 custom.kimi（host api.kimi.com），重跑自动读；"
        "没有 Kimi Code 套餐时此行无数据属正常。")

if __name__ == "__main__":
    providers = [minimax(), glm(), opencode_go(), qoder(), qoder_cn(), zcode(), kimi()]
    out = {"fetched_at": datetime.datetime.now().astimezone().isoformat(),
           "source": "agent-hud-open 接口移植 (Apache-2.0, jazzenchen)",
           "providers": providers,
           "pending": {p["provider"]: p.get("needs", "") for p in providers if not p["ok"]}}
    p = pathlib.Path(__file__).with_name("quota.json")
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out, ensure_ascii=False)[:3000])
