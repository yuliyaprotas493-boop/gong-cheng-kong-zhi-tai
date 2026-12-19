#!/usr/bin/env python3
"""gate-band-scan.py — 推云前私人名单带扫 wrapper（程序强制入口）

背景（加速前端18，前端17刑部条件2后半）：此前带扫判据是人工流程
——未设 GATE_SCAN_PRIVATE_CONF 时裸跑 gate-push-scan.py 只扫内置
演示名、照样 exit 0，靠人核「配置来源」行条数。本 wrapper 把三件
套程序化，推云前唯一入口（裸跑 gate 不算带扫）：

  1. 强制显式仓外私有配置：--config 或环境变量
     GATE_SCAN_PRIVATE_CONF 必须其一给出且非空（两者都给须指向同一
     文件），否则退 2，堵未设 env 盲区。配置 resolve 后必须在仓库
     外、文件权限 owner-only（mode & 0o077 == 0）、不在上传集清单
     内（清单条目 resolve 后与配置相等即退 2，含 ../ 穿越写法）。
  2. 条数对账程序化：必填 --expect-external N（金丝雀 1 条 + 真实
     名单条数，N >= 2）。wrapper 先核私有配置 private_names 去重
     条数 == N，再解析每次 gate 输出「配置来源」行的外接/总数对账：
     外接须等于 |仓内 conf 名单 ∪ 私有名单|，总数须等于
     |内置演示名 ∪ 仓内 conf 名单 ∪ 私有名单|（并集口径：真实名与
     内置演示名重叠时总数小于 2+N 属正常，按并集算不误拦，重叠
     条数明标；仓内 conf 现为空数组）。对不上退 2 不放行。
  3. 金丝雀自检程序化：私有配置须有 canary_name 字段且其值在
     private_names 内（gate 双路忽略未知键，--selftest 实测 Rust
     生产与 Python 回滚均可）。wrapper 在仓外临时目录造含金丝雀
     文件与干净文件各一份清单跑 gate --upload-set：含金丝雀须
     exit 1、干净须 exit 0，不过退 2。金丝雀/真实名绝不打印、
     不落仓库，临时文件用后删；gate 输出透传前逐条脱敏名单条目
     与私有配置路径，不透传含名单的 snippet 原文。

正式扫跑 gate-push-scan.py --upload-set <清单> 带显式配置，透传
exit 码 0/1；配置/对账/自检任一失败退 2（覆盖正式扫 exit 码，
不放行）。--evidence FILE 可选写证据 JSON：只含条数、各步 exit
码、时间、清单文件数与清单 sha256，不含名单/金丝雀/私有路径。

加速前端19（刑部前端18条件2+3）：evidence 路径守卫——resolve 后
等于私有配置、落在上传集条目内（别名/symlink/穿越/hardlink 同
文件判定）、或等于清单文件本身时，在正式扫前退 2 且原文件未动，
证据不许覆盖被扫内容/配置/清单（证据是目录等既有失败行为不
回归，仍退 2 不静默）。前端19刑部封驳返工：守卫改入口先行——
run_band 入口先对全部已知候选（清单路径、--config 与 env 两处
配置候选，各自 strip/expanduser/resolve，含别名/symlink/
hardlink 同文件判定）一并守卫，再做任何可能抛错的校验（双给
不一致、清单不存在/是目录等早期失败不再让 finally 证据覆盖
配置）；上传集条目守卫在清单读成功后、其余校验前补齐；清单
缺失/读失败时条目未知，证据不写（防覆盖未知条目，明标口径），
其余失败路径（未设配置等，指向非受保护文件时）证据照写
wrapper_exit=2。证据新增 engine（rust / python-rollback
明标降级，依 GATE_RUST_SCAN 实际判定路判定）与仓库绑定 git
HEAD sha（取不到明标 null 不编造，不写绝对私有路径/名单）。
小硬化：短配置名（basename 长 <4）透传全长整词脱敏防误伤正文；
条数解析锚定「配置来源」行行尾计数（root 名/文件名/snippet
伪造计数不再误拦或冒充，真计数不符仍退 2）。

用法（仓库根）：
  python3 scripts/gate-band-scan.py --upload-set <确切上传集清单> \\
      --expect-external <金丝雀1+真实条数> \\
      --config <仓外私有配置路径> [--evidence <证据JSON路径>]
  或 GATE_SCAN_PRIVATE_CONF=<仓外私有配置路径> python3 \\
      scripts/gate-band-scan.py --upload-set <清单> --expect-external N
  python3 scripts/gate-band-scan.py --selftest

退出码：0 带扫通过 / 1 正式扫命中拦截 / 2 配置、对账、自检或
用法错误（拒绝放行）。真实名单未填时本 wrapper 只能证明机制，
不报已带扫/可推云端。
"""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# 内置演示名与 gate-push-scan.py DEFAULT_CONF / gate.rs 同表；
# 拼接构造，本文件不落名单字面量（本文件不在 gate 自豁免表内，
# 落字面量会被带扫自拦）。gate 改内置名时此处须同步，否则对账
# fail-closed 退 2 明标，不假绿。
BUILTIN_NAMES = frozenset({"demo_" + "private_" + "a",
                           "demo_" + "private_" + "b"})
