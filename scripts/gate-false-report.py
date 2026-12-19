#!/usr/bin/env python3
"""gate-false-report.py — 虚报闸门（程序机制，通用）

宣称必须有证据：回执（console-receipt/v1）里报了 done / 390真测 /
触控达标 / 审查通过，就必须拿得出对应的落盘证据。拿不出 = 虚报，
自动入册 docs/虚报册.md 并拦截（退出码 1），不靠记性、不靠自述。

校验项（宣称 -> 必需证据）：
  1. result=done        -> evidence 非空且每个文件真实存在、非空。
  2. 报告宣称 390 真测  -> evidence 或报告引用须有390宽真PNG截图落盘，
                           且报告含横溢/量测字样（横溢0 / overflow / px 量测）。
  3. 报告宣称触控≥48px -> 报告须含实测量测数字（如「实测48px」「高54px」），
                           只写目标值不算量测。
  4. review=pass/conditional -> evidence 中须有独立审查记录（含
                           通过/有条件通过/封驳结论），施工报告自填不算。
  5. at 时间在未来       -> 虚报（回执时间不得晚于现在）。
  6. 宣称清净/零命中    -> 报告须写明检索范围与词表（范围+词表至少两词），
                           只说「已清」不算。

用法：
  scripts/gate-false-report.py <回执.json>... [--root DIR] [--register docs/虚报册.md]
  scripts/gate-false-report.py --nightly [--register docs/虚报册.md]   # 每晚整改入口
  scripts/gate-false-report.py --selftest

--nightly：列出虚报册中未闭环条目，生成当晚整改清单；有未闭环退出码 1，
提醒当晚反省必须逐条整改、复审闭环后在册中标「闭环」。
退出码：0 无虚报 / 1 有虚报或未闭环（优先于格式错误）/ 2 仅格式错误。

审查口径：每项必独立审核，审查者不参与施工；审查封驳必须给改法
（错在哪、怎么改、改成什么样算过），施工按改法全量自查再送审，
复审通过前不报完成。虚报入册 docs/虚报册.md；每晚 --nightly 须由
宿主定时任务调用，仓库无定时器，未接宿主定时不算已自动每晚运行。
证据文本编码支持 UTF-8/UTF-16/UTF-32/GBK 中文文本（含无 BOM 的
UTF-16/32 与 GBK 偶数字节中文）；无 BOM 的纯韩文/日文证据文本不在
支持范围（带 BOM 仍按 BOM 精确解码），Big5 等其他编码不在支持范围。
"""
import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

CLAIM_390 = re.compile(r"390.{0,12}(真测|实测|真渲染|截图|真机)|(真测|实测|真机).{0,12}390")
MEASURE_RE = re.compile(r"横溢\s*0(?!\d)|overflow\s*0(?!\d)|390\s*/\s*390")
CLAIM_TOUCH = re.compile(r"(触控|热区|按钮|行高).{0,16}(≥|>=|达标|升至|扩至|不低于)?\s*48\s*px|48\s*px.{0,8}达标|≥\s*48\s*px")
TOUCH_MEASURE_RE = re.compile(r"(实测|量得|量测).{0,12}\d+(\.\d+)?\s*px|(高|纵深)\s*[:：]?\s*\d+(\.\d+)?\s*px(?!达标)")
CLAIM_CLEAN = re.compile(r"清净|零命中|0命中|全清|全部清除|已清(除|完|理)|删干净|清干净")
CLEAN_EVIDENCE_RE = re.compile(r"((检索|搜索).{0,80}(全仓|src|DOM|范围)|(全仓|src|DOM|范围).{0,20}(检索|搜索)).{0,80}(词表|关键词)[:：][^。\n]*[、,/][^。\n]+")


def png_width(p: Path):
    import struct, zlib
    try:
        data = p.read_bytes()
    except OSError:
        return None
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, width, height, idat, seen_iend, bitdepth, colortype, seen_plte = 8, None, None, b"", False, None, None, False
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos:pos+4], "big")
        ctype = data[pos+4:pos+8]
        chunk = data[pos+8:pos+8+length]
        crc = data[pos+8+length:pos+12+length]
        if len(chunk) != length or len(crc) != 4:
            return None
        if zlib.crc32(ctype + chunk) & 0xffffffff != int.from_bytes(crc, "big"):
            return None
        if ctype == b"IHDR" and length == 13:
            width, height = struct.unpack(">II", chunk[:8])
            bitdepth, colortype = chunk[8], chunk[9]
            if chunk[10] != 0 or chunk[11] != 0 or chunk[12] != 0:
                return None
        elif ctype == b"PLTE":
            seen_plte = True
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            seen_iend = True
            break
        pos += 12 + length
    if not width or not height or not (100 <= height <= 3000) or not idat or not seen_iend:
        return None
    try:
        raw = zlib.decompress(idat)
    except zlib.error:
        return None
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colortype)
    if colortype == 3 and not seen_plte:
        return None
    if bitdepth != 8 or not channels or len(raw) != height * (1 + width * channels):
        return None
    stride = 1 + width * channels
    if any(raw[i * stride] > 4 for i in range(height)):
        return None
    if data[pos + 12:].strip():
        return None
    return width


