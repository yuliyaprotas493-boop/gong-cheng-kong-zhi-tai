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
  deliver 幂等空转、不动同源文件）。outbox 语义完整性损坏（条目
  指纹与 created_at+markdown 复算不符、delivered 与
  delivery_status 自相矛盾、标已投递缺证据、id 重复）与形状坏行
  同走隔离迁移（审查修复5，见下）：语义坏行原样隔离、好行继续
  投递，被隔离行不标 delivered、不算送达，计数与明细明标。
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
替换。写侧隔离迁移（审查修复4形状坏+审查修复5语义坏）：持锁
writer 路径（emit/list/ack/resolve/summary/append_outbox/deliver
及 alarm_schedule 的 pending_outbox_ids）遇形状坏行（非 UTF-8、
坏 JSON、深嵌套、非对象、缺字段、schema/status/category 枚举坏、
时间坏、outbox 无 id）不整文件毒化；deliver/pending 另判语义坏
（outbox 指纹复算不符 fingerprint_mismatch、delivered/status
矛盾 delivered_contradiction、标已投递缺 delivered_at/证据
delivered_missing_evidence、delivered_at 时间坏
delivered_bad_time、id 重复 duplicate_id）同样逐行隔离、好行
继续 deliver/pending。坏行原样移入同目录 sidecar
<文件名>.quarantine.jsonl（schema/source_file 仅文件名/lineno/
sha256/byte_len/raw_b64 原始字节在保留窗口内完整保留（轮转
淘汰后仅留累计计数，见下）/reason 只写分类码不
回显原文/quarantined_at），先 append sidecar+fsync 成功才原子
重写主文件只留好行，sidecar 写失败 Reject 且主文件不动；去重键
(lineno, sha256)，崩溃在重写前重跑不重复追加。按字节 b'\n' 切行
（U+2028 不拆行），空白行跳过，好行语义保留（重写只规范化
格式），sidecar 自身坏行不毒化（去重读容错、计数按非空行）。
防洗白：重复 id 全隔离不留首条（同 id 内容/状态冲突时真伪不可
判，留任一条都可能把 pending critical 洗成已送达或投递篡改卡；
全隔离后明标计数、人工裁决，至多重发不假报送达）；被隔离行
永不标 delivered、不进发布载荷的 entries（载荷另带 quarantined
计数与明细明标未投递）；各 cmd 成功结果有隔离时带
quarantined_count + quarantined 明细（lineno/sha256 前 12/
reason/隔离文件名）；summary markdown 在 sidecar 总数>0 时带
隔离总数提醒（用总数保证同刻重试指纹不变、不追加第二卡）；
deliver 隔离后发布失败的 Reject 带隔离数。append/summary 不判
语义（同 id 碰撞改名口径不变），语义隔离在 deliver/pending
把关。直接 load_records/load_outbox 保持严格只读
（advisory_live 等不变）。
sidecar 轮转（审查修复6）：持锁 writer 路径内，当前 sidecar 非空
且 >= QUARANTINE_ROTATE_BYTES（1MiB）时轮转（无新坏行也轮转，
但不改主文件、不假报隔离）：归档 <sidecar>.1（最新）…
<sidecar>.5（最旧，QUARANTINE_KEEP_ARCHIVES），逆序 rename、
新隔离行进新当前文件；去重键与隔离总数跨当前+全部归档计算，
轮转后崩溃重跑不重复追加、总数不回退。淘汰归档先改名
<sidecar>.dropping-<token> holding，新当前文件首行 rotation
marker（learning-alarm-quarantine-rotation/v1，dropped_cumulative
累计淘汰条数/dropped_tokens/rotated_at/keep/阈值/rotation_token）
与新隔离行同 payload 临时文件 fsync 后原子落位，才重写主
文件、重写成功后才删 holding；总数=现存条目（marker 不算、
已计入累计的 holding 不重复算）+各 marker dropped_cumulative
的最大值（累计快照取 max 不取 sum，旧 marker 随文件进归档
不双计，淘汰文件内旧 marker 的累计经 max 并入新 marker）。
轮转可续跑/幂等（审查修复6返工）：任一 rename 前先把计划
（淘汰/shift 映射、目标累计、token）落盘 <sidecar>.rotate-intent
（临时文件 fsync 后原子落位），重试先按 intent 续跑、已完成
步跳过、marker 落位后清 intent，不按当前序号重判淘汰（防
部分 shift 后重试多淘汰一代、保留数缩水）；intent 写失败时
尚未 rename。无 intent 的未计 holding（旧版崩溃残留）下轮
轮转并入累计口径不变。归档后缀只认规范形 .1/.2…（.01/.0
等异名确定性忽略，不与规范归档同映射静默吞）。轮转
rename/marker 写失败 Reject 且主文件逐字不动，已发生的归档
移动可保留且不丢条目；单行超阈值当前为空不轮转照常写入、
下轮再轮转（每轮至多轮转一次，不死循环）；严格只读版不
轮转不建文件、不动 intent。

用法：
  python3 scripts/learning_alarms.py emit --probe quota-glm \
      --reading 0 --threshold 10 --category 额度 \
      --auto-handled "已自动换绑备用通道" --needs "户部核额度重置时间"
  python3 scripts/learning_alarms.py emit --data '{"probe":...}'
  python3 scripts/learning_alarms.py list [--status open|acked|resolved]
  python3 scripts/learning_alarms.py ack --id <id> --by shangshu
  python3 scripts/learning_alarms.py resolve --id <id> --by hubu \
      --resolution "额度已重置"
  # 条件关闭 CAS（指南落地32，可选）：带 --expect-count/
  # --expect-last-seen/--expect-reopen-count 时在 store 锁内
  # 原子比对快照，任一不符（快照后同指纹新失败 duplicate 更新
  # count/last_seen，或已解决后 reopen 同 id）不关闭不改记录，
  # 返回 ok=true changed=true already_resolved=false exit0
  # （CAS 拒绝是预期结果非错误，调用方须查 changed 不得计
  # resolved）；不带条件参数的旧调用行为逐字不变。
  python3 scripts/learning_alarms.py summary [--now ISO] [--json]
  python3 scripts/learning_alarms.py deliver [--now ISO]
      [--outbox 文件或目录] [--data-dir backend/data]
      [--out public --out dist] [--publish-web backend/hud/publish_web.py]