# 条数只认「配置来源」行行尾的真计数（gate 双路同格式）；
# root 名/文件名/snippet 里伪造的计数行不锚定、不解析（前端19）。
COUNT_RE = re.compile(
    r"（私人名单\s*(\d+)\s*条[，,]\s*外接\s*(\d+)\s*条含自豁免复核）\s*$")
GATE_TIMEOUT_SEC = 300


class BandError(Exception):
    """配置/对账/自检失败：退 2 拒绝放行。消息不含名单条目。"""


def gate_script() -> Path:
    return Path(__file__).resolve().parent / "gate-push-scan.py"


def parse_counts(out: str):
    """解析 gate「配置来源」行 -> (总数, 外接)；无此行返回 None。
    锚定行首「配置来源：」+ 行尾真计数：扫描范围行的 root 名、
    命中 snippet、配置来源行内文件名里伪造的计数都不解析，
    防伪造误拦/冒充（前端19 刑部条件3）；真计数不符仍由
    reconcile 退 2。"""
    for line in (out or "").splitlines():
        if line.startswith("配置来源："):
            m = COUNT_RE.search(line)
            if m:
                return int(m.group(1)), int(m.group(2))
    return None


def redact(text: str, names, config_path: Path) -> str:
    """透传 gate 输出前脱敏：名单条目（大小写不敏感）与私有配置
    路径/文件名一律替换，不让真实名进终端与日志。"""
    out = text or ""
    for name in sorted(names, key=len, reverse=True):
        if name:
            out = re.sub(re.escape(name), "〈名单条目已脱敏〉", out,
                         flags=re.IGNORECASE)
    out = out.replace(str(config_path), "〈仓外私有配置〉")
    if len(config_path.name) >= 4:
        out = out.replace(config_path.name, "〈仓外私有配置〉")
    elif config_path.name:
        # 短配置名（basename <4，如 a.b）也全长脱敏（前端19）：
        # 整词替换（前后非词字符/点/连字符才算独立出现），
        # 防误伤正文里含该子串的正常词（如 xa.bx 不动）。
        out = re.sub(
            r"(?<![\w.\-])" + re.escape(config_path.name)
            + r"(?![\w.\-])",
            "〈仓外私有配置〉", out)
    return out


def run_gate(root: Path, config_path: Path, upload_set: Path):
    """跑 gate --upload-set 带显式配置，捕获输出不直接透传。
    子进程环境剥离 GATE_SCAN_PRIVATE_CONF，只认 --config 一处，
    防 env 与 --config 双层加载不同文件。返回 (exit, stdout, stderr)。"""
    env = dict(os.environ)
    env.pop("GATE_SCAN_PRIVATE_CONF", None)
    cmd = [sys.executable, str(gate_script()), str(root),
           "--config", str(config_path),
           "--upload-set", str(upload_set)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=GATE_TIMEOUT_SEC, env=env)
    except subprocess.TimeoutExpired:
        raise BandError("gate 运行超时，拒绝放行") from None
    except OSError:
        raise BandError("gate 启动失败，拒绝放行") from None
    return proc.returncode, proc.stdout, proc.stderr


def repo_conf_names():
    """仓内可选层 gate-scan.conf.json 的 private_names 集合（与 gate
    同口径：文件缺失/解析失败按空层跳过；形状错 fail-closed 退 2，
    与 gate 双路可选层形状错退 2 一致）。"""
    p = gate_script().parent / "gate-scan.conf.json"
    if not p.is_file():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return set()
    if not isinstance(data, dict) or "private_names" not in data:
        return set()
    arr = data["private_names"]
    if (not isinstance(arr, list)
            or any(not isinstance(x, str) or not x
                   or x[0].isspace() or x[-1].isspace() for x in arr)):
        raise BandError("仓内 gate-scan.conf.json private_names 形状错误，"
                        "拒绝放行（先修仓内 conf）")
    return set(arr)


def resolve_config(cli_config):
    """强制显式配置：--config 或 env 其一非空；两者都给须同一文件。"""
    cli = (cli_config or "").strip()
    env = os.environ.get("GATE_SCAN_PRIVATE_CONF", "").strip()
    if not cli and not env:
        raise BandError("未给显式私有配置（--config 与 "
                        "GATE_SCAN_PRIVATE_CONF 均未设/为空）："
                        "未带扫私人名单，拒绝放行")
    if cli and env:
        if (Path(cli).expanduser().resolve()
                != Path(env).expanduser().resolve()):
            raise BandError("--config 与 GATE_SCAN_PRIVATE_CONF 指向"
                            "不同文件，只许给一处，拒绝放行")
    return Path(cli or env).expanduser().resolve()


def config_candidates(cli_config):
    """全部已知配置候选（前端19返工）：--config 与 env 两处各自
    strip 后非空者，expanduser/resolve（与 resolve_config 同
    口径）。守卫须在 resolve_config 校验（双给不一致/未设）之前
    对两处候选一并先行，否则早期抛错时 finally 证据会覆盖未
    守卫的那处配置。"""
    out = []
    for raw in ((cli_config or "").strip(),
                os.environ.get("GATE_SCAN_PRIVATE_CONF", "").strip()):
        if raw:
            out.append(Path(raw).expanduser().resolve())
    return out


