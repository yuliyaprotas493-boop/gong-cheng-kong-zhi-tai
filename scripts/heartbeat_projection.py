#!/usr/bin/env python3
"""heartbeat_projection.py — snapshot_loop 心跳脱敏白名单投影 (加速学习27).

病点: backend/data/snapshot-loop-live.json 是本机运行态心跳, 含 pid、
各 *Outs 的本机绝对路径、snapshot/published 路径、botQuotaTruthRefresh
指纹等, 严禁原样发布到 public/dist 同源根。本脚本只读心跳, 按白名单
投影出 backend/data/snapshot-loop-public.json (schema
snapshot-loop-public/v1), 再由 publish_web.py 唯一写者同源双发
public 与已存在的 dist (snapshot_loop 心跳写完后的 2g 步调用)。

白名单 (其余一律不透传, 含 pid/*Outs/snapshot/published/
botQuotaTruthRefresh/指纹/tasksByMappedStatus/lastError):
  generatedAt(投影时刻)/state/reasons、
  lastCycleAt/lastOkAt/lastGeneratedAt/cycles/consecutiveFailures/
  intervalSec/stale、healthAgeSec/healthError、
  botQuotaAgeSec/botQuotaStale/botQuotaError、
  skillRegistryGeneratedAt/AgeSec/State/ByStatus/EventCount/Degraded/
  DegradedReasons/ResidualCounts/Error、
  tasksGeneratedAt/AgeSec/State/Total/ByStatus/Error、
  advisoryGeneratedAt/AgeSec/State/Error、
  contextGeneratedAt/AgeSec/Error、
  degradedCounts{total,byType} (键不含路径才进 byType, 否则只计总数)、
  readFailedProviders (同目录 live-producers-loop.json 唯一 quota 步
  providerStatus 中 read_failed 键派生, 与步上同名字段/degraded 对账;
  第二源须 schema 相符且 at 年龄 ≤180s、generatedAt.quota 年龄
  ≤120s (缺失/未来/不可解析/过期一律未知, 非空旧名单亦不冒充
  现状); providerStatus 空表=无信息未知、状态值只认
  ok/pending_registration/read_failed 白名单其余整字段未知;
  第二源缺失/坏/无或多 quota 步/字段缺失/名形不合/对账不一致一律
  null + 明标未知不按无失败算, 空数组才是已知无失败; 不透传
  err/providers/providerStatus 原始文本)。

脱敏: 所有字符串过 sanitize()——剥 /home/<user> 与仓根及常见绝对
路径 (含 /workspace/run/bin 等根、UNC 与混合起头三段形、~user、
正反/混合分隔根路径与 tilde 路径、根名大小写不敏感、点/连字符
前置 home 形、双斜杠根名反斜杠尾段形、上跳相对路径、引号内/
含空格路径整段)、
Authorization/Cookie 整段值剥除、URL 内嵌凭据 (含协议相对
//user@host 仅用户名形, //host/path 与 //host/@user 照显) 与 JWT
裸串打码、疑似 token/secret/password/bearer 等键值打码、相对路径
含 secret/key/token/credential 等独立段 (./secret/key、
workspace/secret/key; 普通相对文件名照显)、AKIA/ASIA 形 AWS key、
URL 编码一至二层解码后命中上述形态者打码、长十六进制串打码、
控制字符去除、截断 <=200。加速学习35: 字母转义键名/scheme
(tok\u0065n= 类, 锚定词表不全量解码)、bearer 等无分隔引号
粘连、全角斜杠/全角根名路径双端同口径 (正常全角文本照显)。
加速学习36: 其他分隔符粘连 (|/@/^/&/#/%/+/*/!/?/;/,/$/~ 与
全角/转义形)、其余 Unicode 括号对、空括号/空引号对后粘连、
新头名/键名 (www-authenticate/jwt/signature/hmac/passphrase/
database-url/connection-string) 双端同口径, 各值门不变。返工
(刑部conditional 64形): 分隔/空对双侧空格、嵌套空对、空对内
夹杂、注释括号/引号后粘连、新键 camel/复数/段组合 (复数与
头 camel 走值门键 signatures=enabled/wwwAuthenticate=Bearer
照显)、其余分隔符/零宽/Unicode括号同批扩表双端同口径。返工2
(刑部复审conditional 核心59+扩展38形): 注释段后空格/双注释段/
分隔空对+注释组合串联、空对内夹 :=、已闭 camel 键复数/段组合/
同义新键(uri/redis_url/connStr/*Header 类)走值门、其余分隔零宽
15码点/Unicode括号9对同批扩表双端同口径, 状态词段豁免同值门。返工3
(刑部终复审conditional 105形): 值门键改生成式 (词干/前缀×头段×
尾s/es/Values/Headers/snake尾段复数自动同认, 服务名×url/uri/connection/
conn/dsn 组合生成, 不逐键策展), 分隔表按 Unicode 段生成 (变体选择符
FE00-FE0F/E0100-E01EF、特殊区 FFF0-FFFF、标签 E0000-E007F、Cf 格式符
全段、数学/箭头/符号/标点等段, 句读段仍后不吃空格), 括号对扩
29D8/29D9、29DA/29DB、2E55-2E5C 及同族 FE17/FE18、FE47/FE48,
双端同表同构, 各值门/状态豁免不变 (=primary/=enabled/方案名照显)。
类型严校验: 源缺失/坏 UTF-8/坏 JSON/非对象/schema 不符 -> state=degraded
明标 reasons, 数值未知 null 不编数; bool 不冒充 int; 负数/超大计数/
非有限数/畸形 map 一律置 null + 明标, 不静默丢弃后报绿。

用法:
  python3 scripts/heartbeat_projection.py [--data-dir DIR] [--out FILE]
                                          [--now ISO]
exit: 0=ok 已写 / 1=degraded 已写 / 2=用法或写失败。
"""
import argparse
import json
import math
import os
import pathlib
import re
import sys
import tempfile
from datetime import datetime, timezone

class _LazyRe:
    """巨型脱敏正则懒编译代理 (3倍基准整改): 顶层 39 个 re.compile
    实测占 import 约 8s 的九成 (stub 编译 import 0.42s)。模式串构造
    便宜照常顶层做, 真编译推迟到首次 search/sub/match/split;
    干净字符串走 sanitize 快速通道时永不编译。语义与 re.Pattern
    一致, 编译后缓存。"""
    __slots__ = ("_pattern", "_flags", "_compiled")

    def __init__(self, pattern, flags=0):
        self._pattern = pattern
        self._flags = flags
        self._compiled = None

    def _get(self):
        if self._compiled is None:
            self._compiled = re.compile(self._pattern, self._flags)
        return self._compiled

    def search(self, *a, **k):
        return self._get().search(*a, **k)

    def match(self, *a, **k):
        return self._get().match(*a, **k)

    def sub(self, *a, **k):
        return self._get().sub(*a, **k)

    def split(self, *a, **k):
        return self._get().split(*a, **k)

    def __getattr__(self, name):
        return getattr(self._get(), name)


def _lazy_compile(pattern, flags=0):
    return _LazyRe(pattern, flags)


SCHEMA = "snapshot-loop-public/v1"
SOURCE_SCHEMA = "snapshot-loop/v1"
REPO = pathlib.Path(__file__).resolve().parent.parent
MAX_COUNT = 2 ** 53 - 1
MAX_AGE_SEC = 31_536_000  # 1 年, 超出视为畸形
MIN_AGE_SEC = -300        # 时钟小幅超前容忍
RESIDUAL_KEYS = ("legacy", "noncanonical", "homeResidual",
                 "unbound", "invalid", "orphan")
SKILL_STATES = ("unregistered", "empty", "ok", "error")
_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
# byType 键更严形态 (返工4): 真实键恒 site[:行号]:ExcType[:logfail],
# 字母起头标识段 + 1~3 个 :段 (行号段纯数字); 无冒号裸长串/疑似
# token 键不进 byType 只计总数; 段长上限防整段凭据冒充类型名。
_DEGRADED_KEY_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_.\-]{0,31}"
    r"(?::(?:[A-Za-z][A-Za-z0-9_.\-]{0,31}|\d{1,6})){1,3}$")


def _token_like_key(k):
    """≥16 位纯 ASCII 字母数字混合键疑似裸 token, 不回显。"""
    return len(k) >= 16 and k.isascii() and k.isalnum() \
        and any(c.isdigit() for c in k) and any(c.isalpha() for c in k)


# quota 单家读失败名单 (条件3): provider 名严形, token 形与裸
# key 前缀拒收不回显; 原始数组 >32 或去重后 >16 整字段未知。
_PROVIDER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
_PROVIDER_BAD_PREFIX = ("sk-", "ghp_", "gho_", "ghu_", "ghs_",
                        "ghr_", "github_pat_")


def _valid_provider(name):
    return isinstance(name, str) and bool(_PROVIDER_RE.match(name)) \
        and not _token_like_key(name) \
        and not name.lower().startswith(_PROVIDER_BAD_PREFIX)


def _provider_list(raw):
    """合法名单去重排序返回; 形状坏返回 None (整字段未知)。"""
    if not isinstance(raw, list) or len(raw) > 32 \
            or not all(_valid_provider(x) for x in raw):
        return None
    out = sorted(set(raw))
    return out if len(out) <= 16 else None


# 返工 (刑部封驳三洞): 第二源年龄门 + status 白名单 + 空表未知。
# at≤180s (心跳 INTERVAL=30s 留周期耗时余量), generatedAt.quota
# ≤120s (与 quota 新鲜度判据一致); 缺失/未来/不可解析/过期/schema
# 不符一律未知, 非空旧名单亦不冒充现状。status 只认三值, 其余
# (含生产者明标的 unknown/大小写变体/空串) 整字段未知不回显;
# providerStatus 空表是同步失败回退的无信息形, 不是全健康。
LIVE_SCHEMA = "console-live-producers-loop/v1"
LIVE_AT_MAX_AGE_SEC = 180
LIVE_QUOTA_MAX_AGE_SEC = 120
_PROVIDER_STATUSES = ("ok", "pending_registration", "read_failed")


def _parse_ts(v):
    """ISO 时间戳 -> aware datetime; 不可解析/非字符串返回 None。"""
    if not isinstance(v, str) or len(v) > 64:
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _fresh_enough(v, now, max_age_sec):
    ts = _parse_ts(v)
    return ts is not None and 0 <= (now - ts).total_seconds() \
        <= max_age_sec


def derive_read_failed_providers(step):
    """quota 步 -> (名单|None, reason|None)。

    只认 providerStatus 值恰为 read_failed 的键 (pending_
    registration 不算降级); 状态值白名单外 (含 unknown) 与
    providerStatus 空表整字段未知; 步上 readFailedProviders/
    degraded 在场须与派生对账一致; 只剩名单无 providerStatus
    时按数组校验受理 (含 [], 步上显式断言)。字段全缺 (常驻
    loop 未重启旧步形) 是未知不是无失败。reason 只含已校验
    provider 名, 不回显原值/err。
    """
    field = "readFailedProviders"
    if not isinstance(step, dict):
        return None, f"{field} quota 步非对象, 未知置 null"
    has_status = "providerStatus" in step
    has_list = field in step
    if not has_status and not has_list:
        return None, (f"{field} quota 步缺 providerStatus/"
                      f"{field} (旧步形或未重启), 未知置 null "
                      "不按无失败算")
    derived = None
    if has_status:
        status = step["providerStatus"]
        if isinstance(status, dict) and not status:
            return None, (f"{field} providerStatus 空表无信息, "
                          "未知置 null 不按无失败算")
        if not isinstance(status, dict) \
                or not all(_valid_provider(k) for k in status) \
                or not all(v in _PROVIDER_STATUSES
                           for v in status.values()):
            return None, (f"{field} providerStatus 形状坏或状态值"
                          "不在白名单, 未知置 null 不回显原值")
        derived = _provider_list(
            [k for k, v in status.items() if v == "read_failed"])
        if derived is None:
            return None, (f"{field} 派生名单名形不合或超上限, "
                          "未知置 null 不回显原值")
    listed = None
    if has_list:
        listed = _provider_list(step[field])
        if listed is None:
            return None, (f"{field} 名单形状坏 (非数组/名形不合/"
                          "超上限), 未知置 null 不回显原值")
    if derived is not None and listed is not None \
            and derived != listed:
        return None, (f"{field} 与 providerStatus 派生对账"
                      "不一致, 未知置 null")
    value = derived if derived is not None else listed
    if "degraded" in step:
        deg = step["degraded"]
        if not isinstance(deg, bool) or deg != bool(value):
            return None, (f"{field} 与 quota 步 degraded 对账"
                          "不一致, 未知置 null")
    if value:
        return value, "quota单家读失败: " + "、".join(value)
    return value, None


def load_read_failed_providers(data_dir, now_iso=None):
    """读同目录 live-producers-loop.json 唯一 quota 步派生名单。

    返回 (名单|None, [reasons]); 文件缺失/坏/无或多 quota 步
    一律未知明标, 不回显路径/原文。年龄门: schema 相符且
    at 年龄 ≤180s、generatedAt.quota 年龄 ≤120s, 缺失/未来/
    不可解析/过期一律未知 (非空旧名单亦然); now 不可解析
    同样未知不放行。
    """
    doc, reason = load_source(
        pathlib.Path(data_dir) / "live-producers-loop.json",
        label="quota心跳源")
    if reason:
        return None, [reason + ", readFailedProviders 未知置 null"]
    now = _parse_ts(now_iso)
    generated = doc.get("generatedAt")
    if now is None or doc.get("schema") != LIVE_SCHEMA \
            or not _fresh_enough(doc.get("at"), now,
                                 LIVE_AT_MAX_AGE_SEC) \
            or not isinstance(generated, dict) \
            or not _fresh_enough(generated.get("quota"), now,
                                 LIVE_QUOTA_MAX_AGE_SEC):
        return None, ["quota心跳源过期/时间缺失或schema不符, "
                      "readFailedProviders 未知置 null "
                      "不按无失败算"]
    steps = doc.get("steps")
    if not isinstance(steps, list) \
            or not all(isinstance(s, dict) for s in steps):
        return None, ["readFailedProviders quota心跳源 steps "
                      "形状坏, 未知置 null"]
    quota = [s for s in steps if s.get("step") == "quota"]
    if len(quota) != 1:
        return None, [f"readFailedProviders quota 步数量 "
                      f"{len(quota)} 非唯一, 未知置 null"]
    value, why = derive_read_failed_providers(quota[0])
    return value, [why] if why else []

# 加速学习32返工 (刑部conditional): Python \w/\b 为 Unicode
# (含中文), 前端 JS \w/\b 为 ASCII——中文紧贴时生产者负向
# 断言误判前置词字符放行 (读/home/…、读./home/…、读-/home/…、
# 读..\…、读//home\…、读\/server/share\… 及同病
# 读token=…/读authorization:…/读Bearer …/读Basic …/
# 读https:user@host/读eyJ…/读sk-…/读C:\…/读<32hex>、
# 值<hex>中文 尾随形, 生产者照显前端遮, 投影 JSON 本身漏
# 原文)。全量自查同类断言逐处改 ASCII 口径 (与前端及
# _REL_SECRET_PATH_RE 同口径): _HOME_RE/_ABS_PATH_RE/
# _UNC_PATH_RE 两 alt/_DOTDOT_PATH_RE 负向断言 \w 改
# A-Za-z0-9_; _SECRET_KV_RE/_AUTH_HEADER_RE (含 scheme
# 后置断言)/_BEARER_RE/_BASIC_BARE_RE (含尾随
# (?![\w+/=]))/_URL_CRED_RE scheme/_JWT_RE/_BARE_KEY_RE/
# _WIN_PATH_RE/_HEX_RE 的 \b 改 (?<![A-Za-z0-9_])/
# (?![A-Za-z0-9_])。不同病不改明标: _QUOTED_PATH_RE/
# _TILDE_PATH_RE 无断言; _AUTH_HEADER_RE 正向触发类
# [\w.\-]+=、_TILDE_PATH_RE ~\d、_SENS_SEG \d* 为正向类,
# Unicode 更宽只多遮不漏 (改窄反漏 authorization
# 中文键=值), 保持; _URL_CRED_RE 协议相对、_BARE_KEY_RE
# AKIA、_REL_SECRET_PATH_RE 断言本已 ASCII。正常形
# 读./README.md、访问/home页面 (裸根须尾随分隔/标点)
# 照显不变。
# 路径尾段: 普通段 + 含空格段 (空格后须再跟 [/\\]段 才续, 防吞
# 后文; 引号内路径另整段剥, 见 _QUOTED_PATH_RE)。加速学习31:
# 尾段分隔正反斜杠同认 (~/user\\file、/home/user\\file 尾段
# 不留), 空格段字符类同步排除反斜杠 ("My Docs\\secret.txt"
# 空格段 Docs 后跟 \\段 才续)
_TAIL = (r"(?:(?:[/\\／＼]|\\u(?:002[fF]|005[cC]|ff0[fF]|ff3[cC]))"
         r"[^\s\"',}\]]*"
         r"| [^\s\"',}\]/\\／＼]+"
         r"(?=(?:[/\\／＼]|\\u(?:002[fF]|005[cC]|ff0[fF]|ff3[cC]))"
         r"[^\s\"',}\]]))*")
