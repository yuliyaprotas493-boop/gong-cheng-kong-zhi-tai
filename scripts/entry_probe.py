#!/usr/bin/env python3
"""entry_probe.py — 6 关入口自动验收探针 + HMAC 机签回执（纯标准库）。

签名口径（明标降级）：密钥经环境变量 CONSOLE_ENTRY_PROBE_HMAC_KEY 注入（不入仓），
回执带 HMAC-SHA256 signature，verify 验签。无密钥时回执标 sha256-unsigned，
仅防手改一字、不防整份造假；strict 模式（gate-complete 默认）拒绝无签回执。

六关全部通过才签发 entry-receipt.json（含 sha256 与 30 分钟有效期）：
  1. auth_reachability : 鉴权负控（无令牌必 401/403）+ 合法访问必 200
  2. dom_non_empty     : 页面非空、命中必含业务标记、无占位/报错字样
  3. live_envelope     : 活数据信封 source_ok=True 且 mode=="live"（禁 backfill/假0）
  4. freshness_advance : age <= ttl 且二次采样 seq 不倒退（可选要求严格递增）
  5. canary_echo       : 可选写后读探针闭环回显
  6. tamper_seal       : 绑定 git_head / task_id / at / canonical sha256 落盘
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

CST = timezone(timedelta(hours=8), "Asia/Shanghai")
RECEIPT_SCHEMA = "entry-probe-receipt/v1"
BAD_BODY_RE = re.compile(
    r"502 Bad Gateway|504 Gateway|Cannot GET|Internal Server Error|待验证|未实测|占位",
    re.I,
)


def _now_cst(now: datetime | None = None) -> datetime:
    dt = now or datetime.now(CST)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt.astimezone(CST)


HMAC_KEY_ENV = "CONSOLE_ENTRY_PROBE_HMAC_KEY"
AUTH_TOKEN_ENV = "CONSOLE_ENTRY_PROBE_AUTH_TOKEN"


def _canonical_blob(doc: dict[str, Any]) -> bytes:
    body = {k: v for k, v in doc.items() if k not in ("sha256", "signature")}
    return json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _canonical_sha256(receipt_without_sha: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_blob(receipt_without_sha)).hexdigest()


def _hmac_key(explicit: str | None = None) -> str | None:
    key = explicit if explicit is not None else os.environ.get(HMAC_KEY_ENV, "")
    key = (key or "").strip()
    return key or None


def _sign(receipt: dict[str, Any], key: str | None) -> None:
    receipt["signature_alg"] = "hmac-sha256" if key else "sha256-unsigned"
    receipt.pop("signature", None)
    receipt.pop("sha256", None)
    receipt["sha256"] = _canonical_sha256(receipt)
    if key:
        receipt["signature"] = hmac.new(
            key.encode("utf-8"), _canonical_blob(receipt), hashlib.sha256
        ).hexdigest()


def _git_head(repo_root: Path | None = None) -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root) if repo_root else None,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def _http_get(url: str, headers: dict[str, str] | None = None,
              timeout: float = 5.0) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return int(exc.code), body
    except Exception as exc:
        return 0, f"network_error:{exc}"


def _extract_envelope(doc: dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(doc.get("_envelope"), dict):
        return doc["_envelope"]
    return None


def _check_fresh_envelope(doc: dict[str, Any], now: datetime) -> tuple[bool, dict[str, Any]]:
    env = _extract_envelope(doc)
    if not env:
        return False, {"reason": "missing_envelope"}
    if env.get("mode") != "live":
        return False, {"reason": f"non_live_mode:{env.get('mode')}"}
    if not env.get("source_ok"):
        return False, {"reason": f"source_degraded:{env.get('stale_reason')}"}
    try:
        upd = datetime.fromisoformat(str(env.get("updated_at", "")).replace("Z", "+00:00"))
        if upd.tzinfo is None:
            upd = upd.replace(tzinfo=CST)
        ttl = int(env.get("ttl_sec") or 0)
        age = (now - upd.astimezone(CST)).total_seconds()
    except Exception:
        return False, {"reason": "invalid_timestamp_or_ttl"}
    if ttl <= 0 or age < -300 or age > ttl:
        return False, {"reason": f"stale_or_invalid:age={round(age,1)}s,ttl={ttl}s"}
    return True, {
        "reason": "ok",
        "seq": int(env.get("seq") or 0),
        "age_sec": round(age, 2),
        "ttl_sec": ttl,
        "writer_id": env.get("writer_id"),
    }


def run_entry_probe(
    *,
    task_id: str,
    entry: str,
    entry_url: str,
    data_url: str | None = None,
    auth_header: str = "X-Console-Token",
    auth_token: str | None = None,
    dom_markers: list[str] | None = None,
    interval_sec: float = 0.2,
    require_advance: bool = False,
    canary_url: str | None = None,
    canary_expect: str | None = None,
    ttl_sec: int = 1800,
    repo_root: Path | None = None,
    now: datetime | None = None,
    hmac_key: str | None = None,
) -> dict[str, Any]:
    """执行 6 关探针并返回机签回执（有密钥 HMAC 签名，无密钥明标 unsigned）。"""
    headers = {auth_header: auth_token} if auth_token else {}
    gates: dict[str, dict[str, Any]] = {}

    # Gate 1: Auth negative probe + authorized 200
    g1_ok = True
    g1_detail: dict[str, Any] = {}
    if auth_token:
        unauth_code, _ = _http_get(entry_url, headers={})
        g1_detail["unauth_status"] = unauth_code
        if unauth_code not in (401, 403):
            g1_ok = False
            g1_detail["error"] = f"无令牌访问未拦（期望401/403，实得{unauth_code}）"
    code, body = _http_get(entry_url, headers=headers)
    g1_detail["status"] = code
    if code != 200:
        g1_ok = False
        g1_detail["error"] = g1_detail.get("error") or f"入口不可达（HTTP {code}）"
    gates["auth_reachability"] = {"ok": g1_ok, **g1_detail}

    # Gate 2: Non-empty DOM / markers / no error placeholders
    missing = [m for m in (dom_markers or []) if m not in body]
    bad_hit = BAD_BODY_RE.search(body)
    g2_ok = g1_ok and len(body.strip()) >= 20 and not missing and bad_hit is None
    gates["dom_non_empty"] = {
        "ok": g2_ok,
        "bytes": len(body.encode("utf-8")),
        "missing_markers": missing,
        "bad_marker": bad_hit.group(0) if bad_hit else None,
    }

    # Gate 3 & Gate 4: Live data envelope + freshness progression
    data_target = data_url or entry_url
    d1_code, d1_body = _http_get(data_target, headers=headers)
    g3_ok, g3_info = False, {"status": d1_code}
    seq1 = 0
    if d1_code == 200:
        try:
            doc1 = json.loads(d1_body)
            g3_ok, info1 = _check_fresh_envelope(doc1, _now_cst(now))
            g3_info.update(info1)
            seq1 = int(info1.get("seq") or 0)
        except Exception as exc:
            g3_info["reason"] = f"non_json:{exc}"
    gates["live_envelope"] = {"ok": g3_ok, **g3_info}

    g4_ok, g4_info = False, {}
    if g3_ok:
        if interval_sec > 0:
            time.sleep(interval_sec)
        d2_code, d2_body = _http_get(data_target, headers=headers)
        if d2_code == 200:
            try:
                doc2 = json.loads(d2_body)
                ok2, info2 = _check_fresh_envelope(doc2, _now_cst(now))
                seq2 = int(info2.get("seq") or 0)
                progressed = (seq2 > seq1) if require_advance else (seq2 >= seq1)
                g4_ok = ok2 and progressed
                g4_info = {
                    "seq_before": seq1,
                    "seq_after": seq2,
                    "advanced": seq2 > seq1,
                    "reason": "ok" if g4_ok else (info2.get("reason") if not ok2 else "seq_did_not_advance"),
                }
            except Exception as exc:
                g4_info = {"reason": f"second_read_error:{exc}"}
        else:
            g4_info = {"reason": f"second_http_{d2_code}"}
    else:
        g4_info = {"reason": "skipped_due_to_live_envelope_fail"}
    gates["freshness_advance"] = {"ok": g4_ok, **g4_info}

    # Gate 5: Optional read-after-write canary echo
    if canary_url:
        c_code, c_body = _http_get(canary_url, headers=headers)
        c_ok = c_code == 200 and (not canary_expect or canary_expect in c_body)
        gates["canary_echo"] = {"ok": c_ok, "status": c_code}
    else:
        gates["canary_echo"] = {"ok": True, "mode": "not_configured"}

    all_ok = all(v["ok"] for v in gates.values())
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "task_id": task_id,
        "entry": entry,
        "entry_url": entry_url,
        "data_url": data_target,
        "git_head": _git_head(repo_root),
        "at": _now_cst(now).isoformat(timespec="seconds"),
        "ttl_sec": int(ttl_sec),
        "ok": all_ok,
        "gates": gates,
    }
    _sign(receipt, _hmac_key(hmac_key))
    return receipt


def verify_entry_receipt(
    receipt_path: str | Path,
    *,
    expected_entry: str | None = None,
    expected_task_id: str | None = None,
    expected_git_head: str | None = None,
    now: datetime | None = None,
    max_age_sec: int | None = None,
    require_signature: bool = False,
    hmac_key: str | None = None,
) -> list[str]:
    """核验机签回执：HMAC 验签、防过期、防张冠李戴。返回错误列表。

    require_signature=True（strict）时无密钥或无签/验签失败一律拒绝；
    无密钥且不要求签名时仅校验 sha256（防手改不防造假，明标降级）。
    """
    p = Path(receipt_path)
    if not p.is_file():
        return [f"机签入口回执未落盘：{p}"]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"机签入口回执 JSON 损坏：{exc}"]
    if not isinstance(doc, dict):
        return ["机签入口回执须为 JSON 对象"]

    errs: list[str] = []
    if doc.get("schema") != RECEIPT_SCHEMA:
        errs.append(f"机签回执 schema 不符：{doc.get('schema')!r}")

    claimed_sha = str(doc.get("sha256") or "")
    actual_sha = _canonical_sha256(doc)
    if not claimed_sha or not hmac.compare_digest(claimed_sha, actual_sha):
        errs.append("机签回执 sha256 校验失败（文件疑似被手工篡改）")
    key = _hmac_key(hmac_key)
    alg = str(doc.get("signature_alg") or "")
    sig = str(doc.get("signature") or "")
    if require_signature and not key:
        errs.append(
            f"strict 拒绝无签回执：未注入 {HMAC_KEY_ENV} 密钥无法验签"
            "（无密钥 sha256 仅防手改不防造假）"
        )
    elif key:
        expected_sig = hmac.new(
            key.encode("utf-8"), _canonical_blob(doc), hashlib.sha256
        ).hexdigest()
        if alg != "hmac-sha256" or not sig or not hmac.compare_digest(sig, expected_sig):
            errs.append("机签回执 HMAC 验签失败（伪造或无签回执被拒）")
    elif alg == "hmac-sha256":
        errs.append(f"机签回执为 HMAC 签名但未注入 {HMAC_KEY_ENV}，无法验签")

    if doc.get("ok") is not True:
        errs.append("机签回执 ok≠true（入口探针未通过，不许放行）")

    gates = doc.get("gates")
    if not isinstance(gates, dict) or not gates:
        errs.append("机签回执缺 gates 探针明细")
    else:
        for req_gate in ("auth_reachability", "dom_non_empty", "live_envelope", "freshness_advance"):
            g = gates.get(req_gate)
            if not isinstance(g, dict) or g.get("ok") is not True:
                errs.append(f"入口探针关卡未通过：{req_gate}")

    if expected_entry and str(doc.get("entry") or "").strip() != expected_entry.strip():
        errs.append(f"机签回执 entry「{doc.get('entry')}」与交付单「{expected_entry}」不符")
    if expected_task_id and str(doc.get("task_id") or "").strip() != expected_task_id.strip():
        errs.append(f"机签回执 task_id「{doc.get('task_id')}」与交付单「{expected_task_id}」不符")
    if expected_git_head:
        got_head = str(doc.get("git_head") or "").strip()
        want_head = expected_git_head.strip()
        head_ok = bool(got_head) and got_head != "unknown" and (
            got_head == want_head
            or (len(got_head) >= 7 and want_head.startswith(got_head))
            or (len(want_head) >= 7 and got_head.startswith(want_head))
        )
        if not head_ok:
            errs.append(f"机签回执 git_head「{got_head}」与当前提交「{want_head}」不符")

    try:
        at = datetime.fromisoformat(str(doc.get("at") or "").replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=CST)
        age = (_now_cst(now) - at.astimezone(CST)).total_seconds()
        limit = int(max_age_sec if max_age_sec is not None else (doc.get("ttl_sec") or 1800))
        if age < -300:
            errs.append(f"机签回执时间戳为未来时刻（{int(age)}s）")
        elif age > limit:
            errs.append(f"机签回执已过期（{int(age)}s > {limit}s），须重新跑入口探针")
    except Exception:
        errs.append("机签回执缺合法时间戳 at")

    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="6 关入口自动验收探针")
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--entry", required=True)
    ap.add_argument("--entry-url", required=True)
    ap.add_argument("--data-url", default=None)
    ap.add_argument("--auth-header", default="X-Console-Token")
    # 鉴权令牌只读环境变量 CONSOLE_ENTRY_PROBE_AUTH_TOKEN，不走命令行（ps 可见）
    ap.add_argument("--marker", action="append", default=[])
    ap.add_argument("--interval-sec", type=float, default=0.5)
    ap.add_argument("--require-advance", action="store_true")
    ap.add_argument("--canary-url", default=None)
    ap.add_argument("--canary-expect", default=None)
    ap.add_argument("--ttl-sec", type=int, default=1800)
    ap.add_argument("--out", required=True, help="输出机签 entry-receipt.json 路径")
    a = ap.parse_args(argv)
    receipt = run_entry_probe(
        task_id=a.task_id,
        entry=a.entry,
        entry_url=a.entry_url,
        data_url=a.data_url,
        auth_header=a.auth_header,
        auth_token=os.environ.get(AUTH_TOKEN_ENV) or None,
        dom_markers=a.marker,
        interval_sec=a.interval_sec,
        require_advance=a.require_advance,
        canary_url=a.canary_url,
        canary_expect=a.canary_expect,
        ttl_sec=a.ttl_sec,
    )
    out_p = Path(a.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(receipt, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"ok": receipt["ok"], "out": str(out_p), "sha256": receipt["sha256"]}, ensure_ascii=False))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