退出码：0 成功；1 业务拦截（校验不过/未知 id/存量损坏等）；2 用法错误。
"""
import argparse
import base64
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

SCHEMA_ALARM = "learning-alarm/v1"
SCHEMA_OUTBOX = "learning-alarm-outbox/v1"
SCHEMA_LIVE = "alarm-summary-live/v1"
SCHEMA_QUARANTINE = "learning-alarm-quarantine/v1"
SCHEMA_QUARANTINE_ROTATION = "learning-alarm-quarantine-rotation/v1"
SCHEMA_QUARANTINE_ROTATION_INTENT = \
    "learning-alarm-quarantine-rotation-intent/v1"
# sidecar 轮转（审查修复6）：当前文件达阈值轮转，保留归档数。
# 测试可 monkeypatch 两常量（函数内读全局，不作默认参数）。
QUARANTINE_ROTATE_BYTES = 1024 * 1024
QUARANTINE_KEEP_ARCHIVES = 5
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
    if not isinstance(rec["status"], str) or rec["status"] not in STATUSES:
        raise Reject(f"{where} status 不在枚举内：{rec['status']!r}")
    if not isinstance(rec["category"], str) \
            or rec["category"] not in CATEGORY_RECIPIENTS:
        raise Reject(f"{where} category 不在枚举内：{rec['category']!r}")
    parse_time(rec["first_seen"], "first_seen")
    parse_time(rec["last_seen"], "last_seen")
    parse_time(rec["deadline_at"], "deadline_at")
    return rec


def load_records(path):
    if not path.exists():
        return []
    records = []
    # 严格只读版：按 \n 切行（U+2028/U+2029 不拆行）；非 UTF-8/深
    # 嵌套收口 Reject 点名不抛栈。writer 持锁路径改走
    # load_records_isolated 隔离迁移（审查修复4），本函数供
    # advisory_live 等只读调用方，坏行仍整文件拒绝不迁移。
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
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise Reject(f"{path} 原子写失败（{exc}），原文件未被半截覆盖")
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
    # 严格只读版同 load_records；writer 持锁路径改走
    # load_outbox_isolated 隔离迁移（审查修复4）。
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


# ---------------------------------------------------------------- 隔离迁移
# 审查修复4形状坏+审查修复5语义坏：writer 持锁路径坏行隔离迁移。
# 句法/形状坏（非 UTF-8、坏 JSON、深嵌套、非对象、缺字段、
# schema/status/category 枚举坏、时间坏、outbox 无 id）与
# deliver/pending 判定的语义完整性坏（指纹复算不符、delivered/
# status 矛盾、标已投递缺证据/时刻坏、id 重复）原样移入同目录
# sidecar <文件名>.quarantine.jsonl（raw_b64 在保留窗口内完整
# 保留原始字节、轮转淘汰后仅留累计计数，
# reason 只写分类码不回显原文），先 append sidecar+fsync 成功才
# 原子重写主文件只留好行；sidecar 写失败 Reject 且主文件不动。
# 去重键 (lineno, sha256)：崩溃在重写前重跑不重复追加，同内容同
# 行号再现 sidecar 已有原文不丢。重复 id 全隔离（见文件头防洗白
# 论证）。直接 load_records/load_outbox 保持严格只读口径不变
# （advisory_live 等只读调用方不取锁、不迁移）。
QUARANTINE_REASONS = ("non_utf8", "bad_json", "not_object",
                      "missing_fields", "bad_schema", "bad_status",
                      "bad_category", "bad_time", "no_id",
                      "fingerprint_mismatch",
                      "delivered_contradiction",
                      "delivered_missing_evidence",
                      "delivered_bad_time", "duplicate_id")


def quarantine_sidecar_path(path):
    return path.with_name(path.name + ".quarantine.jsonl")


def _classify_store_line(raw):
    """store 一行字节 -> (record, None) 或 (None, reason 分类码)。"""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "non_utf8"
    try:
        rec = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return None, "bad_json"
    if not isinstance(rec, dict):
        return None, "not_object"
    if any(f not in rec for f in REQUIRED_FIELDS):
        return None, "missing_fields"
    if rec["schema"] != SCHEMA_ALARM:
        return None, "bad_schema"
    if not isinstance(rec["status"], str) or rec["status"] not in STATUSES:
        return None, "bad_status"
    if not isinstance(rec["category"], str) \
            or rec["category"] not in CATEGORY_RECIPIENTS:
        return None, "bad_category"
    for field in ("first_seen", "last_seen", "deadline_at"):
        try:
            parse_time(rec[field], field)
        except Reject:
            return None, "bad_time"
    return rec, None


def _classify_outbox_line(raw):
    """outbox 一行字节 -> (entry, None) 或 (None, reason 分类码)。

    只判形状；指纹/delivered 矛盾/id 重复是语义完整性，另由
    _semantic_reason 在 semantic_check 路径逐行隔离。"""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "non_utf8"
    try:
        entry = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return None, "bad_json"
    if not isinstance(entry, dict):
        return None, "not_object"
    if not isinstance(entry.get("id"), str) or not entry["id"]:
        return None, "no_id"
    if entry.get("schema") not in (None, SCHEMA_OUTBOX):
        return None, "bad_schema"
    if not isinstance(entry.get("markdown"), str) \
            or not entry["markdown"].strip() \
            or not entry.get("created_at"):
        return None, "missing_fields"
    try:
        parse_time(entry["created_at"], "created_at")
    except Reject:
        return None, "bad_time"
    return entry, None


def _semantic_reason(entry):
    """outbox 形状合格条目的语义完整性分类（审查修复5）。

    返回 None（语义合格）或 reason 分类码。与 validate_outbox_entry
    同口径：未投递只有 delivered=false+not_delivered，已投递只有
    delivered=true+delivered 且带 delivered_at/证据 hash；指纹
    字段在场时须与 created_at+markdown 复算一致（旧条目无指纹
    字段以复算值为准，不判坏）。只回分类码，不回显原文。"""
    recomputed = summary_fingerprint(entry["created_at"],
                                     entry["markdown"])
    stored_fp = entry.get("summary_fingerprint")
    if stored_fp is not None and stored_fp != recomputed:
        return "fingerprint_mismatch"
    delivered, status = entry.get("delivered"), \
        entry.get("delivery_status")
    if delivered is False and status == "not_delivered":
        return None
    if delivered is True and status == "delivered":
        if not entry.get("delivered_at") \
                or not entry.get("delivery_evidence_hash"):
            return "delivered_missing_evidence"
        try:
            parse_time(entry["delivered_at"], "delivered_at")
        except Reject:
            return "delivered_bad_time"
        return None
    return "delivered_contradiction"


# 审查修复6 sidecar 轮转：当前达 QUARANTINE_ROTATE_BYTES 时逆序
# rename 成归档 .1（最新）….<keep>（最旧），淘汰文件先改名
# .dropping-<token> holding，新当前首行 rotation marker
# （dropped_cumulative 累计淘汰数 + dropped_tokens）与新隔离行
# 同 payload 临时文件 fsync 后原子落位，才重写主文件、重写
# 成功后才删 holding（顺序不可反：先删 holding 则崩溃在重写
# 前重跑时被淘汰坏行去重键消失会重复追加）。可续跑/幂等
# （返工）：任一 rename 前先落盘 rotation intent（计划映射/
# 目标累计/token，临时文件 fsync 后原子落位），重试先按
# intent 续跑已完成步跳过、marker 落位后清 intent；不按当前
# 序号重判淘汰——部分 shift 后重判会把已迁移归档再淘汰一
# 代、保留数永久缩水带空洞。intent 写失败时尚未 rename。
# 总数口径（论证）：marker 的 dropped_cumulative 是单调
# 不减的累计快照，后写 marker 已包含先前全部淘汰，故多份
# marker 并存取 max 不取 sum（sum 双计：D=5 与 D=8 并存真值 8）；
# 淘汰文件内旧 marker 本身不算条目，其累计 <= 现 max，经 max
# 并入新 marker（新累计 = 旧 max + 本次淘汰条目数），不另加。
# holding token 使崩溃窗口可判定：marker 未落位时 holding 未被
# 任何 marker 引用、条目照常计入总数；marker 落位后 holding
# 条目已计入累计、计数时排除，删 holding 失败/崩溃不双计，
# 下轮轮转重试删除、token 在 holding 消失后才从 marker 剪除。
# 任一窗口总数 = 现存条目（marker 除外、已计 holding 除外）
# + max 累计，恒等于轮转前总数（+本轮新行），不回退不双计；
# 去重键跨当前+全部归档+holding，崩溃重跑不重复追加。


def _sidecar_siblings(sidecar):
    """同目录归档/holding/轮转临时文件清单（按名解析，不用 glob
    防文件名特殊字符）。返回 (archives{序号:Path}, holdings
    [(Path,token)], temps[Path])。"""
    archives, holdings, temps = {}, [], []
    parent = sidecar.parent
    if not parent.is_dir():
        return archives, holdings, temps
    prefix = sidecar.name + "."
    try:
        names = os.listdir(parent)
    except OSError as exc:
        raise Reject(f"隔离 sidecar {sidecar.name} 目录读取失败"
                     f"（{exc}），主文件未动，拒绝运行")
    for name in names:
        if not name.startswith(prefix):
            continue
        suffix = name[len(prefix):]
        # 归档后缀只认规范形（返工条件三）：.01/.0 与 .1 同映射
        # 会静默吞一份、胜负取决于 listdir 顺序，确定性忽略；
        # isascii 防 '²' 类 unicode digit 使 int() 抛错。
        if suffix.isascii() and suffix.isdigit() \
                and suffix == str(int(suffix)) and int(suffix) >= 1:
            archives[int(suffix)] = parent / name
        elif suffix.startswith("dropping-") and suffix[9:]:
            holdings.append((parent / name, suffix[9:]))
        elif suffix.startswith("rotate-tmp-") and suffix[11:]:
            temps.append(parent / name)
        elif suffix.startswith("rotate-intent-tmp-") and suffix[18:]:
            temps.append(parent / name)
        # rotate-intent 本体不计数不清理，由续跑逻辑专管。
    holdings.sort(key=lambda item: item[0].name)
    return archives, holdings, temps


def _parse_sidecar_bytes(data):
    """一 sidecar 文件字节 -> (条目数, 去重键, marker累计或None,
    marker引用token集)。自身坏行容错不毒化：非空行计条目，
    去重键只认能解析出 lineno+sha256 的行；合法 rotation
    marker（schema 对 + dropped_cumulative 非负 int 非 bool）
    不算条目，畸形 marker 按坏行计条目。"""
    entries, keys, cumulative, tokens = 0, set(), None, set()
    for raw in data.split(b"\n"):
        if not raw.strip():
            continue
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            entries += 1
            continue
        if isinstance(doc, dict) \
                and doc.get("schema") == SCHEMA_QUARANTINE_ROTATION \
                and isinstance(doc.get("dropped_cumulative"), int) \
                and not isinstance(doc.get("dropped_cumulative"), bool) \
                and doc["dropped_cumulative"] >= 0:
            cumulative = doc["dropped_cumulative"] if cumulative is None \
                else max(cumulative, doc["dropped_cumulative"])
            listed = doc.get("dropped_tokens")
            if isinstance(listed, list):
                tokens |= {t for t in listed if isinstance(t, str) and t}
            continue
        entries += 1
        if isinstance(doc, dict) \
                and isinstance(doc.get("lineno"), int) \
                and not isinstance(doc.get("lineno"), bool) \
                and isinstance(doc.get("sha256"), str):
            keys.add((doc["lineno"], doc["sha256"]))
    return entries, keys, cumulative, tokens


def _scan_sidecar(sidecar):
    """跨当前+全部归档+holding 读去重键与隔离总数（审查修复6）。

    返回 dict：keys/total/ends_nl/current_exists/current_size/
    current_entries/archives{序号:(Path,条目数)}/holdings
    [{path,token,entries,counted}]/marker_max。counted=True 的
    holding 已计入 marker 累计、条目不重复计入 total（去重键
    仍收，原文证据还在 holding）。任一文件读失败 Reject，
    调用方主文件未动。"""
    archives, holdings, _temps = _sidecar_siblings(sidecar)
    parsed = {}      # 标识 -> (entries, keys, cumulative, tokens)
    sizes = {}

    def read(tag, path):
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise Reject(f"隔离 sidecar {path.name} 读取失败（{exc}），"
                         "主文件未动，拒绝运行")
        parsed[tag] = _parse_sidecar_bytes(data)
        sizes[tag] = len(data)
        return data

    current_exists = os.path.lexists(sidecar)
    ends_nl = True
    if current_exists:
        data = read("current", sidecar)
        ends_nl = not data or data.endswith(b"\n")
    for idx in sorted(archives):
        read(("archive", idx), archives[idx])
    for path, token in holdings:
        read(("holding", token), path)
    keys, marker_max, referenced = set(), 0, set()
    for _entries, file_keys, cumulative, tokens in parsed.values():
        keys |= file_keys
        if cumulative is not None:
            marker_max = max(marker_max, cumulative)
        referenced |= tokens
    total = marker_max
    holding_rows = []
    for path, token in holdings:
        entries = parsed[("holding", token)][0]
        counted = token in referenced
        if not counted:
            total += entries
        holding_rows.append({"path": path, "token": token,
                             "entries": entries, "counted": counted})
    archive_rows = {}
    for idx in sorted(archives):
        entries = parsed[("archive", idx)][0]
        archive_rows[idx] = (archives[idx], entries)
        total += entries
    current_entries = parsed["current"][0] if current_exists else 0
    total += current_entries
    return {"keys": keys, "total": total, "ends_nl": ends_nl,
            "current_exists": current_exists,
            "current_size": sizes.get("current", 0),
            "current_entries": current_entries,
            "archives": archive_rows, "holdings": holding_rows,
            "marker_max": marker_max}


def _fsync_dir_best_effort(parent):
    try:                # 目录项落盘（尽力而为，沿用现有口径）
        dir_fd = os.open(str(parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _rename_no_overwrite(src, dst):
    # POSIX rename 会静默覆盖目标：目标已存在宁可 Reject 也不丢条目。
    if os.path.lexists(dst):
        raise OSError(f"轮转目标已存在：{dst.name}")
    os.rename(src, dst)


def _sidecar_intent_path(sidecar):
    return sidecar.with_name(sidecar.name + ".rotate-intent")


def _valid_intent_suffix(suffix):
    """intent 计划后缀白名单：""=当前、规范归档 .N、holding。"""
    if suffix == "":
        return True
    if not isinstance(suffix, str) or not suffix.startswith("."):
        return False
    body = suffix[1:]
    if body.isascii() and body.isdigit():
        return body == str(int(body)) and int(body) >= 1
    if body.startswith("dropping-"):
        token = body[9:]
        return bool(token) and all(
            c.isascii() and (c.isalnum() or c in "-_") for c in token)
    return False


def _read_rotation_intent(sidecar):
    """读 rotation intent；无则 None。畸形/读失败 Reject
    fail-closed（主文件未动）：静默忽略会按当前序号重判淘汰、
    重开多淘汰一代窗口，宁可拒绝等人工处置。"""
    intent_path = _sidecar_intent_path(sidecar)
    if not os.path.lexists(intent_path):
        return None
    try:
        doc = json.loads(intent_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError,
            RecursionError) as exc:
        raise Reject(f"隔离 sidecar {sidecar.name} 轮转 intent "
                     f"读取失败（{exc}），主文件未动，拒绝运行")
    moves = doc.get("moves") if isinstance(doc, dict) else None
    ok = isinstance(doc, dict) \
        and doc.get("schema") == SCHEMA_QUARANTINE_ROTATION_INTENT \
        and isinstance(doc.get("rotation_token"), str) \
        and bool(doc["rotation_token"]) \
        and isinstance(doc.get("source_file"), str) \
        and isinstance(doc.get("dropped_cumulative"), int) \
        and not isinstance(doc.get("dropped_cumulative"), bool) \
        and doc["dropped_cumulative"] >= 0 \
        and isinstance(doc.get("dropped_tokens"), list) \
        and all(isinstance(t, str) and t
                for t in doc["dropped_tokens"]) \
        and isinstance(doc.get("keep_archives"), int) \
        and not isinstance(doc.get("keep_archives"), bool) \
        and doc["keep_archives"] >= 0 \
        and isinstance(doc.get("rotate_bytes"), int) \
        and not isinstance(doc.get("rotate_bytes"), bool) \
        and isinstance(doc.get("rotated_at"), str) \
        and isinstance(moves, list) \
        and all(isinstance(m, list) and len(m) == 2
                and _valid_intent_suffix(m[0])
                and _valid_intent_suffix(m[1]) and m[1] != ""
                and m[0] != m[1] for m in moves) \
        and len({m[0] for m in moves}) == len(moves) \
        and len({m[1] for m in moves}) == len(moves)
    if not ok:
        raise Reject(f"隔离 sidecar {sidecar.name} 轮转 intent "
                     "形状畸形，主文件未动，拒绝运行")
    # 计划合理性（复核 conditional）：形状合法但语义上不可能由
    # _rotate_sidecar 生成的 intent 同样 fail-closed——如空
    # moves/缺 current move 时执行会把 marker 直接覆盖当前
    # sidecar 静默丢条目。合法计划恒含恰一条 current move
    # （keep>=1 时 ""->.1、keep=0 时 ""->holding）；归档源
    # 只能 shift 到 .N+1 或淘汰进 holding（keep=0 无 shift，
    # 全部淘汰）；holding 从不作源（legacy 未计 holding 只
    # 并入累计不改名）；holding 目标 token 须已登记在
    # dropped_tokens，否则其条目不会被累计引用而双计/丢失。
    keep = doc["keep_archives"]
    dropped_tokens = set(doc["dropped_tokens"])
    current_moves = [m for m in moves if m[0] == ""]
    plausible = bool(moves) and len(current_moves) == 1
    if plausible:
        current_dst = current_moves[0][1]
        plausible = current_dst == ".1" if keep >= 1 \
            else current_dst.startswith(".dropping-")
    if plausible:
        for src_suffix, dst_suffix in moves:
            if src_suffix.startswith(".dropping-"):
                plausible = False
                break
            if dst_suffix.startswith(".dropping-"):
                if dst_suffix[len(".dropping-"):] not in dropped_tokens:
                    plausible = False
                    break
                continue
            if src_suffix == "":
                continue        # current->.1 已在上面核过
            # 归档源 shift：目标只能 .N+1，且 keep=0 不得 shift。
            if keep == 0 or dst_suffix != f".{int(src_suffix[1:]) + 1}":
                plausible = False
                break
    if not plausible:
        raise Reject(f"隔离 sidecar {sidecar.name} 轮转 intent "
                     "计划不合理（非轮转可生成），主文件未动，拒绝运行")
    return doc


def _write_rotation_intent(sidecar, intent):
    """intent 临时文件 fsync 后原子落位（任一 rename 前调用；
    写失败时尚未 rename、主文件未动）。OSError 上抛调用方。"""
    tmp = sidecar.with_name(
        f"{sidecar.name}.rotate-intent-tmp-{uuid.uuid4().hex[:16]}")
    try:
        with open(tmp, "xb") as fh:
            fh.write(json.dumps(intent, ensure_ascii=False)
                     .encode("utf-8") + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, _sidecar_intent_path(sidecar))
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir_best_effort(sidecar.parent)


def _clear_rotation_intent(sidecar):
    # 删不掉不致命：下轮续跑见 marker rotation_token 已落位
    # 只清 intent 不重放计划。
    try:
        os.unlink(_sidecar_intent_path(sidecar))
    except OSError:
        pass


def _execute_rotation_plan(sidecar, intent, new_lines):
    """按 intent 计划执行/续跑，marker 落位后清 intent。

    续跑点判定：计划顺序保证任一 move 的目标槽位若初始被占，
    必被更早的 move（淘汰/shift）腾空，holding 目标为新 token
    初始必缺；故已完成步的目标恒存在、第一个目标缺失的
    move 即续跑点（不能逐条按源/目标存在判定：shift 槽位
    会被后续 move 回填，如 .5 已淘汰进 holding 后 .4->.5
    使 .5 与 holding 同在）。续跑点起每步要求源在、目标缺，
    否则 OSError fail-closed（不覆盖、不静默丢）。全部 move
    后 marker（+新隔离行）临时文件 fsync 原子落位为新当前。
    OSError 上抛，intent 保留供重试。"""
    moves = intent["moves"]
    start = len(moves)
    for pos, (_src_suffix, dst_suffix) in enumerate(moves):
        if not os.path.lexists(
                sidecar.with_name(sidecar.name + dst_suffix)):
            start = pos
            break
    for src_suffix, dst_suffix in moves[start:]:
        src = sidecar.with_name(sidecar.name + src_suffix)
        dst = sidecar.with_name(sidecar.name + dst_suffix)
        if not os.path.lexists(src) or os.path.lexists(dst):
            raise OSError(
                f"轮转续跑状态异常：{src.name} 存在="
                f"{os.path.lexists(src)}、{dst.name} 存在="
                f"{os.path.lexists(dst)}")
        _rename_no_overwrite(src, dst)
    # 落 marker 前断言当前已移走（复核 conditional 兜底）：
    # 合法计划全部 move 完成后当前恒缺失（current move 必把
    # 它改名进 .1/holding），已提交 marker 的残留 intent 由
    # _resume_rotation_intent 先行只清不进 execute。若当前
    # 仍在（如完整计划的目标槽位被预置假文件、续跑点误判
    # 全部完成），os.replace 落 marker 会覆盖当前静默丢
    # 条目——宁可 OSError 上抛、intent 保留、主文件不动。
    if os.path.lexists(sidecar):
        raise OSError(
            f"轮转落 marker 前当前 sidecar 仍存在：{sidecar.name}，"
            "拒绝覆盖")
    marker = {
        "schema": SCHEMA_QUARANTINE_ROTATION,
        "source_file": intent["source_file"],
        "dropped_cumulative": intent["dropped_cumulative"],
        "dropped_tokens": intent["dropped_tokens"],
        "rotated_at": intent["rotated_at"],
        "keep_archives": intent["keep_archives"],
        "rotate_bytes": intent["rotate_bytes"],
        "rotation_token": intent["rotation_token"],
    }
    payload = (json.dumps(marker, ensure_ascii=False)
               .encode("utf-8") + b"\n" + b"".join(new_lines))
    tmp = sidecar.with_name(
        f"{sidecar.name}.rotate-tmp-{uuid.uuid4().hex[:16]}")
    try:
        with open(tmp, "xb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, sidecar)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _clear_rotation_intent(sidecar)
    _fsync_dir_best_effort(sidecar.parent)


def _resume_rotation_intent(path, sidecar):
    """持锁 writer 路径入口续跑未完成轮转（返工条件一）。

    intent 在 = 上一轮轮转未提交（rename/marker 中途失败或
    崩溃）：按原计划补完剩余步+marker（不带新隔离行，新行
    由调用方扫描后追加到新当前），不重判淘汰。marker 已
    落位（rotation_token 对上）只清 intent 不重放。失败
    Reject、主文件未动、intent 保留，下轮再续。无 intent
    的未计 holding（旧版残留）不在此处理，仍由下轮轮转
    并入累计（C2 口径不变）。"""
    intent = _read_rotation_intent(sidecar)
    if intent is None:
        return
    if os.path.lexists(sidecar):
        try:
            data = sidecar.read_bytes()
        except OSError as exc:
            raise Reject(f"隔离 sidecar {sidecar.name} 读取失败"
                         f"（{exc}），主文件未动，拒绝运行")
        for raw in data.split(b"\n"):
            if not raw.strip():
                continue
            try:
                doc = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError,
                    RecursionError):
                continue
            if isinstance(doc, dict) \
                    and doc.get("schema") == SCHEMA_QUARANTINE_ROTATION \
                    and doc.get("rotation_token") \
                    == intent["rotation_token"]:
                _clear_rotation_intent(sidecar)
                return
    try:
        _execute_rotation_plan(sidecar, intent, [])
    except OSError as exc:
        raise Reject(f"隔离 sidecar {sidecar.name} 轮转续跑失败"
                     f"（{exc}），主文件 {path.name} 未动，拒绝运行")


def _rotate_sidecar(path, sidecar, state, new_lines, at_iso):
    """轮转当前 sidecar 并落位新当前（marker 首行 + 新隔离行）。

    调用方持锁且已判定达阈值、且已先续跑清掉旧 intent。
    先把计划（淘汰/shift 映射、目标累计、holding token）落盘
    rotation intent 再执行；任一步失败 Reject、主文件未动、
    intent 保留，重试按计划续跑不多淘汰。成功返回 (轮转后
    总数, 待删 holding 路径)（总数=轮转前总数 + 新行数，
    不回退；holding 待调用方重写主文件成功后再删）。"""
    keep = max(0, int(QUARANTINE_KEEP_ARCHIVES))
    # 本次淘汰：序号 >= keep 的归档（keep=5 时 .5 起淘汰、.4->.5
    # 保留；keep=0 时当前与全部归档都淘汰）+ 上轮崩溃留下的未计
    # holding（已是 holding 名，只并入累计不改名，C2 口径）。
    dropped = []        # (源后缀, 条目数, 已有token或None)
    for idx in sorted(state["archives"]):
        _archive_path, entries = state["archives"][idx]
        if idx >= keep:
            dropped.append((f".{idx}", entries, None))
    for holding in state["holdings"]:
        if not holding["counted"]:
            dropped.append((f".dropping-{holding['token']}",
                            holding["entries"], holding["token"]))
    if keep == 0:
        dropped.append(("", state["current_entries"], None))
    dropped_entries = sum(entries for _src, entries, _tok in dropped)
    # 已计 holding 的 token 继续写进新 marker（文件还在就不能剪，
    # 否则条目会被重新计入与累计双计）；文件消失后下轮自然剪除。
    marker_tokens = [h["token"] for h in state["holdings"] if h["counted"]]
    holding_paths = [h["path"] for h in state["holdings"] if h["counted"]]
    moves = []
    for src_suffix, _entries, token in dropped:
        if token is None:
            token = uuid.uuid4().hex[:16]
            moves.append([src_suffix, f".dropping-{token}"])
            holding_paths.append(sidecar.with_name(
                f"{sidecar.name}.dropping-{token}"))
        else:
            holding_paths.append(sidecar.with_name(
                sidecar.name + src_suffix))
        marker_tokens.append(token)
    if keep >= 1:
        # 逆序 shift：目标槽位已被淘汰改名或上一轮 shift 腾空。
        for idx in sorted((i for i in state["archives"] if i < keep),
                          reverse=True):
            moves.append([f".{idx}", f".{idx + 1}"])
        moves.append(["", ".1"])
    intent = {
        "schema": SCHEMA_QUARANTINE_ROTATION_INTENT,
        "source_file": path.name,
        "rotation_token": uuid.uuid4().hex[:16],
        "moves": moves,
        "dropped_cumulative": state["marker_max"] + dropped_entries,
        "dropped_tokens": marker_tokens,
        "rotated_at": at_iso,
        "keep_archives": keep,
        "rotate_bytes": int(QUARANTINE_ROTATE_BYTES),
    }
    try:
        _write_rotation_intent(sidecar, intent)
        _execute_rotation_plan(sidecar, intent, new_lines)
    except OSError as exc:
        raise Reject(f"隔离 sidecar {sidecar.name} 轮转失败（{exc}），"
                     f"主文件 {path.name} 未动，拒绝运行")
    # holding 不在此删：调用方须等主文件重写成功后再删，否则
    # 崩溃在重写前重跑时被淘汰坏行的去重键已随 holding 消失、
    # 会重复追加（审查修复6规格3）。删不掉也不双计（token
    # 引用排除计数），后续 load 顺手清理已计 holding。
    return state["total"] + len(new_lines), holding_paths


def _isolated_load(path, kind, at=None, semantic_check=False):
    """持锁 writer 路径隔离版加载。调用方必须持 locked(path)。

    返回 (好行列表, 本轮隔离明细, sidecar 总数)。明细条目：
    {source_file, lineno, sha256(前12), reason, quarantine_file}。
    semantic_check=True（deliver/pending，outbox）时语义完整性坏
    与形状坏同逐行隔离、好行继续（审查修复5）；重复 id 的全部
    行隔离（单行自身语义坏时记自身 reason，否则 duplicate_id），
    不留首条防洗白。semantic_check=False（append/summary/store）
    不判语义，口径不变。当前 sidecar 非空且达
    QUARANTINE_ROTATE_BYTES 时先轮转再追加新隔离行（审查修复6，
    无新坏行/主文件不存在也轮转，但不改主文件、不假报隔离；
    每轮至多轮转一次，单行超阈值下轮再轮转不死循环）。
    """
    sidecar = quarantine_sidecar_path(path)
    # 上轮轮转崩溃留下的临时文件不计数、持锁内尽力清理（内容
    # 可由主文件坏行+去重键重导，不丢证据）。
    for tmp in _sidecar_siblings(sidecar)[2]:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    # 上一轮轮转未提交（intent 在）先按计划续跑补完，再扫描
    # 计算去重/总数/新行（返工条件一）；续跑失败 Reject 且
    # 主文件未动。严格只读版不走此路径、不动 intent。
    _resume_rotation_intent(path, sidecar)
    state = _scan_sidecar(sidecar)
    keys, total, ends_nl = state["keys"], state["total"], state["ends_nl"]
    data = b""
    if path.exists():
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise Reject(f"{path} 读取失败（{exc}），拒绝运行且不覆盖原文件")
    classify = _classify_store_line if kind == "store" \
        else _classify_outbox_line
    good, bad = [], []   # good: (lineno, raw, obj)；bad: (lineno, raw, reason)
    for lineno, raw in enumerate(data.split(b"\n"), 1):
        if not raw.strip():
            continue
        obj, reason = classify(raw)
        if reason is None:
            good.append((lineno, raw, obj))
        else:
            bad.append((lineno, raw, reason))
    if semantic_check:
        # 语义坏逐行隔离（审查修复5）：先逐行分类，再处理重复 id。
        # 重复 id 全隔离不留首条——同 id 内容/投递状态冲突时真伪
        # 不可判（id 由指纹派生、append 碰撞会改名，存量重复只
        # 可能来自篡改/损坏/重放），留任一条都可能把 pending
        # critical 洗成已送达或投递篡改卡；全隔离明标计数人工
        # 裁决，代价至多同卡重发，不假报送达。
        id_counts = Counter(obj["id"] for _ln, _raw, obj in good)
        kept = []
        for lineno, raw, obj in good:
            reason = _semantic_reason(obj)
            if reason is None and id_counts[obj["id"]] > 1:
                reason = "duplicate_id"
            if reason is None:
                kept.append((lineno, raw, obj))
            else:
                bad.append((lineno, raw, reason))
        good = kept
        bad.sort(key=lambda item: item[0])
    detail, new_lines = [], []
    at_iso = iso(at) if at is not None else iso(now_dt())
    if bad:
        for lineno, raw, reason in bad:
            digest = hashlib.sha256(raw).hexdigest()
            detail.append({"source_file": path.name, "lineno": lineno,
                           "sha256": digest[:12], "reason": reason,
                           "quarantine_file": sidecar.name})
            if (lineno, digest) in keys:
                continue        # 崩溃重跑/同内容同行号再现：原文已在 sidecar
            keys.add((lineno, digest))
            new_lines.append(json.dumps({
                "schema": SCHEMA_QUARANTINE,
                "source_file": path.name,
                "lineno": lineno,
                "sha256": digest,
                "byte_len": len(raw),
                "raw_b64": base64.b64encode(raw).decode("ascii"),
                "reason": reason,
                "quarantined_at": at_iso,
            }, ensure_ascii=False).encode("utf-8") + b"\n")
    # 轮转在追加新隔离行之前（新行进新当前文件）；无新坏行也
    # 轮转。当前为空（不存在/0 字节）不轮转：单行超阈值照常
    # 写入当前，下轮再轮转。轮转/marker 写失败 Reject 且主文件
    # 未动（_rotate_sidecar 内保证），不走到下面重写主文件。
    # 已计 holding（上轮崩溃/删失败残留）本轮清理；未计 holding
    # 留到下轮轮转并入累计再删（每轮失败至多留一个，不无界）。
    holdings_to_delete = [h["path"] for h in state["holdings"]
                          if h["counted"]]
    if state["current_size"] > 0 \
            and state["current_size"] >= int(QUARANTINE_ROTATE_BYTES):
        total, rotated_holdings = _rotate_sidecar(
            path, sidecar, state, new_lines, at_iso)
        holdings_to_delete += rotated_holdings
    elif new_lines:
        payload = (b"" if ends_nl else b"\n") + b"".join(new_lines)
        try:
            with open(sidecar, "ab") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise Reject(
                f"隔离 sidecar {sidecar.name} 写入失败（{exc}），"
                f"主文件 {path.name} 未动，拒绝运行")
        _fsync_dir_best_effort(sidecar.parent)
        total += len(new_lines)
    if bad:
        # sidecar（含轮转 marker）已 fsync 落位，才原子重写主文件
        # 只留好行；无坏行时主文件逐字不动（轮转不假报隔离）。
        try:
            save_records(path, [obj for _ln, _raw, obj in good])
        except Reject as exc:
            raise Reject(f"{exc}；坏行已隔离至 {sidecar.name}，"
                         "重跑将去重后重试重写主文件，好行不丢")
    # 主文件已重写（或无坏行）：holding 证据使命完成，尽力删除；
    # 删不掉不双计，下轮 load 再清理已计 holding。
    for holding_path in holdings_to_delete:
        try:
            os.unlink(holding_path)
        except OSError:
            pass
    if holdings_to_delete:
        _fsync_dir_best_effort(sidecar.parent)
    return [obj for _ln, _raw, obj in good], detail, total


def load_records_isolated(path, at=None):
    """store 隔离版（调用方持锁）：形状坏行隔离，好行照常返回。"""
    return _isolated_load(path, "store", at=at)


def load_outbox_isolated(path, at=None, semantic_check=False):
    """outbox 隔离版（调用方持锁）：形状坏行隔离；semantic_check
    时指纹不符/delivered 矛盾/缺证据/id 重复同逐行隔离。"""
    return _isolated_load(path, "outbox", at=at,
                          semantic_check=semantic_check)


def _quarantined_field(detail):
    # 防洗白（审查修复5）：计数与明细同出，不静默丢弃。
    return {"quarantined_count": len(detail),
            "quarantined": detail} if detail else {}



def append_outbox(path, entry, at=None):
    """outbox 只追加（持锁内查存量 + fsync）；条目自带未真投递标记。

    幂等（刑部审加速学习6改法4）：已有同 id 且同 summary_fingerprint
    的条目时不重复追加，返回 (False, 已有条目 id, 已有条目)；内容变了（指纹
    不同）才追加新条。指纹是 id 的来源，同指纹即同 id，故按指纹
    命中判定 duplicate——这样 id 碰撞改名后的条目重跑也能命中，
    不会第三次追加。同 id 但指纹不同（哈希碰撞/存量被改）时新条
    id 追加指纹后续段改名，outbox 内 id 保持唯一。
    查存量与追加在同一把锁内，并发同刻 summary 只落一条。
    存量形状坏行先隔离迁移（审查修复4）；语义完整性不在此判
    （同 id 指纹不同碰撞改名口径不变，deliver/pending 才语义
    隔离，审查修复5）。返回 (appended, id, stored, quarantined)。
    """
    with locked(path):
        return _append_outbox_locked(path, entry, at=at)


def _append_outbox_locked(path, entry, at=None):
    """append_outbox 持锁内本体（cmd_summary 已持 outbox 锁时用）。"""
    existing, quarantined, _total = load_outbox_isolated(path, at=at)
    fp = entry["summary_fingerprint"]
    for old in existing:
        if entry_fingerprint(old) == fp:
            return False, old["id"], old, quarantined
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
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    except OSError as exc:
        raise Reject(f"{path} 追加失败（{exc}），未追加汇总卡")
    return True, entry["id"], entry, quarantined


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
        records, quarantined, _qt = load_records_isolated(store, at=at)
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
                        "alarm": derived(rec, at), "store": str(store),
                        **_quarantined_field(quarantined)}
            # 已解决后同指纹再发生：新一轮重新打开，保留上一轮留痕
            fresh["reopen_count"] = rec.get("reopen_count", 0) + 1
            fresh["previous_resolved_at"] = rec.get("resolved_at")
            rec.clear()
            rec.update(fresh)
            save_records(store, records)
            return {"ok": True, "duplicate": False, "reopened": True,
                    "alarm": derived(rec, at), "store": str(store),
                    **_quarantined_field(quarantined)}
        records.append(fresh)
        save_records(store, records)
        return {"ok": True, "duplicate": False,
                "alarm": derived(fresh, at), "store": str(store),
                **_quarantined_field(quarantined)}


def cmd_list(args):
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records, quarantined, _qt = load_records_isolated(store, at=at)
    alarms = [derived(r, at) for r in records
              if not args.status or r["status"] == args.status]
    return {"ok": True, "now": iso(at), "count": len(alarms),
            "undisposed": sum(1 for a in alarms if a["status"] != "resolved"),
            "alarms": alarms, "store": str(store),
            **_quarantined_field(quarantined)}


def cmd_ack(args):
    if not norm(args.by):
        raise Reject("ack 必须带 --by（谁确认收到）")
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records, quarantined, _qt = load_records_isolated(store, at=at)
        try:
            rec = find_record(records, args.id)
        except Reject as exc:
            if quarantined:
                raise Reject(f"{exc}（本轮已隔离 {len(quarantined)} 条"
                             f"坏行至 {quarantine_sidecar_path(store).name}，"
                             "好行保留）")
            raise
        if rec["status"] == "resolved":
            raise Reject(f"告警 {rec['id']} 已解决，不能再 ack")
        rec["status"] = "acked"
        rec["acked_at"] = iso(at)
        rec["acked_by"] = norm(args.by)
        rec["ack_note"] = norm(args.note) or None
        save_records(store, records)
        return {"ok": True, "alarm": derived(rec, at), "store": str(store),
                **_quarantined_field(quarantined)}


def _expect_conditions(args):
    """指南落地32 CAS 条件校验：返回 {字段: 期望值}（可为空）。

    负数/畸形 expect 值在进锁前 Reject（exit1 不落盘不抛栈）；
    非整数形由 argparse type=int 以 exit2 拒绝。expect-count
    须>=1（count 自 1 起）、expect-reopen-count 须>=0、
    expect-last-seen 须合法 ISO 时间。"""
    expect = {}
    count = getattr(args, "expect_count", None)
    if count is not None:
        if isinstance(count, bool) or not isinstance(count, int) \
                or count < 1:
            raise Reject(f"--expect-count 须为>=1 的整数：{count!r}")
        expect["count"] = count
    reopen = getattr(args, "expect_reopen_count", None)
    if reopen is not None:
        if isinstance(reopen, bool) or not isinstance(reopen, int) \
                or reopen < 0:
            raise Reject(
                f"--expect-reopen-count 须为>=0 的整数：{reopen!r}")
        expect["reopen_count"] = reopen
    last_seen = getattr(args, "expect_last_seen", None)
    if last_seen is not None:
        parse_time(last_seen, "--expect-last-seen")
        expect["last_seen"] = str(last_seen).strip()
    return expect


def cmd_resolve(args):
    if not norm(args.by):
        raise Reject("resolve 必须带 --by（谁处置的）")
    if not norm(args.resolution):
        raise Reject("resolve 必须带 --resolution（处置结果），"
                     "不许无说明关告警")
    expect = _expect_conditions(args)
    at = now_dt(args.now)
    store = resolve_store(args.store, "alarms.jsonl")
    with locked(store):
        records, quarantined, _qt = load_records_isolated(store, at=at)
        try:
            rec = find_record(records, args.id)
        except Reject as exc:
            if quarantined:
                raise Reject(f"{exc}（本轮已隔离 {len(quarantined)} 条"
                             f"坏行至 {quarantine_sidecar_path(store).name}，"
                             "好行保留）")
            raise
        if expect:
            # 指南落地32 原子条件关闭：仍在 locked(store) 锁内、
            # 改 status 前比对快照条件，消除 list→resolve 间
            # 同指纹新失败（duplicate 更新 count/last_seen，或
            # resolve 后 reopen 同 id 改 reopen_count）被旧成功
            # 误关的竞态窗。任一不符不关闭、不改记录、不落盘
            # （隔离迁移口径与既有 writer 路径同）；changed 是
            # 预期 CAS 结果非错误，ok=true exit0 明标，调用方
            # 须查 changed、不得计入 resolved。存量字段畸形
            # （非整数 count/reopen_count 等）一律按不符处理
            # fail-closed。last_seen 按快照原文精确比对（list
            # 输出即记录原文；异写同时刻只会误判 changed 跳过
            # 关闭，安全侧）。
            current = {"count": rec.get("count"),
                       "last_seen": rec.get("last_seen"),
                       "reopen_count": rec.get("reopen_count", 0)}
            if any(current[k] != v or isinstance(current[k], bool)
                   for k, v in expect.items()):
                return {"ok": True, "changed": True,
                        "already_resolved":
                            rec["status"] == "resolved",
                        "alarm": derived(rec, at),
                        "store": str(store),
                        **_quarantined_field(quarantined)}
        if rec["status"] == "resolved":
            return {"ok": True, "already_resolved": True,
                    **({"changed": False} if expect else {}),
                    "alarm": derived(rec, at), "store": str(store),
                    **_quarantined_field(quarantined)}
        rec["status"] = "resolved"
        rec["resolved_at"] = iso(at)
        rec["resolved_by"] = norm(args.by)
        rec["resolution"] = norm(args.resolution)
        save_records(store, records)
        return {"ok": True, "already_resolved": False,
                **({"changed": False} if expect else {}),
                "alarm": derived(rec, at), "store": str(store),
                **_quarantined_field(quarantined)}


def summary_markdown(alarms, at, outbox_path, quarantine_total=0):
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
    ]
    if quarantine_total > 0:
        # 用 sidecar 总数（非本轮隔离数）：同刻重试总数不变，
        # markdown 指纹不变，不追加第二卡（审查修复4）。
        lines.append(
            f"- 隔离提醒：告警 store/outbox 共有 {quarantine_total} 条"
            "坏行（形状/语义）已隔离至 sidecar 当前及轮转归档"
            "（*.quarantine.jsonl*，总数含当前、归档与已淘汰累计；"
            f"保留最近 {max(0, int(QUARANTINE_KEEP_ARCHIVES))} 份归档，"
            "原文 raw_b64 在保留窗口（当前+归档）内完整保留、"
            "reason 分类码；超出窗口的淘汰条目仅计入 rotation "
            "marker 累计、原文不再保留），好行照常汇总；"
            "被隔离条目未投递、未标 delivered、隔离不算送达，"
            "须人工处置。")
    lines.append("")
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
    # 持 store 锁再持 outbox 锁（全仓唯一锁序 store->outbox，无反序）：
    # 先隔离两文件形状坏行（语义坏在 deliver/pending 隔离）、
    # 全程无并发 writer 插入坏行，同刻重试 markdown 指纹不变幂等。
    with locked(store):
        records, q_store, store_q_total = load_records_isolated(
            store, at=at)
        with locked(outbox):
            _existing, q_outbox, outbox_q_total = load_outbox_isolated(
                outbox, at=at)
            quarantine_total = store_q_total + outbox_q_total
            alarms = [derived(r, at) for r in records]
            markdown = summary_markdown(
                alarms, at, outbox, quarantine_total=quarantine_total)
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
                "direct_to_user": any(a["direct_to_user"]
                                      for a in undisposed),
                "undisposed_count": len(undisposed),
                "overdue_count": sum(1 for a in undisposed if a["overdue"]),
                "alarm_ids": [a["id"] for a in undisposed],
                "markdown": markdown,
            }
            appended, outbox_id, stored, q_append = \
                _append_outbox_locked(outbox, entry, at=at)
    quarantined = q_store + q_outbox + q_append
    # duplicate 回读先过语义复核（审查修复5返工条件2）：存量条目
    # delivered/status 矛盾、指纹不符、缺证据等语义坏时不报
    # delivered=true 洗白，delivered=false 并带分类码明标；
    # 语义好（已真送达/未投递）口径不变。隔离迁移仍在
    # deliver/pending 把关，本处只明标不迁移。
    stored_reason = _semantic_reason(stored) if not appended else None
    if args.json:
        # duplicate 时回读存量条目的真实投递状态（可能已被 deliver 送达），
        # 不拿新组装条目的 not_delivered 覆盖事实
        return {"ok": True, "now": iso(at),
                "undisposed": len(undisposed),
                "overdue": entry["overdue_count"],
                "direct_to_user": entry["direct_to_user"],
                "delivery_status": stored.get("delivery_status",
                                              "not_delivered"),
                "delivered": bool(stored.get("delivered"))
                and stored_reason is None,
                **({"stored_semantic_reason": stored_reason}
                   if stored_reason else {}),
                "outbox": str(outbox), "outbox_id": outbox_id,
                "summary_fingerprint": fp,
                "duplicate": not appended, "outbox_appended": appended,
                **({"quarantine_total": quarantine_total}
                   if quarantine_total > 0 else {}),
                **_quarantined_field(quarantined),
                "markdown": markdown}
    if not appended:
        markdown += (f"\n> duplicate：同刻同汇总已在 outbox"
                     f"（{outbox_id}），未重复追加。\n")
        if stored_reason:
            markdown += (f"> 存量条目语义坏（{stored_reason}），"
                         "不算已送达，待 deliver/pending 隔离明标。\n")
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
    quarantined = []
    try:
        return _cmd_deliver(args, quarantined)
    except Reject as exc:
        if quarantined:
            raise Reject(f"{exc}（本轮已隔离 {len(quarantined)} 条"
                         f"坏行至 {quarantined[0]['quarantine_file']}，"
                         "被隔离行未标 delivered，好行保留未丢）")
        raise


def _cmd_deliver(args, quarantined):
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
        # 形状坏+语义坏（指纹不符/矛盾/缺证据/id 重复）逐行隔离，
        # 好行继续投递（审查修复5）；被隔离行不标 delivered。
        entries, detail, _qt = load_outbox_isolated(
            outbox, at=at, semantic_check=True)
        quarantined.extend(detail)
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
                    **_quarantined_field(quarantined),
                    "note": "无未投递汇总卡，已投递条目不重复发布，"
                            "同源文件未动"
                            + (f"；本轮隔离 {len(quarantined)} 条坏行"
                               "未投递、未标 delivered，须人工处置"
                               if quarantined else "")
                            + "；" + SUPPLY_NOTE}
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
                        "delivery_evidence_hash 回写为准"
                        + (f"；本轮隔离 {len(quarantined)} 条坏行"
                           "（见 quarantined 明细）未投递、未标 "
                           "delivered，隔离不算送达"
                           if quarantined else "")
                        + "；" + SUPPLY_NOTE,
            },
            "count": len(cards),
            "quarantined_count": len(quarantined),
            "quarantined": quarantined,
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
                **_quarantined_field(quarantined),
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
    p.add_argument("--expect-count", type=int, default=None,
                   help="CAS 条件：记录 count 须等于此值才关"
                        "（指南落地32，可选）")
    p.add_argument("--expect-last-seen", default=None,
                   help="CAS 条件：记录 last_seen 须等于此 ISO "
                        "时间原文才关（可选）")
    p.add_argument("--expect-reopen-count", type=int, default=None,
                   help="CAS 条件：记录 reopen_count 须等于此值"
                        "才关（可选）")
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
