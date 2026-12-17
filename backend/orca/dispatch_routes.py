"""Host-only dispatch checks. No network calls or credentials in receipts."""
import math
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import model_resources as resources
import resource_config

FREE = {"gemini": ("gemini", "GEMINI_MODEL"), "opencode-free": ("opencode", "OPENCODE_FREE_MODEL")}


def codex_route():
    """Require an explicit host route, independent of inherited OpenAI defaults."""
    url = os.getenv("CONSOLE_CODEX_GATEWAY", "")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment or parsed.port == 0
                or any(c.isspace() or c in '\\"?#' for c in url)):
            return None
    except ValueError:
        return None
    home = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex")))
    if not home.is_absolute():
        return None
    try:
        import tomllib
        config = tomllib.loads((home / "config.toml").read_text())
        name = config["model_provider"]
        provider = config["model_providers"][name]
        key = provider.get("env_key")
        if (config.get("profile") or provider["base_url"] != url
                or not resources.identifier(name) or "." in name or name in ("openai", "oss")
                or (key is not None and (not resources.identifier(key) or not os.getenv(key)))
                or any(os.getenv(k) and os.getenv(k) != url for k in ("OPENAI_BASE_URL", "OPENAI_API_BASE"))):
            return None
        return name, url
    except (ImportError, OSError, KeyError, TypeError, AttributeError, ValueError):
        return None


def candidates(root, member):
    """Keep the same addressee. Only consider authorized models for its adapter."""
    adapter, variable = FREE[member]
    preferred = os.getenv(variable)
    try:
        index = resource_config.snapshot(root, resources)[2]
        quota = resources.qe.read_json(root / "quota-live.json")
        choices = []
        for source in index.values():
            if source["adapter"] != adapter or source["funding"] != "free":
                continue
            pool = root / "resource-pools" / (source["quotaPool"] + ".json")
            if pool.exists():
                until = resources.qe.read_json(pool).get("until")
                if type(until) not in (float, int) or not math.isfinite(until) or until > time.time() or until < 0:
                    continue
            for model in source["models"]:
                if model.startswith("-") or model.strip() != model:
                    continue
                evidence = resources.qe.route_evidence(quota, source.get("quotaProvider"), model)
                if evidence["status"] == "quota_ok":
                    choices.append((model, pool, source["id"]))
        return sorted(choices, key=lambda choice: choice[0] != preferred)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return []
