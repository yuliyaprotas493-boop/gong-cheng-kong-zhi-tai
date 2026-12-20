"""Fetch published model evidence from fixed public sources, without credentials.

判定单源 Rust（加速Rust26，工部施工待刑部独立审）：
named_model/candidate 判定门唯一来源 console-core
public-model-candidate-check --stdin 两 kind named/
candidate（backend/core-rust/src/public_model_candidate.rs）。
本模块只提取布尔事实并保 oracle 访问/短路顺序（短路后
字段标 None）：source/response/data/binding/model/seat/
价格原文、路径、密钥不入 stdin，env 仅 PATH。原判定留
named_model_python/candidate_python 作 oracle/回滚
（PUBLIC_MODEL_CANDIDATE_RUST_CHECK=0 纯 Python 降级
非等价明标，只许限时应急；candidate_python 内调用改名
named_model_python 使 oracle 不经 Rust）；二进制缺失/
超时/畸形/假 verdict 全事实 expected 严格比对拒绝时
fail-closed（named 返回 False、candidate 返回 None，
绝不放行未核模型/过期证据），记 LAST_RUST_ERROR，不
造绿。网络抓取 get/refresh、CSV/Decimal 价格解析、
model/category/price 查表与候选 dict 组装留 Python
明标未迁。
"""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler

import model_resources as runtime

