#!/usr/bin/env python3
"""Project observed quota against the authoritative configured BOT roster.

This is a read-only projection, not an execution receipt. The existing
model_resources runtime performs pre-prompt fallback; this module never
writes a new binding or claims a provider has been switched.

席位判定核 (每席 status/routeStatus 合并/fallback_candidate/alerts/
truth 透传) 为 Rust 单判定 console-core bot-quota-check (加速Rust3);
本模块只提取事实 (registry/index/quota/truth 查找、route_evidence
结果、binding_problem、funding、stale_reason、时间) 并组装顶层投影。
二进制缺失/超时/畸形 (含结构合法但语义伪造, 解码结构护栏拦截)
fail-closed: stale 明标 + 席位 status=
unavailable + engine=rust-unavailable, 不回落 Python 造绿。回滚
BOT_QUOTA_RUST_CHECK=0 纯 Python 原判定降级非等价, 输出带
engine=python-degraded 明标, 只许限时应急。
"""
import datetime
import fcntl
import importlib.util
import json
import math
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "orca"), str(HERE.parent / "collector")]
import model_resources as runtime
import resource_config
import quota_evidence as qe
import bots_map

DATA = pathlib.Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
QUOTA = pathlib.Path(os.environ.get("QUOTA_SRC", DATA / "quota-live.json"))
OUT = DATA / "bot-quota-live.json"


def build_channels(quota, stale_reason=None):
    channels = []
    for c in bots_map.CHANNEL_LEDGER:
        # Static descriptions are historical metadata, never a current login test.
        action = dict(c.get("action", {}))
        channels.append({"provider": c["provider"], "label": c["label"],
                         "channelType": c["channelType"], "connector": c.get("connector"),
                         "channelTypeLabel": bots_map.CHANNEL_TYPE_LABELS.get(c["channelType"]),
                         "status": "unchecked", "statusLabel": "未核验", "verifiedAt": None,
                         "statusBasis": "historical_metadata", "action": action})
    return channels


TRUTH_MAX_AGE_SEC = 45  # 真相源自动重生成节流 (高标准验收7: 原3600使seat-bindings
# age锯齿达3600+周期, 验收5实测1347秒超120判据; 重建实测2.9秒且本模块经
# snapshot_loop 每轮子进程调用, 降闸不需重启常驻。周期约62秒时age上限约
# 45+62+3=110秒<120; verified骤降守卫不变, 骤降仍拒覆盖旧真相源)


def _read_json_doc(path):
    try:
        doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def _age_sec(iso, now):
    try:
        t = datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=datetime.timezone.utc)
        return (now - t).total_seconds()
    except (ValueError, TypeError):
        return None


def _roster_sync(data_dir, truth_doc=None, force=False):
    """名册自动重生成 (指南落地12): 共用 agent_roster.regenerate 唯一
    入口, 异常转 failed 明标不穿透投影。force 仅兼容透传: 每轮
    (含新鲜轮) 都全量重构建对账, skipped 须三指纹相等 (现有
    内容复算=字段=新构建), 手改/org 单独变更/伪造回填均修复。"""
    data_dir = pathlib.Path(data_dir)
    out = data_dir / "agent-roster.json"
    scripts = HERE.parent.parent / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        import agent_roster
        return agent_roster.regenerate(
            data_dir / "seat-bindings.json",
            data_dir / "organization.json", agent_roster.DEFAULT_GATE,
            out, bindings_doc=truth_doc, force=force, auto=True)
    except Exception as exc:  # noqa: BLE001 失败明标不造绿
        return {"out": str(out), "status": "failed", "ok": False,
                "error": f"{type(exc).__name__}: {exc} (旧名册未覆盖)"}
    finally:
        sys.path.remove(str(scripts))


def _roster_skipped(reason):
    return {"status": "skipped", "ok": False, "reason": reason}


