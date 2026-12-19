#!/usr/bin/env python3
"""supervisor_liveness_live.py — 监督存活 display 前端供给生成器（免费池11）。

把 supervisor_liveness 判定 + display（免费池8/10，CLI --json 同一
_display_fields）组装成前端可读的 backend/data/supervisor-liveness-live.json
（supervisor-liveness-live/v1），经 publish_web 唯一写者同源双发
public 与已存在的 dist，前端总览横幅接读。照 advisory_live 型接入
现有供给链（snapshot_loop 2h 步每轮生产+双发），不另建第二供给。

只读：读承诺账本 + workers 登记，复用 assess_batch_members 唯一判定
（只认实际动作、不认心跳/自报，口径见 supervisor_liveness 头注），
不写账本/登记/证据，不改判定/exit/wake。display 只供人读。

fail-closed：账本/登记读不到或形状坏 -> state=degraded 明标照发，
members=[] 且 counts 各计数为 null（未知不编 0、不假报无卡死）；
单行 display 计算异常（含 SystemExit，不捕 KeyboardInterrupt）该行
display={display_error} 且整档 degraded，verdict 照显不连坐。
无进行中批次成员时 state=ok、members=[]、counts 为真 0，前端须明标
「无可判成员，不假报全员存活」，不得把 0 疑似卡死读成全员存活。
供给脱敏（投影层收口，判定函数不动；免费池11返工刑部条件2）：
batch_id 置 null（前端不显示、无用标识不入发布文件，前端
isStrOrNull 校验不变）；完整 member/worker/batch id 在
last_action_source/notes/reasons 等字符串内一律打码（短 id 全
***）；证据路径相对/绝对同口径统一 [path]（含 /private/ 段、
含空格的证据上下文、引号内路径、Windows 盘符路径）；只留
display 脱敏 id，不带 heartbeat，运行态不带私密细节。

用法：
  python3 scripts/supervisor_liveness_live.py [--data-dir backend/data]
      [--out <supervisor-liveness-live.json>] [--now ISO]
退出码：0 state=ok（疑似卡死是业务判定不是供给故障，照样 0）；
1 state=degraded（档已写，明标照发）；2 用法错/写档失败。
"""
import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

SCHEMA = "supervisor-liveness-live/v1"
DEFAULT_DATA_DIR = REPO / "backend" / "data"
NOTE = ("监督存活只认实际动作（workers 起止登记/证据落盘/账本更新），"
        "心跳新鲜与自报在干不算进展；疑似卡死须监督核实处置，"
        "未知不等于正常，无可判成员不等于全员存活。")
_HOME_RE = re.compile(r"/(?:home|Users)/[^/\s\"']+(?:/[^\s\"',}\]]*)?")
_ABS_RE = re.compile(
    r"/(?:root|tmp|var|etc|opt|usr|private|mnt|data|srv|proc|sys)"
    r"(?:/[^\s\"',}\]]*)?")
# assess_member 事件来源串（判定函数不动，投影层清洗）：worker id
# 在括号内、证据路径在括号内（含空格也整段收）。
_WORKER_SRC_RE = re.compile(r"(workers (?:startedAt|finishedAt))（[^）]*）")
_EVIDENCE_SRC_RE = re.compile(r"证据文件 mtime（[^）]*）")
_EVIDENCE_NOTE_RE = re.compile(r"(证据文件不存在或不可 stat：)[^（]*")
# 引号内含 / 的串（错误文本回显路径，如 FileNotFoundError）整段打码。
_QUOTED_PATH_RE = re.compile(r"(['\"])[^'\"]*/[^'\"]*\1")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"'，。；：、）)\]}]*")
# 通用相对/绝对路径 token：分隔符停在空白与中文标点；是否路径形
# 由 _is_path_token 判（中文枚举「全缺失/不可解析/在未来」、日期
# 2026/12/20、schema 串不误伤）。
_PATH_TOKEN_RE = re.compile(r"[^\s\"'，。；：、（）()\[\]{}<>|]+")
_PATH_ROOTS = {"workspace", "backend", "scripts", "src", "docs", "home",
               "Users", "tmp", "private", "var", "etc", "opt", "usr",
               "root", "data", "srv", "mnt", "proc", "sys", "receipts",
               "bots", "public", "dist"}
