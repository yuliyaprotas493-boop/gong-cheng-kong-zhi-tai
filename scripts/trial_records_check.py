#!/usr/bin/env python3
"""试用触发记录确定性校验（加速学习12 B路，20 加固，20返工闭刑部条件1/2+可选4）。

真相源：backend/data/learning/skills.jsonl 重放现行状态，status=试用 的
技能逐项校验触发记录文件：
  - 文件齐全：<record-dir>/<name>触发记录.md 恰一份（默认查学习10/11两目录）
  - 格式合规：技能名/版本（与账本最新 register 一致）/状态行=试用/
    试用限定与账本 transition reason 逐字相等/
    当前真实记录条数/模拟对照永不计证据声明/五列表头
- 条数统计：只数真实触发记录表的数据行；含模拟同义词（模拟/演练/
    mock/仿真/沙盘/dry-run/dry run/假想/行为对照/selftest/自测/
    演习/预演/试运行/rehearsal，大小写不敏感）的记录行不计入条数且
    报错。匹配前对场景/触发判定/行为改变三列做 NFKC 全角转半角、
    去空白与零宽字符、连字符变体（—/–/_ 等）归一，拆词/全角变体
    （模 拟、ｍｏｃｋ、M O C K、dry—run、dry_run）同样检出；英文
    test/fake/demo/sample/placeholder 用 ASCII 字母环视词界补表
    （审查修复1：latest/contest/testing 不误拦，test 场景/test场景
    检出；不用裸子串、不用 \b——中文相邻无 \b 词界）；只查
    三列，不查时刻列与证据路径列（证据路径含 mock/test 字样不误拦），
    也不查声明行。账本 version 缺失 fail-closed 报错，重复 register
    缺 version 不清已有版本；账本行非对象/深嵌套结构化报错不抛栈。
  - 时刻窗：记录时刻须带时区、>=账本 transition ts（试用起始）、
    <=现在；账本缺/坏 transition ts 时 fail-closed 报错不放行
  - 重复行：完全相同行、或同（时刻瞬时值+证据 resolve 后绝对路径）
    重复，报错且不重复计；同瞬时换时区写法（12:00+08 与 04:00Z）、
    同证据绝对 vs 相对/./写法均按同一 key 判重复
  - 表后藏行：表体结束后全文再出现表格行、或出现第二个五列表头，报错；
    竖线变体（｜│┃❘¦ǀ⏐＼‖∣┆）拼行、引用块（> |...）藏记录行同样报错；
    竖线≥4 判五列拼行须首段像时刻、或分段恰5列且第二段像时刻
    （审查修复2 堵首段非时刻拼行绕过，尾竖线不计列），散文五段
    第二段非时刻（a|b|c|d|e、甲|乙|丙|丁|戊）不误伤（表后非表格
    说明段合法）；零宽/不可见字符（含 U+034F/U+061C 定点小修，不扩
    Cf/Mn 全类）夹时刻首同拦；时刻头匹配前分段 NFKC 归一，全角
    数字/冒号/连字符时刻（１２：００、２０２６－１２－１９，首/二段）
    同拦（审查修复2返工闭刑部唯一条件；只归一分段不整行归一，
    防 ＼ 经 NFKC 折反斜杠脱离竖线翻译表）。表外不可见字符/竖线
    变体枚举不穷尽，明标残余。表头前藏行不计
    条数、本校验器不判（明标残余，预扫易误伤前言）
  - 证据加固：须为文件、非空（size>0）、解析后位于家目录内
    （仓外系统文件如 /etc/hostname 报错）；相对路径按家目录解析
  - 门槛机制：--min-records N（正整数，可选）给出时逐项判条数是否达
    门槛，未达 exit 1；不给不判达标。N 的定版值不在本脚本内：刑部
    加速学习20审已审定定版（每项≥3条/≥2日期/≥2场景/near-miss 上限/
    评测不退步/逐条人工核，见该审稿），本脚本只判条数一项，单独
    全达不等于转正式达标；8 项现仍 0 条，定版不等于达标
能力边界与本地口径（加速学习12 刑部条件4、19 条件2、20 加固及返工）：
校验只证格式/条数/时刻窗/去重/证据路径形态，不证触发真实性——
任意家目录内非空文件仍可计数，真实性仍须转正式逐条人工核证据内容，
校验器条数不作转正式证据。记录落点为本机工作区目录、账本为运行态
不入仓，拉取者须--record-dir/--ledger自建。
用法：
  python3 scripts/trial_records_check.py [--json] [--min-records N]
  python3 scripts/trial_records_check.py --selftest   # 隔离临时目录自测
退出码：0 全过（给了门槛且全达）/ 1 有违规或未达门槛 / 2 用法错误。
"""
import argparse
import json
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
DEFAULT_LEDGER = ROOT / "backend" / "data" / "learning" / "skills.jsonl"
DEFAULT_DIRS = [
    HOME / "workspace" / "frontend-20261218" / "学习11试用记录",
    HOME / "workspace" / "frontend-20261218" / "学习10试用记录",
]
HEADER = ["时刻", "场景", "触发判定", "行为改变", "证据路径"]
SIM_MARKERS = ("模拟", "演练", "mock", "仿真", "沙盘", "dry-run", "dry run",
               "假想", "行为对照", "selftest", "自测",
               "演习", "预演", "试运行", "rehearsal")