BENCH_URL = "https://livebench.ai/data/20261216/table.csv"
BENCH_RELEASE = "2026-12-16"
PRICE_URL = "https://openrouter.ai/api/v1/models"
MAX_BYTES = 4 * 1024 * 1024
MAX_AGE = 7 * 86400
CATEGORIES = {
    "muse":"reasoning", "prince":"reasoning", "zhongshu":"reasoning",
    "menxia":"reasoning", "shangshu":"long_agentic", "li_personnel":"reasoning",
    "hu":"data_analysis", "li_ritual":"research", "bing":"coding",
    "xing":"reasoning", "gong":"coding",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect rejected")


def get(url):
    if url not in (BENCH_URL, PRICE_URL):
        raise ValueError("unknown source")
    with build_opener(NoRedirect).open(Request(url,headers={"User-Agent":"EngineeringConsole/1"}),timeout=15) as res:
        data = res.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:
            raise ValueError("source too large")
        return data


def parse_benchmark(raw):
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    result = {}
    if not 1 <= len(rows) <= 10000:
        raise ValueError("invalid leaderboard")
    for row in rows:
        name = row.get("model")
        if not name or len(name)>160 or name in result:
            raise ValueError("duplicate or invalid model")
        scores = {}
        for category in set(CATEGORIES.values()):
            value = row.get(category, "")
            if value and value.lower() != "n/a":
                score=float(value)
                if not math.isfinite(score) or not 0<=score<=100:
                    raise ValueError("invalid score")
                scores[category] = score
        result[name]=scores
    return result


def parse_prices(raw):
    doc=json.loads(raw)
    if not isinstance(doc,dict) or not isinstance(doc.get("data"),list):
        raise ValueError("invalid prices")
    result={}
    for row in doc["data"]:
        key=row.get("id")
        if not isinstance(key,str) or key in result or len(key)>200:
            raise ValueError("ambiguous model ID")
        pricing=row.get("pricing") or {}
        try:
            prompt=Decimal(pricing["prompt"])*1000000
            output=Decimal(pricing["completion"])*1000000
            if not prompt.is_finite() or not output.is_finite() or not 0<=prompt<=100000 or not 0<=output<=100000:
                continue
            result[key]={"inputUSD":str(prompt),"outputUSD":str(output)}
        except (KeyError, TypeError, InvalidOperation):
            continue
    return result


def refresh(root, *, fetch=get, now=time.time):
    """A failed fetch never overwrites the last successful snapshot."""
    bench, prices=fetch(BENCH_URL),fetch(PRICE_URL)
    data={"version":1,"fetchedAt":now(),"benchmarkRelease":BENCH_RELEASE,
          "benchmarkUrl":BENCH_URL,"pricesUrl":PRICE_URL,
          "benchmarkHash":hashlib.sha256(bench).hexdigest(),
          "pricesHash":hashlib.sha256(prices).hexdigest(),
          "benchmarks":parse_benchmark(bench),"openrouter":parse_prices(prices)}
    runtime.atomic_json(Path(root)/"public-model-data.json",data)
    return {"fetchedAt":data["fetchedAt"],"benchmarkRelease":BENCH_RELEASE,
            "benchmarks":len(data["benchmarks"]),"prices":len(data["openrouter"])}


def named_model_python(source, response):
    if not source:
        return False
    if source.get("adapter") == "ag-ui" or (response and response.get("protocol") == "ag-ui"):
        return bool(response and response.get("modelVerified") is True)
    return True


def candidate_python(data, seat, binding, source, *, now=time.time, response=None):
    if not named_model_python(source, response):
        return None
    if not isinstance(data,dict) or data.get("version")!=1:
        return None
    fetched=data.get("fetchedAt")
    release=datetime.fromisoformat(BENCH_RELEASE).replace(tzinfo=timezone.utc).timestamp()
    if (type(fetched) not in (int,float) or not 0<=now()-fetched<=MAX_AGE
            or not 0<=now()-release<=60*86400):
        return None
    # Only an exact model identifier is comparable. Gateway prefixes,
    # aliases and version suffixes require a separately verified mapping.
    model=binding["model"]
    benchmark=model
    category=CATEGORIES[seat.split(".")[0]]
    scores=data.get("benchmarks",{}).get(benchmark,{})
    value=scores.get(category)
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=100:
        return None
    # Gateway prices are explicitly labelled reference prices only. The
    # effective account, subscription or relay price is not inferred.
    price=data.get("openrouter",{}).get(model)
    return {"quality":value,"category":category,"benchmark":BENCH_URL,
            "release":BENCH_RELEASE,"price":price,"priceSource":PRICE_URL if price else None,
            "fetchedAt":fetched}


# ---- Rust 单判定薄壳（named_model/candidate）----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 5
_HERE = Path(__file__).resolve().parent
_NAMED_FACTS = ("sourceTruthy", "adapterAgUi", "responseTruthy",
                "protocolAgUi", "branchResponseTruthy",
                "modelVerifiedTrue")
_STAGES = (("dataIsDict", "dataNotDict"),
           ("versionEq1", "versionNot1"),
           ("fetchedTypeOk", "fetchedTypeInvalid"),
           ("fetchedAgeOk", "fetchedAgeInvalid"),
           ("releaseAgeOk", "releaseAgeInvalid"),
           ("valueTypeOk", "valueTypeInvalid"),
           ("valueFinite", "valueNotFinite"),
           ("valueRangeOk", "valueOutOfRange"))


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get(
        "PUBLIC_MODEL_CANDIDATE_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return _HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _named_failed(case):
    """named 全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    if not case["sourceTruthy"]:
        return "sourceFalsy"
    if case["adapterAgUi"]:
        branch = case["branchResponseTruthy"]
    elif not case["responseTruthy"] or not case["protocolAgUi"]:
        return None
    else:
        branch = case["branchResponseTruthy"]
    return None if branch and case["modelVerifiedTrue"] \
        else "modelNotVerified"


def _expected_for(case):
    if case["kind"] == "named":
        failed = _named_failed(case)
        return _canon({"named": failed is None, "failedCheck": failed})
    failed = _named_failed(case)
    if failed is None:
        for name, fail in _STAGES:
            if not case[name]:
                failed = fail
                break
    return _canon({"eligible": failed is None, "failedCheck": failed})


def _judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛 _RustUnavailable。"""
    global LAST_RUST_ERROR
    try:
        expected = _expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "public-model-candidate-check", "--stdin"],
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
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _RustUnavailable("malformed_result: verdict contradicts facts")
    LAST_RUST_ERROR = None
    return json.loads(verdict)


def _named_facts(source, response):
    """只提取 named 布尔事实，保 oracle 访问/短路顺序。

    oracle 顺序：source 真值→adapter 等值（真则 or 短路不
    取 response/protocol）→response 真值→protocol 等值
    →ag-ui 分支再取 response 真值→modelVerified is True。
    短路未取字段标 None；原文不入 case。
    """
    facts = {name: None for name in _NAMED_FACTS}
    facts["sourceTruthy"] = bool(source)
    if not facts["sourceTruthy"]:
        return facts
    facts["adapterAgUi"] = bool(source.get("adapter") == "ag-ui")
    if not facts["adapterAgUi"]:
        facts["responseTruthy"] = bool(response)
        if facts["responseTruthy"]:
            facts["protocolAgUi"] = bool(
                response.get("protocol") == "ag-ui")
            if not facts["protocolAgUi"]:
                return facts
        else:
            return facts
    facts["branchResponseTruthy"] = bool(response)
    if facts["branchResponseTruthy"]:
        facts["modelVerifiedTrue"] = \
            response.get("modelVerified") is True
    return facts


def named_model(source, response):
    """判定唯一来源 Rust public-model-candidate-check kind
    named；Rust 不可用 fail-closed 返回 False，记
    LAST_RUST_ERROR。事实提取异常按 oracle 短路点原样抛出。"""
    if _rust_disabled():
        return named_model_python(source, response)
    global LAST_RUST_ERROR
    case = {"kind": "named", **_named_facts(source, response)}
    try:
        verdict = _judge(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False
    return verdict["named"]


def _candidate_case(data, seat, binding, source, now, response):
    """只提取 candidate 布尔事实 + Python 侧组装值。

    保 oracle 访问/短路顺序：named 事实→data dict/version
    →fetchedAt 取值/发布时刻→类型（假则不调 now）→
    now() 新鲜度（假则不调第二次 now）→now() 发布新鲜
    度→binding model/seat category/benchmarks 查表→分值
    类型/有限/区间→openrouter price 查表。任一门不成立
    后续事实标 None 且不再访问；组装值仅全门成立时齐备。
    原文（model/seat/价格等）不入 case。
    """
    case = {"kind": "candidate", **_named_facts(source, response)}
    for name, _fail in _STAGES:
        case[name] = None
    if _named_failed(case) is not None:
        return case, None
    case["dataIsDict"] = isinstance(data, dict)
    if not case["dataIsDict"]:
        return case, None
    case["versionEq1"] = not (data.get("version") != 1)
    if not case["versionEq1"]:
        return case, None
    fetched = data.get("fetchedAt")
    release = datetime.fromisoformat(BENCH_RELEASE).replace(
        tzinfo=timezone.utc).timestamp()
    case["fetchedTypeOk"] = type(fetched) in (int, float)
    if not case["fetchedTypeOk"]:
        return case, None
    case["fetchedAgeOk"] = bool(0 <= now() - fetched <= MAX_AGE)
    if not case["fetchedAgeOk"]:
        return case, None
    case["releaseAgeOk"] = bool(0 <= now() - release <= 60 * 86400)
    if not case["releaseAgeOk"]:
        return case, None
    # Only an exact model identifier is comparable（查表留 Python）。
    model = binding["model"]
    benchmark = model
    category = CATEGORIES[seat.split(".")[0]]
    scores = data.get("benchmarks", {}).get(benchmark, {})
    value = scores.get(category)
    case["valueTypeOk"] = type(value) in (int, float)
    if not case["valueTypeOk"]:
        return case, None
    case["valueFinite"] = bool(math.isfinite(value))
    if not case["valueFinite"]:
        return case, None
    case["valueRangeOk"] = bool(0 <= value <= 100)
    if not case["valueRangeOk"]:
        return case, None
    # Gateway prices are reference prices only（查表留 Python）。
    price = data.get("openrouter", {}).get(model)
    assembly = {"quality": value, "category": category,
                "benchmark": BENCH_URL, "release": BENCH_RELEASE,
                "price": price,
                "priceSource": PRICE_URL if price else None,
                "fetchedAt": fetched}
    return case, assembly


def candidate(data, seat, binding, source, *, now=time.time, response=None):
    """判定唯一来源 Rust public-model-candidate-check kind
    candidate；Rust 不可用 fail-closed 返回 None，记
    LAST_RUST_ERROR。事实提取/查表异常按 oracle 短路点
    原样抛出；组装 dict 与 oracle 逐字同形。"""
    if _rust_disabled():
        return candidate_python(data, seat, binding, source,
                                now=now, response=response)
    global LAST_RUST_ERROR
    case, assembly = _candidate_case(data, seat, binding, source,
                                     now, response)
    try:
        verdict = _judge(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return None
    return assembly if verdict["eligible"] else None
