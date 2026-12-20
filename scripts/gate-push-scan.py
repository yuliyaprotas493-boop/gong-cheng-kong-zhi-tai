#!/usr/bin/env python3
"""gate-push-scan.py — 推公开仓前隐私闸门（生产入口，薄壳）

生产接线（刑部审 Rust 接线条件2集成裁决，2026-12-19 返工收口）：
  gate   = console-core gate-scan 全 Rust 单判定（本脚本只转发参数、
           透传输出与退出码，不再自己判一半；旧 scan --batch 双判定退役）。
           判定含四类（本机路径/真实快照/私人项目名/财政细则）+ 数据
           快照与备份文件路径硬拦 + 密钥形状。夹具（test/example）对
           高置信格式（含 Bearer 长令牌）仍拦截、仅命中令牌本身含占位
           标记或密码赋值通用形状降告警（占位标记只查令牌文本、不查
           整行，同行注释/变量名含 fake/sample/example 不降告警）；
           自豁免文件
           仍扫密钥与本机路径（规则字面量精确白名单）；大文件不静默
           跳过（全文扫，超 64MB 拦截明标）。二进制缺失/超时/异常退出
           一律退 2 拒绝放行（fail-closed），不回落 Python 假绿。
           先构建：cargo build --release（backend/core-rust/），
           或 CONSOLE_CORE_BIN 指向已构建二进制。
  health = Rust health 单判定（backend/orca/health.py 薄壳提取事实，
           二进制缺失 fail-closed 受阻）；health-json 不挂生产。
  claim  = 锁内 Rust claim-check 单判定（scripts/execution_loop.py
           薄壳提取事实，全量矩阵零不一致后切换；真 token 不传子进程，
           唯一写者仍 Python mutate_ledger，二进制缺失 fail-closed）；
           claim-decide 禁挂生产（需传真 token）。

回滚开关 GATE_RUST_SCAN=0：退回本脚本内 Python 旧判定（四类 + 高置信
密钥形状，三洞同堵：夹具高置信仍拦、自豁免仍扫、大文件照扫；
运行态/备份路径硬规则已与 Rust 同表同步，gate 防复发 2026-12-19）。
回滚是降级运行、不是等价状态：少 Bearer（生产已移入高置信夹具
仍拦）/密码赋值等密钥形状。只许限时应急，恢复 Rust 二进制后
立即切回单判定，不得把回滚态报成等价/已修复。

gate 防复发三道（刑部条件1-3，2026-12-19）：
  1. 同步清单 --manifest：走 git ls-files --cached --others
     --exclude-standard 口径（已跟踪+未跟踪未忽略；已跟踪的
     运行态文件 gitignore 排除不生效、仍在清单里），清单断言
     命中运行态路径直接中止（退1，不输出/不写清单）。
  2. 运行态路径硬规则：清单/上传集含 backend/data/**、public/**
     （.gitkeep 除外）、hud/orca quota.json、hud/messages.jsonl、
     platform-points/points-live.json、*-live.json（2026-12-19
     稳定收口条件1；样例 -live.example.json 除外）、*.db/*.sqlite*/.env*
     （.env.example 除外）一律命中、不看内容（干净快照照拦），
     Rust gate.rs 与本脚本回滚判定同表。
  3. 上传前扫确切上传集 --upload-set FILE：逐行相对路径清单
     （如 freeze 批次 .paths），先清单断言再只扫清单内文件
     （内容+路径），清单外文件不扫、清单内缺失拒绝放行；
     CI 事后报警挡不住进历史，上传动作前必须先过此入口。
  分支保护（条件4）需云端仓库管理员权限，本脚本不擅改，见报告评估。

四类口径（Rust gate.rs 与回滚 Python 同口径）：
  1. 本机路径 —— /home/ /root/ /Users/、盘符 Users 路径（如 C:\\Users\\X）
     后的用户段不在占位白名单（demo/user/example 等示例段放行）。
  2. 真实快照 —— generated 文件带非占位日期或 demo:false；非 generated
     带真实快照时间戳且无示例声明判违规，有声明降告警。
  3. 私人项目名 —— 名单分层合并（内置演示名 + 仓内 gate-scan.conf.json
     + GATE_SCAN_PRIVATE_CONF 仓外私有配置 + --config 外接）。真实私人
     项目名只写仓外私有配置，本仓库不落真名。
  4. 财政细则 —— 具体数字口径（预算百分比、单日金额等），泛写不拦。
显式 --config / GATE_SCAN_PRIVATE_CONF 缺失或损坏退 2，绝不静默回落。
私人名单形状校验（加速前端17，前端16刑部条件2+条件1代码层，Rust
gate.rs 与本脚本回滚 load_conf 同口径）：显式层 private_names 缺键/
非数组/空数组/含非字符串/空字符串/首尾空白条目/模板占位条目一律
配置错误退 2，不再静默忽略假绿；仓内可选层缺键/空数组仍合法（随仓
发布不落真名），形状错同样退 2。校验只报条目序号与原因类别，不回显
条目内容（防真名进日志）；外接计数只数校验过的条目。

退出码：0 通过 / 1 命中拦截 / 2 用法、配置或运行错误（拒绝放行）。
用法：scripts/gate-push-scan.py [仓库目录] [--config FILE] [--selftest]
      scripts/gate-push-scan.py [仓库目录] --manifest [--out FILE]
      scripts/gate-push-scan.py [仓库目录] --upload-set FILE
环境：GATE_SCAN_PRIVATE_CONF=仓外私有配置；GATE_RUST_SCAN=0 回滚降级
      （明标）；CONSOLE_CORE_BIN=console-core 二进制路径覆盖。
"""
import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_CONF = {
    # 内置名单只是演示占位；真实私人项目名放仓外私有配置合并。
    "private_names": ["demo_private_a", "demo_private_b"],
    # someone/x 通用假用户段与 gate.rs 同表 (同步上传准备2)
    "placeholder_path_users": ["demo", "user", "example", "examples",
                               "sample", "samples", "test", "someone", "x"],
    # 尖/方括号内通用占位词 (返工闭伪装: 括号内非占位词照拦);
    # 只认括号内, 与 gate.rs 默认/conf.json 三处同表
    "placeholder_bracket_words": ["user", "username", "user-name",
                                  "user_name", "name", "your", "your-name",
                                  "your_name", "your-username",
                                  "your_username", "placeholder", "id",
                                  "slug"],
    "snapshot_placeholder_dates": ["2026-01-01", "1970-01-01"],
    "self_exempt": ["scripts/gate-push-scan.py", "scripts/gate-dispatch.py",
                    "scripts/gate-complete.py", "scripts/gate-scan.conf.json",
                    "backend/core-rust/src/gate.rs"],
}
SKIP_DIRS = {".git", "node_modules", "dist", "__pycache__", ".venv", "target",
             ".cache", "build"}
MAX_FILE_BYTES = 8 * 1024 * 1024
HARD_MAX_FILE_BYTES = 64 * 1024 * 1024
RUST_GATE_TIMEOUT_SEC = 300

# 自豁免规则字面量精确白名单（整段相等才放行，与 gate.rs 同表）：
# 闸门源码/自测夹具的示例用户段与裸路径根。真用户名路径不相等，照拦。
_BS = chr(92)  # 反斜杠拼接构造, 定义行不落完整盘符路径字面量
SELF_EXEMPT_LITERAL_WHITELIST = {
    "/home/", "/root/", "/Users/", "/home/demo", "/home/alice",
    "C:" + _BS + "Users" + _BS, "C:" + _BS * 2 + "Users" + _BS * 2,
    "C:" + _BS + "Users" + _BS + "Bob", "C:" + _BS * 2 + "Users" + _BS * 2 + "Bob",
    "C:" + _BS + "Users" + _BS + "X", "C:" + _BS * 2 + "Users" + _BS * 2 + "X",
}
PLACEHOLDER_MARKERS = ("example", "placeholder", "fake", "dummy", "sample",
                       "changeme", "your-", "your_", "xxxx", "test-token",
                       "test_token", "not-a-real", "not_real", "redacted")