# 加速学习33返工 (刑部conditional): 键值/头分隔符扩全角
# [:：=＝] 对齐前端 (authorization：中文键=值、token：值、
# password：值 中文日志全角写法生产者原照显、前端遮, 投影
# 落盘即明文); 说明：authorization 校验失败/时间：12:30
# 无凭据键锚点照显不误伤。全量自查同病一并对齐双端:
# 头后键值触发键后全角等号 (authorization 中文键＝值)、
# bearer/basic 分隔 [:：=＝] (bearer：值/Basic：本体, 原
# ASCII 冒号形双端同照显一并补)、URL scheme 全角冒号
# (https：user@host)、Windows 盘符全角冒号+正斜杠形
# (C：\Users\…、C:/Users/… 对齐前端既有宽口径, C：盘
# 说明无分隔照显)。键后冒号触发 (authorization abc:值)
# 双端既有口径照显不变, 全角分号/全角斜杠形 explore 明标。
# 加速学习33返工3 (刑部终复核conditional): bearer/basic 引号值
# 双端漏遮 (bearer ： "值"/bearer "值"/"bearer": "值"/
# Basic ： "本体" 照显, token 引号值已遮), 值前加 ["']? 对齐
# _SECRET_KV_RE; bearer 纯空格 ASCII 门同步跳引号
# (bearer "校验失败" 纯中文照显); 键后引号一并容错
# ("bearer": "值" 键尾引号挡分隔)。分隔标点类改 [:：=＝]+
# 吃双分隔符 (bearer := 值/token := 值 原漏尾), 锚定凭据
# 键名不误伤时间/比例。DeepSeek 低思考意见亲核同病一并修:
# 引号内含空格值整段剥到闭引号 (bearer "值 abcXYZ"/
# token: "abc def123" 原漏尾/照显, 纯空格分支门看引号内
# 全段 ASCII, bearer "校验失败 说明" 照显); 分隔夹空格重复
# (bearer : : 值) 分隔改 (?:\s*[:：=＝])+ 吃净。Basic 引号
# 内空格非 base64 本体形不整段剥 (防 Basic "setup guide"
# 误伤), 前端整行遮掩盖差。全量自查: 双端 [:：=＝] 分隔点各
# 4 处 (本文件 _SECRET_KV/_AUTH_HEADER/_BEARER/_BASIC_BARE,
# 前端 auth/bearer/token/basic) 全改 +; URL scheme [:：] 后
# userinfo 类含冒号, https::user@host 本就遮; Win 盘符
# [:：][\\/] 非凭据分隔不改。
# 加速学习33返工4 (刑部终复核2 conditional): 转义引号值双端
# 漏遮 (bearer \"值\"/Basic \"本体\"/{\"token\":\"值\"} 照显,
# token: \"值\" 生产者漏尾) + BASIC 大写 scheme 本体照显 +
# 引号收口粘尾 (token: "abc"XYZ123 漏 XYZ123)。双端键后/
# 值前引号容错扩 \\?["']?; 引号整段分转义开/裸开两形——
# 转义开内容不吃 \" (闭引号同为 \", 纯空格 ASCII 门只看
# 段内, bearer \"校验失败\" 401 照显), 裸开内容吃 \" 转义
# (bearer "值\"abcXYZ" 不提前收口); 收口后紧贴可选引号+
# [A-Za-z0-9_-]* 词尾同剥, 无引号值紧贴引号词尾同剥
# (token: abc"XYZ123)。Basic scheme 大小写不敏感
# (?i:basic), 本体 (?-i:…) 门不变 (BASIC setup 正常照显)。
# 全量自查: bearer 大小写本 (?i) 成立; authorization/cookie
# 键后转义引号+空格触发转义引号同修; token 等键同
# _SECRET_KV_RE; 前端 auth/bearer/token/basic 同口径。
# 加速学习34 (33残余explore四类双端同口径): 全角键名/scheme、
# \u0022键引号、裸Digest、camelCase复合键。_fw 逐字全角字母类
# (半/全角混写同认, 不做NFKC免改正常全角文逐字照显); _fwcap
# 首字母大写类供camel后缀 (monkey/keyboard小写key不误伤)。
# 引号容错扩 \u0022/\u0027转义引号+弯引号/反引号; 分隔符扩
# \u003a/\u003d/\uff1a/\uff1d转义分隔; 空格扩 \u0020。均锚定
# 凭据键/scheme附近, 不做全量解码 (三层编码裁定残余不变)。
# 加速学习35 (34残余三类双端同口径): ①字母转义键名/scheme
# (tok\u0065n=/pass\u0077ord=/bear\u0065r 类)——_fw 逐字母加
# \uXXXX 转义备选 (ASCII 大小写+全角大小写四形, hex 大小写
# 不敏感), 锚定凭据键/scheme/根名等既有 _fw 词表, 不做全量
# 解码: 正常转义讨论串 (tok\u0065n count=3、\u0065 表示 e、
# h\u0065llo=world) 无键值/scheme 结构逐字照显。②bearer 等
# scheme/键无分隔引号粘连 (bearer"值"/bearer\u0022值) 引号段
# ASCII 门 (bearer"校验失败" 照显)。③全角斜杠/反斜杠与全角
# 根名路径 (／home／user／.ssh、/ｈｏｍｅ/user)——斜杠类扩
# ／＼、根名走 _fw, 中文／英文/比例1／2/访问／home页面等
# 正常全角文本照显。两段混合UNC/裸密钥熵/三层编码维持残余。
def _uesc(code):
    """\\uXXXX 转义形, hex 字母大小写不敏感 (\\u006E/\\u006e 同认)。"""
    return r"\\u" + "".join(
        c if c.isdigit() else f"[{c}{c.upper()}]"
        for c in f"{code:04x}")


def _uesc_set(codes):
    """\\uXXXX 码点集紧凑 trie (36返工: 括号/分隔转义交替表
    逐个展开致正则编译膨胀, trie 同义压缩, hex 大小写不敏感)。"""
    trie = {}
    for c in codes:
        node = trie
        for ch in f"{c:04x}":
            node = node.setdefault(ch, {})
        node[""] = {}
    def emit(node):
        alts = []
        for ch in sorted(k for k in node if k):
            sub = emit(node[ch])
            cls = ch if ch.isdigit() else f"[{ch}{ch.upper()}]"
            alts.append(cls + sub)
        if not alts:
            return ""
        body = alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"
        return body + ("?" if "" in node and alts else "")
    return r"\\u" + emit(trie)


def _fw(word):
    out = []
    for ch in word:
        if ch in "_-":
            out.append(r"(?:[-_＿－]|" + _uesc(ord(ch))
                       + r"|" + _uesc(ord(ch) + 0xFEE0) + r")")
        elif "a" <= ch.lower() <= "z":
            lo, up = ch.lower(), ch.upper()
            out.append(f"(?:[{lo}{up}{chr(ord(lo) + 0xFEE0)}"
                       f"{chr(ord(up) + 0xFEE0)}]"
                       f"|{_uesc(ord(lo))}|{_uesc(ord(up))}"
                       f"|{_uesc(ord(lo) + 0xFEE0)}"
                       f"|{_uesc(ord(up) + 0xFEE0)})")
        elif ch.isdigit():
            out.append(f"(?:[{ch}{chr(ord(ch) + 0xFEE0)}]"
                       f"|{_uesc(ord(ch))}"
                       f"|{_uesc(ord(ch) + 0xFEE0)})")
        else:
            out.append(re.escape(ch))
    return "".join(out)


def _fwcap(word):
    ch = word[0]
    up = ch.upper()
    return (f"(?:[{up}{chr(ord(up) + 0xFEE0)}]"
            f"|{_uesc(ord(up))}|{_uesc(ord(up) + 0xFEE0)})"
            + _fw(word[1:]))


def _esc(word):
    """精确大小写词或其逐字母 \\u 转义形 (JWT eyJ/sk- 类大小写
    敏感前缀, 不扩全角/异case)。"""
    return "".join(
        f"(?:{re.escape(ch)}|{_uesc(ord(ch))})" for ch in word)


# 通用字母转义形 (camel/复合键前缀段、URL scheme、盘符):
# ASCII/全角字母的 \uXXXX, 范围 A-Z/a-z/Ａ-Ｚ/ａ-ｚ。
_LETTER_ESC = (r"\\u(?:00(?:4[1-9a-fA-F]|5[0-9aA]|6[1-9a-fA-F]"
               r"|7[0-9aA])|[fF][fF](?:2[1-9a-fA-F]|3[0-9aA]"
               r"|4[1-9a-fA-F]|5[0-9aA]))")
_LOWER_ESC = (r"\\u(?:00(?:6[1-9a-fA-F]|7[0-9aA])"
              r"|[fF][fF](?:4[1-9a-fA-F]|5[0-9aA]))")
_UPPER_ESC = (r"\\u(?:00(?:4[1-9a-fA-F]|5[0-9aA])"
              r"|[fF][fF](?:2[1-9a-fA-F]|3[0-9aA]))")
# 全角斜杠/反斜杠类 (加速学习35③): 正/反/混合三类分开,
# 协议相对 // 与混合 \/ 的既有区分按正反类型平移全角形
# (／／home／user 照显、／＼home＼user 遮, 与 ASCII 同口径)。
_SLF = r"(?:[/／]|\\u(?:002[fF]|ff0[fF]))"
_SLB = r"(?:[\\＼]|\\u(?:005[cC]|ff3[cC]))"
_SL = r"(?:[/\\／＼]|\\u(?:002[fF]|005[cC]|ff0[fF]|ff3[cC]))"
_MIXSL = r"(?:" + _SLB + _SLF + r"|" + _SLF + _SLB + r")"
_ROOTS_HOME = ("home", "Users")
_ROOTS_OTHER = ("root", "tmp", "var", "etc", "opt", "usr", "private",
                "mnt", "data", "srv", "proc", "sys", "workspace",
                "run", "bin", "sbin", "lib", "lib64", "Volumes",
                "snap", "boot", "dev", "media")
_ROOT_HOME = "|".join(_fw(w) for w in _ROOTS_HOME)
_ROOT_OTHER = "|".join(_fw(w) for w in _ROOTS_OTHER)
_ROOT_ALL = _ROOT_HOME + "|" + _ROOT_OTHER


# 37返工①: 转义引号 JSON 形同认且多重反斜杠同认
# (\"tokenIds\":\"值\" 遮, \"tokenIds\":\"primary\" 照显靠值门状态豁免)。
_Q = r"(?:\\u002[27]|\\*[\"'`\u201c\u201d\u2018\u2019\u201e\u201a])?"
_SP = r"(?:\s|\\u0020)"
_SEP = r"(?:[:\uff1a=\uff1d]|\\u(?:003[adAD]|ff1[adAD]))"
# 键/scheme前置边界: \u0022/\u0027转义引号紧贴键前亦算边界
# (其尾数字2/7原挡ASCII负向断言)
_BND = (r"(?:(?<![A-Za-z0-9_])|(?<=\\u0022)|(?<=\\u0027)"
        r"|(?<=\\u[0-9a-fA-F]{4}))")
_QSEG = (r"(?:\\u002[27](?:(?!\\u002[27])[^\r\n])*(?:\\u002[27])?"
         r"|\\[\"'](?:\\(?![\"'])|[^\"'\\])*(?:\\[\"'])?"
         r"|[\"'`\u201c\u2018](?:\\.|[^\"'`\u201c\u201d\u2018\u2019\\])*"
         r"[\"'`\u201d\u2019]?)(?:\\u002[27]|\\?[\"'`\u201d\u2019])?"
         r"[A-Za-z0-9_-]*")
_QSEG_GATED = (_SP + r"*(?:\\u002[27](?=(?:(?!\\u002[27])[^\r\n])*[A-Za-z0-9])"
               r"(?:(?!\\u002[27])[^\r\n])*(?:\\u002[27])?"
               r"|\\+[\"'](?=(?:\\(?![\"'])|[^\"'\\])*[A-Za-z0-9])"
               r"(?:\\(?![\"'])|[^\"'\\])*(?:\\+[\"'])?"
               r"|[\"'`\u201c\u2018\u201e\u201a]"
               r"(?=(?:\\.|[^\"'`\u201c\u201d\u2018\u2019\u201e\u201a\\])*[A-Za-z0-9])"
               r"(?:\\.|[^\"'`\u201c\u201d\u2018\u2019\u201e\u201a\\])*[\"'`\u201d\u2019\u201c\u2018]?)"
               r"(?:\\u002[27]|\\*[\"'`\u201d\u2019])?[A-Za-z0-9_-]*")
# 加速学习35②: 无分隔引号/括号粘连开引形 (bearer"值"/
# bearer\u0022值/bearer[值] 类, scheme/键锚定+段内 ASCII 门,
# bearer"校验失败"/bearer[校验失败] 照显)。
# 加速学习35返工 (刑部conditional): 尖/花括号 <>＜＞{}｛｝
# 并入既有括号粘连类 (含 \uXXXX 转义括号形, 转义开段门不计
# 闭括号转义自身 ASCII, bearer\u003c校验失败\u003e 照显),
# 各 scheme/键值门不变 (token<count>=3/bearer<校验失败> 照显);
# 斜杠粘连 bearer/值 同族扩 scheme/键/头名 (斜杠类 _SL 含
# ／＼ 与转义斜杠, bearer/校验失败 照显, 键斜杠值门同括号
# password/reset 照显、password/FAKE35 遮; 头名/digest 斜杠
# ASCII 门同其括号/引号门 authorization/failed 遮属既有口径)。
_QOPEN = r"(?:\\u002[27]|\\?[\"'`\u201c\u2018\u201e\u201a])"
# 加速学习36②: 其余 Unicode 括号对并入括号粘连类 (〔〕«»‹›
# 〖〗〘〙〚〛﹤﹥⟨⟩⟪⟫⟦⟧⟬⟭⟮⟯⦃⦄…⦗⦘⁅⁆﴾﴿｟｠﹝﹞﹙﹚﹛﹜｢｣⸨⸩
# ❨❩…❴❵⸢⸣⸤⸥〝〞﹁﹂﹃﹄︵︶…︿﹀［］, 含 \uXXXX 转义形),
# 双端同表同构; 各值门不变 (bearer«校验失败»/token«count» 照显)。
_BRACKET_PAIRS = (
    (0x5B, 0x5D), (0x28, 0x29), (0x7B, 0x7D), (0x3C, 0x3E),
    (0x3010, 0x3011), (0xFF08, 0xFF09), (0x300A, 0x300B),
    (0x300C, 0x300D), (0x300E, 0x300F), (0x3008, 0x3009),
    (0xFF1C, 0xFF1E), (0xFF5B, 0xFF5D), (0xFF3B, 0xFF3D),
    (0x3014, 0x3015), (0x00AB, 0x00BB), (0x2039, 0x203A),
    (0x3016, 0x3017), (0x3018, 0x3019), (0x301A, 0x301B),
    (0xFE64, 0xFE65), (0x27E8, 0x27E9), (0x27EA, 0x27EB),
    (0x27E6, 0x27E7), (0x27EC, 0x27ED), (0x27EE, 0x27EF),
    (0x2983, 0x2984), (0x2985, 0x2986), (0x2987, 0x2988),
    (0x2989, 0x298A), (0x298B, 0x298C), (0x298D, 0x298E),
    (0x298F, 0x2990), (0x2991, 0x2992), (0x2993, 0x2994),
    (0x2995, 0x2996), (0x2997, 0x2998), (0x2045, 0x2046),
    (0xFD3E, 0xFD3F), (0xFF5F, 0xFF60), (0xFE5D, 0xFE5E),
    (0xFE59, 0xFE5A), (0xFE5B, 0xFE5C), (0xFF62, 0xFF63),
    (0x2E28, 0x2E29), (0x2768, 0x2769), (0x276A, 0x276B),
    (0x276C, 0x276D), (0x276E, 0x276F), (0x2770, 0x2771),
    (0x2772, 0x2773), (0x2774, 0x2775), (0x2E22, 0x2E23),
    (0x2E24, 0x2E25), (0x301D, 0x301E), (0xFE41, 0xFE42),
    (0xFE43, 0xFE44), (0xFE35, 0xFE36), (0xFE37, 0xFE38),
    (0xFE39, 0xFE3A), (0xFE3B, 0xFE3C), (0xFE3D, 0xFE3E),
    (0xFE3F, 0xFE40),
    (0x207D, 0x207E), (0x208D, 0x208E), (0x27C5, 0x27C6),
    (0x23A1, 0x23A4), (0x2E1C, 0x2E1D), (0x27C3, 0x27C4),
    (0x27C8, 0x27C9), (0x27CA, 0x27CB), (0x29FC, 0x29FD),
    (0x29FE, 0x29FF), (0x2E02, 0x2E03), (0x2E04, 0x2E05),
    (0x2E09, 0x2E0A), (0x2E0C, 0x2E0D), (0x2E20, 0x2E21),
    (0x2E26, 0x2E27), (0x239B, 0x239E), (0x239D, 0x23A0),
    (0x23A3, 0x23A6), (0x23A7, 0x23AB), (0x23A9, 0x23AD),
    (0x23B0, 0x23B1), (0x2308, 0x2309), (0x230A, 0x230B),
    (0x2329, 0x232A),
    # 36返工2G: 其余 Unicode 括号9对 (⸙ 单符同开闭)
    (0xA9C1, 0xA9C2), (0x0F3A, 0x0F3B), (0x0F3C, 0x0F3D),
    (0x169B, 0x169C), (0x231C, 0x231D), (0x23DE, 0x23DF),
    (0x2E19, 0x2E19), (0x23B4, 0x23B5), (0x231E, 0x231F),
    # 36返工3G: 终复审4对 (29D8/29D9、29DA/29DB、2E55-2E5C)
    # + 同族竖排括号 FE17/FE18、FE47/FE48 (Ps/Pe 全集核对余项)
    (0x29D8, 0x29D9), (0x29DA, 0x29DB), (0x2E55, 0x2E56),
    (0x2E57, 0x2E58), (0x2E59, 0x2E5A), (0x2E5B, 0x2E5C),
    (0xFE17, 0xFE18), (0xFE47, 0xFE48))


def _cls_inner(chars):
    return "".join(re.escape(c) for c in chars)


_BOPEN_CHARS = "".join(chr(o) for o, _ in _BRACKET_PAIRS)
_BCLOSE_CHARS = "".join(chr(c) for _, c in _BRACKET_PAIRS)
_BOPEN_LIT = "[" + _cls_inner(_BOPEN_CHARS) + "]"
_BCLOSE_LIT = "[" + _cls_inner(_BCLOSE_CHARS) + "]"
_BOPEN_ESC = _uesc_set([o for o, _ in _BRACKET_PAIRS])
_BCLOSE_ESC = _uesc_set([c for _, c in _BRACKET_PAIRS])
_BCLOSE_INNER = _cls_inner(_BCLOSE_CHARS)
# 算法名段豁免 (加速学习36④同族): hmac-sha256/jwt-hs256/
# signature<rs256> 算法讨论照显; 段后接 =/: 的 KV 形不豁免
# (token-sha256=值 仍遮), 段粘连长串不豁免 (sha256FAKE123 遮)。
_ALGO = (r"(?:sha\d+|md5|hs\d+|rs\d+|es\d+|ps\d+|aes\d+"
         r"|rsa\d+|blake2[bs]|argon2(?:id|i|d)?|bcrypt|scrypt"
         r"|pbkdf2|ecdsa|eddsa|ed25519|x25519|chacha20|poly1305)")
# 38返工2③: 尾界补反引号同直/弯引号 (`localhost:8983` 状态
# 豁免原因尾界缺反引号失效过遮, 前端同构)。
_ALGO_BOUND = r"(?=$|[\s\"\'`,}\];\u201d\u2019" + _BCLOSE_INNER + r"]|\\+[\"'`\u201d\u2019])"
# 值门状态/方案词豁免 (36返工): token|disabled/signatures=enabled/
# wwwAuthenticate=Bearer 类状态与方案讨论照显, 仅值门段豁免,
# KV 无条件形不变 (token=disabled 仍遮既有口径)。
_STATUS = r"(?:[bB]earer|[bB]asic|[dD]igest|[nN]egotiate|[nN]tlm|[eE]nabled|[dD]isabled|[rR]equired|[oO]ptional|[mM]issing|[eE]xpired|[iI]nvalid|[vV]alid|[tT]rue|[fF]alse|[nN]one|[nN]ull|[pP]resent|[aA]bsent|[pP]olicy|[cC]ount|[fF]ailed|[fF]ailure|[sS]uccess|[cC]onfigured|[uU]nconfigured|[uU]nknown|[eE]rror|[lL]ocalhost(?::\d{1,5})?)"
_META_WORDS = ("count", "total", "size", "length", "type", "status",
               "state", "version", "mode", "policy", "name",
               "enabled", "file", "expiry", "expires", "age",
               "ttl", "limit", "offset", "index", "timeout",
               "format", "scope", "scheme", "algorithm",
               "provider", "issuer", "audience", "store",
               "backend", "interval")