def ensure_truth_fresh(data_dir=DATA, now=None):
    """投影 unbound 真相源自动刷新 (加速前端10)。

    bot-quota 席位 status=unbound 是 org route 未登记口径, 真相在
    seat-bindings.json + org-bindings-reconcile.json。此前两者靠人工
    generate/write, 真相源重生成后对账投影过期 (onboarded 12≠13 实测),
    且 >26 小时预检拦派。现投影重算前自动核: 真相源缺失/年龄>45s/
    对账缺失或 truthFingerprint 与真相源不一致 -> 自动重生成真相源+
    对账 (flock 单写者, 原子替换)。席位档案目录不存在 (开箱 clone)
    不生成、不覆盖旧文件, 明标 skipped; 失败明标 error 不造绿。
    BOT_QUOTA_TRUTH_REFRESH=0 关自动 (降级明标)。
    名册自动跟随 (指南落地12): 真相源重生成后同轮调
    agent_roster.regenerate 重生成 agent-roster.json; 真相源新鲜轮
    亦每次全量重构建对账 (skipped 须三指纹相等), 手改/org 单独
    变更/伪造回填/漂移/缺失/半更新自动修复, 一致 skipped 可观测。
    名册 failed/开关关 -> ok=False 明标不
    报成功, 旧名册不覆盖。状态透传 truthRefresh.roster。
    返回状态 dict 透传投影 truthRefresh。
    """
    now = now or datetime.datetime.now(datetime.timezone.utc)
    data_dir = pathlib.Path(data_dir)
    if os.environ.get("BOT_QUOTA_TRUTH_REFRESH", "").strip() == "0":
        return {"ok": False, "skipped": True,
                "reason": "BOT_QUOTA_TRUTH_REFRESH=0 已关真相源自动刷新",
                "roster": {"status": "skipped", "ok": False,
                           "reason": "真相源自动刷新已关, 名册亦不自动跟随"
                                     " (降级明标)"}}
    truth = _read_json_doc(data_dir / "seat-bindings.json")
    recon = read_truth_reconcile(data_dir)
    age = _age_sec(truth.get("generatedAt"), now) if truth else None
    reasons = []
    if truth is None:
        reasons.append("真相源缺失/损坏")
    elif age is None or age > TRUTH_MAX_AGE_SEC or age < -300:
        reasons.append(f"真相源年龄 {age}s 超 {TRUTH_MAX_AGE_SEC}s/不可解析")
    if recon is None:
        reasons.append("对账投影缺失/损坏")
    elif truth is not None and recon.get("truthFingerprint") != truth.get("fingerprint"):
        reasons.append("对账 truthFingerprint 与真相源不一致(过期投影)")
    if not reasons:
        # 真相源新鲜轮亦全量对账名册 (指南落地12 返工): 手改/org
        # 单独变更/伪造回填/半更新/漂移/缺失自动修复, 三指纹一致
        # 才 skipped。持真相源锁防与另一进程刷新竞态写旧册;
        # 锁忙明标 skipped (刷新进程同轮会重生成名册)。
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            lock_f = open(data_dir / ".truth-refresh.lock", "a+")
        except OSError as exc:
            roster = {"status": "failed", "ok": False,
                      "error": f"{type(exc).__name__}: {exc}"}
            return {"ok": False, "refreshed": False, "truthAgeSec": age,
                    "truthFingerprint": truth.get("fingerprint"),
                    "roster": roster,
                    "error": f"名册自动重生成失败: {roster['error']}"}
        try:
            try:
                fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return {"ok": True, "refreshed": False, "truthAgeSec": age,
                        "truthFingerprint": truth.get("fingerprint"),
                        "roster": {"status": "skipped", "ok": True,
                                   "reason": "另一进程正在刷新真相源, "
                                             "名册由其同轮重生成"}}
            roster = _roster_sync(data_dir, truth_doc=truth, force=False)
        finally:
            lock_f.close()
        result = {"ok": roster["ok"], "refreshed": False,
                  "truthAgeSec": age,
                  "truthFingerprint": truth.get("fingerprint"),
                  "roster": roster}
        if not roster["ok"]:
            result["error"] = ("名册自动重生成未跟上: "
                               f"{roster.get('error') or roster.get('reason')}")
        return result
    seats_dir = pathlib.Path(os.environ.get(
        "SEAT_BINDINGS_SEATS_DIR",
        pathlib.Path.home() / "workspace" / "bots")).expanduser()
    # 有效性判据: 至少一席 INSTRUCTION.md 真在 (垃圾目录非空不算,
    # 防把 verified 真相源覆盖成 verified0 毁好数据, 刑部条件2)
    try:
        valid_seats = seats_dir.is_dir() and any(
            (d / "INSTRUCTION.md").is_file()
            for d in seats_dir.iterdir() if d.is_dir())
    except OSError:
        valid_seats = False
    if not valid_seats:
        return {"ok": False, "skipped": True, "reasons": reasons,
                "reason": f"席位档案目录无有效席位(INSTRUCTION.md): {seats_dir}, 不生成不覆盖",
                "roster": _roster_skipped("真相源未重生成, 名册未动")}
    # 条件1: mkdir/锁 open 纳入失败明标, 不穿透崩投影
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        lock_f = open(data_dir / ".truth-refresh.lock", "a+")
    except OSError as exc:
        return {"ok": False, "refreshed": False, "reasons": reasons,
                "error": f"{type(exc).__name__}: {exc}",
                "roster": _roster_skipped("真相源未重生成, 名册未动")}
    try:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"ok": False, "skipped": True, "reasons": reasons,
                    "reason": "另一进程正在刷新真相源, 本轮跳过",
                    "roster": {"status": "skipped", "ok": True,
                               "reason": "另一进程刷新中, 名册由其同轮重生成"}}
        scripts = HERE.parent.parent / "scripts"
        sys.path.insert(0, str(scripts))
        try:
            import seat_bindings as sb
            import org_bindings_reconcile as obr
        finally:
            sys.path.remove(str(scripts))
        skills_dir = pathlib.Path(os.environ.get(
            "SEAT_BINDINGS_SKILLS_DIR", sb.DEFAULT_SKILLS)).expanduser()
        doc = sb.build(seats_dir, skills_dir, data_dir)
        old_verified = ((truth or {}).get("summary") or {}).get("verified", 0)
        new_verified = (doc.get("summary") or {}).get("verified", 0)
        if old_verified and not new_verified:
            return {"ok": False, "skipped": True, "reasons": reasons,
                    "reason": f"新真相源 verified {old_verified}->0 骤降疑档案损坏, 不覆盖旧真相源",
                    "roster": _roster_skipped("真相源未重生成, 名册未动")}
        for name, payload in (("seat-bindings.json", doc),):
            out = data_dir / name
            tmp = out.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            os.replace(tmp, out)
        recon_doc = obr.build_doc(data_dir, seats_dir=seats_dir,
                                  skills_dir=skills_dir)
        out = data_dir / "org-bindings-reconcile.json"
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(recon_doc, ensure_ascii=False, indent=1) + "\n",
                       encoding="utf-8")
        os.replace(tmp, out)
        # 名册同轮自动跟随 (指南落地12): 失败 ok=False 明标半更新,
        # 旧名册不覆盖, 下轮新鲜轮全量对账自动修复
        roster = _roster_sync(data_dir, truth_doc=doc, force=True)
        result = {"ok": roster["ok"], "refreshed": True, "reasons": reasons,
                  "truthFingerprint": doc.get("fingerprint"),
                  "summary": doc.get("summary"),
                  "reconcileSummary": recon_doc.get("summary"),
                  "roster": roster}
        if not roster["ok"]:
            result["error"] = ("真相源已重生成、名册未跟上: "
                               f"{roster.get('error') or roster.get('reason')}")
        return result
    except Exception as exc:  # 失败明标, 旧真相源/对账不覆盖不造绿
        return {"ok": False, "refreshed": False, "reasons": reasons,
                "error": f"{type(exc).__name__}: {exc}",
                "roster": _roster_skipped("刷新异常, 名册未同步明标")}
    finally:
        lock_f.close()


