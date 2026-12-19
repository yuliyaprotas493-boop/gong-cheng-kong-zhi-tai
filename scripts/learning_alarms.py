#!/usr/bin/env python3
"""告警接线（运行制度第九节 9.7/9.9 的程序化，含 outbox 真投递）。

确定性、零模型。探针只报事实，本程序只做告警记录校验、指纹去重、
收件分工、逾期升级标记与每日汇总卡生成：

- 每条告警必带：探针名、读数、阈值、首次/最近发生、已自动处置什么、
  还差谁做什么（9.7）。缺探针名/读数/阈值/还差谁直接拒绝落盘。
- 收件分工（9.7）：额度→户部、记忆与技能→吏部、虚报与审查→刑部、
  职能与编制→中书，其余默认尚书；尚书恒为第一收件人，负责处置与升级。
  收件席（或尚书）空缺/通道未真通时直达用户并明标空缺席，
  不静默丢弃、不假装已收；尚书空缺时明标由 Muse 汇总直达用户。
- 指纹去重：同探针同读数不重复建条，只更新最近发生与发生次数；
  已解决后同指纹再发生视为新一轮，重新打开并保留上一轮解决留痕。
- 处置时限（9.7）：告警须在下一次每日汇总前处置或升级。emit 可带
  --next-daily-summary 定截止；未带时截止为首次发生 + --overdue-hours
  （默认 24 小时）。list/summary 以 --now 判定逾期（可测），逾期未处置
  标 escalated/overdue 并在汇总卡中升级直达用户；额度耗尽、通道失效、
  数据停更类（--immediate 或 severity=critical）当次汇总即升级，
  不等下一次。
- 汇总卡：summary 把全部未处置告警汇总成一张 markdown 卡（不逐条
  刷屏），修不了（--unfixable）/需拍板（--needs-decision）/逾期/
  收件空缺/当次升级的明标直达用户。
- 投递分两步、绝不假报送达：summary 只把汇总卡追加到 outbox 文件
  （默认 backend/data/learning/alarm-outbox.jsonl），条目明标
  delivery_status=not_delivered、delivered=false，不逐条往 outbox
  刷屏（emit 不写 outbox）。deliver 把 outbox 中全部未投递汇总卡
  组装成 backend/data/alarm-summary-live.json（生产者落源，同
  tasks-live 口径），经唯一写者 backend/hud/publish_web.py 一次
  调用同源双发 public 与已存在的 dist（--out 可覆），发布成功且
  逐处回读 sha256 与源字节一致后，才在 outbox 条目回写
  delivered=true、delivery_status=delivered、delivered_at 与
  delivery_evidence_hash；发布失败/回读缺失或 hash 不一致保持
  not_delivered 并 exit 1。已投递条目不重复发布（无未投递时
  deliver 幂等空转、不动同源文件）。outbox 损坏（坏 JSON、条目
  指纹与 created_at+markdown 复算不符、delivered 与
  delivery_status 自相矛盾、id 重复）拒绝投递且不覆盖原文件。
  前端已接读此文件（本地总览告警横幅），delivered只证供给面同源双发回读一致，≠用户已看到/已送达用户；空间部署+入口真验后才可报用户可见。
  发布载荷不带本机绝对路径：payload delivery.outs 与回写
  delivery_outs 只写同源根名（public/dist），summary markdown 内
  outbox 路径只写相对路径或文件名，指纹按新 markdown 重算。
  旧已投递条目不改、不重发（指纹仍按其原 markdown 校验，历史
  证据原样保留）；旧未投递条目 markdown 若含本机 home 绝对路径，
  deliver 在整表指纹校验通过后机制迁移：路径相对化、重算
  summary_fingerprint 并留痕 path_redaction（原指纹/替换数/时刻），
  id 与 created_at 不变，不手改运行态。迁移后发布字节仍含
  Path.home() 绝对路径则拒绝发布、保持 not_delivered。
  summary 同刻重跑幂等：条目带 summary_fingerprint（生成时刻+
  汇总卡全文的 sha256，id 取其前 12 位），outbox 已有同指纹条目
  时不重复追加并明标 duplicate（回读其真实投递状态）；汇总内容
  变了（指纹不同）才追加新条。不同时刻的汇总照常追加。

存储：默认 backend/data/learning/alarms.jsonl（运行态，不入仓），
--store 可指文件或目录（目录则取其下 alarms.jsonl），--outbox 同理。
每次读-改-写持 flock 独占锁，写临时文件后 fsync + os.replace 原子
替换；存量记录损坏（坏 JSON/缺字段）时拒绝运行且不覆盖原文件。

用法：
  python3 scripts/learning_alarms.py emit --probe quota-glm \
      --reading 0 --threshold 10 --category 额度 \
      --auto-handled "已自动换绑备用通道" --needs "户部核额度重置时间"
  python3 scripts/learning_alarms.py emit --data '{"probe":...}'
  python3 scripts/learning_alarms.py list [--status open|acked|resolved]
  python3 scripts/learning_alarms.py ack --id <id> --by shangshu
  python3 scripts/learning_alarms.py resolve --id <id> --by hubu \
      --resolution "额度已重置"
  python3 scripts/learning_alarms.py summary [--now ISO] [--json]
  python3 scripts/learning_alarms.py deliver [--now ISO]
      [--outbox 文件或目录] [--data-dir backend/data]
      [--out public --out dist] [--publish-web backend/hud/publish_web.py]

退出码：0 成功；1 业务拦截（校验不过/未知 id/存量损坏等）；2 用法错误。
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

SCHEMA_ALARM = "learning-alarm/v1"
SCHEMA_OUTBOX = "learning-alarm-outbox/v1"
SCHEMA_LIVE = "alarm-summary-live/v1"
LIVE_NAME = "alarm-summary-live.json"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STORE = REPO_ROOT / "backend" / "data" / "learning" / "alarms.jsonl"
DEFAULT_OUTBOX = REPO_ROOT / "backend" / "data" / "learning" / "alarm-outbox.jsonl"
DEFAULT_DATA_DIR = REPO_ROOT / "backend" / "data"
DEFAULT_PUBLISH_WEB = REPO_ROOT / "backend" / "hud" / "publish_web.py"
DEFAULT_OVERDUE_HOURS = 24.0
# 供给面口径（加速学习12刑部审条件1）：五处文案共用同一句，
# AGENTS/运行制度9.9/更新记录12-A条须与此逐字一致。
SUPPLY_NOTE = ("前端已接读此文件（本地总览告警横幅），delivered只证供给面同源双发回读一致，"
               "≠用户已看到/已送达用户；空间部署+入口真验后"
               "才可报用户可见")

# 收件分工（9.7）：类别 -> (收件席 slug, 中文名)
CATEGORY_RECIPIENTS = {
    "quota": ("hubu", "户部"),
    "memory": ("libu-li", "吏部"),
    "skill": ("libu-li", "吏部"),
    "false_report": ("xingbu", "刑部"),
    "review": ("xingbu", "刑部"),
    "function": ("zhongshu", "中书"),
    "staffing": ("zhongshu", "中书"),
    "other": ("shangshu", "尚书"),
}
CATEGORY_LABELS = {
    "quota": "额度", "memory": "记忆", "skill": "技能",
    "false_report": "虚报", "review": "审查", "function": "职能",
    "staffing": "编制", "other": "其他",
}
CATEGORY_ALIASES = {}
for _key, _label in CATEGORY_LABELS.items():
    CATEGORY_ALIASES[_key] = _key
    CATEGORY_ALIASES[_label] = _key
CATEGORY_ALIASES.update({
    "额度异常": "quota", "通道额度": "quota", "channel_quota": "quota",
    "记忆与技能": "memory", "技能生命周期": "skill",
    "虚报与审查": "false_report", "审查封驳": "review",
    "职能与编制": "function", "编制候选": "staffing",
    "默认": "other", "general": "other",
})
# 未给类别时按探针名/还差谁的关键词推断（只推断分工，不改探针事实）
CATEGORY_KEYWORDS = [
    ("quota", ("额度", "quota", "通道失效", "通道额度", "余额")),
    ("false_report", ("虚报", "false_report", "false-report")),
    ("review", ("审查", "封驳", "review")),
    ("memory", ("记忆", "memory")),
    ("skill", ("技能", "skill", "manifest")),
    ("staffing", ("编制", "席位空缺", "staffing")),
    ("function", ("职能", "function")),
]
SEAT_LABELS = {"hubu": "户部", "libu-li": "吏部", "xingbu": "刑部",
               "zhongshu": "中书", "shangshu": "尚书", "muse": "Muse"}
SEAT_ALIASES = {}
for _slug, _label in SEAT_LABELS.items():
    SEAT_ALIASES[_slug] = _slug
    SEAT_ALIASES[_label] = _slug
SEAT_ALIASES.update({"libu": "libu-li", "吏": "libu-li", "户": "hubu",
                     "刑": "xingbu", "尚": "shangshu"})
SEVERITIES = ("info", "warning", "critical")
STATUSES = ("open", "acked", "resolved")


class Reject(Exception):
    """业务拦截：打印理由，exit 1，不落盘。"""


# ---------------------------------------------------------------- 基础工具
def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def parse_time(raw, field="--now"):
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        raise Reject(f"{field} 时间不合法：{raw!r}（须 ISO 日期/时间）")
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def now_dt(raw=None):
    return parse_time(raw) if raw else datetime.now(timezone.utc).astimezone()


def iso(dt):
    # 保留输入时区写法（--now 带 +08:00 就按 +08:00 落盘，不转系统时区）
    return dt.isoformat(timespec="seconds")


def canonical_reading(reading):
    """指纹用规范读数：0 / "0" / 0.0 同一读数；文本去空白折叠。"""
    if isinstance(reading, bool):
        raise Reject("读数不得为布尔值")
    if isinstance(reading, (int, float)):
        text = repr(reading)
    else:
        text = norm(reading)
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError):
        return f"s:{text.casefold()}"
    if not dec.is_finite():
        raise Reject(f"读数不是有限数值：{reading!r}")
    return f"n:{dec.normalize():f}"


def fingerprint(probe, reading):
    """同探针同读数同一指纹（9.7 去重口径）。"""
    raw = f"{norm(probe).casefold()}\x00{canonical_reading(reading)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_category(raw, probe="", needs=""):
    if raw is not None and norm(raw):
        key = CATEGORY_ALIASES.get(norm(raw)) or \
            CATEGORY_ALIASES.get(norm(raw).casefold())
        if key is None:
            raise Reject(f"类别不在枚举内：{raw!r}（可用 "
                         f"{sorted(set(CATEGORY_ALIASES))}）")
        return key
    haystack = f"{probe} {needs}".casefold()
    for key, words in CATEGORY_KEYWORDS:
        if any(w.casefold() in haystack for w in words):
            return key
    return "other"


def normalize_seat(raw, field="席位"):
    slug = SEAT_ALIASES.get(norm(raw)) or SEAT_ALIASES.get(norm(raw).casefold())
    if slug is None:
        raise Reject(f"{field} 不是已知收件席：{raw!r}"
                     f"（可用 {sorted(SEAT_LABELS)} 或中文名）")
    return slug


def parse_vacant(raw_values):
    """空缺席集合：--vacant-seats 可重复、逗号分隔，中英文均可。"""
    vacant = set()
    for raw in raw_values or []:
        if isinstance(raw, (list, tuple)):
            vacant |= parse_vacant(list(raw))
            continue
        for part in re.split(r"[,，、\s]+", str(raw)):
            if part.strip():
                vacant.add(normalize_seat(part, "空缺席"))
    return vacant


def as_bool(raw, field):
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return False
    if isinstance(raw, str) and raw.strip().casefold() in (
            "true", "1", "yes", "是"):
        return True
    if isinstance(raw, str) and raw.strip().casefold() in (
            "false", "0", "no", "否", ""):
        return False
    raise Reject(f"{field} 须为布尔值：{raw!r}")


# ---------------------------------------------------------------- 存储层
def resolve_store(raw, default_name):
    """--store/--outbox：给文件用文件，给目录取目录下默认名。"""
    if not raw:
        return DEFAULT_STORE if default_name == "alarms.jsonl" else DEFAULT_OUTBOX
    path = Path(raw).expanduser()
    if path.suffix == ".jsonl":
        return path
    return path / default_name


@contextmanager
def locked(path):
    """对 path 旁的 .lock 文件持 flock 独占锁（读-改-写全程）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


