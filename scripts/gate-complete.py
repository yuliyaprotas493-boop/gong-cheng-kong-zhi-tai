#!/usr/bin/env python3
"""gate-complete.py — 交付放行闸门（工部 2026-12-17）

依据 AGENTS.md 三/五条：未经真审查不说审查通过，未经入口验证不说已经上线；
门下结论（通过/有条件/封驳）必须落盘。本闸门核验交付单指向的两份证据：

  1. 审查结论落盘 —— review.record 指向的文件必须存在、非空，正文含
     manifest 声明的结论（通过/有条件通过/封驳）：
       · 封驳 → 直接拦，须整改后重新送审；
       · 有条件通过 → 必须有条件清单且 conditions_resolved=true，否则拦；
       · 审查人不得出现在 builders 施工名单（作者不自审）。
  2. 入口验证记录存在 —— entry_check.record 文件存在、非空，正文包含
     交付单声明的入口标识，result=通过，method 写明真实验证方式（浏览器/
     真机/截图/实测等），且不得残留 待验证/未测/示例/TODO 占位字样。

退出码：0 放行 / 1 拦截 / 2 用法或格式错误。
用法：scripts/gate-complete.py <交付单.json> [--root DIR] [--selftest] [--allow-text-entry]
入口机签 strict 默认开：须 entry_probe HMAC 签名回执（密钥环境注入）且绑当前 git 提交；
--allow-text-entry / CONSOLE_GATE_ALLOW_TEXT_ENTRY=1 为显式降级开关（明标，旧流程过渡用）。

交付单最小格式：
  {"task_id": "...",
   "builders": ["工部@MiniMax"],
   "review": {"record": "evidence/review.md", "verdict": "通过",
              "reviewer": "门下@Claude", "at": "2026-12-17",
              "conditions": [], "conditions_resolved": true},
   "entry_check": {"record": "evidence/entry.md", "entry": "console/#/cost",
                   "result": "通过", "method": "真浏览器入口验证+截图",
                   "at": "2026-12-17"}}
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

VERDICTS = ("通过", "有条件通过", "封驳")
# 暂缓类词表（刑部审推进条件4：与 execution_loop._VERDICT_PASS_BLOCKERS
# 暂缓子类同表——暂缓/延期/待定只阻通过、不算封驳；「暂缓通过」不得
# 洗白放行，也不得误判封驳。繁体/英文同口径。）
DEFER_BLOCKERS = ("暂缓", "暫緩", "暂不", "暫不", "暂定", "暫定", "延期",
                  "延後", "延后", "推迟", "推遲", "搁置", "擱置", "缓议",
                  "緩議", "待定", "待审", "待審", "待复审", "待復審",
                  "待复核", "待復核", "deferred", "defer", "pending",
                  "postponed", "on hold", "on-hold")

def _defer_hit(text):
    low = str(text or "").lower()
    return next((w for w in DEFER_BLOCKERS if w in low), None)

# 顺序敏感：先长词，避免「有条件通过」被「通过」先吃。
PLACEHOLDER_RE = re.compile(r"待验证|未验证|未实测|待补|待核|示例|占位|TODO|FIXME", re.I)
REAL_METHOD_RE = re.compile(r"浏览器|真机|手机|截图|录屏|点击|实测|线上|入口验证|curl|DOM")


def read_evidence(root: Path, rel, errors, label):
    """证据文件必须落盘、非空；返回正文（读不到返回 None）。"""
    if not rel or PLACEHOLDER_RE.search(str(rel)):
        errors.append(f"{label} 未指向落盘文件（record 缺失或仍是占位）")
        return None
    p = (root / rel) if not Path(rel).is_absolute() else Path(rel)
    if not p.is_file():
        errors.append(f"{label} 记录未落盘：{p}")
        return None
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        errors.append(f"{label} 记录不是文本证据：{p}")
        return None
    if len(text.strip()) < 10:
        errors.append(f"{label} 记录内容为空/过短，不算落盘：{p}")
        return None
    return text


def _current_git_head(root: Path):
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(root), text=True,
            stderr=subprocess.DEVNULL).strip() or None
    except Exception:
        return None


def run_check(manifest_path: Path, root: Path, strict_machine: bool = True, require_verifier: bool = False):
    errors, notes = [], []
    try:
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(f"交付单读不了：{e}", file=sys.stderr)
        return 2
    task = m.get("task_id") or manifest_path.name
    builders = {re.split(r"[@（(]", str(b))[0].strip() for b in m.get("builders", [])}

    # 1. 审查结论落盘
    rv = m.get("review") or {}
    verdict = rv.get("verdict", "")
    reviewer = re.split(r"[@（(]", str(rv.get("reviewer", "")))[0].strip()
    if verdict not in VERDICTS:
        hit = _defer_hit(verdict)
        if hit:
            errors.append(f"审查结论含暂缓类词「{hit}」：{verdict!r}"
                          "（暂缓只阻通过、不算封驳，未无条件通过不许放行）")
        else:
            errors.append(f"审查结论字段非法或缺失：{verdict!r}（须为 {'/'.join(VERDICTS)}）")
    if not rv.get("at"):
        errors.append("审查记录缺日期 at")
    if not reviewer:
        errors.append("审查记录缺审查人 reviewer")
    elif reviewer in builders:
        errors.append(f"审查人「{reviewer}」在施工名单里（作者不自审，独立审查不成立）")
    body = read_evidence(root, rv.get("record"), errors, "审查结论")
    if body is not None:
        # 结论行含暂缓类词（如「结论：暂缓通过」「结论：通过，待复审」）
        # 只阻通过不算封驳：拦放行并明标，不误判封驳。
        for line in body.splitlines():
            if re.search(r"结论\s*[:：]", line):
                hit = _defer_hit(line.split("：", 1)[-1].split(":", 1)[-1])
                if hit and verdict != "封驳":
                    errors.append(f"审查记录结论行含暂缓类词「{hit}」"
                                  "（暂缓只阻通过、不算封驳，未无条件通过不许放行）")
                break
        mrec = re.search(r"结论\s*[:：]\s*(有条件通过|封驳|通过)", body)
        if not mrec:
            errors.append("审查记录正文没有「结论：<通过/有条件通过/封驳>」显式声明，不算结论落盘")
        elif verdict and mrec.group(1) != verdict:
            errors.append(f"交付单结论「{verdict}」与落盘记录「{mrec.group(1)}」不符")
        if verdict == "封驳":
            if not re.search(r"理由|原因|封驳点", body):
                errors.append("封驳记录没写理由（封驳必须带理由落盘）")
            errors.append("门下封驳在案，本单不许放行")
        if verdict == "有条件通过":
            conds = rv.get("conditions") or []
            if not conds:
                errors.append("有条件通过但无条件清单（结论与条件必须逐条落盘）")
            elif not rv.get("conditions_resolved"):
                errors.append("有条件通过且 conditions_resolved≠true，条件未闭环不许放行")

    # 2. 入口验证记录（strict 默认开：机签 HMAC 回执 + 绑当前提交；显式降级才收纯文本）
    ec = m.get("entry_check") or {}
    entry = str(ec.get("entry", "")).strip()
    if not entry:
        errors.append("入口验证缺 entry 字段（页面路径/URL/控制台入口，写具体对象）")
    if str(ec.get("result", "")).strip() not in ("通过", "验证通过", "成功"):
        errors.append(f"入口验证结果不是通过：{ec.get('result')!r}")
    method = str(ec.get("method", "")).strip()
    if not method or not REAL_METHOD_RE.search(method):
        errors.append(f"入口验证方式未写明真实手段（浏览器/真机/截图/实测…）：{method!r}")
    if not ec.get("at"):
        errors.append("入口验证记录缺日期 at")
    rec_ref = ec.get("machine_receipt") or ec.get("record")
    is_machine = bool(ec.get("machine_receipt")) or str(rec_ref or "").endswith(".json")
    if strict_machine and not is_machine:
        errors.append("严格模式要求机签入口回执（entry_probe.py 生成的 .json），拒绝纯文本自证")
    elif is_machine:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import entry_probe as _ep
        rp = (root / str(rec_ref)) if not Path(str(rec_ref)).is_absolute() else Path(str(rec_ref))
        if strict_machine:
            try:
                rp.resolve().relative_to(root.resolve())
            except ValueError:
                errors.append(f"strict 拒绝仓库外机签回执路径：{rp}")
        head = _current_git_head(root)
        if strict_machine and not head:
            notes.append("当前目录非 git 仓库，机签回执未绑 git 提交（明标降级，正式仓内须绑定）")
        errors.extend(_ep.verify_entry_receipt(
            rp, expected_entry=entry or None, expected_task_id=m.get("task_id") or None,
            expected_git_head=head if strict_machine else None,
            require_signature=strict_machine,
        ))
    else:
        body = read_evidence(root, ec.get("record"), errors, "入口验证")
        if body is not None:
            if PLACEHOLDER_RE.search(body):
                bad = PLACEHOLDER_RE.findall(body)[:3]
                errors.append(f"入口验证记录残留占位字样：{'、'.join(bad)}，视为未验证")
            if entry and entry not in body:
                errors.append(f"入口验证记录正文找不到入口「{entry}」，不证明验的是本对象")
        notes.append("显式降级：当前使用旧式 Markdown 入口自证（--allow-text-entry），不算机签验收；正式放行须 entry_probe HMAC 回执")

    vref = m.get("verifier_receipt")
    if require_verifier or vref is not None:
        try:
            import verifier_gate_bridge as _vgb
            errors.extend(_vgb.verify_trusted_receipt_file(root, vref, production=strict_machine))
        except Exception as exc:
            errors.append(f"独立验证器桥接失败（{type(exc).__name__}: {exc}），拒绝放行")

    print(f"交付单 {task}")
    for e in errors:
        print(f"  ✗ {e}")
    for n in notes:
        print(f"  ⚠ {n}")
    print("结论：", "拦截，不得登记完成/上线" if errors else "审查结论与入口验证证据齐，放行")
    return 1 if errors else 0


# ---------------------------------------------------------------- 自测
def _mk(td: Path, verdict="通过", entry_ok=True, self_review=False,
        resolved=None, placeholder=False, conditions=("修一处文案",)):
    """生成一套交付单+证据文件，返回 manifest 路径。"""
    (td / "evidence").mkdir(exist_ok=True)
    review = f"# 门下审查\n结论：{verdict}\n理由：逐条对照任务书。\n"
    if verdict == "有条件通过":
        review += "条件：" + "、".join(conditions) + "\n"
    (td / "evidence/review.md").write_text(review, encoding="utf-8")
    entry_body = ("# 入口验证\n在 390px 浏览器打开 console/#/cost，点预算页签，"
                  "截图见 evidence/shot.png，渲染正常。\n")
    if placeholder:
        entry_body = "# 入口验证\nconsole/#/cost 待验证。\n"
    if not entry_ok:
        entry_body = "# 入口验证\n在浏览器打开别的页面，正常。\n"
    (td / "evidence/entry.md").write_text(entry_body, encoding="utf-8")
    m = {
        "task_id": "闸门施工",
        "builders": ["工部@MiniMax"] + (["门下@Claude"] if self_review else []),
        "review": {"record": "evidence/review.md", "verdict": verdict,
                   "reviewer": "门下@Claude", "at": "2026-12-17",
                   "conditions": list(conditions) if verdict == "有条件通过" else [],
                   **({"conditions_resolved": True} if resolved else {})},
        "entry_check": {"record": "evidence/entry.md", "entry": "console/#/cost",
                        "result": "通过", "method": "真浏览器入口验证+截图",
                        "at": "2026-12-17"},
    }
    p = td / "delivery.json"
    p.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def _selftest():
    import contextlib
    import io
    import tempfile
    ok = True

    def case(name, build, want, subs):
        nonlocal ok
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p = build(tdp)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = run_check(p, tdp, strict_machine=False)
            good = rc == want and all(s in buf.getvalue() for s in subs)
            print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
            ok = ok and good

    case("结论+入口验证齐 → 放行", lambda t: _mk(t), 0, ["放行"])
    case("门下封驳 → 拦", lambda t: _mk(t, verdict="封驳"), 1, ["封驳", "不许放行"])
    case("有条件未闭环 → 拦", lambda t: _mk(t, verdict="有条件通过"), 1, ["条件未闭环"])
    case("有条件已闭环 → 放", lambda t: _mk(t, verdict="有条件通过", resolved=True), 0, ["放行"])
    case("审查人参与施工 → 拦", lambda t: _mk(t, self_review=True), 1, ["作者不自审"])
    for _v in ("暂缓通过", "延期通过", "待定", "deferred", "pending"):
        case(f"暂缓类结论「{_v}」→ 拦不算封驳",
             lambda t, v=_v: _mk(t, verdict=v), 1, ["暂缓", "不算封驳"])
    # 交付单谎报通过、落盘结论行暂缓 → 拦
    def _defer_body(t):
        p = _mk(t)
        (t / "evidence/review.md").write_text(
            "# 门下审查\n结论：通过，待复审后生效\n理由：逐条对照。\n",
            encoding="utf-8")
        return p
    case("落盘结论行暂缓谎报通过 → 拦", _defer_body, 1, ["暂缓", "不算封驳"])
    case("入口记录占位 → 拦", lambda t: _mk(t, placeholder=True), 1, ["残留占位字样"])
    case("入口记录不指本对象 → 拦", lambda t: _mk(t, entry_ok=False), 1, ["找不到入口"])
    # 审查记录文件缺失 → 拦截（交付单指向不存在的文件）。
    with tempfile.TemporaryDirectory() as td:
        p = _mk(Path(td))
        m = json.loads(p.read_text(encoding="utf-8"))
        m["review"]["record"] = "evidence/missing.md"
        p.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_check(p, Path(td), strict_machine=False)
        good = rc == 1 and "未落盘" in buf.getvalue()
        print(f"[自测] 审查记录文件缺失 → 拦: 期望 1 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good
    with tempfile.TemporaryDirectory() as td:
        p = _mk(Path(td), verdict="有条件通过")
        m = json.loads(p.read_text(encoding="utf-8"))
        m["review"]["verdict"] = "通过"  # 落盘是有条件，交付单谎报通过
        p.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_check(p, Path(td), strict_machine=False)
        good = rc == 1 and "不符" in buf.getvalue()
        print(f"[自测] 交付单谎报结论与落盘不符 → 拦: 期望 1 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good
    # strict 默认开：纯文本入口自证默认被拒（显式降级才放，见上各 case）
    with tempfile.TemporaryDirectory() as td:
        p = _mk(Path(td))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_check(p, Path(td))
        good = rc == 1 and "拒绝纯文本自证" in buf.getvalue()
        print(f"[自测] strict默认开拒纯文本: 期望 1 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="交付放行闸门", add_help=False)
    ap.add_argument("manifest", nargs="?")
    ap.add_argument("--root")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--strict-machine", action="store_true", help="强制机签回执（已是默认，保留兼容）")
    ap.add_argument("--allow-text-entry", action="store_true",
                    help="显式降级：允许旧式 Markdown 入口自证（明标，不算机签验收）")
    ap.add_argument("--require-verifier", action="store_true",
                    help="强制核验 trusted_verifier 独立回执（生产模式要求 HMAC 实签 PASS）")
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(__doc__)
        return 0
    if args.selftest:
        return _selftest()
    if not args.manifest:
        print("缺参数：交付单路径（或 --selftest）", file=sys.stderr)
        return 2
    p = Path(args.manifest).expanduser()
    if not p.is_file():
        print(f"交付单不存在: {p}", file=sys.stderr)
        return 2
    downgrade = args.allow_text_entry or os.environ.get("CONSOLE_GATE_ALLOW_TEXT_ENTRY") == "1"
    strict = not downgrade
    if downgrade:
        print("⚠ 显式降级 --allow-text-entry：入口验证不要求机签回执（旧流程过渡）")
    req_v = args.require_verifier or os.environ.get("CONSOLE_GATE_REQUIRE_VERIFIER") == "1"
    return run_check(p, Path(args.root).expanduser() if args.root else p.parent, strict_machine=strict, require_verifier=req_v)


if __name__ == "__main__":
    sys.exit(main())