def read_truth_reconcile(data_dir=DATA):
    """org bindings 与真相源对账投影（org_bindings_reconcile.py 生成）。
    缺失/损坏返回 None 明标未对账，不编真相源口径。"""
    try:
        doc = json.loads((pathlib.Path(data_dir) / "org-bindings-reconcile.json")
                         .read_text(encoding="utf-8"))
        if doc.get("schema") != "org-bindings-reconcile/v1":
            return None
        return doc
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _apply_current_bindings(seats, alerts, quota, now, stale_reason, truth,
                            force_status=None):
    """现绑真相源覆盖显示判定 (夜刷新修复)。

    registry bindings 是 org 候选序, 不是现绑: 旧判定按候选序取主通道、
    额度不够就给 fallback_candidate/recommendedProvider, 控制台遂显示
    成已自动换绑到候选通道 (如 GLM), 与 seat-bindings 真相源现绑
    (DeepSeek/Gemini 中转等) 不符。truth 在场时以 truthChannel 为现绑
    唯一口径: configured/current 显示现绑, candidates 只列现绑, 删除
    recommendedProvider, status 只报现绑通道额度证据; 额度不够/未映射
    只报警明标, 不自作主张换绑, 换绑走正规程序 (改档案+真测+审查)。
    boundProvider 强制 None: 额度投影不是执行回执, 不升级。truth 缺席
    或无有效席位时原样返回, org 候选判定保留给派发门对照。truth 记录
    缺 orgSeatId/重复/truthChannel 为空不参与覆盖 (防错配与混口径)。
    """
    if not truth or not isinstance(truth.get("seats"), list):
        return seats, alerts
    sid_counts = {}
    for s in truth["seats"]:
        if isinstance(s, dict) and isinstance(s.get("orgSeatId"), str) and s.get("orgSeatId"):
            sid_counts[s["orgSeatId"]] = sid_counts.get(s["orgSeatId"], 0) + 1
    truth_by_seat = {}
    for s in truth["seats"]:
        if not isinstance(s, dict):
            continue
        sid, channel = s.get("orgSeatId"), s.get("truthChannel")
        if not isinstance(sid, str) or not isinstance(channel, str) or not sid or not channel or sid_counts.get(sid, 0) > 1:
            continue
        truth_by_seat[sid] = s
    if not truth_by_seat:
        return seats, alerts
    truth_names = {row.get("seat") for row in seats
                   if row.get("seatId") in truth_by_seat and row.get("seat")}
    # stale/降级时不删旧告警 (防静默清空), 只覆盖现绑显示字段
    kept_alerts = list(alerts) if (force_status or stale_reason) else [
        a for a in alerts if not (
        isinstance(a, dict) and a.get("seat") in truth_names
        and a.get("status") in ("fallback_candidate", "auto_replaced",
                                "low_quota", "quota_unknown",
                                "provider_missing", "read_failed",
                                "pending_registration", "quota_unmapped",
                                "metered_disabled", "source_missing_or_changed",
                                "model_not_authorized", "check_unavailable",
                                "unverified_binding"))]
    for row in seats:
        t = truth_by_seat.get(row.get("seatId"))
        if not t:
            continue
        channel = t["truthChannel"]
        row["configuredProvider"] = channel
        row["currentProvider"] = channel
        row["bindingSource"] = "seat-bindings-truth"
        row["candidates"] = [channel]
        row["boundProvider"] = None
        row.pop("recommendedProvider", None)
        row["truthChannel"] = channel
        row["truthVerificationStatus"] = t.get("verificationStatus")
        row["truthRouteState"] = t.get("routeState")
        if force_status or stale_reason:
            row["status"] = force_status or "stale"
            row["weekRemainPct"] = None
            continue
        evidence = qe.route_evidence(quota, channel, None, now)
        row["weekRemainPct"] = evidence.get("weekRemainPct")
        row["status"] = evidence.get("status") or "quota_unknown"
        if row["status"] == "quota_ok" \
                and t.get("verificationStatus") != "已核实":
            row["status"] = "unverified_binding"
        if row["status"] != "quota_ok":
            kept_alerts.append({
                "seat": row.get("seat"), "from": channel, "to": None,
                "reason": (f"现绑通道 {channel} 额度状态：{row['status']}；"
                           "只报警明标，不自动换绑，换绑走正规程序"),
                "status": row["status"]})
    return seats, kept_alerts