_META = "|".join(_fw(w) for w in _META_WORDS)
_META_CAP = "|".join(_fwcap(w) for w in _META_WORDS)
# 38返工: 结构键+正常值守卫——任意段链容数字后, 段内数字/长段
# 会让值段 (DSEG) 或粘连长串 (stick/scheme) 把结构键余段当值吃
# (token_extra2=primary/tokenIds2Count=3/token_count2extra=
# primary 原误遮)。键尾元数据+数值/状态/primary、或任意键尾+
# primary/状态/localhost:端口 时整形照显, 守卫挂值门/粘连类
# 正则起头; 任意键尾+数值仍遮 (值门数字口径不变), 无条件
# 凭据 KV (token=primary) 不挂守卫不变。38返工2③: 去键内数字/>=8连续字母
# 数字前置条件——solr_url 类短键引号键值状态形仍被引号值段
# 回吃 (`solr_url`=localhost:8983 及直/双引号同形原过遮),
# 结构键+正常值整形照显不以键内数字/长度为条件 (前端同构)。
_KEYCLS = r"[A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19\uff3f\uff0e\uff0d]"
_NORMAL_KV_GUARD = (
    r"(?!(?:" + _KEYCLS + r"*?(?:[._\-＿．－](?:" + _META + r")"
    r"|(?-i:" + _META_CAP + r"))[0-9\uff10-\uff19]*"
    r"(?:\\*[\"'“”‘’`])?\s*(?:[:=：＝])\s*(?:\\*[\"'“”‘’`])?"
    r"(?:[0-9\uff10-\uff19]+|" + _fw("primary") + r"|" + _STATUS + r")"
    r"(?![A-Za-z0-9])"
    r"|" + _KEYCLS + r"+(?:\\*[\"'“”‘’`])?\s*(?:[:=：＝])\s*"
    r"(?:\\*[\"'“”‘’`])?(?:"
    + _fw("primary") + r"|" + _STATUS + r")(?![A-Za-z0-9])))")
_BSEG_GATED = (
    _SP + r"*" + _BOPEN_LIT + r"(?=[^" + _BCLOSE_INNER + r"\r\n]*[A-Za-z0-9])"
    r"[^" + _BCLOSE_INNER + r"\r\n]*" + _BCLOSE_LIT + r"?"
    r"[A-Za-z0-9_-]*"
    r"|" + _BOPEN_ESC
    + r"(?=(?:(?!" + _BCLOSE_ESC + r")[^" + _BCLOSE_INNER + r"\r\n])"
    r"*[A-Za-z0-9])"
    r"(?:(?!" + _BCLOSE_ESC + r")[^" + _BCLOSE_INNER + r"\r\n])*"
    r"(?:" + _BCLOSE_ESC + r"|" + _BCLOSE_LIT + r")?"
    r"[A-Za-z0-9_-]*")
# 键括号粘连值门: 段内含数字或 >=8 位连续字母数字才遮
# (token[count]/token<count> 元数据形照显)。
_BSEG_VALUE_GATED = (
    _SP + r"*" + _BOPEN_LIT
    + r"(?![ \t]*(?:" + _ALGO + r"|" + _STATUS + r")(?=$|[ \t\r\n\"\',}\];:："
    + _BCLOSE_INNER + r"]))"
    + r"(?=[^" + _BCLOSE_INNER + r"\r\n]*(?:\d|[A-Za-z0-9]{8}))"
    r"[^" + _BCLOSE_INNER + r"\r\n]*" + _BCLOSE_LIT
    + r"?[A-Za-z0-9_-]*"
    r"|" + _SP + r"*" + _BOPEN_ESC
    + r"(?![ \t]*(?:" + _ALGO + r"|" + _STATUS + r")(?=$|[ \t\r\n\"\',}\];:：\\"
    + _BCLOSE_INNER + r"]))"
    + r"(?=(?:(?!" + _BCLOSE_ESC + r")[^" + _BCLOSE_INNER + r"\r\n])"
    r"*(?:\d|[A-Za-z0-9]{8}))"
    r"(?:(?!" + _BCLOSE_ESC + r")[^" + _BCLOSE_INNER + r"\r\n])*"
    r"(?:" + _BCLOSE_ESC + r"|" + _BCLOSE_LIT + r")?"
    r"[A-Za-z0-9_-]*")
# 斜杠粘连段: 门段止于 =/: (token/count=3 类元数据不因尾数
# 误遮), 命中后整段吃净防值尾漏出。
# 粘连斜杠开形: 裸反斜杠后跟 \uXXXX 转义不算斜杠粘连
# (bearer\u003c校验失败\u003e 转义括号正常形不误吃, 转义斜杠
# \u002f 由末分支整吃)。
_SL_STICK = (r"(?:[/／]|\\(?!u[0-9a-fA-F]{4})|＼"
             r"|\\u(?:002[fF]|005[cC]|ff0[fF]|ff3[cC]))")
_SSEG_GATED = (_SP + r"*" + _SL_STICK + r"(?=[^\s\"\',}\]=:：]*[A-Za-z0-9])"
               r"[^\s\"\',}\]]+")
_SSEG_VALUE_GATED = (_SP + r"*" + _SL_STICK
                     + r"(?!(?:" + _ALGO + r"|" + _STATUS + r")" + _ALGO_BOUND + r")"
                     + r"(?=[^\s\"\',}\]=:：]*(?:\d|[A-Za-z0-9]{8}))"
                     r"[^\s\"\',}\]]+")
# 加速学习36①: 其他分隔符粘连 bearer|值/bearer@值/password|值
# 及 ^&#%+*!?;,/$/~ 同病 (全角/\u转义/反斜杠转义形同认, 闭括号
# 作分隔同认 bearer>值); scheme/头名 ASCII 门、凭据键值门不变
# (token|count=3/bearer@校验失败/password|reset 照显)。句读分隔
# ,;!? 后不吃空格 (bearer, failed/token, password 散文照显),
# 其余分隔后可夹空格 (bearer| 值/token| count=3 照显门判)。
# 词连接符 .-_ 仅值门键与 base64/长串门 scheme 同认
# (token-FAKE123/token.count 段门判, bearer-token/digest-auth
# 复合名照显; bearer/digest/头名 .-_ 后长含数字串另走
# _WSEG_LONG_GATED)。
# 36返工3F: 分隔表按 Unicode 段生成, 不逐码点补表——变体选择符
# FE00-FE0F/E0100-E01EF、特殊区 FFF0-FFFF、标签 E0000-E007F、
# Cf 格式符全段 (0600-0605/061C/06DD/070F/0890-0891/08E2/180E/
# 200B-200F/202A-202E/2060-2064/2066-206F/FEFF/FFF9-FFFB/110BD/
# 110CD/13430-1343F/1BCA0-1BCA3/1D173-1D17A/E0001/E0020-E007F)、
# 组合记号/间距修饰/蒙古文/通用标点/数学算符/箭头/技术符号/
# 控制图/带圈/框线/几何/杂项符号/装饰/盲文/补充标点/CJK标点/
# 小型/竖排形式/象形符号等段整段入非句读类; 句读码点 (…‼⁇⁈⁉
# ⸮⸘。¡¿ 及小型/全角句读 ﹒﹔﹖﹗．､) 只入句读类后不吃空格,
# bearer。 failed/bearer… failed 照显口径不变。锚定 scheme/键/
# 头名 + 各值门不变 (bearer·校验失败/token·count=3 照显)。
# 星平面段只入字面类, \uXXXX 转义形只生成 BMP 段 (trie 压缩)。
# 加速学习37④: 未列分隔段同族整段入表——Latin 扩展-D 修饰符
# 号 Sk 段 A700-A716/A720-A721/A789-A78A (含 U+A789 修饰冒号,
# BMP 转义形同认)、Kharoshthi 标点 10A50-10A58 (U+10A50)、
# Duployan 尾段 1BC9C-1BC9F (U+1BC9D 选择符/1BC9F 句号,
# 与既有 1BCA0-1BCA3 格式符相邻); 锚定+各值门不变
# (bearer꞉校验失败/token꞉count=3 照显)。
_SEP_RANGES = (
    (0x00A2, 0x00BE), (0x00D7, 0x00D7), (0x00F7, 0x00F7),
    (0x02B0, 0x02FF), (0x0300, 0x036F),
    (0x0387, 0x0387), (0x0600, 0x0605), (0x061C, 0x061C),
    (0x06DD, 0x06DD), (0x070F, 0x070F), (0x0890, 0x0891),
    (0x08E2, 0x08E2), (0x115F, 0x1160), (0x16EB, 0x16ED),
    (0xA700, 0xA716), (0xA720, 0xA721), (0xA789, 0xA78A),
    (0x17B4, 0x17B5), (0x1800, 0x180F), (0x1AB0, 0x1AFF),
    (0x1DC0, 0x1DFF), (0x2000, 0x2025), (0x2027, 0x203B),
    (0x203E, 0x2046), (0x204A, 0x206F), (0x20D0, 0x20FF),
    (0x2100, 0x2129), (0x212B, 0x214F), (0x2150, 0x218F), (0x2190, 0x21FF),
    (0x2200, 0x22FF), (0x2300, 0x23FF), (0x2400, 0x245F),
    (0x2460, 0x24FF), (0x2500, 0x259F), (0x25A0, 0x25FF),
    (0x2600, 0x26FF), (0x2700, 0x27BF), (0x27C0, 0x27EF),
    (0x27F0, 0x27FF), (0x2800, 0x28FF), (0x2900, 0x297F),
    (0x2980, 0x29FF), (0x2B00, 0x2BFF), (0x2E00, 0x2E17),
    (0x2E19, 0x2E2D), (0x2E2F, 0x2E7F), (0x2FF0, 0x2FFF),
    (0x3000, 0x3001), (0x3003, 0x303F), (0x3164, 0x3164),
    (0x3099, 0x309F), (0x30A0, 0x30A0), (0x30FB, 0x30FF),
    (0x3200, 0x32FF), (0xFE00, 0xFE51), (0xFE53, 0xFE53),
    (0xFE55, 0xFE55), (0xFE58, 0xFE6F), (0xFEFF, 0xFEFF),
    (0xFF3B, 0xFF3B), (0xFF3D, 0xFF3E), (0xFF40, 0xFF40),
    (0xFF5B, 0xFF60), (0xFF62, 0xFF63), (0xFF65, 0xFF65),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFFF),
    (0x10A50, 0x10A58),
    (0x110BD, 0x110BD), (0x110CD, 0x110CD),
    (0x13430, 0x1343F), (0x16FE0, 0x16FFF),
    (0x1BC9C, 0x1BC9F), (0x1BCA0, 0x1BCA3),
    (0x1D100, 0x1D1FF),
    (0x1F000, 0x1F02F), (0x1F0A0, 0x1F0FF),
    (0x1F100, 0x1F1FF), (0x1F300, 0x1F5FF),
    (0x1F600, 0x1F64F), (0x1F650, 0x1F8FF),
    (0x1F900, 0x1F9FF), (0x1FA00, 0x1FAFF),
    (0xE0000, 0xE007F), (0xE0100, 0xE01EF))


def _range_inner(ranges):
    return "".join(
        (f"\\u{a:04x}-\\u{b:04x}" if b <= 0xFFFF
         else f"\\U{a:08x}-\\U{b:08x}") for a, b in ranges)


_SEP_RANGE_INNER = _range_inner(_SEP_RANGES)
_SEP_BMP_CODES = [cp for a, b in _SEP_RANGES if a <= 0xFFFF
                  for cp in range(a, min(b, 0xFFFF) + 1)]
# 段外基础分隔字面 (ASCII/全角标点, % 另走 %20 豁免分支)
_DSEP_BASE = "|@^&#+*$~｜＠＾＆＃＋＊＄～"
# 句读类 (后不吃空格): 既有 + 小型/全角句读段同族
_DSEP_SENT_PUNCT = "!?;,！？；，。…‽¡¿｡‼⁇⁈⁉⸮⸘﹒﹔﹖﹗．､"


def _sep_alt(chars, esc_chars, bs_punct, range_inner="", esc_codes=()):
    # 星平面分隔符只入字面类, \uXXXX 转义形不生成
    return (r"(?:[" + _cls_inner(chars) + range_inner + r"]|"
            + _uesc_set([ord(c) for c in esc_chars
                         if ord(c) <= 0xFFFF] + list(esc_codes))
            + r"|\\[" + _cls_inner(bs_punct) + r"])")


# %20 编码空格不算分隔粘连 (authorization%20failed 锁死照显;
# bearer%20值 解码命中走编码检测整段打码)
_DSEP_NS = (r"(?:" + _sep_alt(_DSEP_BASE + _BCLOSE_CHARS,
                              _DSEP_BASE, "|@^&#+*$~",
                              _SEP_RANGE_INNER, _SEP_BMP_CODES)
            + r"|(?:[%％]|\\u0025|\\uff05|\\%)(?![2２][0０]))")
_DSEP_SENT = _sep_alt(_DSEP_SENT_PUNCT, _DSEP_SENT_PUNCT, "!?;,")
_DSEP_ANY = r"(?:" + _DSEP_NS + r"|" + _DSEP_SENT + r")"
_JOINER = _sep_alt("-_.－＿．", "-_.－＿．", "-_.")
# 加速学习36③: 空括号/空引号对后直接粘值 bearer<>值/bearer{}值/
# bearer""值 (错配闭括号/转义括号/夹空格空对同认, 多空对连排
# 同认); 门同括号粘连 (bearer<>校验失败/token<>count=3 照显)。
# 36返工B/D: 空对内夹杂 (零宽/分隔杂符 bearer<|>值/bearer<->值)
# 与嵌套空对 (bearer[[]]值/bearer<[]>值/bearer〔〔〕〕值)——内层
# 容空格/夹杂/括号字符/转义括号, 字母数字不入内层 (注释段另走
# _CSEG, signature<rs256> 不被空对吃); token[[]]count=3/
# token<->count=3 门判照显。
_EMPTY_INNER_BASE = (r"[ \t|@^&#%+*$~!?;,/\\\-_.\"'`"
                     + _cls_inner(_DSEP_BASE + _DSEP_SENT_PUNCT)
                     + _SEP_RANGE_INNER + r"]")
_EMPTY_INNER = _EMPTY_INNER_BASE[:-1] + ":=：＝]"
_EMPTY_PAIR = (r"(?:" + _BOPEN_LIT + r"|" + _BOPEN_ESC + r")"
               r"(?:" + _EMPTY_INNER + r"|\\u[0-9a-fA-F]{4}|["
               + _cls_inner(_BOPEN_CHARS + _BCLOSE_CHARS)
               + r"]){0,16}"
               r"(?:" + _BCLOSE_LIT + r"|" + _BCLOSE_ESC + r")")
# 空引号对内不认 := (JSON {"cookie": "a=1", "state": "ok"}
# 下一字段不误吃, 36返工2亲核); 空括号对内夹 := 另认。
_EMPTY_QUOTE = (r"(?:\\u002[27]|\\?[\"\'`“‘„‚])"
                + _EMPTY_INNER_BASE + r"*"
                r"(?:\\u002[27]|\\?[\"\'`”’“‘])")
# 段核前缀容空对/分隔组运行 (bearer<> | 值/bearer(说明)|值),
# 句读分隔在核内后吃空格属组合形安全侧, 单句读 bearer, failed
# 仍由 DSEG 句读分支核首空格挡住照显。
# 36返工2E: 注释段入段序列 (分隔/空对+注释组合串联
# bearer | (说明) 值/bearer <> (说明) 值/token | [说明]值),
# 注释内容含 := 不认口径不变; 状态词段豁免同值门
# (cookie<:>enabled/bearer|enabled 照显, 值含数字不豁免)。
_COMMENT_PAIR = (
    _SP + r"*(?:" + _BOPEN_LIT + r"[^" + _BCLOSE_INNER
    + r"\r\n:=]{1,64}" + _BCLOSE_LIT
    + r"|" + _BOPEN_ESC
    + r"(?:\\u[0-9a-fA-F]{4}|[^" + _BCLOSE_INNER
    + r"\r\n\\:=]){1,64}(?:"
    + _BCLOSE_ESC + r"|" + _BCLOSE_LIT + r")"
    + r"|\\u002[27](?:(?!\\u002[27])[^\r\n:=]){1,64}\\u002[27]"
    + r"|[\"\'`“‘„‚][^\"\'`“”‘’„‚\r\n:=]{1,64}[\"\'`”’“‘])")
_SEG_PREFIX = (r"(?:(?:(?:" + _EMPTY_PAIR + r"|" + _EMPTY_QUOTE
               + r")+|" + _COMMENT_PAIR + r")" + _SP + r"*|(?:"
               + _DSEP_ANY + r")+" + _SP + r"*){0,4}")
_SEG_CORE_GATED = (
    _SEG_PREFIX
    + r"(?:\\*[\"\'`“‘„‚])*"
    + r"(?!(?:" + _STATUS + r")" + _ALGO_BOUND + r")"
    # 38返工③: 值段排除弯引号/反引号同 ASCII 引号——原回溯到
    # 引号前起段, “localhost:8983” 长字母段过值门误遮。
    r"(?=[^\s\"\'`“”‘’„‚,}\]=:：]*[A-Za-z0-9])"
    r"[^\s\"\'`“”‘’„‚,}\]]+")
_SEG_CORE_VALUE_GATED = (
    _SEG_PREFIX
    + r"(?:\\*[\"\'`“‘„‚])*"
    # 括号包算法/状态段豁免 (signature <rs256>/token <count> 照显;
    # signature <rs256>值 注释段路由仍遮)
    r"(?!(?:" + _BOPEN_LIT + r"|" + _BOPEN_ESC + r")?\s*"
    r"(?:" + _ALGO + r"|" + _STATUS + r")" + _ALGO_BOUND + r")"
    r"(?=[^\s\"\'`“”‘’„‚,}\]=:：]*(?:\d|[A-Za-z0-9]{8}))"
    r"[^\s\"\'`“”‘’„‚,}\]]+")
_DSEG_GATED = (
    _SP + r"*"
    + r"(?:(?:" + _DSEP_SENT + r"*)" + _DSEP_NS
    + r"(?:" + _DSEP_ANY + r"*)" + _SP + r"*"
    r"|(?:" + _DSEP_SENT + r")+)" + _SEG_CORE_GATED)
_DSEG_VALUE_GATED = (
    _SP + r"*"
    + r"(?:(?:" + _DSEP_SENT + r"*)(?:" + _DSEP_NS + r"|" + _JOINER + r")"
    r"(?:(?:" + _DSEP_ANY + r"|" + _JOINER + r")*)" + _SP + r"*"
    r"|(?:" + _DSEP_SENT + r")+)" + _SEG_CORE_VALUE_GATED)
_ESEG_GATED = (_SP + r"*"
               + r"(?:(?:" + _EMPTY_PAIR + r"|" + _EMPTY_QUOTE + r")+)"
               + _SP + r"*" + _SEG_CORE_GATED)
_ESEG_VALUE_GATED = (_SP + r"*"
                     + r"(?:(?:" + _EMPTY_PAIR + r"|" + _EMPTY_QUOTE + r")+)"
                     + _SP + r"*" + _SEG_CORE_VALUE_GATED)
_WSEG_LONG_GATED = (
    _SP + r"*" + r"(?:" + _JOINER + r")+" + _SP + r"*"
    r"(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))"
    r"(?=[A-Za-z0-9_.\-]*\d)[A-Za-z0-9_.\-]+")