REQUIRED_FIELDS = ("schema", "id", "fingerprint", "probe", "reading",
                    "threshold", "category", "recipient", "first_recipient",
                    "first_seen", "last_seen", "count", "status",
                    "auto_handled", "needs", "deadline_at")


def validate_record(rec, where="告警记录"):
    if not isinstance(rec, dict):
        raise Reject(f"{where} 不是对象，拒绝运行且不覆盖原文件")
    missing = [f for f in REQUIRED_FIELDS if f not in rec]
    if missing:
        raise Reject(f"{where} 缺字段 {missing}，拒绝运行且不覆盖原文件")
    if rec["schema"] != SCHEMA_ALARM:
        raise Reject(f"{where} schema 不是 {SCHEMA_ALARM}：{rec['schema']!r}")
    if rec["status"] not in STATUSES:
        raise Reject(f"{where} status 不在枚举内：{rec['status']!r}")
    if rec["category"] not in CATEGORY_RECIPIENTS:
        raise Reject(f"{where} category 不在枚举内：{rec['category']!r}")
    parse_time(rec["first_seen"], "first_seen")
    parse_time(rec["last_seen"], "last_seen")
    parse_time(rec["deadline_at"], "deadline_at")
    return rec


def load_records(path):
    if not path.exists():
        return []
    records = []
    # 按 \n 切行（U+2028/U+2029 不拆行）；非 UTF-8/深嵌套收口 Reject
    # 点名不抛栈（审查修复3）。writer 账本坏行仍整文件拒绝：跳过会
    # 被 save_records 整文件重写永久丢条，超限明标另批设计隔离迁移。
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise Reject(f"{path} 不是合法 UTF-8（{exc}），"
                     "拒绝运行且不覆盖原文件")
    for lineno, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise Reject(f"{path} 第 {lineno} 行不是合法 JSON（{exc}），"
                         "拒绝运行且不覆盖原文件")
        records.append(validate_record(rec, f"{path} 第 {lineno} 行"))
    return records