# 高置信密钥格式（回滚 Python 用；前缀拼接构造，本文件不落完整字面量，
# 自豁免仍扫密钥时不自命中）。Bearer 生产已移入高置信夹具仍拦，
# 回滚仍不查 Bearer/密码赋值，明标降级非等价。
HIGH_SECRET_PATTERNS = [
    ("sk-令牌", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9._-]{16,}")),
    ("AWS访问键", re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")),
    ("私钥头", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("GitHub令牌", re.compile(re.escape("gh" + "p_") + r"[A-Za-z0-9]{16,}|"
                              + re.escape("gh" + "o_") + r"[A-Za-z0-9]{16,}|"
                              + re.escape("github" + "_pat_") + r"[A-Za-z0-9_]{16,}")),
    ("加密密文", re.compile(re.escape("enc" + ":v2:") + r"\S{8,}")),
]


def console_core_bin():
    """Rust 二进制：env CONSOLE_CORE_BIN 覆盖，否则按脚本仓定位。"""
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parent.parent
            / "backend" / "core-rust" / "target" / "release" / "console-core")


def _is_test_or_example(rel):
    parts = Path(rel).parts
    name = parts[-1].lower() if parts else rel.lower()
    low = rel.lower()
    return ("tests" in parts[:-1]
            or fnmatch.fnmatch(name, "test_*.py")
            or fnmatch.fnmatch(name, "test-*")
            or fnmatch.fnmatch(name, "*_test.*")
            or fnmatch.fnmatch(name, "*.example.*")
            or "/examples/" in low or low.startswith("examples/"))


def high_secret_hits(line):
    """高置信密钥形状命中 [(规则名, [令牌文本...])]（令牌只供占位
    标记判定，不回显、不入报告）。"""
    out = []
    for rule, pat in HIGH_SECRET_PATTERNS:
        tokens = [m.group(0) for m in pat.finditer(line)]
        if tokens:
            out.append((rule, tokens))
    return out


def _has_placeholder_marker(token):
    """占位标记只查命中令牌本身，不查整行（同行注释/变量名含
    fake/sample/example 不得降告警，刑部复审二次返工）。"""
    low = token.lower()
    return any(m in low for m in PLACEHOLDER_MARKERS)


# 本机路径：捕获整段字面量与用户段；空段（裸根）也算命中。
LOCAL_PATH_RE = re.compile(
    r"((?:/home/|/root/|/Users/|[A-Za-z]:\\{1,2}Users\\{1,2})([A-Za-z0-9._-]*))")
GEN_PATH_RE = re.compile(r"(?:\.generated\.(?:ts|tsx|js|jsx|json|py)|(^|/)generated/)", re.I)
SNAP_TIME_RE = re.compile(
    r"(?:generatedAt|generated_at|capturedAt|snapshotAt|exportedAt|\"updated\"|采集时间|生成时间|快照时间)"
    r"[\"'\s:：=]{0,8}(20\d\d-\d\d-\d\d)")
DEMO_FALSE_RE = re.compile(r"(?:\"demo\"\s*:\s*false|demo\s*=\s*false|isDemo\s*[:=]\s*false)", re.I)
DEMO_MARK_RE = re.compile(r"(?:\"demo\"\s*:\s*true|示例数据|演示数据|内置示例)", re.I)

FIN_PATTERNS = [
    ("预算比例上限", re.compile(r"(?:全)?预算[^%\n]{0,12}\d+(?:\.\d+)?\s*%")),
    ("预算比例上限", re.compile(r"\d+(?:\.\d+)?\s*%[^%\n]{0,8}预算")),
    ("单日金额上限", re.compile(r"单日[^%\n]{0,10}?\$?\d+(?:\.\d+)?\s*(?:美元|元|usd)", re.I)),
    ("每日金额", re.compile(r"\$\d+(?:\.\d+)?\s*(?:/|每)\s*(?:天|日)")),
    ("超限告警金额", re.compile(r"(?:超|超过|告警线)\s*\$?\d+(?:\.\d+)?\s*(?:美元|元)")),
]


class ConfError(Exception):
    """显式配置缺失或损坏：退 2，绝不静默回落内置口径。"""


def build_layers(script_dir: Path, cli_config):
    """配置分层：仓内 conf 可选缺失；环境私有配置与 --config 显式给出就必须有效。"""
    layers = [(script_dir / "gate-scan.conf.json", False)]
    env_p = os.environ.get("GATE_SCAN_PRIVATE_CONF", "").strip()
    if env_p:
        layers.append((env_p, True))
    if cli_config:
        layers.append((cli_config, True))
    return layers


def _is_placeholder_name(s):
    """模板占位条目判定（加速前端17）：只认模板占位特有的双片段
    组合，不抄占位原文整句；单含「占位」/「真实」/example 等词的
    真名不误伤。与 Rust gate.rs is_placeholder_name 同口径。"""
    return (("替换为真实" in s and "占位" in s)
            or "勿原样当真实配置" in s)


def _validate_private_names(data, required, p):
    """private_names 形状校验（加速前端17，前端16刑部条件2）：
    显式层（required）缺键/非数组/空数组一律 ConfError；可选层
    缺键/空数组合法返回空。任一层条目非字符串/空字符串/首尾空白/
    模板占位一律 ConfError。错误只带序号与原因类别，不回显条目
    内容。与 Rust validate_private_names 同口径。"""
    def err(msg):
        return ConfError(f"配置文件 private_names 形状错误：{p}（{msg}）")
    if "private_names" not in data:
        if required:
            raise err("显式配置缺 private_names 键（私人名单未带扫）")
        return []
    arr = data["private_names"]
    if not isinstance(arr, list):
        raise err("private_names 不是字符串数组"
                  "（写成单个字符串等形状会被静默忽略，已改退2）")
    if required and not arr:
        raise err("显式配置 private_names 为空数组（等于未带扫私人名单）")
    for i, item in enumerate(arr, 1):
        if not isinstance(item, str):
            raise err(f"private_names 第 {i} 条不是字符串")
        if item == "":
            raise err(f"private_names 第 {i} 条是空字符串（空串会全拦）")
        if item[0].isspace() or item[-1].isspace():
            raise err(f"private_names 第 {i} 条首尾带空白"
                      "（复制粘贴残留会漏扫，请删空白）")
        if _is_placeholder_name(item):
            raise err(f"private_names 第 {i} 条仍是模板占位条目"
                      "（须替换为真实名单或删除）")
    return list(arr)


def load_conf(layers):
    """按层合并（并集），返回 (conf, 已加载来源, 外接私人名单)。"""
    conf = json.loads(json.dumps(DEFAULT_CONF))
    loaded, external = [], set()
    for path, required in (layers or []):
        if not path:
            continue
        p = Path(path).expanduser()
        if not p.is_file():
            if required:
                raise ConfError(f"指定的配置文件不存在：{p}")
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
            if required:
                raise ConfError(f"配置文件解析失败：{p}（{e}）") from e
            continue
        if not isinstance(data, dict):
            if required:
                raise ConfError(f"配置文件不是 JSON 对象：{p}")
            continue
        # private_names 先形状校验（加速前端17）：形状错退2 不静默
        # 忽略，校验过的条目才入外接计数与名单并集（修字符串逐字
        # 入集误报与混非字符串 traceback）。
        names = _validate_private_names(data, required, p)
        external |= set(names)
        conf["private_names"] = sorted(set(conf["private_names"]) | set(names))
        for k in DEFAULT_CONF:
            if k == "private_names":
                continue
            if isinstance(data.get(k), list):
                # 其余键与 Rust str_list 同口径：只收字符串条目，
                # 非字符串静默过滤（不 traceback）。
                conf[k] = sorted(set(conf[k])
                                 | {x for x in data[k] if isinstance(x, str)})
        loaded.append(p.name)
    return conf, loaded, external


def list_scanned_files(root: Path):
    """git 会带走的内容：已跟踪 + 未跟踪未忽略；无 git 时遍历目录。"""
    files, seen = [], set()
    try:
        for args in (["git", "-C", str(root), "ls-files", "-z"],
                     ["git", "-C", str(root), "ls-files", "--others",
                      "--exclude-standard", "-z"]):
            out = subprocess.run(args, capture_output=True, check=True).stdout
            for rel in out.split(b"\0"):
                if not rel:
                    continue
                rel = rel.decode("utf-8", "replace")
                if rel not in seen and (root / rel).is_file():
                    seen.add(rel)
                    files.append(rel)
    except Exception:
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if SKIP_DIRS & set(rel.parts[:-1]):
                continue
            files.append(str(rel))
    return sorted(files)


def runtime_path_rule(rel):
    """运行态路径硬规则（刑部条件2）：命中返回规则说明，只看路径
    不看内容。与 backend/core-rust/src/gate.rs runtime_path_rule
    同表同口径，改一处必须同步另一处（selftest 双路探针守）。"""
    norm = rel.replace("\\", "/")
    if norm.startswith("./"):
        norm = norm[2:]
    if norm.startswith("backend/data/") and norm != "backend/data/.gitkeep":
        return "backend/data/* 运行态数据目录"
    if norm.startswith("public/") and norm != "public/.gitkeep":
        return "public/* 同源发布位运行态拷贝"
    if norm in ("backend/hud/quota.json", "backend/orca/quota.json",
                "backend/hud/messages.jsonl",
                "backend/platform-points/points-live.json"):
        return "运行态快照文件（.gitignore 明列）"
    base = norm.rsplit("/", 1)[-1]
    if base.endswith("-live.json"):
        # 2026-12-19 稳定收口条件1：*-live.json 一律运行态快照
        # （acp-live.json 曾靠内容扫描才拦）；样例口径
        # <名>-live.example.json 不命中，live.json/live-*.js 不命中。
        return "*-live.json 运行态快照（样例用 -live.example.json）"
    if base == ".env" or (base.startswith(".env.") and base != ".env.example"):
        return ".env 凭据文件"
    if base.lower().endswith((".db", ".db-wal", ".db-shm",
                               ".sqlite", ".sqlite3")):
        return "本机数据库文件"
    return None


def is_backup_path(rel):
    low = rel.lower()
    return low.endswith((".bak", ".orig", "~", ".swp"))


def assert_manifest(files):
    """清单断言（刑部条件1）：清单命中运行态路径直接中止。
    返回 [(rel, rule)] 违规列表，空=断言通过。"""
    return [(rel, rule) for rel in files
            if (rule := runtime_path_rule(rel)) is not None]


def sync_manifest(root: Path):
    """同步清单（刑部条件1）：git ls-files --cached --others
    --exclude-standard（已跟踪+未跟踪未忽略）。已跟踪运行态文件
    不受 gitignore 排除、仍在清单里，靠清单断言中止；未跟踪的
    被忽略运行态文件不进清单。git 失败退错（fail-closed，
    不回落目录遍历假清单）。返回 (files, missing_count)。"""
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "--others",
         "--exclude-standard", "-z"],
        capture_output=True, check=True).stdout
    files, missing = [], 0
    for raw in out.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", "replace")
        if (root / rel).is_file():
            files.append(rel)
        else:
            missing += 1  # 已跟踪但工作区已删：不进上传集
    return sorted(set(files)), missing


