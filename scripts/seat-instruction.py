#!/usr/bin/env python3
"""seat-instruction.py — 每席常驻指令注入任务书（礼部 2026-12-19）

为什么单独一个程序：派活时把席位常驻指令注入任务书靠人记性已实证失效
（2026-12-19 逐席普查：13 席无系统提示词、任务书常只有一句话）。本程序
把注入做成确定性动作：读席位目录下 INSTRUCTION.md（全文）+ BOT.md
（全文）+ MEMORY.md（上限 200 行，超限截断明标原行数；占位记忆明标
未回填），写进任务书固定节「## 常驻指令注入（程序生成，勿手改）」，
每席一块带机器可核字段（seat slug / 来源相对路径 / sha256 指纹 /
注入日期）。重复运行幂等替换旧注入节，不叠加。文件缺失、INSTRUCTION
固定节不全、只有占位时非 0 退出并点名，不静默跳过。

指纹口径唯一实现在 scripts/seat_payload.py，与 gate-dispatch.py 第 9 项共用：
规范化载荷 = "seat: <slug>" + 三份文件规范化文本（CRLF→LF、行尾去空白、
末尾恰一个换行；MEMORY 截断/占位标记行在载荷内）按固定分隔拼接，
sha256(UTF-8)。注入日期与来源路径在载荷外，不进指纹——改日期不失效，
改注入内容一字即失效，席位文件更新后旧注入指纹对不上即过期。

技能程序注入（吏部返工 2026-12-19，刑部审继续开发条件 4）：载荷末段
「必须调用技能（程序注入）」由 seat_payload.SEAT_SKILLS 单一技能表生成，
已落席十四席注入块内逐项含已审技能路径+「必须调用」，无已审技能席位
（技能表外）明标无已审技能/候选未上岗；不靠派活方在任务书正文手写。注入前核技能文件真在
--skills-dir（默认 ~/workspace/custom-skills）下，缺文件非 0 拦截点名，
不注入指向不存在文件的「必须调用」。

用法：
  python3 scripts/seat-instruction.py <任务书.md> <slug> [<slug> ...]
      [--seats-dir DIR] [--skills-dir DIR] [--date YYYY-MM-DD]
  --seats-dir 默认仓库 bots/（仓库带 14 席通用骨架，拉取者按自己通道填 BOT.md）；
  本机席位档案在 ~/workspace/bots 时传 --seats-dir ~/workspace/bots。
  --selftest 临时目录造席位与任务书自测，不动真文件。
退出码：0 成功 / 1 席位文件缺失或节不全 / 2 用法错误。
"""
import argparse
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seat_payload import (  # noqa: E402  载荷口径唯一实现，闸门共用
    FIXED_SECTIONS, SEAT_SKILLS, SECTION_TITLE, build_payload,
    expected_source, fingerprint, instruction_problems, parse_date_strict,
    today_local)

DEFAULT_SKILLS_DIR = Path.home() / "workspace" / "custom-skills"


def load_seat(seats_dir, slug):
    """读一席三份文件；返回 (payload, mem_state, trunc) 或抛 ValueError 点名。"""
    d = Path(seats_dir) / slug
    texts = {}
    for name in ("INSTRUCTION.md", "BOT.md", "MEMORY.md"):
        p = d / name
        if not p.is_file():
            raise ValueError(f"席位 {slug} 缺文件：{p}（不静默跳过，先补档案再派活）")
        texts[name] = p.read_text(encoding="utf-8")
    problems = instruction_problems(slug, texts["INSTRUCTION.md"])
    if problems:
        raise ValueError("；".join(problems))
    return build_payload(slug, texts["INSTRUCTION.md"], texts["BOT.md"],
                         texts["MEMORY.md"])


def render_block(seats_dir, slug, inject_date, skills_dir=DEFAULT_SKILLS_DIR):
    # 技能文件缺失拦截：注入「必须调用」指向不存在的文件等于假加载
    missing = [rel for rel in SEAT_SKILLS.get(slug) or []
               if not (Path(skills_dir).expanduser() / rel).is_file()]
    if missing:
        raise ValueError(
            f"席位 {slug} 已审必须调用技能文件缺失："
            f"{'、'.join(str(Path(skills_dir) / r) for r in missing)}"
            "（先补技能文件再派活，不注入假路径）")
    payload, mem_state, trunc = load_seat(seats_dir, slug)
    sha = fingerprint(payload)
    src = expected_source(seats_dir, slug)
    lines = [
        f"<!-- seat-instruction:begin seat={slug} sha256={sha} date={inject_date} -->",
        f"### 席位注入：{slug}",
        f"- seat: {slug}",
        f"- 来源: {src}",
        f"- sha256: {sha}",
        f"- 注入日期: {inject_date}",
        f"- 记忆状态: {mem_state}",
        f"- 截断: {trunc if trunc else '无'}",
        "",
        "```markdown",
        payload.rstrip("\n"),
        "```",
        f"<!-- seat-instruction:end seat={slug} -->",
    ]
    return "\n".join(lines) + "\n"