# base64/长串门 scheme 粘连开形 (basic|本体/basic<>本体/
# negotiate@本体/token|长串, 各本体门不变 basic-auth 照显)。
# 36返工E: 注释括号/引号段后紧跟门值整段遮 (bearer(说明)值/
# token[说明]值/signature<rs256>值/bearer"说明"值), algo/状态
# 豁免仅限段本身 (signature<rs256>/bearer(说明)校验失败/
# token(说明)count=3 照显); 注释段后空格不粘 (散文照显),
# 注释内容含 := 不认注释段 (JSON {"cookie": "a=1"} 不误吃)。
# 36返工2E: 注释段连排 (双/多段异括号同认) + 段后空格再接门值
# (bearer(说明) 值/bearer[说明][备注]值/bearer(说明)(备注) 值);
# bearer(说明) 校验失败/token(说明) count=3 门判照显不变。
_CSEG_GATED = (r"(?:" + _COMMENT_PAIR + r"){1,4}" + _SP + r"*"
               + _SEG_CORE_GATED)
_CSEG_VALUE_GATED = (r"(?:" + _COMMENT_PAIR + r"){1,4}" + _SP + r"*"
                     + _SEG_CORE_VALUE_GATED)
# 引号直值门段 (signatures="值" 遮/signatures="enabled" 照显)
_QSEG_VALUE_GATED = (
    _SP + r"*(?:\\u002[27](?=(?:(?!\\u002[27])[^\r\n])*"
    r"(?:\d|[A-Za-z0-9]{8}))"
    r"(?![ \t]*(?:" + _ALGO + r"|" + _STATUS + r")"
    r"(?=$|[ \t\r\n\\u002[27]))"
    r"(?:(?!\\u002[27])[^\r\n])*(?:\\u002[27])?"
    + r"|\\*[\"\'`“‘„‚](?=(?:\\(?![\"\'`])|[^\"\'`“”‘’„‚\\])*"
    r"(?:\d|[A-Za-z0-9]{8}))"
    r"(?![ \t]*(?:" + _ALGO + r"|" + _STATUS + r")"
    r"(?=$|[ \t\r\n\"\'`”’“‘]|\\+[\"\'`”’]))"
    r"(?:\\(?![\"\'`])|[^\"\'`“”‘’„‚\\])*(?:\\*[\"\'`”’“‘])?)"
    r"(?:\\u002[27]|\\*[\"\'`”’])?[A-Za-z0-9_-]*")
_STICK_OPENER = (_SP + r"*(?:" + _QOPEN + r"|" + _BOPEN_LIT + r"|"
                 + _BOPEN_ESC + r"|" + _SL_STICK + r"|" + _DSEP_ANY
                 + r"|" + _JOINER + r"|(?:(?:" + _COMMENT_PAIR + r"){1,4})"
                 + r"|(?:(?:" + _EMPTY_PAIR + r"|" + _EMPTY_QUOTE
                 + r")+))" + _SP + r"*")
# camelCase/分隔复合键 (加速学习34): 分隔后缀 session_token/
# secret-key/auth_token_value、camel后缀 sessionToken/secretKey/
# SessionToken、敏感词前置 tokenValue/passwordHash、全小写策展
# sessiontoken/appsecret。tokenCount/secretCount/passwordPolicy/
# authMode/sessionCount/monkey/keyboard/tokenizer/secretary照显;
# publicKey/public_key照显 (公钥非凭据)。
# 加速学习34返工 (刑部conditional): 分隔敏感词前置形双端同漏
# (password_hash/token_value/secret-value 等无前置段, 分隔后缀
# 规则够不着)——切段规则首段 token/password/secret 等 + 值义
# 尾段 value/hash/digest/salt/plaintext/code/data/text/string/
# content 整值遮, 元数据尾段 count/policy/type/name/length/
# expiry/age/version/mode/status/enabled/file 照显 (token_count/
# password_policy/otp_enabled/credentials_file 亲核); 尾段后接
# 元数据段亦照显 (password_hash_count/token_data_type)。
# saltValue/hashValue 同批闭 (salt/hash 属凭据材料, 心跳reasons
# 无照显必要, 安全侧; hash_count/salt_length 元数据照显)。
# apisecret 全小写策展补齐同族 (authsecret/jwtsecret/secretvalue
# 等), credentials/creds 复数入键表+分隔/camel后缀, otpCode 类
# (otp/totp/mfa/verification+code/secret/value, passcode/verifyCode
# 特例防 pass_value/verify_value 误伤)。camel 多尾段
# passwordHashValue、键后分隔尾段 apikey_value/apisecret_hash
# 同遮。data/text/string/content 尾段文案键歧义亲核: 心跳
# reasons 非文案场景, 安全侧扩 (DeepSeek误伤点记录在返工报告)。
_SENS_SUFFIX_CAP = "|".join(_fwcap(w) for w in
                            ("Token", "Secret", "Password", "Passwd",
                             "Credential", "Credentials", "Creds",
                             "Key", "Auth", "Signature", "Passphrase",
                             "Jwt", "Hmac", "Dsn"))
_TAIL_WORD = "|".join(_fw(w) for w in
                      ("value", "hash", "digest", "salt", "plaintext",
                       "code", "data", "text", "string", "content"))
_TAIL_WORD_CAP = "|".join(_fwcap(w) for w in
                          ("Value", "Hash", "Digest", "Salt",
                           "Plaintext", "Code", "Data", "Text",
                           "String", "Content"))
_FIRST_SEG = "|".join(_fw(w) for w in
                      ("token", "secret", "password", "passwd",
                       "credential", "credentials", "creds", "auth",
                       "session", "mfa", "verification",
                       "salt", "hash", "jwt", "signature", "hmac",
                       "passphrase", "dsn"))
_LETTER = r"(?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|" + _LETTER_ESC + r")"
_ALNUM_FW = (r"(?:[A-Za-z0-9\uff21-\uff3a\uff41-\uff5a\uff10-\uff19]|"
             + _LETTER_ESC + r")")
_LOWER_RUN = (r"(?:[a-z\uff41-\uff5a0-9\uff10-\uff19]|"
              + _LOWER_ESC + r")*")
_UPPER_CH = r"(?:[A-Z\uff21-\uff3a]|" + _UPPER_ESC + r")"
# 返工2 (刑部复审conditional): 切段分隔扩 [._/-] + 转义分隔
# \u005f/\u002d/\u002e/\u002f 同认; 全量同病自查确证同漏的
# 空格/冒号粘连/反斜杠/全角点斜杠/双分隔/前缀段同批闭——
# 切段分隔 = 标点/空格运行 (不含 =/＝ 键值分隔, 不含字母
# 数字/中文), 含全角标点与 \uXXXX 转义标点 (锚定敏感首段+
# 值义尾段+其后键值分隔才遮, 不做全量解码); 元数据尾段
# token.count/password.policy 与 app.version/config.file/
# .env.example/id_rsa.pub//host/path/https://host/@user
# 照显 (尾段非值义不切, 值内点/文件名/路径形不误伤)。
_SEPUNIT = (r"(?:[ \t\u00a0\u3000-\u3002\u00b7\u2022\u2013\u2014"
            r"\u2018\u2019\u201c\u201d\u2026\x21-\x2f\x3a-\x3c"
            r"\x3e-\x40\x5b-\x60\x7b-\x7e\uff01-\uff0f"
            r"\uff1a-\uff1c\uff1e-\uff20\uff3b-\uff40"
            r"\uff5b-\uff65" + _cls_inner(_DSEP_BASE)
            + _SEP_RANGE_INNER + r"]"
            r"|\\u(?:00(?:2[0-9a-f]|3[abce-f]|40|5[b-f]|60"
            r"|7[b-e]|a0|b7)|ff(?:0[1-9a-f]|1[abce-f]|20"
            r"|3[b-f]|40|5[b-f]|6[0-5])|300[0-2]"
            r"|201[3489cd]|202[26]))")
_SEGCH = r"(?:" + _SEPUNIT + r")+"
_KEY_PREFIX = "|".join(_fw(w) for w in
                       ("api", "access", "secret", "private", "auth",
                        "encryption", "signing", "master", "session",
                        "client", "app", "shared", "user", "db",
                        "token", "credential", "password", "service",
                        "account", "ssh", "gpg", "pgp", "jwt", "oauth",
                        "bearer", "csrf", "refresh", "license",
                        "hmac", "signature", "passphrase",
                        "activation", "product", "registration",
                        "credentials", "mfa",
                        "verification", "database", "connection",
                        "conn", "dsn"))
_COMPOUND_KEY = (
    # 分隔key后缀限凭据词段前缀 (sort-key/primary-key/cache-key照显)
    r"(?:" + _LETTER + _ALNUM_FW + r"*" + _SEGCH + r")*"
    + r"(?:" + _KEY_PREFIX + r")" + _SEGCH + _fw("key")
    + r"(?:" + _SEGCH + r"(?:" + _TAIL_WORD + r"))*"
    + r"|(?!" + _fw("public") + _SEGCH + r")" + _LETTER + _ALNUM_FW + r"*"
    + r"(?:" + _SEGCH + _ALNUM_FW + r"+)*" + _SEGCH
    + r"(?:" + "|".join(_fw(w) for w in
                        ("token", "secret", "password", "passwd",
                         "credential", "credentials", "creds",
                         "auth", "jwt", "signature", "hmac",
                         "passphrase", "database-url",
                         "connection-string", "dsn", "db-url",
                         "conn-string", "dsn-url",
                         "database-dsn")) + r")"
    + r"(?:" + _SEGCH + r"(?:" + _TAIL_WORD + r"))*"
    # 分隔切段首段敏感+值义尾段 (返工) + pass_code/verify_code特例
    + r"|(?:" + _FIRST_SEG + r")(?:"
    + _SEGCH + r"(?:" + _TAIL_WORD + r"))+"
    + r"|(?:" + "|".join(_fw(w) for w in ("pass", "verify")) + r")"
    + _SEGCH + _fw("code")
    + r"|(?-i:(?!" + _fw("public") + _fwcap("Key") + r")"
    + _LETTER + _LOWER_RUN
    + r"(?:(?-i:" + _UPPER_CH + r")" + _LOWER_RUN + r")*?"
    r"(?:" + _SENS_SUFFIX_CAP + r")(?:(?:" + _TAIL_WORD_CAP + r"))*)"
    r"|(?:" + "|".join(_fw(w) for w in
                       ("token", "secret", "password", "passwd",
                        "auth", "credential", "credentials", "creds",
                        "session", "mfa",
                        "verification", "salt", "hash", "jwt",
                        "signature", "hmac", "passphrase")) + r")"
    r"(?-i:(?:(?:" + _TAIL_WORD_CAP + r"))+)"
    # 加速学习36④: databaseUrl/connectionString camel 特例
    # (不扩 *Url/*String 后缀, callbackUrl/redirectUrl 照显)
    r"|(?-i:" + _fw("database") + _fwcap("Url")
    + r"|" + _fw("connection") + _fwcap("String")
    + r"|" + _fw("dsn") + _fwcap("Url")
    + r"|" + _fw("db") + _fwcap("Url")
    + r"|" + _fw("conn") + _fwcap("String")
    + r"|" + _fw("database") + _fwcap("Dsn") + r")"
    r"|(?:" + "|".join(_fw(w) for w in ("pass", "verify")) + r")"
    r"(?-i:" + _fwcap("Code") + r")"
    r"|(?:" + "|".join(_fw(w) for w in
                       ("sessiontoken", "authtoken", "secrettoken",
                        "bearertoken", "csrftoken", "appsecret",
                        "sharedsecret", "secretkey", "accesskey",
                        "authkey", "masterkey", "encryptionkey",
                        "signingkey", "userpassword", "dbpassword",
                        "passwordhash", "tokenvalue",
                        "apisecret", "authsecret", "jwtsecret",
                        "totpsecret", "otpsecret", "webhooksecret",
                        "signingsecret", "encryptionsecret",
                        "mastersecret", "usersecret", "dbsecret",
                        "secretvalue", "passwordvalue", "tokenhash",
                        "secrethash", "authvalue", "sessionvalue",
                        "credentialvalue", "credentialsvalue",
                        "passwordsalt", "tokensalt", "secretsalt",
                        "saltvalue", "hashvalue", "apitoken",
                        "usertoken", "clienttoken", "servicetoken",
                        "accounttoken", "adminpassword",
                        "loginpassword", "masterpassword",
                        "apppassword", "accountpassword",
                        "sessionkey", "sshkey", "gpgkey", "pgpkey",
                        "licensekey", "productkey", "activationkey",
                        "usercredentials", "apicredentials",
                        "apisecretkey", "otpcode", "totpcode",
                        "mfacode", "verificationcode",
                        "verifycode", "databaseurl", "connectionstring",
                        "privatekey")) + r")")
_SECRET_KEY = (
    r"(?:" + _COMPOUND_KEY + r"|"
    + "|".join(_fw(w) for w in
               ("token", "secret", "password", "passwd", "pwd",
                "session", "sid", "auth", "credential",
                "credentials", "creds", "passcode",
                "apikey", "jwt", "signature", "hmac", "passphrase",
                "database-url", "connection-string", "dsn",
                "dsn-url", "database-dsn", "db-url", "conn-string",
                "db-dsn", "connection-url", "conn-url",
                "database-connection-string",
                "db-connection-string"))
    + r"|" + _fw("access") + r"(?:" + _SEGCH + r")?" + _fw("token")
    + r"|" + _fw("refresh") + r"(?:" + _SEGCH + r")?" + _fw("token")
    + r"|" + _fw("id") + r"(?:" + _SEGCH + r")?" + _fw("token")
    + r"|" + _fw("api") + r"(?:" + _SEGCH + r")?" + _fw("key")
    + r"|" + _fw("client") + r"(?:" + _SEGCH + r")?" + _fw("secret")
    + r"|" + _fw("session") + r"(?:" + _SEGCH + r")?" + _fw("id")
    + r"|" + _fw("private") + r"(?:" + _SEGCH + r")?" + _fw("key")
    + r")(?:" + _SEGCH + r"(?:" + _TAIL_WORD + r"))*")
# 38返工3值门对齐: 定位/标识类完整键 (db_url/databaseUrl/
# connectionString/dsn/sessionId/sid) 与同族值门键对齐——
# =primary/=enabled/localhost:端口 照显 (db_url=localhost:5432/
# sessionId=primary 原无条件凭据键过遮, api_url/solrUrl/
# tokenIds 同值照显); 脏值/primaryXYZ/localhostXYZ 仍遮。
# 凭据材料键 (token/password/apiKey/privateKey) 无条件口径
# 不变 (=primary 仍遮)。引号键值/引号粘连同形守卫, 前端同构。
_LOCATOR_KEY = (
    r"(?:(?:" + "|".join(_fw(w) for w in
                         ("database", "db", "connection",
                          "conn", "dsn")) + r")"
    + r"(?:" + _SEGCH + r")?(?:"
    + "|".join(_fw(w) for w in
               ("url", "uri", "string", "str", "dsn",
                "connection")) + r")"
    + r"(?:(?:" + _SEGCH + r")?(?:"
    + "|".join(_fw(w) for w in ("string", "str", "url"))
    + r"))?"
    + r"|" + _fw("session") + r"(?:" + _SEGCH + r")?"
    + _fw("id") + r"|" + _fw("sid") + r"|" + _fw("dsn") + r")")
_LOCATOR_KV_GUARD = (
    r"(?!" + _LOCATOR_KEY
    + r"(?:(?:\\*[\"'\u201c\u201d\u2018\u2019`])?\s*"
    r"(?:[:=\uff1a\uff1d])\s*"
    r"(?:\\*[\"'\u201c\u201d\u2018\u2019`])?"
    r"|(?:\\*[\"'\u201c\u2018\u201e\u201a`]))"
    + r"(?:" + _fw("primary") + r"|" + _STATUS + r")"
    r"(?![A-Za-z0-9]))")
_SECRET_KV_RE = _lazy_compile(
    r"(?i)" + _BND + _LOCATOR_KV_GUARD + r"(" + _SECRET_KEY
    + r"(?:" + _SEGCH + r")?)"
    r"(" + _Q + _SP + r"*(?:" + _SEP + _SP + r"*)+)"
    r"(?:" + _fw("bearer") + _SP + r"+(?:" + _QSEG
    + r"|[^\s\"',}\]]+(?:\\?[\"'][A-Za-z0-9_-]*)?)"
    r"|" + _QSEG + r"|[^\s\"',}\]]+(?:\\?[\"'][A-Za-z0-9_-]*)?)")
# 加速学习35②同族: 凭据键无分隔引号粘连 (token"值"/
# password\u0022值/sessionToken'值'), 段内 ASCII 门
# (token"说明"/password"策略" 照显; "token": "值" 键后引号段
# 内容仅冒号空格无 ASCII 不误吃, 仍走 KV 分隔分支)。
_SECRET_KV_QUOTE_RE = _lazy_compile(
    r"(?i)" + _BND + _LOCATOR_KV_GUARD + r"(" + _SECRET_KEY
    + r")" + _QSEG_GATED)
# 凭据键括号粘连 (password（值）/token【值】), 值门见
# _BSEG_VALUE_GATED (token[count] 照显)。
_SECRET_KV_BRACKET_RE = _lazy_compile(
    r"(?i)" + _BND + _NORMAL_KV_GUARD + r"(" + _SECRET_KEY + r")(?:"
    + _BSEG_VALUE_GATED + r"|" + _SSEG_VALUE_GATED
    + r"|" + _DSEG_VALUE_GATED + r"|" + _ESEG_VALUE_GATED
    + r"|" + _CSEG_VALUE_GATED + r")")
# Authorization/Cookie 整段值全剥 (返工2): 引号值剥到闭引号, 无引号
# 剥到行尾 (Basic 本体/Cookie 多段都在值内, 只打码首词必漏)。
# 返工2-1/2: 头名后无冒号空格分隔亦剥 (限 scheme/引号/键值形触发,
# 防 "authorization failed" 正常句误伤); 引号值后紧跟 ; 继续剥后续
# 段到行尾 (引号不提前收口), 引号后逗号 (JSON 下一字段) 不误吞。
# 加速学习34: 头名/scheme全角类, 引号/分隔/空格转义容错同上。
# 加速学习36④: www-authenticate/proxy-authenticate/authentication
# 入头名 (www-authenticate 缺失照显, 分隔/粘连形整段剥)。
_HEADER_NAME = (_fw("authorization") + r"|" + _fw("cookie") + r"|"
                + _fw("set") + _SEGCH + _fw("cookie") + r"|"
                + _fw("www-authenticate") + r"|"
                + _fw("proxy-authenticate") + r"|"
                + _fw("proxy-authorization") + r"|"
                + _fw("authentication"))
_AUTH_HEADER_RE = _lazy_compile(
    r"(?i)" + _BND + r"(" + _HEADER_NAME + r")"
    r"(" + _Q + _SP + r"*(?:(?:" + _SEP + _SP + r"*)+|"
    + _SP + r"+(?=(?:" + "|".join(_fw(w) for w in
                                  ("basic", "bearer", "digest",
                                   "negotiate", "ntlm", "token",
                                   "jwt"))
    + r")(?![A-Za-z0-9_])|\\u002[27]|\\?[\"'`\u201c\u2018]"
    r"|[\w.\-\uff3f]+[=\uff1d])))"
    r"(?:" + _QSEG + r"(?:\s*;[^\r\n]*)?|[^\r\n]*)")