def _evaluate_python(quota, registry, index, *, now=None, error=None, truth=None):
    """Python 原判定, 仅供 BOT_QUOTA_RUST_CHECK=0 回滚与矩阵对照。"""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stale_reason = qe.freshness(quota, now) or error
    seats, alerts = [], []
    for sid, record in registry["seats"].items():
        routes = []
        for binding in record["bindings"]:
            source = index.get(binding["sourceId"], {})
            provider = source.get("quotaProvider")
            problem = resource_config.binding_problem(binding, index)
            evidence = qe.route_evidence(quota, provider, binding["model"], now)
            if stale_reason:
                evidence = {"status": "stale", "weekRemainPct": None,
                            "limitingRemainPct": None, "windows": []}
            routes.append({"provider": provider, "platform": binding["platform"],
                           "model": binding["model"],
                           **evidence, "routeStatus": problem or (
                               "metered_disabled" if source.get("funding") == "metered" else "configured")})
        primary = routes[0] if routes else None
        status = "stale" if stale_reason else (primary["status"] if primary else "unbound")
        if primary and primary["routeStatus"] != "configured" and not stale_reason:
            status = primary["routeStatus"]
        row = {"seatId": sid, "seat": record["displayName"],
               "configuredProvider": primary["provider"] if primary else None,
               "boundProvider": None,  # no execution receipt in a quota snapshot
               "candidates": [r["provider"] for r in routes if r["provider"]],
               "weekRemainPct": primary["weekRemainPct"] if primary else None,
               "status": status, "routes": routes}
        if truth:
            # 真相源口径与 org route 口径分开：status=unbound 只说 org
            # route 未登记，truthChannel/verificationStatus 说真测绑定；
            # boundProvider 仍 None（额度快照不是执行回执，不升级）。
            t = next((s for s in truth.get("seats", [])
                      if s.get("orgSeatId") == sid), None)
            if t:
                row.update({"truthChannel": t["truthChannel"],
                            "truthVerificationStatus": t["verificationStatus"],
                            "truthRouteState": t["routeState"]})
        if not stale_reason and primary and status not in ("quota_ok", "quota_unmapped"):
            nxt = next((r for r in routes[1:] if r["status"] == "quota_ok"
                        and r["routeStatus"] == "configured"
                        and r["provider"] != primary["provider"]), None)
            if nxt:
                row["recommendedProvider"] = nxt["provider"]
                row["status"] = "fallback_candidate"
            alerts.append({"seat": row["seat"], "from": primary["provider"],
                           "to": nxt["provider"] if nxt else None,
                           "reason": f"主通道额度状态：{status}；" +
                           ("已发现额度候选，待核验确认，尚未换绑"
                            if nxt else "无已核实额度候选，需核对"),
                           "status": row["status"]})
        seats.append(row)
    channels = build_channels(quota, stale_reason)
    return {"channelTypeLabels": dict(bots_map.CHANNEL_TYPE_LABELS),
            "channelTypeNotes": dict(bots_map.CHANNEL_TYPE_NOTES),
            "channelStatusLabels": dict(bots_map.CHANNEL_STATUS_LABELS), "channels": channels,
            "schema": "bot-quota/v2", "checkedAt": now.isoformat(),
            "quotaFetchedAt": quota.get("fetched_at"),
            "lowWeekPct": qe.LOW_PCT, "stale": bool(stale_reason),
            "staleReason": stale_reason, "maxQuotaAgeSec": qe.max_age(),
            "quotaAgeSec": qe.age_seconds(quota.get("fetched_at"), now),
            "bindingVerified": False, "seats": seats, "alerts": alerts,
            "truthReconcile": ({"generatedAt": truth.get("generatedAt"),
                                "summary": truth.get("summary")}
                               if truth else None),
            "truthRefresh": None}


