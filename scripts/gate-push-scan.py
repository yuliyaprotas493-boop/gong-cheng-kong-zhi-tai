#!/usr/bin/env python3
"""gate-push-scan.py — 推公开仓前隐私闸门（工部 2026-12-17）

依据 AGENTS.md 第五条/第七条与运行制度：推公开仓前扫本机路径、真实快照、
私人项目名与财政细则，生成文件默认不入公开仓。扫描范围 = git 会带走的内容
（已跟踪 + 未跟踪且未被 .gitignore 排除），无 git 时退回目录遍历。

四类检查（命中即退出码非 0，逐条列 文件:行 与命中类别）：
  1. 本机路径 —— /home/ /root/ /Users/、盘符 Users 路径后的用户段不在占位白名单
     （demo/user/example 等手写示例段放行，真实用户名拦截）。盘符形态同时覆盖
     裸写法 `C:\\Users\\X` 与 JSON 转义写法 `C:\\\\Users\\\\X`。
  2. 真实快照 —— *.generated.* 或 generated/ 下文件带非占位日期的快照时间戳、
     或 demo:false，判为真数据；非 generated 文件带真实快照时间戳且无
     示例/演示/demo:true 声明判违规，有声明降为告警。
  3. 私人项目名 —— 名单分层合并（子串匹配，文件名与内容都查）：内置演示名
     + 仓内 scripts/gate-scan.conf.json + 环境 GATE_SCAN_PRIVATE_CONF 指向的
     仓外私有配置 + --config 外接。真实私人项目名一律写仓外私有配置，
     本仓库任何文件不落真名（门下审查 D1）。
  4. 财政细则 —— 具体数字口径：预算加百分比上限、单日金额上限、超 N 元告警线、
     $N/天；泛写「设单日上限」而无数值不拦。本文件自测 fixture 只用虚构数字。

退出码：0 通过 / 1 命中拦截 / 2 用法、配置或运行错误。显式 --config 或
GATE_SCAN_PRIVATE_CONF 指向的文件不存在、不是 JSON 对象时退 2 报错，绝不
静默回落内置口径（门下审查 D4：防私人名单未生效假绿）。

用法：
  scripts/gate-push-scan.py [仓库目录] [--config FILE] [--selftest]
  环境：GATE_SCAN_PRIVATE_CONF=仓外私有配置路径（自动化挂钩免传参）
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_CONF = {
    # D1：内置名单只是演示占位，让自测能验证「私人项目名」链路；
    # 真实私人项目名放仓外私有配置（GATE_SCAN_PRIVATE_CONF / --config 合并）。
    "private_names": ["demo_private_a", "demo_private_b"],
    "placeholder_path_users": ["demo", "user", "example", "examples",
                               "sample", "samples", "test"],
    "snapshot_placeholder_dates": ["2026-01-01", "1970-01-01"],
    "self_exempt": ["scripts/gate-push-scan.py", "scripts/gate-dispatch.py",
                    "scripts/gate-complete.py", "scripts/gate-scan.conf.json"],
}
SKIP_DIRS = {".git", "node_modules", "dist", "__pycache__", ".venv", "target",
             ".cache", "build"}
MAX_FILE_BYTES = 8 * 1024 * 1024

# 本机路径：捕获用户段；空段（裸 /home/）也算命中，由占位白名单决定是否放行。
# D2：盘符段 `\\{1,2}` 同时匹配裸写法 C:\Users\ 与 JSON 转义写法 C:\\Users\\。
LOCAL_PATH_RE = re.compile(
    r"(?:/home/|/root/|/Users/|[A-Za-z]:\\{1,2}Users\\{1,2})([A-Za-z0-9._-]*)")
# generated 文件身份：.generated. 命名或 generated/ 目录。
GEN_PATH_RE = re.compile(r"(?:\.generated\.(?:ts|tsx|js|jsx|json|py)|(^|/)generated/)", re.I)
# 快照时间戳键 + 日期。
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
    """显式配置（--config / GATE_SCAN_PRIVATE_CONF）缺失或损坏：用法错误，
    必须退 2，绝不静默回落内置口径（D4）。"""


def build_layers(script_dir: Path, cli_config):
    """配置分层：仓内 conf 可选缺失；环境私有配置与 --config 显式给出就必须有效。"""
    layers = [(script_dir / "gate-scan.conf.json", False)]
    env_p = os.environ.get("GATE_SCAN_PRIVATE_CONF", "").strip()
    if env_p:
        layers.append((env_p, True))
    if cli_config:
        layers.append((cli_config, True))
    return layers


def load_conf(layers):
    """按层合并（并集），返回 (conf, 已加载来源, 外接私人名单)。
    required 层出问题抛 ConfError。外接名单用于 D1 补强：自豁免文件
    携带外接真名也要拦，豁免只覆盖规则字面量与内置演示值。"""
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
        external |= {str(x) for x in data.get("private_names", []) if isinstance(x, str)}
        for k in DEFAULT_CONF:
            if isinstance(data.get(k), list):
                conf[k] = sorted(set(conf[k]) | set(data[k]))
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


def clip(line):
    return re.sub(r"\s+", " ", line).strip()[:90]


def scan_file(rel, text, conf):
    """返回 (errors, warnings)，元素为 dict：file/line/category/rule/snippet。"""
    errors, warns = [], []
    low_place = {u.lower() for u in conf["placeholder_path_users"]}
    dates = set(conf["snapshot_placeholder_dates"])
    is_gen = bool(GEN_PATH_RE.search(rel))

    def hit(line_no, category, rule, snippet):
        errors.append({"file": rel, "line": line_no, "category": category,
                       "rule": rule, "snippet": snippet})

    for name in conf["private_names"]:
        if name.lower() in rel.lower():
            hit(0, "私人项目名", f"路径含「{name}」", rel)

    snap_dates, has_demo_mark, has_demo_false = [], False, False
    for n, line in enumerate(text.splitlines(), 1):
        for m in LOCAL_PATH_RE.finditer(line):
            seg = m.group(1).lower()
            if seg and seg in low_place:
                continue
            hit(n, "本机路径", "真实用户目录段" if seg else "裸本机路径根", clip(line))
            break
        for name in conf["private_names"]:
            if name.lower() in line.lower():
                hit(n, "私人项目名", f"内容含「{name}」", clip(line))
                break
        for rule, pat in FIN_PATTERNS:
            if pat.search(line):
                hit(n, "财政细则", rule, clip(line))
                break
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
        if real_snaps and not has_demo_mark:
            n, d, s = real_snaps[0]
            hit(n, "真实快照", f"运行快照带非占位日期 {d} 且无示例声明", s)
        elif real_snaps and has_demo_mark:
            n, d, s = real_snaps[0]
            warns.append({"file": rel, "line": n, "category": "真实快照",
                          "rule": f"非占位日期 {d}，文件已声明示例/演示，放行但留痕",
                          "snippet": s})
    return errors, warns


def run_scan(root: Path, layers):
    try:
        conf, loaded, external = load_conf(layers)
    except ConfError as e:
        print(f"✗ 配置错误：{e}（私人名单可能未生效，拒绝按默认口径假绿放行）",
              file=sys.stderr)
        return 2
    files = list_scanned_files(root)
    exempt = set(conf["self_exempt"])
    errors, warns, skipped = [], [], 0
    for rel in files:
        p = root / rel
        if rel in exempt:
            # D1 补强：自豁免只豁免规则字面量与内置演示值；配置里显式
            # 声明的私人名单若出现在闸门文件自身，照样拦截。
            try:
                etext = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for n, line in enumerate(etext.splitlines(), 1):
                low = line.lower()
                for name in external:
                    if name.lower() in low:
                        errors.append({"file": rel, "line": n,
                                       "category": "私人项目名",
                                       "rule": "自豁免文件携带配置名单真名（豁免不豁免泄露）",
                                       "snippet": clip(line)})
                        break
            continue
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                skipped += 1
                continue
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            skipped += 1
            continue
        e, w = scan_file(rel, text, conf)
        errors.extend(e)
        warns.extend(w)

    print(f"扫描范围 {root}：git 口径 {len(files)} 个文件"
          f"（跳过大文件/二进制 {skipped}，自豁免 {len(exempt)}）")
    print(f"配置来源：内置默认 + {'、'.join(loaded) or '无外部配置'}"
          f"（私人名单 {len(conf['private_names'])} 条，外接 {len(external)} 条含自豁免复核）")
    for h in sorted(errors, key=lambda h: (h["category"], h["file"], h["line"])):
        print(f"  ✗ {h['file']}:{h['line']} [{h['category']}] {h['rule']}"
              f" → {h['snippet']}")
    for h in sorted(warns, key=lambda h: (h["file"], h["line"])):
        print(f"  ⚠ {h['file']}:{h['line']} [{h['category']}] {h['rule']}")
    cats = {}
    for h in errors:
        cats[h["category"]] = cats.get(h["category"], 0) + 1
    summary = "、".join(f"{k} {v}" for k, v in sorted(cats.items())) or "无"
    print(f"结论：命中 {len(errors)} 条（{summary}），告警 {len(warns)} 条")
    return 1 if errors else 0


# ---------------------------------------------------------------- 自测
def _selftest():
    import contextlib
    import io
    import tempfile
    fixtures = {
        # 干净仓：占位示例齐全，不该命中。
        "clean": {
            "src/dashboard.generated.ts":
                'export const S = {"generatedAt": "2026-01-01T09:00:00+08:00",'
                '"source": "示例数据", "diskHome": {"path": "/home/demo"}};',
            "docs/README.md": "给访客试用要设单日上限，预算比例在配置里，不写死。\n",
            "backend/data/live.json":
                '{"schema":"x/v1","generatedAt":"2026-12-17T01:00:00Z","demo":true}\n',
        },
        # 违规仓：四类各埋真命中（全部用虚构演示值，闸门文件自身不得携带
        # 真实用户名、真实私人项目名、AGENTS.md 财政原文——门下审查 D1）。
        "dirty": {
            "notes.md": "本机的 /home/alice/workspace 下有备份。\n"
                        "预算上限口径（虚构演示值）：全预算最多用 17%。\n",
            "private.md": "另一件事在 demo_private_a 项目里。\n",
            "src/real.generated.ts":
                'export const S = {"generatedAt": "2026-12-17T09:00:00+08:00","demo": false};\n',
            "backend/data/raw.json": '{"generatedAt":"2026-12-16T22:00:00Z","sessions":[]}\n',
            "cost.md": "历史中转单日 7 美元，单日超 9 美元告警。\n",
            "demo_private_a/plan.md": "目录名即泄露。\n",
            # D2 防复发：JSON 转义形态与单反斜杠裸写法都必须命中。
            "win.md": '转义形态 "C:\\\\Users\\\\Bob" 出现在配置里。\n'
                      '裸写法 C:\\Users\\Bob 同样要拦。\n',
        },
    }

    def build(td, spec):
        for rel, content in spec.items():
            f = Path(td) / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content, encoding="utf-8")

    def run_spec(spec):
        with tempfile.TemporaryDirectory() as td:
            build(td, spec)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = run_scan(Path(td), None)
            return rc, buf.getvalue()

    ok = True

    def case(name, cond):
        nonlocal ok
        print(f"[自测] {name} → {'PASS' if cond else 'FAIL'}")
        ok = ok and cond

    rc, out = run_spec(fixtures["clean"])
    case("干净仓放行（占位日期/示例声明不误伤）", rc == 0 and "命中 0 条" in out)
    rc, out = run_spec(fixtures["dirty"])
    want = all(s in out for s in ("[本机路径]", "[财政细则]", "[私人项目名]",
                                  "[真实快照]", "notes.md:1", "notes.md:2",
                                  "demo_private_a/plan.md:0", "cost.md:1",
                                  "real.generated.ts:1", "raw.json:1",
                                  "win.md:1", "win.md:2"))
    case("脏仓四类全拦并列文件行（含 Windows 双形态 D2）", rc == 1 and want)
    e, w = scan_file("backend/data/live.json",
                     fixtures["clean"]["backend/data/live.json"], DEFAULT_CONF)
    case("demo:true 声明降告警不拦截", not e and len(w) == 1)
    rc, out = run_spec({"scripts/gate-push-scan.py":
                        'LOCAL = "/home/alice"\nN = "全预算 17%"\nn = "demo_private_a"\n'})
    case("闸门自豁免（携带规则字面量与演示值不自我命中）", rc == 0)
    # D4 防复发：显式 --config 缺失/损坏必须退 2，不许静默回落假绿。
    import contextlib
    import io
    with tempfile.TemporaryDirectory() as td:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main([td, "--config", str(Path(td) / "no-such-conf.json")])
        case("--config 不存在 → 退2并报错（不假绿）",
             rc == 2 and "配置错误" in err.getvalue()
             and "Traceback" not in err.getvalue())
        bad = Path(td) / "broken.json"
        bad.write_text("{不是合法JSON", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main([td, "--config", str(bad)])
        case("--config 非法 JSON → 退2无traceback",
             rc == 2 and "配置错误" in err.getvalue()
             and "Traceback" not in err.getvalue())
    # D1 补强防复发：自豁免只豁免规则字面量，不豁免配置里的真名。
    with tempfile.TemporaryDirectory() as td:
        conf2 = Path(td) / "priv.json"
        conf2.write_text('{"private_names": ["canary_real_x"]}', encoding="utf-8")
        (Path(td) / "scripts").mkdir()
        (Path(td) / "scripts/gate-push-scan.py").write_text(
            'leak = "canary_real_x"\n', encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_scan(Path(td), [(str(conf2), True)])
        out = buf.getvalue()
        case("自豁免文件携带外接名单真名仍被拦（D1 补强）",
             rc == 1 and "scripts/gate-push-scan.py:1" in out and "豁免不豁免泄露" in out)
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1



def main(argv=None):
    ap = argparse.ArgumentParser(description="推公开仓前隐私扫描闸门", add_help=False)
    ap.add_argument("root", nargs="?", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--config")
    ap.add_argument("--selftest", action="store_true")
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
    return run_scan(root, layers)


if __name__ == "__main__":
    sys.exit(main())