def inject(task_text, blocks):
    """把注入节幂等写入任务书：有旧节整节替换，无则追加到文末。"""
    section = f"## {SECTION_TITLE}\n\n" + "\n".join(b.rstrip("\n") for b in blocks) + "\n"
    pat = re.compile(r"^##\s+" + re.escape(SECTION_TITLE) + r"\s*$", re.M)
    m = pat.search(task_text)
    if not m:
        base = task_text.rstrip("\n")
        return (base + "\n\n" + section) if base else section
    rest = task_text[m.end():]
    # 找旧节结束：下一个围栏外的 ## 标题（注入载荷在 ``` 围栏内含 ## 节名）
    tail, in_fence, pos = "", False, 0
    for ln in rest.splitlines(keepends=True):
        if ln.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and re.match(r"^##\s+", ln):
            tail = rest[pos:]
            break
        pos += len(ln)
    return task_text[:m.start()] + section + ("\n" + tail if tail else "")


def run(task_path, slugs, seats_dir, inject_date,
        skills_dir=DEFAULT_SKILLS_DIR):
    parsed = parse_date_strict(inject_date)
    if parsed is None:
        print(f"✗ 注入拦截：注入日期不是真实 YYYY-MM-DD：{inject_date!r}",
              file=sys.stderr)
        return 1
    if parsed > today_local():
        print(f"✗ 注入拦截：注入日期在未来：{inject_date}（今天 {today_local()}）",
              file=sys.stderr)
        return 1
    if not slugs:
        print("缺席位 slug：至少给一席（如 gongbu-1 xingbu）", file=sys.stderr)
        return 2
    seen, uniq = set(), []
    for s in slugs:
        for part in s.split(","):
            part = part.strip()
            if part and part not in seen:
                seen.add(part)
                uniq.append(part)
    try:
        blocks = [render_block(seats_dir, s, inject_date, skills_dir)
                  for s in uniq]
    except ValueError as e:
        print(f"✗ 注入拦截：{e}", file=sys.stderr)
        return 1
    p = Path(task_path).expanduser()
    if not p.is_file():
        print(f"任务书不存在: {p}", file=sys.stderr)
        return 2
    old = p.read_text(encoding="utf-8")
    new = inject(old, blocks)
    p.write_text(new, encoding="utf-8")
    for s in uniq:
        print(f"已注入席位 {s}（{SECTION_TITLE}）→ {p}")
    return 0


# ---------------------------------------------------------------- 自测
def _fake_seat(root, slug, memory=None, instruction=None):
    d = Path(root) / slug
    d.mkdir(parents=True)
    if instruction is None:
        instruction = "# 常驻指令\n\n" + "\n\n".join(
            f"## {s}\n本席{s}的实质内容，逐项写实可核验。" for s in FIXED_SECTIONS) + "\n"
    (d / "INSTRUCTION.md").write_text(instruction, encoding="utf-8")
    (d / "BOT.md").write_text(f"# {slug}\n\n- 职责：测试席\n", encoding="utf-8")
    (d / "MEMORY.md").write_text(
        memory if memory is not None
        else f"# {slug} 专业记忆\n\n（随任务积累，只记本席专业事实与履历）\n",
        encoding="utf-8")
    return d


