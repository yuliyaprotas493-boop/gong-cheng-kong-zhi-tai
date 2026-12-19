#!/usr/bin/env python3
"""费用金额口径层 (2026-12-15 用户令补齐): 配置驱动,估算明标,待填不编。

口径见 cost_config.json (可改,带生效日期):
  subscription  月费摊销到 token: amount=monthlyFee*tokens/allocationPeriodTokens
                (allocationPeriodTokens 未填=账本期该渠道 token,即整月费摊账本期)
  metered       按量实价分型: sum(typeTokens*ratesPer1M/1e6); 缺实价=null 待填
  credits       amount=credits*monthlyFee/monthlyCreditsAllowance; 缺=null 待填
  free          0 (真数)
数据源: cost-ledger.jsonl countInTotals 行 (token 真账) +
        sessions-live.json tokens.credits (qoder-cn 真数,token 被 provider 置 0)。
牌价估算 (price_map.json) 只作 listPriceEstimateUsd 参考列,绝不冒充实付。
对账: 金额层 token 合计 vs 账本 counted 合计 diff 应为 0;未匹配渠道单列。
用法: cost_amount.py [--config PATH]  # 打印 amountAccount JSON

判定单源为 Rust ``console-core cost-amount-check --stdin``
(backend/core-rust/src/cost_amount.rs, 加速Rust18-A):
_matches/channel_for 渠道匹配、_list_price_estimate 牌价
估算、每渠道金额/status/missing/perTokenRate/isEstimate/
unknown 判定都在 Rust。Python 薄壳只提取事实并保 oracle
访问/短路顺序: agent/model/pattern/id/label/currency/
status 原文不入 stdin (匹配只送真值与成员/子串布尔,
status 只送类别码原文按码还原, model 只送排序名次),
金额/费率/token 数值保类型编码入 stdin, 正文/密钥不入,
env 仅 PATH。原判定留 *_python 作 oracle/回滚 (显式
COST_AMOUNT_RUST_CHECK=0 纯 Python 降级非等价明标, 只许
限时应急, 恢复后立即切回, 先 cargo build --release)。
fail-closed: 二进制缺失/超时/畸形/假 verdict 护栏拒绝时
匹配 False/无渠道、牌价 usd=null、金额 null+unknown 明标
并记 LAST_RUST_ERROR, 不编金额不造绿。假 verdict 护栏:
verdict 须与全部事实 expected 严格相等 (浮点按 bits 比,
guard 只拒不放行); 语义级假 verdict 属二进制信任边界,
不宣称全拦。summary 内行匹配/渠道金额批量一次 spawn,
不逐行 spawn。未迁明标: 账本/配置/sessions/price_map IO
与聚合、totals 按币种合计与对账组装留 Python。编码残余:
int 超 i128/运算溢出 i128 护栏拒绝收敛 fail-closed 不出
错误金额; dict 子类 .get 副作用、自定义 __eq__/__bool__/
__str__、generator 渠道表全量提取等非 JSON 配置域残余同
既有判定核。全量矩阵 scripts/matrix-cost-amount.py
(CI 跑 --quick)。
"""
import argparse, json, os, struct, subprocess, sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cost_ledger  # noqa: E402

TOKEN_KEYS = ("input", "output", "cacheRead", "cacheWrite", "reasoning", "total")
_PRICE_TOKEN_KEYS = ("input", "output", "cacheRead", "cacheWrite")
_PRICE_KEYS = ("inputPer1M", "outputPer1M", "cacheReadPer1M", "cacheWritePer1M")
_LIST_PRICE_NOTE = "price_map.json 牌价骨架估算,待核对;不是实付,不进金额合计"
_FAIL_CLOSED_STATUS = "判定不可用(cost-amount-check fail-closed,金额未知不编)"


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_config(path=None):
    p = Path(path) if path else HERE / "cost_config.json"
    return json.loads(p.read_text(encoding="utf-8")), p


# ---- oracle 原判定 (回滚/矩阵对账, 不作生产判定) ----
def _matches_python(ch, agent, model):
    m = ch.get("match") or {}
    agents = m.get("agents")
    if agents and agent not in agents:
        return False
    pats = m.get("modelContainsAny")
    if pats and not any(p.lower() in str(model or "").lower() for p in pats):
        return False
    return bool(agents or pats)


def channel_for_python(channels, agent, model):
    for ch in channels:  # 配置顺序即优先级 (free 在 opencode-go 前)
        if _matches_python(ch, agent, model):
            return ch
    return None