# ---- Rust 单判定薄壳 (加速Rust3) ----
ENGINE = "python" if os.environ.get("BOT_QUOTA_RUST_CHECK", "").strip() == "0" else "rust"
DEGRADED = ENGINE == "python"
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return pathlib.Path(env).expanduser()
    return HERE.parent / "core-rust" / "target" / "release" / "console-core"


def _encode(v):
    """事实值编码保类型/键序: int/float 带标签, tuple/dict 带标记对。

    非 JSON 类型 (set/bytes/自定义对象) 编码为 __other_type 透传不保真;
    原版此类值落盘 atomic_json 亦失败, 生产输入为 JSON 域。
    """
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        out = {"__pnum": True, "kind": "int", "repr": str(v)}
        try:
            out["value"] = float(v)
        except OverflowError:
            out["value"] = 0
            out["special"] = "inf" if v > 0 else "-inf"
        return out
    if isinstance(v, float):
        out = {"__pnum": True, "kind": "float"}
        if math.isfinite(v):
            out["value"] = v
        else:
            out["value"] = 0
            out["special"] = "nan" if math.isnan(v) else ("inf" if v > 0 else "-inf")
        return out
    if isinstance(v, list):
        return [_encode(x) for x in v]
    if isinstance(v, tuple):
        return {"__tuple": [_encode(x) for x in v]}
    if isinstance(v, dict):
        return {"__dict": [[_encode(k), _encode(x)] for k, x in v.items()]}
    return {"__other_type": type(v).__name__}