def _same_file(a: Path, b: Path) -> bool:
    """两路径是否同一文件：resolve 相等（别名/symlink/穿越）或
    同 inode（hardlink，resolve 不等也算同一文件）。任一不存在
    时只比 resolve，不抛错。"""
    if a == b:
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def guard_evidence(evidence_arg, repo: Path, config_paths,
                   upload_path: Path, entries):
    """evidence 路径守卫（前端19 刑部条件2、返工入口先行）：
    resolve 后等于任一配置候选（--config/env 两处，含别名/
    symlink/穿越/hardlink 同文件）、落在上传集条目内、或等于
    清单文件本身时退 2——证据在扫后写，指向这些文件会覆盖
    被扫内容/销毁名单/改清单，扫的就不是最终上传内容。入口
    先守全部已知候选（清单+两处配置），条目在清单读成功后
    补齐，均在任何其余校验与 gate 跑之前，被指文件未动。
    evidence 是目录等既有行为不回归：不在此放行，写证据时
    OSError 仍退 2 不静默。返回 resolve 后证据路径或 None。"""
    if not evidence_arg:
        return None
    ep = Path(evidence_arg).expanduser().resolve()
    if config_paths is None:
        config_paths = []
    elif isinstance(config_paths, (str, Path)):
        config_paths = [config_paths]
    for config_path in config_paths:
        if config_path is not None and _same_file(ep, Path(config_path)):
            raise BandError("--evidence 指向私有配置本身，证据会覆盖"
                            "销毁名单，拒绝放行（换仓外证据路径）")
    if upload_path is not None and _same_file(ep, upload_path.resolve()):
        raise BandError("--evidence 指向上传集清单文件本身，证据会"
                        "覆盖清单，拒绝放行（换证据路径）")
    for entry in entries:
        p = Path(entry).expanduser()
        resolved = (p if p.is_absolute() else repo / p).resolve()
        if _same_file(ep, resolved):
            raise BandError("--evidence 落在上传集条目内，证据会"
                            "覆盖被扫文件（扫的不是最终上传内容），"
                            "拒绝放行（换上传集外证据路径）")
    return ep


def scan_engine() -> str:
    """实际判定路（与 gate-push-scan.py run_scan 同口径）：
    GATE_RUST_SCAN=0（strip 后）走 Python 回滚降级，明标
    python-rollback 非等价；其余走 Rust 生产单判定。二进制缺失
    时 gate 退 2 拒绝放行、不会回落，engine 仍记 rust 不编造。"""
    if os.environ.get("GATE_RUST_SCAN", "").strip() == "0":
        return "python-rollback"
    return "rust"


def repo_git_head(repo: Path):
    """仓库绑定：git HEAD sha（40 位 hex）。取不到（非 git 仓/
    无提交/git 不可用）明标 None，不编造、不写绝对私有路径。"""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    sha = (proc.stdout or "").strip()
    if proc.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha):
        return sha
    return None


def load_private_config(config_path: Path, repo: Path, upload_entries):
    """配置硬校验，返回 (private_names 去重集合, canary_name)。
    任一不过抛 BandError（退 2），消息不回显条目内容与配置路径。"""
    if not config_path.is_file():
        raise BandError("显式私有配置不存在或不是文件，拒绝放行")
    if config_path == repo or repo in config_path.parents:
        raise BandError("私有配置在仓库内（resolve 后判定），"
                        "真实名单不许入仓，拒绝放行")
    mode = stat.S_IMODE(config_path.stat().st_mode)
    if mode & 0o077:
        raise BandError(f"私有配置权限过宽（mode {mode:04o}，须 "
                        "owner-only 如 0600），拒绝放行")
    for entry in upload_entries:
        p = Path(entry).expanduser()
        resolved = (p if p.is_absolute() else repo / p).resolve()
        if _same_file(resolved, config_path):
            raise BandError("私有配置在上传集清单内，拒绝放行")
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        raise BandError("私有配置解析失败，拒绝放行") from None
    if not isinstance(data, dict):
        raise BandError("私有配置不是 JSON 对象，拒绝放行")
    names = data.get("private_names")
    if (not isinstance(names, list) or not names
            or any(not isinstance(x, str) or not x
                   or x[0].isspace() or x[-1].isspace() for x in names)):
        raise BandError("私有配置 private_names 形状错误（须非空字符串"
                        "数组、无首尾空白），拒绝放行")
    canary = data.get("canary_name")
    if (not isinstance(canary, str) or not canary
            or canary[0].isspace() or canary[-1].isspace()):
        raise BandError("私有配置缺 canary_name 字段（或形状错误），"
                        "金丝雀自检无法程序化，拒绝放行")
    name_set = set(names)
    if canary not in name_set:
        raise BandError("canary_name 不在 private_names 内，"
                        "金丝雀自检无意义，拒绝放行")
    return name_set, canary