def _list_price_estimate_python(rows_tokens_by_model, price_map):
    """price_map 牌价估算 (参考列)。无价模型跳过并计数,不编。"""
    models = (price_map or {}).get("models") or {}
    total, priced, unpriced = 0.0, 0, []
    for model, t in rows_tokens_by_model.items():
        rate = models.get(model)
        if not rate:
            unpriced.append(model)
            continue
        priced += 1
        total += (t["input"] * (rate.get("inputPer1M") or 0)
                  + t["output"] * (rate.get("outputPer1M") or 0)
                  + t["cacheRead"] * (rate.get("cacheReadPer1M") or 0)
                  + t["cacheWrite"] * (rate.get("cacheWritePer1M") or 0)) / 1e6
    return {"usd": round(total, 6) if priced else None,
            "pricedModels": priced, "unpricedModels": sorted(unpriced),
            "note": _LIST_PRICE_NOTE}


def _channel_amount_python(ch, tokens, rows, credits, credits_sessions):
    """每渠道金额判定 oracle: amount/status/missing/perTokenRate/
    isEstimate/unknown。summary 聚合组装留 Python。"""
    bt = ch.get("billingType")
    amount, status, missing = None, ch.get("status"), []
    per_token_rate = None
    if bt == "free":
        amount, status = 0.0, "免费(真数)"
    elif bt == "metered":
        rates = ch.get("ratesPer1M") or {}
        missing = [k for k in TOKEN_KEYS[:-1]
                   if tokens[k] > 0 and rates.get(k) is None]
        if not missing and rows:
            amount = round(sum(tokens[k] * rates[k]
                               for k in TOKEN_KEYS[:-1]) / 1e6, 6)
            status = "按量实价计算(估算,账单为准)"
        elif rows:
            status = f"待填实价:{','.join(missing)}"
    elif bt == "subscription":
        fee = ch.get("monthlyFee")
        if fee is None:
            if rows:
                status = "待填实付月费"
                missing = ["monthlyFee"]
        elif tokens["total"] > 0:
            denom = ch.get("allocationPeriodTokens") or tokens["total"]
            per_token_rate = fee / denom
            amount = round(fee * tokens["total"] / denom, 6)
            status = ("月费摊销(账本期=摊销期,整月费摊账本期用量)"
                      if not ch.get("allocationPeriodTokens")
                      else "月费摊销(按配置摊销期token)")
        else:
            status = "本期无用量行"
    elif bt == "credits":
        fee, allow = ch.get("monthlyFee"), ch.get("monthlyCreditsAllowance")
        if fee is None or allow is None:
            if credits_sessions or rows:
                status = "待填月费/月credits额度"
                missing = [k for k, v in (("monthlyFee", fee),
                           ("monthlyCreditsAllowance", allow)) if v is None]
        else:
            amount = round(credits * fee / allow, 6)
            status = "credits折算(估算,账单为准)"
    return {"amount": amount, "status": status, "missing": missing,
            "perTokenRate": per_token_rate, "isEstimate": bt != "free",
            "unknown": amount is None and bool(rows or credits_sessions)}