# 常量/枚举/时间字段不 scrub（note 含「登记/证据」枚举、schema 含 /）。
_SCRUB_SKIP_KEYS = {"schema", "generatedAt", "state", "note", "verdict",
                    "baseline"}


def _mask_id(text):
    """完整 id 打码：长 id 留首尾 4（同 display mask_middle 口径），
    短 id 全 *** 不露全。"""
    if not isinstance(text, str) or not text:
        return "***"
    return text[:4] + "***" + text[-4:] if len(text) > 8 else "***"


def _row_secrets(row):
    """本行完整标识集合：member/batch/worker ids（投影打码用）。"""
    secrets = {row.get("member_id"), row.get("batch_id")}
    wids = row.get("worker_ids")
    if isinstance(wids, (list, tuple)):
        secrets.update(wids)
    return {s for s in secrets if isinstance(s, str) and s}


def _is_path_token(token):
    if "/" not in token:
        return False
    if token.startswith(("/", "~/", "./", "../")):
        return True
    segs = [s for s in token.split("/") if s]
    if not segs:
        return False
    if segs[0] in _PATH_ROOTS:
        return True
    if "." in segs[-1] and not segs[-1].startswith("."):
        return True  # 带扩展名的相对路径（含中文目录/文件名）
    # 纯 ASCII 多段且含字母：a/b/c 形；纯数字日期不算。
    return (token.count("/") >= 2 and token.isascii()
            and any(c.isalpha() for c in token))


def _scrub_text(value, secrets=()):
    """单字符串脱敏：已知完整 id 打码、事件来源括号清洗、证据/
    引号/盘符/通用路径统一 [path]（相对绝对同口径）。"""
    for secret in sorted(secrets, key=len, reverse=True):
        if secret in value:
            value = value.replace(secret, _mask_id(secret))
    value = _WORKER_SRC_RE.sub(
        lambda m: f"{m.group(1)}（{_mask_id(m.group(0).split('（', 1)[1][:-1])}）",
        value)
    value = _EVIDENCE_SRC_RE.sub("证据文件 mtime（[path]）", value)
    value = _EVIDENCE_NOTE_RE.sub(r"\1[path]", value)
    value = _QUOTED_PATH_RE.sub("[path]", value)
    value = _WIN_PATH_RE.sub("[path]", value)
    for prefix in (str(REPO) + "/", str(Path.home()) + "/"):
        value = value.replace(prefix, "")
    value = _PATH_TOKEN_RE.sub(
        lambda m: "[path]" if _is_path_token(m.group(0)) else m.group(0),
        value)
    return _ABS_RE.sub("[path]", _HOME_RE.sub("[path]", value))


def _scrub(value, secrets=()):
    """递归脱敏（键名同 scrub，常量/枚举/时间字段跳过）。"""
    if isinstance(value, str):
        return _scrub_text(value, secrets)
    if isinstance(value, dict):
        return {_scrub_text(k, secrets) if isinstance(k, str) else k:
                v if k in _SCRUB_SKIP_KEYS else _scrub(v, secrets)
                for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, secrets) for v in value]
    return value


def _project_row(row, display):
    """供给行投影：只留前端显示字段，batch_id 置 null、完整 id
    打码、证据路径 [path]，剥登记/心跳。"""
    secrets = _row_secrets(row)
    return _scrub({
        "batch_id": None,
        "fn": row.get("fn") or "",
        "verdict": row.get("verdict"),
        "applicable": bool(row.get("applicable")),
        "last_action": row.get("last_action"),
        "last_action_source": row.get("last_action_source"),
        "quiet_sec": row.get("quiet_sec"),
        "threshold_sec": row.get("threshold_sec"),
        "baseline": row.get("baseline"),
        "baseline_samples": row.get("baseline_samples"),
        "evidence_missing": bool(row.get("evidence_missing")),
        # 先脱敏后截断，防完整 id/路径被 300 字截断劈开残留。
        "notes": [_scrub_text(str(n), secrets)[:300]
                  for n in (row.get("notes") or [])],
        "display": display,
    }, secrets)