def reconcile(counts, expect_external, name_set, conf_names, step):
    """条数对账：gate 外接/总数须与并集口径算出值相等。"""
    if counts is None:
        raise BandError(f"{step}：gate 输出无配置来源条数行，"
                        "对账无据，拒绝放行")
    total, external = counts
    want_external = len(conf_names | name_set)
    want_total = len(BUILTIN_NAMES | conf_names | name_set)
    if external != want_external or total != want_total:
        raise BandError(
            f"{step}：条数对账不符（gate 外接 {external}/总数 {total}，"
            f"预期外接 {want_external}/总数 {want_total}，"
            f"--expect-external {expect_external}），拒绝放行")
    return total, external


def canary_selfcheck(repo: Path, config_path: Path, canary: str,
                     expect_external, name_set, conf_names):
    """金丝雀自检：仓外临时目录含金丝雀文件须 exit 1、干净须
    exit 0，且两跑条数对账。输出不透传（snippet 含金丝雀）。
    返回 (含金丝雀exit, 干净exit)。"""
    with tempfile.TemporaryDirectory(prefix="gate-band-") as td:
        tmp = Path(td).resolve()
        if tmp == repo or repo in tmp.parents:
            raise BandError("临时目录落在仓库内，金丝雀不落仓，拒绝放行")
        dirty = tmp / "probe-a.txt"
        clean = tmp / "probe-b.txt"
        dirty.write_text(canary + "\n", encoding="utf-8")
        clean.write_text("干净探针内容。\n", encoding="utf-8")
        dirty_list = tmp / "probe-a.paths"
        clean_list = tmp / "probe-b.paths"
        dirty_list.write_text("probe-a.txt\n", encoding="utf-8")
        clean_list.write_text("probe-b.txt\n", encoding="utf-8")
        rc_dirty, out_d, err_d = run_gate(tmp, config_path, dirty_list)
        rc_clean, out_c, err_c = run_gate(tmp, config_path, clean_list)
    # TemporaryDirectory 退出即删，含金丝雀临时文件不留存。
    if rc_dirty != 1:
        raise BandError(f"金丝雀自检失败：含金丝雀文件 gate exit "
                        f"{rc_dirty}（须 1），带扫未真生效，拒绝放行")
    if rc_clean != 0:
        raise BandError(f"金丝雀自检失败：干净文件 gate exit "
                        f"{rc_clean}（须 0），拒绝放行")
    reconcile(parse_counts(out_d + err_d), expect_external,
              name_set, conf_names, "金丝雀含名跑")
    reconcile(parse_counts(out_c + err_c), expect_external,
              name_set, conf_names, "金丝雀干净跑")
    return rc_dirty, rc_clean