# ---- Rust 单判定薄壳 (加速Rust18-A) ----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env (免重启); =0 时纯 Python 降级非等价明标。"""
    return os.environ.get("COST_AMOUNT_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _judge_many(cases, expecteds):
    """批量 spawn Rust 判定; 故障/假 verdict 抛 _RustUnavailable
    (调用方收敛 fail-closed)。expecteds 与 cases 等长, verdict
    须与全部事实 expected 严格相等 (None expected 恒拒)。"""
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
            [str(binp), "cost-amount-check", "--stdin"],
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
    """expected 计算失败 (如超大 int) 时恒拒收敛 fail-closed。"""
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - 护栏恒拒不放行
        return None


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _bits(x):
    if x != x:  # NaN 归一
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
    """保类型数值编码: int 串/float repr/bool/other 类型名。"""
    if isinstance(v, bool):
        return {"t": "bool", "v": v}
    if isinstance(v, int):
        return {"t": "int", "v": _int_repr(v)}
    if isinstance(v, float):
        return {"t": "float", "v": repr(v)}
    return {"t": "other", "v": type(v).__name__}


# expected 侧数值模拟 (与 Rust Val 同语义, 只作护栏只拒不放行)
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
    # int/int 真除法正确舍入; 大 int 转 float 溢出与 oracle 同抛
    try:
        return ("float", a[1] / b[1])
    except OverflowError as exc:
        raise _ExcVerdict("OverflowError", str(exc)) from None


def _exc_canon(exc):
    return _canon({"exc": [exc.type_name, exc.message]})


_EXC_TYPES = {"KeyError": KeyError, "TypeError": TypeError,
              "AttributeError": AttributeError,
              "ZeroDivisionError": ZeroDivisionError,
              "OverflowError": OverflowError, "ValueError": ValueError}


def _raise_verdict_exc(verdict):
    """verdict 含 exc 时按原类型/文案重抛; 返回解析 dict。"""
    doc = json.loads(verdict)
    if "exc" in doc:
        type_name, message = doc["exc"]
        cls = _EXC_TYPES.get(type_name, RuntimeError)
        if cls is KeyError and len(message) >= 2 \
                and message[0] == "'" and message[-1] == "'":
            raise KeyError(message[1:-1])
        raise cls(message)
    return doc


# ---- 渠道匹配薄壳 ----
def _matches_fact(ch, agent, model):
    """按 oracle 短路顺序提取匹配事实; 访问异常原样传播。
    agent/model/pattern 原文不入事实。"""
    m = ch.get("match") or {}
    agents = m.get("agents")
    if agents and agent not in agents:
        return {"agentsTruthy": True, "agentInAgents": False,
                "patsTruthy": None, "anyPatMatch": None}
    pats = m.get("modelContainsAny")
    return {"agentsTruthy": bool(agents),
            "agentInAgents": True if agents else None,
            "patsTruthy": bool(pats),
            "anyPatMatch": (any(p.lower() in str(model or "").lower()
                                for p in pats) if pats else None)}


def _matches_expected(fact):
    if fact["agentsTruthy"] and fact["agentInAgents"] is False:
        matched = False
    elif fact["patsTruthy"] and fact["anyPatMatch"] is False:
        matched = False
    else:
        matched = bool(fact["agentsTruthy"] or fact["patsTruthy"])
    return _canon({"matched": matched})


def _matches(ch, agent, model):
    """Rust 单判定; 判定故障 fail-closed 返回 False。
    回滚 COST_AMOUNT_RUST_CHECK=0 纯 Python 降级非等价。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _matches_python(ch, agent, model)
    fact = _matches_fact(ch, agent, model)
    try:
        verdict = _judge_many(
            [{"kind": "matches", "fact": fact}],
            [_expected(_matches_expected, fact)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False
    LAST_RUST_ERROR = None
    return json.loads(verdict)["matched"]


def _channel_case(channels, agent, model):
    """渠道表事实: 逐渠道匹配事实, 提取异常捕获为 exc 项
    (首个命中在异常渠道之前时 oracle 不抛, Rust 按序判)。"""
    items = []
    for ch in channels:
        try:
            items.append({"exc": None,
                          "fact": _matches_fact(ch, agent, model)})
        except Exception as exc:  # noqa: BLE001 - 按序判 exc
            items.append({"exc": [type(exc).__name__, str(exc)],
                          "fact": None})
    return {"kind": "channel", "items": items}


def _channel_expected(case):
    for i, item in enumerate(case["items"]):
        if item["exc"] is not None:
            return _canon({"exc": item["exc"]})
        if json.loads(_matches_expected(item["fact"]))["matched"]:
            return _canon({"index": i})
    return _canon({"index": None})


def channel_for(channels, agent, model):
    """Rust 单判定 (配置序首个命中); 判定故障 fail-closed
    返回 None (无渠道, 金额未知不编)。回滚 env=0 纯 Python。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return channel_for_python(channels, agent, model)
    channels = list(channels)
    case = _channel_case(channels, agent, model)
    try:
        verdict = _judge_many(
            [case], [_expected(_channel_expected, case)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return None
    LAST_RUST_ERROR = None
    index = _raise_verdict_exc(verdict)["index"]
    return channels[index] if index is not None else None


def _channel_indices(channels, pairs):
    """summary 批量渠道匹配 (一次 spawn): 返回 index/None/
    ("exc", type, msg) 列表; 判定故障全 None fail-closed。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        out = []
        for agent, model in pairs:
            ch = channel_for_python(channels, agent, model)
            out.append(next((i for i, c in enumerate(channels)
                             if c is ch), None) if ch is not None else None)
        return out
    if not pairs:
        return []
    cases = [_channel_case(channels, agent, model)
             for agent, model in pairs]
    try:
        verdicts = _judge_many(
            cases, [_expected(_channel_expected, c) for c in cases])
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return [None] * len(pairs)
    LAST_RUST_ERROR = None
    out = []
    for verdict in verdicts:
        doc = json.loads(verdict)
        out.append(("exc", doc["exc"][0], doc["exc"][1])
                   if "exc" in doc else doc["index"])
    return out


# ---- 牌价估算薄壳 ----
def _list_price_fact(rows_tokens_by_model, price_map):
    """按 oracle 顺序提取牌价事实 + model 名表 (原文不入事实,
    只送排序名次); 逐项访问异常捕获为 term exc 按序判。"""
    models = (price_map or {}).get("models") or {}
    items, names, unpriced_names = [], [], []
    for model, t in rows_tokens_by_model.items():
        names.append(model)
        rate = models.get(model)
        if not rate:
            items.append({"priced": False, "sortRank": None, "terms": []})
            unpriced_names.append(model)
            continue
        terms = []
        for token_key, price_key in zip(_PRICE_TOKEN_KEYS, _PRICE_KEYS):
            try:
                token = t[token_key]
                rate_val = rate.get(price_key) or 0
            except Exception as exc:  # noqa: BLE001 - 按序判 exc
                terms.append({"exc": [type(exc).__name__, str(exc)],
                              "token": None, "rate": None})
                break
            terms.append({"exc": None, "token": _enc(token),
                          "rate": _enc(rate_val)})
        items.append({"priced": True, "sortRank": None, "terms": terms})
    sort_exc = None
    try:
        ranked = sorted(unpriced_names)
    except Exception as exc:  # noqa: BLE001 - 循环后才抛, 按序判
        sort_exc = [type(exc).__name__, str(exc)]
        ranked = list(unpriced_names)
    rank_of = {name: i for i, name in enumerate(ranked)}
    fallback = 0
    for item, name in zip(items, names):
        if not item["priced"]:
            item["sortRank"] = rank_of.get(name, fallback)
            fallback += 1
    return {"kind": "list_price", "items": items,
            "sortExc": sort_exc}, names


def _list_price_expected(case):
    total, priced, unpriced = ("float", 0.0), 0, []
    try:
        for i, item in enumerate(case["items"]):
            if not item["priced"]:
                unpriced.append((item["sortRank"], i))
                continue
            priced += 1
            expr = None
            for term in item["terms"]:
                if term["exc"] is not None:
                    raise _ExcVerdict(term["exc"][0], term["exc"][1])
                prod = _vmul(_dec(term["token"]), _dec(term["rate"]))
                expr = prod if expr is None else _vadd(expr, prod)
            total = _vadd(total, expr)
        if case["sortExc"] is not None:
            raise _ExcVerdict(case["sortExc"][0], case["sortExc"][1])
    except _ExcVerdict as exc:
        return _exc_canon(exc)
    unpriced.sort()
    usd = _bits(round(_vdiv(total, ("float", 1e6))[1], 6)) if priced else None
    return _canon({"usd": usd, "priced": priced,
                   "unpricedIndices": [i for _, i in unpriced]})


def _list_price_fail_closed(names):
    try:
        unpriced = sorted(names)
    except Exception:  # noqa: BLE001
        unpriced = list(names)
    return {"usd": None, "pricedModels": 0, "unpricedModels": unpriced,
            "note": _LIST_PRICE_NOTE}


def _list_price_from_verdict(verdict, names):
    doc = _raise_verdict_exc(verdict)
    return {"usd": _unbits(doc["usd"]) if doc["usd"] is not None else None,
            "pricedModels": doc["priced"],
            "unpricedModels": [names[i] for i in doc["unpricedIndices"]],
            "note": _LIST_PRICE_NOTE}


def _list_price_estimate(rows_tokens_by_model, price_map):
    """Rust 单判定; 判定故障 fail-closed usd=null 不编估算。
    回滚 COST_AMOUNT_RUST_CHECK=0 纯 Python 降级非等价。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _list_price_estimate_python(rows_tokens_by_model, price_map)
    case, names = _list_price_fact(rows_tokens_by_model, price_map)
    try:
        verdict = _judge_many(
            [case], [_expected(_list_price_expected, case)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return _list_price_fail_closed(names)
    LAST_RUST_ERROR = None
    return _list_price_from_verdict(verdict, names)


# ---- 每渠道金额薄壳 ----
def _channel_amount_fact(ch, tokens, rows, credits, credits_sessions):
    """按 oracle 分支/短路顺序提取金额事实 + status 原文
    (原文不入事实, 按 statusKind 类别码还原)。"""
    bt = ch.get("billingType")
    status_orig = ch.get("status")
    bt_kind = ("free" if bt == "free" else
               "metered" if bt == "metered" else
               "subscription" if bt == "subscription" else
               "credits" if bt == "credits" else "other")
    fact = {"kind": "channel_amount", "btKind": bt_kind,
            "rowsTruthy": bool(rows),
            "creditsSessionsTruthy": bool(credits_sessions),
            "items": None, "fee": None, "allow": None,
            "credits": None, "total": None, "totalPositive": None,
            "alloc": None, "allocTruthy": None}
    if bt_kind == "metered":
        rates = ch.get("ratesPer1M") or {}
        items, missing_any = [], False
        for k in TOKEN_KEYS[:-1]:
            token = tokens[k]
            positive = bool(token > 0)
            if positive:
                rate = rates.get(k)
                present = k in rates
                if rate is None:
                    missing_any = True
                items.append({"positive": True, "ratePresent": present,
                              "rate": _enc(rate), "token": _enc(token),
                              "exc": None})
            else:
                items.append({"positive": False, "ratePresent": False,
                              "rate": _enc(None), "token": _enc(token),
                              "exc": None})
        if not missing_any and rows:
            # 金额分支才访问 rates[k] (含零用量类型, 缺键 KeyError)
            for item, k in zip(items, TOKEN_KEYS[:-1]):
                if item["positive"]:
                    continue
                try:
                    rate = rates[k]
                except KeyError:
                    item["ratePresent"] = False
                except Exception as exc:  # noqa: BLE001 - 按序判 exc
                    item["exc"] = [type(exc).__name__, str(exc)]
                else:
                    item["ratePresent"] = True
                    item["rate"] = _enc(rate)
        fact["items"] = items
    elif bt_kind == "subscription":
        fee = ch.get("monthlyFee")
        fact["fee"] = _enc(fee)
        if fee is not None:
            total = tokens["total"]
            fact["total"] = _enc(total)
            fact["totalPositive"] = bool(total > 0)
            if fact["totalPositive"]:
                alloc = ch.get("allocationPeriodTokens")
                fact["alloc"] = _enc(alloc)
                fact["allocTruthy"] = bool(alloc)
    elif bt_kind == "credits":
        fact["fee"] = _enc(ch.get("monthlyFee"))
        fact["allow"] = _enc(ch.get("monthlyCreditsAllowance"))
        fact["credits"] = _enc(credits)
    return fact, status_orig


def _channel_verdict_canon(amount, status_kind, missing, per_token,
                           is_estimate, fact):
    return _canon({
        "amount": _bits(amount) if amount is not None else None,
        "statusKind": status_kind, "missing": missing,
        "perTokenRate": _bits(per_token) if per_token is not None else None,
        "isEstimate": is_estimate,
        "unknown": amount is None and bool(
            fact["rowsTruthy"] or fact["creditsSessionsTruthy"])})


def _is_none_enc(enc):
    return enc["t"] == "other" and enc["v"] == "NoneType"


def _channel_amount_expected(fact):
    bt = fact["btKind"]
    is_estimate = bt != "free"
    rows, cs = fact["rowsTruthy"], fact["creditsSessionsTruthy"]
    try:
        if bt == "free":
            return _channel_verdict_canon(0.0, "free", [], None,
                                          is_estimate, fact)
        if bt == "metered":
            missing = [k for k, item in zip(TOKEN_KEYS[:-1], fact["items"])
                       if item["positive"] and _is_none_enc(item["rate"])]
            if not missing and rows:
                total = ("int", 0)
                for k, item in zip(TOKEN_KEYS[:-1], fact["items"]):
                    if item["exc"] is not None:
                        raise _ExcVerdict(item["exc"][0], item["exc"][1])
                    if not item["ratePresent"]:
                        raise _ExcVerdict("KeyError", f"'{k}'")
                    total = _vadd(total, _vmul(_dec(item["token"]),
                                               _dec(item["rate"])))
                amount = round(_vdiv(total, ("float", 1e6))[1], 6)
                return _channel_verdict_canon(amount, "metered_ok", [],
                                              None, is_estimate, fact)
            if rows:
                return _channel_verdict_canon(None, "metered_missing",
                                              missing, None,
                                              is_estimate, fact)
            return _channel_verdict_canon(None, "orig", missing, None,
                                          is_estimate, fact)
        if bt == "subscription":
            if _is_none_enc(fact["fee"]):
                if rows:
                    return _channel_verdict_canon(
                        None, "sub_missing_fee", ["monthlyFee"], None,
                        is_estimate, fact)
                return _channel_verdict_canon(None, "orig", [], None,
                                              is_estimate, fact)
            if not fact["totalPositive"]:
                return _channel_verdict_canon(None, "sub_no_usage", [],
                                              None, is_estimate, fact)
            fee, total = _dec(fact["fee"]), _dec(fact["total"])
            denom = _dec(fact["alloc"]) if fact["allocTruthy"] else total
            per_token = _vdiv(fee, denom)[1]
            amount = round(_vdiv(_vmul(fee, total), denom)[1], 6)
            return _channel_verdict_canon(
                amount,
                "sub_amort_config" if fact["allocTruthy"]
                else "sub_amort_period",
                [], per_token, is_estimate, fact)
        if bt == "credits":
            if _is_none_enc(fact["fee"]) or _is_none_enc(fact["allow"]):
                missing = ([ "monthlyFee"] if _is_none_enc(fact["fee"])
                           else []) + (
                    ["monthlyCreditsAllowance"]
                    if _is_none_enc(fact["allow"]) else [])
                if cs or rows:
                    return _channel_verdict_canon(
                        None, "credits_missing", missing, None,
                        is_estimate, fact)
                return _channel_verdict_canon(None, "orig", [], None,
                                              is_estimate, fact)
            amount = round(_vdiv(
                _vmul(_dec(fact["credits"]), _dec(fact["fee"])),
                _dec(fact["allow"]))[1], 6)
            return _channel_verdict_canon(amount, "credits_ok", [], None,
                                          is_estimate, fact)
        return _channel_verdict_canon(None, "orig", [], None,
                                      is_estimate, fact)
    except _ExcVerdict as exc:
        return _exc_canon(exc)


_STATUS_KINDS = {
    "free": "免费(真数)",
    "metered_ok": "按量实价计算(估算,账单为准)",
    "sub_missing_fee": "待填实付月费",
    "sub_amort_period": "月费摊销(账本期=摊销期,整月费摊账本期用量)",
    "sub_amort_config": "月费摊销(按配置摊销期token)",
    "sub_no_usage": "本期无用量行",
    "credits_missing": "待填月费/月credits额度",
    "credits_ok": "credits折算(估算,账单为准)",
}


def _channel_amount_from_verdict(verdict, status_orig):
    doc = _raise_verdict_exc(verdict)
    kind = doc["statusKind"]
    if kind == "orig":
        status = status_orig
    elif kind == "metered_missing":
        status = f"待填实价:{','.join(doc['missing'])}"
    else:
        status = _STATUS_KINDS[kind]
    return {"amount": _unbits(doc["amount"])
            if doc["amount"] is not None else None,
            "status": status, "missing": doc["missing"],
            "perTokenRate": _unbits(doc["perTokenRate"])
            if doc["perTokenRate"] is not None else None,
            "isEstimate": doc["isEstimate"], "unknown": doc["unknown"]}


def _channel_amount_fail_closed(rows, credits_sessions):
    return {"amount": None, "status": _FAIL_CLOSED_STATUS, "missing": [],
            "perTokenRate": None, "isEstimate": True,
            "unknown": bool(rows or credits_sessions)}


def _channel_amount(ch, tokens, rows, credits, credits_sessions):
    """Rust 单判定; 判定故障 fail-closed 金额 null+unknown。
    回滚 COST_AMOUNT_RUST_CHECK=0 纯 Python 降级非等价。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _channel_amount_python(
            ch, tokens, rows, credits, credits_sessions)
    fact, status_orig = _channel_amount_fact(
        ch, tokens, rows, credits, credits_sessions)
    try:
        verdict = _judge_many(
            [fact], [_expected(_channel_amount_expected, fact)])[0]
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return _channel_amount_fail_closed(rows, credits_sessions)
    LAST_RUST_ERROR = None
    return _channel_amount_from_verdict(verdict, status_orig)


def summary(base=HERE, config_path=None, ledger_path=None):
    base = Path(base)
    cfg, cfg_path = load_config(config_path or base / "cost_config.json")
    channels_cfg = cfg.get("channels") or []
    rows, bad = cost_ledger.read_ledger(
        Path(ledger_path) if ledger_path else base / "cost-ledger.jsonl")
    counted = [r for r in rows if r.get("countInTotals")]

    agg = {}
    for ch in channels_cfg:
        agg[ch["id"]] = {"cfg": ch, "rows": 0, "models": defaultdict(
            lambda: {k: 0 for k in TOKEN_KEYS}),
            "tokens": {k: 0 for k in TOKEN_KEYS},
            "recordedSourceCostUsd": 0.0, "recordedSourceCostRows": 0,
            "credits": 0.0, "creditsSessions": 0}
    unmatched = {"rows": 0, "tokens": {k: 0 for k in TOKEN_KEYS}, "keys": set()}
    ledger_total = 0
    # 渠道匹配批量判定 (一次 spawn); exc 按行序在聚合时重抛
    row_indices = _channel_indices(
        channels_cfg,
        [(r.get("agent") or r.get("who"), r.get("model")) for r in counted])
    for r, ch_index in zip(counted, row_indices):
        t = cost_ledger._tokens(r.get("tokens"))
        ledger_total += t["total"]
        if isinstance(ch_index, tuple):
            _raise_verdict_exc(_canon({"exc": [ch_index[1], ch_index[2]]}))
        ch = channels_cfg[ch_index] if ch_index is not None else None
        if ch is None:
            unmatched["rows"] += 1
            unmatched["keys"].add(f"{r.get('agent')}/{r.get('model')}")
            for k in TOKEN_KEYS:
                unmatched["tokens"][k] += t[k]
            continue
        a = agg[ch["id"]]
        a["rows"] += 1
        for k in TOKEN_KEYS:
            a["tokens"][k] += t[k]
            a["models"][r.get("model") or "未记录"][k] += t[k]
        if isinstance(r.get("sourceCostUsd"), (int, float)):
            a["recordedSourceCostUsd"] += float(r["sourceCostUsd"])
            a["recordedSourceCostRows"] += 1

    # credits 真数 (qoder 等 token 置 0 不入账本;从 sessions-live 读)
    try:
        sessions = json.loads((base / "sessions-live.json").read_text(encoding="utf-8"))
    except Exception:
        sessions = {"sessions": []}
    sessions_total = 0
    credit_sessions = []
    for s in sessions.get("sessions", []):
        tok = s.get("tokens") or {}
        sessions_total += int(tok.get("total") or 0)
        credits = tok.get("credits")
        if isinstance(credits, (int, float)):
            credit_sessions.append((s, credits))
    session_indices = _channel_indices(
        channels_cfg,
        [(s.get("agent"), s.get("model")) for s, _ in credit_sessions])
    for (s, credits), ch_index in zip(credit_sessions, session_indices):
        if isinstance(ch_index, tuple):
            _raise_verdict_exc(_canon({"exc": [ch_index[1], ch_index[2]]}))
        if ch_index is not None:
            ch = channels_cfg[ch_index]
            agg[ch["id"]]["credits"] += float(credits)
            agg[ch["id"]]["creditsSessions"] += 1

    try:
        price_map = json.loads((base / "price_map.json").read_text(encoding="utf-8"))
    except Exception:
        price_map = {}

    # 每渠道金额+牌价批量判定 (一次 spawn); 回滚时逐渠道 oracle
    verdicts = None
    if not _rust_disabled():
        verdicts = _summary_verdicts(channels_cfg, agg, price_map)

    out_channels, totals, unknown_channels = [], defaultdict(float), []
    amount_layer_total = unmatched["tokens"]["total"]
    for idx, ch in enumerate(channels_cfg):
        a = agg[ch["id"]]
        amount_layer_total += a["tokens"]["total"]
        bt, cur = ch.get("billingType"), ch.get("currency")
        if verdicts is not None:
            judged, list_price = verdicts[idx]
            if isinstance(judged, tuple):
                _raise_verdict_exc(_canon({"exc": [judged[1], judged[2]]}))
            if isinstance(list_price, tuple):
                _raise_verdict_exc(
                    _canon({"exc": [list_price[1], list_price[2]]}))
        else:
            judged = _channel_amount_python(
                ch, a["tokens"], a["rows"], a["credits"],
                a["creditsSessions"])
            list_price = (_list_price_estimate_python(a["models"], price_map)
                          if a["rows"] else None)
        amount, status, missing = (judged["amount"], judged["status"],
                                   judged["missing"])
        per_token_rate = judged["perTokenRate"]
        if amount is not None:
            totals[cur] += amount
        elif judged["unknown"]:
            unknown_channels.append(ch["id"])
        out_channels.append({
            "id": ch["id"], "label": ch.get("label"), "billingType": bt,
            "currency": cur, "effectiveFrom": ch.get("effectiveFrom"),
            "rows": a["rows"],
            "models": sorted(a["models"].keys()),
            "tokens": a["tokens"],
            "creditsUsed": round(a["credits"], 6) if a["creditsSessions"] else None,
            "creditsSessions": a["creditsSessions"],
            "amount": amount, "amountStatus": status,
            "missingConfig": missing,
            "isEstimate": judged["isEstimate"],
            "perTokenRate": per_token_rate,
            "recordedSourceCostUsdPartial": (
                round(a["recordedSourceCostUsd"], 6)
                if a["recordedSourceCostRows"] else None),
            "recordedSourceCostRows": a["recordedSourceCostRows"],
            "listPriceEstimate": list_price,
            "referencePrice": ch.get("referencePrice"),
            "note": ch.get("note"),
        })

    return {
        "schema": "amount-account/v1",
        "generatedAt": now_iso(),
        "configFile": str(cfg_path),
        "effectiveFrom": cfg.get("effectiveFrom"),
        "basis": cfg.get("basis"),
        "amortization": cfg.get("amortization"),
        "isEstimate": True,
        "estimateNote": "金额为配置口径下的摊销/折算估算,不是账单实付;待填渠道金额为null不编,"
                        "合计只加已算渠道,不是总花费。",
        "channels": out_channels,
        "totalsByCurrencyComputedOnly": {k: round(v, 6) for k, v in totals.items()},
        "unknownAmountChannels": unknown_channels,
        "unmatched": {"rows": unmatched["rows"], "tokens": unmatched["tokens"],
                      "keys": sorted(unmatched["keys"])},
        "reconciliation": {
            "ledgerCountedRows": len(counted), "ledgerBadRows": bad,
            "ledgerCountedTotalTokens": ledger_total,
            "amountLayerTotalTokens": amount_layer_total,
            "diff": amount_layer_total - ledger_total,
            "sessionsLiveTotalTokens": sessions_total,
            "sessionsVsLedgerDiff": sessions_total - ledger_total,
            "note": "diff应为0(金额层全覆盖账本counted行);sessionsVsLedgerDiff非零为"
                    "60会话窗口滚动/刷新时差,账本initial-snapshot含已滚出窗口会话。",
        },
    }


def _summary_verdicts(channels_cfg, agg, price_map):
    """summary 批量金额+牌价判定: 返回逐渠道 (judged, list_price),
    judged/list_price 可为 ("exc", type, msg) 按渠道序重抛;
    判定故障全渠道 fail-closed 明标。"""
    global LAST_RUST_ERROR
    cases, expecteds, slots = [], [], []
    prepared = []
    for ch in channels_cfg:
        a = agg[ch["id"]]
        entry = {}
        try:
            fact, status_orig = _channel_amount_fact(
                ch, a["tokens"], a["rows"], a["credits"],
                a["creditsSessions"])
        except Exception as exc:  # noqa: BLE001 - 按渠道序重抛
            entry["judged"] = ("exc", type(exc).__name__, str(exc))
        else:
            entry["status_orig"] = status_orig
            slots.append((len(prepared), "judged"))
            cases.append(fact)
            expecteds.append(_expected(_channel_amount_expected, fact))
        if a["rows"]:
            try:
                case, names = _list_price_fact(a["models"], price_map)
            except Exception as exc:  # noqa: BLE001 - 按渠道序重抛
                entry["list_price"] = ("exc", type(exc).__name__, str(exc))
            else:
                entry["names"] = names
                slots.append((len(prepared), "list_price"))
                cases.append(case)
                expecteds.append(_expected(_list_price_expected, case))
        else:
            entry["list_price"] = None
        prepared.append(entry)
    verdicts = []
    if cases:
        try:
            verdicts = _judge_many(cases, expecteds)
        except _RustUnavailable as exc:
            LAST_RUST_ERROR = str(exc)
            out = []
            for ch, entry in zip(channels_cfg, prepared):
                a = agg[ch["id"]]
                judged = entry.get("judged") or _channel_amount_fail_closed(
                    a["rows"], a["creditsSessions"])
                if "list_price" in entry:
                    list_price = entry["list_price"]
                else:
                    list_price = _list_price_fail_closed(entry["names"])
                out.append((judged, list_price))
            return out
        LAST_RUST_ERROR = None
    for (idx, slot), verdict in zip(slots, verdicts):
        entry = prepared[idx]
        doc = json.loads(verdict)
        if "exc" in doc:
            entry[slot] = ("exc", doc["exc"][0], doc["exc"][1])
        elif slot == "judged":
            entry[slot] = _channel_amount_from_verdict(
                verdict, entry["status_orig"])
        else:
            entry[slot] = _list_price_from_verdict(verdict, entry["names"])
    return [(entry["judged"], entry["list_price"]) for entry in prepared]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    print(json.dumps(summary(config_path=a.config), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
