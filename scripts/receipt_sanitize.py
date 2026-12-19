#!/usr/bin/env python3
"""receipt_sanitize.py — 回执本机绝对路径脱敏机制（确定性、零模型）。

背景：新回执 evidence 常带本机家目录绝对路径，入推集时被
gate-push-scan 拦下，每批手工清。本脚本把清法程序化：

  check [路径...]  扫描 receipts/*.json（默认）或指定文件/目录中的
                   本机绝对路径形状，命中 exit 1 点名文件:行号与类别，
                   不回显完整私人路径/用户段；干净 exit 0。
  fix   [路径...]  把家目录下 workspace/ 绝对前缀改 workspace/ 相对
                   路径（仓内路径同此相对化，仍可按家目录相对定位），
                   裸家目录/裸根改文字占位；原子写（同目录临时文件+
                   os.replace），判定字段 task_id/seat/result/at/
                   schema/kind 逐字不变，改后 JSON 可解析且复扫干净、
                   相对化路径须真实存在才落盘。无法安全相对化
                   （非 workspace 子路径、穿越段、URL 内嵌、判定字段
                   内命中、相对路径不存在等）fail-closed：整批预检，
                   任一不安全则一律不改并报错 exit 1。
  --selftest       隔离临时目录自测（含变异负控），不动真回执。

判定口径与 gate-push-scan 对齐、不自创弱口径：本机路径正则与 gate
LOCAL_PATH_RE 同形（home、root、Users 三根 + 盘符 Users 路径，用户段
不在占位白名单即命中，裸根空段也命中）；占位白名单读同目录
gate-scan.conf.json 的 placeholder_path_users 并与内置默认取并集，
配置损坏 fail-closed 退 2。本脚本只管本机路径一类，不替代 gate
全量扫描（私人名单/快照/密钥仍归 gate）。

退出码：0 干净/已修复 / 1 命中或无法安全修复 / 2 用法、IO、JSON
解析或配置错误（拒绝放行）。
用法：scripts/receipt_sanitize.py check|fix [文件或目录...]
      [--repo-root DIR] [--home-root DIR] [--conf FILE]
      scripts/receipt_sanitize.py --selftest
接入：新回执落盘后跑 check；推云前必跑 check + gate upload-set。
宿主自动触发未接通（无 cron/hook 自动跑本脚本），靠落盘者与推云
流程执行，CI 工作流另有一步跑 --selftest 与 check（见
.github/workflows/gate-push-scan.yml）。
"""
import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

# 路径根用拼接构造，源码不落裸字面（否则 gate 扫本文件自命中）。
_SL = "/"
_BS = chr(92)
_HOME_ROOT = _SL + "home" + _SL
_ROOT_ROOT = _SL + "root" + _SL
_USERS_ROOT = _SL + "Users" + _SL

DEFAULT_PLACEHOLDERS = {"demo", "user", "example", "examples",
                        "sample", "samples", "test"}
JUDGE_FIELDS = ("task_id", "seat", "result", "at", "schema", "kind")

# 与 gate-push-scan LOCAL_PATH_RE 同形：整段字面量 + 用户段。
LOCAL_PATH_RE = re.compile(
    "((?:" + re.escape(_HOME_ROOT) + "|" + re.escape(_ROOT_ROOT) + "|"
    + re.escape(_USERS_ROOT)
    + r"|[A-Za-z]:" + _BS * 2 + r"{1,2}Users" + _BS * 2 + r"{1,2})"
    r"([A-Za-z0-9._-]*))")

# fix 用扩展匹配：前缀根 + 用户段 + 可选后续路径段。
# 后续段字符集排除空白/引号/中文标点，含 CJK 文件名；尾随标点后剥。
_SEG = r"[A-Za-z0-9._\-~+@%=\u3400-\u9fff\uf900-\ufaff]"
FIX_RE = re.compile(
    r"(?P<prefix>" + re.escape(_HOME_ROOT) + r"|" + re.escape(_ROOT_ROOT)
    + r"|" + re.escape(_USERS_ROOT)
    + r"|[A-Za-z]:" + _BS * 2 + r"{1,2}Users" + _BS * 2 + r"{1,2})"
    r"(?P<user>[A-Za-z0-9._-]*)"
    r"(?P<rest>(?:[/" + _BS * 2 + r"]{1,2}" + _SEG + r"+)*[/" + _BS * 2 + r"]{0,2})")


class SanitizeError(Exception):
    """用法/IO/配置类错误，退 2。"""