# 加速学习35②同族: 头名无分隔引号粘连 (authorization"值"/
# cookie"session=值"), ASCII 门 (authorization"校验失败" 照显)。
_AUTH_QUOTE_RE = _lazy_compile(
    r"(?i)" + _BND + r"(" + _HEADER_NAME
    + r")(?:" + _QSEG_GATED + r"|" + _BSEG_GATED
    + r"|" + _SSEG_GATED + r"|" + _DSEG_GATED
    + r"|" + _ESEG_GATED + r"|" + _CSEG_GATED
    + r"|" + _WSEG_LONG_GATED + r")"
    r"(?:\s*;[^\r\n]*)?")
# 加速学习33返工2: bearer 两侧空格分隔调序标点分支在前, 纯空格
# 分支值含 ASCII 字母数字门 (bearer 校验失败照显)。加速学习34:
# bearer全角类+引号/分隔/空格转义容错 (ｂｅａｒｅｒ 校验失败照显)。
_BEARER_RE = _lazy_compile(
    r"(?i)" + _BND + _fw("bearer") + r"(?:" + _Q
    + r"(?:" + _SP + r"*" + _SEP + r")+" + _SP + r"*"
    r"(?:" + _QSEG + r"|[^\s\"',}\]]+(?:\\?[\"'][A-Za-z0-9_-]*)?)"
    # 加速学习35②: 无分隔引号/括号粘连 bearer"值"/bearer\u0022值;
    # 无分隔长含数字串粘连 bearerFAKE123 类同遮 (Token scheme
    # 同门), bearerToken/bearer2FA 词形照显。
    # 36返工A: 粘连段(含段首空格)调序在纯空格分支前, 防 bearer | 值/bearer <> 值 纯空格分支先吃分隔留真值尾; bearer | 校验失败/bearer <> 校验失败 段门+空格门双挡照显。
    r"|" + _QSEG_GATED + r"|" + _BSEG_GATED + r"|" + _SSEG_GATED
    + r"|" + _DSEG_GATED + r"|" + _ESEG_GATED + r"|" + _CSEG_GATED
    + r"|" + _WSEG_LONG_GATED
    + r"|" + _SP + r"+(?:" + _QSEG_GATED
    + r"|(?=[^\s\"',}\]]*[A-Za-z0-9])[^\s\"',}\]]+"
    r"(?:\\?[\"'][A-Za-z0-9_-]*)?)"
    + r"|(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))"
    r"(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+)")
# 裸 Basic 本体 (无 Authorization 字样, 返工2自查): 限 base64 形且
# 大小写混合+数字/多大写, 防 "Basic setup/Configuration" 正常句误伤。
# 加速学习34: basic全角类 (ＢＡＳＩＣ 本体遮、ＢＡＳＩＣ setup照显)。
_BASIC_BARE_RE = _lazy_compile(
    _BND + _fw("basic") + r"(?:" + _Q
    + r"(?:" + _SP + r"*" + _SEP + r")+" + _SP + r"*" + _Q
    + r"|" + _SP + r"+" + _Q
    + r"|" + _STICK_OPENER + r"|(?=[A-Za-z0-9+/]))"
    r"(?=[A-Za-z0-9+/]{8,}={0,2}(?![A-Za-z0-9_+/=]))"
    r"(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])"
    r"(?=[A-Za-z0-9+/]*(?:\d|(?:[A-Z][a-z]*){2}))"
    r"[A-Za-z0-9+/]+={0,2}"
    r"(?:\\u002[27]|\\?[\"'`\u201d\u2019]|" + _BCLOSE_LIT
    + r"|" + _BCLOSE_ESC + r")?"
    r"[A-Za-z0-9_-]*")
# 裸 Digest/Negotiate/NTLM/Token scheme (加速学习34, 33残余):
# Digest参数形 (username/realm/nonce/uri/response/algorithm/qop/
# nc/cnonce/opaque任一=) 或分隔/引号/ASCII串值整段剥到行尾;
# Digest 校验失败/digest 说明/message digest 计算照显。
# Negotiate/NTLM限长base64本体门 (NTLM 认证失败照显); Token
# 裸scheme限>=8位含数字串 (token expired/token 说明照显)。
_DIGEST_BARE_RE = _lazy_compile(
    r"(?i)" + _BND + _fw("digest") + r"(?:" + _Q
    + r"(?:" + _SP + r"*" + _SEP + r")+" + _SP + r"*"
    r"(?:" + _QSEG + r"|[^\r\n]*)"
    r"|" + _SP + r"+(?:(?=(?:"
    + "|".join(_fw(w) for w in
               ("username", "realm", "nonce", "uri", "response",
                "algorithm", "qop", "nc", "cnonce", "opaque"))
    + r")" + _SP + r"*[=\uff1d])[^\r\n]*"
    r"|" + _QSEG_GATED + r"[^\r\n]*"
    r"|(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))"
    r"(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+[^\r\n]*)"
    # 加速学习35②同族: Digest"值"/Digest[值] 无分隔粘连
    r"|" + _QSEG_GATED + r"[^\r\n]*"
    r"|" + _BSEG_GATED + r"[^\r\n]*"
    r"|" + _SSEG_GATED + r"[^\r\n]*"
    + r"|" + _DSEG_GATED + r"[^\r\n]*"
    + r"|" + _ESEG_GATED + r"[^\r\n]*"
    + r"|" + _CSEG_GATED + r"[^\r\n]*"
    + r"|" + _WSEG_LONG_GATED + r"[^\r\n]*)")
_SCHEME_BARE_RE = _lazy_compile(
    _BND + r"(?:" + _fw("negotiate") + r"|" + _fw("ntlm")
    + r")(?:" + _Q + r"(?:" + _SP + r"*" + _SEP + r")+" + _SP
    + r"*" + _Q + r"|" + _SP + r"+" + _Q
    + r"|" + _STICK_OPENER + r"|(?=[A-Za-z0-9+/]))"
    r"(?=[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9_+/=]))"
    r"(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])"
    r"(?=[A-Za-z0-9+/]*\d)[A-Za-z0-9+/]+={0,2}"
    r"(?:\\u002[27]|\\?[\"'`\u201d\u2019]|" + _BCLOSE_LIT
    + r"|" + _BCLOSE_ESC + r")?"
    r"[A-Za-z0-9_-]*"
    r"|" + _BND + _fw("token") + _SP
    + r"+(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))"
    r"(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+"
    # Token[值] 括号粘连 (引号粘连由 _SECRET_KV_QUOTE_RE 键形盖)
    r"|" + _BND + _NORMAL_KV_GUARD + _fw("token") + _STICK_OPENER
    + r"(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))"
    r"(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+(?:"
    + _BCLOSE_LIT + r"|" + _BCLOSE_ESC + r")?"
    # 加速学习36④: jwt 空格/无分隔长含数字串 (jwt 校验失败/
    # jwt expired 照显, 括号/分隔粘连由凭据键值门盖)
    r"|" + _BND + _fw("jwt") + r"(?:" + _SP + r"+"
    r"|(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))"
    r"(?=[A-Za-z0-9_.\-]*\d))"
    r"(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))"
    r"(?=[A-Za-z0-9_.\-]*\d)[A-Za-z0-9_.\-]+")
# 加速学习36①同族: 凭据键/头名无分隔长含数字串粘连
# (tokenabcXYZ123456/secretabcXYZ123456, bearer/jwt 同门;
# tokenCount=3/passwordPolicy 照显)。
_STICK_LONG_RE = _lazy_compile(
    r"(?i)" + _BND + _NORMAL_KV_GUARD + r"(" + "|".join(_fw(w) for w in
        ("token", "secret", "password", "passwd", "auth",
         "credential", "credentials", "session", "otp", "totp",
         "apikey", "jwt", "signature", "hmac", "passphrase",
         "authorization", "cookie", "digest", "sessionToken",
         "accessToken", "refreshToken", "idToken", "secretKey",
         "apiKey", "clientSecret", "privateKey", "authToken",
         "bearerToken", "csrfToken", "appSecret", "signingKey",
         "encryptionKey", "masterKey", "sessionId",
         "www-authenticate", "database-url",
         "connection-string")) + r")"
    r"(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))"
    r"(?=[A-Za-z0-9_.\-]*\d)[A-Za-z0-9_.\-]+")
# 36返工H: 复数键/头 camel 键走值门 (signatures/jwts/hmacs/
# passphrases 及 tokens/secrets/passwords/sessions/cookies 同族,
# wwwAuthenticate/proxyAuthenticate/proxyAuthorization/setCookie,
# camel 复数 sessionTokens)——值含数字或 >=8 位连续字母数字才遮,
# signatures=enabled/signatures policy/jwts expired/
# wwwAuthenticate=Bearer 照显, signatures=2 数字门遮属既有口径
# (token=3 同)。proxy-authorization 空格裸门值同遮 (刑部探针形;
# www-authenticate/proxy-authenticate 空格裸值照显既有口径不变)。
# 36返工3H: 值门键改生成式, 不逐键策展——词干 (可独立) / 前缀
# (须接头段) / 服务名 (须接 url/uri/connection/conn/dsn) × 头段
# (token/cookie/header/signature/value/url/uri/string/conn/…)
# × 尾段 (Values/Headers/Urls/… 至多两段) × 复数尾 s/es, 段间
# 分隔 (snake/kebab/dot/空格/Unicode 分隔段) 可有可无, camel/
# 全小写/分隔形自动同认: authorizationHeaderValues/dbUrls/
# connStrs/database_connection_urls/session_cookie_values/
# mariadb_uri/cacheUrl/queue_url/brokerUrl/oracle_url/jdbcUrl/
# connStrings/dbConnection 及同族 (kafkaUrls/secretKeyValues/
# redis_connection_urls…) 一并生成。值门口径不变: 值含数字或
# >=8 位连续字母数字才遮, dbUrls=primary/connStrs=primary/
# authorizationHeaderValues=enabled/cacheUrl=primary/
# oracle_url=primary 照显; callbackUrl/redirectUrl 非服务名/
# 前缀不生成照显; 方案名/状态词段豁免同值门 (wwwAuthenticate=
# Bearer/signatures=enabled 照显)。通用前缀 (user/account/app…)
# 只接凭据头段, userId/accountId 等数值 id 讨论不生成。
# 加速学习37①②③: 尾段扩 id (tokenIds/secretIds/apiKeyIds/
# credentialIds/authIds 及 snake/camel/双尾段同生成, 值门不变
# =primary/=enabled 照显, tokenId=primary 锁死照显; 通用 camel
# 复数尾段不扩 Id 防 userIds/deviceIds 数值 id 误伤); 通用前缀
# 扩 id/oidc 只接凭据头段 (id_token_values/idTokenValues/
# oidc_token_values 同生成, idUrl/idHeader/idValue 不生成照显);
# 服务名扩 solr/memcache/rabbit/s3/gcs (×url/uri/connection/
# conn/dsn 及复数同生成, =primary/=enabled/localhost:端口照显,
# solrCore/rabbitQueue/s3Bucket 等非 url 头段不生成照显)。
# 值门键 JSON 引号键形同认 ("tokenIds":"值" 遮/"tokenIds":
# "primary" 照显, 键后引号+键值分隔, 全值门键同病同修)。
_GATED_STEM_WORDS = ("signature", "jwt", "hmac", "passphrase",
                     "token", "secret", "password", "passwd",
                     "session", "cookie", "dsn", "otp", "totp",
                     "passcode", "authorization",
                     "authentication", "credential",
                     "credentials", "creds", "auth")
_GATED_STEM = "|".join(_fw(w) for w in _GATED_STEM_WORDS)
_GATED_PREFIX_WORDS = ("access", "api", "csrf", "bearer",
                       "refresh", "database", "connection",
                       "conn", "db", "private", "client",
                       "signing", "encryption", "webhook",
                       "oauth", "salt", "hash", "verification",
                       "mfa")
_GATED_PREFIX = "|".join(_fw(w) for w in _GATED_PREFIX_WORDS)
_GATED_PREFIX2_WORDS = ("user", "account", "service", "admin",
                        "login", "master", "app", "shared",
                        "license", "product", "activation",
                        "ssh", "gpg", "pgp", "id", "oidc")
_GATED_PREFIX2 = "|".join(_fw(w) for w in _GATED_PREFIX2_WORDS)
_GATED_HEAD_WORDS = ("token", "secret", "password", "passwd",
                     "cookie", "header", "signature", "value",
                     "key", "auth", "credential", "credentials",
                     "session", "url", "uri", "string", "str",
                     "conn", "connection", "dsn", "hash", "salt",
                     "code", "authenticate", "authorization",
                     "passphrase", "jwt", "hmac", "otp", "totp",
                     "passcode")
_GATED_HEAD = "|".join(_fw(w) for w in _GATED_HEAD_WORDS)
_GATED_HEAD2_WORDS = ("token", "secret", "password", "passwd",
                      "credential", "credentials", "key",
                      "auth", "session", "cookie", "passphrase",
                      "signature", "hash", "salt", "code")
_GATED_HEAD2 = "|".join(_fw(w) for w in _GATED_HEAD2_WORDS)
_GATED_SERVICE_WORDS = ("redis", "postgres", "postgresql",
                        "mysql", "mariadb", "mongodb", "mongo",
                        "sqlite", "oracle", "elasticsearch",
                        "elastic", "jdbc", "amqp", "cache",
                        "queue", "broker", "kafka", "rabbitmq",
                        "memcached", "cassandra", "mssql",
                        "sqlserver", "cockroachdb", "clickhouse",
                        "snowflake", "dynamodb", "influxdb",
                        "neo4j", "couchdb", "arangodb", "etcd",
                        "zookeeper", "nats", "pulsar", "activemq",
                        "smtp", "ldap", "ftp", "supabase",
                        "firestore", "turso", "pg", "solr",
                        "memcache", "rabbit", "s3", "gcs")
_GATED_SERVICE = "|".join(_fw(w) for w in _GATED_SERVICE_WORDS)
_GATED_SUFFIX_WORDS = ("value", "header", "url", "uri", "string",
                       "str", "token", "cookie", "signature",
                       "hash", "salt", "connection", "conn",
                       "dsn", "auth", "secret", "password",
                       "key", "session", "credential", "code",
                       "passphrase", "jwt", "hmac", "list",
                       "array", "set", "map", "items",
                       "entries", "id")
_GATED_SUFFIX = "|".join(_fw(w) for w in _GATED_SUFFIX_WORDS)
# 加速学习38: 任意词后缀/键前置段/服务名前缀段生成式扩 (37残余
# 可闭项)——值门不变 (=primary/=enabled/localhost:端口照显),
# 元数据尾段排除 (tokenIdsCount=3/sessionTimeout=3600/
# token_type/token_status 照显, DeepSeek 采 total/size/ttl/
# limit/offset/index 并入既有 count/policy/type/name/length/
# expiry/age/version/mode/status/enabled/file 表); 任意段有界
# (前置1-3段/分隔后缀1-3段/camel后缀1-3段/服务段1段) 防回溯。
# _META_WORDS/_META/_META_CAP 定义在 _STATUS 后 (38返工守卫共用)。
# 任意段分隔只认 _ . - (含全角/转义形), 不用 _SEGCH 宽标点类:
# 宽类会把 JSON 引号冒号吃成段分隔 (solr_url":"localhost 误遮)。
_ARB_SEP = (r"(?:[_.\-＿．－]"
            r"|\\u(?:005[fF]|002[deDE]|ff3[fF]|ff0[deDE]))+")
_ARB_SEG = (_ARB_SEP + r"(?!(?:" + _META + r")"
            r"(?![A-Za-z\uff21-\uff3a\uff41-\uff5a]))"
            + _LETTER + _ALNUM_FW + r"*")
_CAP_ARB = (r"(?!(?:" + _META_CAP + r")"
            r"(?![a-z\uff41-\uff5a]))"
            + _UPPER_CH + _LOWER_RUN)
# 38返工3全大写段: EXTRA/CLOUD/CLUSTER 类段 (Upper{2,}+LowerRun,
# 元数据全大写 COUNT/STATUS 同排除, 前端同构); 链尾/中间段与
# 服务中间段共用 (tokenIdsEXTRA/solrCloudUrlEXTRA/
# solrCLOUDUrlExtra 双端同遮, =primary/元数据尾照显不变)。
# 元数据段字面表 (Cap/全大写/小写形, 紧凑防 _META_CAP fw 展开
# 在多段生成式中重复致正则编译膨胀; 全角/转义元数据段按非
# 元数据段安全侧遮, ASCII 元数据尾/残余口径不变, 前端同构)。
_META_CAP_LIT = "|".join(
    [w.capitalize() for w in _META_WORDS]
    + [w.upper() for w in _META_WORDS])
_META_LIT = "|".join(_META_WORDS)
_CAPS_ARB = (r"(?!(?:" + _META_CAP_LIT + r")"
             r"(?![a-z\uff41-\uff5a]))"
             + _UPPER_CH + r"{2,}" + _LOWER_RUN)
_CAPS_ANY = _UPPER_CH + r"{2,}" + _LOWER_RUN
# 38返工①②: 任意段链改「中间段任意、仅尾段非元数据」(原每段
# 排除, tokenIdsCountExtra/token_count_extra 夹元数据段漏遮);
# 总段数仍 1-3 有界。尾段后禁再接元数据段, 防短链只吃前段+
# 值门吞尾段误遮 token_extra_count=3/tokenIdsExtraCount=3。
# Cap 段容可选数字 (基底与链间 tokens2Extra、段间
# tokenIdsExtra2Backup, 全角数字同口径); 混合链容分隔/Cap
# 段混排 (tokenIdsCount_extra/token_extraCountBackup)。
_ARB_SEG_ANY = _ARB_SEP + _LETTER + _ALNUM_FW + r"*"
_META_NEXT = (r"(?!(?:[0-9\uff10-\uff19]*(?-i:" + _META_CAP + r")"
              r"(?![a-z\uff41-\uff5a])|" + _ARB_SEP
              + r"(?:" + _META + r")"
              r"(?![A-Za-z\uff21-\uff3a\uff41-\uff5a])))")
_ARB_CHAIN = (r"(?:(?:" + _ARB_SEG_ANY + r"){0,2}" + _ARB_SEG
              + _META_NEXT + r")")
_CAP_SEG_ANY = (r"(?-i:[0-9\uff10-\uff19]*(?:"
                + _CAPS_ANY + r"|" + _UPPER_CH
                + _LOWER_RUN + r"))")
_CAP_SEG_FINAL = (r"(?-i:[0-9\uff10-\uff19]*(?:"
                  + _CAPS_ARB + r"|" + _CAP_ARB + r"))")
_CAP_CHAIN = (r"(?:(?:" + _CAP_SEG_ANY + r"){0,2}" + _CAP_SEG_FINAL
              + _META_NEXT + r")")
_MIXED_CHAIN = (r"(?:(?:" + _ARB_SEG_ANY + r"|" + _CAP_SEG_ANY
                + r"){0,2}(?:" + _ARB_SEG + r"|" + _CAP_SEG_FINAL
                + r")" + _META_NEXT + r")")