def read_upload_set(path):
    """确切上传集清单：逐行相对路径（freeze 批次 .paths 格式），
    空行跳过。读失败抛 OSError，调用方退2拒绝放行。"""
    text = Path(path).expanduser().read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip()]


def clip(line):
    return re.sub(r"\s+", " ", line).strip()[:90]


def _bracket_is_real_name(content, angle, low_place, low_bracket):
    """括号内容判定 (与 gate.rs bracket_is_real_name 同口径):
    True=真名伪装照拦, False=占位/模式降告警。"""
    c = content.strip()
    if not c:
        return False
    def is_ph(w):
        return w.lower() in low_place or w.lower() in low_bracket
    if angle:
        toks = [x for x in re.split(r"[^A-Za-z0-9._-]", c) if x]
        return bool(toks) and not all(is_ph(x) for x in toks)
    if c.startswith(".") or re.search(r"[\^\\/$*+?|(){} \t]", c):
        return False
    if len(c) % 3 == 0 and all(c[i].isalnum() and c[i + 1] == "-"
                               and c[i + 2].isalnum()
                               for i in range(0, len(c), 3)):
        return False  # 单字范围字符类 a-z / a-zA-Z
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", c):
        return not is_ph(c)
    return False


def _local_path_verdict(line, low_place, fixture, low_bracket=()):
    """本机路径逐匹配分类 (与 gate.rs classify_local_path 同口径,
    含刑部 conditional 返工闭伪装4形): 返回 (拦截规则, 告警规则)。
    占位段跳过; 脱敏正则/尖括号占位词/裸根/夹具 secret/URL 非占位
    段降告警明标; 真段与伪装形 (空段后斜杠或空格接真段、括号内
    非占位词、闭括号后真路径) 照拦, 同行任一真段即整行拦截。"""
    low_bracket = set(low_bracket)
    def is_ph(w):
        return w.lower() in low_place or w.lower() in low_bracket
    warn = None
    for m in LOCAL_PATH_RE.finditer(line):
        seg = m.group(2).lower()
        if seg and seg in low_place:
            continue
        before = line[:m.start()]
        # URL 片段界含闭括号: 闭括号后真路径不被网址吞 (返工)
        span = re.split(r"[\s\"'`(<\[)\]}>]", before)[-1]
        if "://" in span:
            warn = warn or "URL 路径含非占位段降告警明标（网址路径非本机路径）"
            continue
        if not seg:
            rest = line[m.end():]
            after = rest.lstrip("/\\")
            if len(after) < len(rest):  # 双斜杠等价真路径
                w = re.match(r"[A-Za-z0-9._-]*", after).group(0)
                if w and not is_ph(w):
                    return "真实用户目录段", None
                warn = warn or "裸本机路径根提及（无真用户段）降告警明标"
                continue
            if rest[:1] in (" ", "\t"):  # 空格伪装: 空格+真段+斜杠
                tt = rest.lstrip(" \t")
                w = re.match(r"[A-Za-z0-9._-]*", tt).group(0)
                if w and tt[len(w):len(w) + 1] in ("/", "\\") and not is_ph(w):
                    return "真实用户目录段", None
                warn = warn or "裸本机路径根提及（无真用户段）降告警明标"
                continue
            if rest.startswith("<"):
                inner = rest[1:]
                content = (inner.split(">", 1)[0] if ">" in inner
                           else re.split(r"[/\\ \t\"']", inner)[0])
                if _bracket_is_real_name(content, True, low_place, low_bracket):
                    return "真实用户目录段", None
                warn = warn or "尖括号占位段提及（无真用户段）降告警明标"
                continue
            if rest.startswith("["):
                inner = rest[1:]
                content = (inner.split("]", 1)[0] if "]" in inner
                           else re.split(r"[/\\ \t\"']", inner)[0])
                if _bracket_is_real_name(content, False, low_place, low_bracket):
                    return "真实用户目录段", None
                warn = warn or "脱敏正则字面量（无真用户段）降告警明标"
                continue
            warn = warn or "裸本机路径根提及（无真用户段）降告警明标"
            continue
        if fixture and seg == "secret":
            warn = warn or "夹具假用户段 secret 降告警明标"
            continue
        return "真实用户目录段", None
    return None, warn


