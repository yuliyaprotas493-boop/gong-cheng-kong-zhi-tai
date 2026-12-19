#!/usr/bin/env python3
"""技能生命周期与 manifest 校验（运行制度第九节 9.5 的程序接线）。

确定性、零模型、无外部下载。链路：
  register   登记技能 manifest（JSON）：字段/版本/状态/哈希格式校验，
             可选 --content 内容文件复算 sha256 与 manifest 对账；
             只许以候选/试用入册，转正式必须走 transition 留证据。
  transition 状态流转：候选→试用→正式→观察→归档（试用可退回候选、
             观察可回正式、归档恢复须重审回候选）；跳级拒绝。
             纠正流转正式→试用仅限证据口径纠正（如评测证据不够格被
             独立审封驳）：须审查席≠归属席、独立审证据文件存在、
             reason 必填且引用该审稿文件，append-only 不删历史。
             归属席/审查席按 learning_loop.seat_identity 名册归一
             （工部=gongbu 组与 gongbu-1 等别名同席自审拒、杜撰席拒）；
             转正式须独立审证据文件 + 评测不退步证据文件（均须为
             已存在文件路径，口头声明/杜撰文件名拒）；归档恢复同样
             须独立审证据文件。正式/观察态不得直接升版登记吞掉
             正式版：须先走观察→归档再登记新版候选，拒绝时点名。
             转正式另须该技能已有 promotion-threshold note（门槛定版
             落账本，见 note；无 note 点名拒绝）。祖父条款：本前置只
             焊 cmd_transition 的新转正式，replay 不因历史已正式技能
             无 note 拒绝（历史正式不追溯，防旧账本整册误判损坏）。
  note       给已登记技能追加标注事件（不改变状态/版本/哈希/更新时
             刻）：kind 只认枚举 promotion-threshold；reason 必填且须
             含门槛定版关键数值点（≥3条真实/3个不同事件证据互不相同/
             ≥2日期 Asia/Shanghai/≥2种语义不同场景/near-miss 全声明
             未处置上限0、已处置上限2、处置后再积≥1条无复发、隐瞒清
             零重积/评测全量不退步/逐条人工核/校验器条数只作格式前
             置不作转正式证据，缺项点名拒绝）且引用证据文件名；
             evidence 必填已存在文件；reviewer 必填且归一后≠归属席
             （自审拒）；同技能同 kind+同 evidence+同 reason 重复拒
             防刷。定版≠达标：note 只落门槛，不证明试用记录已积累。
  check      校验单个 manifest（+可选内容哈希对账）或整册 store
             （逐条重放事件：流转合法、版本递增、哈希格式、重复登记、
             转正式/归档恢复/正式→试用纠正的审查席归一后≠归属席且
             证据文件存在、纠正 reason 引审稿、note 同验 kind/数值点/
             证据/自审/重复；手改账本无证据转正式或塞假 note 点名行
             号拒绝；历史正式无 note 按祖父条款不拒）。逐项明标门槛
             note 有/无。
  list       列当前每项技能的最新状态（由事件重放得出），逐项明标
             门槛 note 有/无；--json 带 notes 与
             promotion_threshold_note/promotion_threshold_notes 字段。
             账本有残余时 stderr 明标 degraded（降级兼容读、不
             背书）并点名全部残余计数与迁移命令，stdout/JSON
             供给面形状不变（加速学习24，见 read_degraded）。
  migrate-evidence-paths
             存量路径相对化迁移（加速学习22+返工）：evidence/
             review_evidence/eval_no_regression 新写入一律存相对
             仓库 ROOT 的规范路径（仓内直写、仓外 ../ 相对段），
             不存本机绝对路径；manifest 自由文本（source/
             eval_pointer/rollback_point）与 note/transition
             reason 新写入含家目录绝对路径一律拒绝。已存相对
             路径 replay/check 只按 ROOT 解析（cwd 同名伪造文件
             不得劫持重放），cwd 退路只许 CLI 新输入阶段且成功
             输出回显规范证据路径。生产/隔离口径由 store 解析后
             位置决定、不可由参数绕过：store 在 ROOT 内（含生产
             账本默认位置、符号链接指向 ROOT 内）为生产口径，
             证据解析后落系统临时目录拒绝、落敏感隐藏目录
             （.ssh/.gnupg/.aws/.azure/.config/.kube/.docker/
             .password-store，任何 store 均拒）拒绝；store 在
             ROOT 外为隔离口径（单测/演练临时 store），可许临时
             目录证据，但账本拷回 ROOT 内后 replay/check 按生产
             口径重验、临时证据会被拒。穿越到系统目录、符号链接
             逃逸、证据不存在一律拒绝（fail-closed）。replay 兼容
             读存量 legacy 绝对路径/非规范相对（./、//、a/../ 段）/
             自由文本内嵌家目录绝对路径并归一（重复 note 判定按
             归一后同一证据），check 明标三类残余计数且任一 >0
             拒绝通过、点名本命令迁移。写入口残余闸（加速学习22
             返工2+返工3，刑部复核/终复核条件）：register/
             transition/note 三命令是唯一写入口——无业务校验的
             公开 append_event 已删除（全仓无调用方），共用落账
             助手私有化为 _write_event_locked 且落账前查
             [*存量events, 新event] 全账本残余（legacy绝对/
             非规范相对/全字段家目录绝对）任一 >0 拒绝落账并点名
             本命令迁移——手塞 legacy 账本不得绕 check 直接转正式
             或追加事件，自带残余的新事件同样拒，迁移清零后同
             操作可过。供给面 replay/
             list/skill_registry 兼容读保留（供给不断、只读不造绿）；
             推云面不挂 check：账本运行态不在上传集且 gate 硬拦
             backend/data，挂载无对象，残余由写入口+check 双闸守。
             本命令在锁内先全册 replay
             校验，再逐行只改路径的表示形式（证据指向同一已解析
             文件、自由文本只把内嵌家目录绝对路径换相对 ROOT
             形式、其余判定字段逐字不变、行数不变），落盘前以
             0600 备份原账本、原子替换后复验（残余三类清零），
             复验不过还原备份；--dry-run 只报计数不写。备份含旧
             本机路径，清理期限：刑部复核通过后 7 日内删除或移
             仓外私有目录，不得无限期留存。append-only 保护的是
             判定历史，本迁移不改任何判定字段/事件/顺序，只把
             路径编码从本机绝对改为可移植相对，备份留证可回滚。

  migrate-evidence-hashes
             证据内容哈希绑定（加速学习23）：evidence/
             review_evidence/eval_no_regression 新写入（note/
             transition）同时存对应 <field>_sha256=
             sha256:<64位小写hex>（写入时文件字节的 sha256），
             replay/check 按已存相对路径重算校验——证据被篡改/
             同名替换、账本哈希字段被改、哈希格式不合法、孤儿
             哈希（有哈希无证据）一律 fail-closed 点名行号与
             字段拒绝，供给 replay/list 同拒不造绿。存量无哈希
             旧条目 replay 兼容读（供给不断、不背书），但
             check 明标已绑定/无哈希旧条目/格式不合法/孤儿哈希
             四计数且后三任一 >0 拒绝通过，register/transition/
             note 写入口落账前同查全账本（含新事件）无哈希/
             格式坏/孤儿任一 >0 拒绝并点名本命令，不得绕 check
             继续追加；list 供给兼容读时 stderr 明标 degraded
             全部残余计数（加速学习24）。
             本命令程序迁移回填：锁内全册 replay（已有哈希
             不一致/格式坏/孤儿整批拒绝、绝不覆盖已有错哈希
             把篡改合法化），只给缺失哈希字段补值、其余判定
             字段逐键逐值不变、未改行逐字保留、行数不变，
             0600 备份+原子替换+落盘后复验（重读 replay+四
             计数清零+判定不变），不过还原备份；--dry-run 只
             报计数不写不备份；幂等（已全绑定无需迁移不新增
             备份）。备份清理期限同 BACKUP_RETENTION。哈希
             绑定只证明证据字节与落账/迁移时一致并能检出事后
             篡改，不阻止外部改文件；校验与落账之间证据被换
             的残余窗口靠下一次 replay/check 检出（迁移落盘
             后复验当场检出并还原）。

  读侧 degraded 标志（加速学习24，承学习23残余）：replay 兼容读
             存量残余（legacy绝对/非规范相对/全字段家目录残余/
             无哈希旧条目；哈希格式坏/孤儿哈希 replay 已
             fail-closed 拒绝、读侧计数恒0但保留键明标口径）
             时供给不得假绿。read_degraded(events) 只读复用
             evidence_path_counts/home_residual_count/
             evidence_hash_counts 三计数口径（不另立），返回
             {degraded, reasons, counts}：任一残余>0 即
             degraded=true 且 reasons 中文点名含计数。list
             stderr 明标 degraded 全部残余+迁移命令提示，
             stdout/JSON 不变；skill_registry 供给产物恒带
             degraded/degradedReasons/residualCounts（重放成功
             真布尔、error/unregistered 为 null 未知不假绿），
             前端据此明标降级/未知。degraded 只明标不背书，
             不改变 state/total 计数，残余清零仍走程序迁移+
             check 放行，不手改账本。返工（刑部 conditional
             两条）：前端归一处跨字段校验——degraded 与
             reasons/counts 矛盾或 counts 缺失/畸形一律归一
             null（未知警告）不假绿，口径选归一 null 不升
             true；全字段家目录残余计数递归扫字符串值与
             字典键（顶层/manifest/任意嵌套键同计），check/
             写入口闸/degraded 同口径点名，键残余迁移不改
             键名、migrate-evidence-paths 整批点名拒绝不
             落盘不备份账本不变（不假清零、不死循环），须
             另行裁定处置。

store 默认 backend/data/learning/skills.jsonl（运行态），--store 可指
隔离文件（自测/演练）。历史只追加不删除：register/transition/note 的
查（读账本+重放+校验）与写在同一文件锁临界区内完成，读全量原文行
+ 新事件行经临时文件原子替换落盘，旧行逐字保留，并发不双登记/双流转。
外部技能禁止自动安装/自动更新：本程序只登记与校验，不拉取任何内容。

退出码：0 成功；1 业务拦截（校验不过/非法流转/哈希不符等）；
2 用法错误（argparse）。
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:  # 席位归一复用 learning_loop 同一口径（seat_bindings 名册），不另立表
    from learning_loop import Reject as _LearningReject
    from learning_loop import seat_identity as _seat_identity
    from learning_loop import seats_conflict as _seats_conflict
    _SEAT_ERR = None
except Exception as _e:  # 名册/归一读不到 fail-closed，不退回字符串比较
    _LearningReject = _seat_identity = _seats_conflict = None
    _SEAT_ERR = _e
DEFAULT_STORE = ROOT / "backend" / "data" / "learning" / "skills.jsonl"
SCHEMA = "skill-lifecycle-event/v1"

STATUSES = ("候选", "试用", "正式", "观察", "归档")
STATUS_ALIASES = {"candidate": "候选", "trial": "试用", "formal": "正式",
                  "observed": "观察", "archived": "归档"}
# 合法流转：主链单步前进 + 试用退回候选 + 观察回正式 + 归档重审回候选
# + 纠正流转正式→试用（证据口径纠正，校验见 check_transition_evidence）
TRANSITIONS = {
    "候选": {"试用", "归档"},
    "试用": {"正式", "候选", "归档"},
    "正式": {"观察", "试用"},
    "观察": {"归档", "正式"},
    "归档": {"候选"},
}
REQUIRED_FIELDS = ("name", "version", "status", "owner_seat", "source",
                   "content_hash", "permissions", "dependencies",
                   "eval_pointer", "rollback_point", "last_verified")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
HASH_RE = re.compile(r"^(sha256:)?[0-9a-f]{64}$")
NAME_RE = re.compile(r"^[^\s/\\]{1,80}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
# note kind 限定枚举：只认转正式门槛定版标注，不开放自由标注造绿
NOTE_KINDS = ("promotion-threshold",)
PROMOTION_THRESHOLD_KIND = "promotion-threshold"


class Reject(Exception):
    """业务拦截：打印理由，exit 1，不落盘。"""


def norm_seat(raw, field):
    """席位按名册归一到登记 id（部门组如工部→gongbu）；杜撰席拒绝。"""
    if _seat_identity is None:
        raise Reject(f"席位归一 learning_loop 读不到（{_SEAT_ERR}），"
                     "拒绝按字符串猜席位")
    try:
        return _seat_identity(raw, field)["id"]
    except _LearningReject as e:
        raise Reject(str(e))


def seats_conflict(a_id, b_id):
    """归一后同席、或部门组与组内任一席（工部 vs gongbu-1）即冲突。"""
    if _seats_conflict is None:
        raise Reject(f"席位归一 learning_loop 读不到（{_SEAT_ERR}），"
                     "拒绝按字符串猜席位")
    try:
        return _seats_conflict(a_id, b_id)
    except _LearningReject as e:
        raise Reject(str(e))


EVIDENCE_FIELDS = ("evidence", "review_evidence", "eval_no_regression")
# 证据内容哈希绑定（加速学习23）：每证据字段配 <field>_sha256，
# 值恒 sha256:<64位小写hex>（写入时文件字节 sha256）；大写/无前缀/
# 非字符串一律格式不合法，不归一放行（归一会掩盖手改账本痕迹）
EVIDENCE_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def evidence_hash_field(field):
    return f"{field}_sha256"
# manifest 自由文本字段：新写入拒内嵌家目录绝对路径，存量走程序迁移
MANIFEST_TEXT_FIELDS = ("source", "eval_pointer", "rollback_point")
# 敏感隐藏目录段：证据解析后任一段命中即拒（任何 store 口径均拒，
# 私钥/凭据目录文件不得冒充审稿证据、账本不得引用敏感文件名）
SENSITIVE_SEGMENTS = frozenset({
    ".ssh", ".gnupg", ".aws", ".azure", ".config", ".kube", ".docker",
    ".password-store"})
# 迁移备份清理期限（程序/文档明标）：复核通过后 7 日内删或移仓外私有
BACKUP_RETENTION = "刑部复核通过后7日内删除或移仓外私有目录"


def is_production_store(store):
    """生产口径判定：store 解析后位于 ROOT 内（含默认生产账本）。

    口径只由 store 解析后位置决定、无开关参数：--store 指向 ROOT
    外是隔离演练口径，指向 ROOT 内（含符号链接/.. 穿越后落 ROOT
    内）恒生产口径；store 未知（None）按生产口径 fail-closed。
    隔离账本拷回 ROOT 内后 replay/check 按生产口径重验。
    """
    if store is None:
        return True
    p = Path(store).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    try:
        resolved = p.resolve()
    except OSError:
        return True
    return resolved == ROOT or ROOT in resolved.parents


def _temp_roots():
    roots = []
    for r in (tempfile.gettempdir(), "/tmp", "/var/tmp",
              os.environ.get("TMPDIR") or ""):
        if not r:
            continue
        try:
            rr = Path(r).resolve()
        except OSError:
            continue
        if rr not in roots:
            roots.append(rr)
    return roots


def _allowed_evidence_roots(production):
    """证据解析后允许落点：仓库父目录（仓外兄弟目录）/家目录。

    系统目录（/etc 等）不在内：相对穿越或符号链接逃逸到不合理位置
    一律拒绝。临时目录只许隔离口径（单测 store 在 ROOT 外）；生产
    口径证据落临时目录单独点名拒绝（先绿后砖、耐久性零保障）。
    """
    roots = []
    cands = [ROOT.parent, Path.home()]
    if not production:
        cands += _temp_roots()
    for r in cands:
        try:
            rr = r.resolve()
        except OSError:
            continue
        if rr not in roots:
            roots.append(rr)
    return roots


def _resolve_evidence_path(raw, field, *, stored=False, production=True):
    """解析证据路径，返回 (相对 ROOT 的规范形式, 已解析绝对 Path)。

    新写入只存规范相对形式（仓内直写、仓外 ../ 段）。stored=True
    （已存路径 replay/check）：相对形式只按 ROOT 解析，cwd 同名
    伪造文件不得劫持重放；stored=False（CLI 新输入）：相对先按
    ROOT、再退 cwd 兼容裸名输入，调用方须回显规范形式。存量
    legacy 绝对路径读时归一到同一相对形式，重复判定不因路径形式
    失效。证据不存在、URL/反斜杠、落敏感隐藏目录、生产口径落
    临时目录、解析后逃出允许落点（穿越/符号链接逃逸）一律
    Reject，fail-closed 不造绿。
    """
    s = str(raw or "").strip()
    if not s:
        raise Reject(f"{field} 为空（须为已存在证据文件路径）")
    if "://" in s or "\\" in s:
        raise Reject(f"{field} 证据路径不合法：{s}"
                     "（只认本地文件路径，URL/反斜杠拒绝）")
    p = Path(s).expanduser()
    if p.is_absolute():
        candidates = [p]
    elif stored:
        candidates = [ROOT / p]
    else:
        candidates = [ROOT / p, Path.cwd() / p]
    for c in candidates:
        if c.is_file():
            resolved = c.resolve()
            hit = SENSITIVE_SEGMENTS.intersection(resolved.parts)
            if hit:
                raise Reject(
                    f"{field} 证据落敏感隐藏目录：{s}（解析后含 "
                    f"{'/'.join(sorted(hit))} 段，私钥/凭据目录文件"
                    "不得作证据，拒绝）")
            # ROOT 内证据（仓内文件）不算临时证据：干净克隆落在
            # /tmp 等临时根下时仓内文件仍是仓库内容，拒之会使
            # 生产口径在临时克隆永不可用；仓外临时文件仍拒。
            if production and not (
                    resolved == ROOT or ROOT in resolved.parents) and any(
                    resolved == r or r in resolved.parents
                    for r in _temp_roots()):
                raise Reject(
                    f"{field} 生产证据不得落系统临时目录：{s}"
                    "（临时文件可被清、耐久性零保障，先绿后砖拒绝；"
                    "隔离 store 演练口径才许临时证据）")
            if not any(resolved == r or r in resolved.parents
                       for r in _allowed_evidence_roots(production)):
                raise Reject(
                    f"{field} 证据位置不合理：{s} 解析后逃出仓库父目录/"
                    "家目录（穿越或符号链接逃逸到系统目录等"
                    "不合理位置，拒绝冒充证据）")
            return Path(os.path.relpath(resolved, ROOT)).as_posix(), resolved
    if stored and not p.is_absolute():
        raise Reject(f"{field} 证据文件不存在：{s}"
                     "（已存相对路径只按仓库 ROOT 解析，不退 cwd；"
                     "须为已存在文件路径，口头声明/杜撰文件名拒绝）")
    raise Reject(f"{field} 证据文件不存在：{s}"
                 "（须为已存在文件路径，口头声明/杜撰文件名拒绝）")


def resolve_evidence(raw, field, *, stored=False, production=True):
    """证据须为已存在文件；一律归一为相对 ROOT 路径存账本，重放可复验。"""
    return _resolve_evidence_path(raw, field, stored=stored,
                                  production=production)[0]


def bind_evidence(raw, field, *, stored=False, production=True,
                  stored_hash=None, prefix=""):
    """解析证据并绑定内容哈希，返回 (相对ROOT规范路径, 哈希或None)。

    新写入（stored=False）：重算文件字节 sha256 返回
    sha256:<hex> 随证据一同落账。已存重放（stored=True）：
    stored_hash 缺失（None）为无哈希旧条目，返回哈希 None 由
    check 明标计数拒绝、写入口闸拒绝（replay 兼容读不背书）；
    哈希字段存在则格式须恒 sha256:<64位小写hex> 且与重算一致，
    格式坏/不一致（证据被篡改、同名替换或哈希字段被改）点名
    行号字段 fail-closed 拒绝。读文件失败同样拒绝不造绿。
    """
    canonical, resolved = _resolve_evidence_path(
        raw, f"{prefix}{field}", stored=stored, production=production)
    try:
        actual = "sha256:" + file_sha256(resolved)
    except OSError as e:
        raise Reject(f"{prefix}{field} 证据内容读不到无法验哈希："
                     f"{canonical}（{e}），fail-closed 拒绝")
    if not stored:
        return canonical, actual
    if stored_hash is None:
        return canonical, None
    if not isinstance(stored_hash, str) or \
            not EVIDENCE_HASH_RE.match(stored_hash):
        raise Reject(f"{prefix}{evidence_hash_field(field)} 证据哈希"
                     f"格式不合法：{stored_hash!r}（须 sha256:<64位"
                     "小写hex>；手改账本/格式坏拒绝，程序迁移不覆盖"
                     "坏哈希，须先查清来源）")
    if stored_hash != actual:
        raise Reject(f"{prefix}{field} 证据内容哈希不符：{canonical} "
                     f"账本存 {stored_hash}，实际 {actual}"
                     "（证据已被篡改/同名替换或哈希字段被改，"
                     "fail-closed 拒绝，不静默重算覆盖）")
    return canonical, stored_hash


def is_legacy_evidence_form(raw):
    """存量 legacy 形式：绝对路径或 ~/ 开头（新写入永不产生）。"""
    s = str(raw or "").strip()
    return s.startswith("/") or s == "~" or s.startswith("~/")


def is_noncanonical_relative(raw):
    """已存相对形式是否非规范：./ 前缀、//、. 段、非开头 .. 段、尾随 /。

    legacy 绝对/~/ 形式不算相对（返回 False，另计 legacy）；规范
    形式 ../a/b.md、a/b.md 返回 False。判定逻辑经 MiniMax-M4 小件
    产出核后集成（加速学习22返工，原始落盘见返工报告）。
    """
    s = str(raw or "").strip()
    if not s:
        return True
    if s.startswith("/") or s == "~" or s.startswith("~/"):
        return False
    seen_normal = False
    for seg in s.split("/"):
        if seg == "..":
            if seen_normal:
                return True
        elif seg in ("", "."):
            return True
        else:
            seen_normal = True
    return False


def _home_abs_re():
    home = str(Path.home())
    return re.compile(re.escape(home) +
                      r"(?=/|[\s（()）\[\]【】\"'“”‘’`，,。;；:：]|$)")


def home_abs_count(text):
    """文本中家目录绝对路径出现次数（全字段残余计数口径）。"""
    return len(_home_abs_re().findall(str(text or "")))


def contains_home_abs(text):
    return home_abs_count(text) > 0


def relativize_home_paths(text):
    """自由文本内嵌家目录绝对路径换相对 ROOT 形式，其余逐字不变。

    路径终止于空白/中英文括号/引号/逗号/句号/分号/冒号；句末英文
    句号不吞入路径。只改路径表示，不改其余文字与判定语义。
    """
    home = str(Path.home())
    pat = re.compile(
        re.escape(home) +
        r"(?=/|[\s（()）\[\]【】\"'“”‘’`，,。;；:：]|$)"
        r"(?:/[^\s（()）\[\]【】\"'“”‘’`，,。;；:：]+)?")

    def _sub(m):
        matched = m.group(0)
        trail = ""
        while matched.endswith(".") and not matched.endswith(".."):
            matched, trail = matched[:-1], "." + trail
        rel = Path(os.path.relpath(matched, ROOT)).as_posix()
        if contains_home_abs(rel):
            # ROOT 在家目录外（干净克隆/CI 临时目录）时，相对 ROOT
            # 形式会穿越回 home 段（如 ../../home/<user>/x），字面
            # 仍含家目录绝对子串、残余计数永不清零。改家目录相对
            # ~/ 形式：不含绝对路径、位置语义不变。
            return "~" + matched[len(home):] + trail
        return rel + trail

    return pat.sub(_sub, str(text))


def reject_home_abs(text, field):
    """新写入自由文本含家目录绝对路径点名拒绝（不回显本机路径）。"""
    if contains_home_abs(text):
        raise Reject(f"{field} 含家目录绝对路径（本机路径不可移植、"
                     "误入仓扫描命中）；改相对仓库 ROOT 路径或只写"
                     "文件名后重试")


def is_correction(frm, to):
    """纠正流转：正式→试用（证据口径纠正，非日常降级通道）。"""
    return frm == "正式" and to == "试用"


def check_transition_evidence(fields, owner_id, frm, to, prefix="",
                              *, stored=False, production=True):
    """转正式/归档恢复/纠正降试用证据校验（transition 与 replay 共用）。

    返回归一化证据 dict（审查席 id + 证据文件路径）；缺失/自审/假证据
    抛 Reject，prefix 用于重放时点名行号。纠正流转正式→试用另须
    reason 必填且引用审稿文件（文件名须出现在 reason 中），防无据降级
    与手改账本绕过；事件落 correction=true 明标纠正性质。stored=True
    为已存事件重放（相对证据只按 ROOT 解析、自由文本家目录绝对路径
    容忍读待 check 明标迁移）；stored=False 为 CLI 新输入（cwd 退路
    许、reason 含家目录绝对路径拒）。production 为 store 口径。
    """
    if not stored:
        reject_home_abs(fields.get("reason"), f"{prefix}reason")
    evidence = {}
    if to == "正式" or (frm == "归档" and to == "候选") or is_correction(frm, to):
        reviewer_raw = str(fields.get("reviewer") or "").strip()
        review_raw = str(fields.get("review_evidence") or "").strip()
        if not reviewer_raw or not review_raw:
            raise Reject(f"{prefix}{frm}→{to} 缺独立审证据：reviewer 与 "
                         "review_evidence 必填（手改账本无证据流转拒绝）")
        reviewer = norm_seat(reviewer_raw, f"{prefix}审查席 reviewer")
        if seats_conflict(reviewer, owner_id):
            raise Reject(f"{prefix}审查席与归属席同席（归一后 {reviewer} vs "
                         f"{owner_id}，别名同席），自审拒绝")
        evidence["reviewer"] = reviewer
        canonical, bound = bind_evidence(
            review_raw, "review_evidence", stored=stored,
            production=production,
            stored_hash=fields.get("review_evidence_sha256")
            if stored else None, prefix=prefix)
        evidence["review_evidence"] = canonical
        if bound is not None:
            evidence["review_evidence_sha256"] = bound
    if is_correction(frm, to):
        reason = str(fields.get("reason") or "").strip()
        if not reason:
            raise Reject(f"{prefix}正式→试用纠正流转缺 reason：必填且须"
                         "引用独立审稿（证据口径纠正无据降级拒绝）")
        if Path(evidence["review_evidence"]).name not in reason:
            raise Reject(f"{prefix}正式→试用纠正流转 reason 未引用审稿："
                         f"须写明 {Path(evidence['review_evidence']).name}"
                         "（引审稿纠正，空泛理由拒绝）")
        evidence["correction"] = True
    if to == "正式":
        eval_raw = str(fields.get("eval_no_regression") or "").strip()
        if not eval_raw:
            raise Reject(f"{prefix}转正式缺评测不退步证据："
                         "eval_no_regression 必填（已存在评测证据文件路径）")
        canonical, bound = bind_evidence(
            eval_raw, "eval_no_regression", stored=stored,
            production=production,
            stored_hash=fields.get("eval_no_regression_sha256")
            if stored else None, prefix=prefix)
        evidence["eval_no_regression"] = canonical
        if bound is not None:
            evidence["eval_no_regression_sha256"] = bound
    return evidence


def _threshold_missing(reason):
    """门槛 reason 数值点核查：返回缺项标签列表（空=齐全）。

    归一去空白后查关键数值点，允许 ≥/>=/至少 三种写法；只查定版
    数值与口径短语在不在，不判试用记录是否达标（定版≠达标，达标
    靠转正式审逐条人工核，校验器条数只作格式前置）。
    """
    t = re.sub(r"\s+", "", reason).casefold()

    def ge(n, unit=""):
        return any(f"{p}{n}{unit}" in t for p in ("≥", ">=", "至少"))

    checks = [
        ("≥3条真实记录", ge(3, "条") and "真实" in t),
        ("3个不同事件", "3个不同" in t and "事件" in t),
        ("证据互不相同", "证据互不相同" in t or "证据路径互不相同" in t),
        ("≥2个日期（Asia/Shanghai自然日）",
         ge(2) and "日期" in t and "asia/shanghai" in t),
        ("≥2种语义不同场景",
         ge(2) and "场景" in t and "语义不同" in t),
        ("near-miss全声明", "near-miss" in t and "全声明" in t),
        ("near-miss未处置上限0", "未处置上限0" in t),
        ("near-miss已处置上限2", "已处置上限2" in t),
        ("处置后再积≥1条无复发",
         "处置后再积" in t and ge(1, "条") and "无复发" in t),
        ("隐瞒清零重积", "隐瞒" in t and "清零重积" in t),
        ("评测全量不退步", "评测" in t and "不退步" in t),
        ("逐条人工核证据", "逐条人工核" in t),
        ("校验器条数只作格式前置不作转正式证据",
         "校验器" in t and "格式前置" in t and "不作转正式证据" in t),
    ]
    return [label for label, ok in checks if not ok]


def validate_note(fields, owner_id, prefix="", *, stored=False,
                  production=True):
    """note 事件校验（cmd_note 与 replay 共用），返回归一化 note dict。

    kind 限定枚举；reason/evidence/reviewer 必填，evidence 须已存在
    文件且 reason 引用其文件名，reviewer 归一后≠归属席（自审拒），
    promotion-threshold 的 reason 须含门槛定版全部关键数值点（缺项
    点名）。prefix 用于重放时点名行号，手改账本塞假 note 在此拒。
    stored/production 口径同 check_transition_evidence。
    """
    kind = str(fields.get("kind") or "").strip()
    if kind not in NOTE_KINDS:
        raise Reject(f"{prefix}note kind 不合法：{kind!r}"
                     f"（只认 {'/'.join(NOTE_KINDS)}）")
    reason = str(fields.get("reason") or "").strip()
    if not reason:
        raise Reject(f"{prefix}note 缺 reason：必填且须写全门槛定版要点")
    if not stored:
        reject_home_abs(reason, f"{prefix}note reason")
    reviewer_raw = str(fields.get("reviewer") or "").strip()
    if not reviewer_raw:
        raise Reject(f"{prefix}note 缺 reviewer：审查席必填"
                     "（归一后须≠归属席，自审拒绝）")
    reviewer = norm_seat(reviewer_raw, f"{prefix}note 审查席 reviewer")
    if seats_conflict(reviewer, owner_id):
        raise Reject(f"{prefix}note 审查席与归属席同席（归一后 {reviewer} vs "
                     f"{owner_id}，别名同席），自审拒绝")
    evidence, bound = bind_evidence(
        fields.get("evidence"), "evidence", stored=stored,
        production=production,
        stored_hash=fields.get("evidence_sha256") if stored else None,
        prefix=prefix)
    if Path(evidence).name not in reason:
        raise Reject(f"{prefix}note reason 未引用证据文件：须写明 "
                     f"{Path(evidence).name}（门槛定版依据可溯源，"
                     "空泛理由拒绝）")
    if kind == PROMOTION_THRESHOLD_KIND:
        missing = _threshold_missing(reason)
        if missing:
            raise Reject(f"{prefix}note reason 门槛数值点缺项："
                         f"{'、'.join(missing)}"
                         "（定版门槛须逐项写全，缺项拒绝落账本）")
    note = {"kind": kind, "reason": reason, "evidence": evidence,
            "reviewer": reviewer}
    if bound is not None:
        note["evidence_sha256"] = bound
    return note


def _note_key(note):
    return (note.get("kind"), note.get("evidence"),
            str(note.get("reason") or "").strip())


def has_promotion_threshold_note(state_entry):
    return any(n.get("kind") == PROMOTION_THRESHOLD_KIND
               for n in state_entry.get("notes", []))


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_status(raw):
    s = str(raw or "").strip()
    s = STATUS_ALIASES.get(s.casefold(), s)
    if s not in STATUSES:
        raise Reject(f"状态不合法：{raw!r}（只认 {'/'.join(STATUSES)}）")
    return s


def parse_version(raw):
    m = SEMVER_RE.match(str(raw or "").strip())
    if not m:
        raise Reject(f"版本不合法：{raw!r}（须主.次.修订，如 1.2.0）")
    return tuple(int(x) for x in m.groups())


def norm_hash(raw):
    h = str(raw or "").strip().casefold()
    if not HASH_RE.match(h):
        raise Reject(f"内容哈希不合法：{raw!r}（须 sha256 64 位十六进制）")
    return h.removeprefix("sha256:")


def validate_manifest(m, *, allow_legacy_home=False):
    """校验 manifest dict，返回归一化副本；不过抛 Reject 点名字段。

    新写入（register/check --manifest）自由文本 source/eval_pointer/
    rollback_point/last_verified 与 permissions/dependencies 含家
    目录绝对路径点名拒绝；allow_legacy_home=True 只许 replay 读存量
    （check 明标残余计数、migrate 程序迁移，不静默放行）。
    """
    if not isinstance(m, dict):
        raise Reject("manifest 必须是 JSON 对象")
    for f in REQUIRED_FIELDS:
        if f not in m:
            raise Reject(f"manifest 缺字段：{f}")
    out = dict(m)
    name = str(m["name"] or "").strip()
    if not NAME_RE.match(name):
        raise Reject(f"名称不合法：{m['name']!r}（非空、无空白与路径分隔符）")
    out["name"] = name
    parse_version(m["version"])
    out["version"] = str(m["version"]).strip()
    out["status"] = norm_status(m["status"])
    # 归属席按名册归一存 id（工部→gongbu、工部一→gongbu-1），杜撰席拒
    out["owner_seat"] = norm_seat(m["owner_seat"], "归属席 owner_seat")
    for f in ("source", "eval_pointer", "rollback_point", "last_verified"):
        v = str(m[f] or "").strip()
        if not v:
            raise Reject(f"manifest 字段为空：{f}（未建/未验证须明标，不得留空）")
        if not allow_legacy_home:
            reject_home_abs(v, f"manifest {f}")
        out[f] = v
    out["content_hash"] = norm_hash(m["content_hash"])
    for f in ("permissions", "dependencies"):
        v = m[f]
        if not isinstance(v, list) or not all(
                isinstance(x, str) and x.strip() for x in v):
            raise Reject(f"manifest 字段须为非空字符串列表：{f}")
        if not allow_legacy_home:
            for x in v:
                reject_home_abs(x, f"manifest {f}")
        out[f] = [x.strip() for x in v]
    if out["status"] == "正式" and out["rollback_point"] in ("无", "未建"):
        raise Reject("正式技能必须有回滚点（上一正式版版本与存放位置）")
    if out["last_verified"] not in ("未验证",) and not DATE_RE.match(
            out["last_verified"]):
        raise Reject("最近验证须以日期开头（YYYY-MM-DD…）或明标「未验证」")
    return out


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def reconcile_hash(manifest, content_path):
    """内容文件复算哈希与 manifest 对账，不一致点名拒绝。"""
    p = Path(content_path)
    if not p.is_file():
        raise Reject(f"内容文件不存在：{content_path}")
    actual = file_sha256(p)
    if actual != manifest["content_hash"]:
        raise Reject(f"内容哈希对账不符：{manifest['name']} manifest="
                     f"{manifest['content_hash']} 实际={actual}"
                     f"（来源可能已换内容，拒绝登记/通过）")
    return actual


# ---------------------------------------------------------------- store
@contextmanager
def store_lock(store):
    store = Path(store)
    store.parent.mkdir(parents=True, exist_ok=True)
    lock_path = store.with_name(store.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield store


def read_events(store):
    """读全部事件行（原文行 + 解析结果）；坏行点名行号拒绝，不静默跳过。"""
    store = Path(store)
    if not store.exists():
        return [], []
    lines, events = [], []
    for i, line in enumerate(store.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            raise Reject(f"store 第 {i} 行为空行，账本损坏，拒绝继续")
        try:
            ev = json.loads(line)
        except json.JSONDecodeError as e:
            raise Reject(f"store 第 {i} 行不是合法 JSON（{e}），拒绝继续")
        if not isinstance(ev, dict) or ev.get("schema") != SCHEMA:
            raise Reject(f"store 第 {i} 行 schema 不符（须 {SCHEMA}）")
        lines.append(line)
        events.append(ev)
    return lines, events


def _write_event_locked(path, lines, event, entry):
    """已持 store_lock 时追加一条事件：旧行逐字保留 + 新行原子替换。

    私有助手，只许 register/transition/note 三命令在同一锁内先查
    （read+replay+业务校验）再调，查与写同一临界区；不得释放锁后
    再 append。落账前查 [*存量events, 新event] 三类路径残余
    （返工3 封 append_event 后门：闸不只查存量，自带 legacy/
    非规范/家目录残余的新事件同样拒绝且不落盘）。
    """
    existing = [json.loads(line) for line in lines]
    reject_if_residuals([*existing, event], entry)
    lines = [*lines, json.dumps(event, ensure_ascii=False, sort_keys=True)]
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def replay(events, store=None):
    """重放事件得出当前状态 {name: {...}}；非法历史点名拒绝。

    store 决定生产/隔离口径（见 is_production_store；None 按生产
    fail-closed）。已存相对证据只按 ROOT 解析；legacy 绝对/非规范
    相对/自由文本家目录绝对路径容忍读并归一，残余由 check 明标
    拒绝、migrate 程序迁移，不在 replay 静默放行成绿。
    """
    production = is_production_store(store)
    state = {}
    for i, ev in enumerate(events, 1):
        kind, name = ev.get("event"), ev.get("name")
        # 证据哈希通用校验（加速学习23）：任一事件手塞证据/哈希
        # 字段都验——孤儿哈希（有哈希无证据）拒绝；证据带哈希则
        # 格式+内容重算一致（不因该事件类型不查此证据而漏验，
        # 如 register/非正式流转手塞 review_evidence）；无哈希
        # 旧条目兼容读，由 check/写入口明标计数拒绝不背书。
        for f in EVIDENCE_FIELDS:
            hf = evidence_hash_field(f)
            has_ev = bool(str(ev.get(f) or "").strip())
            if hf in ev and not has_ev:
                raise Reject(f"store 第 {i} 行{hf} 孤儿哈希：有哈希"
                             f"字段但无 {f} 证据（手改账本拒绝，"
                             "程序迁移不删不猜，须先查清来源）")
            if has_ev and hf in ev:
                bind_evidence(ev[f], f, stored=True,
                              production=production,
                              stored_hash=ev.get(hf),
                              prefix=f"store 第 {i} 行")
        if kind == "register":
            m = validate_manifest(ev.get("manifest") or {},
                                  allow_legacy_home=True)
            if m["name"] != name:
                raise Reject(f"store 第 {i} 行名称与 manifest 不符")
            if m["status"] not in ("候选", "试用"):
                raise Reject(f"store 第 {i} 行登记状态不合法：{name} 以"
                             f"{m['status']}入册（只许候选/试用，转正式须"
                             "transition 留独立审与评测证据）")
            prev = state.get(name)
            if prev and prev["status"] in ("正式", "观察"):
                raise Reject(f"store 第 {i} 行{prev['status']}态升版登记吞正式版："
                             f"{name} 现 {prev['version']}（{prev['status']}），"
                             f"登记 {m['version']} 拒绝；须先走正式→观察→归档"
                             "再登记新版候选，不得静默覆盖正式态")
            if prev and prev["version"] == m["version"]:
                raise Reject(f"store 第 {i} 行重复登记 {name} {m['version']}")
            if prev and parse_version(m["version"]) <= parse_version(
                    prev["version"]):
                raise Reject(f"store 第 {i} 行版本未递增：{name} "
                             f"{prev['version']} → {m['version']}")
            # notes 随技能保留（门槛定版是技能级口径，升版重登记不清空；
            # note 自带落账时版本 skill_version 可溯源）
            state[name] = {**m, "updated_at": ev.get("ts", ""),
                           "notes": list(prev.get("notes", [])) if prev else []}
        elif kind == "transition":
            cur = state.get(name)
            if cur is None:
                raise Reject(f"store 第 {i} 行流转未登记技能：{name}")
            frm, to = norm_status(ev.get("from")), norm_status(ev.get("to"))
            if cur["status"] != frm:
                raise Reject(f"store 第 {i} 行状态对不上：{name} 当前"
                             f"{cur['status']}，事件称从{frm}")
            if to not in TRANSITIONS[frm]:
                raise Reject(f"store 第 {i} 行非法流转：{name} {frm}→{to}")
            # 重放同验转正式/归档恢复/纠正降试用证据：审查席归一后≠归属席、证据
            # 文件存在、转正式须有回滚点；手改账本绕过 transition 在此拒
            check_transition_evidence(ev, cur["owner_seat"], frm, to,
                                      prefix=f"store 第 {i} 行",
                                      stored=True, production=production)
            # 祖父条款：replay 不查 promotion-threshold note——历史已正式
            # 技能（门槛落账本前转正式）无 note 不追溯拒绝；无 note 不许
            # 新转正式只焊 cmd_transition 入口，防旧账本整册误判损坏。
            if to == "正式" and cur["rollback_point"] in ("无", "未建"):
                raise Reject(f"store 第 {i} 行转正式无回滚点：{name} "
                             f"回滚点为「{cur['rollback_point']}」，拒绝")
            cur["status"] = to
            cur["updated_at"] = ev.get("ts", "")
        elif kind == "note":
            cur = state.get(name)
            if cur is None:
                raise Reject(f"store 第 {i} 行 note 未登记技能：{name}")
            # 重放同验 note：kind 枚举/数值点/证据存在/reason 引证据/
            # 审查席归一后≠归属席/同 kind+evidence+reason 重复，
            # 手改账本塞假 note 点名行号拒绝。note 不改状态/版本/哈希/
            # updated_at，只追加到 notes。
            note = validate_note(ev, cur["owner_seat"],
                                 prefix=f"store 第 {i} 行",
                                 stored=True, production=production)
            if _note_key(note) in {_note_key(n) for n in cur["notes"]}:
                raise Reject(f"store 第 {i} 行 note 重复：{name} 同 kind+"
                             "evidence+reason 已落账本，防刷拒绝")
            cur["notes"].append({**note, "ts": ev.get("ts", ""),
                                 "skill_version": ev.get("skill_version", "")})
        else:
            raise Reject(f"store 第 {i} 行未知事件类型：{kind!r}")
    return state


def evidence_hash_counts(events):
    """证据哈希绑定计数：(已绑定, 无哈希旧条目, 格式不合法, 孤儿哈希)。

    已绑定只计格式合规（内容一致由 replay 重算校验）；无哈希=
    证据非空且哈希字段缺失；格式不合法=哈希字段存在但非
    sha256:<64位小写hex>（含空/非字符串/大写/无前缀）；孤儿=
    哈希字段存在但对应证据缺失/为空。
    """
    bound = unbound = invalid = orphan = 0
    for ev in events:
        for f in EVIDENCE_FIELDS:
            hf = evidence_hash_field(f)
            has_ev = bool(str(ev.get(f) or "").strip())
            if hf in ev and not has_ev:
                orphan += 1
            elif has_ev and hf not in ev:
                unbound += 1
            elif has_ev:
                if isinstance(ev.get(hf), str) and \
                        EVIDENCE_HASH_RE.match(ev[hf]):
                    bound += 1
                else:
                    invalid += 1
    return bound, unbound, invalid, orphan


def reject_if_residuals(events, entry):
    """写入口残余闸：全账本路径/哈希残余 >0 拒绝落账，点名迁移。

    路径判定逻辑源自 DeepSeek 编码小件（opencode-go/
    deepseek-v4.1-flash，原始落盘见返工2报告），工部核后集成。
    由私有 _write_event_locked 在落账前以 [*存量events, 新event]
    调用（返工3：新事件自带残余同样拒，不只查存量；加速学习23
    扩哈希残余：无哈希旧条目/格式坏/孤儿哈希同样拒，register
    无证据亦挂闸，不得绕 check 在未绑定账本上继续追加），
    锁内同临界区。
    """
    _rel, legacy, noncanon = evidence_path_counts(events)
    home = home_residual_count(events)
    home_key = home_key_residual_count(events)
    _bound, unbound, invalid, orphan = evidence_hash_counts(events)
    parts, cmds = [], []
    if legacy > 0 or noncanon > 0 or home > 0:
        parts.append(f"账本路径残余未清：legacy绝对{legacy}条、"
                     f"非规范相对{noncanon}条、全字段家目录绝对"
                     f"{home}处（含本机路径、不可移植）"
                     + (f"；其中字典键残余{home_key}处迁移不改"
                        "键名、整批点名拒绝，须另行裁定处置"
                        if home_key else ""))
        cmds.append("migrate-evidence-paths")
    if unbound > 0 or invalid > 0 or orphan > 0:
        parts.append(f"账本证据哈希残余未清：无哈希旧条目{unbound}条、"
                     f"哈希格式不合法{invalid}条、孤儿哈希{orphan}条"
                     "（未绑定证据可被篡改/替换不自知）")
        cmds.append("migrate-evidence-hashes")
    if parts:
        raise Reject("；".join(parts) + f"，拒绝{entry}落账；先跑 "
                     + "、".join(cmds) + " 程序迁移（0600备份+逐行"
                     "校验）清零后再重试，不手改账本")
    return None


# ---------------------------------------------------------------- commands
def load_manifest_file(path):
    p = Path(path)
    if not p.is_file():
        raise Reject(f"manifest 文件不存在：{path}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise Reject(f"manifest 不是合法 JSON：{e}")
    return validate_manifest(raw)


def cmd_register(args):
    m = load_manifest_file(args.manifest)
    if m["status"] not in ("候选", "试用"):
        raise Reject(f"登记只许以候选/试用入册（当前{m['status']}）；"
                     "转正式须走 transition 留独立审与评测证据")
    if args.content:
        reconcile_hash(m, args.content)
    # 查与写同一锁临界区：校验通过才在锁内落盘，并发不双登记
    with store_lock(args.store) as path:
        lines, events = read_events(path)
        state = replay(events, store=args.store)
        prev = state.get(m["name"])
        if prev and prev["status"] in ("正式", "观察"):
            raise Reject(f"{prev['status']}态升版登记拒绝：{m['name']} 现 "
                         f"{prev['version']}（{prev['status']}），新登记 "
                         f"{m['version']}（{m['status']}）会吞掉正式版；"
                         "须先走正式→观察→归档再登记新版候选")
        if prev and prev["version"] == m["version"]:
            raise Reject(f"已登记同名同版：{m['name']} {m['version']}，拒绝重复")
        if prev and parse_version(m["version"]) <= parse_version(prev["version"]):
            raise Reject(f"版本未递增：{m['name']} 现 {prev['version']}，"
                         f"新登记 {m['version']}（升版须升版本号）")
        _write_event_locked(path, lines,
                           {"schema": SCHEMA, "event": "register",
                            "ts": now_iso(), "name": m["name"],
                            "manifest": m}, "register")
    print(f"已登记 {m['name']} {m['version']}（{m['status']}，"
          f"归属 {m['owner_seat']}）→ {args.store}")
    return 0


def cmd_transition(args):
    to = norm_status(args.to)
    # 查与写同一锁临界区：读账本+重放+流转/证据校验+落盘不释放锁，
    # 并发双流转只有一个能按当时状态通过，另一个在锁内重读后被拒
    with store_lock(args.store) as path:
        lines, events = read_events(path)
        state = replay(events, store=args.store)
        cur = state.get(args.name)
        if cur is None:
            raise Reject(f"未登记技能：{args.name}（先 register）")
        frm = cur["status"]
        if to not in TRANSITIONS[frm]:
            raise Reject(f"非法流转：{args.name} {frm}→{to}"
                         f"（{frm} 只许 → {'/'.join(sorted(TRANSITIONS[frm]))}）")
        evidence = check_transition_evidence(
            {"reviewer": args.reviewer,
             "review_evidence": args.review_evidence,
             "eval_no_regression": args.eval_no_regression,
             "reason": args.reason},
            cur["owner_seat"], frm, to,
            production=is_production_store(args.store))
        if to == "正式" and cur["rollback_point"] in ("无", "未建"):
            raise Reject("转正式前须先有回滚点：当前 manifest 回滚点为"
                         f"「{cur['rollback_point']}」，升版登记补齐后再转")
        # 转正式前置（加速学习21）：无 promotion-threshold note 不许转
        # 正式——门槛定版须先落账本再谈达标。祖父条款：只焊本入口的
        # 新转正式，replay 不追溯历史已正式无 note（见 replay 注释）。
        # 顺序在证据/自审校验之后，既有拦截口径不被本前置吞掉。
        if to == "正式" and not has_promotion_threshold_note(cur):
            raise Reject(f"转正式缺门槛 note：{args.name} 无 "
                         "promotion-threshold note（转正式门槛定版须先"
                         "落账本：note --kind promotion-threshold 写全"
                         "门槛数值点+证据+他席审查；定版≠达标，落 note "
                         "不证明试用记录已积累），拒绝转正式")
        _write_event_locked(path, lines,
                           {"schema": SCHEMA, "event": "transition",
                            "ts": now_iso(), "name": args.name,
                            "from": frm, "to": to, **evidence,
                            "reason": (args.reason or "").strip()}, "transition")
    echo = "".join(f"，{f}={evidence[f]}" for f in EVIDENCE_FIELDS
                   if f in evidence)
    echo += "".join(f"，{evidence_hash_field(f)}="
                    f"{evidence[evidence_hash_field(f)]}"
                    for f in EVIDENCE_FIELDS
                    if evidence_hash_field(f) in evidence)
    print(f"已流转 {args.name}：{frm} → {to}{echo}")
    return 0


def cmd_note(args):
    # 查与写同一锁临界区：读账本+重放+note 校验+落盘不释放锁，
    # 并发同 note 只有一个能通过，另一个在锁内重读后按重复拒绝
    with store_lock(args.store) as path:
        lines, events = read_events(path)
        state = replay(events, store=args.store)
        cur = state.get(args.name)
        if cur is None:
            raise Reject(f"未登记技能：{args.name}（note 只许给已登记技能，"
                         "先 register）")
        note = validate_note(
            {"kind": args.kind, "reason": args.reason,
             "evidence": args.evidence, "reviewer": args.reviewer},
            cur["owner_seat"],
            production=is_production_store(args.store))
        if _note_key(note) in {_note_key(n) for n in cur["notes"]}:
            raise Reject(f"note 重复：{args.name} 同 kind+evidence+reason "
                         "已落账本，防刷拒绝（门槛已落，不重复追加）")
        _write_event_locked(path, lines,
                           {"schema": SCHEMA, "event": "note",
                            "ts": now_iso(), "name": args.name,
                            "skill_version": cur["version"], **note}, "note")
    print(f"已落 note {args.name} {cur['version']}（{cur['status']}，"
          f"kind={note['kind']}，审查 {note['reviewer']}，"
          f"evidence={note['evidence']}，"
          f"evidence_sha256={note.get('evidence_sha256', '')}，"
          "状态/版本/技能哈希不变）")
    return 0


def _threshold_mark(s):
    n = sum(1 for x in s.get("notes", [])
            if x.get("kind") == PROMOTION_THRESHOLD_KIND)
    return f"门槛note={'有' if n else '无'}({n}条)"


def cmd_check(args):
    if args.manifest:
        m = load_manifest_file(args.manifest)
        if args.content:
            reconcile_hash(m, args.content)
            print(f"manifest 校验通过且哈希对账一致：{m['name']} "
                  f"{m['version']}（{m['status']}）")
        else:
            print(f"manifest 校验通过：{m['name']} {m['version']}"
                  f"（{m['status']}，未做内容哈希对账）")
        return 0
    _, events = read_events(args.store)
    state = replay(events, store=args.store)
    if args.name and args.name not in state:
        raise Reject(f"未登记技能：{args.name}")
    names = [args.name] if args.name else sorted(state)
    for n in names:
        s = state[n]
        print(f"{n} {s['version']} {s['status']} 归属={s['owner_seat']} "
              f"哈希={s['content_hash'][:12]}… 更新={s['updated_at']} "
              f"{_threshold_mark(s)}")
    rel_n, legacy_n, noncanon_n = evidence_path_counts(events)
    home_n = home_residual_count(events)
    home_key_n = home_key_residual_count(events)
    print(f"evidence路径：相对{rel_n}条，legacy绝对{legacy_n}条，"
          f"非规范相对{noncanon_n}条；全字段家目录绝对残余{home_n}处"
          + (f"（含字典键{home_key_n}处）" if home_key_n else ""))
    bound_n, unbound_n, invalid_n, orphan_n = \
        evidence_hash_counts(events)
    print(f"evidence哈希：已绑定{bound_n}条，无哈希旧条目{unbound_n}条，"
          f"哈希格式不合法{invalid_n}条，孤儿哈希{orphan_n}条")
    if legacy_n or noncanon_n or home_n or unbound_n or invalid_n \
            or orphan_n:
        # replay 兼容读存量并归一，但 check 不放行残余：明标计数
        # 并拒绝，须走程序迁移，不手改账本；无哈希旧条目迁移前
        # 不得误报造绿（已绑定计数只计真绑定）。
        parts, cmds = [], []
        if legacy_n or noncanon_n or home_n:
            parts.append(f"账本路径残余未清：legacy绝对{legacy_n}条、"
                         f"非规范相对{noncanon_n}条、全字段家目录"
                         f"绝对{home_n}处（含本机路径、不可移植）"
                         + (f"；其中字典键残余{home_key_n}处迁移不改"
                            "键名、整批点名拒绝，须另行裁定处置"
                            if home_key_n else ""))
            cmds.append("migrate-evidence-paths")
        if unbound_n or invalid_n or orphan_n:
            parts.append(f"账本证据哈希残余未清：无哈希旧条目"
                         f"{unbound_n}条、哈希格式不合法{invalid_n}条、"
                         f"孤儿哈希{orphan_n}条（未绑定证据可被篡改/"
                         "替换不自知，迁移不覆盖坏哈希）")
            cmds.append("migrate-evidence-hashes")
        raise Reject("；".join(parts) + "；跑 " + "、".join(cmds)
                     + " 程序迁移（0600备份+逐行校验）后再 check，"
                     "不手改账本")
    print(f"store 校验通过：{len(events)} 条事件，{len(state)} 项技能，"
          "流转与版本重放无误")
    return 0


def cmd_list(args):
    _, events = read_events(args.store)
    state = replay(events, store=args.store)
    deg = read_degraded(events)
    if deg["degraded"]:
        # 供给兼容读不断，但明标 degraded 全部残余不背书（stderr
        # 不污染 stdout/JSON 供给面）；check/写入口对残余拒绝。
        counts = deg["counts"]
        cmds = []
        if counts["legacy"] or counts["noncanonical"] \
                or counts["homeResidual"]:
            cmds.append("migrate-evidence-paths")
        if counts["unbound"] or counts["invalid"] or counts["orphan"]:
            cmds.append("migrate-evidence-hashes")
        key_note = ("；字典键残余迁移不改键名、整批点名拒绝，"
                    "须另行裁定处置" if home_key_residual_count(events)
                    else "")
        print("明标 degraded（降级兼容读、不背书）：账本残余 "
              + "、".join(deg["reasons"])
              + "；跑 " + "、".join(cmds)
              + " 程序迁移清零后 check 才放行" + key_note,
              file=sys.stderr)
    if args.json:
        out = []
        for n in sorted(state):
            s = dict(state[n])
            cnt = sum(1 for x in s.get("notes", [])
                      if x.get("kind") == PROMOTION_THRESHOLD_KIND)
            s["promotion_threshold_note"] = bool(cnt)
            s["promotion_threshold_notes"] = cnt
            out.append(s)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    if not state:
        print("（暂无登记技能）")
        return 0
    for n in sorted(state):
        s = state[n]
        print(f"{n}\t{s['version']}\t{s['status']}\t{s['owner_seat']}\t"
              f"{s['source']}\t{_threshold_mark(s)}")
    return 0


def evidence_path_counts(events):
    """证据路径形式计数：(规范相对, legacy绝对, 非规范相对)。"""
    rel_n = legacy_n = noncanon_n = 0
    for ev in events:
        for f in EVIDENCE_FIELDS:
            if f in ev and str(ev.get(f) or "").strip():
                if is_legacy_evidence_form(ev[f]):
                    legacy_n += 1
                elif is_noncanonical_relative(ev[f]):
                    noncanon_n += 1
                else:
                    rel_n += 1
    return rel_n, legacy_n, noncanon_n


def home_residual_count(events):
    """全字段家目录绝对路径残余处数（递归扫字符串值与字典键）。

    加速学习24返工（刑部条件2）：家目录路径藏字典键（顶层/
    manifest/任意嵌套键）同样计残余，与 check/写入口闸/
    read_degraded 同一口径不分叉；键与值各计各的出现次数。
    """
    def walk(o):
        if isinstance(o, dict):
            return sum((home_abs_count(k) if isinstance(k, str) else 0)
                       + walk(v) for k, v in o.items())
        if isinstance(o, list):
            return sum(walk(v) for v in o)
        if isinstance(o, str):
            return home_abs_count(o)
        return 0
    return sum(walk(ev) for ev in events)


def home_key_residual_count(events):
    """家目录绝对路径藏字典键的残余处数（home_residual 子集）。

    只为点名：键残余迁移不改键名（改键名风险大、判定字段
    语义不明），migrate-evidence-paths 整批点名拒绝不落盘，
    check/写闸/degraded 同步点名，不假清零、不死循环。
    """
    def walk(o):
        if isinstance(o, dict):
            return sum((home_abs_count(k) if isinstance(k, str) else 0)
                       + walk(v) for k, v in o.items())
        if isinstance(o, list):
            return sum(walk(v) for v in o)
        return 0
    return sum(walk(ev) for ev in events)


def read_degraded(events):
    """读侧 degraded 标志（加速学习24）：只读汇总账本残余，不抛错。

    复用 evidence_path_counts/home_residual_count/
    evidence_hash_counts 既有计数口径，不另立判定。返回
    {degraded: bool, reasons: [中文点名含计数，仅残余>0项],
     counts: {legacy, noncanonical, homeResidual, unbound,
              invalid, orphan}}；degraded = 任一残余>0。
    注：哈希格式坏（invalid）/孤儿哈希（orphan）在 replay 已
    fail-closed 拒绝，重放成功后读侧恒为 0，保留键使供给面
    口径完整、直核可验；兼容读残余为 legacy/非规范/家目录/
    无哈希四类。各计数按不同维度统计、非互斥（如家目录绝对
    证据同时计 legacy 与 homeResidual、无哈希与路径残余亦可
    同条并存），reasons 并列点名不得相加当残余总数。events
    须为 read_events 产出的事件 dict 列表（调用方契约，与既有
    三计数函数同假设），本 helper 不另校验形状。degraded 只
    明标降级不背书，不改变任何计数。
    """
    _rel, legacy, noncanonical = evidence_path_counts(events)
    home = home_residual_count(events)
    home_key = home_key_residual_count(events)
    _bound, unbound, invalid, orphan = evidence_hash_counts(events)
    counts = {"legacy": legacy, "noncanonical": noncanonical,
              "homeResidual": home, "unbound": unbound,
              "invalid": invalid, "orphan": orphan}
    home_label = f"全字段家目录绝对残余{home}处" + (
        f"（含字典键{home_key}处，迁移不改键名、点名拒绝）"
        if home_key else "")
    labels = [("legacy", f"legacy绝对证据{legacy}条"),
              ("noncanonical", f"非规范相对证据{noncanonical}条"),
              ("homeResidual", home_label),
              ("unbound", f"无哈希旧条目{unbound}条"),
              ("invalid", f"哈希格式不合法{invalid}条"),
              ("orphan", f"孤儿哈希{orphan}条")]
    reasons = [text for key, text in labels if counts[key] > 0]
    return {"degraded": bool(reasons), "reasons": reasons,
            "counts": counts}


def cmd_migrate_evidence_paths(args):
    """存量路径相对化迁移：0600备份+逐行校验+判定不变+复验还原。

    只改路径表示形式：证据字段（legacy绝对/非规范相对→相对 ROOT
    规范形式、指向同一已解析文件）与自由文本（manifest source/
    eval_pointer/rollback_point、note/transition reason 内嵌家目录
    绝对路径→相对 ROOT 形式、其余文字逐字不变）；事件数/顺序/其余
    判定字段逐字不变。任一证据不存在/逃逸/落敏感或生产临时目录/
    逐行校验不符/迁移后仍有家目录残余，整批拒绝不落盘。备份以
    0600 创建，清理期限见 BACKUP_RETENTION。家目录路径藏字典键
    （加速学习24返工）：改键名风险大、键语义不明，本命令不改
    键名、不假清零，整批点名拒绝（不落盘、不备份、账本不变，
    含 --dry-run），check/写闸/degraded 同步点名，须另行裁定
    处置，不手改账本绕过。
    """
    production = is_production_store(args.store)
    with store_lock(args.store) as path:
        lines, events = read_events(path)
        if not events:
            print("账本为空，无路径可迁移")
            return 0
        replay(events, store=args.store)  # 全册校验，不过不迁移
        home_key_n = home_key_residual_count(events)
        if home_key_n:
            raise Reject(
                f"家目录绝对路径藏字典键残余{home_key_n}处（全字段"
                f"家目录残余{home_residual_count(events)}处）：迁移"
                "不改键名（改键名风险大、判定语义不明），整批点名"
                "拒绝迁移，不落盘、不备份、账本不变，不假清零；"
                "check/写入口/degraded 同步点名拒绝/明标，须另行"
                "裁定处置，不手改账本")
        new_lines, changed_fields, changed_lines = [], 0, 0
        for i, (line, ev) in enumerate(zip(lines, events), 1):
            new_ev = dict(ev)
            for f in EVIDENCE_FIELDS:
                if f not in ev or not str(ev.get(f) or "").strip():
                    continue
                canonical, resolved = _resolve_evidence_path(
                    ev[f], f"store 第 {i} 行{f}",
                    stored=True, production=production)
                # 逐行校验：规范形式按 ROOT 基准须指回同一已解析文件
                if (ROOT / canonical).resolve() != resolved:
                    raise Reject(f"store 第 {i} 行{f} 相对化后指向变化，"
                                 "整批拒绝迁移不落盘")
                if canonical != ev[f]:
                    new_ev[f] = canonical
                    changed_fields += 1
            # 自由文本内嵌家目录绝对路径相对化（只换路径表示）
            if isinstance(ev.get("manifest"), dict):
                man = dict(ev["manifest"])
                man_changed = False
                for f in MANIFEST_TEXT_FIELDS:
                    v = man.get(f)
                    if isinstance(v, str) and contains_home_abs(v):
                        nv = relativize_home_paths(v)
                        if contains_home_abs(nv):
                            raise Reject(
                                f"store 第 {i} 行 manifest.{f} 相对化后"
                                "仍含家目录绝对路径，整批拒绝迁移")
                        man[f] = nv
                        man_changed = True
                        changed_fields += 1
                if man_changed:
                    new_ev["manifest"] = man
            reason = ev.get("reason")
            if isinstance(reason, str) and contains_home_abs(reason):
                nv = relativize_home_paths(reason)
                if contains_home_abs(nv):
                    raise Reject(f"store 第 {i} 行 reason 相对化后仍含"
                                 "家目录绝对路径，整批拒绝迁移")
                new_ev["reason"] = nv
                changed_fields += 1
            # 判定字段不变校验：除证据路径/自由文本路径表示外逐键逐值
            for k, v in ev.items():
                if k in EVIDENCE_FIELDS or k == "reason":
                    continue
                if k == "manifest" and isinstance(v, dict):
                    for mk, mv in v.items():
                        if mk not in MANIFEST_TEXT_FIELDS and \
                                new_ev["manifest"].get(mk) != mv:
                            raise Reject(
                                f"store 第 {i} 行 manifest 判定字段 {mk} "
                                "被改动，整批拒绝迁移不落盘")
                    continue
                if new_ev.get(k) != v:
                    raise Reject(f"store 第 {i} 行判定字段 {k} 被改动，"
                                 "整批拒绝迁移不落盘")
            if set(new_ev) != set(ev):
                raise Reject(f"store 第 {i} 行字段集变化，整批拒绝迁移")
            if new_ev != ev:
                changed_lines += 1
                new_lines.append(json.dumps(new_ev, ensure_ascii=False,
                                            sort_keys=True))
            else:
                new_lines.append(line)  # 未改行逐字保留
        rel_n, legacy_n, noncanon_n = evidence_path_counts(events)
        home_n = home_residual_count(events)
        if home_residual_count([json.loads(x) for x in new_lines]):
            raise Reject("迁移后仍有家目录绝对路径残余（非自由文本字段"
                         "内嵌，程序不猜改），整批拒绝迁移不落盘")
        _b, unbound_n, _i, _o = evidence_hash_counts(events)
        hash_note = ""
        if unbound_n:
            hash_note = (f"；明标无哈希旧条目{unbound_n}条仍未绑定，"
                         "另跑 migrate-evidence-hashes 回填后 check "
                         "才放行")
        if not changed_fields:
            print(f"路径已全为规范相对形式（相对{rel_n}条，legacy绝对"
                  f"{legacy_n}条，非规范相对{noncanon_n}条，家目录"
                  f"残余{home_n}处），无需迁移，未写账本{hash_note}")
            return 0
        if args.dry_run:
            print(f"dry-run：将相对化 {changed_fields} 个路径字段"
                  f"（{changed_lines} 行，legacy绝对{legacy_n}条，"
                  f"非规范相对{noncanon_n}条，家目录残余{home_n}处），"
                  f"未写账本、未备份{hash_note}")
            return 0
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        n = 1
        while backup.exists():
            n += 1
            backup = path.with_name(f"{path.name}.bak-{stamp}-{n}")
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o600)  # umask 再宽也不放宽备份
            fh.write("\n".join(lines) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(new_lines) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        # 落盘后复验：重读+replay+三类残余清零，不过还原备份原行
        try:
            _, after = read_events(path)
            replay(after, store=args.store)
            _r, leg2, non2 = evidence_path_counts(after)
            if len(after) != len(events) or leg2 or non2 or \
                    home_residual_count(after):
                raise Reject("迁移后复验不符（行数变化或路径残余未清零）")
        except BaseException:
            fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                       prefix=path.name + ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            raise
    print(f"已相对化 {changed_fields} 个路径字段（{changed_lines} 行，"
          f"共 {len(events)} 行行数不变，判定字段不变）；"
          f"原账本备份 {backup.name}（0600，同目录运行态不入仓，"
          f"清理期限：{BACKUP_RETENTION}）{hash_note}")
    return 0

def _atomic_replace_lines(path, lines):
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def cmd_migrate_evidence_hashes(args):
    """存量证据哈希回填迁移：0600备份+判定不变+复验还原+幂等。

    只给缺失的 <field>_sha256 补写入时字节 sha256；已有哈希由
    锁内全册 replay 先验格式+内容一致，不一致/格式坏/孤儿整批
    拒绝不落盘、绝不覆盖已有错哈希。判定字段逐键逐值不变
    （新增哈希字段是唯一允许的键增量）、未改行逐字保留、行数
    不变。路径残余不在本命令处置范围（明标计数，另跑
    migrate-evidence-paths）。--dry-run 只报计数不写不备份。
    """
    production = is_production_store(args.store)
    with store_lock(args.store) as path:
        lines, events = read_events(path)
        if not events:
            print("账本为空，无证据哈希可回填")
            return 0
        replay(events, store=args.store)  # 已有哈希先验，不过不迁移
        bound_n, unbound_n, invalid_n, orphan_n = \
            evidence_hash_counts(events)
        if invalid_n or orphan_n:  # replay 已拒，此为双保险明标
            raise Reject(f"账本证据哈希残余未清：哈希格式不合法"
                         f"{invalid_n}条、孤儿哈希{orphan_n}条，整批"
                         "拒绝迁移不覆盖坏哈希，须先查清来源")
        new_lines, added, changed_lines = [], 0, 0
        for i, (line, ev) in enumerate(zip(lines, events), 1):
            new_ev = dict(ev)
            for f in EVIDENCE_FIELDS:
                if not str(ev.get(f) or "").strip():
                    continue
                hf = evidence_hash_field(f)
                canonical, resolved = _resolve_evidence_path(
                    ev[f], f"store 第 {i} 行{f}",
                    stored=True, production=production)
                try:
                    actual = "sha256:" + file_sha256(resolved)
                except OSError as e:
                    raise Reject(f"store 第 {i} 行{f} 证据内容读不到"
                                 f"无法回填哈希：{canonical}（{e}），"
                                 "整批拒绝迁移不落盘")
                if hf in ev:
                    if ev[hf] != actual:  # replay 已验，双保险不覆盖
                        raise Reject(f"store 第 {i} 行{f} 已有哈希与"
                                     "证据内容不符，整批拒绝迁移、"
                                     "不覆盖已有错哈希")
                else:
                    new_ev[hf] = actual
                    added += 1
            # 判定字段不变：旧键逐值不变，键增量只许哈希字段
            for k, v in ev.items():
                if new_ev.get(k) != v:
                    raise Reject(f"store 第 {i} 行判定字段 {k} 被改动，"
                                 "整批拒绝迁移不落盘")
            extra = set(new_ev) - set(ev)
            if not extra <= {evidence_hash_field(f)
                             for f in EVIDENCE_FIELDS}:
                raise Reject(f"store 第 {i} 行新增非哈希字段 "
                             f"{sorted(extra)}，整批拒绝迁移")
            if new_ev != ev:
                changed_lines += 1
                new_lines.append(json.dumps(new_ev, ensure_ascii=False,
                                            sort_keys=True))
            else:
                new_lines.append(line)  # 未改行逐字保留
        if added != unbound_n:
            raise Reject(f"回填计数不符：无哈希旧条目{unbound_n}条、"
                         f"拟补{added}条，整批拒绝迁移不落盘")
        _rel, legacy_n, noncanon_n = evidence_path_counts(events)
        home_n = home_residual_count(events)
        home_key_n = home_key_residual_count(events)
        path_note = ""
        if legacy_n or noncanon_n or home_n:
            path_note = (f"；明标路径残余仍在（legacy绝对{legacy_n}条、"
                         f"非规范相对{noncanon_n}条、家目录残余"
                         f"{home_n}处"
                         + (f"，含字典键{home_key_n}处迁移点名拒绝、"
                            "须另行裁定处置" if home_key_n else "")
                         + "），另跑 migrate-evidence-paths "
                         "后 check 才放行")
        if not added:
            print(f"证据哈希已全绑定（已绑定{bound_n}条，无哈希旧"
                  f"条目0条），无需迁移，未写账本{path_note}")
            return 0
        if args.dry_run:
            print(f"dry-run：将回填 {added} 个证据哈希字段"
                  f"（{changed_lines} 行，已绑定{bound_n}条，"
                  f"无哈希旧条目{unbound_n}条），未写账本、"
                  f"未备份{path_note}")
            return 0
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        n = 1
        while backup.exists():
            n += 1
            backup = path.with_name(f"{path.name}.bak-{stamp}-{n}")
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write("\n".join(lines) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        _atomic_replace_lines(path, new_lines)
        # 落盘后复验：重读+replay（哈希重算）+计数清零+判定不变，
        # 不过还原备份原行（证据在迁移窗口被换亦在此检出还原）
        try:
            _, after = read_events(path)
            replay(after, store=args.store)
            b2, u2, i2, o2 = evidence_hash_counts(after)
            if len(after) != len(events) or u2 or i2 or o2 or \
                    b2 != bound_n + added:
                raise Reject("迁移后复验不符（行数变化或哈希残余未清零）")
            for old, new in zip(events, after):
                for k, v in old.items():
                    if new.get(k) != v:
                        raise Reject(f"迁移后判定字段 {k} 被改动")
        except BaseException:
            _atomic_replace_lines(path, lines)
            raise
    print(f"已回填 {added} 个证据哈希字段（{changed_lines} 行，"
          f"共 {len(events)} 行行数不变，判定字段不变，"
          f"已绑定{bound_n}→{bound_n + added}条）；"
          f"原账本备份 {backup.name}（0600，同目录运行态不入仓，"
          f"清理期限：{BACKUP_RETENTION}）{path_note}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="技能生命周期与 manifest 校验（9.5）")
    ap.add_argument("--store", default=str(DEFAULT_STORE),
                    help=f"技能账本 jsonl（默认 {DEFAULT_STORE}）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("register", help="登记 manifest（候选/试用入册）")
    p.add_argument("--manifest", required=True, help="manifest JSON 文件")
    p.add_argument("--content", help="内容文件，复算 sha256 与 manifest 对账")
    p.set_defaults(fn=cmd_register)
    p = sub.add_parser("transition", help="状态流转")
    p.add_argument("--name", required=True)
    p.add_argument("--to", required=True, help="目标状态 候选/试用/正式/观察/归档")
    p.add_argument("--reviewer",
                   help="独立审查席（名册归一，转正式/归档恢复/正式→试用纠正必填）")
    p.add_argument("--review-evidence", help="独立审证据文件路径（须已存在）")
    p.add_argument("--eval-no-regression",
                   help="评测不退步证据文件路径（须已存在，转正式必填）")
    p.add_argument("--reason", default="",
                   help="流转理由（正式→试用纠正必填且须引用审稿文件名）")
    p.set_defaults(fn=cmd_transition)
    p = sub.add_parser("note", help="给已登记技能落标注（门槛定版，不改状态）")
    p.add_argument("--name", required=True)
    p.add_argument("--kind", help="note 类型（只认 promotion-threshold，必填）")
    p.add_argument("--reason", default="",
                   help="标注理由（必填，须含门槛关键数值点并引用证据文件名）")
    p.add_argument("--evidence", help="证据文件路径（须已存在，必填）")
    p.add_argument("--reviewer",
                   help="审查席（名册归一，必填且归一后≠归属席）")
    p.set_defaults(fn=cmd_note)
    p = sub.add_parser("check", help="校验 manifest 或整册 store")
    p.add_argument("--manifest", help="校验单个 manifest 文件")
    p.add_argument("--content", help="内容文件哈希对账（与 --manifest 同用）")
    p.add_argument("--name", help="只查某项技能（查 store 时）")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("list", help="列当前技能状态")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("migrate-evidence-paths",
                       help="存量证据路径相对化迁移（备份+逐行校验）")
    p.add_argument("--dry-run", action="store_true",
                   help="只报将相对化的计数，不写账本不备份")
    p.set_defaults(fn=cmd_migrate_evidence_paths)
    p = sub.add_parser("migrate-evidence-hashes",
                       help="存量证据内容哈希回填迁移（备份+逐行校验）")
    p.add_argument("--dry-run", action="store_true",
                   help="只报将回填的计数，不写账本不备份")
    p.set_defaults(fn=cmd_migrate_evidence_hashes)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Reject as e:
        print(f"拦截：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
