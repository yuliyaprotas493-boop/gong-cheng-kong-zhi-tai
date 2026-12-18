"""Fetch published model evidence from fixed public sources, without credentials."""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
from pathlib import Path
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


def named_model(source, response):
    if not source:
        return False
    if source.get("adapter") == "ag-ui" or (response and response.get("protocol") == "ag-ui"):
        return bool(response and response.get("modelVerified") is True)
    return True


def candidate(data, seat, binding, source, *, now=time.time, response=None):
    if not named_model(source, response):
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