def scan_file(rel, text, conf):
    """回滚判定单文件：四类 + 高置信密钥。返回 (errors, warnings)。"""
    errors, warns = [], []
    low_place = {u.lower() for u in conf["placeholder_path_users"]}
    low_bracket = {u.lower()
                   for u in conf.get("placeholder_bracket_words", [])}
    dates = set(conf["snapshot_placeholder_dates"])
    is_gen = bool(GEN_PATH_RE.search(rel))
    fixture = _is_test_or_example(rel)

    def hit(line_no, category, rule, snippet):
        errors.append({"file": rel, "line": line_no, "category": category,
                       "rule": rule, "snippet": snippet})

    for name in conf["private_names"]:
        if name.lower() in rel.lower():
            hit(0, "私人项目名", f"路径含「{name}」", rel)

    snap_dates, has_demo_mark, has_demo_false = [], False, False
    for n, line in enumerate(text.splitlines(), 1):
        path_err, path_warn = _local_path_verdict(line, low_place, fixture,
                                                  low_bracket)
        if path_err:
            hit(n, "本机路径", path_err, clip(line))
        elif path_warn:
            warns.append({"file": rel, "line": n, "category": "本机路径",
                          "rule": path_warn, "snippet": clip(line)})
        for name in conf["private_names"]:
            if name.lower() in line.lower():
                hit(n, "私人项目名", f"内容含「{name}」", clip(line))
                break
        for rule, pat in FIN_PATTERNS:
            if pat.search(line):
                hit(n, "财政细则", rule, clip(line))
                break
        for rule, tokens in high_secret_hits(line):
            # 全部令牌本身含占位标记才降告警；任一真形照拦
            if fixture and tokens and all(_has_placeholder_marker(t) for t in tokens):
                warns.append({"file": rel, "line": n, "category": "密钥形状",
                              "rule": f"{rule}（夹具令牌内占位标记降告警明标）",
                              "snippet": "（不回显原文）"})
            else:
                hit(n, "密钥形状",
                    f"{rule}（夹具高置信密钥仍拦截）" if fixture else rule,
                    "（密钥形状命中，不回显原文）")
        if m := SNAP_TIME_RE.search(line):
            snap_dates.append((n, m.group(1), clip(line)))
        if DEMO_FALSE_RE.search(line):
            has_demo_false = True
        if DEMO_MARK_RE.search(line):
            has_demo_mark = True

    real_snaps = [(n, d, s) for n, d, s in snap_dates if d not in dates]
    if is_gen:
        if real_snaps:
            n, d, s = real_snaps[0]
            hit(n, "真实快照", f"generated 文件带非占位日期 {d}", s)
        if has_demo_false:
            hit(0, "真实快照", "generated 文件声明 demo:false", rel)
    else:
        if real_snaps and fixture and not has_demo_mark:
            n, d, s = real_snaps[0]
            warns.append({"file": rel, "line": n, "category": "真实快照",
                          "rule": f"夹具写死日期 {d} 降告警明标", "snippet": s})
        elif real_snaps and not has_demo_mark:
            n, d, s = real_snaps[0]
            hit(n, "真实快照", f"运行快照带非占位日期 {d} 且无示例声明", s)
        elif real_snaps and has_demo_mark:
            n, d, s = real_snaps[0]
            warns.append({"file": rel, "line": n, "category": "真实快照",
                          "rule": f"非占位日期 {d}，文件已声明示例/演示，放行但留痕",
                          "snippet": s})
    return errors, warns


def _scan_exempt_file(rel, text, conf, external):
    """自豁免文件仍扫：外接真名 + 本机路径（精确白名单）+ 高置信密钥。"""
    errors = []
    low_place = {u.lower() for u in conf["placeholder_path_users"]}
    low_bracket = {u.lower()
                   for u in conf.get("placeholder_bracket_words", [])}
    for n, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        for name in external:
            if name.lower() in low:
                errors.append({"file": rel, "line": n, "category": "私人项目名",
                               "rule": "自豁免文件携带配置名单真名（豁免不豁免泄露）",
                               "snippet": clip(line)})
                break
        # 与 Rust 同口径: 白名单示例段先行, 其余走逐匹配分类
        # (模式/URL/裸根不拦, 真段照拦); 裸根 token 不替换, 否则
        # 空段伪装形 (括号真名/双斜杠/空格) 会被白名单吞掉 (返工);
        # 回滚无告警通道, 降级项不报
        rest = line
        for token in SELF_EXEMPT_LITERAL_WHITELIST:
            if token.endswith(("/", _BS)):
                continue
            rest = rest.replace(token, " ")
        path_err, _w = _local_path_verdict(rest, low_place, False, low_bracket)
        if path_err:
            errors.append({"file": rel, "line": n, "category": "本机路径",
                           "rule": "自豁免文件真实用户目录段（豁免不豁免泄露）",
                           "snippet": clip(line)})
        for rule, _tokens in high_secret_hits(line):
            errors.append({"file": rel, "line": n, "category": "密钥形状",
                           "rule": f"{rule}（自豁免文件仍扫密钥）",
                           "snippet": "（密钥形状命中，不回显原文）"})
    return errors


def run_python_scan(root: Path, layers, exact=None):
    """回滚判定（GATE_RUST_SCAN=0）：降级运行明标，见模块 docstring。
    exact=确切上传集清单时只扫清单（条件3），运行态/备份路径
    硬规则与 Rust 同表（条件2）。"""
    try:
        conf, loaded, external = load_conf(layers)
    except ConfError as e:
        print(f"✗ 配置错误：{e}（私人名单可能未生效，拒绝按默认口径假绿放行）",
              file=sys.stderr)
        return 2
    print("⚠ GATE_RUST_SCAN=0 回滚降级运行（非等价）：Python 四类+高置信密钥判定"
          "+运行态/备份路径硬规则（与 Rust 同表），"
          "少 Bearer/密码赋值密钥形状；限时应急，恢复 Rust 后立即切回")
    if exact is not None:
        files = sorted({f.replace("\\", "/").removeprefix("./") for f in exact})
    else:
        files = list_scanned_files(root)
    exempt = set(conf["self_exempt"])
    errors, warns, big_scanned = [], [], 0
    for rel in files:
        p = root / rel
        # 路径级硬拦与 Rust 同表：运行态只看路径不看内容，自豁免不豁免
        if rule := runtime_path_rule(rel):
            errors.append({"file": rel, "line": 0, "category": "运行态路径",
                           "rule": f"{rule}入仓（路径硬规则，不看内容）",
                           "snippet": rel})
        if is_backup_path(rel):
            errors.append({"file": rel, "line": 0, "category": "备份文件",
                           "rule": "备份文件入仓", "snippet": rel})
        try:
            size = p.stat().st_size
        except OSError as e:
            errors.append({"file": rel, "line": 0, "category": "读取失败",
                           "rule": f"stat 失败拒绝放行: {e}", "snippet": rel})
            continue
        if size > HARD_MAX_FILE_BYTES:
            errors.append({"file": rel, "line": 0, "category": "大文件未扫",
                           "rule": f"文件 {size} 字节超 64MB 扫描上限，未扫拒绝放行",
                           "snippet": rel})
            continue
        if size > MAX_FILE_BYTES:
            big_scanned += 1  # 大文件照扫，不静默跳过
        try:
            text = p.read_bytes().decode("utf-8", "replace")
        except OSError as e:
            errors.append({"file": rel, "line": 0, "category": "读取失败",
                           "rule": f"读失败拒绝放行: {e}", "snippet": rel})
            continue
        if rel in exempt:
            errors.extend(_scan_exempt_file(rel, text, conf, external))
            continue
        e, w = scan_file(rel, text, conf)
        errors.extend(e)
        warns.extend(w)
    print(f"扫描范围 {root}：{'确切上传集' if exact is not None else 'git 口径'} {len(files)} 个文件"
          f"（大文件>8MB已全文扫 {big_scanned}，自豁免 {len(exempt)}）")
    print(f"配置来源：内置默认 + {'、'.join(loaded) or '无外部配置'}"
          f"（私人名单 {len(conf['private_names'])} 条，外接 {len(external)} 条含自豁免复核）")
    for h in sorted(errors, key=lambda h: (h["category"], h["file"], h["line"])):
        print(f"  ✗ {h['file']}:{h['line']} [{h['category']}] {h['rule']} → {h['snippet']}")
    for h in sorted(warns, key=lambda h: (h["file"], h["line"])):
        print(f"  ⚠ {h['file']}:{h['line']} [{h['category']}] {h['rule']}")
    cats = {}
    for h in errors:
        cats[h["category"]] = cats.get(h["category"], 0) + 1
    summary = "、".join(f"{k} {v}" for k, v in sorted(cats.items())) or "无"
    print(f"结论：命中 {len(errors)} 条（{summary}），告警 {len(warns)} 条"
          f"（大文件>8MB已扫 {big_scanned}；回滚降级判定，非等价）")
    return 1 if errors else 0