_PREFIX_SEG = r"(?:(?:" + _LETTER + _ALNUM_FW + r"*)" + _ARB_SEP + r"){1,3}"
_SEGOPT = r"(?:" + _SEGCH + r")?"
_PLURAL = r"(?:" + _fw("es") + r"|" + _fw("s") + r")?"
# www/proxy-authenticate 分隔形空格裸值照显既有口径 (残余明标),
# 单独走无空格段的值门正则; camel 连写形与 proxy-authorization
# 分隔形空格裸值同遮不变。
_GATED_CORE_WWWSEG = (
    r"(?:" + "|".join(_fw(w) for w in ("www", "proxy")) + r")"
    + _SEGCH + _fw("authenticate"))
# 38服务名前缀段: 服务名+任意一段 (solrcloud_url/solr_cloud_url/
# solrCloudUrl/rediscluster_url) 再接 url 头段; solrCore 非 url
# 头段不生成照显不变, =primary/localhost:端口照显靠值门。
# 38返工2①: 中间段补非元数据 Cap 段 (solrCloudUrlExtra/
# redisCluster2UrlCountExtra/solr2CloudUrlExtra +任意后缀链,
# Cap 段尾数字入 LowerRun); 元数据 Cap 段排除保
# solrCountUrlExtra 服务名+元数据段+url 残余口径 (前端同构,
# iu 正则 Cap 类大小写不敏感亲核不误吃正常形见返工2报告)。
# 38返工3选A扩修: 服务中间段 1-2 段 (至少一段非元数据:
# solrCloudClusterUrlExtra/redisClusterNodeUrlExtra/
# solr_cloud_cluster_url_extra/solrCloud_clusterUrlExtra/
# solrcloudClusterUrlExtra/solrCountCloudUrlExtra/
# solrCloudCountUrlExtra 双端同遮; 单段元数据
# solrCountUrlExtra/solr_count_url 残余照显不变), 段形含
# 小写粘连/Cap/全大写/分隔混排; 头段扩 endpoint/host
# (solrEndpointExtra/solrCloudHostExtra 同遮, 服务锚定,
# callbackEndpointExtra/homepageEndpoint 不生成照显,
# =primary/localhost/元数据尾照显靠值门/守卫, 前端同构)。
_ARB_META_SEG = (_ARB_SEP + r"(?:" + _META_LIT + r")"
                 r"(?![A-Za-z\uff21-\uff3a\uff41-\uff5a])"
                 + _ALNUM_FW + r"*")
_CAP_META_SEG = (r"(?:" + _META_CAP_LIT + r")"
                 r"(?![a-z\uff41-\uff5a])" + _LOWER_RUN)
_MID_CAP_ARB = (r"(?!(?:" + _META_CAP_LIT + r")"
                r"(?![a-z\uff41-\uff5a]))"
                + _UPPER_CH + _LOWER_RUN)
_MID_ARB_SEG = (_ARB_SEP + r"(?!(?:" + _META_LIT + r")"
                r"(?![A-Za-z\uff21-\uff3a\uff41-\uff5a]))"
                + _LETTER + _ALNUM_FW + r"*")
_MID_SEG = (r"(?:[a-z\uff41-\uff5a]"
            r"[a-z0-9\uff41-\uff5a\uff10-\uff19]*"
            r"|(?-i:" + _CAPS_ARB + r"|" + _MID_CAP_ARB
            + r")|" + _MID_ARB_SEG + r")")
_MID_META_SEG = (r"(?:(?-i:" + _CAP_META_SEG + r")|"
                 + _ARB_META_SEG + r")")
_SERVICE_MIDDLE = (r"(?:" + _MID_SEG + r"(?:"
                   + _MID_SEG + r"|" + _MID_META_SEG + r")?"
                   r"|" + _MID_META_SEG + _MID_SEG + r")")
_SERVICE_HEAD_WORDS = ("url", "uri", "connection", "conn",
                       "dsn", "endpoint", "host")
_GATED_SERVICE_CORE = (
    r"(?:" + _GATED_SERVICE + r")[0-9\uff10-\uff19]*"
    r"(?:" + _SERVICE_MIDDLE + r")?"
    + _SEGOPT + r"(?:" + "|".join(_fw(w) for w in
                                  _SERVICE_HEAD_WORDS) + r")")
# 38返工3小写/全大写粘连前置服务 (mysolrUrlExtra/
# mysolrUrl 基底, camel 前置分支单处盖任意段链可选形,
# MYSOLRUrlExtra, camel 前置 prodSolrUrl 同族; xtokenIds
# 粘连词干照显口径不扩, 前端同构)。
_GATED_GLUED_SERVICE = (
    r"(?:[a-z\uff41-\uff5a]"
    r"[a-z0-9\uff41-\uff5a\uff10-\uff19]*?"
    r"|(?-i:[A-Z\uff21-\uff3a]{2,}?))"
    + _GATED_SERVICE_CORE)
_GATED_CORE = (
    r"(?:" + "|".join(_fw(w) for w in ("www", "proxy")) + r")"
    + _SEGOPT + _fw("authorization")
    + r"|(?:" + "|".join(_fw(w) for w in ("www", "proxy")) + r")"
    + _fw("authenticate")
    + r"|" + _fw("set") + _SEGOPT + _fw("cookie")
    + r"|" + _fw("session") + _SEGOPT + _fw("id")
    # 38返工2②: 词干/前缀与头段间容可选数字串全角同口径
    # (token2Ids/secret2Values/api2Key/db2Urls/token2_ids/
    # token_2_ids +任意后缀链双端同遮, 不再粘连长串只遮键头
    # 漏真值; token2IdsCount=3/secret2ValuesCount=3 元数据尾
    # 与 =primary 值门照显, user2IdsExtra 非词干/头段不生成)。
    + r"|(?:" + _GATED_STEM + r")[0-9\uff10-\uff19]*(?:"
    + _SEGOPT + r"[0-9\uff10-\uff19]*(?:" + _GATED_HEAD + r"))?"
    + r"|(?:" + _GATED_PREFIX + r")[0-9\uff10-\uff19]*"
    + _SEGOPT + r"[0-9\uff10-\uff19]*(?:" + _GATED_HEAD + r")"
    + r"|(?:" + _GATED_PREFIX2 + r")[0-9\uff10-\uff19]*"
    + _SEGOPT + r"[0-9\uff10-\uff19]*(?:" + _GATED_HEAD2 + r")"
    + r"|" + _GATED_SERVICE_CORE)
def _gated_key(core):
            # 37返工②: 尾段不设上限 (三/四/五尾段同遮,
            # =primary/=enabled 照显靠值门; 性能压测见返工报告)
    return (r"(?:" + core + r")" + _PLURAL
            + r"(?:" + _SEGOPT + r"(?:" + _GATED_SUFFIX + r")"
            + _PLURAL + r"){0,}" + _PLURAL)


_GATED_KEY = _gated_key(_GATED_CORE)
_GATED_KEY_WWWSEG = _gated_key(_GATED_CORE_WWWSEG)
# 38任意词后缀 camel 形基底: 复数/带尾段/服务 url 键 + Cap 任意段
# (tokenIdsExtra/tokensExtra/dbUrlsExtra/solrUrlExtra), 裸词干
# camel 后缀不扩 (sessionTimeout/tokenType/authMode 元数据照显,
# tokenExtra 维持残余); camel 前置段 prodSolrUrl/myTokenIds/
# prodSecretValues (homepageUrl/callbackUrl 非服务/词干不生成)。
_GATED_KEY_PLURAL = (r"(?:" + _GATED_CORE + r")"
                     + r"(?:" + _fw("es") + r"|" + _fw("s") + r")"
                     + r"(?:" + _SEGOPT + r"(?:" + _GATED_SUFFIX
                     + r")" + _PLURAL + r"){0,}" + _PLURAL)
_GATED_KEY_SUFFIXED = (r"(?:" + _GATED_CORE + r")" + _PLURAL
                       + r"(?:" + _SEGOPT + r"(?:"
                       + _GATED_SUFFIX + r")" + _PLURAL
                       + r"){1,}" + _PLURAL)
# 38返工2②同病: 裸词干+数字+任意段链 (token2Extra/
# password2CountExtra/token2CountExtra) 与裸词干+元数据段+
# 数字+任意段链 (tokenCount2Extra)——数字为必需条件, 裸词干
# camel 任意后缀 tokenExtra/tokenCountExtra 残余照显不变;
# 元数据尾 token2Count=3/tokenCount2=3 与值门
# tokenCount2Extra=primary 照显 (前端同构)。
_GATED_CAMEL_DIGIT = (
    r"(?:(?:" + _GATED_STEM + r")[0-9\uff10-\uff19]+"
    r"|(?:" + _GATED_STEM + r")(?-i:" + _META_CAP + r")"
    + _PLURAL + r"[0-9\uff10-\uff19]+)")
# 38返工3单数完整键+任意段: 前缀/通用前缀/词干+头段完整键
# (apiKeyExtra/api2KeyExtra/dbUrlExtra/dbUrl2Extra/
# private2KeyExtra/secretKeyExtra/tokenIdExtra/
# sessionIdExtra/setCookieExtra) +任意段链1-3双端同遮;
# 裸词干 tokenExtra/tokenCountExtra 残余、元数据尾
# apiKeyCount=3/dbUrlCount=3、值门 =primary/=enabled/
# localhost 照显不变; 通用前缀只接凭据头段保
# userIdExtra/clientIdExtra 照显 (前端同构)。
_GATED_KEY_SINGULAR = (
    r"(?:(?:" + _GATED_PREFIX + r")[0-9\uff10-\uff19]*"
    + _SEGOPT + r"[0-9\uff10-\uff19]*(?:"
    + _GATED_HEAD + r")"
    + r"|(?:" + _GATED_PREFIX2 + r")[0-9\uff10-\uff19]*"
    + _SEGOPT + r"[0-9\uff10-\uff19]*(?:"
    + _GATED_HEAD2 + r")"
    + r"|(?:" + _GATED_STEM + r")[0-9\uff10-\uff19]*"
    + _SEGOPT + r"[0-9\uff10-\uff19]*(?:"
    + _GATED_HEAD + r"|" + _fw("id") + r")"
    + r"|" + _fw("set") + _SEGOPT + _fw("cookie")
    + r"|" + _fw("session") + _SEGOPT + _fw("id") + r")")
_GATED_CAMEL_SUFFIX = (r"(?:(?:" + _GATED_KEY_PLURAL + r")|(?:"
                       + _GATED_KEY_SUFFIXED + r")|(?:"
                       + _GATED_SERVICE_CORE + r")" + _PLURAL
                       + r"|" + _GATED_KEY_SINGULAR
                       + r"|" + _GATED_CAMEL_DIGIT + r")"
                       + _MIXED_CHAIN)
# 38返工①同病: camel 前置基底后容任意段链 (prodSecretValues
# CountExtra/prodSolrUrlStatusExtra), 前置+裸词干+任意段链
# (prodTokenExtra/prodTokenCountExtra; 元数据尾 prodTokenCount
# =3 链尾排除照显)。服务名裸段不扩 (prodSolrCore 照显)。
_GATED_CAMEL_PREFIX = (
    _LETTER + _LOWER_RUN
    + r"(?:(?-i:" + _UPPER_CH + r")" + _LOWER_RUN + r")*?"
    # 38返工2①: camel 前置服务分支补可选非元数据中间 Cap 段
    # (prodSolrCloudUrlExtra/myRedisClusterUrlExtra, 段前/段尾
    # 数字同容; prodSolrCountUrlExtra 残余、prodCallbackUrl/
    # homepageUrl 非服务名不生成照显, 前端同构)。
    # 38返工3: camel 前置服务中间段1-2段/头段扩
    # Endpoint/Host (prodSolrCloudClusterUrlExtra/
    # prodSolrCloudEndpointExtra, 单段元数据残余不变),
    # 单数完整键 Cap 形 (prodApiKeyExtra/prodDbUrlExtra/
    # prodPrivate2KeyExtra/prodTokenIdExtra/
    # prodSetCookieExtra, prodUserIdExtra 照显), 前端同构。
    + r"(?:(?:(?:" + "|".join(_fwcap(w)
                           for w in _GATED_SERVICE_WORDS) + r")"
    + r"[0-9\uff10-\uff19]*(?:" + _SERVICE_MIDDLE + r")?"
    + r"(?:" + "|".join(_fwcap(w) for w in
                        _SERVICE_HEAD_WORDS) + r")"
    # 单数完整键 Cap 形字面表紧凑 (fwcap 展开致编译膨胀;
    # 全角/转义形由单数完整键 fw 基底盖, 前端同构)。
    + r"|(?:(?:"
    + "|".join([w.capitalize() for w in _GATED_PREFIX_WORDS]
               + ["API", "DB", "CSRF", "MFA", "OAuth"])
    + r")[0-9\uff10-\uff19]*(?:"
    + "|".join([w.capitalize() for w in _GATED_HEAD_WORDS]
               + ["URL", "URI", "DSN", "JWT", "HMAC", "OTP",
                  "TOTP"]) + r")"
    + r"|(?:"
    + "|".join([w.capitalize() for w in _GATED_PREFIX2_WORDS]
               + ["SSH", "GPG", "PGP", "ID", "OIDC"])
    + r")[0-9\uff10-\uff19]*(?:"
    + "|".join(w.capitalize() for w in _GATED_HEAD2_WORDS)
    + r")"
    + r"|(?:"
    + "|".join(w.capitalize() for w in _GATED_STEM_WORDS)
    + r")[0-9\uff10-\uff19]*(?:Id|ID)"
    + r"|SetCookie)"
    + r"|(?:" + "|".join(_fwcap(w)
                         for w in _GATED_STEM_WORDS) + r")"
    + r"(?:(?:" + "|".join(_fwcap(w)
                           for w in _GATED_SUFFIX_WORDS) + r")"
    + _PLURAL + r"){1,3}"
    + r"|(?:" + "|".join(_fwcap(w)
                         for w in _GATED_STEM_WORDS) + r")"
    + r"(?:" + _fw("es") + r"|" + _fw("s") + r"))"
    + r"(?:" + _MIXED_CHAIN + r")?"
    + r"|(?:" + "|".join(_fwcap(w)
                         for w in _GATED_STEM_WORDS) + r")"
    + _MIXED_CHAIN
    + r"|" + _GATED_GLUED_SERVICE + _PLURAL
    + r"(?:" + _MIXED_CHAIN + r")?" + r")")
# camel 复数尾段生成式扩 Url/Uri (callbackUrls 走值门,
# =primary 照显; callbackUrl 单数非值门键照显不变)
_GATED_SUFFIX_CAP = (_SENS_SUFFIX_CAP + r"|"
                     + "|".join(_fwcap(w) for w in ("Url", "Uri")))
_GATED_KEY_RE = _lazy_compile(
    r"(?i)" + _BND + _NORMAL_KV_GUARD + r"(" + _GATED_KEY
    # 38键前置段 prod_solr_url/env_prod_tokenIds + 分隔任意后缀
    # token_extra/solr_url_backup (38返工①链尾元数据排除)
    + r"|" + _PREFIX_SEG + _GATED_KEY
    + r"(?:" + _ARB_CHAIN + r")?"
    + r"|" + _GATED_KEY + _ARB_CHAIN
    + r"|(?-i:" + _GATED_CAMEL_SUFFIX + r")"
    + r"|(?-i:" + _GATED_CAMEL_PREFIX + r")"
    # 38返工①同病: 分隔前置+camel/混合任意段链
    # (prod_tokenIdsCountExtra/env_prod_tokenIdsCountExtra)
    + r"|(?-i:" + _PREFIX_SEG + _GATED_KEY + _MIXED_CHAIN + r")"
    + r"|(?-i:(?!" + _fw("public") + _fwcap("Key") + r")"
    + _LETTER + _LOWER_RUN
    + r"(?:(?-i:" + _UPPER_CH + r")" + _LOWER_RUN + r")*?"
    r"(?:" + _GATED_SUFFIX_CAP + r")" + _fw("s")
    + r"(?:(?:" + _TAIL_WORD_CAP + r"))*)"
    + r")(?:" + _SEGCH + r"(?:" + _TAIL_WORD + r"))*"
    r"(?:(?:" + _SP + r"*" + _Q + _SP + r"*" + _SEP + r")+" + _SP + r"*"
    + _SEG_CORE_VALUE_GATED
    + r"|" + _SP + r"+" + _SEG_CORE_VALUE_GATED
    + r"|" + _DSEG_VALUE_GATED + r"|" + _ESEG_VALUE_GATED
    + r"|" + _BSEG_VALUE_GATED + r"|" + _SSEG_VALUE_GATED
    + r"|" + _QSEG_VALUE_GATED + r"|" + _CSEG_VALUE_GATED
    + r"|" + _WSEG_LONG_GATED + r")")
_GATED_KEY_WWWSEG_RE = _lazy_compile(
    r"(?i)" + _BND + _NORMAL_KV_GUARD + r"(" + _GATED_KEY_WWWSEG + r")"
    r"(?:" + _SEGCH + r"(?:" + _TAIL_WORD + r"))*"
    r"(?:(?:" + _SP + r"*" + _Q + _SP + r"*" + _SEP + r")+" + _SP + r"*"
    + _SEG_CORE_VALUE_GATED
    + r"|" + _DSEG_VALUE_GATED + r"|" + _ESEG_VALUE_GATED
    + r"|" + _BSEG_VALUE_GATED + r"|" + _SSEG_VALUE_GATED
    + r"|" + _QSEG_VALUE_GATED + r"|" + _CSEG_VALUE_GATED
    + r"|" + _WSEG_LONG_GATED + r")")
# URL 内嵌凭据: scheme 形任意 userinfo + 协议相对 //userinfo@host
# (加速学习30: 仅用户名形同遮蔽——@ 在首个 / 前即 userinfo, 与
# //host/path、//host/@user、//host?x=@y 可靠区分; userinfo 含
# 空格/?# 不算, 防 "// note @alice" 注释误伤; 前置 ASCII 词字符
# 或 / 不算协议相对起头, 防路径内 // 误伤; 返工2 非标准分隔符:
# scheme 后斜杠 0~2 个同遮——https:/user:pass@host、https:user@host
# 及编码形容错解析可还原, 代价 note:alice@host 类无空格冒号+@
# 形被遮属安全侧, https:host/path 无 @、时间/比例冒号照显;
# 返工3 正反混合斜杠同遮——scheme 分隔 :[/\\]{0,2}、协议相对
# [/\\]{2,} (https:/\\/user@host、https:\\/user@host、
# /\\/user@host、\\/\\/user@host 及编码形, WHATWG 解析可还原
# userinfo), userinfo 字符类排除反斜杠防吞分隔符 (@ 在反斜杠
# 后是路径段形 https://some\\user@host 照显); 协议相对前置
# 反斜杠亦不算起头 (a\\/\\user@host 与 a//user@host 同口径照显,
# a\\\\/user@host 是 UNC 既有口径遮); https:\\host/path 无 @、
# \\/host/path、a\\/user@host 照显)
# 加速学习35: scheme 字母转义/全角斜杠 (htt\u0070s：／／user@host
# 类, scheme 锚定+@ 才遮, https：／／host／path 无 @ 照显);
# 协议相对双斜杠扩全角 (／／user@host 遮、／／host／path 照显)。
_URL_CRED_RE = _lazy_compile(
    r"((?<![A-Za-z0-9_])(?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|"
    + _LETTER_ESC + r")"
    r"(?:[A-Za-z0-9+.\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19]|"
    + _LETTER_ESC + r")*(?:[:：]|\\u(?:003[aA]|ff1[aA]))"
    + _SL + r"{0,2})"
    r"[^/\\／＼\s@\"']+@"
    r"|(?<![A-Za-z0-9_/\\／＼])(" + _SL + r"{2,})"
    r"[^/\\／＼\s@\"'?#]+@")