def run_band(repo: Path, upload_set_arg, expect_external, cli_config,
             evidence_arg):
    ev = {"schema": "gate-band-scan-evidence/v1",
          "at": datetime.now().astimezone().isoformat(timespec="seconds"),
          "expect_external": expect_external,
          "private_names_dedup_count": None,
          "gate_external_count": None,
          "gate_total_count": None,
          "expected_total_count": None,
          "builtin_overlap_count": None,
          "canary_dirty_exit": None,
          "canary_clean_exit": None,
          "formal_exit": None,
          "wrapper_exit": None,
          "upload_set_file_count": None,
          "upload_set_sha256": None,
          "config_outside_repo": None,
          "config_owner_only": None,
          "config_in_upload_set": None,
          # 引擎与仓库绑定（前端19）：engine 依 GATE_RUST_SCAN
          # 实际判定路，python-rollback 明标降级非等价；git_head
          # 取不到明标 null，不写绝对私有路径/名单。
          "engine": scan_engine(),
          "git_head": repo_git_head(repo)}
    evidence_blocked = False
    evidence_path = None

    def _guard(config_paths, upload_path, entries):
        nonlocal evidence_blocked, evidence_path
        try:
            evidence_path = guard_evidence(
                evidence_arg, repo, config_paths, upload_path, entries)
        except BandError:
            # 证据指向受保护文件：finally 不许再写它，原文件未动。
            evidence_blocked = True
            raise
        except Exception:
            # 守卫自身异常（resolve 环/expanduser 失败等）同样
            # fail-closed：证据不写、退 2，不让 finally 盲写。
            evidence_blocked = True
            raise BandError("evidence 路径守卫校验失败，拒绝放行"
                            "（换仓外证据路径）") from None

    try:
        # evidence 守卫入口先行（前端19刑部封驳返工）：先对全部
        # 已知候选（清单路径 + cli/env 两处配置候选，含别名/
        # symlink/hardlink）一并守卫，再做任何可能抛错的校验
        # ——双给不一致、清单不存在/是目录等早期失败时 finally
        # 不再覆盖配置。候选收集本身抛错同样不写证据退 2。
        try:
            upload_path = (Path(upload_set_arg).expanduser()
                           if upload_set_arg else None)
            candidates = config_candidates(cli_config)
        except Exception:
            evidence_blocked = True
            raise BandError("清单/配置候选路径解析失败，拒绝放行"
                            "（证据未写）") from None
        _guard(candidates, upload_path, [])
        entries = []
        raw = None
        if upload_path is None:
            # 清单缺失：上传集条目未知，证据不写（明标口径，
            # 防覆盖未知条目）；下方 --upload-set 必填退 2。
            evidence_blocked = True
        else:
            try:
                raw = upload_path.read_bytes()
                entries = [ln.strip() for ln in
                           raw.decode("utf-8").splitlines() if ln.strip()]
            except (OSError, UnicodeDecodeError):
                # 清单读失败：条目未知，证据不写（明标口径），
                # 不许 finally 写进未知条目/仓内文件。
                evidence_blocked = True
                raise BandError("上传集清单读失败，拒绝放行"
                                "（条目未知，证据未写）") from None
            # 条目守卫在清单读成功后、其余校验前补齐。
            _guard([], None, entries)
        # 配置候选已在入口一并守卫，此处只做双给/未设校验。
        config_path = resolve_config(cli_config)
        if expect_external is None or expect_external < 2:
            raise BandError("--expect-external 必填且须 >= 2"
                            "（金丝雀 1 条 + 真实名单至少 1 条）")
        if not upload_set_arg:
            raise BandError("--upload-set 必填（确切上传集清单）")
        if not entries:
            raise BandError("上传集清单为空，拒绝放行（空集不等于已扫）")
        ev["upload_set_file_count"] = len(entries)
        ev["upload_set_sha256"] = hashlib.sha256(raw).hexdigest()
        name_set, canary = load_private_config(config_path, repo, entries)
        ev["config_outside_repo"] = True
        ev["config_owner_only"] = True
        ev["config_in_upload_set"] = False
        ev["private_names_dedup_count"] = len(name_set)
        if len(name_set) != expect_external:
            raise BandError(
                f"条数对账不符：私有配置 private_names 去重 "
                f"{len(name_set)} 条 != --expect-external "
                f"{expect_external}（重复条目去重计数，查漏填/重复），"
                "拒绝放行")
        conf_names = repo_conf_names()
        ev["expected_total_count"] = len(
            BUILTIN_NAMES | conf_names | name_set)
        ev["builtin_overlap_count"] = len(BUILTIN_NAMES & name_set)
        rc_dirty, rc_clean = canary_selfcheck(
            repo, config_path, canary, expect_external, name_set,
            conf_names)
        ev["canary_dirty_exit"] = rc_dirty
        ev["canary_clean_exit"] = rc_clean
        rc, out, err = run_gate(repo, config_path, upload_path)
        ev["formal_exit"] = rc
        sys.stdout.write(redact(out, name_set, config_path))
        sys.stderr.write(redact(err, name_set, config_path))
        if rc not in (0, 1):
            raise BandError(f"正式扫 gate exit {rc}（配置/运行错误），"
                            "拒绝放行")
        total, external = reconcile(
            parse_counts(out + err), expect_external, name_set,
            conf_names, "正式扫")
        ev["gate_total_count"] = total
        ev["gate_external_count"] = external
        print(f"带扫 wrapper：金丝雀自检 含名 exit {rc_dirty}/干净 "
              f"exit {rc_clean}；条数对账 外接 {external} == 预期 "
              f"{expect_external}、总数 {total}（并集口径，内置演示名"
              f"重叠 {ev['builtin_overlap_count']} 条）；正式扫 "
              f"exit {rc}，上传集 {len(entries)} 个文件；引擎 "
              f"{ev['engine']}"
              f"{'（回滚降级，非等价）' if ev['engine'] != 'rust' else ''}。")
        ev["wrapper_exit"] = rc
        return rc
    except BandError as e:
        print(f"✗ 带扫 wrapper 拒绝放行：{e}", file=sys.stderr)
        ev["wrapper_exit"] = 2
        return 2
    finally:
        # evidence_blocked=证据指向配置候选/上传集/清单已被入口
        # 守卫退 2，或清单缺失/读失败条目未知（前端19返工），
        # 此处绝不写，原文件未动；其余失败路径（未设配置等）
        # 照旧写证据留 wrapper_exit=2，证据是目录等写失败仍退 2。
        if evidence_arg and not evidence_blocked:
            try:
                ep = (evidence_path
                      or Path(evidence_arg).expanduser().resolve())
                ep.parent.mkdir(parents=True, exist_ok=True)
                ep.write_text(json.dumps(ev, ensure_ascii=False,
                                         indent=2) + "\n",
                              encoding="utf-8")
            except OSError:
                print("✗ 带扫证据写入失败", file=sys.stderr)
                # 证据写失败不静默：覆盖为拒绝放行（finally 内改
                # 返回值须 raise，改走 SystemExit 退 2）。
                raise SystemExit(2) from None