def run_rust_gate(root: Path, layers, files_from=None):
    """生产判定：转发 console-core gate-scan 全 Rust 单判定（薄壳）。
    files_from=确切上传集清单文件时只扫清单（条件3）。
    二进制缺失/超时/异常一律退 2 拒绝放行，不回落 Python。"""
    binp = console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        print(f"✗ Rust 二进制缺失或不可执行：{binp}（fail-closed 拒绝放行；"
              f"先 cargo build --release 构建 backend/core-rust，"
              f"或 GATE_RUST_SCAN=0 回滚降级运行并明标）", file=sys.stderr)
        return 2
    script_dir = Path(__file__).resolve().parent
    cmd = [str(binp), "gate-scan", str(root), "--script-dir", str(script_dir)]
    if files_from:
        cmd += ["--files-from", str(files_from)]
    for path, required in (layers or []):
        if required and path:
            cmd += ["--config", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=RUST_GATE_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        print(f"✗ Rust gate-scan 超时（>{RUST_GATE_TIMEOUT_SEC}s），拒绝放行",
              file=sys.stderr)
        return 2
    except OSError as e:
        print(f"✗ Rust gate-scan 启动失败：{e}（拒绝放行）", file=sys.stderr)
        return 2
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode not in (0, 1, 2):
        print(f"✗ Rust gate-scan 异常退出 rc={proc.returncode}，拒绝放行",
              file=sys.stderr)
        return 2
    return proc.returncode


def run_scan(root: Path, layers, exact=None, files_from=None):
    """生产入口：默认 Rust gate-scan 单判定；GATE_RUST_SCAN=0 回滚降级。
    exact=确切上传集清单（条件3）：回滚直接扫清单，Rust 经
    files_from 清单文件只扫清单（无文件时落临时清单转发）。"""
    if os.environ.get("GATE_RUST_SCAN", "").strip() == "0":
        return run_python_scan(root, layers, exact=exact)
    if exact is not None and not files_from:
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", suffix=".paths", delete=False) as tf:
            tf.write("\n".join(exact) + "\n")
            tmp = tf.name
        try:
            return run_rust_gate(root, layers, files_from=tmp)
        finally:
            os.unlink(tmp)
    return run_rust_gate(root, layers, files_from=files_from)


# ---------------------------------------------------------------- 自测
def _selftest():
    import contextlib
    import io
    import tempfile
    # 入口先验二进制（外审修复3）：自测含生产 Rust 判定用例，缺失
    # 优雅退 2 给构建命令，不抛 FileNotFoundError traceback、不假绿。
    binp = console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        print(f"✗ Rust 二进制缺失或不可执行：{binp}（自测无法运行，拒绝假绿；"
              f"先构建：cargo build --release "
              f"--manifest-path backend/core-rust/Cargo.toml，"
              f"或设 CONSOLE_CORE_BIN 指向已构建的 console-core）",
              file=sys.stderr)
        return 2
    print(f"[自测] Rust 二进制：{binp}")
    fixtures = {
        "clean": {
            "src/dashboard.generated.ts":
                'export const S = {"generatedAt": "2026-01-01T09:00:00+08:00",'
                '"source": "示例数据", "diskHome": {"path": "/home/demo"}};',
            "docs/README.md": "给访客试用要设单日上限，预算比例在配置里，不写死。\n",
            "src/live.json":
                '{"schema":"x/v1","generatedAt":"2026-12-17T01:00:00Z","demo":true}\n',
        },
        "dirty": {
            "notes.md": "本机的 /home/alice/workspace 下有备份。\n"
                        "预算上限口径（虚构演示值）：全预算最多用 17%。\n",
            "private.md": "另一件事在 demo_private_a 项目里。\n",
            "src/real.generated.ts":
                'export const S = {"generatedAt": "2026-12-17T09:00:00+08:00","demo": false};\n',
            "backend/data/raw.json": '{"generatedAt":"2026-12-16T22:00:00Z","sessions":[]}\n',
            "cost.md": "历史中转单日 7 美元，单日超 9 美元告警。\n",
            "demo_private_a/plan.md": "目录名即泄露。\n",
            "win.md": '转义形态 "C:\\\\Users\\\\Bob" 出现在配置里。\n'
                      '裸写法 C:\\Users\\Bob 同样要拦。\n',
        },
    }
    # 虚构密钥形状（拼接构造，本文件不落完整字面量）
    fake_key = 'KEY = "sk-' + "Z9x8Y7w6" * 3 + '"\n'
    placeholder_key = 'KEY = "sk-' + "fake-" + "Z9x8Y7w6" * 2 + '"\n'
    pw_line = "pass" + 'word = "hunter2-hunter2"\n'
    real_home_line = 'X = "/ho' + 'me/hatch/workspace"\n'

    def build(td, spec):
        for rel, content in spec.items():
            f = Path(td) / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content, encoding="utf-8")

    def run_spec(spec, env=None):
        keys = ("GATE_RUST_SCAN", "CONSOLE_CORE_BIN", "GATE_SCAN_PRIVATE_CONF")
        saved = {k: os.environ.get(k) for k in keys}
        for k in ("GATE_RUST_SCAN", "GATE_SCAN_PRIVATE_CONF"):
            os.environ.pop(k, None)
        os.environ.update(env or {})
        try:
            with tempfile.TemporaryDirectory() as td:
                build(td, spec)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), \
                        contextlib.redirect_stderr(buf):
                    rc = run_scan(Path(td), None)
                return rc, buf.getvalue()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    ok = True

    def case(name, cond):
        nonlocal ok
        print(f"[自测] {name} → {'PASS' if cond else 'FAIL'}")
        ok = ok and cond

    rc, out = run_spec(fixtures["clean"])
    case("干净仓放行（占位日期/示例声明不误伤）", rc == 0 and "命中 0 条" in out)
    case("生产入口为 Rust gate-scan 单判定明标",
         "判定引擎：console-core gate-scan (Rust) 单判定" in out)
    rc, out = run_spec(fixtures["dirty"])
    want = all(s in out for s in ("[本机路径]", "[财政细则]", "[私人项目名]",
                                  "[真实快照]", "[运行态路径]", "notes.md:1",
                                  "notes.md:2", "demo_private_a/plan.md:0",
                                  "cost.md:1", "real.generated.ts:1",
                                  "backend/data/raw.json:0", "win.md:1", "win.md:2"))
    case("脏仓四类+运行态路径全拦并列文件行（含 Windows 双形态）", rc == 1 and want)
    e, w = scan_file("backend/data/live.json",
                     fixtures["clean"]["src/live.json"], DEFAULT_CONF)
    case("demo:true 声明降告警不拦截（回滚判定同口径）", not e and len(w) == 1)
    # 同步上传准备2 gate51: 模式提及降告警明标 / 真段真令牌真快照照拦
    # (回滚判定直测 + 生产 Rust 入口各一轮, 双路同口径)
    pat_lines = ('msg = re.sub(r"/home/[^/\\s]+", "~", msg)\n'
                 '# 剥 /home/<user> 仓根, 见 https://example.com/home/page\n'
                 'assert "/home/" not in text\n'
                 'p = "/home/someone/repo"  # note:/home/x\n')
    e, w = scan_file("src/a.py", pat_lines, DEFAULT_CONF)
    case("回滚: 脱敏正则/占位/裸根/URL 降告警或放行不拦截",
         not e and len(w) == 3)
    e, w = scan_file("scripts/test_a.py",
                     'w = "x /ho' + 'me/secret/path"\n'
                     'json.dump({"generatedAt": "2026-12-19T00:00:00Z"}, f)\n',
                     DEFAULT_CONF)
    case("回滚: 夹具假段 secret 与写死日期降告警明标", not e and len(w) == 2)
    e, _w = scan_file("src/a.py", real_home_line, DEFAULT_CONF)
    case("回滚: 真用户段照拦", any(x["category"] == "本机路径" for x in e))
    # 返工: 伪装4形+空格形双路负例 (拼接构造, 本文件不落真形字面量)
    _h = "ha" + "tch"
    disguise = "".join([
        "(https://a.example)/ho" + "me/" + _h + "/secret\n",
        "[https://a.example]/ho" + "me/" + _h + "/secret\n",
        'p = "/ho' + "me/<" + _h + '>/secret"\n',
        'p = "/ho' + "me/[" + _h + ']/secret"\n',
        'p = "/ho' + "me//" + _h + '/secret"\n',
        'p = "/ho' + "me/ " + _h + '/secret"\n',
    ])
    for _ln in disguise.splitlines():
        e, _w = scan_file("src/a.py", _ln + "\n", DEFAULT_CONF)
        case(f"回滚: 伪装形照拦 {_ln[:28]}",
             any(x["category"] == "本机路径" for x in e))
    rc, out = run_spec({"src/a.py": disguise})
    case("生产Rust: 伪装4形+空格形照拦", rc == 1 and "[本机路径]" in out)
    for _ln in disguise.splitlines():
        rc, out = run_spec({"src/a.py": _ln + "\n"})
        case(f"生产Rust: 伪装形逐形照拦 {_ln[:28]}", rc == 1)
    e, w = scan_file("src/a.py",
                     "见 https://example.com/home/page\n"
                     "# 剥 /home/<username> 与 /home/<your name>\n"
                     'p = "/home/[user]/repo"\n'
                     'RE = r"/home/[a-z]+/"\n'
                     'p = "/home//someone/repo"\n',
                     DEFAULT_CONF)
    case("回滚: URL非占位/括号占位词/字符类降告警不拦截",
         not e and len(w) == 5)
    rc, out = run_spec({"src/a.py":
                        "见 https://example.com/home/page\n"
                        "# 剥 /home/<username>\n"})
    case("生产Rust: URL非占位段降告警明标 exit0",
         rc == 0 and "URL 路径含非占位段" in out)
    e, _w = scan_file("src/a.py",
                      'json.dump({"generatedAt": "2026-12-19T00:00:00Z"}, f)\n',
                      DEFAULT_CONF)
    case("回滚: 非夹具真快照日期照拦",
         any(x["category"] == "真实快照" for x in e))
    gh_tok = "github" + "_pat_" + "Z9x8Y7w6" * 3
    rc, out = run_spec({"src/a.py": pat_lines,
                        "scripts/test_a.py": 'w = "x /ho' + 'me/secret/path"\n'})
    case("生产Rust: 模式提及+夹具假段 exit0 且告警明标",
         rc == 0 and "命中 0 条" in out and "降告警明标" in out)
    rc, out = run_spec({"src/a.py": 'T = "' + gh_tok + '"\n'})
    case("生产Rust: 真 GitHub 令牌照拦", rc == 1 and "[密钥形状]" in out)
    rc, out = run_spec({"src/a.py":
                        'RE = r"github' + '_pat_[A-Za-z0-9]{8,}"\n'})
    case("生产Rust: 令牌正则字面量降告警 exit0",
         rc == 0 and "模式提及" in out)
    rc, out = run_spec({"scripts/test_a.py": real_home_line})
    case("生产Rust: 夹具内真用户段照拦", rc == 1 and "[本机路径]" in out)
    rc, out = run_spec({"scripts/gate-push-scan.py":
                        'LOCAL = "/home/alice"\nN = "全预算 17%"\nn = "demo_private_a"\n'})
    case("自豁免规则字面量白名单放行（示例段精确相等）", rc == 0)
    rc, out = run_spec({"scripts/gate-push-scan.py": disguise})
    case("生产Rust: 自豁免内伪装形照拦（裸根白名单不吞）", rc == 1)
    rc, out = run_spec({"scripts/gate-push-scan.py": disguise},
                       env={"GATE_RUST_SCAN": "0"})
    case("回滚: 自豁免内伪装形照拦（裸根白名单不吞）", rc == 1)
    with tempfile.TemporaryDirectory() as td:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            rc = main([td, "--config", str(Path(td) / "no-such-conf.json")])
        case("--config 不存在 → 退2并报错（不假绿）",
             rc == 2 and "配置错误" in err.getvalue()
             and "Traceback" not in err.getvalue())
        bad = Path(td) / "broken.json"
        bad.write_text("{不是合法JSON", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            rc = main([td, "--config", str(bad)])
        case("--config 非法 JSON → 退2无traceback",
             rc == 2 and "配置错误" in err.getvalue()
             and "Traceback" not in err.getvalue())
    with tempfile.TemporaryDirectory() as td:
        conf2 = Path(td) / "priv.json"
        conf2.write_text('{"private_names": ["canary_real_x"]}', encoding="utf-8")
        (Path(td) / "scripts").mkdir()
        (Path(td) / "scripts/gate-push-scan.py").write_text(
            'leak = "canary_real_x"\n', encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = run_scan(Path(td), [(str(conf2), True)])
        out = buf.getvalue()
        case("自豁免文件携带外接名单真名仍被拦",
             rc == 1 and "scripts/gate-push-scan.py:1" in out and "豁免不豁免泄露" in out)
    # 加速前端17（前端16刑部条件2+条件1代码层）：private_names
    # 形状校验双路（生产 Rust / 回滚 Python）同口径。显式层缺键/
    # 非数组/空数组/混非字符串/空串/首尾空白/占位一律退2 无
    # traceback 不回显条目；可选层缺键/空数组合法；正常条数对账。
    def run_conf(conf_text, rollback=False, content="干净内容。\n",
                 required=True):
        keys = ("GATE_RUST_SCAN", "CONSOLE_CORE_BIN",
                "GATE_SCAN_PRIVATE_CONF")
        saved = {k: os.environ.get(k) for k in keys}
        for k in ("GATE_RUST_SCAN", "GATE_SCAN_PRIVATE_CONF"):
            os.environ.pop(k, None)
        if rollback:
            os.environ["GATE_RUST_SCAN"] = "0"
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td) / "root"
                root.mkdir()
                (root / "ok.txt").write_text(content, encoding="utf-8")
                conf = Path(td) / "priv.json"
                conf.write_text(conf_text, encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), \
                        contextlib.redirect_stderr(buf):
                    rc = run_scan(root, [(str(conf), required)])
                return rc, buf.getvalue()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    _placeholder_entry = ("在此逐行" + "替换" + "为真实私人项目名（假名"
                          + "占位" + "，勿原样）")
    _bad_shapes = [
        ("缺键", "{}"),
        ("单个字符串", '{"private_names": "canary_real_x"}'),
        ("空数组", '{"private_names": []}'),
        ("混非字符串", '{"private_names": ["canary_real_x", 123, null, {}]}'),
        ("空字符串条目", '{"private_names": ["canary_real_x", ""]}'),
        ("首空白条目", '{"private_names": [" canary_real_x"]}'),
        ("尾空白条目", '{"private_names": ["canary_real_x "]}'),
        ("尾tab条目", '{"private_names": ["canary_real_x\\t"]}'),
        ("纯空白条目", '{"private_names": ["   "]}'),
        ("模板占位条目", json.dumps(
            {"private_names": ["canary_real_x", _placeholder_entry]},
            ensure_ascii=False)),
    ]
    for _label, _txt in _bad_shapes:
        for _rb in (False, True):
            rc, out = run_conf(_txt, rollback=_rb)
            case(f"前端17形状洞：显式层{_label}退2"
                 f"（{'回滚' if _rb else '生产'}）",
                 rc == 2 and "配置错误" in out
                 and "Traceback" not in out
                 and "canary_real_x" not in out)
    for _rb in (False, True):
        _tag = "回滚" if _rb else "生产"
        rc, out = run_conf('{"private_names": ["canary_real_x"]}',
                           rollback=_rb)
        case(f"前端17：正常显式名单干净放行条数对账（{_tag}）",
             rc == 0 and "私人名单 3 条，外接 1 条" in out)
        rc, out = run_conf('{"private_names": ["canary_real_x"]}',
                           rollback=_rb, content="含 canary_real_x。\n")
        case(f"前端17：正常显式名单命中拦截（{_tag}）",
             rc == 1 and "私人名单 3 条，外接 1 条" in out)
        rc, out = run_conf(json.dumps(
            {"private_names": ["占位符项目", "example项目"]},
            ensure_ascii=False), rollback=_rb)
        case(f"前端17：单含占位/example真名不误伤（{_tag}）",
             rc == 0 and "私人名单 4 条，外接 2 条" in out)
    # 可选层：回滚直传 required=False；生产经 --script-dir 指向
    # 临时仓内 conf（薄壳只转发显式层，仓内层由 Rust 自读）。
    for _txt in ("{}", '{"private_names": []}'):
        rc, out = run_conf(_txt, rollback=True, required=False)
        case("前端17：仓内可选层缺键/空数组合法（回滚）",
             rc == 0 and "私人名单 2 条，外接 0 条" in out)
    rc, out = run_conf('{"private_names": "canary_real_x"}',
                       rollback=True, required=False)
    case("前端17：仓内可选层形状错同样退2（回滚）",
         rc == 2 and "配置错误" in out and "Traceback" not in out)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "root"
        scripts = Path(td) / "scripts"
        root.mkdir()
        scripts.mkdir()
        (root / "ok.txt").write_text("干净内容。\n", encoding="utf-8")
        for _txt, _want in (('{"private_names": []}', 0), ("{}", 0),
                            ('{"private_names": "canary_real_x"}', 2)):
            (scripts / "gate-scan.conf.json").write_text(
                _txt, encoding="utf-8")
            _env = {k: v for k, v in os.environ.items()
                    if k != "GATE_SCAN_PRIVATE_CONF"}
            proc = subprocess.run(
                [str(console_core_bin()), "gate-scan", str(root),
                 "--script-dir", str(scripts)],
                capture_output=True, text=True, env=_env)
            case(f"前端17：仓内可选层口径（生产，期望exit{_want}）",
                 proc.returncode == _want
                 and "Traceback" not in proc.stdout + proc.stderr)
    # 条件1三洞探针（生产入口）
    rc, out = run_spec({"app.py": fake_key})
    case("埋密钥仓被拦（密钥形状，不回显原文）",
         rc == 1 and "[密钥形状]" in out and "Z9x8" not in out)
    rc, out = run_spec({"tests/test_app.py": fake_key,
                        "app.example.py": fake_key})
    case("洞1：test/example 夹具高置信密钥仍拦截",
         rc == 1 and "test_app.py:1" in out and "app.example.py:1" in out
         and "夹具高置信密钥仍拦截" in out)
    rc, out = run_spec({"tests/test_app.py": placeholder_key,
                        "tests/test_pw.py": pw_line})
    case("夹具令牌内占位/密码赋值降告警不拦截", rc == 0 and "降告警" in out)
    # 复审 A1-A3：真形令牌同行注释/变量名/邻近词含标记仍拦（只查令牌本身）
    same_line = {
        "tests/test_a.py": fake_key.rstrip("\n") + "  # fake\n",
        "tests/test_b.py": "sample_" + fake_key,
        "tests/test_c.py": fake_key.rstrip("\n") + "  # example below\n",
    }
    rc, out = run_spec(same_line)
    case("复审A1-A3：同行标记不降告警（生产）",
         rc == 1 and "test_a.py:1" in out and "test_b.py:1" in out
         and "test_c.py:1" in out)
    rc, out = run_spec(same_line, env={"GATE_RUST_SCAN": "0"})
    case("复审A1-A3：同行标记不降告警（回滚同改）",
         rc == 1 and "test_a.py:1" in out and "test_b.py:1" in out
         and "test_c.py:1" in out)
    # 复审 A4：Bearer 长令牌移入高置信，夹具仍拦；令牌内占位才降
    bearer_key = 'H = "Bearer ' + "Z9x8Y7w6" * 3 + '"\n'
    bearer_fake = 'H = "Bearer ' + "fake-" + "Z9x8Y7w6" * 2 + '"\n'
    rc, out = run_spec({"tests/test_app.py": bearer_key})
    case("复审A4：夹具 Bearer 长令牌仍拦截（生产）",
         rc == 1 and "[密钥形状]" in out and "Bearer" in out)
    rc, out = run_spec({"tests/test_app.py": bearer_fake})
    case("Bearer 令牌内占位标记降告警", rc == 0 and "降告警" in out)
    rc, out = run_spec({"backend/core-rust/src/gate.rs": fake_key})
    case("洞2：自豁免文件 gate.rs 路径密钥仍拦截",
         rc == 1 and "[密钥形状]" in out and "自豁免文件仍扫密钥" in out)
    rc, out = run_spec({"backend/core-rust/src/gate.rs": real_home_line})
    case("洞2：自豁免文件真实本机路径仍拦截",
         rc == 1 and "[本机路径]" in out and "豁免不豁免泄露" in out)
    big_clean = ("a" * 100 + "\n") * 90000  # >8MB
    rc, out = run_spec({"big.txt": big_clean + fake_key})
    case("洞3：>8MB 文件密钥不静默跳过（全文扫拦截）",
         rc == 1 and "[密钥形状]" in out and "大文件>8MB已扫 1" in out)
    rc, out = run_spec({"big.txt": big_clean})
    case(">8MB 干净文件放行且明标已扫", rc == 0 and "大文件>8MB已扫 1" in out)
    rc, out = run_spec({"notes.md.bak": "旧备份。\n"})
    case("备份文件入仓硬拦（单判定含备份类）",
         rc == 1 and "[备份文件]" in out)
    rc, out = run_spec(fixtures["clean"],
                       env={"CONSOLE_CORE_BIN": "/nonexistent/console-core"})
    case("Rust 二进制缺失 → 退2 拒绝放行（fail-closed 不回落假绿）",
         rc == 2 and "拒绝放行" in out)
    rc, out = run_spec({"bad\tname.py": "x = 1\n"})
    case("文件名含 tab 干净内容放行（Rust 单判定无 TSV 限制）", rc == 0)
    # 回滚降级（明标非等价，三洞同堵）
    rc, out = run_spec(fixtures["clean"], env={"GATE_RUST_SCAN": "0"})
    case("回滚干净仓放行并明标降级非等价",
         rc == 0 and "回滚降级" in out and "非等价" in out)
    rc, out = run_spec({"tests/test_app.py": fake_key},
                       env={"GATE_RUST_SCAN": "0"})
    case("回滚洞1：夹具高置信密钥仍拦截", rc == 1 and "[密钥形状]" in out)
    rc, out = run_spec({"backend/core-rust/src/gate.rs": fake_key},
                       env={"GATE_RUST_SCAN": "0"})
    case("回滚洞2：自豁免密钥仍拦截", rc == 1 and "[密钥形状]" in out)
    rc, out = run_spec({"big.txt": big_clean + fake_key},
                       env={"GATE_RUST_SCAN": "0"})
    case("回滚洞3：>8MB 密钥照扫拦截", rc == 1 and "[密钥形状]" in out)
    rc, out = run_spec({"notes.md.bak": "旧备份。\n",
                        "backend/data/raw.json": "{}\n"},
                       env={"GATE_RUST_SCAN": "0"})
    case("回滚运行态/备份路径硬规则与 Rust 同表（防复发同步）",
         rc == 1 and "[运行态路径]" in out and "[备份文件]" in out)
    # gate 防复发（刑部条件1-3）：干净快照被路径规则拦（不看内容）
    clean_snap = {"backend/data/clean.json":
                  '{"generatedAt":"2026-01-01T00:00:00Z","demo":true}\n',
                  "backend/data/.gitkeep": "",
                  "public/.gitkeep": "",
                  "backend/examples/x.example.json": "{}\n"}
    rc, out = run_spec(clean_snap)
    case("条件2：干净快照（占位日期+demo声明）仍被运行态路径规则拦（生产）",
         rc == 1 and "backend/data/clean.json:0" in out and "[运行态路径]" in out
         and ".gitkeep:0" not in out and "x.example.json:0" not in out)
    rc, out = run_spec(clean_snap, env={"GATE_RUST_SCAN": "0"})
    case("条件2：干净快照仍被运行态路径规则拦（回滚同表）",
         rc == 1 and "backend/data/clean.json:0" in out and "[运行态路径]" in out)
    rc, out = run_spec({"public/feed.json": "{}\n",
                        "backend/hud/quota.json": "{}\n",
                        "backend/platform-points/points-live.json": "{}\n",
                        "sub/app.db": "x", "sub/.env.local": "x=1\n",
                        ".env.example": "x=\n"})
    case("条件2：public/quota/points-live/db/.env 运行态全拦，.env.example 放行",
         rc == 1 and all(s in out for s in ("public/feed.json:0",
                                            "backend/hud/quota.json:0",
                                            "points-live.json:0",
                                            "sub/app.db:0", "sub/.env.local:0"))
         and ".env.example:0" not in out)
    # 稳定收口条件1（2026-12-19）：*-live.json 路径硬规则双路同表，
    # 干净内容也拦；样例 -live.example.json / live.json 不误伤
    live_snap = {"backend/orca/acp-live.json": "{}\n",
                 "backend/examples/quota-live.example.json": "{}\n",
                 "src/live.json": "{}\n"}
    rc, out = run_spec(live_snap)
    case("稳定收口条件1：*-live.json 干净快照被路径规则拦（生产），样例不误伤",
         rc == 1 and "backend/orca/acp-live.json:0" in out
         and "[运行态路径]" in out
         and "quota-live.example.json:0" not in out
         and "src/live.json:0" not in out)
    rc, out = run_spec(live_snap, env={"GATE_RUST_SCAN": "0"})
    case("稳定收口条件1：*-live.json 干净快照被路径规则拦（回滚同表）",
         rc == 1 and "backend/orca/acp-live.json:0" in out
         and "[运行态路径]" in out
         and "quota-live.example.json:0" not in out)
    # 条件1：同步清单 git 口径 + 清单断言（已跟踪运行态中止，
    # 未跟踪被忽略运行态不进清单）
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        build(td, {".gitignore": "backend/data/*\n!backend/data/.gitkeep\n",
                   "backend/data/.gitkeep": "",
                   "backend/data/clean.json": "{}\n",
                   "ok.txt": "ok\n"})
        subprocess.run(["git", "-C", td, "init", "-q"], check=True)
        subprocess.run(["git", "-C", td, "add", "-f", ".gitignore",
                        "backend/data/.gitkeep", "backend/data/clean.json",
                        "ok.txt"], check=True)
        (root / "backend/data/untracked.json").write_text("{}\n")
        files, _missing = sync_manifest(root)
        violations = assert_manifest(files)
        case("条件1：清单 git 口径含已跟踪运行态、不含未跟踪被忽略运行态",
             "backend/data/clean.json" in files
             and "backend/data/untracked.json" not in files
             and violations == [("backend/data/clean.json",
                                 "backend/data/* 运行态数据目录")])
        out_file = root / "sync.paths"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main([td, "--manifest", "--out", str(out_file)])
        case("条件1：清单断言命中直接中止（退1且不写清单）",
             rc == 1 and "清单断言中止" in buf.getvalue()
             and not out_file.exists())
        subprocess.run(["git", "-C", td, "rm", "-q", "--cached",
                        "backend/data/clean.json"], check=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main([td, "--manifest", "--out", str(out_file)])
        case("条件1：运行态移出跟踪后清单断言通过并写清单",
             rc == 0 and out_file.exists()
             and "backend/data/clean.json" not in out_file.read_text())
    # 条件3：上传前扫确切上传集（只扫清单，清单外脏文件不影响，
    # 清单内运行态/缺失拒绝放行）
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        build(td, {"ok.txt": "ok\n",
                   "backend/data/clean.json": "{}\n",
                   "dirty-outside.md": "本机的 /home/alice/workspace。\n"})
        paths = root / "batch.paths"
        paths.write_text("ok.txt\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main([td, "--upload-set", str(paths)])
        case("条件3：确切上传集只扫清单（清单外脏文件不误伤）",
             rc == 0 and "确切上传集" in buf.getvalue())
        paths.write_text("ok.txt\nbackend/data/clean.json\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main([td, "--upload-set", str(paths)])
        case("条件3：上传集含干净运行态快照被清单断言中止",
             rc == 1 and "清单断言中止" in buf.getvalue())
        paths.write_text("ok.txt\nmissing.txt\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main([td, "--upload-set", str(paths)])
        case("条件3：上传集文件缺失拒绝放行（fail-closed）", rc == 1)
        paths.write_text("", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main([td, "--upload-set", str(paths)])
        case("条件3：空上传集退2不假绿", rc == 2)
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="推公开仓前隐私扫描闸门", add_help=False)
    ap.add_argument("root", nargs="?", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--config")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--manifest", action="store_true",
                    help="生成同步清单（git ls-files --exclude-standard 口径）"
                         "并做清单断言，命中运行态路径中止")
    ap.add_argument("--out", help="--manifest 清单写到此文件（断言过才写）")
    ap.add_argument("--upload-set",
                    help="上传前扫确切上传集：逐行相对路径清单文件")
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(__doc__)
        return 0
    if args.selftest:
        return _selftest()
    root = Path(args.root).expanduser()
    if not root.is_dir():
        print(f"目录不存在: {root}", file=sys.stderr)
        return 2
    layers = build_layers(Path(__file__).resolve().parent, args.config)
    if args.manifest:
        # 条件1：同步清单走 git 口径 + 清单断言命中运行态直接中止
        try:
            files, missing = sync_manifest(root)
        except Exception as e:
            print(f"✗ 同步清单生成失败（git ls-files --exclude-standard）：{e}"
                  "（fail-closed，不回落目录遍历）", file=sys.stderr)
            return 2
        violations = assert_manifest(files)
        if violations:
            print(f"✗ 清单断言中止：同步清单命中 {len(violations)} 条运行态路径，"
                  "不输出清单、不许上传（先把运行态文件移出跟踪/上传集）：",
                  file=sys.stderr)
            for rel, rule in violations:
                print(f"  ✗ {rel} [运行态路径] {rule}", file=sys.stderr)
            return 1
        print(f"同步清单断言通过：git ls-files --cached --others "
              f"--exclude-standard 口径 {len(files)} 个文件"
              f"（已跟踪已删不进清单 {missing}），运行态路径 0 命中",
              file=sys.stderr)
        if args.out:
            Path(args.out).expanduser().write_text(
                "\n".join(files) + "\n", encoding="utf-8")
            print(f"清单已写 {args.out}（上传前再跑 --upload-set {args.out} 扫确切集）",
                  file=sys.stderr)
        else:
            print("\n".join(files))
        return 0
    if args.upload_set:
        # 条件3：上传前扫确切上传集，先清单断言再只扫清单
        try:
            exact = read_upload_set(args.upload_set)
        except OSError as e:
            print(f"✗ 上传集清单读失败：{args.upload_set}（{e}），拒绝放行",
                  file=sys.stderr)
            return 2
        if not exact:
            print("✗ 上传集清单为空，拒绝放行（空集不等于已扫）", file=sys.stderr)
            return 2
        violations = assert_manifest(exact)
        if violations:
            print(f"✗ 清单断言中止：确切上传集命中 {len(violations)} 条运行态路径，"
                  "不许上传：", file=sys.stderr)
            for rel, rule in violations:
                print(f"  ✗ {rel} [运行态路径] {rule}", file=sys.stderr)
            return 1
        print(f"确切上传集清单断言通过（{len(exact)} 个文件，运行态 0 命中），"
              "继续扫清单内容：", file=sys.stderr)
        return run_scan(root, layers, exact=exact,
                        files_from=str(Path(args.upload_set).expanduser()))
    return run_scan(root, layers)


if __name__ == "__main__":
    sys.exit(main())