# 加速学习35①同族: JWT/bare key 前缀字母转义 (\u0065yJ…/
# s\u006b-…/AKI\u0041…), 精确大小写不扩异case/全角。
_JWT_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_])" + _esc("eyJ")
    + r"[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}"
    r"(?![A-Za-z0-9_])")
_BARE_KEY_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_])(?:" + _esc("sk") + r"-[A-Za-z0-9_\-]{8,}|"
    + _esc("gh") + r"(?:[pousr]|" + "|".join(
        _uesc(ord(c)) for c in "pousr") + r")_[A-Za-z0-9_\-]{8,}|"
    + _esc("github") + r"(?:_|\\u005[fF])" + _esc("pat")
    + r"(?:_|\\u005[fF])[A-Za-z0-9_\-]{8,})(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9])(?:" + _esc("AKIA") + r"|" + _esc("ASIA")
    + r")[A-Z0-9]{16}(?![A-Za-z0-9])")
# 返工3 引号内根路径混合分隔同遮: [/\\](home|…)[/\\]
# ("//home\\user\\file.txt"、"/\\home/user/file.txt"、
# "/home\\user/file.txt" 及编码形), 引号内 "//host/path"、
# "//home" (根后无分隔) 照显。加速学习31 引号内 tilde 分隔
# 扩 [/\\] ("~\\user\\file.txt"、"~user\\file.txt" 同遮,
# 与无引号 _TILDE_PATH_RE 同口径)
# 加速学习35③: 引号内全角斜杠/全角根名/弯引号对同遮
# ("／home／user／file"、"a／ｈｏｍｅ／user"、"／／host／path"
# 与 "//host/path" 同照显——根名锚定+根后分隔才剥)。
_QUOTED_INNER = (
    r"(?:(?:" + _SL + r")(?:" + _ROOT_ALL + r")(?:" + _SL + r")"
    r"|(?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|" + _LETTER_ESC
    + r")[:：]" + _SL
    + r"|[~～][A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a"
    r"\uff10-\uff19\uff3f\uff0e\uff0d]*" + _SL
    # 38窄豁免: 双反斜杠后须非引号/反斜杠/空白才算 UNC 内形,
    # 多重反斜杠转义 JSON 正常形 (\\"tokenIds\\":\\"primary\\")
    # 的 \\" 是转义引号不算路径; 真 UNC "\\server\share" 与
    # 转义 UNC "\\\\server\\share" (后一对 \\ 后接字母) 同遮。
    + r"|[\\＼]{2}(?=[^\s\"'“”‘’\\＼,}\]]))")
_QUOTED_PATH_RE = _lazy_compile(
    r"([\"'])[^\"']*" + _QUOTED_INNER + r"[^\"']*\1"
    r"|[“‘][^“”‘’]*" + _QUOTED_INNER + r"[^“”‘’]*[”’]")
# 加速学习31 observe 六形之根路径成包 (刑部终复核2 优先序
# 1~3): 无引号根路径起头分隔扩正反/混合形——\\home\\user、
# /home\\user、\\/home\\user、/\\home\\user、\\tmp\\file、
# /tmp\\file、\\var\\log\\file 及编码形同遮, 根名表锚定防
# 误伤普通反斜杠文本 (a\\b、\\\\ 表示反斜杠照显)。口径:
# home/Users 须根后分隔 (一个以上正反混合) + 用户段
# (/home 裸形、\\home 裸形照显, 前端 /home 裸形遮属既有
# 宽口径); 其余根 /tmp 裸形维持既有遮蔽, \\tmp 裸形与
# \\/tmp 裸形照显 (反斜杠起头须根后分隔才算路径, 防
# "\\tmp 表示转义" 类正常句误伤)。前置词字符/点/斜杠/
# 反斜杠不算起头: //home/user/key (协议相对 host 段形,
# 30 锁死照显)、a/home/user、a\\home\\user 照显不变,
# 引号内嵌形由 _QUOTED_PATH_RE 整段剥不变。
# 加速学习32 (31 残余/explore 双端对齐): 根名大小写不敏感
# 对齐前端 i 旗 (\HOME\user、/HOME/user、/HoMe/user 及编码形
# 遮蔽, 代价 /Data/ 类大写根名路由同遮属安全侧, 前端既有
# 口径); 点/连字符前置 home/Users 形遮蔽 (.\home\user\file、
# ./home/user/file、-/home/user/file、--/home/user/file,
# 根名锚定+须用户段, ./data/x.json、./homework/file、
# -/homework/file、a-/home/user 照显); 裸根对齐前端 (/home、
# /Users、/home\\、\home\\、\/home\ 遮蔽, \home、\/home、
# /\home、//home 裸形照显锁口径不变, example.com/home 前置
# 词字符照显)。
# 加速学习35③: 起头/根后分隔扩全角斜杠、根名 _fw (全角/混写/
# 字母转义)、点/连字符前置扩全角 ．/－、裸根尾随标点扩全角
# 等价标点; 访问／home页面 (根后中文无分隔) 照显不变,
# ／／home／user 协议相对形照显、／＼home＼user 混合形遮。
_BARE_END = r"(?=$|[\s\"',}\]:;)，。；：）】”’])"
_HOME_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])(?:(?:"
    + _SL + r"|" + _MIXSL + r")(?:" + _ROOT_HOME + r")"
    + _SL + r"+[^/\\／＼\s\"']+"
    r"|[.．](?:" + _SL + r"|" + _MIXSL + r")(?:" + _ROOT_HOME
    + r")" + _SL + r"+[^/\\／＼\s\"']+"
    r"|[-－]+(?:" + _SL + r"|" + _MIXSL + r")(?:" + _ROOT_HOME
    + r")" + _SL + r"+[^/\\／＼\s\"']+"
    r"|" + _SLF + r"(?:" + _ROOT_HOME + r")(?:"
    + _SL + r"+" + _BARE_END + r"|" + _BARE_END + r")"
    r"|(?:[\\＼]|" + _MIXSL + r")(?:" + _ROOT_HOME + r")"
    + _SL + r"+" + _BARE_END + r")"
    + _TAIL)
# 加速学习32: 其余根名同步大小写不敏感; 双正斜杠+根名+反斜杠
# 形遮蔽 (//home\user\file、//tmp\file、///home\user 及编码
# 形, 反斜杠尾段非协议相对 URL 形; //home/user/key、
# //host/path、//host/@user 正斜杠形照显锁口径不变,
# //host\path 根名表外照显)。
# 加速学习35③: 其余根同 home 全角化 (／tmp／file、/ｔｍｐ/file、
# ／／tmp＼file 遮; ／／host／path、中文／英文 照显)。
_ABS_PATH_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])(?:"
    + _SLF + r"(?:" + _ROOT_OTHER + r")(?:"
    + _SL + r"[^\s\"',}\]]*|(?=\s|$|[\"',}\]，。；：）】”’]))"
    r"|(?:[\\＼]|" + _MIXSL + r")(?:" + _ROOT_OTHER + r")"
    + _SL + r"[^\s\"',}\]]*"
    r"|" + _SLF + r"{2,}(?:" + _ROOT_ALL + r")"
    + _SLB + r"[^\s\"',}\]]*)" + _TAIL)
# 加速学习35: 盘符字母转义/全角斜杠 (Ｃ：＼Users、C：／Users、
# \u0043:\Users 遮; C：盘说明无分隔照显)。
_WIN_PATH_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|"
    + _LETTER_ESC + r")[:：]" + _SL + r"[^\s\"',}\]]*"
    r"(?: [^\s\"',}\]]+" + _SLB + r"[^\s\"',}\]]*)*")
# UNC 含空格尾段续剥 (返工2-4): 空格后须再跟 \段 才续 (与 _TAIL
# 同口径防吞后文); 含 \\?\UNC\ 扩展前缀与服务器名含空格形。
# 加速学习31 observe 六形之混合 UNC (刑部终复核2 末位定口径):
# 混合起头 \\/ 或 /\\ 只认三段形 \\/seg\\seg[/\\]seg
# (\\/server\\share\\file.txt、/\\server\\share\\file.txt、
# \\/server\\share/file.txt、含空格共享名 \\/server\\my
# share\\file.txt 及编码形同遮); 两段形 \\/host\\path、
# /\\host\\path、\\/host/path 与已锁正常例同前缀无根名锚点,
# 保持照显明标残余口径 (三段与两段边界为取舍, 非漏检:
# 两段形不含共享后路径)。前置词字符/点/斜杠/反斜杠不算
# 混合起头 (a\\/server\\share\\file 照显, 与 a//user@host
# 同口径); \\\\server\\share 既有 UNC 不变。
# 加速学习32: 混合 UNC 三段形分隔序扩 \/seg/seg\seg 与
# /\seg/seg\seg (后段分隔含反斜杠才算混合形, 含空格共享名
# \/server/my share\file 同遮); \/seg/seg/seg 全正斜杠与
# 已锁 \/host/path/file 同形照显, 两段形照显残余口径不变。
# 加速学习35③: UNC 全角平移 (＼＼server＼share＼file、
# ／＼server＼share＼file 三段混合遮; ／＼host＼path 两段混合
# 与 ASCII 同照显残余口径不变)。
_UNC_PATH_RE = _lazy_compile(
    # 38窄豁免同 _QUOTED_INNER: \\ 后接引号/反斜杠是多重转义
    # JSON 引号形 (\\\\"primary\\\\") 不算 UNC 起头; 真 UNC
    # \\server\share、\\?\UNC\server、转义 \\\\server 同遮。
    r"[\\＼]{2}(?=[^\s\"'“”‘’\\＼,}\]])[^\s\"',}\]]+"
    r"(?: +[^\s\"',}\]\\＼]+[\\＼][^\s\"',}\]]*)*"
    r"|(?<![A-Za-z0-9_/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])" + _MIXSL
    + r"[^\s\"',}\]]*[\\＼][^\s\"',}\]]*"
    r"(?:" + _SL + r"[^\s\"',}\]]*"
    r"| +[^\s\"',}\]\\＼]+[\\＼][^\s\"',}\]]*)"
    r"|(?<![A-Za-z0-9_/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])" + _MIXSL
    + r"[^\s\"',}\]\\/／＼]+"
    r"(?:" + _SLF + r"[^\s\"',}\]\\/／＼]+"
    r"(?: +[^\s\"',}\]\\/／＼]+)?[\\＼]"
    r"|[\\＼][^\s\"',}\]\\/／＼]+"
    r"(?: +[^\s\"',}\]\\/／＼]+)?" + _SLF + r")"
    r"[^\s\"',}\]]*")
# 加速学习31 observe 六形之 tilde (优先序 4/6 + 前端对齐):
# ~\\user\\file 与 ~/user 同遮 (~ 后分隔正反同认), ~user\\file
# 尾段经 _TAIL 混分隔整剥不留 \\file; 裸 ~user 维持遮蔽
# (前端本批补齐对齐, 代价 ~beta 类字母起头 ~词被遮属安全侧,
# ~30 秒/1~2 数字形照显)
# 加速学习32: 数字起头 tilde 带分隔路径形对齐前端遮蔽
# (~30/path、~30\path 及编码形; ~30 秒/1~2/~30 裸形照显,
# 代价 ~30/天 类约数斜杠形同遮属安全侧, 前端既有口径)。
# 加速学习33 (32 explore 双端差形对齐, 安全侧): 非 ASCII
# 数字 tilde 路径形遮蔽——~\d 首位本为 Unicode Nd, 但后续
# 类原仅 ASCII, ~٣٠/path 第二位阿拉伯-印度数字断裂照显
# (前端通用分支遮), 后续类扩 \w (Unicode 词类, 与前端
# \p{L}\p{N}_ 同口径); ~٣٠秒/读~٣٠秒/a~٣٠秒/~٣٠ 无分隔
# 照显不误伤。同病全量自查: 前端通用 tilde 分支
# (?<![\w/.\-])~[^/\s\\]*[/\\] 形生产者原照显 (~中文/path、
# ~30秒/天), 补同形分支 (前置断言改 ASCII 口径与前端 JS
# \w 一致, a~中文/path/-~中文/path/./~中文/path 双端照显);
# 前端同批补 ~[/\\] 无断言分支对齐生产者 ~(?=[/\\])
# (a~/path 双端遮)。代价 ~30秒/天 类约数斜杠形同遮属
# 安全侧, 前端既有口径。
# 加速学习35③: 全角波浪 ～/全角斜杠平移 (～／user／file、
# ～user／file 遮; 好的～继续/约～30 秒/1～2 照显)。
_TILDE_PATH_RE = _lazy_compile(
    r"(?:[~～](?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|"
    + _LETTER_ESC + r")"
    r"[A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19"
    r"\uff3f\uff0e\uff0d]*"
    r"|[~～](?=" + _SL + r")"
    r"|[~～]\d[\w.\-]*" + _SL + r"[^\s\"',}\]]*"
    r"|(?<![A-Za-z0-9_/.\-／．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])[~～][^\s/\\／＼]*"
    + _SL + r"[^\s\"',}\]]*)"
    + _TAIL)
# 加速学习32: 上跳相对路径对齐前端 ..[/\\] 分支遮蔽
# (../outside/file、..\outside\file 及编码形; ./README.md
# 单点照显, a/../file 前置斜杠、.../file 双端照显不变)。
# 加速学习35③: 全角点/斜杠上跳 (．．／outside／file 遮;
# 说明．．．继续/．／README.md 照显)。
_DOTDOT_PATH_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_/.\-／．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])[.．]{2}" + _SL
    + r"[^\s\"',}\]]*" + _TAIL)
# 相对路径含敏感独立段 (加速学习30): 段须 secret/key/token/
# credential 等以 _.- 分隔或整段 (keyboard/secretary/tokenizer/
# monkey 不误伤), password 仅文件名形 (docs/password/policy.md
# 照显), .env.example/id_rsa.pub 等模板/公钥照显。须含斜杠
# (./secret、secret/key、workspace/secret/key、/secret/key),
# 普通相对路径 backend/data/x.json、./README.md 照显; URL 路径段
# https://host/secret/key 不在此列 (前置 / 断言防误伤)。返工2:
# 段间分隔符一个以上同遮 (secret//key、secret///key、
# config//credentials.json、secret\/key 及编码形), 普通双斜杠
# 非敏感段 docs//keyboard.md 照显; 起头 //secret/key、
# //home/user/key 是协议相对 host 段形保持照显 (起头 /? 不放宽)。
# 加速学习35③: 相对敏感段全角平移 (secret／key、ｓｅｃｒｅｔ／
# ｋｅｙ、config／credentials.json 遮; docs／keyboard.md、
# config／.env.example、／／secret／key 协议相对形照显)。
_SEG = (r"(?:[A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a"
        r"\uff10-\uff19\uff3f\uff0e\uff0d]|" + _LETTER_ESC + r")+")
_SEGSEP = (r"(?:[_.\-＿．－]"
           r"|\\u(?:005[fF]|002[deDE]|ff3[fF]|ff0[deDE]))")
_ALNUM_RUN = (r"(?:[A-Za-z0-9\uff21-\uff3a\uff41-\uff5a"
              r"\uff10-\uff19]|" + _LETTER_ESC + r")+")
_SENS_WORD = "|".join(
    _fw(w) + r"(?:" + _fw("s") + r")?"
    for w in ("secret", "key", "token", "credential"))
_SENS_SEG = (
    r"(?:(?:" + _ALNUM_RUN + _SEGSEP + r")*(?:"
    + _SENS_WORD + r"|"
    + "|".join(_fw(w) for w in
               ("apikey", "secretkey", "privatekey", "accesstoken"))
    + r"|[.．]" + _fw("env") + r"|" + _fw("id_rsa")
    + r"|" + _fw("id_ed25519") + r")"
    r"[0-9\uff10-\uff19]*(?![.．](?:"
    + "|".join(_fw(w) for w in
               ("example", "sample", "template", "pub"))
    + r")(?=$|" + _SL + r"|[\s\"',}\]:;)，。；：）】”’]))"
    r"(?:" + _SEGSEP + _ALNUM_RUN + r")*"
    r"(?![A-Za-z0-9_\-\uff21-\uff3a\uff41-\uff5a"
    r"\uff10-\uff19\uff3f\uff0d])"
    r"|(?:" + _ALNUM_RUN + r"[.．])+" + _fw("env")
    + r"(?![.．](?:"
    + "|".join(_fw(w) for w in ("example", "sample", "template"))
    + r")(?=$|" + _SL + r"|[\s\"',}\]:;)，。；：）】”’]))"
    r"(?:[.．]" + _ALNUM_RUN + r")*"
    r"(?![A-Za-z0-9_\-\uff21-\uff3a\uff41-\uff5a"
    r"\uff10-\uff19\uff3f\uff0d])"
    r"|(?:" + _ALNUM_RUN + _SEGSEP + r")*(?:"
    + _fw("password") + r"|" + _fw("passwd") + r")"
    r"(?:[.．]" + _ALNUM_RUN + r")?"
    r"(?=$|[\s\"',}\]:;)，。；：）】”’]))")
_REL_SECRET_PATH_RE = _lazy_compile(
    r"(?<![A-Za-z0-9_/.\-／．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])" + _SLF + r"?(?:"
    r"(?:[.．]{1,2}" + _SL + r"+)(?:" + _SEG + _SL + r"+)*"
    + _SENS_SEG + r"(?:" + _SL + r"+" + _SEG + r")*"
    r"|(?:" + _SEG + _SL + r"+)+" + _SENS_SEG
    + r"(?:" + _SL + r"+" + _SEG + r")*"
    r"|" + _SENS_SEG + r"(?:" + _SL + r"+" + _SEG + r")+)", re.I)
_HEX_RE = re.compile(r"(?<![A-Za-z0-9_])[0-9a-fA-F]{32,}(?![A-Za-z0-9_])")
# URL 编码绕过 (加速学习30): %XX 一至二层解码后命中任一脱敏
# 形态者, 原编码 token 整段打码 (跨 token 命中整串打码); 编码的
# 正常 URL/路径解码后不命中则原文照显。无前缀裸密钥不做熵检测
# (误伤正常长词/哈希引用风险, 明标残余)。
_PCT_RE = re.compile(r"%[0-9a-fA-F]{2}")
_ENCODED_DETECTORS = None  # sanitize 前组装 (引用下方全部正则)


def _pct_decode(s):
    return _PCT_RE.sub(lambda m: chr(int(m.group(0)[1:], 16)), s)