def _selftest():
    """隔离临时仓 + 假配置全场景。假名运行时拼接构造，不落仓库
    字面量；断言输出/证据不含假名与配置路径。"""
    import secrets
    tag = secrets.token_hex(4)
    canary = "band" + "scan_canary_" + tag
    fake1 = "band" + "scan_fake_" + tag
    demo_a = "demo_" + "private_" + "a"
    ok = True

    def case(name, cond):
        nonlocal ok
        print(f"[自测] {name} → {'PASS' if cond else 'FAIL'}")
        ok = ok and bool(cond)

    def write_conf(path, names, canary_name="__keep__", mode=0o600):
        data = {"private_names": names}
        if canary_name == "__keep__":
            data["canary_name"] = canary
        elif canary_name is not None:
            data["canary_name"] = canary_name
        path.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(path, mode)
        return path

    with tempfile.TemporaryDirectory(prefix="gate-band-selftest-") as td:
        base = Path(td)
        repo = base / "repo"
        repo.mkdir()
        (repo / "clean.txt").write_text("干净内容。\n", encoding="utf-8")
        (repo / "dirty.txt").write_text(fake1 + "\n", encoding="utf-8")
        (repo / "list-clean.paths").write_text("clean.txt\n",
                                               encoding="utf-8")
        (repo / "list-dirty.paths").write_text("dirty.txt\n",
                                               encoding="utf-8")
        (repo / "list-cfg.paths").write_text("../priv.json\n",
                                             encoding="utf-8")
        conf = write_conf(base / "priv.json", [canary, fake1])
        evidence = base / "evidence.json"

        def run(args, env_conf=None, env_extra=None, root=None):
            env = dict(os.environ)
            env.pop("GATE_SCAN_PRIVATE_CONF", None)
            env.pop("GATE_RUST_SCAN", None)
            if env_conf is not None:
                env["GATE_SCAN_PRIVATE_CONF"] = env_conf
            if env_extra:
                env.update(env_extra)
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()),
                 str(root or repo)] + args,
                capture_output=True, text=True, env=env, timeout=300)
            return proc.returncode, proc.stdout + proc.stderr

        base_args = ["--upload-set", str(repo / "list-clean.paths"),
                     "--expect-external", "2"]
        rc, out = run(base_args)
        case("未设配置退2（堵未设env盲区）", rc == 2)
        rc, out = run(base_args, env_conf="   ")
        case("env纯空白退2", rc == 2)
        in_repo = write_conf(repo / "priv-in.json", [canary, fake1])
        rc, out = run(base_args + ["--config", str(in_repo)])
        case("仓内配置退2", rc == 2)
        wide = write_conf(base / "priv-wide.json", [canary, fake1],
                          mode=0o644)
        rc, out = run(base_args + ["--config", str(wide)])
        case("权限过宽退2", rc == 2)
        rc, out = run(["--upload-set", str(repo / "list-clean.paths"),
                       "--expect-external", "3",
                       "--config", str(conf)])
        case("条数不符退2", rc == 2)
        rc, out = run(["--upload-set", str(repo / "list-clean.paths"),
                       "--expect-external", "1",
                       "--config", str(conf)])
        case("expect-external<2退2", rc == 2)
        no_canary = write_conf(base / "priv-nocanary.json",
                               [canary, fake1], canary_name=None)
        rc, out = run(base_args + ["--config", str(no_canary)])
        case("canary_name缺失退2", rc == 2)
        stray = write_conf(base / "priv-stray.json", [canary, fake1],
                           canary_name=fake1 + "_x")
        rc, out = run(base_args + ["--config", str(stray)])
        case("canary不在名单退2", rc == 2)
        rc, out = run(["--upload-set", str(repo / "list-cfg.paths"),
                       "--expect-external", "2",
                       "--config", str(conf)])
        case("配置在上传集内退2（含../穿越）", rc == 2)
        other = write_conf(base / "priv-other.json", [canary, fake1])
        rc, out = run(base_args + ["--config", str(other)],
                      env_conf=str(conf))
        case("--config与env指向不同文件退2", rc == 2)
        # canary_name 未知键双路忽略实测：直跑 gate 生产/回滚
        for label, extra in (("Rust生产", {}),
                             ("Python回滚", {"GATE_RUST_SCAN": "0"})):
            env = dict(os.environ)
            env.pop("GATE_SCAN_PRIVATE_CONF", None)
            env.update(extra)
            if not extra:
                env.pop("GATE_RUST_SCAN", None)
            proc = subprocess.run(
                [sys.executable, str(gate_script()), str(repo),
                 "--config", str(conf),
                 "--upload-set", str(repo / "list-clean.paths")],
                capture_output=True, text=True, env=env, timeout=300)
            case(f"canary_name未知键{label}路忽略（exit0/外接2/总数4）",
                 proc.returncode == 0
                 and parse_counts(proc.stdout + proc.stderr) == (4, 2))
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(evidence)])
        case("金丝雀自检过+干净上传集exit0", rc == 0)
        case("干净跑输出不含假名/金丝雀",
             canary not in out and fake1 not in out)
        ev_text = evidence.read_text(encoding="utf-8")
        ev = json.loads(ev_text)
        case("证据条数/exit/清单数正确",
             ev["expect_external"] == 2
             and ev["gate_external_count"] == 2
             and ev["gate_total_count"] == 4
             and ev["canary_dirty_exit"] == 1
             and ev["canary_clean_exit"] == 0
             and ev["formal_exit"] == 0
             and ev["wrapper_exit"] == 0
             and ev["upload_set_file_count"] == 1
             and len(ev["upload_set_sha256"]) == 64)
        case("证据无名单/金丝雀/私有路径字面量",
             canary not in ev_text and fake1 not in ev_text
             and str(conf) not in ev_text
             and str(base) not in ev_text)
        rc, out = run(["--upload-set", str(repo / "list-dirty.paths"),
                       "--expect-external", "2",
                       "--config", str(conf)])
        case("含假名上传集exit1", rc == 1)
        case("命中输出脱敏不含假名/金丝雀",
             fake1 not in out and canary not in out
             and "名单条目已脱敏" in out)
        rc, out = run(base_args, env_conf=str(conf))
        case("env给配置干净exit0", rc == 0)
        dup = write_conf(base / "priv-dup.json", [canary, canary, fake1])
        rc, out = run(base_args + ["--config", str(dup)])
        case("重复条目去重对账exit0", rc == 0)
        overlap = write_conf(base / "priv-overlap.json", [canary, demo_a])
        rc, out = run(base_args + ["--config", str(overlap),
                                   "--evidence", str(evidence)])
        ev = json.loads(evidence.read_text(encoding="utf-8"))
        case("真实名与内置演示名重叠并集对账exit0（总数3非4）",
             rc == 0 and ev["gate_total_count"] == 3
             and ev["builtin_overlap_count"] == 1)
        # ---- 前端19：evidence 守卫（刑部条件2）----
        conf_before = conf.read_bytes()
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(conf)])
        case("evidence指向私有配置退2且配置未动",
             rc == 2 and conf.read_bytes() == conf_before)
        ev_link = base / "ev-link.json"
        ev_link.symlink_to(conf)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(ev_link)])
        case("evidence symlink别名指向配置退2且配置未动",
             rc == 2 and conf.read_bytes() == conf_before)
        ev_hard = base / "ev-hard.json"
        os.link(conf, ev_hard)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(ev_hard)])
        case("evidence hardlink指向配置退2且配置未动",
             rc == 2 and conf.read_bytes() == conf_before)
        clean_before = (repo / "clean.txt").read_bytes()
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence",
                                   str(repo / "clean.txt")])
        case("evidence落在上传集条目内退2且原文件未动",
             rc == 2
             and (repo / "clean.txt").read_bytes() == clean_before)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence",
                                   str(base / "sub" / ".." / "repo"
                                       / "clean.txt")])
        case("evidence穿越路径落上传集退2且原文件未动",
             rc == 2
             and (repo / "clean.txt").read_bytes() == clean_before)
        ev_hard2 = base / "ev-hard2.json"
        os.link(repo / "clean.txt", ev_hard2)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(ev_hard2)])
        case("evidence hardlink落上传集退2且原文件未动",
             rc == 2
             and (repo / "clean.txt").read_bytes() == clean_before)
        list_before = (repo / "list-clean.paths").read_bytes()
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence",
                                   str(repo / "list-clean.paths")])
        case("evidence指向清单文件退2且清单未动",
             rc == 2
             and (repo / "list-clean.paths").read_bytes()
             == list_before)
        ev_dir = base / "ev-dir"
        ev_dir.mkdir()
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(ev_dir)])
        case("evidence是目录退2不静默（既有行为不回归）", rc == 2)
        # ---- 前端19返工：守卫入口先行（刑部封驳 4 例+同类）----
        other_before = other.read_bytes()
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(conf)],
                      env_conf=str(other))
        case("双给不一致evidence指cli配置退2且未动",
             rc == 2 and conf.read_bytes() == conf_before
             and other.read_bytes() == other_before)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(other)],
                      env_conf=str(other))
        case("双给不一致evidence指env配置退2且未动",
             rc == 2 and conf.read_bytes() == conf_before
             and other.read_bytes() == other_before)
        ev_link2 = base / "ev-link2.json"
        ev_link2.symlink_to(other)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(ev_link2)],
                      env_conf=str(other))
        case("双给不一致evidence symlink别名指env配置退2且未动",
             rc == 2 and other.read_bytes() == other_before)
        missing_list = base / "nope.paths"
        rc, out = run(["--upload-set", str(missing_list),
                       "--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(conf)])
        case("清单不存在evidence指配置退2且配置未动",
             rc == 2 and conf.read_bytes() == conf_before)
        rc, out = run(["--upload-set", str(repo),
                       "--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(conf)])
        case("清单是目录evidence指配置退2且配置未动",
             rc == 2 and conf.read_bytes() == conf_before)
        rc, out = run(["--upload-set", str(missing_list),
                       "--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(repo / "clean.txt")])
        case("清单不存在evidence指仓内条目退2且原文件未动",
             rc == 2
             and (repo / "clean.txt").read_bytes() == clean_before)
        ev_sentinel = base / "ev-sentinel.json"
        ev_sentinel.write_text("sentinel\n", encoding="utf-8")
        rc, out = run(["--upload-set", str(missing_list),
                       "--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(ev_sentinel)])
        case("清单读失败条目未知证据不写（仓外安全路径亦不写）",
             rc == 2
             and ev_sentinel.read_text(encoding="utf-8")
             == "sentinel\n")
        rc, out = run(["--upload-set", str(missing_list),
                       "--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(missing_list)])
        case("清单不存在evidence指清单路径退2且不造文件",
             rc == 2 and not missing_list.exists())
        rc, out = run(["--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(repo / "clean.txt")])
        case("清单缺失evidence指仓内文件退2且原文件未动",
             rc == 2
             and (repo / "clean.txt").read_bytes() == clean_before)
        rc, out = run(base_args + ["--evidence", str(evidence)])
        ev = json.loads(evidence.read_text(encoding="utf-8"))
        case("未设配置失败证据照写wrapper_exit=2（既有口径保留）",
             rc == 2 and ev["wrapper_exit"] == 2
             and ev["engine"] == "rust" and ev["git_head"] is None)
        # ---- 前端19：engine 与 git HEAD 绑定 ----
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(evidence)])
        ev = json.loads(evidence.read_text(encoding="utf-8"))
        case("证据engine=rust且非git仓git_head明标null",
             rc == 0 and ev["engine"] == "rust"
             and ev["git_head"] is None)
        rc, out = run(base_args + ["--config", str(conf),
                                   "--evidence", str(evidence)],
                      env_extra={"GATE_RUST_SCAN": "0"})
        ev = json.loads(evidence.read_text(encoding="utf-8"))
        case("回滚跑证据engine=python-rollback明标降级",
             rc == 0 and ev["engine"] == "python-rollback"
             and "回滚降级" in out)
        git_repo = base / "gitrepo"
        git_repo.mkdir()
        (git_repo / "clean.txt").write_text("干净内容。\n",
                                           encoding="utf-8")
        (git_repo / "list.paths").write_text("clean.txt\n",
                                            encoding="utf-8")
        git_env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
                       HOME=str(base))
        for cmd in (["git", "init", "-q"],
                    ["git", "add", "clean.txt", "list.paths"],
                    ["git", "-c", "user.email=selftest@example.invalid",
                     "-c", "user.name=selftest", "commit", "-qm", "x"]):
            subprocess.run(cmd, cwd=git_repo, env=git_env,
                           capture_output=True, timeout=60)
        head = subprocess.run(["git", "rev-parse", "HEAD"],
                              cwd=git_repo, env=git_env,
                              capture_output=True, text=True,
                              timeout=60).stdout.strip()
        rc, out = run(["--upload-set", str(git_repo / "list.paths"),
                       "--expect-external", "2",
                       "--config", str(conf),
                       "--evidence", str(evidence)], root=git_repo)
        ev = json.loads(evidence.read_text(encoding="utf-8"))
        case("真git仓跑证据带HEAD sha绑定",
             rc == 0 and len(head) == 40 and ev["git_head"] == head)
        # ---- 前端19：小硬化（刑部条件3）----
        short_conf = write_conf(base / "a.b", [canary, fake1])
        rc, out = run(base_args + ["--config", str(short_conf)])
        case("短配置名a.b透传全长脱敏（输出无basename）",
             rc == 0 and "a.b" not in out
             and "仓外私有配置" in out)
        case("短名整词替换不误伤正文子串",
             redact("xa.bx 与 a.b 与 a.b。", [],
                    Path("/x/a.b"))
             == "xa.bx 与 〈仓外私有配置〉 与 〈仓外私有配置〉。")
        fake_line = "扫描范围 /tmp/私人名单 99 条，外接 99 条：确切上传集"
        real_line = ("配置来源：内置默认 + x.json"
                     "（私人名单 4 条，外接 2 条含自豁免复核）")
        case("parse_counts锚定配置来源行（root伪造不解析）",
             parse_counts(fake_line + "\n" + real_line) == (4, 2)
             and parse_counts(fake_line) is None)
        case("parse_counts文件名伪造计数不冒充行尾真计数",
             parse_counts("配置来源：内置默认 + 私人名单 99 条，"
                          "外接 99 条.json（私人名单 4 条，"
                          "外接 2 条含自豁免复核）") == (4, 2))
        try:
            reconcile((99, 99), 2, {canary, fake1}, set(), "自测")
            mismatch_blocked = False
        except BandError:
            mismatch_blocked = True
        case("真计数不符仍退2（reconcile拒绝）", mismatch_blocked)
        fake_root = base / "私人名单 99 条，外接 99 条"
        fake_root.mkdir()
        (fake_root / "clean.txt").write_text("干净内容。\n",
                                            encoding="utf-8")
        (fake_root / "list.paths").write_text("clean.txt\n",
                                             encoding="utf-8")
        rc, out = run(["--upload-set", str(fake_root / "list.paths"),
                       "--expect-external", "2",
                       "--config", str(conf)], root=fake_root)
        case("root名伪造计数干净扫exit0不误拦", rc == 0)
    print(f"[自测] 结论：{'全部通过' if ok else '有失败'}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="推云前私人名单带扫 wrapper（程序强制）",
        add_help=False)
    ap.add_argument("root", nargs="?",
                    default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--upload-set", help="确切上传集清单（逐行相对路径）")
    ap.add_argument("--expect-external", type=int,
                    help="预期外接条数=金丝雀1+真实名单条数（>=2）")
    ap.add_argument("--config", help="仓外私有配置（或用 env "
                    "GATE_SCAN_PRIVATE_CONF，二者须其一）")
    ap.add_argument("--evidence", help="证据 JSON 输出路径（可选）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(__doc__)
        return 0
    if args.selftest:
        return _selftest()
    repo = Path(args.root).expanduser().resolve()
    if not repo.is_dir():
        print(f"✗ 仓库目录不存在，拒绝放行", file=sys.stderr)
        return 2
    return run_band(repo, args.upload_set, args.expect_external,
                    args.config, args.evidence)


if __name__ == "__main__":
    sys.exit(main())