# 零宽/不可见字符与连字符变体：匹配前一并去掉（dry—run/dry_run/dry run 同形）
_SIM_DROP = set("\u200b\u200c\u200d\u2060\ufeff\u00ad"
                "-_—–‐‑‒―﹣－")


def _norm_sim(text):
    """同义词匹配规范化：NFKC（全角转半角）+小写+去空白/零宽/连字符变体。

    标记词与被查文本走同一规范化，故 模 拟/ｍｏｃｋ/M O C K/dry—run/
    dry_run 与原词同形检出。不宣称同义变体全覆盖（test 不入表）。
    """
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower()
                   if not c.isspace() and c not in _SIM_DROP)


_SIM_NORM = {}
for _k in SIM_MARKERS:
    _SIM_NORM.setdefault(_norm_sim(_k), _k)


# 英文模拟词词界补表：ASCII 字母环视（不用裸子串防 latest 误拦，
# 不用 \b 防 test场景 中文相邻无词界漏检）；NFKC 后查，大小写不敏感
_SIM_WORD_RE = re.compile(
    r"(?<![A-Za-z])(test|fake|demo|sample|placeholder)(?![A-Za-z])",
    re.IGNORECASE)


def _sim_hits(cells):
    """只查场景/触发判定/行为改变三列（cells[1:4]），不查时刻/证据列。

    返回命中的原标记词（dry-run/dry run 规范化同形，只报先登记者；
    英文词界词报小写原词）。
    """
    normed = [_norm_sim(c) for c in cells[1:4]]
    hits = [orig for norm, orig in _SIM_NORM.items()
            if any(norm in n for n in normed)]
    for c in cells[1:4]:
        for m in _SIM_WORD_RE.finditer(unicodedata.normalize("NFKC", c)):
            w = m.group(1).lower()
            if w not in hits:
                hits.append(w)
    return hits


_BAR_TRANSLATE = {0xFF5C: "|", 0x2502: "|", 0x2503: "|", 0x2758: "|",
                  0x00A6: "|", 0x01C0: "|", 0x23D0: "|", 0xFF3C: "|",
                  0x2016: "|", 0x2223: "|", 0x2506: "|"}
_TS_HEAD_RE = re.compile(r"^(?:\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}(?::\d{2})?)")
# 零宽/不可见字符：藏行匹配前去掉，防夹在时刻首绕过时刻头判定；
# U+034F/U+061C 为审查修复2返工定点小修（不扩 Cf/Mn 全类，防误伤散文）
_HIDDEN_DROP = set("\u200b\u200c\u200d\u2060\ufeff\u00ad\u034f\u061c")


def _hidden_row(s):
    """表后藏记录行判定：竖线变体拼行 / 引用块藏表格行。

    剥引用前缀、去零宽/不可见字符后以竖线（半角/全角｜/│/┃/❘/¦/ǀ/
    ⏐/＼/‖/∣/┆）开头、或引用块内含≥2 个竖线，即藏行。竖线≥4 的
    五列拼行（审查修复1 收紧防散文误伤、审查修复2 堵首段非时刻
    绕过）：分段≥5 且首段像时刻（日期/时分开头），或分段恰5列
    且第二段像时刻（尾竖线空段不计列），判藏行；散文五段第二段
    非时刻（a|b|c|d|e、甲|乙|丙|丁|戊）放行不误伤。6段以上且
    首段非时刻（如注|时刻|…多一列）仍放行，明标残余不扩判。
    时刻头匹配前对分段做 NFKC 归一（审查修复2返工，与 _norm_sim
    同口径）：全角数字/冒号/连字符折半角，１２：００ 与
    ２０２６－１２－１９ 首/二段同拦。只归一分段、不整行归一——
    整行 NFKC 会把 ＼(U+FF3C) 折成反斜杠脱离竖线翻译表造成回归
    （｜ 折竖线无碍），分段归一不改变分段数与竖线/引用判定。
    """
    t = re.sub(r"^(?:>\s*)+", "", s)
    quoted = t != s
    t = "".join(c for c in t if c not in _HIDDEN_DROP)
    u = t.translate(_BAR_TRANSLATE)
    if u.startswith("|"):
        return True
    if quoted and u.count("|") >= 2:
        return True
    if u.count("|") >= 4:
        # 分段 NFKC 归一后匹配时刻头：全角冒号/连字符/数字折半角同拦；
        # 不整行归一，防 ＼ 折反斜杠脱离翻译表（见 docstring）
        segs = [unicodedata.normalize("NFKC", seg).strip()
                for seg in u.split("|")]
        while segs and not segs[-1]:
            segs.pop()  # 尾竖线空段不计列，恰5列口径按实列算
        if len(segs) >= 5 and _TS_HEAD_RE.match(segs[0]):
            return True
        return len(segs) == 5 and bool(_TS_HEAD_RE.match(segs[1]))
    return False


def _parse_ts(value):
    """str/datetime -> 带时区 datetime；不可解析或 naive 返回 None。"""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return dt if dt.tzinfo is not None else None