def _decoded_sensitive(s):
    cur = s
    for _ in range(2):
        nxt = _pct_decode(cur)
        if nxt == cur:
            return False
        cur = nxt
        if any(r.search(cur) for r in _ENCODED_DETECTORS):
            return True
    return False
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_ENCODED_DETECTORS = (
    _AUTH_HEADER_RE, _AUTH_QUOTE_RE, _BEARER_RE, _BASIC_BARE_RE,
    _DIGEST_BARE_RE, _SCHEME_BARE_RE, _SECRET_KV_RE,
    _SECRET_KV_QUOTE_RE, _SECRET_KV_BRACKET_RE,
    _STICK_LONG_RE, _URL_CRED_RE, _JWT_RE, _BARE_KEY_RE,
    _QUOTED_PATH_RE,
    _UNC_PATH_RE, _HOME_RE, _ABS_PATH_RE, _WIN_PATH_RE,
    _TILDE_PATH_RE, _DOTDOT_PATH_RE, _REL_SECRET_PATH_RE, _HEX_RE)


# scheme 名保留切分 (加速学习36: 分隔/括号粘连形切净防值随名漏)
_SPLIT_CHARS = ("\"'`\u201c\u2018\u201e\u201a\u201d\u2019/\\／＼"
                "|@^&#%+*!?;,$~.-_:：=＝"
                + _BOPEN_CHARS + _BCLOSE_CHARS)
_SCHEME_SPLIT_RE = _lazy_compile(
    r"[\s" + _cls_inner(_SPLIT_CHARS) + r"]|"
    + "|".join(_uesc(ord(c)) for c in sorted(set(_SPLIT_CHARS))))
_SCHEME_NAME_RE = _lazy_compile(
    r"(?i)^(?:" + "|".join(_fw(w) for w in
                           ("negotiate", "ntlm", "token", "jwt"))
    + r")")


_FAST_OK_RE = re.compile(
    r"^[A-Za-z0-9 _.:+\-,()/\u3400-\u9fff"
    r"。，、；？！·—…「」『』《》〈〉【】（）]*\Z")
_FAST_BAD_WORDS = (
    "token", "secret", "password", "passwd", "bearer", "auth",
    "credential", "cookie", "jwt", "signature", "hmac", "key",
    "eyj", "akia", "asia", "github", "basic", "digest",
    "negotiate", "ntlm", "private", "session", "apikey",
    "passphrase", "dsn", "connection", "database", "redis",
    "connstr", "www-authenticate", "proxy-authorization",
    "salt", "id_rsa", ".env", "./",
    # 闭包词表 (独立审查封驳补): 生成式锚点词干/头段/尾段
    "creds", "passcode", "value", "code", "data",
    "text", "string", "content", "plaintext", "hash",
    "endpoint", "host", "verification",
    "header", "csrf", "webhook", "signing", "encryption",
    "callback", "redirect", "refresh", "access", "client",
    "cache", "queue", "broker", "ldap", "ftp", "smtp", "mysql",
    "postgres", "mongo", "oracle", "kafka", "solr", "elastic",
    "memcache", "rabbit", "jdbc", "amqp", "s3", "gcs", "pg",
    "oauth", "user", "account",
)
_FAST_BAD_SEG = (
    "home", "workspace", "users", "root", "var", "etc", "usr",
    "tmp", "opt", "srv", "mnt", "proc", "sys", "dev", "bin",
    "lib", "data", "config", "secret", "token", "credential",
    "password", "private", "key", "ssh", "aws", "gnupg",
)
# 短词干: 两侧皆小写字母时是普通词内子串 (residual/registry)
# 不拦; 词首/词尾/camel/分隔形才拦 (dbUrl/apiCode/sessionId)。
_FAST_SHORT_WORDS = ("pwd", "sid", "db", "api", "pg", "s3", "gcs",
                     "ftp", "uri", "url", "str", "otp", "totp",
                     "mfa", "dsn")
_FAST_BARE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:sk-|gh[pousr]_|github_pat_)"
    r"|[A-Za-z]:/")


def _fast_clean(s, limit):
    """快速通道判据 (保守): 字符集只含字母数字、空格 _.:+-/、
    CJK 与常用 CJK 标点; 无 ..、//、盘符形、裸键前缀、
    32+ 十六进制串、敏感键名子串 (大小写不敏感); 斜杠分段
    无根名/敏感段且不以 . 起头; 长度不超 limit。此条件下
    sanitize 全套正则均不可能命中: 路径类须引号/反斜杠/
    波浪/根段/上跳, URL 凭据须 @, 编码须 %, 键值/头类须
    敏感键名, JWT 须 eyJ, 裸键须 sk-/AKIA 等前缀, HEX 须
    32+ 十六进制。任一不满足走全套脱敏, 不降口径。"""
    if len(s) > limit or ".." in s or "//" in s \
            or s.startswith("/") or not _FAST_OK_RE.match(s):
        return False
    low = s.lower()
    if any(w in low for w in _FAST_BAD_WORDS):
        return False
    for w in _FAST_SHORT_WORDS:
        i = low.find(w)
        while i >= 0:
            before = s[i - 1] if i else ""
            after = s[i + len(w)] if i + len(w) < len(s) else ""
            tail = s[i + len(w):i + len(w) + 3]
            plural = tail[:1] == "s" and not tail[1:2].islower() \
                or tail[:2] == "es" and not tail[2:3].islower()
            if plural or not (before.islower() and after.islower()):
                return False
            i = low.find(w, i + 1)
    if _HEX_RE.search(s) or _FAST_BARE_RE.search(s):
        return False
    for seg in (low.split("/") if "/" in low else ()):
        seg = seg.strip()
        if seg.startswith(".") or any(w in seg for w in _FAST_BAD_SEG):
            return False
    return True


def sanitize(value, limit=200):
    """字符串脱敏: 密钥打码 -> 路径剥除 -> 指纹形打码 -> 截断。
    先脱敏后截断, 防密钥跨截断边界漏出半截。"""
    s = _CTRL_RE.sub(" ", str(value))
    if _fast_clean(s, limit):
        return s
    if _PCT_RE.search(s) and _decoded_sensitive(s):
        s2 = re.sub(r"\S+", lambda m: "[encoded]"
                    if _PCT_RE.search(m.group(0))
                    and _decoded_sensitive(m.group(0))
                    else m.group(0), s)
        if s2 == s:  # 编码分隔符跨 token 命中, 整串不回显
            return "[encoded]"[:limit]
        s = s2
    s = _AUTH_HEADER_RE.sub(r"\1\2***", s)
    s = _AUTH_QUOTE_RE.sub(r"\1***", s)
    s = _BEARER_RE.sub("Bearer ***", s)
    s = _BASIC_BARE_RE.sub("Basic ***", s)
    s = _DIGEST_BARE_RE.sub("Digest ***", s)
    # scheme 名保留原文形 (含字母转义形), 引号/括号粘连形
    # split 须切引号否则整段值随 scheme 名漏出 (加速学习35②)
    s = _SCHEME_BARE_RE.sub(
        lambda m: ((_SCHEME_NAME_RE.match(m.group(0)) or [None])[0]
                   if _SCHEME_NAME_RE.match(m.group(0))
                   else _SCHEME_SPLIT_RE.split(m.group(0))[0]
                   .split("\\u0020")[0]) + " ***", s)
    s = _SECRET_KV_RE.sub(r"\1\2***", s)
    s = _SECRET_KV_QUOTE_RE.sub(r"\1***", s)
    s = _SECRET_KV_BRACKET_RE.sub(r"\1***", s)
    s = _GATED_KEY_RE.sub(r"\1***", s)
    s = _GATED_KEY_WWWSEG_RE.sub(r"\1***", s)
    s = _STICK_LONG_RE.sub(r"\1***", s)
    s = _URL_CRED_RE.sub(lambda m: (m.group(1) or m.group(2)) + "***@", s)
    s = _JWT_RE.sub("[jwt]", s)
    s = _BARE_KEY_RE.sub("[key]", s)
    s = _QUOTED_PATH_RE.sub("[path]", s)
    s = _UNC_PATH_RE.sub("[path]", s)
    s = _HOME_RE.sub("[path]", s)
    s = _ABS_PATH_RE.sub("[path]", s)
    s = _WIN_PATH_RE.sub("[path]", s)
    s = _TILDE_PATH_RE.sub("[path]", s)
    s = _DOTDOT_PATH_RE.sub("[path]", s)
    s = _REL_SECRET_PATH_RE.sub("[path]", s)
    # 仓根/home 裸出现兜底 (须在路径正则后, 否则先换根留尾段 返工3)
    for root in (str(REPO), str(pathlib.Path.home())):
        if root and root != "/":
            s = s.replace(root, "[path]")
    s = _HEX_RE.sub("[hash]", s)
    return s[:limit]


class Projector:
    def __init__(self, src, now_iso, read_failed_providers=None,
                 read_failed_reasons=()):
        self.src = src if isinstance(src, dict) else {}
        self.now_iso = now_iso
        self.reasons = []
        # 条件3: 名单由 build() 从第二源派生传入; 未接第二源
        # 直构造时默认未知 (None), 绝不默认空数组假绿。传入值
        # 再严校验一遍, 非空必带降级 reason 与 state 对账。
        self.read_failed_reasons = list(read_failed_reasons)
        if read_failed_providers is None:
            self.read_failed_providers = None
            if not self.read_failed_reasons:
                self.read_failed_reasons = [
                    "readFailedProviders 未接 quota 第二源, "
                    "未知置 null 不按无失败算"]
        else:
            checked = _provider_list(read_failed_providers)
            self.read_failed_providers = checked
            if checked is None:
                self.read_failed_reasons = [
                    "readFailedProviders 名单形状坏, 未知置 null "
                    "不回显原值"]
            elif checked and not self.read_failed_reasons:
                self.read_failed_reasons = [
                    "quota单家读失败: " + "、".join(checked)]

    def bad(self, field, why):
        self.reasons.append(sanitize(f"{field} {why}"))

    def present(self, field):
        if field not in self.src:
            self.bad(field, "缺字段, 未知置 null")
            return False
        return True

    def timestamp(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, str) or len(v) > 64:
            self.bad(field, "非时间戳字符串, 置 null")
            return None
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            self.bad(field, "时间戳不可解析, 置 null")
            return None
        return sanitize(v, 64)

    def count(self, field, lo=0, hi=MAX_COUNT):
        if not self.present(field):
            return None
        return self._count_value(field, self.src[field], lo, hi)

    def _count_value(self, field, v, lo=0, hi=MAX_COUNT):
        if isinstance(v, bool) or not isinstance(v, int):
            self.bad(field, "非整数计数 (bool 不算 int), 置 null")
            return None
        if not lo <= v <= hi:
            self.bad(field, f"计数 {v} 超出 [{lo},{hi}], 置 null")
            return None
        return v

    def age(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or not math.isfinite(v):
            self.bad(field, "非有限数值年龄, 置 null")
            return None
        if not MIN_AGE_SEC <= v <= MAX_AGE_SEC:
            self.bad(field, f"年龄 {v}s 超出合理范围, 置 null")
            return None
        return round(float(v), 1)

    def boolean(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None or isinstance(v, bool):
            return v
        self.bad(field, "非布尔, 置 null")
        return None

    def error(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, str):
            self.bad(field, "非字符串错误, 置 null 不回显原值")
            return None
        return sanitize(v) or None

    def state(self, field, allowed=None):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, str) or not _STATE_RE.match(v) \
                or (allowed is not None and v not in allowed):
            self.bad(field, "状态值不在白名单, 置 null 不回显原值")
            return None
        return v

    def count_map(self, field, allowed_keys=None):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, dict):
            self.bad(field, "非对象计数表, 置 null")
            return None
        out = {}
        for k, val in v.items():
            if not isinstance(k, str) or not k or len(k) > 32 \
                    or "/" in k or "\\" in k or _CTRL_RE.search(k) \
                    or _token_like_key(k) \
                    or (allowed_keys is not None and k not in allowed_keys):
                self.bad(field, "计数表含非法键, 整表置 null 不静默丢弃")
                return None
            # reasons 只报字段名不回显键原文 (返工4, 键可能是裸 token)
            n = self._count_value(field, val)
            if n is None:
                return None
            out[sanitize(k, 32)] = n
        return out

    def reasons_list(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, list) \
                or not all(isinstance(x, str) for x in v):
            self.bad(field, "非字符串数组, 置 null")
            return None
        return [sanitize(x) for x in v[:20]]

    def degraded_counts(self):
        field = "degradedCounts"
        empty = {"total": None, "byType": {}}
        if not self.present(field):
            return empty
        v = self.src[field]
        if not isinstance(v, dict):
            self.bad(field, "非对象, total 置 null")
            return empty
        total, by_type = 0, {}
        for k, val in v.items():
            n = self._count_value(f"{field} 计数", val)
            if n is None:
                return empty
            total += n
            # 键不合更严形态 (路径/裸长串/疑似 token) 只计总数,
            # 不进 byType 不回显; 打码碰撞不覆盖合并 (返工4)
            if isinstance(k, str) and _DEGRADED_KEY_RE.match(k) \
                    and not any(_token_like_key(seg)
                                for seg in k.split(":")):
                key = sanitize(k, 80)
                if key not in by_type:
                    by_type[key] = n
        if total > MAX_COUNT:
            self.bad(field, "总数超大, 置 null")
            return empty
        if sum(by_type.values()) != total:
            self.bad(field, "byType 和与 total 不一致 "
                            "(含未回显键), 只认 total")
        return {"total": total, "byType": by_type}

    def project(self, source_reason=None):
        if source_reason:
            self.reasons.append(sanitize(source_reason))
        elif self.src.get("schema") != SOURCE_SCHEMA:
            self.bad("schema", f"不符 {SOURCE_SCHEMA}, 明标 degraded")
        doc = {
            "schema": SCHEMA,
            "generatedAt": self.now_iso,
            "state": "ok",  # reasons 非空时下方改 degraded
            "reasons": [],
            "lastCycleAt": self.timestamp("lastCycleAt"),
            "lastOkAt": self.timestamp("lastOkAt"),
            "lastGeneratedAt": self.timestamp("lastGeneratedAt"),
            "cycles": self.count("cycles"),
            "consecutiveFailures": self.count("consecutiveFailures"),
            "intervalSec": self.count("intervalSec", lo=1, hi=86400),
            "stale": self.boolean("stale"),
            "healthAgeSec": self.age("healthAgeSec"),
            "healthError": self.error("healthError"),
            "botQuotaAgeSec": self.age("botQuotaAgeSec"),
            "botQuotaStale": self.boolean("botQuotaStale"),
            "botQuotaError": self.error("botQuotaError"),
            "skillRegistryGeneratedAt":
                self.timestamp("skillRegistryGeneratedAt"),
            "skillRegistryAgeSec": self.age("skillRegistryAgeSec"),
            "skillRegistryState":
                self.state("skillRegistryState", SKILL_STATES),
            "skillRegistryByStatus":
                self.count_map("skillRegistryByStatus"),
            "skillRegistryEventCount":
                self.count("skillRegistryEventCount"),
            "skillRegistryDegraded": self.boolean("skillRegistryDegraded"),
            "skillRegistryDegradedReasons":
                self.reasons_list("skillRegistryDegradedReasons"),
            "skillRegistryResidualCounts":
                self.count_map("skillRegistryResidualCounts",
                               allowed_keys=set(RESIDUAL_KEYS)),
            "skillRegistryError": self.error("skillRegistryError"),
            "tasksGeneratedAt": self.timestamp("tasksGeneratedAt"),
            "tasksAgeSec": self.age("tasksAgeSec"),
            "tasksState": self.state("tasksState"),
            "tasksTotal": self.count("tasksTotal"),
            "tasksByStatus": self.count_map("tasksByStatus"),
            "tasksError": self.error("tasksError"),
            "advisoryGeneratedAt": self.timestamp("advisoryGeneratedAt"),
            "advisoryAgeSec": self.age("advisoryAgeSec"),
            "advisoryState": self.state("advisoryState"),
            "advisoryError": self.error("advisoryError"),
            "contextGeneratedAt": self.timestamp("contextGeneratedAt"),
            "contextAgeSec": self.age("contextAgeSec"),
            "contextError": self.error("contextError"),
            "degradedCounts": self.degraded_counts(),
            "readFailedProviders": self.read_failed_providers,
        }
        for r in self.read_failed_reasons:
            self.reasons.append(sanitize(r))
        doc["reasons"] = self.reasons[:20]
        doc["state"] = "degraded" if self.reasons else "ok"
        return doc


def load_source(path, label="心跳源"):
    """返回 (doc, source_reason): 缺失/坏 JSON/非对象明标不编数。
    异常原文含本机路径, 只报类型不回显。"""
    try:
        raw = pathlib.Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, f"{label}缺失, 投影未知不编数"
    except UnicodeDecodeError:
        # 坏 UTF-8 走 degraded 写降级文件 exit1, 不崩溃留旧投影 (返工1)
        return {}, f"{label}坏 UTF-8, 投影未知不编数"
    except OSError as e:
        return {}, f"{label}读不到 ({type(e).__name__}), 投影未知不编数"
    try:
        doc = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return {}, f"{label}坏 JSON, 投影未知不编数"
    if not isinstance(doc, dict):
        return {}, f"{label}非对象, 投影未知不编数"
    return doc, None


def _reject_constant(name):
    raise ValueError(f"非有限常量 {name}")


def atomic_write_json(path, doc):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def build(data_dir, now_iso):
    src, reason = load_source(pathlib.Path(data_dir)
                              / "snapshot-loop-live.json")
    # 条件3: readFailedProviders 真源在第二源 quota 步, snapshot
    # 源无此字段, 只加白名单会永远缺失; 两源同目录一起读。
    names, name_reasons = load_read_failed_providers(data_dir, now_iso)
    return Projector(src, now_iso, read_failed_providers=names,
                     read_failed_reasons=name_reasons).project(
                         source_reason=reason)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="snapshot_loop 心跳脱敏白名单投影")
    ap.add_argument("--data-dir", default=str(REPO / "backend" / "data"),
                    help="数据目录 (读 snapshot-loop-live.json)")
    ap.add_argument("--out", default=None,
                    help="投影输出 (默认 <data-dir>/snapshot-loop-public.json)")
    ap.add_argument("--now", default=None,
                    help="投影时刻 ISO (默认当前 UTC, 测试可注入)")
    a = ap.parse_args(argv)
    if a.now:
        try:
            now = datetime.fromisoformat(a.now.replace("Z", "+00:00"))
        except ValueError:
            print(f"--now 不可解析: {a.now}", file=sys.stderr)
            return 2
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now_iso = now.astimezone(timezone.utc).isoformat().replace(
            "+00:00", "Z")
    else:
        now_iso = datetime.now(timezone.utc).isoformat().replace(
            "+00:00", "Z")
    out = pathlib.Path(a.out) if a.out else \
        pathlib.Path(a.data_dir) / "snapshot-loop-public.json"
    doc = build(a.data_dir, now_iso)
    try:
        atomic_write_json(out, doc)
    except OSError as e:
        print(f"投影写失败 ({type(e).__name__})", file=sys.stderr)
        return 2
    print(f"heartbeat-projection state={doc['state']} "
          f"reasons={len(doc['reasons'])}")
    return 0 if doc["state"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