def load_placeholders(conf_path):
    """占位白名单：内置默认 ∪ gate-scan.conf.json；损坏 fail-closed。"""
    placeholders = set(DEFAULT_PLACEHOLDERS)
    if conf_path is None:
        conf_path = Path(__file__).resolve().parent / "gate-scan.conf.json"
        required = False
    else:
        conf_path = Path(conf_path).expanduser()
        required = True
    if not conf_path.is_file():
        if required:
            raise SanitizeError(f"指定的配置文件不存在：{conf_path.name}")
        return placeholders
    try:
        data = json.loads(conf_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        raise SanitizeError(f"配置文件解析失败：{conf_path.name}（{e}）") from e
    vals = data.get("placeholder_path_users") if isinstance(data, dict) else None
    if not isinstance(vals, list):
        raise SanitizeError(f"配置文件缺 placeholder_path_users 列表：{conf_path.name}")
    placeholders |= {str(v).lower() for v in vals}
    return placeholders


def find_hits(text, placeholders):
    """与 gate 同口径逐行命中：返回 [(行号, 类别)]，不回显路径细节。
    同行多处只记一条（与 gate 按行计数一致）。"""
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        for m in LOCAL_PATH_RE.finditer(line):
            seg = m.group(2).lower()
            if seg and seg in placeholders:
                continue
            hits.append((n, "真实用户目录段" if seg else "裸本机路径根"))
            break
    return hits


def _is_windows_prefix(prefix):
    return len(prefix) >= 2 and prefix[1] == ":"


def _bare_placeholder(prefix):
    if prefix == _ROOT_ROOT:
        return "本机根目录"
    if prefix == _USERS_ROOT or _is_windows_prefix(prefix):
        return "本机用户目录"
    return "本机家目录"


def _judge_values(data):
    """顶层判定字段值（逐字比对用）；非 dict 回执返回 None。"""
    if not isinstance(data, dict):
        return None
    return {k: data.get(k) for k in JUDGE_FIELDS if k in data}


def _walk_strings(obj, in_judge=False):
    """产出 (字符串, 是否在判定字段内, 是否为键)。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k), False, True
            yield from _walk_strings(v, in_judge or k in JUDGE_FIELDS)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_strings(v, in_judge)
    elif isinstance(obj, str):
        yield obj, in_judge, False


def fix_text(text, placeholders, home_root):
    """返回 (新文本, 替换处数, 不安全原因列表)。不安全非空时新文本
    不可落盘（调用方整批放弃）。只做原文字符串替换，不重序列化，
    判定字段与格式原样保留。"""
    unsafe = []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SanitizeError(f"JSON 解析失败：{e}") from e
    # 判定字段/键内命中不许改（改了即改判定或结构），fail-closed。
    for s, in_judge, is_key in _walk_strings(data):
        if (in_judge or is_key) and find_hits(s, placeholders):
            unsafe.append("判定字段或键内含本机路径，不自动改")
            return text, 0, unsafe

    replacements = []

    def repl(m):
        prefix, user, rest = m.group("prefix"), m.group("user"), m.group("rest")
        if user and user.lower() in placeholders:
            return m.group(0)  # 占位示例段，gate 放行，原样保留
        # URL 内嵌或更长路径中段：不猜、不误伤，fail-closed。
        before = text[max(0, m.start() - 200):m.start()]
        token_before = re.split(r"[\s\"'<>`]", before)[-1]
        if "://" in token_before or (token_before and
                                     (token_before[-1].isalnum()
                                      or token_before[-1] in "._-~")):
            unsafe.append("本机路径嵌在 URL 或更长路径中，无法安全相对化")
            return m.group(0)
        # 剥尾随标点（句号/逗号等不属路径），落盘时原样接回。
        trail = ""
        while rest and rest[-1] in ".,;:!?":
            trail = rest[-1] + trail
            rest = rest[:-1]
        segments = [s for s in re.split(r"[/" + _BS * 2 + r"]+", rest) if s]
        if not user or not segments:
            # 裸根/裸家目录：改文字占位。
            replacements.append(_bare_placeholder(prefix))
            return _bare_placeholder(prefix) + trail
        if prefix == _ROOT_ROOT:
            unsafe.append("root 家目录下路径无法安全相对化")
            return m.group(0)
        if segments[0] != "workspace":
            unsafe.append("非 workspace 子路径无法安全相对化")
            return m.group(0)
        if any(s in ("..", ".") or "%2e" in s.lower() for s in segments):
            unsafe.append("路径含穿越段，无法安全相对化")
            return m.group(0)
        rel = "/".join(segments)
        if not (home_root / rel).exists():
            unsafe.append("相对化后路径不存在，无法定位，不落盘")
            return m.group(0)
        replacements.append(rel)
        return rel + trail

    new_text = FIX_RE.sub(repl, text)
    if unsafe:
        return text, 0, unsafe
    # 改后复核：JSON 可解析、判定逐字不变、复扫干净。
    try:
        new_data = json.loads(new_text)
    except json.JSONDecodeError as e:
        return text, 0, [f"改后 JSON 不可解析（{e}），不落盘"]
    if _judge_values(data) != _judge_values(new_data):
        return text, 0, ["判定字段被改动，不落盘"]
    if find_hits(new_text, placeholders):
        return text, 0, ["改后复扫仍命中，不落盘"]
    return new_text, len(replacements), []


def collect_files(paths, repo_root):
    """展开文件/目录；默认 repo_root/receipts/*.json（目录缺失=0 件）。"""
    if not paths:
        receipts = repo_root / "receipts"
        if not receipts.is_dir():
            return []
        return sorted(receipts.glob("*.json"))
    files = []
    for p in paths:
        p = Path(p).expanduser()
        if p.is_dir():
            files.extend(sorted(p.glob("*.json")))
        elif p.is_file():
            files.append(p)
        else:
            raise SanitizeError(f"路径不存在：{p}")
    return files


def _read_json_file(path):
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise SanitizeError(f"读取失败：{path}（{e}）") from e
    if path.suffix.lower() == ".json":
        try:
            json.loads(text)
        except json.JSONDecodeError as e:
            raise SanitizeError(f"JSON 解析失败：{path}（{e}）") from e
    return text


def _atomic_write(path, text):
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _display(path, repo_root):
    """点名只给仓内相对路径，不回显本机绝对前缀。"""
    for base in (repo_root, Path.cwd()):
        try:
            return str(path.resolve().relative_to(base.resolve()))
        except (ValueError, OSError):
            continue
    return path.name


def run(mode, paths, repo_root, home_root, placeholders):
    files = collect_files(paths, repo_root)
    if mode == "check":
        total = 0
        for path in files:
            hits = find_hits(_read_json_file(path), placeholders)
            for line_no, category in hits:
                print(f"✗ {_display(path, repo_root)}:{line_no} 本机路径命中（{category}）")
            total += len(hits)
        if total:
            print(f"结论：命中 {total} 条（{len(files)} 件已扫），"
                  "跑 fix 脱敏或手工改相对路径")
            return 1
        print(f"结论：命中 0 条（{len(files)} 件已扫）")
        return 0
    # fix：整批预检，任一不安全一律不改。
    plan = []
    blocked = []
    for path in files:
        if path.suffix.lower() != ".json":
            raise SanitizeError(f"fix 只处理 .json 回执：{path}")
        text = _read_json_file(path)
        new_text, count, unsafe = fix_text(text, placeholders, home_root)
        if unsafe:
            blocked.append((path, unsafe))
        elif count:
            plan.append((path, new_text, count))
    if blocked:
        for path, reasons in blocked:
            for r in sorted(set(reasons)):
                print(f"✗ {_display(path, repo_root)}：{r}（fail-closed，本批未改任何文件）")
        return 1
    for path, new_text, count in plan:
        _atomic_write(path, new_text)
        print(f"✓ {_display(path, repo_root)}：脱敏 {count} 处")
    print(f"结论：修复 {len(plan)} 件（{len(files)} 件已扫），"
          "复跑 check 应 exit 0")
    return 0


def _selftest():
    """隔离自测：真实形状仍拦、判定不变、穿越/URL/分数不误伤、
    fix 幂等、无法相对化 fail-closed。"""
    placeholders = set(DEFAULT_PLACEHOLDERS)
    cases = []

    def case(name, ok):
        cases.append((name, bool(ok)))
        print(("✓ " if ok else "✗ ") + name)

    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "homebase"
        evidence = home / "workspace" / "proj" / "报告.md"
        evidence.parent.mkdir(parents=True)
        evidence.write_text("x", encoding="utf-8")
        abs_ev = _HOME_ROOT + "alice" + _SL + "workspace/proj/报告.md"
        receipt = {
            "schema": "console-receipt/v1", "kind": "receipt",
            "seat": "xingbu", "task_id": "t-1",
            "at": "2026-12-19T00:00:00+08:00", "result": "pass",
            "evidence": [abs_ev],
            "notes": "家目录 " + _HOME_ROOT + "alice 其余见 workspace/proj/报告.md，"
                     "分数 1/2、占比 17%、相对穿越 workspace/user/../proj 不动，"
                     "占位 " + _HOME_ROOT + "demo/workspace/proj/报告.md 保留。",
        }
        text = json.dumps(receipt, ensure_ascii=False, indent=2)
        case("check 真实形状命中", len(find_hits(text, placeholders)) == 2)
        new_text, count, unsafe = fix_text(text, placeholders, home)
        new_data = json.loads(new_text)
        case("fix workspace 前缀相对化且可定位",
             not unsafe and count == 2
             and new_data["evidence"] == ["workspace/proj/报告.md"]
             and (home / new_data["evidence"][0]).exists())
        case("fix 裸家目录改文字占位",
             "家目录 本机家目录 其余" in new_data["notes"])
        case("判定字段逐字不变",
             _judge_values(receipt) == _judge_values(new_data))
        case("分数/相对穿越/占位段不误伤",
             "1/2" in new_data["notes"] and "17%" in new_data["notes"]
             and "workspace/user/../proj" in new_data["notes"]
             and (_HOME_ROOT + "demo") in new_data["notes"])
        again, count2, unsafe2 = fix_text(new_text, placeholders, home)
        case("fix 幂等", again == new_text and count2 == 0 and not unsafe2)
        case("check 改后干净", find_hits(new_text, placeholders) == [])

        def blocked(obj):
            t = json.dumps(obj, ensure_ascii=False)
            _, _, u = fix_text(t, placeholders, home)
            return bool(u) and bool(find_hits(t, placeholders))

        base = dict(receipt, evidence=[], notes="")
        case("非 workspace 子路径 fail-closed 仍拦",
             blocked(dict(base, evidence=[_HOME_ROOT + "alice/secret.txt"])))
        case("绝对路径穿越段 fail-closed 仍拦",
             blocked(dict(base, evidence=[abs_ev.replace(
                 "workspace/proj", "workspace/../secret")])))
        case("URL 内嵌本机路径 fail-closed 不误伤仍拦",
             blocked(dict(base, notes="见 https://example.com"
                          + _HOME_ROOT + "alice/workspace/proj/报告.md")))
        case("相对路径不存在 fail-closed",
             blocked(dict(base, evidence=[_HOME_ROOT
                                          + "alice/workspace/proj/不存在.md"])))
        case("判定字段内命中 fail-closed",
             blocked(dict(base, task_id=_HOME_ROOT + "alice/workspace/proj")))
        case("Windows 用户目录 workspace 路径相对化",
             not fix_text(json.dumps(dict(base, evidence=[
                 "C:" + _BS + "Users" + _BS + "Alice" + _BS
                 + "workspace" + _BS + "proj" + _BS + "报告.md"]),
                 ensure_ascii=False), placeholders, home)[2])
        case("裸根命中且改文字占位",
             find_hits("根 " + _HOME_ROOT + " 讨论", placeholders)
             and "本机家目录" in fix_text(
                 json.dumps(dict(base, notes="根 " + _HOME_ROOT + " 讨论"),
                            ensure_ascii=False), placeholders, home)[0])
    failed = [n for n, ok in cases if not ok]
    print(f"selftest：{len(cases) - len(failed)}/{len(cases)} 通过")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="回执本机绝对路径脱敏")
    ap.add_argument("mode", nargs="?", choices=["check", "fix"],
                    help="check 扫描 / fix 脱敏")
    ap.add_argument("paths", nargs="*", help="文件或目录（默认 receipts/*.json）")
    ap.add_argument("--repo-root", default=None, help="仓库根（默认脚本所在仓）")
    ap.add_argument("--home-root", default=None,
                    help="相对路径定位基准家目录（默认当前用户家目录）")
    ap.add_argument("--conf", default=None, help="占位白名单配置（默认同目录 gate-scan.conf.json）")
    ap.add_argument("--selftest", action="store_true", help="隔离自测")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if not args.mode:
        ap.print_usage(sys.stderr)
        return 2
    repo_root = (Path(args.repo_root).expanduser() if args.repo_root
                 else Path(__file__).resolve().parent.parent)
    home_root = (Path(args.home_root).expanduser() if args.home_root
                 else Path.home())
    try:
        placeholders = load_placeholders(args.conf)
        return run(args.mode, args.paths, repo_root, home_root, placeholders)
    except SanitizeError as e:
        print(f"✗ {e}（拒绝放行）", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