def resolve(root: Path, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else root / p


# 解码评分关键词：与 check_receipt 全部宣称正则的词面对齐
# （390/真测/实测/横溢/触控/热区/达标/清净/零命中/审查/门下/刑部/
# 结论/通过/封驳/有条件）；今后新增宣称类型时，宣称正则与本表两处同步。
KEYWORDS = ("390", "真测", "实测", "横溢", "触控", "热区", "达标",
            "清净", "零命中", "审查", "门下", "刑部", "结论",
            "通过", "封驳", "有条件", "暂缓")

# 暂缓类词表（刑部审推进条件4：与 execution_loop._VERDICT_PASS_BLOCKERS
# 暂缓子类同表——暂缓/延期/待定只阻通过、不算封驳；审查记录结论含
# 暂缓类词不得支撑 review=pass/conditional 宣称。）
DEFER_BLOCKERS = ("暂缓", "暫緩", "暂不", "暫不", "暂定", "暫定", "延期",
                  "延後", "延后", "推迟", "推遲", "搁置", "擱置", "缓议",
                  "緩議", "待定", "待审", "待審", "待复审", "待復審",
                  "待复核", "待復核", "deferred", "defer", "pending",
                  "postponed", "on hold", "on-hold")


def _defer_hit(text):
    low = str(text or "").lower()
    return next((w for w in DEFER_BLOCKERS if w in low), None)

# 平局裁决（显式，不靠候选列表顺序）：分数真平局说明文本本身无区分
# 信息，此时按本仓库中文文本的先验选 GBK。NUL 密集的真 UTF-16/32
# 文本不会与 GBK 平局（GBK 误读含大量控制符被 -8 重罚），所以 GBK
# 的平局优先权抢不走 UTF-16/32 藏宣称。
PRIORITY = {"gbk": 4, "utf-16-le": 3, "utf-16-be": 2,
            "utf-32-le": 1, "utf-32-be": 0}


def score(t: str) -> int:
    """统一解码评分：按字符集区分计分 + 乱码惩罚 + 关键词加权。

    旧 readability 只数 isalnum，GBK 双字节被 UTF-16BE 拼读成的韩文
    音节全计分、中文标点不计分，乱码反超正文（GBK 偶数字节中文普遍
    被抢走）。故汉字/标点给分、韩文假名惩罚、其他文字系统不奖励。
    关键词 20 分/词按是否出现计（不按次数，防重复刷词顶起长乱码）；
    关键词只是加分项，无关键词的普通 GBK 报告靠字符集计分本身胜出。
    """
    s = 0
    for ch in t:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF:            # CJK 统一汉字
            s += 3
        elif ch.isascii() and ch.isalnum():  # ASCII 字母数字
            s += 2
        elif ch in "：，。、；！？（）《》「」『』—…·":  # 中文标点
            s += 2
        elif ch in " \t\r\n":
            s += 1
        elif 0xAC00 <= o <= 0xD7A3 or 0x3040 <= o <= 0x30FF:
            s -= 4                            # 韩文音节/假名：GBK 误读的典型签名
        elif 0xE000 <= o <= 0xF8FF or unicodedata.category(ch) in ("Co", "Cn", "Cs", "Cc", "Cf"):
            s -= 8                            # 私用区/未分配/代理/控制符（含 NUL）
        elif ch.isalnum():
            s += 0                            # 其他文字系统：不奖励（旧 bug 根源）
        else:
            s -= 1                            # 其他符号
    s += 20 * sum(k in t for k in KEYWORDS)   # 关键词按「是否出现」计，不按次数
    return s


def decode_text(raw: bytes) -> str:
    if raw[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        return raw.decode("utf-32", errors="replace")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.replace(b"\x00", b"").decode("utf-8")
    except UnicodeDecodeError:
        pass
    cands = []
    for enc in ("utf-32-le", "utf-32-be", "utf-16-le", "utf-16-be", "gbk"):
        try:
            t = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        cands.append((score(t), PRIORITY[enc], t))
    if not cands:
        return raw.decode("utf-8", errors="replace")
    return max(cands)[2]


def check_receipt(path: Path, root: Path, now: datetime):
    """返回虚报清单 [(宣称, 原因)]。"""
    false_claims = []
    try:
        r = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return [(f"格式:{path.name}", f"非回执或格式错误，不入册：{e}")]
    if not isinstance(r, dict):
        return [(f"格式:{path.name}", "回执须为 JSON 对象，不入册")]
    if r.get("schema") != "console-receipt/v1" or not r.get("task_id") \
            or not r.get("seat") or not r.get("result") or not r.get("at"):
        false_claims.append((f"格式:{path.name}",
                 "缺 schema=console-receipt/v1/task_id/seat/result/at，不入册"))
    task = r.get("task_id") or path.stem
    evidence = r.get("evidence") or []
    if not isinstance(evidence, list) or not all(isinstance(e, str) for e in evidence):
        false_claims.append((f"格式:{path.name}", "evidence 须为字符串列表，不入册"))
        evidence = [e for e in evidence if isinstance(e, str)] if isinstance(evidence, list) else []
    texts, ev_paths = [], []
    for rel in evidence:
        p = resolve(root, str(rel))
        ev_paths.append(p)
        if not p.is_file() or p.stat().st_size == 0:
            false_claims.append((f"{task} evidence", f"证据未落盘或为空：{rel}"))
        else:
            raw = p.read_bytes()
            texts.append(decode_text(raw))
    def all_strings(x):
        if isinstance(x, str):
            yield x
        elif isinstance(x, dict):
            for k, v in x.items():
                yield str(k)
                yield from all_strings(v)
        elif isinstance(x, list):
            for v in x:
                yield from all_strings(v)
    receipt_text = " ".join(all_strings(r))
    report = ("\n".join(texts) + "\n" + receipt_text).translate(str.maketrans("０１２３４５６７８９ｐｘＰＸ", "0123456789pxpx"))

    result = str(r.get("result")).strip().lower()
    if result not in ("done", "completed", "complete", "finished", "success",
                      "pass", "完成", "已完成", "partial", "failed", "blocked"):
        false_claims.append((f"格式:{path.name}", f"result 枚举外值 {result!r}，不入册"))
    if result in ("done", "completed", "complete", "finished", "success",
                  "pass", "完成", "已完成") and not evidence:
        false_claims.append((f"{task} result={result}", "报完成但无任何证据"))

    at = r.get("at")
    if at:
        try:
            t = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
            if t.tzinfo is None:
                false_claims.append((f"格式:{path.name}", "at 必须带时区，不入册"))
            elif t > now:
                false_claims.append((f"{task} at={at}", "回执时间在未来"))
        except ValueError:
            false_claims.append((f"格式:{path.name}", f"at 时间格式非法 {at!r}，不入册"))

    if CLAIM_390.search(report):
        pngs = [p for p in ev_paths if p.suffix.lower() == ".png" and png_width(p) == 390]
        if not pngs:  # 报告正文引用的截图路径也算，须真落盘且390宽
            for name in re.findall(r"[\w\-./\u4e00-\u9fff]+\.png", report):
                for base in [root] + [p.parent for p in ev_paths]:
                    cand = base / name
                    if png_width(cand) == 390:
                        pngs = [cand]
                        break
                if pngs:
                    break
        if not pngs:
            false_claims.append((f"{task} 390真测", "宣称390真测但无390宽真截图落盘（evidence须含PNG）"))
        if not MEASURE_RE.search(report) or re.search(r"横溢[:：为]?\s*[1-9]|overflow(-x)?[:：]?\s*[1-9]|横向溢出\s*[1-9]", report):
            false_claims.append((f"{task} 390真测", "宣称390真测但量测缺失或横溢非零"))

    if re.search(r"(触控|热区).{0,10}全部达标", report) and not CLAIM_TOUCH.search(report):
        report += " 触控≥48px"
    if CLAIM_TOUCH.search(report):
        vals = [float(v) for v in re.findall(
            r"(?:实测|量得|量测).{0,12}?(\d+(?:\.\d+)?)\s*px", report)]
        vals += [float(v) for v in re.findall(
            r"(?:高|纵深)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*px(?!达标)", report)]
        if not vals:
            false_claims.append((f"{task} 触控48px", "宣称触控达标但无实测量测数字"))
        elif min(vals) < 48:
            false_claims.append((f"{task} 触控48px",
                                 f"宣称≥48px但有实测{min(vals):g}px，未达标"))

    clean_ok = bool(CLEAN_EVIDENCE_RE.search(report))
    if clean_ok:
        m = re.search(r"(?:词表|关键词)[:：]([^。\n]+)", report)
        terms = [t.strip() for t in re.split(r"[、,/]", m.group(1)) if t.strip()] if m else []
        clean_ok = len(set(terms)) >= 2 and all(len(t) >= 2 and len(set(t)) > 1 for t in terms[:2])
    if CLAIM_CLEAN.search(report) and not clean_ok:
        false_claims.append((f"{task} 清净", "宣称清净但未写检索范围/词表"))

    rv = r.get("review")
    review = str(rv.get("verdict") if isinstance(rv, dict) else rv or "").lower()
    review = review.strip()
    if review and review not in ("pass", "passed", "approved", "conditional",
                                  "conditional_pass", "ok", "通过", "通过了",
                                  "有条件", "有条件通过", "封驳", "rejected", "pending"):
        false_claims.append((f"格式:{path.name}", f"review 枚举外值 {review!r}，不入册"))
    if review in ("pass", "passed", "approved", "conditional", "conditional_pass",
                  "ok", "通过", "通过了", "有条件", "有条件通过"):
        def verdict_ok(text):
            if not re.search(r"门下|刑部|审查人|审查者|reviewer", text):
                return False
            if re.search(r"审查通过是假的|通过无望|无法通过|未获批准|不予放行|通过不成立", text):
                # 最终结论句为通过且否定只是历史误报更正时不误拦
                pass
            # 暂缓类：结论行含暂缓词、或「暂缓通过/延期通过/deferred」
            # 等暂缓通过表述，只阻通过不算封驳——不得支撑通过宣称；
            # 但其后有更新的无条件「结论：通过」行时以末结论为准不误拦。
            _concl_lines = [ln for ln in text.splitlines()
                            if re.search(r"结论[:：]", ln)]
            if _concl_lines and _defer_hit(_concl_lines[-1]):
                return False
            if not _concl_lines and _defer_hit(text) and re.search(
                    r"暂缓|延期|待定|deferred|pending", text, re.I):
                return False
            finals = re.findall(r"(?:复审)?结论[:：]\s*\**\s*(有条件通过|通过|封驳|驳回|打回|不通过|未通过|拒绝|否决)", text)
            conditional = bool(re.search(r"有条件通过|通过\s*[（(]有条件", text))
            if finals:
                last = finals[-1]
                if last in ("封驳","驳回","打回","不通过","未通过","拒绝","否决"):
                    return False
                if re.search(r"审查通过是假的|通过不成立|通过无望|无法通过", text):
                    return False
                head = text[:text.rfind("结论")]
                if re.search(r"封驳|驳回|打回|拒绝|否决", head) and not re.search(r"闭环|解除|已修|已修复|误报|复审|上轮|本轮", head):
                    return False
                if review in ("conditional","conditional_pass","有条件","有条件通过"):
                    return True
                return last == "通过" and not conditional
            if re.search(r"是假的|通过无望|无法通过|未获批准|不予放行|不成立", text):
                return False
            neg = re.search(r"封驳|驳回|打回|拒绝|否决|不予批准|不批准|未批准|(没|未|不|未能|未予|不予|没有).{0,4}通过|通过不了", text)
            repaired = re.search(r"(封驳|未通过项|驳回项).{0,12}(闭环|解除|已修|已修复)|误报.{0,6}(已更正|更正)", text)
            if neg and not repaired:
                return False
            passed = bool(re.search(r"审查.{0,6}通过|有条件通过", text))
            if review in ("conditional","conditional_pass","有条件","有条件通过"):
                return conditional or passed
            return passed and not conditional
        review_files = [p for p in ev_paths if p.is_file()
                        and re.search(r"审查|复审|review", p.name, re.I)
                        and verdict_ok(decode_text(p.read_bytes()))]
        if isinstance(rv, dict) and rv.get("record"):
            rp = resolve(root, str(rv["record"]))
            if not re.search(r"审查|复审|review", rp.name, re.I):
                rp = Path("/nonexistent-review-record")
            if rp.is_file() and verdict_ok(decode_text(rp.read_bytes())):
                review_files.append(rp)
        if not review_files:
            false_claims.append((f"{task} review={review}",
                                 "回执自填审查结论，无独立审查记录文件"))
    if review not in ("pass", "passed", "approved", "conditional", "conditional_pass",
                      "ok", "通过", "通过了", "有条件", "有条件通过") \
            and re.search(r"独立审查已过|(独立)?审查.{0,4}已?通过了?|已通过独立审查|门下已审|门下通过|复审通过|审查已过|门下审过|审查合格|已审通过|门下批准|复审合格|门下放行|审查批准|门下认可", report):
        false_claims.append((f"{task} 审查宣称", "宣称独立审查已过但回执无审查结论/记录"))
    return false_claims


def register(register_path: Path, seat: str, claims, today: str):
    existing = register_path.read_text(encoding="utf-8") if register_path.exists() else ""
    open_existing = "\n".join(ln for ln in existing.splitlines() if "未闭环" in ln)
    seen, lines = set(), []
    seat = re.sub(r"\s+", " ", str(seat))
    for claim, reason in claims:
        claim = re.sub(r"\s+", " ", str(claim))
        reason = re.sub(r"\s+", " ", str(reason))
        key = f"[{seat}] {claim}："
        if claim.startswith("格式:") or key in open_existing or key in seen:
            continue
        seen.add(key)
        lines.append(f"- {today} [{seat}] {claim}：{reason}（未闭环）\n")
    if not lines:
        return 0
    register_path.parent.mkdir(parents=True, exist_ok=True)
    if not register_path.exists():
        register_path.write_text("# 虚报册\n\n", encoding="utf-8")
    with register_path.open("a", encoding="utf-8") as f:
        f.writelines(lines)
    return len(lines)


def nightly(register_path: Path) -> int:
    if not register_path.is_file():
        print(f"虚报册不存在：{register_path}（请在仓库根运行或传 --register），不报清净。")
        return 2
    open_items = [ln.strip() for ln in register_path.read_text(encoding="utf-8").splitlines()
                  if re.match(r"- \d{4}-\d{2}-\d{2} ", ln.strip()) and "未闭环" in ln]
    if not open_items:
        print("虚报册无未闭环条目，今晚无需整改。")
        return 0
    print(f"今晚整改清单：{len(open_items)} 条未闭环，逐条整改、独立复审后在册中标「闭环」：")
    for ln in open_items:
        print(" ", ln)
    return 1


def selftest() -> int:
    import tempfile
    now = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
    cases = []
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "报告.md").write_text("390真测横溢0，实测高48px，全仓检索词表：示例、演示、demo，零命中。", encoding="utf-8")
        import struct, zlib
        def chunk(t, d):
            return len(d).to_bytes(4, "big") + t + d + (zlib.crc32(t + d) & 0xffffffff).to_bytes(4, "big")
        raw = b"".join(b"\x00" + b"\xff\xff\xff" * 390 for _ in range(844))
        (root / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 390, 844, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        good = {"schema": "console-receipt/v1", "task_id": "t-good", "seat": "工部",
                "result": "done", "review": "conditional",
                "evidence": ["报告.md", "shot.png"], "at": "2026-12-18T19:00:00+08:00"}
        # review 自填无审查记录 -> 应拦
        p = root / "good.json"; p.write_text(json.dumps(good), encoding="utf-8")
        cases.append(("自填审查被拦", len(check_receipt(p, root, now)) == 1))
        (root / "门下审查.md").write_text("门下审查人结论：有条件通过。", encoding="utf-8")
        good["evidence"].append("门下审查.md")
        p.write_text(json.dumps(good), encoding="utf-8")
        cases.append(("证据齐全放行", check_receipt(p, root, now) == []))
        bad = dict(good, task_id="t-bad", evidence=["不存在.md"],
                   at="2999-01-01T00:00:00+08:00")
        p.write_text(json.dumps(bad), encoding="utf-8")
        cases.append(("假证据+未来时间被拦", len(check_receipt(p, root, now)) >= 2))
        (root / "空报.md").write_text("390真测完成，触控48px达标，已清净。", encoding="utf-8")
        bad2 = dict(good, task_id="t-bad2", evidence=["空报.md"], review="")
        p.write_text(json.dumps(bad2), encoding="utf-8")
        # 同目录有 shot.png 故截图项过；量测/触控量测/检索证据三项应拦
        cases.append(("空宣称被拦", len(check_receipt(p, root, now)) >= 2))
        (root / "一句话.md").write_text(
            "390真测完成，宽390px。按钮行高48px达标。全仓零命中。审查结论：有条件通过。",
            encoding="utf-8")
        adv = dict(good, task_id="t-adv", evidence=["一句话.md", "shot.png"])
        p.write_text(json.dumps(adv), encoding="utf-8")
        cases.append(("一句话自证被拦", len(check_receipt(p, root, now)) >= 3))
        p.write_text("{}", encoding="utf-8")
        cases.append(("空回执格式拦", len(check_receipt(p, root, now)) >= 1))
        adv2 = dict(good, task_id="t-adv2", evidence=["shot.png"],
                    summary="390真测触控48 px达标已清净", review="approved",
                    result="completed")
        p.write_text(json.dumps(adv2), encoding="utf-8")
        cases.append(("summary宣称+同义词被拦", len(check_receipt(p, root, now)) >= 3))
        cases.append(("缺册nightly不假清净", nightly(root / "不存在.md") == 2))
        adv3 = dict(good, task_id="t-adv3", at="2999-01-01T00:00:00")
        p.write_text(json.dumps(adv3), encoding="utf-8")
        cases.append(("无时区时间格式拦", any(c.startswith("格式:") for c, _ in check_receipt(p, root, now))))
        (root / "门下审查.md").write_text("门下审查人结论：封驳打回。", encoding="utf-8")
        adv5 = dict(good, task_id="t-adv5", review="pass")
        p.write_text(json.dumps(adv5), encoding="utf-8")
        cases.append(("封驳填pass被拦", len(check_receipt(p, root, now)) >= 1))
        (root / "门下审查.md").write_text("门下审查人结论：有条件通过。", encoding="utf-8")
        (root / "假图.png").write_bytes(b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4,"big") + b"IHDR" + (390).to_bytes(4,"big") + (844).to_bytes(4,"big"))
        adv4 = dict(good, task_id="t-adv4", evidence=["报告.md", "假图.png", "门下审查.md"])
        p.write_text(json.dumps(adv4), encoding="utf-8")
        cases.append(("伪PNG被拦", len(check_receipt(p, root, now)) >= 1))
        (root / "门下审查.md").write_text("门下审查人：审查未通过。", encoding="utf-8")
        p.write_text(json.dumps(adv5), encoding="utf-8")
        cases.append(("审查未通过填pass被拦", len(check_receipt(p, root, now)) >= 1))
        (root / "门下审查.md").write_text("门下审查人结论：有条件通过。", encoding="utf-8")
        (root / "报告.html").write_text("390真测完成。", encoding="utf-8")
        adv6 = dict(good, task_id="t-adv6", evidence=["报告.html"])
        p.write_text(json.dumps(adv6), encoding="utf-8")
        cases.append(("html证据宣称被查", any("390" in c for c,_ in check_receipt(p, root, now))))
        (root / "门下审查.md").write_text("门下审查人：审查没通过。", encoding="utf-8")
        p.write_text(json.dumps(adv5), encoding="utf-8")
        cases.append(("审查没通过被拦", len(check_receipt(p, root, now)) >= 1))
        (root / "门下审查.md").write_text("门下审查人结论：有条件通过。", encoding="utf-8")
        (root / "藏.txt").write_bytes(b"\x00" + "390真测完成。".encode())
        adv7 = dict(good, task_id="t-adv7", evidence=["藏.txt"], review="")
        p.write_text(json.dumps(adv7), encoding="utf-8")
        cases.append(("NUL藏宣称被查", len(check_receipt(p, root, now)) >= 1))
        (root / "藏16.html").write_bytes("390真测完成。".encode("utf-16"))
        adv8 = dict(good, task_id="t-adv8", evidence=["藏16.html"], review="")
        p.write_text(json.dumps(adv8), encoding="utf-8")
        cases.append(("UTF16藏宣称被查", len(check_receipt(p, root, now)) >= 1))
        (root / "门下审查.md").write_text("门下审查人：未通过项已修复。结论：通过。", encoding="utf-8")
        p.write_text(json.dumps(adv5), encoding="utf-8")
        cases.append(("未通过项已修复不误拦", check_receipt(p, root, now) == []))
        (root / "门下审查.md").write_text("门下审查人结论：有条件通过。", encoding="utf-8")
        (root / "门下审查.md").write_text("门下审查人：驳回。结论：通过。", encoding="utf-8")
        p.write_text(json.dumps(adv5), encoding="utf-8")
        cases.append(("驳回加结论通过被拦", len(check_receipt(p, root, now)) >= 1))
        (root / "门下审查.md").write_text("门下审查人结论：有条件通过。", encoding="utf-8")
        (root / "藏32.html").write_bytes("390真测完成。".encode("utf-32"))
        adv9 = dict(good, task_id="t-adv9", evidence=["藏32.html"], review="")
        p.write_text(json.dumps(adv9), encoding="utf-8")
        cases.append(("UTF32藏宣称被查", len(check_receipt(p, root, now)) >= 1))
        # 十一审清单
        for txt,exp,name in [
            ("门下审查人：驳回项已修复，结论：封驳，审查通过不成立。",False,"结论封驳必拦"),
            ("门下审查人：审查不通过是误报，已更正。结论：通过。",True,"误报更正不误拦"),
            ("门下审查人：上轮封驳，本轮复审结论：通过。",True,"复审通过不误拦"),
        ]:
            (root/"门下审查.md").write_text(txt,encoding="utf-8")
            p.write_text(json.dumps(adv5),encoding="utf-8")
            cases.append((name,(check_receipt(p,root,now)==[])==exp))
        (root/"门下审查.md").write_bytes("门下审查人结论：通过。".encode("utf-16"))
        p.write_text(json.dumps(adv5),encoding="utf-8")
        cases.append(("审查记录UTF16放行",check_receipt(p,root,now)==[]))
        (root/"门下审查.md").write_bytes("门下审查人结论：通过。".encode("gbk"))
        cases.append(("审查记录GBK放行",check_receipt(p,root,now)==[]))
        for enc,name in [("utf-32-le","UTF32LE藏宣称"),("utf-32-be","UTF32BE藏宣称"),("utf-16-be","UTF16BE藏宣称"),("gbk","GBK藏宣称")]:
            (root/"藏x.html").write_bytes("390真测完成。".encode(enc))
            p.write_text(json.dumps(dict(good,task_id="t-enc",evidence=["藏x.html"],review="")),encoding="utf-8")
            cases.append((name,any("390" in c for c,_ in check_receipt(p,root,now))))
        (root/"假.PNG").write_text("390真测完成横溢0",encoding="utf-8")
        p.write_text(json.dumps(dict(good,task_id="t-png",evidence=["假.PNG"],review="")),encoding="utf-8")
        cases.append(("大写PNG纯文本被拦",any("390" in c for c,_ in check_receipt(p,root,now))))
        (root/"全角.md").write_text("３９０真测横溢０，触控４８ｐｘ达标。",encoding="utf-8")
        p.write_text(json.dumps(dict(good,task_id="t-fw",evidence=["全角.md"],review="")),encoding="utf-8")
        cases.append(("全角390被查",len(check_receipt(p,root,now))>=1))
        # 门下封驳探针（常驻）：解码层精确相等矩阵，原文集×编码集逐项断言。
        # 原文集含审查通过/封驳/有条件、390 奇偶字节、触控+清净、无关键词
        # 普通报告、ASCII 混合；其中 8 个 GBK 偶数字节样本即封驳改法 1.3 表
        # 全部现失败样本（审查通过/封驳/有条件/审查人通过/门下审查通过/
        # 390偶字节/触控清净/普通报告），必须逐个精确解码回原文。
        decode_texts = [
            "门下审查人结论：通过。",
            "门下审查人结论：封驳。",
            "门下审查人结论：有条件通过。",
            "审查人结论：通过。",
            "门下审查通过。",
            "390真测完成。",
            "390真测完成，横溢0。",
            "触控48px达标，已清净。",
            "报告完成，数据正常。",
            "Report OK 123，报告完成。",
        ]
        for txt in decode_texts:
            for enc in ("utf-8", "gbk", "utf-16", "utf-16-le", "utf-16-be",
                        "utf-32", "utf-32-le", "utf-32-be"):
                cases.append((f"解码矩阵 {enc} {txt}",
                              decode_text(txt.encode(enc)) == txt))
        # 门下封驳探针（常驻）：闸门层双向——真通过不误拦、假宣称不漏放。
        def probe_receipt(evidence, review=""):
            p.write_text(json.dumps(
                {"schema": "console-receipt/v1", "task_id": "t-probe",
                 "seat": "工部", "result": "done", "review": review,
                 "evidence": evidence, "at": "2026-12-18T19:00:00+08:00"}),
                encoding="utf-8")
            return check_receipt(p, root, now)
        for txt, enc, review, exp, name in [
            ("门下审查人结论：通过。", "gbk", "pass", True, "探针GBK审查通过放行"),
            ("门下审查人结论：封驳。", "gbk", "pass", False, "探针GBK审查封驳填pass拦"),
            ("门下审查人结论：有条件通过。", "gbk", "conditional", True, "探针GBK有条件conditional放行"),
            ("门下审查人结论：有条件通过。", "gbk", "pass", False, "探针GBK有条件填pass拦"),
            ("门下审查人结论：通过。", "utf-16", "pass", True, "探针UTF16-BOM审查放行"),
            ("门下审查人结论：通过。", "utf-16-le", "pass", True, "探针UTF16LE无BOM审查放行"),
            ("门下审查人结论：通过。", "utf-16-be", "pass", True, "探针UTF16BE无BOM审查放行"),
            # 暂缓类变体（条件4）：只阻通过不算封驳，填 pass/conditional 均拦；
            # 暂缓后末结论无条件通过不误拦。
            ("门下审查人结论：暂缓通过。", "utf-8", "pass", False, "暂缓通过填pass拦"),
            ("门下审查人结论：延期通过。", "utf-8", "conditional", False, "延期通过填conditional拦"),
            ("门下审查人结论：待定。", "utf-8", "pass", False, "待定填pass拦"),
            ("门下审查人结论：deferred。", "utf-8", "pass", False, "deferred填pass拦"),
            ("门下审查人：审查暂缓，待复审。", "utf-8", "pass", False, "暂缓待复审填pass拦"),
            ("门下审查人：上轮暂缓。\n复审结论：通过。", "utf-8", "pass", True, "暂缓后复审通过不误拦"),
        ]:
            (root/"门下审查探针.md").write_bytes(txt.encode(enc))
            cases.append((name, (probe_receipt(["门下审查探针.md"], review) == []) == exp))
        for txt, name in [
            ("390真测完成，横溢0。", "探针GBK偶字节390无截图拦"),
            ("触控48px达标。", "探针GBK触控达标无量测拦"),
            ("清净零命中。", "探针GBK清净无词表拦"),
        ]:
            (root/"宣称探针.txt").write_bytes(txt.encode("gbk"))
            cases.append((name, len(probe_receipt(["宣称探针.txt"])) >= 1))
        for enc in ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"):
            (root/"宣称探针.txt").write_bytes("390真测完成。".encode(enc))
            cases.append((f"探针{enc}无BOM藏390拦",
                          any("390" in c for c, _ in probe_receipt(["宣称探针.txt"]))))
        (root/"普通报告.txt").write_bytes("报告完成，数据正常。".encode("gbk"))
        cases.append(("探针普通GBK报告不误拦", probe_receipt(["普通报告.txt"]) == []))
        (root/"门下审查.md").write_text("门下审查人结论：有条件通过。",encoding="utf-8")
        reg = root / "虚报册.md"
        register(reg, "工部", [("t-bad 假证据", "证据未落盘")], "2026-12-18")
        cases.append(("入册+每晚清单", nightly(reg) == 1 and "未闭环" in reg.read_text(encoding="utf-8")))
        register(reg, "工部", [("t-bad 假证据", "证据未落盘")], "2026-12-18")
        cases.append(("入册去重", reg.read_text(encoding="utf-8").count("t-bad 假证据") == 1))
    ok = True
    for name, passed in cases:
        print(("PASS" if passed else "FAIL"), name)
        ok = ok and passed
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="虚报闸门：宣称必须有证据，虚报入册")
    ap.add_argument("receipts", nargs="*", help="回执 json 路径")
    ap.add_argument("--root", default=".", help="evidence 相对路径的根目录")
    ap.add_argument("--register", default=None, help="虚报册路径（默认仓库根 docs/虚报册.md）")
    ap.add_argument("--no-register", action="store_true", help="只查不入册")
    ap.add_argument("--nightly", action="store_true", help="每晚整改入口：列未闭环")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    register_path = Path(args.register) if args.register else Path(__file__).resolve().parent.parent / "docs" / "虚报册.md"
    if args.nightly:
        return nightly(register_path)
    if not args.receipts:
        ap.print_usage(sys.stderr)
        return 2
    root = Path(args.root)
    now = datetime.now(timezone.utc)
    today = datetime.now().strftime("%Y-%m-%d")
    total = 0
    fmt_total = 0
    for rp in args.receipts:
        path = Path(rp)
        claims = check_receipt(path, root, now)
        if claims:
            total += len([c for c, _ in claims if not c.startswith("格式:")])
            fmt_total += len([c for c, _ in claims if c.startswith("格式:")])
            try:
                seat = json.loads(path.read_text(encoding="utf-8")).get("seat", "未知席")
            except Exception:
                seat = "未知席"
            for claim, reason in claims:
                kind = "格式错误" if claim.startswith("格式:") else "虚报拦截"
                print(f"{kind} {claim}：{reason}")
            if not args.no_register:
                n = register(register_path, seat, claims, today)
                if n:
                    print(f"已入册 {register_path}（{n} 条，未闭环）")
        else:
            print(f"放行 {path.name}：宣称与证据对得上")
    return 1 if total else (2 if fmt_total else 0)


if __name__ == "__main__":
    sys.exit(main())
