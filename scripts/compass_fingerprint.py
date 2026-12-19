#!/usr/bin/env python3
"""compass_fingerprint.py — 罗盘指纹基准登记与比对（指南落地13，指南v3 §4.1）。

罗盘 = 家目录五件核心文件（清单固定、顺序固定）：
  AGENTS.md / SOUL.md / IDENTITY.md / USER.md / MEMORY.md
SOUL 等核心文件曾被外部改动，指纹校验是硬闸不是形式。

基准由 Muse 登记、尚书入承诺账本（账本 top-level `compass_baseline`：
版本号 + 逐文件 sha256 + 总指纹 + 关键裁决清单 + 登记时间/登记人/
确认人），不随罗盘文件本身走；更新须 Muse 明示确认
（--confirmed-by Muse），并留 previous_fingerprint。写入只走
execution_loop.mutate_ledger（持锁+CAS 可选，唯一写者），账本指纹
含 compass_baseline（execution_loop._ledger_fingerprint 条件入
payload，同 batches 口径），手改/删基准载入即指纹不符被检出。

比对由派发闸领取前执行（gate-dispatch.py 检查 12 复用 check_compass），
不是分身自报一致就算过：任务书自报指纹不计数。读不到基准/账本
损坏/罗盘缺文件/指纹不符一律 fail-closed，无降级出口。

用法：
  compass_fingerprint.py register --confirmed-by Muse --registrar 尚书 \
      --version 2026-12-20 --ruling 每项必审 [--ruling …] \
      [--ledger 账本.json] [--compass-dir DIR] \
      [--expect-version N] [--expect-fingerprint HEX]
  compass_fingerprint.py check [--ledger 账本.json] [--compass-dir DIR]
  compass_fingerprint.py --selftest

路径可覆：--ledger / 环境变量 CONSOLE_LEDGER（默认
backend/data/commitments.json）；--compass-dir / 环境变量
CONSOLE_COMPASS_DIR（默认 ~）。退出码：0 一致/登记成功，
1 不符/缺基准/拒绝登记，2 用法错误。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

COMPASS_FILES = ("AGENTS.md", "SOUL.md", "IDENTITY.md", "USER.md",
                 "MEMORY.md")
DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class CompassError(Exception):
    """罗盘/基准问题（fail-closed 点名，不回显文件内容）。"""


def _total_fingerprint(files):
    """总指纹：清单顺序固定的「文件名\\0逐文件sha256\\n」拼接再 sha256。"""
    h = hashlib.sha256()
    for name in COMPASS_FILES:
        h.update(name.encode("utf-8") + b"\0"
                 + str(files.get(name, "")).encode("ascii") + b"\n")
    return h.hexdigest()


def compute_compass(compass_dir):
    """复算当前罗盘 -> {"files": {名: sha256}, "fingerprint": 总指纹}。

    缺文件/读不到 fail-closed 抛 CompassError 点名（不回显内容）。
    """
    base = Path(compass_dir).expanduser()
    files = {}
    for name in COMPASS_FILES:
        p = base / name
        if not p.is_file():
            raise CompassError(
                f"罗盘文件缺失：{name}（目录 {base}）——fail-closed，"
                "补齐罗盘或核对 --compass-dir 后再比对，不放行")
        try:
            files[name] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError as e:
            raise CompassError(
                f"罗盘文件读不到：{name}（{type(e).__name__}）——"
                "fail-closed，不放行") from e
    return {"files": files, "fingerprint": _total_fingerprint(files)}


def baseline_problems(baseline):
    """基准形状/自洽问题清单（空=合格）。纯函数，不读文件。"""
    if not isinstance(baseline, dict):
        return ["compass_baseline 不是对象"]
    probs = []
    if not str(baseline.get("version") or "").strip():
        probs.append("compass_baseline.version 缺失/为空")
    files = baseline.get("files")
    if not isinstance(files, dict) \
            or set(files) != set(COMPASS_FILES) \
            or not all(isinstance(v, str) and _HEX64.match(v)
                       for v in files.values()):
        probs.append("compass_baseline.files 须恰含罗盘五件的 sha256")
        files = files if isinstance(files, dict) else {}
    fp = baseline.get("fingerprint")
    if not (isinstance(fp, str) and _HEX64.match(fp)):
        probs.append("compass_baseline.fingerprint 缺失/不是 sha256")
    elif set(files) == set(COMPASS_FILES) \
            and fp != _total_fingerprint(files):
        probs.append("compass_baseline.fingerprint 与逐文件哈希不自洽"
                     "（疑手改基准）")
    rulings = baseline.get("rulings")
    if not isinstance(rulings, list) or not rulings or not all(
            isinstance(r, str) and r.strip() for r in rulings):
        probs.append("compass_baseline.rulings 关键裁决清单须至少 1 条非空")
    if not str(baseline.get("registered_at") or "").strip():
        probs.append("compass_baseline.registered_at 缺失/为空")
    if not str(baseline.get("registrar") or "").strip():
        probs.append("compass_baseline.registrar 登记人缺失/为空")
    if baseline.get("confirmed_by") != "Muse":
        probs.append("compass_baseline.confirmed_by 不是 Muse"
                     "（基准须经 Muse 确认）")
    prev = baseline.get("previous_fingerprint")
    if prev is not None and not (isinstance(prev, str)
                                  and _HEX64.match(prev)):
        probs.append("compass_baseline.previous_fingerprint 不是 sha256")
    return probs


def compare_baseline(baseline, current):
    """基准 vs 当前复算 -> 不符文件名清单（清单顺序）。纯函数。"""
    base_files = (baseline or {}).get("files") or {}
    cur_files = (current or {}).get("files") or {}
    return [name for name in COMPASS_FILES
            if base_files.get(name) != cur_files.get(name)]


def load_baseline(ledger_path):
    """只读账本取基准。缺账本/损坏/指纹不符/缺基准/基准不合格
    一律抛 CompassError 点名（fail-closed，不静默当无基准放行）。"""
    p = Path(ledger_path).expanduser()
    if not p.is_file():
        raise CompassError(
            f"承诺账本读不到：{p} 不存在——罗盘基准无从比对，"
            "fail-closed 不领取，先由尚书入账本登记基准再派活")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CompassError(
            f"承诺账本损坏：{p} 读不出 JSON（{type(e).__name__}）——"
            "罗盘基准无从比对，fail-closed 不领取，人工对账后再派活") from e
    if not isinstance(doc, dict) \
            or not isinstance(doc.get("commitments"), list) \
            or not isinstance(doc.get("meta", {}), dict):
        raise CompassError(
            f"承诺账本损坏：{p} 形状不对（须含 commitments 列表+meta 对象）"
            "——罗盘基准无从比对，fail-closed 不领取")
    # 账本指纹复算（与 execution_loop 同一实现）：含 compass_baseline，
    # 手改/删基准后指纹不符在此检出，不认手改的基准。
    from execution_loop import _ledger_fingerprint
    fp = (doc.get("meta") or {}).get("fingerprint")
    nonempty = bool(doc["commitments"]) \
        or int((doc.get("meta") or {}).get("version", 0) or 0) > 0 \
        or bool(doc.get("batches")) or bool(doc.get("compass_baseline"))
    if nonempty and not (isinstance(fp, str) and fp.strip()):
        raise CompassError(
            "承诺账本非空却缺 meta.fingerprint：疑删指纹绕过手改检出——"
            "罗盘基准不可信，fail-closed 不领取，人工对账后再派活")
    if fp and fp != _ledger_fingerprint(doc):
        raise CompassError(
            "承诺账本指纹不符：账本被绕过机制改动（手改/删罗盘基准/"
            "投影回写）——罗盘基准不可信，fail-closed 不领取，"
            "人工对账裁定后再派活")
    if "compass_baseline" not in doc:
        raise CompassError(
            "承诺账本未登记罗盘基准（compass_baseline 缺失，未登记明标）"
            "——fail-closed 不领取，先经 Muse 确认由尚书 "
            "compass_fingerprint.py register 登记基准再派活")
    probs = baseline_problems(doc["compass_baseline"])
    if probs:
        raise CompassError(
            "罗盘基准不合格：" + "；".join(probs)
            + "——fail-closed 不领取，经 Muse 确认重新登记基准再派活")
    return doc["compass_baseline"]


def check_compass(ledger_path, compass_dir):
    """派发前比对：返回 (ok, problems, baseline|None)。

    读账本基准+复算当前罗盘逐文件比对；缺基准/账本损坏/缺文件/
    不符 problems 点名（不符只列文件名，不回显内容）。不抛错，
    供派发闸 fail-closed 拦截；无降级出口。
    """
    try:
        baseline = load_baseline(ledger_path)
    except CompassError as e:
        return False, [str(e)], None
    try:
        current = compute_compass(compass_dir)
    except CompassError as e:
        return False, [str(e)], baseline
    diff = compare_baseline(baseline, current)
    if diff or baseline["fingerprint"] != current["fingerprint"]:
        return False, [
            "罗盘指纹不符：与账本基准不一致的文件 "
            + "、".join(diff or ["（总指纹）"])
            + f"（基准版本 {baseline.get('version')}，登记 "
            f"{baseline.get('registered_at')} by "
            f"{baseline.get('registrar')}）——指纹不符不领取，"
            "当场上报 Muse 核对罗盘是否被改/是否须更新基准，"
            "不拿旧版/被改版罗盘开工，无降级放行"], baseline
    return True, [], baseline


def register_baseline(ledger_path, compass_dir, *, version, rulings,
                      registrar, confirmed_by, expected_version=None,
                      expected_fingerprint=None, now=None):
    """登记/更新基准入账本（mutate_ledger 唯一写者，持锁+CAS 可选）。

    须 confirmed_by 明示 Muse、registrar/version 非空、关键裁决
    至少 1 条非空，否则拒绝且账本不变。更新旧基准留
    previous_fingerprint。返回新基准 dict。
    """
    if confirmed_by != "Muse":
        raise CompassError(
            "登记罗盘基准须 Muse 明示确认（--confirmed-by Muse），"
            f"现 confirmed_by={confirmed_by!r}——拒绝登记，账本不变")
    if not str(registrar or "").strip():
        raise CompassError("登记罗盘基准须 --registrar 登记人（尚书入账本）"
                           "——拒绝登记，账本不变")
    if not str(version or "").strip():
        raise CompassError("登记罗盘基准须 --version 版本号"
                           "——拒绝登记，账本不变")
    clean = [str(r).strip() for r in (rulings or []) if str(r).strip()]
    if not clean:
        raise CompassError("登记罗盘基准须 --ruling 关键裁决清单至少 1 条非空"
                           "——拒绝登记，账本不变")
    compute_compass(compass_dir)  # 缺文件先拒，不进账本写锁
    from execution_loop import mutate_ledger
    stamp = (now or datetime.now(timezone(timedelta(hours=8)))) \
        .isoformat(timespec="seconds")

    def _fn(doc):
        current = compute_compass(compass_dir)  # 锁内复算，贴近落盘时刻
        old = doc.get("compass_baseline")
        prev = old.get("fingerprint") if isinstance(old, dict) else None
        baseline = {
            "version": str(version).strip(),
            "files": current["files"],
            "fingerprint": current["fingerprint"],
            "rulings": clean,
            "registered_at": stamp,
            "registrar": str(registrar).strip(),
            "confirmed_by": "Muse",
            "previous_fingerprint": prev if isinstance(prev, str)
            and _HEX64.match(prev) else None,
        }
        doc["compass_baseline"] = baseline
        return baseline

    return mutate_ledger(Path(ledger_path).expanduser(), _fn,
                         expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)


def _resolve_ledger(value):
    return value or os.environ.get("CONSOLE_LEDGER") or str(DEFAULT_LEDGER)


def _resolve_compass_dir(value):
    return value or os.environ.get("CONSOLE_COMPASS_DIR") \
        or str(Path.home())


def main(argv=None):
    ap = argparse.ArgumentParser(description="罗盘指纹基准登记与比对")
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    for name in ("register", "check"):
        sp = sub.add_parser(name)
        sp.add_argument("--ledger")
        sp.add_argument("--compass-dir")
        if name == "register":
            sp.add_argument("--confirmed-by")
            sp.add_argument("--registrar")
            sp.add_argument("--version")
            sp.add_argument("--ruling", action="append", default=[])
            sp.add_argument("--expect-version", type=int)
            sp.add_argument("--expect-fingerprint")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if args.cmd == "check":
        ok, probs, baseline = check_compass(
            _resolve_ledger(args.ledger),
            _resolve_compass_dir(args.compass_dir))
        if ok:
            print(f"罗盘指纹一致：基准版本 {baseline['version']}，"
                  f"总指纹 {baseline['fingerprint']}，登记 "
                  f"{baseline['registered_at']} by {baseline['registrar']}"
                  f"（{baseline['confirmed_by']} 确认），关键裁决 "
                  f"{len(baseline['rulings'])} 条。")
            return 0
        for p in probs:
            print(f"✗ {p}", file=sys.stderr)
        return 1
    if args.cmd == "register":
        try:
            baseline = register_baseline(
                _resolve_ledger(args.ledger),
                _resolve_compass_dir(args.compass_dir),
                version=args.version, rulings=args.ruling,
                registrar=args.registrar, confirmed_by=args.confirmed_by,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
        except Exception as e:  # 拒绝/CAS/账本损坏：明标不强写
            print(f"✗ 登记罗盘基准失败：{e}", file=sys.stderr)
            return 1
        print(json.dumps({"registered": True, **baseline},
                         ensure_ascii=False, indent=1))
        return 0
    ap.print_help(sys.stderr)
    return 2


def _selftest():
    ok = True
    total = 0

    def check(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        print(f"[自测] {name}: {'PASS' if cond else 'FAIL'}{detail}")
        ok = ok and bool(cond)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        compass = td / "compass"
        compass.mkdir()
        for name in COMPASS_FILES:
            (compass / name).write_text(f"# {name}\n罗盘自测内容-{name}\n",
                                        encoding="utf-8")
        ledger = td / "commitments.json"

        def refused(fn, needle):
            try:
                fn()
                return False
            except Exception as e:
                return needle in str(e)

        good, probs, _ = check_compass(ledger, compass)
        check("未登记缺基准check拦截", not good and "读不到" in probs[0])
        check("无确认登记拒绝", refused(lambda: register_baseline(
            ledger, compass, version="v1", rulings=["每项必审"],
            registrar="尚书", confirmed_by=None), "Muse 明示确认"))
        check("非Claude确认登记拒绝", refused(lambda: register_baseline(
            ledger, compass, version="v1", rulings=["每项必审"],
            registrar="尚书", confirmed_by="尚书"), "Muse 明示确认"))
        check("空裁决清单登记拒绝", refused(lambda: register_baseline(
            ledger, compass, version="v1", rulings=["  "],
            registrar="尚书", confirmed_by="Muse"), "至少 1 条"))
        check("拒绝登记账本未建", not ledger.exists())
        baseline = register_baseline(
            ledger, compass, version="2026-12-20",
            rulings=["每项必审", "监督席"], registrar="尚书",
            confirmed_by="Muse")
        check("登记基准字段齐全",
              baseline["version"] == "2026-12-20"
              and set(baseline["files"]) == set(COMPASS_FILES)
              and _HEX64.match(baseline["fingerprint"])
              and baseline["rulings"] == ["每项必审", "监督席"]
              and baseline["registrar"] == "尚书"
              and baseline["confirmed_by"] == "Muse"
              and baseline["registered_at"]
              and baseline["previous_fingerprint"] is None)
        good, probs, loaded = check_compass(ledger, compass)
        check("登记后check一致", good and not probs
              and loaded["fingerprint"] == baseline["fingerprint"])
        # 改一文件 -> 不符点名、不回显内容
        soul = compass / "SOUL.md"
        orig = soul.read_text(encoding="utf-8")
        soul.write_text(orig + "外部改动SECRET-CONTENT\n", encoding="utf-8")
        good, probs, _ = check_compass(ledger, compass)
        check("改SOUL不符点名不回显内容",
              not good and "SOUL.md" in probs[0]
              and "SECRET-CONTENT" not in probs[0]
              and "AGENTS.md" not in probs[0].split("不一致的文件")[1]
              .split("（")[0])
        # 改基准无确认拒绝、基准不变
        before = ledger.read_bytes()
        check("改基准无确认拒绝账本不变",
              refused(lambda: register_baseline(
                  ledger, compass, version="v2", rulings=["每项必审"],
                  registrar="尚书", confirmed_by=None), "Muse 明示确认")
              and ledger.read_bytes() == before)
        # 经确认更新 -> previous_fingerprint 留旧、check 一致
        updated = register_baseline(
            ledger, compass, version="2026-12-20.2",
            rulings=["每项必审"], registrar="尚书", confirmed_by="Muse")
        check("确认更新留previous_fingerprint",
              updated["previous_fingerprint"] == baseline["fingerprint"]
              and updated["fingerprint"] != baseline["fingerprint"]
              and check_compass(ledger, compass)[0])
        # 缺罗盘文件 fail-closed 点名
        (compass / "USER.md").rename(compass / "USER.md.bak")
        good, probs, _ = check_compass(ledger, compass)
        check("缺罗盘文件check拦截点名",
              not good and "USER.md" in probs[0] and "缺失" in probs[0])
        (compass / "USER.md.bak").rename(compass / "USER.md")
        check("恢复罗盘check一致", check_compass(ledger, compass)[0])
        # 账本指纹含基准：删基准/手改基准均指纹不符检出
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        del raw["compass_baseline"]
        deleted = td / "deleted-baseline.json"
        deleted.write_text(json.dumps(raw, ensure_ascii=False),
                           encoding="utf-8")
        good, probs, _ = check_compass(deleted, compass)
        check("删基准账本指纹不符检出",
              not good and "指纹不符" in probs[0])
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        raw["compass_baseline"]["rulings"] = ["手改裁决"]
        tampered = td / "tampered-baseline.json"
        tampered.write_text(json.dumps(raw, ensure_ascii=False),
                            encoding="utf-8")
        good, probs, _ = check_compass(tampered, compass)
        check("手改基准账本指纹不符检出",
              not good and "指纹不符" in probs[0])
        from execution_loop import LedgerCorrupt, read_ledger
        try:
            read_ledger(deleted)
            load_rejected = False
        except LedgerCorrupt as e:
            load_rejected = "指纹不符" in str(e)
        check("删基准execution_loop载入拒绝", load_rejected)
        # 无基准旧账（指纹自洽）-> 缺基准明标拦截，不静默放行
        from execution_loop import empty_ledger
        legacy = td / "legacy.json"
        legacy.write_text(json.dumps(empty_ledger(), ensure_ascii=False),
                          encoding="utf-8")
        good, probs, _ = check_compass(legacy, compass)
        check("旧账无基准明标拦截",
              not good and "未登记罗盘基准" in probs[0])
        # 账本损坏拦截
        corrupt = td / "corrupt.json"
        corrupt.write_text("{不是JSON", encoding="utf-8")
        good, probs, _ = check_compass(corrupt, compass)
        check("账本损坏check拦截", not good and "损坏" in probs[0])
        # CLI 往返（隔离临时账本/罗盘）
        rc = main(["check", "--ledger", str(ledger),
                   "--compass-dir", str(compass)])
        check("CLI check一致exit0", rc == 0)
        rc = main(["register", "--ledger", str(ledger),
                   "--compass-dir", str(compass), "--version", "v3",
                   "--registrar", "尚书", "--ruling", "每项必审"])
        check("CLI无确认register拒绝exit1", rc == 1)
    print(f"自测结果：{total} 项 {'全部通过' if ok else '有失败'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