def save_records(path, records):
    """原子写：同目录临时文件 + fsync + os.replace。调用方须持锁。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def summary_fingerprint(created_at, markdown):
    """汇总指纹：生成时刻 + 汇总卡全文。id 由它派生（前 12 位），
    故同指纹必然同 id（碰撞改名条目除外，见 append_outbox）。"""
    return hashlib.sha256(
        f"{created_at}\x00{markdown}".encode("utf-8")).hexdigest()


def display_outbox_path(outbox_path):
    """markdown 内 outbox 路径只写相对路径或文件名，绝不写本机
    绝对路径（发布载荷会被同源读到，见刑部审条件2）。仓内路径
    写相对仓库根的相对路径，仓外只写文件名。"""
    path = Path(outbox_path)
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except (ValueError, OSError):
        return path.name


def out_root_name(out):
    """payload/回写里的同源根只写根名（public/dist），不写绝对路径。"""
    return Path(out).name or "root"


def redact_home_paths(text):
    """把文本内本机 home 绝对路径相对化为文件名，返回 (新文本, 替换数)。

    只供 deliver 迁移旧未投递条目用（校验通过后、发布前），
    已投递历史条目不走此路。"""
    home = str(Path.home())
    if not home or home == "/" or home not in text:
        return text, 0
    pattern = re.compile(
        re.escape(home) + r"(?:/[^\s`\"'<>，。；：、）】]+)*")

    def repl(match):
        matched = match.group(0)
        if matched == home:
            return "[本机home路径已相对化]"
        return Path(matched).name or "[本机路径已相对化]"

    new_text, count = pattern.subn(repl, text)
    return new_text, count


def entry_fingerprint(entry):
    """存量条目的汇总指纹：新条目自带字段；旧条目（无字段）按其
    created_at + markdown 复算，复算不了返回 None（不冒认同条）。"""
    fp = entry.get("summary_fingerprint")
    if isinstance(fp, str) and fp:
        return fp
    if entry.get("created_at") and isinstance(entry.get("markdown"), str):
        return summary_fingerprint(entry["created_at"], entry["markdown"])
    return None


def load_outbox(path):
    """读存量 outbox 供幂等判定；损坏拒绝运行且不追加、不覆盖。"""
    if not path.exists():
        return []
    entries = []
    # 同 load_records：按 \n 切、非 UTF-8/深嵌套收口 Reject；坏行
    # 跳过会破幂等去重且 deliver 整文件回写丢卡，仍整文件拒绝。
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise Reject(f"{path} 不是合法 UTF-8（{exc}），"
                     "拒绝运行且不追加、不覆盖原文件")
    for lineno, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise Reject(f"{path} 第 {lineno} 行不是合法 JSON（{exc}），"
                         "拒绝运行且不追加、不覆盖原文件")
        if not isinstance(entry, dict) or not entry.get("id"):
            raise Reject(f"{path} 第 {lineno} 行不是带 id 的 outbox 条目，"
                         "拒绝运行且不追加、不覆盖原文件")
        entries.append(entry)
    return entries


def append_outbox(path, entry):
    """outbox 只追加（持锁内查存量 + fsync）；条目自带未真投递标记。

    幂等（刑部审加速学习6改法4）：已有同 id 且同 summary_fingerprint
    的条目时不重复追加，返回 (False, 已有条目 id, 已有条目)；内容变了（指纹
    不同）才追加新条。指纹是 id 的来源，同指纹即同 id，故按指纹
    命中判定 duplicate——这样 id 碰撞改名后的条目重跑也能命中，
    不会第三次追加。同 id 但指纹不同（哈希碰撞/存量被改）时新条
    id 追加指纹后续段改名，outbox 内 id 保持唯一。
    查存量与追加在同一把锁内，并发同刻 summary 只落一条。
    """
    with locked(path):
        existing = load_outbox(path)
        fp = entry["summary_fingerprint"]
        for old in existing:
            if entry_fingerprint(old) == fp:
                return False, old["id"], old
        taken = {old["id"] for old in existing}
        if entry["id"] in taken:
            base, width = entry["id"], 20
            candidate = f"{base}-{fp[12:width]}"
            while candidate in taken:
                if width < len(fp):
                    width += 8
                    candidate = f"{base}-{fp[12:width]}"
                else:  # 指纹全段都撞上存量 id（只可能人为构造）
                    candidate += "-x"
            entry["id"] = candidate
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True, entry["id"], entry


# ---------------------------------------------------------------- 判定层
def build_alarm(data, at):
    """校验 emit 输入并组装新告警记录（不含去重合并）。"""
    probe = norm(data.get("probe"))
    if not probe:
        raise Reject("探针名为空：每条告警必须带探针名")
    if "reading" not in data or data["reading"] is None or \
            (isinstance(data["reading"], str) and not norm(data["reading"])):
        raise Reject("读数为空：每条告警必须带读数（0 是合法读数）")
    if "threshold" not in data or data["threshold"] is None or \
            (isinstance(data["threshold"], str)
             and not norm(data["threshold"])):
        raise Reject("阈值为空：每条告警必须带阈值（0 是合法阈值）")
    canonical_reading(data["reading"])   # 布尔/非有限读数在此拦截
    canonical_reading(data["threshold"])
    needs = norm(data.get("needs") or data.get("still_needs"))
    if not needs:
        raise Reject("还差谁做什么为空：每条告警必须写明还差谁做什么"
                     "（确实无人需做时明写「无」）")
    auto_handled = norm(data.get("auto_handled"))
    if not auto_handled:
        auto_handled = "无（未自动处置）"
    category = normalize_category(data.get("category"), probe, needs)
    recipient, recipient_label = CATEGORY_RECIPIENTS[category]
    severity = norm(data.get("severity") or "warning").casefold()
    if severity not in SEVERITIES:
        raise Reject(f"severity 不在枚举内：{severity!r}（可用 {SEVERITIES}）")
    vacant = parse_vacant(data.get("vacant_seats") or [])
    if as_bool(data.get("recipient_vacant"), "recipient_vacant"):
        vacant.add(recipient)
    vacant_labels = [SEAT_LABELS[s] for s in sorted(vacant)]
    # 收件席或第一收件人（尚书）空缺 -> 直达用户并明标空缺席（9.7）
    direct = recipient in vacant or "shangshu" in vacant
    direct_reason = ""
    if direct:
        direct_reason = f"收件席空缺：{'、'.join(vacant_labels)}，直达用户"
        if "shangshu" in vacant:
            direct_reason += "（尚书空缺，由 Muse 汇总直达用户）"
    overdue_hours = data.get("overdue_hours")
    if overdue_hours is None:
        overdue_hours = DEFAULT_OVERDUE_HOURS
    try:
        overdue_hours = float(overdue_hours)
    except (TypeError, ValueError):
        raise Reject(f"--overdue-hours 不是数值：{overdue_hours!r}")
    if overdue_hours <= 0:
        raise Reject("--overdue-hours 须为正数")
    if data.get("next_daily_summary") or data.get("deadline_at"):
        deadline = parse_time(data.get("next_daily_summary")
                              or data.get("deadline_at"),
                              "--next-daily-summary")
        if deadline <= at:
            raise Reject("--next-daily-summary 须晚于告警发生时间，"
                         "否则当次即逾期，请改用 --immediate 明标升级")
    else:
        deadline = at + timedelta(hours=overdue_hours)
    fp = fingerprint(probe, data["reading"])
    return {
        "schema": SCHEMA_ALARM,
        "id": f"alarm-{fp[:12]}",
        "fingerprint": fp,
        "probe": probe,
        "reading": data["reading"],
        "threshold": data["threshold"],
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "severity": severity,
        "first_recipient": "shangshu",
        "first_recipient_label": "尚书",
        "recipient": recipient,
        "recipient_label": recipient_label,
        "vacant_seats": sorted(vacant),
        "vacant_labels": vacant_labels,
        "direct_to_user": direct,
        "direct_reason": direct_reason,
        "auto_handled": auto_handled,
        "needs": needs,
        "unfixable": as_bool(data.get("unfixable"), "unfixable"),
        "needs_decision": as_bool(data.get("needs_decision"),
                                  "needs_decision"),
        "immediate": as_bool(data.get("immediate"), "immediate")
                     or severity == "critical",
        "first_seen": iso(at),
        "last_seen": iso(at),
        "count": 1,
        "reopen_count": 0,
        "deadline_at": iso(deadline),
        "status": "open",
        "acked_at": None, "acked_by": None, "ack_note": None,
        "resolved_at": None, "resolved_by": None, "resolution": None,
        "previous_resolved_at": None,
    }


def derived(rec, at):
    """在记录副本上算逾期/升级/直达用户（list/summary 展示口径）。"""
    out = dict(rec)
    undisposed = rec["status"] != "resolved"
    overdue = undisposed and at > parse_time(rec["deadline_at"])
    escalated = undisposed and (overdue or rec.get("immediate"))
    reasons = []
    if rec.get("direct_reason"):
        reasons.append(rec["direct_reason"])
    if undisposed and rec.get("unfixable"):
        reasons.append("修不了，直达用户")
    if undisposed and rec.get("needs_decision"):
        reasons.append("需用户拍板，直达用户")
    if overdue:
        reasons.append("逾期未处置（下一次每日汇总前未处置），"
                       "升级为审批卡直达用户")
    elif undisposed and rec.get("immediate"):
        reasons.append("当次汇总即升级（额度耗尽/通道失效/数据停更类），"
                       "直达用户")
    out["overdue"] = overdue
    out["escalated"] = escalated
    out["direct_to_user"] = bool(rec.get("direct_to_user")) or bool(reasons)
    out["direct_reasons"] = reasons
    return out


def find_record(records, alarm_id):
    for rec in records:
        if rec["id"] == alarm_id or rec["fingerprint"] == alarm_id:
            return rec
    raise Reject(f"未知告警 id：{alarm_id!r}（先 list 查现有告警）")


# ---------------------------------------------------------------- 命令层
def cmd_emit(args):
    data = {}
    if args.data:
        try:
            data = json.loads(args.data)
        except json.JSONDecodeError as exc:
            raise Reject(f"--data 不是合法 JSON：{exc}")
        if not isinstance(data, dict):
            raise Reject("--data 须为 JSON 对象")
    for key, value in (
            ("probe", args.probe), ("reading", args.reading),
            ("threshold", args.threshold), ("category", args.category),
            ("severity", args.severity), ("auto_handled", args.auto_handled),
            ("needs", args.needs), ("next_daily_summary",
             args.next_daily_summary), ("overdue_hours", args.overdue_hours)):
        if value is not None:
            data[key] = value
    for key in ("unfixable", "needs_decision", "immediate",
                "recipient_vacant"):
        if getattr(args, key):
            data[key] = True
    if args.vacant_seats:
        data["vacant_seats"] = list(data.get("vacant_seats") or []) \
            + args.vacant_seats
    at = now_dt(args.now)
    fresh = build_alarm(data, at)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records = load_records(store)
        for rec in records:
            if rec["fingerprint"] != fresh["fingerprint"]:
                continue
            if rec["status"] != "resolved":
                # 同探针同读数去重：只更新最近发生/次数与最新处置信息
                rec["last_seen"] = fresh["last_seen"]
                rec["count"] += 1
                for key in ("threshold", "category", "category_label",
                            "severity", "recipient", "recipient_label",
                            "vacant_seats", "vacant_labels",
                            "direct_to_user", "direct_reason",
                            "auto_handled", "needs", "unfixable",
                            "needs_decision", "immediate"):
                    rec[key] = fresh[key]
                save_records(store, records)
                return {"ok": True, "duplicate": True,
                        "alarm": derived(rec, at), "store": str(store)}
            # 已解决后同指纹再发生：新一轮重新打开，保留上一轮留痕
            fresh["reopen_count"] = rec.get("reopen_count", 0) + 1
            fresh["previous_resolved_at"] = rec.get("resolved_at")
            rec.clear()
            rec.update(fresh)
            save_records(store, records)
            return {"ok": True, "duplicate": False, "reopened": True,
                    "alarm": derived(rec, at), "store": str(store)}
        records.append(fresh)
        save_records(store, records)
        return {"ok": True, "duplicate": False,
                "alarm": derived(fresh, at), "store": str(store)}


def cmd_list(args):
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records = load_records(store)
    alarms = [derived(r, at) for r in records
              if not args.status or r["status"] == args.status]
    return {"ok": True, "now": iso(at), "count": len(alarms),
            "undisposed": sum(1 for a in alarms if a["status"] != "resolved"),
            "alarms": alarms, "store": str(store)}


def cmd_ack(args):
    if not norm(args.by):
        raise Reject("ack 必须带 --by（谁确认收到）")
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records = load_records(store)
        rec = find_record(records, args.id)
        if rec["status"] == "resolved":
            raise Reject(f"告警 {rec['id']} 已解决，不能再 ack")
        rec["status"] = "acked"
        rec["acked_at"] = iso(at)
        rec["acked_by"] = norm(args.by)
        rec["ack_note"] = norm(args.note) or None
        save_records(store, records)
        return {"ok": True, "alarm": derived(rec, at), "store": str(store)}


def cmd_resolve(args):
    if not norm(args.by):
        raise Reject("resolve 必须带 --by（谁处置的）")
    if not norm(args.resolution):
        raise Reject("resolve 必须带 --resolution（处置结果），"
                     "不许无说明关告警")
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records = load_records(store)
        rec = find_record(records, args.id)
        if rec["status"] == "resolved":
            return {"ok": True, "already_resolved": True,
                    "alarm": derived(rec, at), "store": str(store)}
        rec["status"] = "resolved"
        rec["resolved_at"] = iso(at)
        rec["resolved_by"] = norm(args.by)
        rec["resolution"] = norm(args.resolution)
        save_records(store, records)
        return {"ok": True, "already_resolved": False,
                "alarm": derived(rec, at), "store": str(store)}


def summary_markdown(alarms, at, outbox_path):
    """一张汇总卡：未处置全汇总，直达用户项明标，不逐条刷屏。"""
    undisposed = [a for a in alarms if a["status"] != "resolved"]
    direct = [a for a in undisposed if a["direct_to_user"]]
    overdue = [a for a in undisposed if a["overdue"]]
    lines = [
        "# 告警汇总卡（每日汇总，一张卡）",
        "",
        f"- 生成时间：{iso(at)}",
        f"- 未处置：{len(undisposed)} 条（其中逾期 {len(overdue)} 条、"
        f"直达用户 {len(direct)} 条）；已解决不在本卡重复刷屏。",
        "- 第一收件人：尚书（负责处置与升级）；Muse 汇总。",
        "- 投递状态：生成时未投递——本卡先落 outbox 文件 "
        f"`{display_outbox_path(outbox_path)}`；"
        "deliver 经 publish_web 发布 alarm-summary-live.json 并回读校验"
        "后才回写 delivered，本卡自述不作送达证据、不冒充已送达。"
        + SUPPLY_NOTE + "。",
        "",
    ]
    if not undisposed:
        lines += ["## 未处置告警", "", "无。探针本轮无未处置告警。", ""]
        return "\n".join(lines)
    if direct:
        lines += ["## 直达用户（修不了 / 需拍板 / 逾期升级 / 收件空缺）", ""]
        for a in direct:
            lines.append(
                f"- 【直达用户】{a['probe']}（{a['category_label']}）"
                f"读数 {a['reading']} / 阈值 {a['threshold']}；"
                f"原因：{'；'.join(a['direct_reasons'])}；"
                f"还差：{a['needs']}")
        lines.append("")
    lines += ["## 未处置告警（按收件席分组）", ""]
    by_recipient = {}
    for a in undisposed:
        by_recipient.setdefault(
            (a["recipient"], a["recipient_label"]), []).append(a)
    for (_slug, label), group in sorted(by_recipient.items()):
        lines += [f"### 收件：{label}（第一收件人尚书）", ""]
        for a in group:
            marks = []
            if a["status"] == "acked":
                marks.append(f"已确认（{a.get('acked_by')}）未解决")
            if a["overdue"]:
                marks.append("逾期未处置，已升级")
            elif a["escalated"]:
                marks.append("当次升级")
            if a["direct_to_user"]:
                marks.append("直达用户")
            lines += [
                f"- **{a['probe']}**（{a['category_label']}，"
                f"{a['severity']}）读数 {a['reading']} / "
                f"阈值 {a['threshold']}"
                + (f"；{'；'.join(marks)}" if marks else ""),
                f"  - 首次 {a['first_seen']}，最近 {a['last_seen']}，"
                f"发生 {a['count']} 次；处置截止 {a['deadline_at']}",
                f"  - 已自动处置：{a['auto_handled']}",
                f"  - 还差谁做什么：{a['needs']}",
            ]
            if a.get("vacant_labels"):
                lines.append(
                    f"  - 收件席空缺：{'、'.join(a['vacant_labels'])}"
                    "（已明标直达用户，不假装已收）")
        lines.append("")
    return "\n".join(lines)


def cmd_summary(args):
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    outbox = resolve_store(args.outbox, "alarm-outbox.jsonl")
    with locked(store):
        records = load_records(store)
    alarms = [derived(r, at) for r in records]
    markdown = summary_markdown(alarms, at, outbox)
    undisposed = [a for a in alarms if a["status"] != "resolved"]
    fp = summary_fingerprint(iso(at), markdown)
    entry = {
        "schema": SCHEMA_OUTBOX,
        "id": "alarm-summary-" + fp[:12],
        "summary_fingerprint": fp,
        "kind": "alarm_summary",
        "created_at": iso(at),
        "channel": "outbox-only",
        "delivery_status": "not_delivered",
        "delivered": False,
        "delivery_note": "未真投递：仅落 outbox 文件，待 deliver 经 "
                         "publish_web 发布并回读校验后回写，不冒充送达；"
                         + SUPPLY_NOTE,
        "direct_to_user": any(a["direct_to_user"] for a in undisposed),
        "undisposed_count": len(undisposed),
        "overdue_count": sum(1 for a in undisposed if a["overdue"]),
        "alarm_ids": [a["id"] for a in undisposed],
        "markdown": markdown,
    }
    appended, outbox_id, stored = append_outbox(outbox, entry)
    if args.json:
        # duplicate 时回读存量条目的真实投递状态（可能已被 deliver 送达），
        # 不拿新组装条目的 not_delivered 覆盖事实
        return {"ok": True, "now": iso(at),
                "undisposed": len(undisposed),
                "overdue": entry["overdue_count"],
                "direct_to_user": entry["direct_to_user"],
                "delivery_status": stored.get("delivery_status",
                                              "not_delivered"),
                "delivered": bool(stored.get("delivered")),
                "outbox": str(outbox), "outbox_id": outbox_id,
                "summary_fingerprint": fp,
                "duplicate": not appended, "outbox_appended": appended,
                "markdown": markdown}
    if not appended:
        markdown += (f"\n> duplicate：同刻同汇总已在 outbox"
                     f"（{outbox_id}），未重复追加。\n")
    return {"_raw_markdown": markdown}


def validate_outbox_entry(entry, where):
    """deliver 前整表校验：损坏/自相矛盾拒绝投递，不覆盖原文件。

    未投递口径只有一种：delivered=false 且
    delivery_status=not_delivered；已投递只有 delivered=true 且
    delivery_status=delivered（且带 delivered_at/证据 hash）。
    其余组合（含缺字段、非布尔 delivered）一律按损坏拒绝，
    不猜、不升级、不冒认送达。指纹须与 created_at+markdown
    复算一致（旧条目无指纹字段时以复算值为准）。"""
    if entry.get("schema") not in (None, SCHEMA_OUTBOX):
        raise Reject(f"{where} schema 不是 {SCHEMA_OUTBOX}："
                     f"{entry.get('schema')!r}，拒绝投递且不覆盖原文件")
    if not isinstance(entry.get("markdown"), str) \
            or not entry["markdown"].strip():
        raise Reject(f"{where} 缺 markdown 汇总卡，拒绝投递且不覆盖原文件")
    if not entry.get("created_at"):
        raise Reject(f"{where} 缺 created_at，拒绝投递且不覆盖原文件")
    parse_time(entry["created_at"], "created_at")
    recomputed = summary_fingerprint(entry["created_at"], entry["markdown"])
    stored_fp = entry.get("summary_fingerprint")
    if stored_fp is not None and stored_fp != recomputed:
        raise Reject(f"{where} summary_fingerprint 与 created_at+markdown "
                     "复算不符（存量被改/损坏），拒绝投递且不覆盖原文件")
    delivered, status = entry.get("delivered"), entry.get("delivery_status")
    if delivered is False and status == "not_delivered":
        return False
    if delivered is True and status == "delivered":
        if not entry.get("delivered_at") \
                or not entry.get("delivery_evidence_hash"):
            raise Reject(f"{where} 标已投递却缺 delivered_at/"
                         "delivery_evidence_hash，拒绝投递且不覆盖原文件")
        parse_time(entry["delivered_at"], "delivered_at")
        return True
    raise Reject(f"{where} delivered={delivered!r} 与 "
                 f"delivery_status={status!r} 自相矛盾，"
                 "拒绝投递且不覆盖原文件")


def atomic_write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def cmd_deliver(args):
    """outbox 未投递汇总卡真投递：publish_web 双发 + 回读校验才标送达。

    全程持 outbox 锁（读-发布-回写），并发 deliver/summary 不双发、
    不丢条。发布或回读任一步失败抛 Reject（exit 1），outbox 条目
    保持 not_delivered 原样；同源根可能已落新字节（publish_web
    逐处原子写），但未回写即未送达，重跑 deliver 会重新发布校验。"""
    at = now_dt(args.now)
    outbox = resolve_store(args.outbox, "alarm-outbox.jsonl")
    data_dir = Path(args.data_dir).expanduser().resolve() \
        if args.data_dir else DEFAULT_DATA_DIR
    if args.out:
        outs = []
        for raw in args.out:
            out = Path(raw).expanduser().resolve()
            if out not in outs:
                outs.append(out)
    else:
        # 同 snapshot_loop health_outs 口径：public 必发，dist 已存在
        # 才双发，不凭空造 dist 冒充部署；缺 dist 在结果明标。
        outs = [REPO_ROOT / "public"]
        if (REPO_ROOT / "dist").is_dir():
            outs.append(REPO_ROOT / "dist")
    if data_dir in outs:
        raise Reject("--data-dir 不得与 --out 同源根相同（源与发布位"
                     "须分离，发布唯一写者 publish_web）")
    publish_web = Path(args.publish_web).expanduser().resolve() \
        if args.publish_web else DEFAULT_PUBLISH_WEB
    with locked(outbox):
        entries = load_outbox(outbox)
        ids = [e["id"] for e in entries]
        if len(ids) != len(set(ids)):
            raise Reject(f"{outbox} 条目 id 重复，拒绝投递且不覆盖原文件")
        pending, already = [], 0
        for i, entry in enumerate(entries, 1):
            if validate_outbox_entry(entry, f"{outbox} 第 {i} 条"):
                already += 1
            else:
                pending.append(entry)
        if not pending:
            return {"ok": True, "now": iso(at), "published": False,
                    "delivered_now": 0, "already_delivered": already,
                    "outbox": str(outbox),
                    "note": "无未投递汇总卡，已投递条目不重复发布，"
                            "同源文件未动；" + SUPPLY_NOTE}
        if not publish_web.is_file():
            raise Reject(f"publish_web 不在：{publish_web}，"
                         "未投递条目保持 not_delivered")
        # 旧未投递条目机制迁移（刑部审条件2）：整表指纹校验已通过，
        # markdown 含本机 home 绝对路径的在此相对化并重算指纹留痕；
        # 只改内存副本，发布+回读成功后随 delivered 回写一并落盘，
        # 失败则 outbox 原文件逐字不动。已投递旧条目不迁移、不重发。
        for entry in pending:
            redacted, replacements = redact_home_paths(entry["markdown"])
            if replacements:
                old_fp = entry_fingerprint(entry)
                entry["markdown"] = redacted
                entry["summary_fingerprint"] = summary_fingerprint(
                    entry["created_at"], redacted)
                entry["path_redaction"] = {
                    "at": iso(at),
                    "replacements": replacements,
                    "from_fingerprint": old_fp,
                    "to_fingerprint": entry["summary_fingerprint"],
                    "note": "旧未投递条目 markdown 本机绝对路径机制"
                            "迁移相对化并重算指纹，id/created_at 不变；"
                            "已投递历史条目不迁移",
                }
        cards = [{
            "id": e["id"], "created_at": e["created_at"],
            "summary_fingerprint": entry_fingerprint(e),
            "direct_to_user": bool(e.get("direct_to_user")),
            "undisposed_count": e.get("undisposed_count"),
            "overdue_count": e.get("overdue_count"),
            "alarm_ids": e.get("alarm_ids") or [],
            "markdown": e["markdown"],
        } for e in pending]
        payload = {
            "schema": SCHEMA_LIVE,
            "generatedAt": iso(at),
            "state": "ok",
            "source": "scripts/learning_alarms.py deliver"
                      "（outbox 未投递汇总卡）",
            "delivery": {
                "channel": "publish_web",
                "file": LIVE_NAME,
                "outs": [out_root_name(o) for o in outs],
                "outbox_ids": [e["id"] for e in pending],
                "note": "本文件经 publish_web 唯一写者同源发布；"
                        "送达以 outbox 条目 delivered=true 与 "
                        "delivery_evidence_hash 回写为准；"
                        + SUPPLY_NOTE,
            },
            "count": len(cards),
            "latest": cards[-1],
            "entries": cards,
            "markdown": cards[-1]["markdown"],
        }
        raw = (json.dumps(payload, ensure_ascii=False, indent=2)
               + "\n").encode("utf-8")
        home = str(Path.home())
        if home and home != "/" and home.encode("utf-8") in raw:
            raise Reject("发布载荷仍含本机 home 绝对路径，拒绝发布，"
                         "未投递条目保持 not_delivered，未标送达")
        evidence = hashlib.sha256(raw).hexdigest()
        source = data_dir / LIVE_NAME
        atomic_write_bytes(source, raw)
        cmd = [sys.executable, str(publish_web)]
        for out in outs:
            cmd += ["--out", str(out)]
        cmd += ["--files", LIVE_NAME]
        env = {**os.environ, "CONSOLE_DATA_DIR": str(data_dir)}
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=60, env=env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Reject(f"publish_web 发布失败（{exc}），未投递条目"
                         "保持 not_delivered，未标送达")
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[-500:]
            raise Reject(f"publish_web 发布失败 rc={proc.returncode}"
                         f"（{detail}），未投递条目保持 "
                         "not_delivered，未标送达")
        # 回读校验：每一处同源文件须存在且与源字节逐字一致（hash 同），
        # 且可解析、outbox_ids 与本轮待投递一致；任一不符不标送达。
        verified = []
        for out in outs:
            published = out / LIVE_NAME
            try:
                got = published.read_bytes()
            except OSError as exc:
                raise Reject(f"回读校验失败：{published} 读不到（{exc}），"
                             "未投递条目保持 not_delivered，未标送达")
            got_hash = hashlib.sha256(got).hexdigest()
            if got_hash != evidence:
                raise Reject(f"回读校验失败：{published} sha256 "
                             f"{got_hash} 与源 {evidence} 不一致，"
                             "未投递条目保持 not_delivered，未标送达")
            try:
                doc = json.loads(got.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise Reject(f"回读校验失败：{published} 不是合法 JSON"
                             f"（{exc}），未投递条目保持 "
                             "not_delivered，未标送达")
            if doc.get("schema") != SCHEMA_LIVE or \
                    (doc.get("delivery") or {}).get("outbox_ids") != \
                    [e["id"] for e in pending]:
                raise Reject(f"回读校验失败：{published} 内容与本轮"
                             "待投递条目不一致，未投递条目保持 "
                             "not_delivered，未标送达")
            verified.append({"out": str(out), "file": str(published),
                             "sha256": got_hash, "bytes": len(got)})
        for entry in pending:
            entry["delivered"] = True
            entry["delivery_status"] = "delivered"
            entry["channel"] = f"publish_web:{LIVE_NAME}"
            entry["delivered_at"] = iso(at)
            entry["delivery_evidence_hash"] = evidence
            entry["delivery_outs"] = [out_root_name(o) for o in outs]
            entry["delivery_note"] = (
                "已真投递（供给面）：经 publish_web 唯一写者发布 "
                f"{LIVE_NAME} 至同源根并逐处回读 sha256 一致"
                "（证据 hash 见 delivery_evidence_hash）；"
                + SUPPLY_NOTE)
        save_records(outbox, entries)
        return {"ok": True, "now": iso(at), "published": True,
                "delivered_now": len(pending),
                "already_delivered": already,
                "delivered_ids": [e["id"] for e in pending],
                "delivered_at": iso(at),
                "delivery_evidence_hash": evidence,
                "source": str(source), "outs": verified,
                "outbox": str(outbox),
                "publish_web_output": (proc.stdout or "").strip(),
                "note": "已发布至同源根（outs 见上）并回读校验一致后"
                        "回写 delivered；" + SUPPLY_NOTE
                        + "；不报已上线"}


def build_parser():
    parser = argparse.ArgumentParser(
        description="告警接线：校验/去重/收件分工/逾期升级/汇总卡"
                    "（summary 落 outbox 明标未投递，deliver 真投递）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--store", help="告警 store 文件或目录"
                       "（默认 backend/data/learning/alarms.jsonl）")
        p.add_argument("--now", "--at", dest="now",
                       help="当前时间 ISO（逾期判定/落盘时间，可测）")

    p = sub.add_parser("emit", help="发出一条告警（同探针同读数去重）")
    common(p)
    p.add_argument("--data", help="告警 JSON 对象（与下列参数可混用，"
                   "参数优先）")
    p.add_argument("--probe", help="探针名")
    p.add_argument("--reading", help="读数")
    p.add_argument("--threshold", help="阈值")
    p.add_argument("--category", help="类别：额度/记忆/技能/虚报/审查/"
                   "职能/编制/其他（或英文键；缺省按关键词推断）")
    p.add_argument("--severity", choices=SEVERITIES, default=None)
    p.add_argument("--auto-handled", help="已自动处置什么（缺省明标无）")
    p.add_argument("--needs", help="还差谁做什么（必填）")
    p.add_argument("--unfixable", action="store_true",
                   help="修不了，汇总卡直达用户")
    p.add_argument("--needs-decision", action="store_true",
                   help="需用户拍板，汇总卡直达用户")
    p.add_argument("--immediate", action="store_true",
                   help="当次汇总即升级（额度耗尽/通道失效/数据停更类）")
    p.add_argument("--recipient-vacant", action="store_true",
                   help="收件席空缺/通道未真通，直达用户明标")
    p.add_argument("--vacant-seats", action="append", default=[],
                   help="空缺席（可重复、逗号分隔，中英文均可）")
    p.add_argument("--next-daily-summary",
                   help="下一次每日汇总时间 ISO（处置截止）")
    p.add_argument("--overdue-hours", type=float, default=None,
                   help="无每日汇总时间时的处置时限小时数（默认 24）")
    p.set_defaults(fn=cmd_emit)

    p = sub.add_parser("list", help="列告警（含逾期/升级派生标记）")
    common(p)
    p.add_argument("--status", choices=STATUSES, default=None)
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("ack", help="确认收到（仍算未处置，逾期照升级）")
    common(p)
    p.add_argument("--id", required=True)
    p.add_argument("--by", required=True, help="谁确认收到")
    p.add_argument("--note", default=None)
    p.set_defaults(fn=cmd_ack)

    p = sub.add_parser("resolve", help="处置完成关告警（须写处置结果）")
    common(p)
    p.add_argument("--id", required=True)
    p.add_argument("--by", required=True, help="谁处置的")
    p.add_argument("--resolution", required=True, help="处置结果")
    p.set_defaults(fn=cmd_resolve)

    p = sub.add_parser("summary", help="生成一张汇总卡并落 outbox"
                       "（未真投递明标）")
    common(p)
    p.add_argument("--outbox", help="outbox 文件或目录"
                   "（默认 backend/data/learning/alarm-outbox.jsonl）")
    p.add_argument("--json", action="store_true",
                   help="以 JSON 输出（含 markdown 字段）")
    p.set_defaults(fn=cmd_summary)

    p = sub.add_parser("deliver", help="outbox 未投递汇总卡经 publish_web"
                       "发布 alarm-summary-live 并回读校验后标送达")
    p.add_argument("--now", "--at", dest="now",
                   help="投递时间 ISO（落盘 delivered_at，可测）")
    p.add_argument("--outbox", help="outbox 文件或目录"
                   "（默认 backend/data/learning/alarm-outbox.jsonl）")
    p.add_argument("--data-dir", help="alarm-summary-live.json 源目录"
                   "（默认 backend/data，publish_web 的 CONSOLE_DATA_DIR）")
    p.add_argument("--out", action="append", default=None, metavar="DIR",
                   help="同源发布根，可重复（默认 public + 已存在的 dist）")
    p.add_argument("--publish-web", help="publish_web.py 路径"
                   "（默认 backend/hud/publish_web.py）")
    p.set_defaults(fn=cmd_deliver)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = args.fn(args)
    except Reject as exc:
        print(f"拒绝：{exc}", file=sys.stderr)
        return 1
    if "_raw_markdown" in result:
        print(result["_raw_markdown"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