def _decode(v):
    if isinstance(v, list):
        return [_decode(x) for x in v]
    if isinstance(v, dict):
        if set(v) == {"__dict"}:
            return {_decode(k): _decode(x) for k, x in v["__dict"]}
        if set(v) == {"__tuple"}:
            return tuple(_decode(x) for x in v["__tuple"])
        if v.get("__pnum") is True:
            if v.get("kind") == "int":
                return int(v["repr"]) if v.get("repr") else int(v["value"])
            special = v.get("special")
            if special:
                return {"inf": math.inf, "-inf": -math.inf, "nan": math.nan}[special]
            return float(v["value"])
        if set(v) == {"__other_type"}:
            return dict(v)
        return {k: _decode(x) for k, x in v.items()}
    return v


def _extract_case(quota, registry, index, now, error, truth):
    """按原判定访问序提取事实; 判定本身不在此发生。

    返回 (Rust case, stale_reason 原值, fail-closed 组装用原始事实)。
    """
    stale_reason = qe.freshness(quota, now) or error
    seat_cases, seat_facts = [], []
    for sid, record in registry["seats"].items():
        route_cases, route_facts = [], []
        for binding in record["bindings"]:
            source = index.get(binding["sourceId"], {})
            provider = source.get("quotaProvider")
            problem = resource_config.binding_problem(binding, index)
            model = binding["model"]
            evidence = qe.route_evidence(quota, provider, model, now)
            platform = binding["platform"]
            funding = source.get("funding") if not problem else None
            route_cases.append({
                "provider": _encode(provider), "platform": _encode(platform),
                "model": _encode(model), "evidence": _encode(evidence),
                "problem": _encode(problem), "funding": _encode(funding),
                "statusStr": (str(evidence["status"])
                              if isinstance(evidence, dict) and "status" in evidence
                              and not isinstance(evidence["status"], str) else None),
                "problemStr": (str(problem) if problem
                               and not isinstance(problem, str) else None),
            })
            route_facts.append({"provider": provider, "platform": platform,
                                "model": model, "evidence": evidence})
        display = record["displayName"]
        truth_seat = None
        if truth:
            truth_seat = next((s for s in truth.get("seats", [])
                               if s.get("orgSeatId") == sid), None)
        seat_cases.append({"seatId": _encode(sid), "seat": _encode(display),
                           "routes": route_cases,
                           "truth": _encode(truth_seat) if truth_seat is not None else None})
        seat_facts.append({"seatId": sid, "seat": display,
                           "routes": route_facts, "truth": truth_seat})
    case = {"staleReason": _encode(stale_reason), "seats": seat_cases}
    return case, stale_reason, seat_facts


