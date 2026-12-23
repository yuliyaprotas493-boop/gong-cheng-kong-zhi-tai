"""Dynamic token patterns used by frozen prompt linting."""
from __future__ import annotations

import re

# Volatile key names, separator/case-insensitive: request_id, requestId,
# Request-ID, REQUEST ID all match. Bare now/today/date/time keys are NOT
# flagged (too common as ordinary code identifiers in raw repo maps); a
# timestamp value after them is still caught by the timestamp rules.
_VOLATILE_KEY = (
    r"(?:current[-_ ]?time|current[-_ ]?date|now[-_ ]?iso|timestamp|epoch|"
    r"request[-_ ]?id|trace[-_ ]?id|span[-_ ]?id|session[-_ ]?id|"
    r"correlation[-_ ]?id|message[-_ ]?id|run[-_ ]?id|job[-_ ]?id|"
    r"nonce|random[-_ ]?id)"
)
# camelCase forms have no separator: requestId, traceId, sessionId, currentTime
_VOLATILE_KEY_CAMEL = (
    r"(?:currentTime|currentDate|nowIso|requestId|traceId|spanId|sessionId|"
    r"correlationId|messageId|runId|jobId|randomId)"
)

DYNAMIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # ISO-like datetime, ANY year (1999/2035 included), T or space, optional
    # fractional seconds / timezone. Also date-only with a time-ish context is
    # covered by the labelled-key rule below.
    ("iso_timestamp", re.compile(
        r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\b")),
    # Slash / dotted dates with time: 2026/12/21 14:00, 21.12.2026 14:00:05
    ("slash_timestamp", re.compile(
        r"\b(?:\d{4}/\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}\.\d{1,2}\.\d{4})"
        r"[ ,]+(?:at\s+)?\d{1,2}:\d{2}(?::\d{2})?\b")),
    # RFC-2822 / HTTP date: Mon, 21 Dec 2026 14:00:00 GMT
    ("rfc2822_timestamp", re.compile(
        r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s+\d{1,2}\s+"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}\s+\d{2}:\d{2}:\d{2}\b")),
    # Bare epoch seconds/millis in the plausible modern range (2001..2286 s).
    ("unix_epoch_10_13", re.compile(r"\b1\d{9}(?:\d{3})?\b")),
    # Labelled epoch of any plausible length, incl. older/shorter values.
    ("labelled_epoch", re.compile(
        r"\b(?:epoch|timestamp|unix[-_ ]?time|ts)\s*[:=]\s*['\"]?\d{9,13}\b", re.I)),
    # UUID any version/variant, case-insensitive.
    ("uuid", re.compile(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)),
    # ULID (26-char Crockford base32, time-ordered random ID).
    ("ulid", re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")),
    # Long hex blobs (git SHA / hash / token): stable-looking but busts cache
    # on every change; labelled 32-hex (md5/uuid-no-dashes) included.
    ("long_hex_id", re.compile(r"\b[0-9a-f]{40,64}\b", re.I)),
    ("labelled_hex_id", re.compile(
        r"\b\w*(?:id|token|hash|nonce|key)\s*[:=]\s*['\"]?[0-9a-f]{32}\b", re.I)),
    # Labelled random-looking ID/token value (nanoid/base64url-ish, >=16 chars
    # mixing cases or digits). A long random value in a static prefix is a
    # cache buster (and possibly a leaked secret) either way.
    ("labelled_random_id", re.compile(
        r"\b\w*(?:id|token|nonce)\s*[:=]\s*['\"]?(?=[A-Za-z0-9_-]*\d)"
        r"(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{16,}\b", re.I)),
    # Volatile key names across case/separator variants, with a value.
    ("volatile_key", re.compile(rf"\b{_VOLATILE_KEY}\s*[:=]", re.I)),
    ("volatile_key_camel", re.compile(rf"\b{_VOLATILE_KEY_CAMEL}\s*[:=]")),
    # Prose forms: "current time is ...", "today is ...", "now is ..."
    ("volatile_prose", re.compile(
        r"\b(?:current\s+(?:time|date)|today|now)\s+is\b", re.I)),
)