def replay_ledger(path):
    """重放账本 -> {name: {status, version, reason, trial_start}}；坏行抛 ValueError。

    reason/trial_start 为最近一次 transition 的 reason/ts（试用项即试用
    限定与试用起始真相源）；transition 缺 ts 时 trial_start=None，
    parse_record fail-closed 报错。
    """
    state = {}
    # 按 \n 切行（字面 U+2028/U+2029 不拆行）；非 UTF-8 的
    # UnicodeDecodeError 是 ValueError 子类，main 结构化收口
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").split("\n"), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except (json.JSONDecodeError, RecursionError) as e:
            raise ValueError(f"账本第{i}行坏 JSON/深嵌套: {e}") from e
        if not isinstance(r, dict):
            raise ValueError(f"账本第{i}行不是 JSON 对象")
        name = r.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError(f"账本第{i}行缺 name")
        cur = state.setdefault(name, {"status": None, "version": None,
                                      "reason": None, "trial_start": None})
        if r.get("event") == "register":
            manifest = r.get("manifest")
            if not isinstance(manifest, dict):
                manifest = {}
            # 重复 register 缺 version 不清已有版本（fail-closed 口径，
            # 与 reason/ts 一致）；有新 version 才覆盖
            if manifest.get("version"):
                cur["version"] = manifest["version"]
            if cur["status"] is None:
                cur["status"] = manifest.get("status")
        elif r.get("event") == "transition":
            cur["status"] = r.get("to")
            cur["reason"] = r.get("reason")
            cur["trial_start"] = r.get("ts")
    return state