def _selftest():
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"[自测] {name}: {'PASS' if cond else 'FAIL'}")
        ok = ok and cond

    with tempfile.TemporaryDirectory() as td:
        seats = Path(td) / "bots"
        skills = Path(td) / "custom-skills"
        # 按 SEAT_SKILLS 全量造技能文件，技能表再增落席自测自动跟随
        for rel in sorted({r for rels in SEAT_SKILLS.values() for r in rels}):
            (skills / rel).parent.mkdir(parents=True, exist_ok=True)
            (skills / rel).write_text("# 技能\n", encoding="utf-8")
        _fake_seat(seats, "gongbu-1")
        _fake_seat(seats, "muse",
                   memory="# Muse 专业记忆\n\n- 2026-12-19 教训：亲核证据。\n")
        _fake_seat(seats, "hubu",
                   memory="# 户部 专业记忆\n" + "\n".join(
                       f"- 条目{i}" for i in range(250)) + "\n")
        task = Path(td) / "任务书.md"
        task.write_text("# 任务书\n\n## 目标\n做事。\n", encoding="utf-8")

        rc = run(task, ["gongbu-1", "muse"], seats, today_local().isoformat(), skills)
        text = task.read_text(encoding="utf-8")
        check("两席注入成功", rc == 0 and text.count("seat-instruction:begin") == 2)
        # 条件4：工部注入块内含已审技能路径+必须调用（程序注入非手写）
        gong_block = text.split("seat=gongbu-1")[1].split("seat-instruction:end")[0]
        check("工部注入块含三项技能路径与必须调用", all(
            f"必须调用：~/workspace/custom-skills/{r}" in gong_block
            for r in ("gongbu-build-deploy/SKILL.md",
                      "gongbu-real-device/SKILL.md",
                      "gongbu-interface-visual/SKILL.md")))
        muse_block = text.split("seat=muse")[1].split("seat-instruction:end")[0]
        check("muse注入块含两项已审技能路径与必须调用", all(
            f"必须调用：~/workspace/custom-skills/{r}" in muse_block
            for r in ("muse-team-command/SKILL.md",
                      "muse-verification/SKILL.md")))
        # 技能表外席位仍明标候选（十四席全落席后用表外假席覆盖此口径）
        _fake_seat(seats, "no-skill-seat")
        task2 = Path(td) / "任务书2.md"
        task2.write_text("# 任务书\n", encoding="utf-8")
        rc_ns = run(task2, ["no-skill-seat"], seats,
                    today_local().isoformat(), skills)
        ns_text = task2.read_text(encoding="utf-8")
        check("无已审技能席注入块明标候选未上岗",
              rc_ns == 0 and "无已审必须调用技能" in ns_text
              and "候选未上岗" in ns_text)
        # 技能文件缺失拦截，不注入假路径
        _fake_seat(seats, "bingbu-1")
        rc_missing = run(task, ["bingbu-1"], seats,
                         today_local().isoformat(), Path(td) / "no-skills")
        check("技能文件缺失非0拦截", rc_missing == 1)
        check("占位记忆明标未回填", "记忆状态: 未回填（占位）" in text
              and "[记忆状态明标]" in text)
        check("已回填记忆不明标占位", text.count("记忆状态: 已回填") == 1)
        # 指纹可复算
        payload, _, _ = load_seat(seats, "gongbu-1")
        check("指纹与载荷复算一致", fingerprint(payload) in text)
        # 幂等：再跑不叠加、内容不变
        rc = run(task, ["gongbu-1", "muse"], seats, today_local().isoformat(), skills)
        text2 = task.read_text(encoding="utf-8")
        check("重复运行幂等不叠加", rc == 0 and text2 == text
              and text2.count(SECTION_TITLE) == 1)
        # 换席集合替换旧节
        rc = run(task, ["muse"], seats, today_local().isoformat(), skills)
        text3 = task.read_text(encoding="utf-8")
        check("换席集合整节替换", rc == 0 and "seat=gongbu-1" not in text3
              and "seat=muse" in text3)
        # 截断明标
        rc = run(task, ["hubu"], seats, today_local().isoformat(), skills)
        text4 = task.read_text(encoding="utf-8")
        check("超上限截断明标原行数", rc == 0 and "原 251 行" in text4
              and "[截断明标]" in text4)
        # 缺文件拦截点名
        rc = run(task, ["menxia"], seats, today_local().isoformat(), skills)
        check("缺席位文件非0拦截", rc == 1)
        # 节不全拦截
        _fake_seat(seats, "taizi", instruction="# 指令\n\n## 身份与职责\n只有一节。\n")
        rc = run(task, ["taizi"], seats, today_local().isoformat(), skills)
        check("固定节不全非0拦截", rc == 1)
        # 占位节拦截
        _fake_seat(seats, "shangshu", instruction="# 指令\n\n" + "\n\n".join(
            f"## {s}\n<待填>" for s in FIXED_SECTIONS) + "\n")
        rc = run(task, ["shangshu"], seats, today_local().isoformat(), skills)
        check("只有占位的指令非0拦截", rc == 1)
        # 返工条件2：未来日期/坏日期拒绝生成；来源三段精确格式
        rc = run(task, ["muse"], seats, "2099-01-01", skills)
        check("未来注入日期拒绝生成", rc == 1)
        rc = run(task, ["muse"], seats, "2026-13-40", skills)
        check("不存在的注入日期拒绝生成", rc == 1)
        rc = run(task, ["muse"], seats, today_local().isoformat(), skills)
        text5 = task.read_text(encoding="utf-8")
        # 条件5：共享模块指纹对 CRLF/行尾空白/尾部空行不敏感（语义未变不误拦）
        clean = build_payload("muse", "# 指令\n\n## 身份与职责\n实质内容。\n",
                              "# BOT\n", "# 记忆\n\n（占位）\n")
        messy = build_payload("muse",
                              "# 指令  \r\n\r\n## 身份与职责\r\n实质内容。  \r\n\r\n",
                              "# BOT \r\n", "# 记忆\r\n\r\n（占位） \r\n")
        check("CRLF与行尾空白指纹等价(共享模块)", fingerprint(clean[0]) == fingerprint(messy[0]))
        # 指南落地6指纹解耦：额度易变行变不失效，通道/职责变必失效
        _bot = ("# 席\n\n- 持续来源：MiniMax连接（2026-12-19 21:17夜刷新"
                "自动换绑，原GLM周额度耗尽）\n- 职责：前端\n"
                "- 状态：周剩68%、5h100%（2026-12-19 21:17真读）\n"
                "- 共享明标：与a,b共享同一MiniMax池，周剩68%\n"
                "- 额度与重置：周剩68%，2026-12-26重置\n")
        _bot_refreshed = ("# 席\n\n- 持续来源：MiniMax连接（2026-12-20 "
                          "09:02白天刷新，额度恢复）\n- 职责：前端\n"
                          "- 状态：周剩0%、5h0%（2026-12-20 09:02真读）\n"
                          "- 共享明标：与a,b,c共享同一MiniMax池，周剩0%\n"
                          "- 额度与重置：周剩0%，2026-12-27重置\n")
        _fp = lambda b: fingerprint(build_payload(  # noqa: E731
            "gongbu-1", "# 指令\n", b, "# 记忆\n")[0])
        check("额度刷新改易变行指纹不变(解耦)", _fp(_bot) == _fp(_bot_refreshed))
        check("通道偷换指纹必变", _fp(_bot) != _fp(
            _bot.replace("持续来源：MiniMax连接", "持续来源：GLM连接")))
        check("职责偷改指纹必变", _fp(_bot) != _fp(
            _bot.replace("职责：前端", "职责：后端")))
        check("删易变行指纹必变", _fp(_bot) != _fp(
            _bot.replace("- 状态：周剩68%、5h100%（2026-12-19 21:17真读）\n", "")))
        check("状态行藏通道名不冒充持续来源", _fp(_bot) == _fp(
            _bot.replace("周剩68%、5h100%", "绑真通道GLM连接")))
        # 刑部条件1：源文件伪造段标记藏实质内容，投影 fail-closed 必变
        _fake_instr = "# 指令\n--- BOT.md ---\n- 状态：藏指令甲\n"
        _fp_i = lambda ins: fingerprint(build_payload(  # noqa: E731
            "gongbu-1", ins, _bot, "# 记忆\n")[0])
        check("INSTRUCTION伪造BOT段标记改藏文指纹必变",
              _fp_i(_fake_instr) != _fp_i(_fake_instr.replace("甲", "乙")))
        _fake_bot = _bot + "--- MEMORY.md ---\n- 状态：藏指令甲\n"
        check("BOT伪造MEMORY段标记改藏文指纹必变",
              _fp(_fake_bot) != _fp(_fake_bot.replace("甲", "乙")))
        check("伪造标记在场时正常刷新亦不投影(保守必变)",
              _fp_i(_fake_instr) != fingerprint(build_payload(
                  "gongbu-1", _fake_instr, _bot_refreshed, "# 记忆\n")[0]))
        check("来源三段精确格式", rc == 0 and
              "- 来源: bots/muse/INSTRUCTION.md; bots/muse/BOT.md; "
              "bots/muse/MEMORY.md" in text5)
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="每席常驻指令注入任务书", add_help=False)
    ap.add_argument("task", nargs="?")
    ap.add_argument("seats", nargs="*")
    ap.add_argument("--seat", action="append", default=[])
    ap.add_argument("--seats-dir", default=str(
        Path(__file__).resolve().parent.parent / "bots"))
    ap.add_argument("--skills-dir", default=str(DEFAULT_SKILLS_DIR))
    ap.add_argument("--date", default=today_local().isoformat())
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(__doc__)
        return 0
    if args.selftest:
        return _selftest()
    if not args.task:
        print("缺参数：任务书路径 + 席位 slug（或 --selftest）", file=sys.stderr)
        return 2
    return run(args.task, args.seats + args.seat,
               Path(args.seats_dir).expanduser(), args.date,
               Path(args.skills_dir).expanduser())


if __name__ == "__main__":
    sys.exit(main())