def _run_bot_quota_rust(cases):
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary_missing_or_not_executable: {binp}"
    try:
        proc = subprocess.run(
            [str(binp), "bot-quota-check", "--stdin"],
            input=json.dumps({"cases": cases}, ensure_ascii=False),
            capture_output=True, text=True, timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return None, f"timeout_{_RUST_TIMEOUT_SEC}s"
    except (OSError, UnicodeEncodeError) as exc:
        return None, f"spawn_error: {exc}"
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return None, f"malformed_output: {(proc.stdout or '').strip()[:200]}"
    if proc.returncode != 0 or not isinstance(doc, dict) or doc.get("ok") is not True \
            or not isinstance(doc.get("results"), list) \
            or len(doc["results"]) != len(cases):
        return None, f"rc={proc.returncode}: {str(doc)[:200]}"
    return doc["results"], None


_REQUIRED_SEAT_KEYS = {"seatId", "seat", "configuredProvider", "boundProvider",
                       "candidates", "weekRemainPct", "status", "routes"}


def _decode_result(result, seat_facts=None):
    """结构化解码 Rust 结果; keyError/typeError 标记按原异常口径抛出。

    形状不符抛 ValueError, 调用方按畸形 fail-closed。护栏是形状校验
    不是判定 (加速Rust3 刑部条件1): 必填键齐、boundProvider 恒 None、
    alerts reason 为 str 恒验; 传 seat_facts 时 (生产 evaluate 必传)
    再验席数/seatId 同序对应事实、status 为 str、routes 长度对应事实
    路由数, 结构合法但语义伪造的结果 (空 seats、boundProvider 升级、
    quota_ok 伪造) 不放行。合成等价层直调不传事实: status/problem
    非 str 是等价对照域, 生产事实 status 恒 str, 故 status 护栏只在
    传事实时生效。
    """
    if not isinstance(result, dict):
        raise ValueError("result 不是对象")
    if "keyError" in result:
        raise KeyError(result["keyError"])
    if "typeError" in result:
        raise TypeError(result["typeError"])
    seats, alerts = result.get("seats"), result.get("alerts")
    if not isinstance(seats, list) or not isinstance(alerts, list):
        raise ValueError("seats/alerts 不是数组")
    out_seats = []
    for row in seats:
        if not isinstance(row, dict):
            raise ValueError("seat 不是对象")
        decoded = {}
        for k, v in row.items():
            if k == "routes":
                if not isinstance(v, list):
                    raise ValueError("routes 不是数组")
                routes = []
                for route in v:
                    if not isinstance(route, dict) or set(route) != {"__route"} \
                            or not isinstance(route["__route"], list):
                        raise ValueError("route 形状不符")
                    routes.append({_decode(kk): _decode(vv)
                                   for kk, vv in route["__route"]})
                decoded[k] = routes
            elif k == "candidates":
                if not isinstance(v, list):
                    raise ValueError("candidates 不是数组")
                decoded[k] = [_decode(x) for x in v]
            else:
                decoded[k] = _decode(v)
        if not _REQUIRED_SEAT_KEYS <= set(decoded):
            raise ValueError(
                f"seat 必填键缺失: {sorted(_REQUIRED_SEAT_KEYS - set(decoded))}")
        if decoded["boundProvider"] is not None:
            raise ValueError("boundProvider 必须为 None (不升级)")
        out_seats.append(decoded)
    out_alerts = []
    for alert in alerts:
        if not isinstance(alert, dict):
            raise ValueError("alert 不是对象")
        if not isinstance(alert.get("reason"), str):
            raise ValueError("alert reason 必须为 str")
        out_alerts.append({k: (v if k == "reason" else _decode(v))
                           for k, v in alert.items()})
    if seat_facts is not None:
        if len(out_seats) != len(seat_facts):
            raise ValueError(
                f"席数不符: 结果 {len(out_seats)} 事实 {len(seat_facts)}")
        for decoded, fact in zip(out_seats, seat_facts):
            if type(decoded["seatId"]) is not type(fact["seatId"]) \
                    or decoded["seatId"] != fact["seatId"]:
                raise ValueError(
                    f"seatId 同序不符: 结果 {decoded['seatId']!r} "
                    f"事实 {fact['seatId']!r}")
            if not isinstance(decoded["status"], str):
                raise ValueError("status 必须为 str")
            if len(decoded["routes"]) != len(fact["routes"]):
                raise ValueError(
                    f"routes 长度不符: 结果 {len(decoded['routes'])} "
                    f"事实 {len(fact['routes'])}")
    return out_seats, out_alerts


def _unavailable_seats(seat_facts, stale_reason):
    """Rust 不可用 fail-closed 投影: 席位 unavailable, 不出候选/alert。"""
    seats = []
    for fact in seat_facts:
        routes = []
        for r in fact["routes"]:
            evidence = ({"status": "stale", "weekRemainPct": None,
                         "limitingRemainPct": None, "windows": []}
                        if stale_reason else r["evidence"])
            route = {"provider": r["provider"], "platform": r["platform"],
                     "model": r["model"]}
            if isinstance(evidence, dict):
                route.update(evidence)
            route["routeStatus"] = "unavailable"
            routes.append(route)
        primary = routes[0] if routes else None
        row = {"seatId": fact["seatId"], "seat": fact["seat"],
               "configuredProvider": primary["provider"] if primary else None,
               "boundProvider": None,
               "candidates": [r["provider"] for r in routes if r["provider"]],
               "weekRemainPct": (primary.get("weekRemainPct")
                                 if primary else None),
               "status": "unavailable", "routes": routes}
        t = fact["truth"]
        if t is not None:
            row.update({"truthChannel": t.get("truthChannel"),
                        "truthVerificationStatus": t.get("verificationStatus"),
                        "truthRouteState": t.get("routeState")})
        seats.append(row)
    return seats


def evaluate(quota, registry, index, *, now=None, error=None, truth=None,
             truth_refresh=None):
    """Rust 单判定; 回滚档走 Python 原判定 (降级非等价明标)。"""
    global LAST_RUST_ERROR
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if DEGRADED:
        result = _evaluate_python(quota, registry, index, now=now,
                                  error=error, truth=truth)
        result["engine"] = "python-degraded"
        result["truthRefresh"] = truth_refresh
        return result
    case, stale_reason, seat_facts = _extract_case(
        quota, registry, index, now, error, truth)
    results, err = _run_bot_quota_rust([case])
    engine = None
    if err:
        LAST_RUST_ERROR = err
        seats = _unavailable_seats(seat_facts, stale_reason)
        alerts = []
        stale_reason = stale_reason or f"bot_quota_rust_unavailable: {err}"
        engine = "rust-unavailable"
    else:
        if isinstance(results[0], dict) and (
                "keyError" in results[0] or "typeError" in results[0]):
            _decode_result(results[0])  # 原异常口径, 不吞
        try:
            seats, alerts = _decode_result(results[0], seat_facts)
        except (ValueError, AttributeError, KeyError, TypeError) as exc:
            LAST_RUST_ERROR = f"malformed_result: {exc}"
            seats = _unavailable_seats(seat_facts, stale_reason)
            alerts = []
            stale_reason = stale_reason or (
                f"bot_quota_rust_unavailable: {LAST_RUST_ERROR}")
            engine = "rust-unavailable"
        else:
            LAST_RUST_ERROR = None
    if engine:
        seats, alerts = _apply_current_bindings(
            seats, alerts, quota, now, stale_reason, truth,
            force_status="unavailable")
    channels = build_channels(quota, stale_reason)
    result = {"channelTypeLabels": dict(bots_map.CHANNEL_TYPE_LABELS),
              "channelTypeNotes": dict(bots_map.CHANNEL_TYPE_NOTES),
              "channelStatusLabels": dict(bots_map.CHANNEL_STATUS_LABELS),
              "channels": channels,
              "schema": "bot-quota/v2", "checkedAt": now.isoformat(),
              "quotaFetchedAt": quota.get("fetched_at"),
              "lowWeekPct": qe.LOW_PCT, "stale": bool(stale_reason),
              "staleReason": stale_reason, "maxQuotaAgeSec": qe.max_age(),
              "quotaAgeSec": qe.age_seconds(quota.get("fetched_at"), now),
              "bindingVerified": False, "seats": seats, "alerts": alerts,
              "truthReconcile": ({"generatedAt": truth.get("generatedAt"),
                                  "summary": truth.get("summary")}
                                 if truth else None)}
    result["truthRefresh"] = truth_refresh
    if engine:
        result["engine"] = engine
    return result


def main():
    quota = qe.read_json(QUOTA)
    error = None
    try:
        _, registry, index, _ = resource_config.snapshot(DATA, runtime)
    except (OSError, ValueError, TypeError, KeyError):
        registry, index, error = {"seats": {}}, {}, "roster_unreadable"
    truth_refresh = ensure_truth_fresh(DATA)
    truth = read_truth_reconcile(DATA)
    result = evaluate(quota, registry, index, error=error,
                      truth=truth, truth_refresh=truth_refresh)
    # 现绑覆盖只在投影出口做, 判定层保持 Rust 单源矩阵等价
    result["seats"], result["alerts"] = _apply_current_bindings(
        result["seats"], result["alerts"], quota,
        datetime.datetime.now(datetime.timezone.utc),
        result.get("staleReason"), truth)
    runtime.atomic_json(OUT, result)
    print(f"wrote {OUT} seats={len(result['seats'])} alerts={len(result['alerts'])} stale={result['stale']}")
    return int(result["stale"])


if __name__ == "__main__":
    sys.exit(main())