def parse_record(text, name, version, reason=None, trial_start=None,
                 now=None, home=None):
    """校验单份记录文本 -> (真实条数, [违规])。

    reason/trial_start 为账本最近一次 transition 的 reason/ts：试用限定
    须与 reason 逐字相等（仅行尾空白不计），记录时刻须在
    [trial_start, now] 窗内；账本缺 reason 或缺/坏 ts 时 fail-closed
    报错不放行。now/home 可注入便于 selftest 确定性（默认现在/家目录）。
    """
    errs = []
    home = Path(home).expanduser() if home else HOME
    now_dt = _parse_ts(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is None:
        errs.append("注入的 now 不可解析或缺时区，无法核时刻窗")
    start_dt = _parse_ts(trial_start)
    if start_dt is None:
        errs.append("账本 transition 缺/坏 ts，无法核时刻窗（fail-closed 不放行）")
    # 负向断言代 \b：foo+/foo- 等非单词字符结尾技能名可过；
    # foo 名对 foo2/foo-bar/foo+ 文本仍判错（后随 [\w+-] 不放行）
    if not re.search(rf"技能名：{re.escape(name)}(?![\w+-])", text):
        errs.append("缺/错「技能名」行")
    m = re.search(r"版本：([0-9]+\.[0-9]+\.[0-9]+)", text)
    if not m:
        errs.append("缺「版本」行")
    elif not version:
        errs.append("账本缺 version，无法核版本（fail-closed 不放行）")
    elif m.group(1) != version:
        errs.append(f"版本 {m.group(1)} 与账本 {version} 不一致")
    ms = re.search(r"状态：([^\n]*)", text)
    if not ms or ms.group(1).strip() != "试用":
        errs.append(f"「状态」行须为试用，实为 {ms.group(1).strip() if ms else '缺失'}")
    ml = re.search(r"试用限定：([^\n]*)", text)
    if not ml or not ml.group(1).strip():
        errs.append("缺「试用限定」行")
    elif not reason:
        errs.append("账本 transition 缺 reason，无法核试用限定逐字相等")
    elif ml.group(1).strip() != reason:
        errs.append("试用限定与账本 transition reason 不逐字相等（限定漂移）")
    if "模拟" not in text or "永不计" not in text:
        errs.append("缺「模拟对照永不计证据」声明")
    declared = re.search(r"当前真实记录：(\d+) 条", text)
    if not declared:
        errs.append("缺「当前真实记录：N 条」行")

    # 找五列表头，其后连续表格行即记录行；表后藏行/第二表头报错
    lines = text.split("\n")
    head_idx = None
    for i, ln in enumerate(lines):
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if cells == HEADER:
            if head_idx is None:
                head_idx = i
            else:
                errs.append(f"出现第二个五列表头（第{i + 1}行）")
    if head_idx is None:
        errs.append(f"缺五列表头 {'|'.join(HEADER)}")
        return 0, errs

    count = 0
    ended = False
    seen_lines = set()
    seen_keys = set()
    home_resolved = home.resolve()
    for ln in lines[head_idx + 1:]:
        s = ln.strip()
        if ended:
            if _hidden_row(s):
                errs.append(f"表体结束后藏表格行（不计条数）: {s[:60]}")
            continue
        if s == "":
            continue
        if not s.startswith("|"):
            ended = True  # 表后说明段合法，此后表格行即藏行
            if _hidden_row(s):  # 首行即全角竖线/引用块藏行同样报错
                errs.append(f"表体结束后藏表格行（不计条数）: {s[:60]}")
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if cells == HEADER:
            ended = True  # 第二表头已在上方报错；其后行按表后藏行论，不计
            continue
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            continue  # 分隔行
        if s in seen_lines:
            errs.append(f"完全相同记录行重复（不重复计）: {s[:60]}")
            continue
        seen_lines.add(s)
        hit = _sim_hits(cells)  # 只查场景/触发判定/行为改变，证据路径含 mock 不误拦
        if hit:
            errs.append(f"模拟同义词行混入真实记录表[{','.join(hit)}]（不计条数）: {s[:60]}")
            continue
        if len(cells) != 5 or any(not c for c in cells):
            errs.append(f"记录行须五列非空: {s[:60]}")
            continue
        try:
            dt = datetime.fromisoformat(cells[0].replace("Z", "+00:00"))
        except ValueError:
            errs.append(f"时刻不可解析: {cells[0]}")
            continue
        if dt.tzinfo is None:
            errs.append(f"时刻缺时区: {cells[0]}")
            continue
        if start_dt is not None and dt < start_dt:
            errs.append(f"时刻早于试用起始 {trial_start}: {cells[0]}")
            continue
        if now_dt is not None and dt > now_dt:
            errs.append(f"时刻在未来: {cells[0]}")
            continue
        if "\x00" in cells[4]:
            errs.append(f"证据路径含 NUL 字符: {cells[4]!r}")
            continue
        ev = Path(cells[4].strip("`").strip()).expanduser()
        if not ev.is_absolute():
            ev = home / ev
        try:
            ev = ev.resolve()
        except (ValueError, OSError) as e:
            errs.append(f"证据路径不可解析: {cells[4]}（{e}）")
            continue
        # 去重 key 规范化：时刻瞬时值（UTC 归一）+证据 resolve 后绝对路径，
        # 同瞬时换时区写法、同证据绝对 vs 相对/./写法均判重复
        key = (dt.astimezone(timezone.utc), str(ev))
        if key in seen_keys:
            errs.append(f"同（时刻瞬时值+证据路径）记录行重复（不重复计）: {s[:60]}")
            continue
        seen_keys.add(key)
        if not ev.is_relative_to(home_resolved):
            errs.append(f"证据路径在家目录外: {cells[4]}")
            continue
        if not ev.is_file():
            errs.append(f"证据路径不是文件（不存在或为目录）: {cells[4]}")
            continue
        if ev.stat().st_size == 0:
            errs.append(f"证据文件为空: {cells[4]}")
            continue
        count += 1
    if declared and len(declared.group(1)) > 6:
        # 超长数字先限长入 errs，不 int() 抛错（4300 位上限）
        errs.append(f"声明条数异常（{len(declared.group(1))} 位，超 6 位上限）")
    elif declared and int(declared.group(1)) != count:
        errs.append(f"声明条数 {declared.group(1)} 与实数 {count} 不一致")
    return count, errs


def check(ledger, dirs, min_records=None, now=None, home=None):
    state = replay_ledger(ledger)
    trial = sorted(n for n, v in state.items() if v["status"] == "试用")
    results = []
    for name in trial:
        hits = [d / f"{name}触发记录.md" for d in dirs if (d / f"{name}触发记录.md").exists()]
        if len(hits) != 1:
            count, errs, fpath = 0, [f"记录文件应恰一份，实有 {len(hits)} 份"], None
        else:
            count, errs = parse_record(hits[0].read_text(encoding="utf-8"),
                                       name, state[name]["version"],
                                       state[name].get("reason"),
                                       trial_start=state[name].get("trial_start"),
                                       now=now, home=home)
            fpath = str(hits[0])
        threshold = ({"min_records": min_records, "met": count >= min_records}
                     if min_records is not None else None)
        results.append({"name": name, "version": state[name]["version"],
                        "file": fpath, "count": count, "errors": errs,
                        "threshold": threshold})
    return results


def _record(name, version, declared, rows, limit="限定 muse 席", status="试用", tail=""):
    body = "\n".join(rows)
    return (f"# {name} 试用触发记录\n\n- 技能名：{name}\n- 版本：{version}\n"
            f"- 状态：{status}\n"
            f"- 试用限定：{limit}\n- 当前真实记录：{declared} 条\n"
            f"- 模拟对照声明：模拟/行为对照永不计试用证据。\n\n"
            f"## 真实触发记录\n\n| {' | '.join(HEADER)} |\n|---|---|---|---|---|\n{body}\n{tail}")


def selftest():
    """隔离临时目录：不碰真账本/真记录。now/trial_start/home 注入确定性。"""
    cases = []
    start = "2026-12-19T00:00:00Z"
    now = "2026-12-19T12:00:00Z"
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ev = td / "evidence.md"; ev.write_text("证据\n", encoding="utf-8")
        empty = td / "empty.md"; empty.write_text("", encoding="utf-8")
        ledger = td / "skills.jsonl"
        rec = td / "rec"; rec.mkdir()
        names = ["t-zero", "t-one", "t-sim", "t-missing", "t-mismatch", "t-ver",
                 "t-drift", "t-evdir", "t-status", "t-nots"]
        with ledger.open("w", encoding="utf-8") as f:
            for n in names:
                f.write(json.dumps({"event": "register", "name": n,
                                    "manifest": {"version": "1.1.0", "status": "候选"}},
                                   ensure_ascii=False) + "\n")
                trans = {"event": "transition", "name": n, "to": "试用",
                         "reason": "限定 muse 席"}
                if n != "t-nots":
                    trans["ts"] = start
                f.write(json.dumps(trans, ensure_ascii=False) + "\n")
            f.write(json.dumps({"event": "transition", "name": "t-formal", "to": "正式",
                                "ts": start}, ensure_ascii=False) + "\n")
        row = f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {ev} |"
        (rec / "t-zero触发记录.md").write_text(_record(
            "t-zero", "1.1.0", 0, [],
            tail="\n（暂无真实记录行。表后说明段非表格行，合法。）\n"), encoding="utf-8")
        (rec / "t-one触发记录.md").write_text(_record("t-one", "1.1.0", 1, [row]), encoding="utf-8")
        (rec / "t-sim触发记录.md").write_text(_record("t-sim", "1.1.0", 0, [
            f"| 2026-12-19T12:00:00+08:00 | 模拟场景 | 应触发 | 模拟行为 | {ev} |"]), encoding="utf-8")
        (rec / "t-mismatch触发记录.md").write_text(_record("t-mismatch", "1.1.0", 2, []), encoding="utf-8")
        (rec / "t-ver触发记录.md").write_text(_record("t-ver", "9.9.9", 0, []), encoding="utf-8")
        (rec / "t-drift触发记录.md").write_text(
            _record("t-drift", "1.1.0", 0, [], limit="限定 muse 席位"), encoding="utf-8")
        (rec / "t-evdir触发记录.md").write_text(_record("t-evdir", "1.1.0", 0, [
            f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {td} |"]), encoding="utf-8")
        (rec / "t-status触发记录.md").write_text(
            _record("t-status", "1.1.0", 0, [], status="正式"), encoding="utf-8")
        (rec / "t-nots触发记录.md").write_text(_record("t-nots", "1.1.0", 0, []), encoding="utf-8")
        # t-missing 故意不建
        res = {r["name"]: r for r in check(ledger, [rec], now=now, home=td)}
        def expect(label, cond):
            cases.append((label, bool(cond)))
        expect("只查试用项(10项,正式不查)", set(res) == set(names))
        expect("0条合规(表后说明段合法/声明行不误伤)",
               res["t-zero"]["count"] == 0 and not res["t-zero"]["errors"])
        expect("1条真实计入", res["t-one"]["count"] == 1 and not res["t-one"]["errors"])
        expect("模拟行不计条数且报错", res["t-sim"]["count"] == 0 and res["t-sim"]["errors"])
        expect("缺文件报错", res["t-missing"]["errors"])
        expect("声明条数不一致报错", res["t-mismatch"]["errors"])
        expect("版本不一致报错", res["t-ver"]["errors"])
        expect("限定漂移一字报错", res["t-drift"]["errors"])
        expect("证据为目录不计且报错", res["t-evdir"]["count"] == 0 and res["t-evdir"]["errors"])
        expect("状态行漂移正式报错", res["t-status"]["errors"])
        expect("账本缺transition ts fail-closed报错",
               res["t-nots"]["count"] == 0
               and any("ts" in e for e in res["t-nots"]["errors"]))

        def probe(rows, declared=0, tail=""):
            return parse_record(_record("t-probe", "1.1.0", declared, rows, tail=tail),
                                "t-probe", "1.1.0", "限定 muse 席",
                                trial_start=start, now=now, home=td)
        # 探针①模拟同义词全表（含大小写）
        syn_ok = True
        for marker in SIM_MARKERS + ("Mock", "DRY-RUN", "SelfTest"):
            c, e = probe([f"| 2026-12-19T12:00:00+08:00 | {marker}场景 | 应触发 | 改了行为 | {ev} |"])
            syn_ok = syn_ok and c == 0 and bool(e)
        expect(f"探针①模拟同义词{len(SIM_MARKERS)}词+大小写全不计且报错", syn_ok)
        # 探针②未来时刻+同行重复
        fut = f"| 2027-01-01T00:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {ev} |"
        c, e = probe([fut, fut])
        expect("探针②未来时刻2027重复×2不计且报错", c == 0 and len(e) >= 2)
        c, e = probe([row, row], declared=1)
        expect("探针②完全相同行重复只计1且报错", c == 1 and bool(e))
        c, e = probe([row, row.replace("真场景", "另一场景")], declared=1)
        expect("探针②同(时刻+证据)重复只计1且报错", c == 1 and bool(e))
        # 探针③试用前时刻 / naive 时刻
        c, e = probe([f"| 2020-01-01T00:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {ev} |"])
        expect("探针③试用前时刻2020不计且报错", c == 0 and bool(e))
        c, e = probe([f"| 2026-12-19T12:00:00 | 真场景 | 应触发 | 改了行为 | {ev} |"])
        expect("探针③时刻缺时区不计且报错", c == 0 and bool(e))
        # 探针④表后藏行 / 第二表头
        c, e = probe([], tail=f"\n说明文字。\n{row}\n")
        expect("探针④表后说明后藏记录行报错", c == 0 and bool(e))
        c, e = probe([], tail=f"\n| {' | '.join(HEADER)} |\n|---|---|---|---|---|\n{row}\n")
        expect("探针④第二个五列表头报错", c == 0 and bool(e))
        # 探针⑤空证据 / 家目录外任意文件
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {empty} |"])
        expect("探针⑤空证据文件不计且报错", c == 0 and bool(e))
        c, e = probe(["| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | /etc/hostname |"])
        expect("探针⑤家目录外文件/etc/hostname不计且报错", c == 0 and bool(e))
        # 返工条件1：去重 key 规范化（瞬时值+resolve 后路径）
        c, e = probe([row,
                      f"| 2026-12-19T04:00:00Z | 另一场景 | 应触发 | 改了行为 | {ev} |"],
                     declared=1)
        expect("返工1同瞬时换时区写法(12:00+08与04:00Z)重复只计1且报错",
               c == 1 and bool(e))
        c, e = probe([row,
                      "| 2026-12-19T12:00:00+08:00 | 另一场景 | 应触发 | 改了行为 | ./evidence.md |"],
                     declared=1)
        expect("返工1同证据绝对vs相对./写法重复只计1且报错", c == 1 and bool(e))
        c, e = probe(["| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | evidence.md |",
                      f"| 2026-12-19T12:00:00+08:00 | 另一场景 | 应触发 | 改了行为 | `{ev}` |"],
                     declared=1)
        expect("返工1同证据相对vs反引号绝对写法重复只计1且报错", c == 1 and bool(e))
        # 返工条件2：同义词规范化变体+扩表（刑部亲测样本）
        var_ok = True
        for marker in ("模 拟", "演 练", "ｍｏｃｋ", "M O C K", "dry—run",
                       "dry_run", "dry–run", "模\u200b拟", "演习", "预演",
                       "试运行", "rehearsal", "Rehearsal"):
            c, e = probe([f"| 2026-12-19T12:00:00+08:00 | {marker}场景 | 应触发 | 改了行为 | {ev} |"])
            var_ok = var_ok and c == 0 and bool(e)
        expect("返工2同义词拆词/全角/零宽/dry变体+扩表4词全不计且报错", var_ok)
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | 真场景 | 预 演判定 | 改了行为 | {ev} |"])
        c2, e2 = probe([f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 试运行后改了行为 | {ev} |"])
        expect("返工2触发判定/行为改变列同义词亦检出",
               c == 0 and bool(e) and c2 == 0 and bool(e2))
        mock_ev = td / "mock-evidence.md"; mock_ev.write_text("证据\n", encoding="utf-8")
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {mock_ev} |"],
                     declared=1)
        expect("返工2证据路径含mock合法行计1无错(不误拦)", c == 1 and not e)
        # 返工可选4：表后全角竖线/引用块藏行
        c, e = probe([], tail="\n说明文字。\n"
                              f"｜2026-12-19T12:00:00+08:00｜真场景｜应触发｜改了行为｜{ev}｜\n")
        expect("返工4表后全角竖线藏记录行报错", c == 0 and bool(e))
        c, e = probe([], tail=f"\n说明文字。\n> {row}\n")
        expect("返工4表后引用块藏记录行报错", c == 0 and bool(e))
        c, e = probe([], tail="\n说明：甲｜乙对照，非记录行。\n> 引用说明文字，无表格行。\n")
        expect("返工4表后说明段单个全角竖线/引用说明不误伤", c == 0 and not e)
        # 审查修复1（刑部审T1/T2/T3）：词界补表/竖线变体/藏行收紧/
        # version fail-closed/账本非对象深嵌套/NUL/超长/技能名边界
        word_ok = True
        for marker in ("test", "fake", "demo", "sample", "placeholder",
                       "Test", "FAKE"):
            c, e = probe([f"| 2026-12-19T12:00:00+08:00 | {marker} 场景 | 应触发 | 改了行为 | {ev} |"])
            word_ok = word_ok and c == 0 and bool(e)
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | test场景 | 应触发 | 改了行为 | {ev} |"])
        expect("审查修复1英文词界补表test/fake/demo/sample/placeholder全拦(含test场景中文相邻)",
               word_ok and c == 0 and bool(e))
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | latest版本场景 | 应触发 | 改了行为 | {ev} |"],
                     declared=1)
        c2, e2 = probe([f"| 2026-12-19T12:00:00+08:00 | testing流程场景 | 应触发 | 改了行为 | {ev} |"],
                       declared=1)
        test_ev = td / "test-evidence.md"; test_ev.write_text("证据\n", encoding="utf-8")
        c3, e3 = probe([f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {test_ev} |"],
                       declared=1)
        expect("审查修复1词界不误拦latest/testing/证据列test路径",
               c == 1 and not e and c2 == 1 and not e2 and c3 == 1 and not e3)
        bar_ok = True
        for v in ("\u00a6", "\u01c0", "\u23d0", "\uff3c"):
            c, e = probe([], tail="\n说明文字。\n"
                                  f"2026-12-19T12:00:00+08:00{v}真场景{v}应触发{v}改了行为{v}{ev}\n")
            bar_ok = bar_ok and c == 0 and bool(e)
        c, e = probe([], tail="\n说明文字。\n"
                              f"\u00a62026-12-19T12:00:00+08:00\u00a6真场景\u00a6应触发\u00a6改了行为\u00a6{ev}\u00a6\n")
        expect("审查修复1竖线变体U+00A6/U+01C0/U+23D0/U+FF3C拼行判藏行",
               bar_ok and c == 0 and bool(e))
        c, e = probe([], tail="\n说明：a|b|c|d|e 并列，甲|乙|丙|丁|戊亦然。\n")
        c2, e2 = probe([], tail="\n说明文字。\n"
                                f"2026-12-19T12:00:00+08:00|真场景|应触发|改了行为|{ev}\n")
        expect("审查修复1散文四竖线放行/真五列拼行仍拦",
               c == 0 and not e and c2 == 0 and bool(e2))
        # 审查修复2：首段非时刻五列拼行（恰5列第二段像时刻）+竖线变体同口径
        bar2_ok = True
        for v in ("|", "\u00a6", "\u2016", "\u2223"):
            c, e = probe([], tail="\n说明文字。\n"
                                  f"真场景{v}2026-12-19T12:00:00+08:00{v}应触发{v}改了行为{v}{ev}\n")
            bar2_ok = bar2_ok and c == 0 and bool(e)
        c, e = probe([], tail="\n说明文字。\n"
                              f"真场景|2026-12-19T12:00:00+08:00|应触发|改了行为|{ev}|\n")
        expect("审查修复2恰5列第二段时刻拼行拦(含¦/‖/∣变体/尾竖线)",
               bar2_ok and c == 0 and bool(e))
        c, e = probe([], tail="\n说明：甲|乙|丙|丁|戊并列，a|b|c|d|e亦然。\n")
        c2, e2 = probe([], tail="\n说明：甲|乙|丙|丁|戊|己六段散文。\n")
        expect("审查修复2散文五段第二段非时刻放行/六段散文放行",
               c == 0 and not e and c2 == 0 and not e2)
        c, e = probe([], tail="\n说明文字。\n"
                              f"真场景|\u200b2026-12-19T12:00:00+08:00|应触发|改了行为|{ev}\n")
        c2, e2 = probe([], tail="\n说明文字。\n"
                                f"\u200b2026-12-19T12:00:00+08:00|真场景|应触发|改了行为|{ev}\n")
        c3, e3 = probe([], tail="\n说明文字。\n"
                                f"真场景|２０２６-12-19T12:00:00+08:00|应触发|改了行为|{ev}\n")
        expect("审查修复2零宽夹时刻首(首/二段)与全角数字时刻同拦",
               c == 0 and bool(e) and c2 == 0 and bool(e2)
               and c3 == 0 and bool(e3))
        # 审查修复2返工（刑部唯一条件）：全角标点时刻分段 NFKC 归一
        fw_ok = True
        for line in (f"真场景|１２：００|应触发|改了行为|{ev}",
                     f"真场景|２０２６－１２－１９|应触发|改了行为|{ev}",
                     f"１２：００|真场景|应触发|改了行为|{ev}",
                     f"２０２６－１２－１９|真场景|应触发|改了行为|{ev}",
                     f"真场景｜１２：００｜应触发｜改了行为｜{ev}",
                     f"真场景＼１２：００＼应触发＼改了行为＼{ev}"):
            c, e = probe([], tail="\n说明文字。\n" + line + "\n")
            fw_ok = fw_ok and c == 0 and bool(e)
        expect("审查修复2返工全角冒号/连字符时刻首/二段同拦(含｜/＼变体不回归)",
               fw_ok)
        # 返工顺带小修：U+034F/U+061C 夹时刻首、U+2506 作分隔符
        var3_ok = True
        for line in (f"真场景|\u034f12:00|应触发|改了行为|{ev}",
                     f"真场景|\u061c12:00|应触发|改了行为|{ev}",
                     f"\u034f2026-12-19|真场景|应触发|改了行为|{ev}",
                     f"\u061c2026-12-19|真场景|应触发|改了行为|{ev}",
                     f"真场景\u250612:00\u2506应触发\u2506改了行为\u2506{ev}",
                     f"2026-12-19\u2506真场景\u2506应触发\u2506改了行为\u2506{ev}"):
            c, e = probe([], tail="\n说明文字。\n" + line + "\n")
            var3_ok = var3_ok and c == 0 and bool(e)
        expect("审查修复2返工U+034F/U+061C夹时刻首与U+2506分隔同拦",
               var3_ok)
        c, e = probe([], tail="\n说明：甲｜乙｜丙｜丁｜戊全角散文，"
                              "\u061c甲|乙|丙|丁|戊亦然，甲\u2506乙单个对照。\n")
        expect("审查修复2返工全角散文五段/含U+061C散文/单个U+2506不误伤",
               c == 0 and not e)
        c, e = parse_record(_record("t-probe", "9.9.9", 0, []), "t-probe", None,
                            "限定 muse 席", trial_start=start, now=now, home=td)
        c2, e2 = parse_record(_record("t-probe", "9.9.9", 0, []), "t-probe", "",
                              "限定 muse 席", trial_start=start, now=now, home=td)
        expect("审查修复1账本version缺失/空fail-closed(9.9.9不判合格)",
               bool(e) and any("version" in x for x in e)
               and bool(e2) and any("version" in x for x in e2))
        led2 = td / "led2.jsonl"
        led2.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
            {"event": "register", "name": "x",
             "manifest": {"version": "1.1.0", "status": "候选"}},
            {"event": "transition", "name": "x", "to": "试用",
             "reason": "限定 muse 席", "ts": start},
            {"event": "register", "name": "x", "manifest": {}},
        ]) + "\n", encoding="utf-8")
        ver_kept = replay_ledger(led2)["x"]["version"]
        with led2.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": "register", "name": "x",
                                 "manifest": {"version": "1.2.0"}}) + "\n")
        expect("审查修复1重复register缺version不清已有/有新version覆盖",
               ver_kept == "1.1.0"
               and replay_ledger(led2)["x"]["version"] == "1.2.0")
        led_bad = td / "led-bad.jsonl"
        led_results = []
        for payload in ("[]\n", "[" * 20000 + "]" * 20000 + "\n",
                        '{"event":"register","name":"y","manifest":[]}\n'):
            led_bad.write_text(payload, encoding="utf-8")
            try:
                led_results.append(replay_ledger(led_bad))
            except ValueError as exc:
                led_results.append(str(exc))
        expect("审查修复1账本行[]/深嵌套20000转ValueError点名/manifest非对象不抛",
               isinstance(led_results[0], str) and "第1行" in led_results[0]
               and isinstance(led_results[1], str)
               and led_results[2]["y"]["version"] is None)
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | 真场景 | 应触发 | 改了行为 | {td}/ev\x00.md |"])
        expect("审查修复1证据路径NUL入errs不抛", c == 0
               and any("NUL" in x for x in e))
        c, e = parse_record(_record("t-probe", "1.1.0", "9" * 5000, []),
                            "t-probe", "1.1.0", "限定 muse 席",
                            trial_start=start, now=now, home=td)
        expect("审查修复1声明条数5000位限长入errs不抛",
               any("声明条数异常" in x for x in e))
        name_ok = True
        for nm in ("foo+", "foo-"):
            c, e = parse_record(_record(nm, "1.1.0", 0, []), nm, "1.1.0",
                                "限定 muse 席", trial_start=start, now=now,
                                home=td)
            name_ok = name_ok and not any("技能名" in x for x in e)
        c, e = parse_record(_record("foo+", "1.1.0", 0, []), "foo", "1.1.0",
                            "限定 muse 席", trial_start=start, now=now, home=td)
        expect("审查修复1技能名foo+/foo-过/foo名对foo+文本判错",
               name_ok and any("技能名" in x for x in e))
        c, e = probe([f"| 2026-12-19T12:00:00+08:00 | 真\u2028场景 | 应触发 | 改了行为 | {ev} |"],
                     declared=1)
        expect("审查修复1记录行U+2028不拆行计1", c == 1 and not e)
        # 门槛机制
        thr = {r["name"]: r for r in check(ledger, [rec], min_records=1, now=now, home=td)}
        expect("门槛--min-records 1: 1条达/0条未达",
               thr["t-one"]["threshold"] == {"min_records": 1, "met": True}
               and thr["t-zero"]["threshold"] == {"min_records": 1, "met": False})
        expect("不给门槛不判达标(threshold=None)", res["t-one"]["threshold"] is None)
        bad_n = []
        for v in ("0", "-1", "x", "1.5"):
            try:
                _positive_int(v)
            except argparse.ArgumentTypeError:
                bad_n.append(v)
        expect("门槛N非正整数拒绝(argparse退2)", len(bad_n) == 4 and _positive_int("3") == 3)
    ok = all(c for _, c in cases)
    for label, c in cases:
        print(f"selftest {'PASS' if c else 'FAIL'}: {label}")
    print(f"selftest {sum(c for _, c in cases)}/{len(cases)} {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


def _positive_int(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"--min-records 须为正整数: {value!r}")
    if n <= 0:
        raise argparse.ArgumentTypeError(f"--min-records 须为正整数: {value!r}")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--record-dir", action="append", dest="dirs")
    ap.add_argument("--min-records", type=_positive_int, default=None,
                    help="条数门槛（正整数）；给出时逐项判达标，未达 exit 1")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    dirs = [Path(d).expanduser() for d in a.dirs] if a.dirs else DEFAULT_DIRS
    try:
        results = check(Path(a.ledger).expanduser(), dirs, min_records=a.min_records)
    except (OSError, ValueError) as e:
        print(f"校验失败: {e}", file=sys.stderr)
        return 1
    bad = [r for r in results if r["errors"]]
    unmet = [r for r in results if r["threshold"] and not r["threshold"]["met"]]
    ok = not bad and not unmet
    threshold = ({"min_records": a.min_records, "all_met": not unmet}
                 if a.min_records is not None else None)
    if a.json:
        print(json.dumps({"trial": len(results),
                          "total_records": sum(r["count"] for r in results),
                          "ok": ok, "threshold": threshold, "results": results},
                         ensure_ascii=False, indent=1))
    else:
        for r in results:
            mark = "OK " if not r["errors"] else "BAD"
            thr = (f" 门槛≥{a.min_records}:{'达' if r['threshold']['met'] else '未达'}"
                   if r["threshold"] else "")
            print(f"{mark} {r['name']} v{r['version']} 真实记录{r['count']}条{thr} "
                  f"{r['file'] or '文件缺失'}")
            for e in r["errors"]:
                print(f"     - {e}")
        thr_sum = f" 未达门槛{len(unmet)}项" if a.min_records is not None else ""
        print(f"试用{len(results)}项 真实记录合计{sum(r['count'] for r in results)}条 "
              f"违规{len(bad)}项{thr_sum} {'全过' if ok else '未过'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