def collect(at, data_dir, assess_fn=None, display_fn=None):
    """组装 supervisor-liveness-live/v1 文档。assess_fn/display_fn 供单测注入。

    assess_fn(doc, workers_by_id, now) -> rows；display_fn(row) -> display dict。
    缺省真 import supervisor_liveness（判定+display 唯一实现）。"""
    reasons = []
    members = []
    all_secrets = set()
    counts = {"members": None, "suspected_stuck": None,
              "ok": None, "unknown": None}
    try:
        ledger_path = Path(data_dir) / "commitments.json"
        workers_path = Path(data_dir) / "workers-live.json"
        doc = json.loads(ledger_path.read_text(encoding="utf-8"))
        wdoc = json.loads(workers_path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) \
                or not isinstance(doc.get("commitments"), list) \
                or not isinstance(doc.get("batches", []), list):
            raise ValueError("账本形状不对（缺 commitments/batches 数组）")
        workers = wdoc.get("workers") if isinstance(wdoc, dict) else None
        if not isinstance(workers, list):
            raise ValueError("workers 登记形状不对（缺 workers 数组）")
        by_id = {w.get("id"): w for w in workers if isinstance(w, dict)}
        if assess_fn is None or display_fn is None:
            import supervisor_liveness as sl
            assess_fn = assess_fn or sl.assess_batch_members
            display_fn = display_fn or sl._display_fields
        rows = assess_fn(doc, by_id, at)
        if not isinstance(rows, list):
            raise ValueError("存活判定输出不是数组")
        for row in rows:
            if not isinstance(row, dict) \
                    or row.get("verdict") not in ("ok", "suspected_stuck",
                                                  "unknown"):
                raise ValueError("存活判定行形状不对（verdict 非三值）")
            try:
                display = display_fn(row)
                if not isinstance(display, dict):
                    raise ValueError("display 不是对象")
            except (Exception, SystemExit) as e:  # 不捕 KeyboardInterrupt
                display = {"display_error": type(e).__name__}
                reasons.append(
                    f"成员 display 计算失败（{type(e).__name__}），"
                    "该行只显判定不显 display 明细")
            all_secrets.update(_row_secrets(row))
            members.append(_project_row(row, display))
        counts = {
            "members": len(members),
            "suspected_stuck": sum(
                1 for m in members if m["verdict"] == "suspected_stuck"),
            "ok": sum(1 for m in members if m["verdict"] == "ok"),
            "unknown": sum(
                1 for m in members if m["verdict"] == "unknown"),
        }
    except (Exception, SystemExit) as e:  # 不捕 KeyboardInterrupt
        msg = f"监督存活源读不到：{type(e).__name__}: {e}"
        reasons.append(msg)
        members = []
        counts = {"members": None, "suspected_stuck": None,
                  "ok": None, "unknown": None}
    degraded = bool(reasons)
    return _scrub({
        "schema": SCHEMA,
        "generatedAt": at.astimezone(timezone.utc).isoformat(),
        "state": "degraded" if degraded else "ok",
        "degraded": degraded,
        "reasons": reasons,
        "note": NOTE,
        "counts": counts,
        "members": members,
    }, all_secrets)  # 全档再 scrub：跨行 id/reasons 错误文本同收口


def atomic_write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    ap.add_argument("--out", default=None,
                    help="输出路径（默认 <data-dir>/supervisor-liveness-live.json）")
    ap.add_argument("--now", default=None, help="评估时刻 ISO（测试用）")
    args = ap.parse_args(argv)
    if args.now:
        try:
            at = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        except ValueError:
            print(f"--now 不可解析：{args.now}", file=sys.stderr)
            return 2
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
    else:
        at = datetime.now(timezone.utc)
    data_dir = Path(args.data_dir).expanduser()
    out = Path(args.out).expanduser() if args.out \
        else data_dir / "supervisor-liveness-live.json"
    doc = collect(at, data_dir)
    try:
        atomic_write_json(out, doc)
    except OSError as e:
        print(f"supervisor-liveness-live 写档失败：{e}", file=sys.stderr)
        return 2
    print(json.dumps({"state": doc["state"], "degraded": doc["degraded"],
                      "reasons": doc["reasons"], "counts": doc["counts"],
                      "generatedAt": doc["generatedAt"]},
                     ensure_ascii=False))
    return 1 if doc["degraded"] else 0


if __name__ == "__main__":
    sys.exit(main())
